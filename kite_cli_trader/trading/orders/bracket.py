"""Place the entry, wait for the fill, then place the stop-loss and target."""
import json
from . import basics, editing, monitoring, summary
from ...market import charges, instruments
from ...safety import circuit, killswitch, limits
from ...ui import common as ui, keys  # noqa: F401 (tests patch keys.wait here)
from ...core.kite import KiteError, flags


def place_exits(kite, filled, target, trigger, limit, sl_type):
    """Stop-loss first, so the position is protected as early as possible."""
    base = dict(exchange=filled["exchange"], tradingsymbol=filled["tradingsymbol"],
                transaction_type="SELL" if filled["transaction_type"] == "BUY" else "BUY",
                quantity=filled["filled_quantity"], product=filled["product"])
    stop = dict(base, order_type=sl_type, trigger_price=trigger)
    if sl_type == "SL":
        stop["price"] = limit
    else:
        stop["market_protection"] = -1
    from .. import recover  # here, because recover imports this module

    recover.remember(kite, filled, target, trigger, limit, sl_type)  # before sending
    ids = {}
    for name, order in (("stop-loss", stop), ("target", dict(base, order_type="LIMIT", price=target))):
        try:
            circuit.check(kite, order["exchange"], order["tradingsymbol"],
                          {"Price": order.get("price"), "Trigger": order.get("trigger_price")},
                          exit_order=True)
            result = kite.write("orders", "place", *flags(**order))
        except KiteError as e:
            print(f"\n!!! {name.upper()} NOT CONFIRMED: {e}")
            if e.unknown:
                print("It may have reached the exchange. Check `kite orders list` before placing again.")
            if name == "stop-loss":
                print("!!! YOUR POSITION MAY BE UNPROTECTED. Act in Kite now.")
            else:
                print(f"Stop-loss {ids['stop-loss']} was placed and is not being monitored.")
            return
        ids[name] = result["order_id"]
        print(f"✅ {name} submitted: {ids[name]}")
        recover.update(kite, filled["order_id"],
                       **{"sl_id" if name == "stop-loss" else "target_id": ids[name]})
    monitoring.monitor(kite, ids["target"], ids["stop-loss"], filled.get("average_price"))


def draw_entry(kite, view, order, plan):
    """Put the waiting entry on the live board."""
    exchange, symbol = order.get("exchange"), order.get("tradingsymbol")
    if not exchange:
        return
    try:
        last = basics.ltp(kite, exchange, symbol)
    except KiteError:
        last = None
    view.show("entry", symbol, order["transaction_type"], order["quantity"],
              order.get("price") or last, plan["target"], plan["trigger"], last)


def wait_for_entry(kite, order_id, plan=None):
    """Return the order once nothing more can fill, or None if there is nothing to protect.
    `plan` (target, trigger, limit, sl_type) can be edited while waiting."""
    ui.hold = True
    print(f"⌛ Waiting for entry {order_id}. Ctrl+C stops waiting; the order stays live.")
    print("⌨️   M = modify / cancel entry | K = kill switch" if plan else "")
    seen, closed, killed = 0, set(), False
    from ...ui import manual  # here, because the screen imports modules that import this one

    view = manual.View(kite)
    try:
        while True:
            order = basics.poll(kite, order_id)
            if order["status"] == "COMPLETE" or basics.dead(order):
                break
            if order["filled_quantity"] > seen:
                seen = order["filled_quantity"]
                print(f"!!! Partly filled ({seen}). No exits until the entry completes or is cancelled.")
            if plan:
                draw_entry(kite, view, order, plan)
            pressed = view.wait(basics.POLL_SECONDS)
            if pressed in ("m", "k"):
                with view.paused():
                    result = editing.key_menu(
                        kite, pressed, lambda: editing.modify_entry(kite, order_id, plan))
                if result is not None:
                    closed, killed = closed | result, True
    except KeyboardInterrupt:
        view.close()
        print("\nStopped. NO stop-loss or target exists. Use Track entry order to resume.")
        return None
    finally:
        view.close()
    if order["filled_quantity"] == 0:
        print(f"Entry {order['status']}: {order.get('status_message') or ''}")
        return None
    print(f"✅ Entry Order filled: {order['filled_quantity']} @ {order['average_price']}")
    if killed and killswitch.key(order) in closed:
        print("Kill switch handled this position, so no stop-loss or target is placed. "
              "If it says NOT closed above, act in Kite now.")
        return None
    if killed or basics.dead(order):  # make sure the position still exists before adding exits
        try:
            held = monitoring.still_held(kite, order)
        except KiteError as e:
            print(f"!!! Cannot read positions: {e}\n!!! {order['filled_quantity']} filled, "
                  "and there is NO stop-loss. Act in Kite now.")
            return None
        if not held:
            print("!!! No open position found, so no exits are placed. Check Kite.")
            return None
        if killed and not basics.ask(f"Place stop-loss + target for the {held} still open? (Y/N): "):
            print("!!! This position has NO stop-loss.")
            return None
        order = dict(order, filled_quantity=held)
    return order


def track_entry(kite, order_id):
    target = float(input("🎯 Target Price: "))
    trigger = float(input("🛑 Stop Loss Trigger Price: "))
    sl_type = input("🛑 Stop Loss Type (SL or SL-M): ").strip().upper()
    limit = float(input("🛑 Stop Loss Limit: ")) if sl_type == "SL" else 0
    order = basics.latest(kite, order_id)
    price = order["average_price"] or order["price"] or basics.ltp(kite, order["exchange"], order["tradingsymbol"])
    basics.check_prices(order["transaction_type"], price, target, trigger, limit, sl_type)
    instruments.check(kite, order["exchange"], order["tradingsymbol"], target=target,
                      trigger=trigger, limit=limit)
    circuit.check(kite, order["exchange"], order["tradingsymbol"],
                  {"Target": target, "Stop-loss trigger": trigger, "Stop-loss limit": limit},
                  exit_order=True)
    exit_side = "SELL" if order["transaction_type"] == "BUY" else "BUY"
    exits = [o for o in basics.waiting_for(kite, order["exchange"], order["tradingsymbol"])
             if o["transaction_type"] == exit_side and o.get("product") == order.get("product")]
    if exits:
        print("❌ Exit orders are already waiting: "
              + ", ".join(f"{o['order_type']} {o['order_id']}" for o in exits)
              + ". Use Track SL / target.")
        return
    if not basics.ask("Exits already placed for this entry would be duplicated. Continue? (Y/N): "):
        return
    order = basics.latest(kite, order_id)
    if (order["status"] == "COMPLETE" and order.get("product") in ("MIS", "NRML")
            and not monitoring.still_held(kite, order)):
        print("!!! That position is already closed, so no stop-loss or target is placed.")
        return
    wait_and_protect(kite, order_id, target, trigger, limit, sl_type)


def wait_and_protect(kite, order_id, target, trigger, limit, sl_type):
    from .. import recover

    plan = dict(target=target, trigger=trigger, limit=limit, sl_type=sl_type)
    with recover.watching(kite, order_id):
        recover.remember_entry(kite, order_id, plan)  # a restart then finishes the job
        filled = wait_for_entry(kite, order_id, plan)
        if filled:
            place_exits(kite, filled, plan["target"], plan["trigger"], plan["limit"], sl_type)
        else:
            recover.forget_unfilled(kite, order_id)


def place_bracket(kite, plan, amo):
    plan = {k: v.strip().upper() if isinstance(v, str) else v for k, v in plan.items()}
    exchange, product = plan["segment"], plan["product_type"]
    symbol, side, kind = plan["symbol"], plan["side"], plan["entry_order_type"]
    sl_type, quantity = plan["sl_type"], int(float(plan["quantity"]))
    if exchange not in ("NSE", "NFO") or product not in ("MIS", "CNC", "NRML"):
        raise ValueError("segment must be NSE/NFO and product_type MIS/CNC/NRML")
    if side not in ("BUY", "SELL") or kind not in ("LIMIT", "MARKET"):
        raise ValueError("side must be BUY/SELL and entry_order_type LIMIT/MARKET")
    if quantity <= 0 or quantity != float(plan["quantity"]):
        raise ValueError("quantity must be a positive whole number")

    price = float(plan["entry_price"]) if kind == "LIMIT" else basics.ltp(kite, exchange, symbol)
    target, trigger = float(plan["target_price"]), float(plan["stop_loss_trigger"])
    limit = float(plan.get("stop_loss_limit") or 0)
    basics.check_prices(side, price, target, trigger, limit, sl_type)

    instruments.check(kite, exchange, symbol, quantity,
                      entry_price=price if kind == "LIMIT" else 0, target_price=target,
                      stop_loss_trigger=trigger, stop_loss_limit=limit if sl_type == "SL" else 0)

    def guard():
        circuit.check(kite, exchange, symbol,
                      {"Entry": price if kind == "LIMIT" else 0, "Target": target,
                       "Stop-loss trigger": trigger,
                       "Stop-loss limit": limit if sl_type == "SL" else 0},
                      quantity=quantity, entry=True)

    ui.hold = True  # everything from here on is worth reading
    guard()
    positions = kite.read("portfolio", "positions")["net"]
    if any(p["tradingsymbol"] == symbol and p["exchange"] == exchange and p["quantity"]
           for p in positions):
        print(f"❌ Existing open position in {symbol}. Not placing.")
        return
    if basics.already_waiting(kite, exchange, symbol):
        return

    order = dict(variety="amo" if amo else "regular", exchange=exchange, tradingsymbol=symbol,
                 transaction_type=side, order_type=kind, quantity=quantity, product=product)
    if kind == "LIMIT":
        order["price"] = price
    else:
        order["market_protection"] = -1

    # Ask Kite for the real margin instead of assuming leverage.
    query = {k: v for k, v in order.items() if k != "market_protection"}
    query.setdefault("price", 0)
    query["trigger_price"] = 0
    required = kite.read("margins", "orders", "--order", json.dumps(query))[0]["total"]
    available = kite.read("user", "margins")["equity"]["net"]
    costs = (charges.estimate(kite, order, price, target, limit if sl_type == "SL" else trigger)
             if kite.charges else None)
    summary.print_summary(exchange, product, side, symbol, quantity, price, kind,
                  target, sl_type, trigger, limit, required, available, costs)
    if required > available:
        if kite.live:
            print("❌ Not enough margin.")
            return
        print("⚠️  Not enough margin for this live. Paper trade can still run.")
    ui.console.print(ui.Text("📊 Risk:Reward bar : ") + ui.rr_bar(price, trigger, target, width=20))
    note = "" if kite.live else " 🧪 PAPER order, nothing goes to Kite"
    stop = limit if sl_type == "SL" else trigger
    over = limits.warnings(kite, abs(price - stop) * quantity, price * quantity)
    if over:  # one clear click instead of the usual Y/N
        go = limits.allow(over)
    else:
        go = basics.ask(f"\n✅ Proceed with order?{note} (Y/N): ")
    if not go:
        print("❌ Cancelled by user.")
        ui.hold = False
        return
    done = [o for o in kite.read("orders", "list")
            if o["status"] == "COMPLETE" and (o["exchange"], o["tradingsymbol"]) == (exchange, symbol)
            and (o["transaction_type"], o["quantity"], o["product"]) == (side, quantity, product)]
    if done and not basics.ask(f"⚠️  The same order already filled today ({done[-1]['order_id']}). "
                        "Place it again? (Y/N): "):
        return
    if basics.already_waiting(kite, exchange, symbol):  # may have been placed while you were reading
        return
    guard()  # again: prices and circuits may have moved while you were reading
    try:
        result = kite.write("orders", "place", *flags(**order))
    except KiteError as e:
        print(f"❌ Entry not confirmed: {e}")
        if e.unknown:
            print("It may have been placed. Check `kite orders list` before trying again.")
        return
    print(f"\n✅ Entry order placed: {result['order_id']}")
    if amo:
        from .. import recover

        recover.remember_entry(kite, result["order_id"],
                               dict(target=target, trigger=trigger, limit=limit, sl_type=sl_type))
        print(f"⏳ {basics.MAGENTA}AMO Entry order placed.{basics.RESET}")
        print("After it fills, start the program again (or use Track entry order) to add "
              "the stop-loss and target.")
        return
    wait_and_protect(kite, result["order_id"], target, trigger, limit, sl_type)

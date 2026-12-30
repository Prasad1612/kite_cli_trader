"""Kill switch: cancel waiting orders and close running positions.

Order of work matters. Waiting orders are cancelled and confirmed FIRST, then positions
are read again, then closed. Otherwise a leftover stop-loss or target could fill after
the close and open a reverse position.
"""
from ..trading.auto import store
from ..trading.orders import basics
from ..ui import common as ui
from ..core.kite import KiteError, flags


def key(item):
    return item["exchange"], item["tradingsymbol"], item.get("product")


def waiting(kite):
    return [o for o in kite.read("orders", "list")
            if o["status"] != "COMPLETE" and not basics.dead(o)]


def running(kite):
    """Open positions. A negative CNC position is a sale of holdings, so it is left alone."""
    return [p for p in kite.read("portfolio", "positions")["net"]
            if p["quantity"] and not (p.get("product") == "CNC" and p["quantity"] < 0)]


def triggers(kite):
    if not kite.live:
        return []  # the paper account has no GTT
    try:
        return [g for g in kite.read("gtt", "list") or [] if g.get("status") == "active"]
    except KiteError as e:
        print(f"⚠️  Could not read GTT triggers: {e}")
        return []


def ask(kite, rows):
    """The command: ALL, O, P, row numbers or "" for back. Clickable in a real terminal."""
    title = "🚨 KILL SWITCH " + ("(LIVE)" if kite.live else "(paper)")
    header = f"{'No':>2}  {'Type':<13} {'Symbol':<22} {'Side':<5} {'Qty':>6} {'P&L ₹':>11}  Status"
    lines = [f"{i:>2}  {kind:<13} {r['tradingsymbol']:<22} "
             f"{r.get('transaction_type') or ('LONG' if r['quantity'] > 0 else 'SHORT'):<5} "
             f"{abs(r['quantity']):>6} "
             f"{(format(r['pnl'], '+,.2f') if r.get('pnl') is not None else '-'):>11}  "
             f"{r.get('status') or 'RUNNING'}"
             for i, (kind, r) in enumerate(rows, 1)]
    if ui.interactive():
        from ..ui import panel

        buttons = [("KILL ALL", "ALL", "danger"), ("Cancel orders (O)", "O", "button"),
                   ("Close positions (P)", "P", "button"), ("Ticked rows", None, "button"),
                   ("Back", "", "button")]
        return panel.show(title, header, lines, buttons, ui.mouse)
    print("\n".join(["", title, header, *lines]))
    print("\nALL = cancel every waiting order AND close every position"
          "\nO   = cancel all waiting orders only"
          "\nP   = close all positions (their waiting orders are cancelled too)"
          "\n1,3 = only these rows          Enter = back")
    return input("🚨 Select: ")


def choose(kite, pending, open_positions):
    """Returns (orders to cancel, positions to close), or None to go back."""
    rows = [("Waiting order", o) for o in pending] + [("Position", p) for p in open_positions]
    text = ask(kite, rows).strip().upper()
    if not text:
        return None
    if text == "ALL":
        return pending, open_positions
    if text == "O":
        return pending, []
    if text == "P":
        picked_orders, picked = [], open_positions
    else:
        numbers = [int(n) for n in text.split(",")]
        if not all(0 < n <= len(rows) for n in numbers):
            raise ValueError("no such row")
        chosen = [rows[n - 1] for n in sorted(set(numbers))]
        picked_orders = [r for kind, r in chosen if kind == "Waiting order"]
        picked = [r for kind, r in chosen if kind == "Position"]
    closing = {key(p) for p in picked}
    extra = [o for o in pending if key(o) in closing and o not in picked_orders]
    return picked_orders + extra, picked


def cancel(kite, order):
    """True once the order can no longer fill."""
    label = f"{order['transaction_type']} {order['tradingsymbol']} ({order['order_id']})"
    try:
        kite.write("orders", "cancel", *flags(
            order_id=order["order_id"], variety=order.get("variety", "regular"),
            parent_order_id=order.get("parent_order_id")))
    except KiteError as e:
        print(f"⚠️  Cancel {label}: {e}")  # it may have just filled, so check below
    try:
        for _ in range(10):
            latest = basics.latest(kite, order["order_id"])
            if basics.dead(latest) or latest["status"] == "COMPLETE":
                print(f"🚫 {label}: {latest['status']}")
                return True
            basics.time.sleep(1)
    except KiteError as e:
        print(f"⚠️  Cannot read {label}: {e}")
    print(f"!!! {label} IS NOT CONFIRMED CANCELLED.")
    return False


def close(kite, position):
    """Send one market order against the position. Returns its ID, or None."""
    side = "SELL" if position["quantity"] > 0 else "BUY"
    quantity, symbol = abs(position["quantity"]), position["tradingsymbol"]
    try:
        result = kite.write("orders", "place", *flags(
            exchange=position["exchange"], tradingsymbol=symbol, transaction_type=side,
            quantity=quantity, product=position["product"], order_type="MARKET",
            market_protection=-1))
    except KiteError as e:
        print(f"!!! {symbol} NOT CLOSED: {e}")
        if e.unknown:
            print("It may have reached the exchange. Check orders before trying again.")
        return None
    print(f"📤 Close sent: {side} {quantity} {symbol} ({result['order_id']})")
    return result["order_id"]


def confirm_closes(kite, sent):
    """Report what really happened to each closing order."""
    for _ in range(10):
        try:
            state = [basics.latest(kite, order_id) for order_id in sent]
        except KiteError as e:
            print(f"!!! Cannot confirm the closing orders: {e}")
            return
        if all(o["status"] == "COMPLETE" or basics.dead(o) for o in state):
            break
        basics.time.sleep(1)
    for order_id, o in zip(sent, state):
        if o["status"] == "COMPLETE":
            print(f"✅ {o['tradingsymbol']} closed.")
        else:
            print(f"!!! {o['tradingsymbol']} NOT closed yet: {o['status']} "
                  f"{o.get('status_message') or ''} (order {order_id})")


def record_results(kite, sent, closing):
    """Count the saved trades this kill closed towards the loss limits."""
    from . import limits
    from ..market import charges
    from ..trading import recover  # here, because they import this module

    closes = {}  # key -> [close order, quantity not yet given to a trade]
    for order_id in sent:
        o = basics.latest(kite, order_id)
        if o["status"] == "COMPLETE":
            closes[key(o)] = [o, o["filled_quantity"]]
    for path in (store.state_path(kite), recover.path(kite)):
        for t in store.load(path).get("trades", []):
            plan = t["plan"]
            item = (plan["exchange"], plan["symbol"], plan["product"])
            if t["state"] not in ("open", "closing") or item not in closing:
                continue
            order, available = closes.get(item, (None, 0))
            if not available:
                print(f"!!! {plan['symbol']}: result NOT added to the loss limits. When it has "
                      "closed, add it by hand under Loss limits.")
                continue
            legs = t.get("old", []) + [basics.latest(kite, t[k]) for k in ("sl_id", "target_id")
                                       if t.get(k)]
            legs = [o for o in legs if o["filled_quantity"]]
            done = sum(o["filled_quantity"] for o in legs)
            take = min(max(t["qty"] - done, 0), available)
            closes[item][1] -= take
            if take:
                legs.append(dict(order, filled_quantity=take))
            sign = 1 if plan["side"] == "BUY" else -1
            value = sum(o["average_price"] * o["filled_quantity"] for o in legs)
            pnl = (value - t["price"] * (done + take)) * sign
            if kite.charges and legs:
                entry = dict(order, order_id=None, order_type="LIMIT", transaction_type=plan["side"])
                totals = charges.fetch(kite, [charges.leg(entry, t["price"], done + take),
                                              *map(charges.leg, legs)])
                pnl -= sum(totals or [])
            limits.record(kite, t["entry_id"], pnl)
            print(f"🧾 {plan['symbol']} ₹{pnl:+.2f} added to the loss limits.")


def run(kite):
    """Returns the (exchange, symbol, product) sent for closing, or None if nothing was done."""
    ui.hold = True
    try:
        pending, open_positions, gtt = waiting(kite), running(kite), triggers(kite)
        if not (pending or open_positions or gtt):
            print("✅ Nothing is waiting and no position is open.")
            return None
        try:
            selected = choose(kite, pending, open_positions) if pending or open_positions else ([], [])
        except ValueError:  # a typo must not end the live screen that called this
            print("❌ Type ALL, O, P or row numbers like 1,3. Nothing was cancelled or closed. "
                  "Press K to try again.")
            return None
        if selected is None:
            return None
        to_cancel, to_close = selected
        delete_gtt = bool(gtt) and input(
            f"⚠️  Also delete {len(gtt)} active GTT trigger(s)? They may be protecting your "
            "holdings. (Y/N): ").strip().upper() == "Y"
        if not (to_cancel or to_close or delete_gtt):
            return None
        closing = {key(p) for p in to_close}
        if any(key(o) not in closing for o in to_cancel):
            print("⚠️  Some cancelled orders may be stop-losses. Positions you do not close "
                  "can be left unprotected.")
        if to_close and not basics.market_open():
            print("!!! Market looks CLOSED. Closing orders may be rejected AFTER the stop-losses "
                  "are cancelled, leaving positions unprotected.")
        mode = "LIVE" if kite.live else "PAPER"
        if not basics.ask(f"🚨 {mode}: cancel {len(to_cancel)} order(s) and close "
                          f"{len(to_close)} position(s) NOW? (Y/N): "):
            print("❌ Kill switch not used.")
            return None


        try:
            store.halt_today(kite, "kill switch used")
        except (OSError, ValueError, KeyError) as e:  # bookkeeping must never stop the kill
            print(f"!!! Could not tell Auto Trader to stop ({e}). Close it yourself.")
        stuck = {key(o) for o in to_cancel if not cancel(kite, o)}
        if delete_gtt:
            for g in gtt:
                try:
                    kite.write("gtt", "delete", *flags(trigger_id=g["id"]))
                    print(f"🚫 GTT {g['id']} deleted.")
                except KiteError as e:
                    print(f"!!! GTT {g['id']} not deleted: {e}")

        sent, closed_keys = [], set()
        if closing:
            for position in running(kite):  # read again: an exit may have filled meanwhile
                if key(position) not in closing:
                    continue
                if key(position) in stuck:
                    print(f"!!! {position['tradingsymbol']} left open: its order is still live. "
                          "Run the kill switch again.")
                    continue
                order_id = close(kite, position)
                if order_id:
                    sent.append(order_id)
                closed_keys.add(key(position))  # even if unconfirmed: never add exits to it
        if sent:
            confirm_closes(kite, sent)
        try:
            record_results(kite, sent, closed_keys)
        except Exception as e:  # bookkeeping must never stop or undo the kill
            print(f"!!! Loss limits not updated ({e}). Add the result by hand under Loss limits.")
        print("🚨 Kill switch finished. Check positions and orders in Kite.")
        return closed_keys | (closing - stuck)
    except KiteError as e:
        print(f"!!! Kill switch could not finish: {e}\nAct in the Kite app or website now.")
        return None

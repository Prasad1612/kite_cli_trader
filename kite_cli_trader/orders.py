"""Entry order, then stop-loss + target, then cancel whichever did not fill."""
import json
import math
import time
from datetime import datetime, time as clock, timedelta, timezone

from . import charges, ui
from .kite import KiteError, flags

IST = timezone(timedelta(hours=5, minutes=30))
POLL_SECONDS = 3
GREEN, RED, MAGENTA, RESET = "\033[92m", "\033[91m", "\033[95m", "\033[0m"


def ask(prompt):
    return input(prompt).strip().upper() == "Y"


def market_open():
    """Weekday 09:15-15:30 IST. Exchange holidays are not known here."""
    now = datetime.now(IST)
    return now.weekday() < 5 and clock(9, 15) <= now.time() < clock(15, 30)


def show_login(kite):
    profile = kite.read("user", "profile")
    print(f"✅ Logged in as: 🧔 {profile.get('user_name')} ({profile.get('user_id')})")


def confirm_amo():
    """Returns True for AMO, False if the market is open, None to cancel."""
    if market_open():
        return False
    print("\n" + "=" * 50)
    print(f"        ❌ Market is currently {RED}CLOSED{RESET} ❌")
    print("=" * 50 + "\n")
    while True:
        answer = input(f"⚠️  Do you want to place {GREEN}AMO Order{RESET} ? (Y/N): ").strip().upper()
        if answer == "Y":
            print("✅ Proceeding with AMO entry order only...")
            return True
        if answer == "N":
            print("❌ Cancelled by user due to market closure.")
            return None
        print("❌ Invalid input. Please enter Y or N.")


def print_summary(exchange, product, side, symbol, quantity, price, kind,
                  target, sl_type, trigger, limit, required, available, costs=None):
    profit = abs(target - price) * quantity
    loss = abs(price - trigger) * quantity
    percent = lambda amount: amount / required * 100 if required else 0
    side_colour = GREEN if side == "BUY" else RED
    print("\n📋 Order Summary:")
    print("━" * 18 + "\n")
    print(f"💰 Available: ₹{available:.2f} | Required: ₹{required:.2f}")
    print(f"\n🏢 Exchange : {exchange} | MIS/CNC: {product} | B/S: {side_colour}{side}{RESET}")
    print(f"\n🪙  Symbol : {symbol} | Qty: {quantity}")
    print(f"📈 Entry  : ₹{price} ({kind})")
    print(f"🎯 Target : ₹{target}")
    print(f"🛑 SL Type: {sl_type} | Trigger: ₹{trigger}"
          + (f" | Limit: ₹{limit}" if sl_type == "SL" else ""))
    print(f"\n💰 Capital Used  : ₹{required:.2f}")
    print(f"📈 Target Profit : {GREEN} ₹{profit:.2f} ({percent(profit):.2f}%) {RESET}")
    print(f"📉 Max Loss      : {RED} ₹{loss:.2f} ({percent(loss):.2f}%) {RESET}")
    print(f"\n⚖️  Risk:Reward   : {profit / loss:.2f} : 1")
    if costs:
        win, lose = profit - costs[0], loss + costs[1]
        print(f"\n🧮 Charges       : ₹{costs[0]:.2f} at target | ₹{costs[1]:.2f} at stop-loss")
        print(f"📈 Net Profit    : {GREEN if win > 0 else RED} ₹{win:.2f} ({percent(win):.2f}%) {RESET}")
        print(f"📉 Net Loss      : {RED} ₹{lose:.2f} ({percent(lose):.2f}%) {RESET}")
        print(f"⚖️  Net R:R       : {win / lose:.2f} : 1")
        print("ℹ️  Charges are Kite's estimate. Slippage is not included.")
    else:
        print("ℹ️  Before charges and slippage.")


def dead(order):
    return order["status"] == "REJECTED" or order["status"].startswith("CANCELLED")


def latest(kite, order_id):
    return kite.read("orders", "get", str(order_id))[-1]


def poll(kite, order_id):
    """Like latest(), but waits out network and session errors."""
    while True:
        try:
            return latest(kite, order_id)
        except KiteError as e:
            print(f"🔁 Cannot read order {order_id}: {e}")
            print("Retrying. If the session expired, run `kite auth login` in another terminal.")
            time.sleep(30)


def check_prices(side, entry, target, trigger, limit, sl_type):
    """Reject plans whose prices are on the wrong side of each other."""
    sign = 1 if side == "BUY" else -1
    if sl_type not in ("SL", "SL-M"):
        raise ValueError("sl_type must be SL or SL-M")
    if not all(math.isfinite(p) and p > 0 for p in (entry, target, trigger)):
        raise ValueError("prices must be positive numbers")
    if not sign * trigger < sign * entry < sign * target:
        order = "stop < entry < target" if side == "BUY" else "target < entry < stop"
        raise ValueError(f"for a {side}, prices must satisfy {order}")
    if sl_type == "SL" and not (limit > 0 and sign * limit <= sign * trigger):
        raise ValueError("stop_loss_limit is on the wrong side of stop_loss_trigger")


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
    ids = {}
    for name, order in (("stop-loss", stop), ("target", dict(base, order_type="LIMIT", price=target))):
        try:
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
    monitor(kite, ids["target"], ids["stop-loss"], filled.get("average_price"))


def cancel_other(kite, order_id, name):
    try:
        kite.write("orders", "cancel", *flags(order_id=order_id))
        for _ in range(10):
            order = latest(kite, order_id)
            if dead(order):
                if order["filled_quantity"]:
                    print(f"!!! {name} had also filled {order['filled_quantity']}. Check your positions.")
                else:
                    print(f"🚫 {name} cancelled.")
                return
            if order["status"] == "COMPLETE":
                break
            time.sleep(1)
    except KiteError as e:
        print(f"Cancel error: {e}")
    print(f"!!! {name} {order_id} IS NOT CONFIRMED CANCELLED. Check orders and positions now.")


def monitor(kite, target_id, sl_id, entry_price=None):
    ui.hold = True
    print("\n📡 Monitoring SL/Target... Keep this window open. Ctrl+C stops monitoring, NOT the orders.")
    total, warned = None, set()
    try:
        while True:
            legs = {"Target": (target_id, poll(kite, target_id)),
                    "Stop-loss": (sl_id, poll(kite, sl_id))}
            (_, t), (_, s) = legs["Target"], legs["Stop-loss"]
            total = total or max(t["quantity"], s["quantity"])
            done = t["filled_quantity"] + s["filled_quantity"]
            for name, other in (("Target", "Stop-loss"), ("Stop-loss", "Target")):
                if legs[name][1]["status"] == "COMPLETE":
                    print(f"\n{'🎯🎯' if name == 'Target' else '🛑🛑'} {name} Hit.")
                    other_id, order = legs[other]
                    if order["status"] == "COMPLETE":
                        print("!!! BOTH exits filled. You may hold a reverse position.")
                    elif not dead(order):
                        cancel_other(kite, other_id, other)
                    if done < total:
                        print(f"!!! Only {done} of {total} exited. Check positions.")
                    if entry_price:  # read again: the other leg may have filled while cancelling
                        charges.result(kite, entry_price,
                                       [poll(kite, target_id), poll(kite, sl_id)])
                    return
            for name, (order_id, order) in legs.items():
                if dead(order):
                    if name not in warned:
                        warned.add(name)
                        print(f"\n!!! {name} {order['status']}: {order.get('status_message') or ''}")
                        if name == "Stop-loss":
                            print("!!! YOU HAVE NO STOP-LOSS. Act in Kite now.")
                    continue
                # Shrink this leg if the other one partly filled.
                wanted = order["filled_quantity"] + total - done
                if total > done and order["quantity"] > wanted:
                    try:
                        kite.write("orders", "modify", *flags(order_id=order_id, quantity=wanted))
                        print(f"✂️  {name} quantity reduced to {wanted}.")
                    except KiteError as e:
                        print(f"!!! Could not reduce {name}: {e}")
            if dead(t) and dead(s):
                print("Both exit orders are gone. Check your positions.")
                return
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print(f"\nStopped. Target {target_id} and stop-loss {sl_id} were NOT cancelled.")
        print("Resume with Bracket Orders > Track SL / target.")


def wait_for_entry(kite, order_id):
    """Return the order once nothing more can fill, or None if nothing filled."""
    ui.hold = True
    print(f"⌛ Waiting for entry {order_id}. Ctrl+C stops waiting; the order stays live.")
    seen = 0
    try:
        while True:
            order = poll(kite, order_id)
            if order["status"] == "COMPLETE" or dead(order):
                break
            if order["filled_quantity"] > seen:
                seen = order["filled_quantity"]
                print(f"!!! Partly filled ({seen}). No exits until the entry completes or is cancelled.")
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print("\nStopped. NO stop-loss or target exists. Use Track entry order to resume.")
        return None
    if order["filled_quantity"] == 0:
        print(f"Entry {order['status']}: {order.get('status_message') or ''}")
        return None
    print(f"✅ Entry Order filled: {order['filled_quantity']} @ {order['average_price']}")
    return order


def track_entry(kite, order_id):
    target = float(input("🎯 Target Price: "))
    trigger = float(input("🛑 Stop Loss Trigger Price: "))
    sl_type = input("🛑 Stop Loss Type (SL or SL-M): ").strip().upper()
    limit = float(input("🛑 Stop Loss Limit: ")) if sl_type == "SL" else 0
    order = latest(kite, order_id)
    price = order["average_price"] or order["price"] or ltp(kite, order["exchange"], order["tradingsymbol"])
    check_prices(order["transaction_type"], price, target, trigger, limit, sl_type)
    if not ask("Exits already placed for this entry would be duplicated. Continue? (Y/N): "):
        return
    filled = wait_for_entry(kite, order_id)
    if filled:
        place_exits(kite, filled, target, trigger, limit, sl_type)


def ltp(kite, exchange, symbol):
    key = f"{exchange}:{symbol}"
    return kite.read("market", "ltp", key)[key]["last_price"]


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

    price = float(plan["entry_price"]) if kind == "LIMIT" else ltp(kite, exchange, symbol)
    target, trigger = float(plan["target_price"]), float(plan["stop_loss_trigger"])
    limit = float(plan.get("stop_loss_limit") or 0)
    check_prices(side, price, target, trigger, limit, sl_type)

    ui.hold = True  # everything from here on is worth reading
    positions = kite.read("portfolio", "positions")["net"]
    if any(p["tradingsymbol"] == symbol and p["exchange"] == exchange and p["quantity"]
           for p in positions):
        print(f"❌ Existing open position in {symbol}. Not placing.")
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
    print_summary(exchange, product, side, symbol, quantity, price, kind,
                  target, sl_type, trigger, limit, required, available, costs)
    if required > available:
        if kite.live:
            print("❌ Not enough margin.")
            return
        print("⚠️  Not enough margin for this live. Paper trade can still run.")
    note = "" if kite.live else " 🧪 PAPER order, nothing goes to Kite"
    if not ask(f"\n✅ Proceed with order?{note} (Y/N): "):
        print("❌ Cancelled by user.")
        ui.hold = False
        return
    try:
        result = kite.write("orders", "place", *flags(**order))
    except KiteError as e:
        print(f"❌ Entry not confirmed: {e}")
        if e.unknown:
            print("It may have been placed. Check `kite orders list` before trying again.")
        return
    print(f"\n✅ Entry order placed: {result['order_id']}")
    if amo:
        print(f"⏳ {MAGENTA}AMO Entry order placed.{RESET}")
        print("After it fills, use Track entry order to add the stop-loss and target.")
        return
    filled = wait_for_entry(kite, result["order_id"])
    if filled:
        place_exits(kite, filled, target, trigger, limit, sl_type)

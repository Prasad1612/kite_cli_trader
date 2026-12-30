"""Entry order, then stop-loss + target, then cancel whichever did not fill."""
import json
import math
import time
from datetime import datetime, time as clock, timedelta, timezone

from . import charges, holidays, instruments, keys, killswitch, limits, ui
from .kite import KiteError, flags

IST = timezone(timedelta(hours=5, minutes=30))
POLL_SECONDS = 3
GAP_EXIT_PERCENT = 1.0  # SL limit not filling and price this far past it: exit at market
AUDIT_SECONDS = 30  # how often SL / target quantity is compared with the open position
GREEN, RED, MAGENTA, RESET = "\033[92m", "\033[91m", "\033[95m", "\033[0m"


def ask(prompt):
    return input(prompt).strip().upper() == "Y"


def market_open():
    """09:15-15:30 IST on a trading day (see holidays.py)."""
    now = datetime.now(IST)
    return holidays.trading_day(now.date()) and clock(9, 15) <= now.time() < clock(15, 30)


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
    failures = 0
    while True:
        try:
            return latest(kite, order_id)
        except KiteError as e:
            print(f"🔁 Cannot read order {order_id}: {e}")
            print("Retrying. If the session expired, run `kite auth login` in another terminal.")
            failures += 1
            if failures == 3:
                print(f"!!! Cannot read order {order_id}. Nothing is being watched until this works.")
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
    from . import recover  # here, because recover imports this module

    recover.remember(kite, filled, target, trigger, limit, sl_type)  # before sending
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
        recover.update(kite, filled["order_id"],
                       **{"sl_id" if name == "stop-loss" else "target_id": ids[name]})
    monitor(kite, ids["target"], ids["stop-loss"], filled.get("average_price"))


def live_order(order):
    return order["status"] != "COMPLETE" and not dead(order)


def new_price(label, current):
    """Ask for a price. Enter keeps the current one."""
    text = input(f"✏️  {label} [{current}] (Enter to keep): ").strip()
    value = float(text) if text else float(current)
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"{label} must be a positive number")
    return value


def send_change(kite, order, action="modify", **changes):
    """Confirm, make sure the order can still change, then send."""
    text = ", ".join(f"{k} {v}" for k, v in changes.items() if k != "market_protection")
    mode = "LIVE" if kite.live else "PAPER"
    if not ask(f"⚠️  {mode}: {action} order {order['order_id']} {text}? (Y/N): "):
        print("Nothing changed.")
        return False
    if order.get("exchange"):
        instruments.check(kite, order["exchange"], order["tradingsymbol"], changes.get("quantity"),
                          price=changes.get("price"), trigger=changes.get("trigger_price"))
    now = latest(kite, order["order_id"])  # it may have filled while you were typing
    if not live_order(now):
        print(f"Too late: the order is already {now['status']}.")
        return False
    kite.write("orders", action, *flags(order_id=order["order_id"],
                                        variety=now.get("variety", "regular"),
                                        parent_order_id=now.get("parent_order_id"), **changes))
    print(f"✅ {action.title()} request sent.")
    return True


def ask_plan(plan, entry, side):
    """New target / stop-loss for an entry that has not filled. Nothing is sent yet."""
    new = dict(plan)
    new["target"] = new_price("Target", plan["target"])
    new["trigger"] = new_price("Stop-loss trigger", plan["trigger"])
    if plan["sl_type"] == "SL":
        new["limit"] = new_price("Stop-loss limit", plan["limit"])
    check_prices(side, entry, new["target"], new["trigger"], new["limit"], new["sl_type"])
    return new


def modify_entry(kite, order_id, plan):
    order = latest(kite, order_id)
    if not live_order(order):
        return
    symbol, side = order["tradingsymbol"], order["transaction_type"]
    limit_order = order.get("order_type") == "LIMIT"
    options = (["Change price", "Change to MARKET (fill now)"] if limit_order else []) + [
        "Change quantity", "Change target / stop-loss", "Cancel entry order"]
    index = ui.choose("Modify entry", options)
    if index is None:
        return
    choice = options[index]
    price = order.get("price") or ltp(kite, order["exchange"], symbol)
    if choice == "Change price":
        price = new_price("Entry price", price)
        try:
            check_prices(side, price, plan["target"], plan["trigger"], plan["limit"],
                         plan["sl_type"])
            new = plan
        except ValueError as e:
            print(f"⚠️  New entry does not fit the target / stop-loss ({e}). Enter new ones.")
            new = ask_plan(plan, price, side)
        instruments.check(kite, order["exchange"], symbol, target=new["target"],
                          trigger=new["trigger"], limit=new["limit"])
        if send_change(kite, order, price=price):
            plan.update(new)
    elif choice.startswith("Change to MARKET"):
        last = ltp(kite, order["exchange"], symbol)
        check_prices(side, last, plan["target"], plan["trigger"], plan["limit"], plan["sl_type"])
        send_change(kite, order, order_type="MARKET", market_protection=-1)
    elif choice == "Change quantity":
        text = input(f"✏️  Quantity [{order['quantity']}]: ").strip()
        if text:
            if int(text) <= order["filled_quantity"]:
                raise ValueError("quantity must be more than what has already filled")
            send_change(kite, order, quantity=int(text))
    elif choice == "Change target / stop-loss":
        new = ask_plan(plan, price, side)
        instruments.check(kite, order["exchange"], symbol, target=new["target"],
                          trigger=new["trigger"], limit=new["limit"])
        plan.update(new)
        print("✅ Saved. These are placed after the entry fills.")
    else:
        send_change(kite, order, "cancel")


def modify_exit(kite, target_id, sl_id):
    index = ui.choose("Modify exit", ["Stop-loss", "Target"])
    if index is None:
        return
    order = latest(kite, sl_id if index == 0 else target_id)
    other = latest(kite, target_id if index == 0 else sl_id)
    if not live_order(order) or other["status"] == "COMPLETE":
        print("An exit has already filled or been cancelled. Nothing to modify.")
        return
    last = ltp(kite, order["exchange"], order["tradingsymbol"])
    sign = 1 if order["transaction_type"] == "SELL" else -1  # 1 = closing a long
    print(f"💹 Last price: ₹{last}")
    if index == 1:
        price = new_price("Target", order["price"])
        if sign * price <= sign * last:
            print("⚠️  This target is already reached, so it will fill immediately.")
        send_change(kite, order, price=price)
        return
    changes = {}
    if order["order_type"] == "SL" and order["status"] == "OPEN":  # already triggered
        changes["price"] = new_price("Stop-loss limit", order["price"])
    else:
        trigger = new_price("Stop-loss trigger", order["trigger_price"])
        if sign * trigger >= sign * last:
            raise ValueError(f"trigger must be {'below' if sign > 0 else 'above'} "
                             f"the last price {last}")
        changes["trigger_price"] = trigger
        if order["order_type"] == "SL":
            limit = new_price("Stop-loss limit", order["price"])
            if sign * limit > sign * trigger:
                raise ValueError("stop-loss limit is on the wrong side of the trigger")
            changes["price"] = limit
    send_change(kite, order, **changes)


def key_menu(kite, pressed, modify):
    """Handle M or K while waiting. Returns what the kill switch closed, else None."""
    if pressed not in ("m", "k"):
        return None
    print("\n⏸️  Screen updates are paused until you finish here.")
    closed = None
    try:
        if pressed == "k":
            closed = killswitch.run(kite)
        else:
            modify()
    except (KiteError, ValueError) as e:
        print(f"❌ {e}")
    print("▶️  Watching again.  M = modify | K = kill switch")
    return closed


def still_held(kite, order):
    """How much of a filled entry is still an open position."""
    for p in kite.read("portfolio", "positions")["net"]:
        if (killswitch.key(p) == killswitch.key(order)
                and (p["quantity"] > 0) == (order["transaction_type"] == "BUY")):
            return min(abs(p["quantity"]), order["filled_quantity"])
    return 0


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


def held_now(kite, exit_order, quantity):
    """How much of `quantity` is still open, or None if that cannot be told.
    CNC is left out: shares move to holdings, so a missing position proves nothing."""
    if exit_order.get("product") not in ("MIS", "NRML") or not exit_order.get("exchange"):
        return None
    entry = dict(exit_order, filled_quantity=quantity,
                 transaction_type="BUY" if exit_order["transaction_type"] == "SELL" else "SELL")
    try:
        return still_held(kite, entry)
    except KiteError:
        return None


def audit(kite, memo, legs, remaining):
    """Every 30 s, make the live exits in `legs` cover the open position.

    A mismatch is read a second time, 5 s later, because positions can lag behind a fill.
    Returns (quantity now covered, position) after a change, else None. CNC positions move
    to holdings, so for CNC the exits are matched to what the trade still has to exit.
    """
    moment = time.monotonic()
    if moment < memo.setdefault("next", moment + AUDIT_SECONDS):
        return None
    memo["next"] = moment + AUDIT_SECONDS
    live = [o for o in legs if live_order(o)]
    if not live:
        return None
    wanted, row, first = remaining, None, live[0]
    try:
        if first.get("product") in ("MIS", "NRML"):
            sign = 1 if first["transaction_type"] == "SELL" else -1
            row = next((p for p in kite.read("portfolio", "positions")["net"]
                        if killswitch.key(p) == killswitch.key(first)), None)
            wanted = sign * row["quantity"] if row else 0
            if wanted <= 0:
                return None  # closed: the closed-outside check handles that
            ours = {o["order_id"] for o in legs}
            if wanted > remaining and any(
                    o["order_id"] not in ours and killswitch.key(o) == killswitch.key(first)
                    and o["transaction_type"] == first["transaction_type"]
                    for o in killswitch.waiting(kite)):
                print(f"!!! {first['tradingsymbol']}: position is bigger than this trade and has "
                      "other exit orders, so SL / target are not increased. Check it in Kite.")
                wanted = remaining
    except KiteError as e:
        print(f"⚠️  Quantity check skipped: {e}")
        return None
    wrong = [o for o in live if o["quantity"] - o["filled_quantity"] != wanted]
    if not wrong:
        memo.pop("seen", None)
        return None
    seen = (wanted, sum(o["filled_quantity"] for o in legs))
    if memo.get("seen") != seen:
        memo.update(seen=seen, next=moment + 5)
        return None
    del memo["seen"]
    for o in wrong:
        try:
            kite.write("orders", "modify", *flags(order_id=o["order_id"],
                                                  quantity=o["filled_quantity"] + wanted))
            print(f"🔧 {o['tradingsymbol']} {o['order_type']} exit: open quantity "
                  f"{o['quantity'] - o['filled_quantity']} → {wanted}")
        except KiteError as e:
            print(f"!!! {o['tradingsymbol']}: could not change exit {o['order_id']} to "
                  f"{wanted}: {e}")
    return wanted, row


def book_result(kite, sl_id, entry_price, exits):
    """Show the finished trade and count it towards the loss limits."""
    from . import recover

    pnl = charges.result(kite, entry_price, exits)
    if pnl is not None:
        key = recover.entry_of(kite, sl_id) or sl_id
        recover.safely(limits.record, kite, key, pnl)


def gap_exit(kite, target_id, sl_id, total, entry_price):
    """Price ran past the stop-loss limit: cancel both exits, then close at market.

    Returns False if nothing was touched, so the caller keeps watching. The market order
    is sent only after both cancels are confirmed, and is never sent twice.
    """
    legs = [poll(kite, target_id), poll(kite, sl_id)]
    stop = legs[1]
    left = total - sum(o["filled_quantity"] for o in legs)
    before = held_now(kite, stop, left)
    cnc = stop.get("product") == "CNC"
    if left <= 0 or (not cnc and not before):
        return False  # filled already, closed by hand, or positions unreadable
    print(f"\n🚨 Price is {GAP_EXIT_PERCENT}% or more past the stop-loss limit. "
          "Exiting at market.\a")
    if not cnc:
        try:
            rows = kite.read("portfolio", "positions")["net"]
        except KiteError:
            rows = []
        extra = sum(abs(p["quantity"]) for p in rows
                    if killswitch.key(p) == killswitch.key(stop)) - before
        if extra > 0:
            print(f"!!! {stop['tradingsymbol']}: {extra} more than this trade is open. That part "
                  "is NOT closed here. Check it in Kite.")
    # target first: if that cancel fails, the stop-loss is still in place
    for order_id, name in ((target_id, "Target"), (sl_id, "Stop-loss")):
        if live_order(poll(kite, order_id)):
            cancel_other(kite, order_id, name)
        if live_order(poll(kite, order_id)):
            print(f"!!! {name} is still live, so NO market order is sent. Act in Kite now.")
            return False
    legs = [poll(kite, target_id), poll(kite, sl_id)]
    left = total - sum(o["filled_quantity"] for o in legs)
    if not cnc:  # the position may have changed while cancelling
        after = held_now(kite, stop, left)
        left = min(left, before if after is None else after)
    if left > 0:
        position = dict(exchange=stop["exchange"], tradingsymbol=stop["tradingsymbol"],
                        product=stop["product"],
                        quantity=left if stop["transaction_type"] == "SELL" else -left)
        order_id = killswitch.close(kite, position)
        if not order_id:
            print("!!! Position is OPEN with NO stop-loss. Act in Kite now.")
            return True
        killswitch.confirm_closes(kite, [order_id])
        legs.append(poll(kite, order_id))
    if entry_price:
        book_result(kite, sl_id, entry_price, legs)
    return True


def monitor(kite, target_id, sl_id, entry_price=None):
    """Watch the two exits. Once they are dealt with, the trade is forgotten."""
    from . import background, recover

    with background.paused(), recover.watching(kite, recover.entry_of(kite, sl_id)):
        if watch_exits(kite, target_id, sl_id, entry_price):
            recover.forget(kite, sl_id=sl_id)


def watch_exits(kite, target_id, sl_id, entry_price=None):
    """True when there is nothing left to watch, None if you stopped it."""
    ui.hold = True
    print("\n📡 Monitoring SL/Target... Keep this window open. Ctrl+C stops monitoring, NOT the orders.")
    print("⌨️   M = modify SL / target | K = kill switch")
    total, warned, closed, missing, memo = None, set(), set(), 0, {}
    try:
        while True:
            legs = {"Target": (target_id, poll(kite, target_id)),
                    "Stop-loss": (sl_id, poll(kite, sl_id))}
            (_, t), (_, s) = legs["Target"], legs["Stop-loss"]
            total = total or max(t["quantity"], s["quantity"])
            done = t["filled_quantity"] + s["filled_quantity"]
            if t.get("exchange") and killswitch.key(t) in closed \
                    and not live_order(t) and not live_order(s):
                print("Position handled by the kill switch. Monitoring stopped. "
                      "If it says NOT closed above, act in Kite now.")
                return True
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
                        book_result(kite, sl_id, entry_price,
                                    [poll(kite, target_id), poll(kite, sl_id)])
                    return True
            # Closed by hand? The entry order stays COMPLETE, so look at the position.
            held = held_now(kite, s, total - done) if total > done else None
            missing = missing + 1 if held is not None and held < total - done else 0
            if missing >= 2:  # twice, in case positions lag behind a fill
                fresh = [poll(kite, target_id), poll(kite, sl_id)]
                if sum(o["filled_quantity"] for o in fresh) != done:
                    missing = 0  # it was an exit filling, not you
                    continue
                if not held:
                    print("\n!!! Position was closed outside the program. Cancelling both exits.")
                    for name, order in zip(("Target", "Stop-loss"), fresh):
                        if live_order(order):
                            cancel_other(kite, order["order_id"], name)
                    return True
                print(f"\n!!! Position partly closed outside the program. {held} left.")
                total, missing = done + held, 0
            if s.get("order_type") == "SL" and s["status"] == "OPEN":  # triggered, unfilled
                try:
                    last = ltp(kite, s["exchange"], s["tradingsymbol"])
                except KiteError:
                    last = None
                sign = 1 if s["transaction_type"] == "SELL" else -1
                past = sign * (s["price"] - last) / s["price"] * 100 if last else 0
                if past >= GAP_EXIT_PERCENT:
                    try:
                        exited = gap_exit(kite, target_id, sl_id, total, entry_price)
                    except KeyboardInterrupt:
                        print("\n!!! Stopped during the market exit. Orders may be cancelled. "
                              "Check orders and positions now.")
                        return
                    if exited:
                        return True
                    if "stuck" not in warned:
                        warned.add("stuck")
                        print(f"\n!!! STOP-LOSS NOT FILLING at ₹{last} and no market exit was "
                              "sent. Check orders and positions now.\a")
                elif past > 0 and "gap" not in warned:
                    warned.add("gap")
                    print(f"\n!!! STOP-LOSS NOT FILLING: price ₹{last} jumped past the limit "
                          f"₹{s['price']}. Market exit at {GAP_EXIT_PERCENT}% past it.\a")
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
                return True
            changed = audit(kite, memo, [t, s], total - done)
            if changed:
                wanted, row = changed
                if wanted > total - done and entry_price and row and row.get("average_price"):
                    entry_price = row["average_price"]  # includes what was added by hand
                total = done + wanted
            pressed = keys.wait(POLL_SECONDS)
            closed |= key_menu(kite, pressed,
                               lambda: modify_exit(kite, target_id, sl_id)) or set()
    except KeyboardInterrupt:
        print(f"\nStopped. Target {target_id} and stop-loss {sl_id} were NOT cancelled.")
        print("Resume with Manual Order > Track SL / target.")


def wait_for_entry(kite, order_id, plan=None):
    """Return the order once nothing more can fill, or None if there is nothing to protect.
    `plan` (target, trigger, limit, sl_type) can be edited while waiting."""
    ui.hold = True
    print(f"⌛ Waiting for entry {order_id}. Ctrl+C stops waiting; the order stays live.")
    print("⌨️   M = modify / cancel entry | K = kill switch" if plan else "")
    seen, closed, killed = 0, set(), False
    try:
        while True:
            order = poll(kite, order_id)
            if order["status"] == "COMPLETE" or dead(order):
                break
            if order["filled_quantity"] > seen:
                seen = order["filled_quantity"]
                print(f"!!! Partly filled ({seen}). No exits until the entry completes or is cancelled.")
            pressed = keys.wait(POLL_SECONDS)
            result = key_menu(kite, pressed, lambda: modify_entry(kite, order_id, plan))
            if result is not None:
                closed, killed = closed | result, True
    except KeyboardInterrupt:
        print("\nStopped. NO stop-loss or target exists. Use Track entry order to resume.")
        return None
    if order["filled_quantity"] == 0:
        print(f"Entry {order['status']}: {order.get('status_message') or ''}")
        return None
    print(f"✅ Entry Order filled: {order['filled_quantity']} @ {order['average_price']}")
    if killed and killswitch.key(order) in closed:
        print("Kill switch handled this position, so no stop-loss or target is placed. "
              "If it says NOT closed above, act in Kite now.")
        return None
    if killed or dead(order):  # make sure the position still exists before adding exits
        try:
            held = still_held(kite, order)
        except KiteError as e:
            print(f"!!! Cannot read positions: {e}\n!!! {order['filled_quantity']} filled, "
                  "and there is NO stop-loss. Act in Kite now.")
            return None
        if not held:
            print("!!! No open position found, so no exits are placed. Check Kite.")
            return None
        if killed and not ask(f"Place stop-loss + target for the {held} still open? (Y/N): "):
            print("!!! This position has NO stop-loss.")
            return None
        order = dict(order, filled_quantity=held)
    return order


def track_entry(kite, order_id):
    target = float(input("🎯 Target Price: "))
    trigger = float(input("🛑 Stop Loss Trigger Price: "))
    sl_type = input("🛑 Stop Loss Type (SL or SL-M): ").strip().upper()
    limit = float(input("🛑 Stop Loss Limit: ")) if sl_type == "SL" else 0
    order = latest(kite, order_id)
    price = order["average_price"] or order["price"] or ltp(kite, order["exchange"], order["tradingsymbol"])
    check_prices(order["transaction_type"], price, target, trigger, limit, sl_type)
    instruments.check(kite, order["exchange"], order["tradingsymbol"], target=target,
                      trigger=trigger, limit=limit)
    exit_side = "SELL" if order["transaction_type"] == "BUY" else "BUY"
    exits = [o for o in waiting_for(kite, order["exchange"], order["tradingsymbol"])
             if o["transaction_type"] == exit_side and o.get("product") == order.get("product")]
    if exits:
        print("❌ Exit orders are already waiting: "
              + ", ".join(f"{o['order_type']} {o['order_id']}" for o in exits)
              + ". Use Track SL / target.")
        return
    if not ask("Exits already placed for this entry would be duplicated. Continue? (Y/N): "):
        return
    order = latest(kite, order_id)
    if (order["status"] == "COMPLETE" and order.get("product") in ("MIS", "NRML")
            and not still_held(kite, order)):
        print("!!! That position is already closed, so no stop-loss or target is placed.")
        return
    wait_and_protect(kite, order_id, target, trigger, limit, sl_type)


def wait_and_protect(kite, order_id, target, trigger, limit, sl_type):
    from . import recover

    plan = dict(target=target, trigger=trigger, limit=limit, sl_type=sl_type)
    with recover.watching(kite, order_id):
        recover.remember_entry(kite, order_id, plan)  # a restart then finishes the job
        filled = wait_for_entry(kite, order_id, plan)
        if filled:
            place_exits(kite, filled, plan["target"], plan["trigger"], plan["limit"], sl_type)
        else:
            recover.forget_unfilled(kite, order_id)


def ltp(kite, exchange, symbol):
    key = f"{exchange}:{symbol}"
    return kite.read("market", "ltp", key)[key]["last_price"]


def waiting_for(kite, exchange, symbol):
    """Orders still waiting at the exchange for this instrument."""
    return [o for o in killswitch.waiting(kite)
            if (o["exchange"], o["tradingsymbol"]) == (exchange, symbol)]


def already_waiting(kite, exchange, symbol):
    found = waiting_for(kite, exchange, symbol)
    for o in found:
        print(f"❌ Waiting order {o['order_id']}: {o['transaction_type']} {o['quantity']} "
              f"{symbol} ({o['status']}). Not placing a duplicate.")
    return bool(found)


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

    instruments.check(kite, exchange, symbol, quantity,
                      entry_price=price if kind == "LIMIT" else 0, target_price=target,
                      stop_loss_trigger=trigger, stop_loss_limit=limit if sl_type == "SL" else 0)

    ui.hold = True  # everything from here on is worth reading
    positions = kite.read("portfolio", "positions")["net"]
    if any(p["tradingsymbol"] == symbol and p["exchange"] == exchange and p["quantity"]
           for p in positions):
        print(f"❌ Existing open position in {symbol}. Not placing.")
        return
    if already_waiting(kite, exchange, symbol):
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
    ui.console.print(ui.Text("📊 Risk:Reward bar : ") + ui.rr_bar(price, trigger, target, width=20))
    note = "" if kite.live else " 🧪 PAPER order, nothing goes to Kite"
    stop = limit if sl_type == "SL" else trigger
    over = limits.warnings(kite, abs(price - stop) * quantity, price * quantity)
    if over:  # one clear click instead of the usual Y/N
        go = limits.allow(over)
    else:
        go = ask(f"\n✅ Proceed with order?{note} (Y/N): ")
    if not go:
        print("❌ Cancelled by user.")
        ui.hold = False
        return
    done = [o for o in kite.read("orders", "list")
            if o["status"] == "COMPLETE" and (o["exchange"], o["tradingsymbol"]) == (exchange, symbol)
            and (o["transaction_type"], o["quantity"], o["product"]) == (side, quantity, product)]
    if done and not ask(f"⚠️  The same order already filled today ({done[-1]['order_id']}). "
                        "Place it again? (Y/N): "):
        return
    if already_waiting(kite, exchange, symbol):  # may have been placed while you were reading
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
        from . import recover

        recover.remember_entry(kite, result["order_id"],
                               dict(target=target, trigger=trigger, limit=limit, sl_type=sl_type))
        print(f"⏳ {MAGENTA}AMO Entry order placed.{RESET}")
        print("After it fills, start the program again (or use Track entry order) to add "
              "the stop-loss and target.")
        return
    wait_and_protect(kite, result["order_id"], target, trigger, limit, sl_type)

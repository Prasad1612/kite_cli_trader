"""Watch the stop-loss and target until the trade is over."""
import time
from . import basics, editing
from ...market import charges
from ...safety import killswitch, limits
from ...ui import common as ui, keys  # noqa: F401 (tests patch keys.wait here)
from ...core.kite import KiteError, flags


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
            order = basics.latest(kite, order_id)
            if basics.dead(order):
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
    if moment < memo.setdefault("next", moment + basics.AUDIT_SECONDS):
        return None
    memo["next"] = moment + basics.AUDIT_SECONDS
    live = [o for o in legs if basics.live_order(o)]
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


def book_result(kite, sl_id, entry_price, exits, view=None):
    """Show the finished trade and count it towards the loss limits."""
    from .. import recover

    if view:
        view.close()  # the result table goes to the normal terminal
    pnl = charges.result(kite, entry_price, exits)
    if pnl is not None:
        key = recover.entry_of(kite, sl_id) or sl_id
        recover.safely(limits.record, kite, key, pnl)


def gap_exit(kite, target_id, sl_id, total, entry_price, view=None):
    """Price ran past the stop-loss limit: cancel both exits, then close at market.

    Returns False if nothing was touched, so the caller keeps watching. The market order
    is sent only after both cancels are confirmed, and is never sent twice.
    """
    legs = [basics.poll(kite, target_id), basics.poll(kite, sl_id)]
    stop = legs[1]
    left = total - sum(o["filled_quantity"] for o in legs)
    before = held_now(kite, stop, left)
    cnc = stop.get("product") == "CNC"
    if left <= 0 or (not cnc and not before):
        return False  # filled already, closed by hand, or positions unreadable
    print(f"\n🚨 Price is {basics.GAP_EXIT_PERCENT}% or more past the stop-loss limit. "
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
        if basics.live_order(basics.poll(kite, order_id)):
            cancel_other(kite, order_id, name)
        if basics.live_order(basics.poll(kite, order_id)):
            print(f"!!! {name} is still live, so NO market order is sent. Act in Kite now.")
            return False
    legs = [basics.poll(kite, target_id), basics.poll(kite, sl_id)]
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
        legs.append(basics.poll(kite, order_id))
    if entry_price:
        book_result(kite, sl_id, entry_price, legs, view)
    return True


def monitor(kite, target_id, sl_id, entry_price=None):
    """Watch the two exits. Once they are dealt with, the trade is forgotten."""
    from .. import background, recover

    with background.paused(), recover.watching(kite, recover.entry_of(kite, sl_id)):
        if watch_exits(kite, target_id, sl_id, entry_price):
            recover.forget(kite, sl_id=sl_id)


def draw(kite, view, target, stop, total, entry_price):
    """Put the trade on the live board."""
    exchange, symbol = stop.get("exchange"), stop.get("tradingsymbol")
    if not exchange:
        return
    try:
        last = basics.ltp(kite, exchange, symbol)
    except KiteError:
        last = None
    view.show("open", symbol, "BUY" if stop["transaction_type"] == "SELL" else "SELL",
              total - target["filled_quantity"] - stop["filled_quantity"], entry_price,
              target.get("price"), stop.get("trigger_price"), last,
              None if basics.dead(stop) else stop["order_id"],
              None if basics.dead(target) else target["order_id"])


def watch_exits(kite, target_id, sl_id, entry_price=None):
    """True when there is nothing left to watch, None if you stopped it."""
    from ...ui import manual  # here, because the screen imports modules that import this one

    view = manual.View(kite)
    try:
        return follow_exits(kite, view, target_id, sl_id, entry_price)
    except KeyboardInterrupt:
        view.close()
        print(f"\nStopped. Target {target_id} and stop-loss {sl_id} were NOT cancelled.")
        print("Resume with Manual Order > Track SL / target.")
    finally:
        view.close()


def follow_exits(kite, view, target_id, sl_id, entry_price):
    ui.hold = True
    print("\n📡 Monitoring SL/Target... Keep this window open. Ctrl+C stops monitoring, NOT the orders.")
    print("⌨️   M = modify SL / target | K = kill switch")
    total, warned, closed, missing, memo = None, set(), set(), 0, {}
    while True:
        legs = {"Target": (target_id, basics.poll(kite, target_id)),
                "Stop-loss": (sl_id, basics.poll(kite, sl_id))}
        (_, t), (_, s) = legs["Target"], legs["Stop-loss"]
        total = total or max(t["quantity"], s["quantity"])
        done = t["filled_quantity"] + s["filled_quantity"]
        if t.get("exchange") and killswitch.key(t) in closed \
                and not basics.live_order(t) and not basics.live_order(s):
            print("Position handled by the kill switch. Monitoring stopped. "
                  "If it says NOT closed above, act in Kite now.")
            return True
        for name, other in (("Target", "Stop-loss"), ("Stop-loss", "Target")):
            if legs[name][1]["status"] == "COMPLETE":
                print(f"\n{'🎯🎯' if name == 'Target' else '🛑🛑'} {name} Hit.")
                other_id, order = legs[other]
                if order["status"] == "COMPLETE":
                    print("!!! BOTH exits filled. You may hold a reverse position.")
                elif not basics.dead(order):
                    cancel_other(kite, other_id, other)
                if done < total:
                    print(f"!!! Only {done} of {total} exited. Check positions.")
                if entry_price:  # read again: the other leg may have filled while cancelling
                    book_result(kite, sl_id, entry_price,
                                [basics.poll(kite, target_id), basics.poll(kite, sl_id)], view)
                return True
        # Closed by hand? The entry order stays COMPLETE, so look at the position.
        held = held_now(kite, s, total - done) if total > done else None
        missing = missing + 1 if held is not None and held < total - done else 0
        if missing >= 2:  # twice, in case positions lag behind a fill
            fresh = [basics.poll(kite, target_id), basics.poll(kite, sl_id)]
            if sum(o["filled_quantity"] for o in fresh) != done:
                missing = 0  # it was an exit filling, not you
                continue
            if not held:
                print("\n!!! Position was closed outside the program. Cancelling both exits.")
                for name, order in zip(("Target", "Stop-loss"), fresh):
                    if basics.live_order(order):
                        cancel_other(kite, order["order_id"], name)
                return True
            print(f"\n!!! Position partly closed outside the program. {held} left.")
            total, missing = done + held, 0
        if s.get("order_type") == "SL" and s["status"] == "OPEN":  # triggered, unfilled
            try:
                last = basics.ltp(kite, s["exchange"], s["tradingsymbol"])
            except KiteError:
                last = None
            sign = 1 if s["transaction_type"] == "SELL" else -1
            past = sign * (s["price"] - last) / s["price"] * 100 if last else 0
            if past >= basics.GAP_EXIT_PERCENT:
                try:
                    exited = gap_exit(kite, target_id, sl_id, total, entry_price, view)
                except KeyboardInterrupt:
                    view.close()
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
                      f"₹{s['price']}. Market exit at {basics.GAP_EXIT_PERCENT}% past it.\a")
        for name, (order_id, order) in legs.items():
            if basics.dead(order):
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
        if basics.dead(t) and basics.dead(s):
            print("Both exit orders are gone. Check your positions.")
            return True
        changed = audit(kite, memo, [t, s], total - done)
        if changed:
            wanted, row = changed
            if wanted > total - done and entry_price and row and row.get("average_price"):
                entry_price = row["average_price"]  # includes what was added by hand
            total = done + wanted
        draw(kite, view, t, s, total, entry_price)
        pressed = view.wait(basics.POLL_SECONDS)
        if pressed in ("m", "k"):
            with view.paused():
                closed |= editing.key_menu(kite, pressed,
                                   lambda: editing.modify_exit(kite, target_id, sl_id)) or set()

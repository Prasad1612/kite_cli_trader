"""Change an entry or exit order while it is waiting (the M key)."""
import math
from . import basics
from ...market import instruments
from ...safety import circuit, killswitch
from ...ui import common as ui
from ...core.kite import KiteError, flags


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
    if not basics.ask(f"⚠️  {mode}: {action} order {order['order_id']} {text}? (Y/N): "):
        print("Nothing changed.")
        return False
    if order.get("exchange"):
        instruments.check(kite, order["exchange"], order["tradingsymbol"], changes.get("quantity"),
                          price=changes.get("price"), trigger=changes.get("trigger_price"))
        if action != "cancel":  # cancelling is never blocked
            circuit.check(kite, order["exchange"], order["tradingsymbol"],
                          {"Price": changes.get("price"), "Trigger": changes.get("trigger_price")},
                          quantity=changes.get("quantity"))
    now = basics.latest(kite, order["order_id"])  # it may have filled while you were typing
    if not basics.live_order(now):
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
    basics.check_prices(side, entry, new["target"], new["trigger"], new["limit"], new["sl_type"])
    return new


def levels(plan, entry=0):
    return {"Entry": entry, "Target": plan["target"], "Stop-loss trigger": plan["trigger"],
            "Stop-loss limit": plan["limit"] if plan["sl_type"] == "SL" else 0}


def modify_entry(kite, order_id, plan):
    order = basics.latest(kite, order_id)
    if not basics.live_order(order):
        return
    symbol, side = order["tradingsymbol"], order["transaction_type"]
    limit_order = order.get("order_type") == "LIMIT"
    options = (["Change price", "Change to MARKET (fill now)"] if limit_order else []) + [
        "Change quantity", "Change target / stop-loss", "Cancel entry order"]
    index = ui.choose("Modify entry", options)
    if index is None:
        return
    choice = options[index]
    price = order.get("price") or basics.ltp(kite, order["exchange"], symbol)
    if choice == "Change price":
        price = new_price("Entry price", price)
        try:
            basics.check_prices(side, price, plan["target"], plan["trigger"], plan["limit"],
                         plan["sl_type"])
            new = plan
        except ValueError as e:
            print(f"⚠️  New entry does not fit the target / stop-loss ({e}). Enter new ones.")
            new = ask_plan(plan, price, side)
        instruments.check(kite, order["exchange"], symbol, target=new["target"],
                          trigger=new["trigger"], limit=new["limit"])
        circuit.check(kite, order["exchange"], symbol, levels(new, price), entry=True)
        if send_change(kite, order, price=price):
            plan.update(new)
    elif choice.startswith("Change to MARKET"):
        last = basics.ltp(kite, order["exchange"], symbol)
        basics.check_prices(side, last, plan["target"], plan["trigger"], plan["limit"], plan["sl_type"])
        circuit.check(kite, order["exchange"], symbol, levels(plan), entry=True,
                      quantity=order["quantity"])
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
        circuit.check(kite, order["exchange"], symbol, levels(new))
        plan.update(new)
        print("✅ Saved. These are placed after the entry fills.")
    else:
        send_change(kite, order, "cancel")


def modify_exit(kite, target_id, sl_id):
    index = ui.choose("Modify exit", ["Stop-loss", "Target"])
    if index is None:
        return
    order = basics.latest(kite, sl_id if index == 0 else target_id)
    other = basics.latest(kite, target_id if index == 0 else sl_id)
    if not basics.live_order(order) or other["status"] == "COMPLETE":
        print("An exit has already filled or been cancelled. Nothing to modify.")
        return
    last = basics.ltp(kite, order["exchange"], order["tradingsymbol"])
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

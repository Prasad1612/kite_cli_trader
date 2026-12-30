"""Brokerage and taxes from `kite margins charges`, and the P&L after them.

Kite's calculator prices one order at a time, so two Zerodha rules are applied here:
a CNC buy and sell of the same stock on the same day is charged as intraday, and
shares sold from your demat account cost a DP charge (not part of the calculator).

Switched by CHARGES in kite_cli.py. A failure here only hides the figure; it never
interrupts an order or the monitoring of one.
"""
import json

from ..ui.common import money, table


DP_CHARGE = 15.34  # ₹13 + GST, once per stock per day you sell delivery shares


def leg(order, price=None, quantity=None):
    """One executed (or planned) order, in the form Kite's calculator takes."""
    return dict(order_id=str(order.get("order_id") or "estimate"),
                exchange=order["exchange"], tradingsymbol=order["tradingsymbol"],
                transaction_type=order["transaction_type"],
                variety=order.get("variety") or "regular", product=order["product"],
                order_type=order.get("order_type") or "LIMIT",
                quantity=quantity or order.get("filled_quantity") or order["quantity"],
                average_price=price or order["average_price"],
                day=str(order.get("order_timestamp") or "")[:10])


def split_cnc(legs):
    """[(leg number, order to price)] and the DP charge of each leg.

    The part of a CNC order matched by the opposite side on the same day is priced as MIS."""
    groups = {}
    for i, one in enumerate(legs):
        if one["product"] == "CNC":
            key = (one["day"], one["exchange"], one["tradingsymbol"])
            groups.setdefault(key, {"BUY": [], "SELL": []})[one["transaction_type"]].append(i)
    intraday, dp = {}, [0.0] * len(legs)
    for (_, exchange, _), sides in groups.items():
        bought, sold = (sum(legs[i]["quantity"] for i in sides[s]) for s in ("BUY", "SELL"))
        for side in sides.values():
            matched = min(bought, sold)
            for i in side:
                intraday[i] = min(matched, legs[i]["quantity"])
                matched -= intraday[i]
        if sold > bought and exchange in ("NSE", "BSE"):
            dp[sides["SELL"][0]] = DP_CHARGE
    parts = []
    for i, one in enumerate(legs):
        order = {k: v for k, v in one.items() if k != "day"}
        same_day = intraday.get(i, 0)
        if same_day:
            parts.append((i, dict(order, product="MIS", quantity=same_day)))
        if order["quantity"] > same_day:
            parts.append((i, dict(order, quantity=order["quantity"] - same_day)))
    return parts, dp


def fetch(kite, legs):
    """Charge total for each leg, or None if Kite could not work them out."""
    try:
        parts, totals = split_cnc(legs)
        data = kite.read("margins", "charges", "--input-json",
                         json.dumps([order for _, order in parts]))
        if len(data) != len(parts):
            raise ValueError("unexpected reply")
        for (i, _), row in zip(parts, data):
            totals[i] += float(row["charges"]["total"])
        return totals
    except Exception as e:  # never let a calculator break order handling
        print(f"⚠️  Charges unavailable: {e}")
        return None


def estimate(kite, order, price, target, stop):
    """Charges for the plan, or None: the entry order alone, then the whole trade at
    target and at stop-loss. CNC also gets the figures for exiting on a later day."""
    close = dict(order, transaction_type="SELL" if order["transaction_type"] == "BUY" else "BUY")

    def priced(exit_price, later):
        entry, out = leg(order, price), leg(close, exit_price)
        if later:
            out["day"] = "later"
        return fetch(kite, [entry, out])

    alone = fetch(kite, [leg(order, price)])
    cases = [False, True] if order["product"] == "CNC" else [False]
    trades = [priced(p, later) for later in cases for p in (target, stop)]
    if not alone or not all(trades):
        return
    sums = [sum(t) for t in trades]
    return dict(entry=alone[0], same_day=tuple(sums[:2]), later=tuple(sums[2:]) or None)


def trade(kite, side, entry_price, quantity, exits):
    """Total charges of a finished trade, or None. `side` is the side of the entry."""
    entry = dict(exits[0], order_id=None, order_type="LIMIT", transaction_type=side)
    if entry.get("product") == "CNC" and not entered_that_day(kite, side, exits[0]):
        entry["order_timestamp"] = "earlier"
    totals = fetch(kite, [leg(entry, entry_price, quantity), *map(leg, exits)])
    return totals and sum(totals)


def entered_that_day(kite, side, exit_order):
    """Whether an entry-side order of this stock filled on the day of the exit."""
    def what(o):
        return (o.get("exchange"), o.get("tradingsymbol"), o.get("product"),
                str(o.get("order_timestamp") or "")[:10])

    try:
        return any(o.get("filled_quantity") and o["transaction_type"] == side
                   and what(o) == what(exit_order) for o in kite.read("orders", "list"))
    except Exception:  # unknown: show the higher, delivery figure
        return False


def result(kite, entry_price, exits):
    """Show the finished trade and return its P&L (after charges if on), or None.
    `exits` are the exit orders with anything filled."""
    exits = [o for o in exits if o["filled_quantity"]]
    quantity = sum(o["filled_quantity"] for o in exits)
    if not quantity:
        return
    exit_value = sum(o["average_price"] * o["filled_quantity"] for o in exits)
    side = "BUY" if exits[0]["transaction_type"] == "SELL" else "SELL"  # of the entry
    gross = (exit_value - entry_price * quantity) * (1 if side == "BUY" else -1)
    columns = [">Qty", ">Entry", ">Exit", ">P&L ₹"]
    row = [str(quantity), money(entry_price), money(exit_value / quantity), money(gross, True)]
    if kite.charges:
        total = trade(kite, side, entry_price, quantity, exits)
        if total is not None:
            columns += [">Charges ₹", ">Net P&L ₹"]
            row += [money(total), money(gross - total, True)]
            gross -= total
    table("🧾 Trade result" + ("" if kite.live else " (paper)"), columns, [row])
    return round(gross, 2)


def day_total(kite, orders, pnl):
    """Dashboard: charges on every executed order, and P&L after them."""
    done = [o for o in orders if o.get("filled_quantity")]
    if not (kite.charges and done):
        return
    totals = fetch(kite, [leg(o) for o in done])
    if totals:
        table("🧮 After charges", [">Executed orders", ">Positions P&L ₹", ">Charges ₹", ">Net ₹"],
              [[str(len(done)), money(pnl, True), money(sum(totals)),
                money(pnl - sum(totals), True)]])

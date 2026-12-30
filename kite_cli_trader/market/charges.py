"""Brokerage and taxes from `kite margins charges`, and the P&L after them.

Switched by CHARGES in kite_cli.py. A failure here only hides the figure; it never
interrupts an order or the monitoring of one.
"""
import json

from ..ui.common import money, table


def leg(order, price=None, quantity=None):
    """One executed (or planned) order, in the form Kite's calculator takes."""
    return dict(order_id=str(order.get("order_id") or "estimate"),
                exchange=order["exchange"], tradingsymbol=order["tradingsymbol"],
                transaction_type=order["transaction_type"],
                variety=order.get("variety") or "regular", product=order["product"],
                order_type=order.get("order_type") or "LIMIT",
                quantity=quantity or order.get("filled_quantity") or order["quantity"],
                average_price=price or order["average_price"])


def fetch(kite, legs):
    """Charge total for each leg, or None if Kite could not work them out."""
    try:
        data = kite.read("margins", "charges", "--input-json", json.dumps(legs))
        totals = [float(row["charges"]["total"]) for row in data]
        if len(totals) != len(legs):
            raise ValueError("unexpected reply")
        return totals
    except Exception as e:  # never let a calculator break order handling
        print(f"⚠️  Charges unavailable: {e}")
        return None


def estimate(kite, order, price, target, stop):
    """(charges if the target is hit, charges if the stop is hit), or None."""
    close = dict(order, transaction_type="SELL" if order["transaction_type"] == "BUY" else "BUY")
    totals = fetch(kite, [leg(order, price), leg(close, target), leg(close, stop)])
    return totals and (totals[0] + totals[1], totals[0] + totals[2])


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
        entry = dict(exits[0], order_id=None, order_type="LIMIT", transaction_type=side)
        totals = fetch(kite, [leg(entry, entry_price, quantity), *map(leg, exits)])
        if totals:
            columns += [">Charges ₹", ">Net P&L ₹"]
            row += [money(sum(totals)), money(gross - sum(totals), True)]
            gross -= sum(totals)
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

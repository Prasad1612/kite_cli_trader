"""Funds, holdings, positions and orders on one screen."""
from ..market import charges
from ..ui import common as ui
from ..core.kite import KiteError
from ..ui.common import console, money, table


def funds(kite):
    equity = kite.read("user", "margins").get("equity", {})
    available = equity.get("available", {})
    values = (equity.get("net", 0), available.get("cash", 0), available.get("opening_balance", 0),
              equity.get("utilised", {}).get("debits", 0))
    table("💰 Funds (₹)", [">Net balance", ">Cash", ">Opening", ">Utilised"],
          [[money(v) for v in values]])


def book(title, items):
    rows, total = [], 0
    for r in items:
        qty = r["quantity"] + (r.get("t1_quantity") or 0)  # holdings bought yesterday
        avg, pnl = r.get("average_price") or 0, r.get("pnl") or 0
        invested = abs(avg * qty)
        total += pnl
        rows.append([r["tradingsymbol"], r["exchange"], str(qty), money(avg),
                     money(r.get("last_price") or 0), money(pnl, True),
                     money(pnl / invested * 100 if invested else 0, True)])
    if rows:
        rows.append(["[bold]Total[/]", "", "", "", "", money(total, True), ""])
    table(title, ["Symbol", "Exch", ">Qty", ">Avg", ">LTP", ">P&L ₹", ">P&L %"], rows)


def after_charges(kite):
    if kite.charges:
        positions = kite.read("portfolio", "positions")["net"]
        charges.day_total(kite, kite.read("orders", "list"),
                          sum(p.get("pnl") or 0 for p in positions))


def show_all(kite):
    ui.hold = True
    sections = (
        lambda: funds(kite),
        lambda: book("📈 Holdings", kite.read("portfolio", "holdings")),
        lambda: book("📌 Positions", kite.read("portfolio", "positions")["net"]),
        lambda: order_table(kite.read("orders", "list")),
        lambda: after_charges(kite),
    )
    for section in sections:
        try:
            section()
        except KiteError as e:
            console.print(f"[red]❌ {e}[/]")


def order_table(orders, title="📝 Today's orders"):
    colours = {"COMPLETE": "green", "REJECTED": "red", "CANCELLED": "dim"}
    rows = []
    for i, o in enumerate(orders, 1):
        colour = colours.get(o["status"], "yellow")
        rows.append([str(i), o["tradingsymbol"], o["transaction_type"],
                     f"[{colour}]{o['status']}[/]", str(o["quantity"]),
                     f"trg {money(o['trigger_price'])}"  # SL-M has a trigger, no price
                     if not o["price"] and o.get("trigger_price") else money(o["price"]),
                     o["order_id"]])
    table(title, [">No", "Symbol", "Side", "Status", ">Qty", ">Price", "Order ID"], rows)

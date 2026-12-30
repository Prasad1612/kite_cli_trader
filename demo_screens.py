"""See every screen of the program with made-up data. No login, no orders.

    python demo_screens.py                      all screens, 5 seconds apart (Ctrl+C = stop)
    python demo_screens.py --step               Enter = next, q = quit
    python demo_screens.py --fast               all at once, no gap
    python demo_screens.py 6                    only screen number 6
    python demo_screens.py --list               the screen numbers
"""
import builtins
import os
import sys
import tempfile
import time
import types

from rich.console import Console

from kite_cli_trader.features import dashboard
from kite_cli_trader.market import charges
from kite_cli_trader.safety import killswitch, limits
from kite_cli_trader.trading.orders import summary
from kite_cli_trader.ui import common as ui, live, manual, menus


GAP_SECONDS = 5


def fee(o):
    """Rough Zerodha equity charges for one order. Demo only."""
    value, sell = o["quantity"] * o["average_price"], o["transaction_type"] == "SELL"
    cnc = o["product"] == "CNC"
    brokerage = 0 if cnc else min(20, value * 0.0003)
    exchange = value * 0.0000307 + value * 0.000001  # NSE + SEBI
    stt = value * (0.001 if cnc else 0.00025 if sell else 0)
    stamp = 0 if sell else value * (0.00015 if cnc else 0.00003)
    return round(brokerage + exchange + stt + round(stamp) + (brokerage + exchange) * 0.18, 2)


def order(side, status, kind="LIMIT", price=2100.0, trigger=0, number="P1", symbol="LUPIN"):
    return dict(order_id=number, exchange="NSE", tradingsymbol=symbol, transaction_type=side,
                product="MIS", order_type=kind, quantity=1, price=price, trigger_price=trigger,
                filled_quantity=1 if status == "COMPLETE" else 0, status=status,
                average_price=price if status == "COMPLETE" else 0,
                order_timestamp="2026-12-30 12:49:31")


class DemoKite:
    """Answers like Kite, from fixed data. Nothing is ever sent."""
    live, charges = False, True
    positions = [dict(exchange="NSE", tradingsymbol="LUPIN", product="MIS", quantity=-1,
                      average_price=2100.1, last_price=2096.0, pnl=4.1)]
    orders = [order("SELL", "COMPLETE", price=2100.1),
              order("BUY", "TRIGGER PENDING", "SL-M", 0, 2110.0, "P2"),
              order("BUY", "OPEN", price=2090.0, number="P3")]

    def read(self, *args, **kwargs):
        if args[:2] == ("margins", "charges"):
            import json
            return [{"charges": {"total": fee(o)}} for o in json.loads(args[3])]
        if args[:2] == ("user", "margins"):
            return {"equity": {"net": 103.0, "available": {"cash": 103.0, "opening_balance": 103.0},
                               "utilised": {"debits": 419.04}}}
        if args[:2] == ("portfolio", "positions"):
            return {"net": self.positions}
        if args[:2] == ("portfolio", "holdings"):
            return [dict(tradingsymbol="IDEA", exchange="NSE", quantity=10, average_price=10.2,
                         last_price=10.55, pnl=3.5)]
        if args[:2] == ("orders", "list"):
            return self.orders
        return []

    def write(self, *args):
        raise RuntimeError("the demo never sends anything")


KITE = DemoKite()


# ---------- the screens ----------
def main_menu():
    menus.main_menu(KITE, None)


def submenu(title):
    ui.menu(title, [("", menus.submenus(None)[title])], False)


def order_summary(product, required):
    entry = dict(exchange="NSE", tradingsymbol="LUPIN", transaction_type="SELL", product=product,
                 order_type="MARKET", quantity=1)
    summary.print_summary("NSE", product, "SELL", "LUPIN", 1, 2095.0, "MARKET", 2090.0, "SL-M",
                          2110.0, 0, required, 103.0,
                          charges.estimate(KITE, entry, 2095.0, 2090.0, 2110.0))


def draw(engines, events, key_line=live.KEYS):
    """One full live screen, printed once."""
    screen = live.Screen(engines, key_line)
    screen.events.extend(events)
    screen.live = types.SimpleNamespace(
        console=Console(width=ui.console.width, height=24, color_system=ui.console.color_system))
    screen.live.console.print(screen.render())


def manual_screen(state, last, events, sl="P2", target="P3"):
    view = manual.View(KITE)
    plan = dict(symbol="LUPIN", side="SELL", qty=1, entry=2100.1, target=2090.0, trigger=2110.0)
    view.state["trades"] = [dict(plan=plan, state=state, qty=1, price=2100.1,
                                 sl_id=sl, target_id=target)]
    view.prices = {"LUPIN": last}
    draw([view], events, manual.KEYS)


class DemoAuto:
    label, watch_only = "AUTO TRADER", False
    cfg = dict(max_trades=3)

    def __init__(self, blocked=""):
        def plan(n, symbol, side, entry, target, trigger):
            return dict(id=n, symbol=symbol, side=side, qty=1, entry=entry, target=target,
                        trigger=trigger)

        def trade(state, p, **extra):
            return dict(state=state, plan=p, qty=1, price=p["entry"], **extra)

        self.kite, self.reason = KITE, blocked
        self.plans = [plan(7, "IDEA", "BUY", 10.4, 11.0, 10.2),
                      plan(8, "MRF", "BUY", 1500.0, 1560.0, 1400.0)]
        self.too_risky = {8}
        self.prices = {"LUPIN": 2096.0, "SBIN": 802.0, "TCS": 4100.0, "IDEA": 10.3,
                       "MRF": 1490.0, "ITC": 441.0, "HDFC": 1700.0}
        self.state = dict(taken=3, wins=1, losses=1, used=[], trades=[
            trade("open", plan(1, "LUPIN", "SELL", 2100.1, 2090.0, 2110.0),
                  sl_id="1", target_id="2"),
            trade("entry", plan(2, "SBIN", "BUY", 800.0, 820.0, 790.0)),
            trade("closing", plan(3, "TCS", "BUY", 4090.0, 4150.0, 4060.0)),
            trade("done", plan(4, "ITC", "BUY", 438.0, 445.0, 434.0), pnl=6.4),
            trade("dropped", plan(5, "WIPRO", "BUY", 300.0, 310.0, 295.0)),
            trade("manual", plan(6, "HDFC", "SELL", 1690.0, 1650.0, 1710.0))])

    def blocked(self):
        return self.reason


def trade_result(exit_price):
    charges.result(KITE, 2100.1, [order("BUY", "COMPLETE", price=exit_price, number="P9")])


ENTRY = ["✅ Entry order placed: P1", "⌛ Waiting for entry P1. Ctrl+C stops waiting.",
         "📝 PAPER order waiting at the exchange"]
OPEN = ["✅ Entry Order filled: 1 @ 2100.1", "✅ stop-loss submitted: P2",
        "✅ target submitted: P3"]

SCREENS = [
    ("Main menu", main_menu),
    ("Manual Order menu", lambda: submenu("🎯 Manual Order")),
    ("Orders & GTT menu", lambda: submenu("📝 Orders & GTT")),
    ("Portfolio menu", lambda: submenu("💼 Portfolio & Funds")),
    ("Market Data menu", lambda: submenu("📉 Market Data")),
    ("Watchlists menu", lambda: submenu("⭐ Watchlists")),
    ("Price Alerts menu", lambda: submenu("🔔 Price Alerts")),
    ("Mutual Funds menu", lambda: submenu("🏦 Mutual Funds")),
    ("Account menu", lambda: submenu("🔐 Account & Setup")),
    ("Order summary: intraday (MIS)", lambda: order_summary("MIS", 419.04)),
    ("Order summary: delivery (CNC)", lambda: order_summary("CNC", 0)),
    ("Manual: waiting for entry", lambda: manual_screen("entry", 2098.5, ENTRY, None, None)),
    ("Manual: running in profit", lambda: manual_screen("open", 2094.0, OPEN)),
    ("Manual: running in loss", lambda: manual_screen("open", 2106.0, OPEN)),
    ("Manual: no stop-loss warning", lambda: manual_screen(
        "open", 2103.0, OPEN + ["!!! Stop-loss REJECTED", "!!! YOU HAVE NO STOP-LOSS."],
        sl=None)),
    ("Modify entry choices", lambda: ui.choose("Modify entry", [
        "Change price", "Change to MARKET (fill now)", "Change quantity",
        "Change target / stop-loss", "Cancel entry order"])),
    ("Modify exit choices", lambda: ui.choose("Modify exit", ["Stop-loss", "Target"])),
    ("Trade result: target hit", lambda: trade_result(2090.0)),
    ("Trade result: stop-loss hit", lambda: trade_result(2110.0)),
    ("Auto Trader: every status", lambda: draw([DemoAuto()], [
        "🎉 WIN ITC ₹+6.40", "⚠️  TCS: closing at square-off time",
        "!!! HDFC: CHECK KITE"])),
    ("Auto Trader: no new entries", lambda: draw(
        [DemoAuto("a trade won today")], ["⛔ No new trades today"])),
    ("Kill switch", lambda: killswitch.run(KITE)),
    ("Loss limits", lambda: limits.menu(KITE)),
    ("Loss limit warning", lambda: limits.allow(
        ["This trade risks ₹500.00. The per trade limit is ₹200.00."])),
    ("Dashboard", lambda: dashboard.show_all(KITE)),
]


def back(prompt=""):
    """Answer a screen's prompt with "go back", after showing it."""
    print(prompt)
    return "0" if "number" in prompt else ""


def main(args):
    if "--list" in args:
        for number, (name, _) in enumerate(SCREENS, 1):
            print(f"{number:>2}  {name}")
        return
    wanted = [int(a) for a in args if a.isdigit()]
    step = "--step" in args and sys.stdin.isatty()
    gap = 0 if step or "--fast" in args else GAP_SECONDS
    real_input, interactive = builtins.input, ui.interactive
    folder = os.getcwd()
    with tempfile.TemporaryDirectory() as empty:  # your saved files are not read or changed
        os.chdir(empty)
        try:
            chosen = [(n, s) for n, s in enumerate(SCREENS, 1) if not wanted or n in wanted]
            for count, (number, (name, show)) in enumerate(chosen):
                if count and gap:
                    time.sleep(gap)
                ui.console.print()
                ui.console.rule(f"[bold cyan]{number}. {name}")
                ui.interactive = lambda: False  # plain numbered lists, so nothing waits
                builtins.input = back
                show()
                builtins.input, ui.interactive = real_input, interactive
                if step and real_input("\nEnter = next, q = quit: ").strip().lower() == "q":
                    break
        except KeyboardInterrupt:
            print("\nDemo stopped.")
        finally:
            builtins.input, ui.interactive = real_input, interactive
            os.chdir(folder)


if __name__ == "__main__":
    main(sys.argv[1:])

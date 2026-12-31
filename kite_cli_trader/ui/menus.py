"""Every menu, each feature listed once. Changes are previewed first. With --paper, only watchlists
and simple price alerts can be sent, after a Y/N."""
import json
import os
import shlex

from . import common as ui
from ..features import alerts, commands, dashboard, sheets, watchlists
from ..safety import circuit, killswitch, limits, notify
from ..trading import recover
from ..trading.auto import setup
from ..trading.orders import basics, bracket, monitoring
from ..core.kite import KiteError, flags
from .prompts import Cancel, ask, change, opt, symbol, yes


# ---------- actions that need more than a fixed command ----------
def show(*command, then=lambda: []):
    return lambda kite: kite.show(*command, *then())


def logout(kite):
    if yes("Log out and revoke the saved session?"):
        kite.show("auth", "logout")


def convert(kite):
    args = opt("--exchange", "Exchange", default="NSE")
    args += opt("--tradingsymbol", "Symbol")
    args += opt("--transaction-type", "BUY or SELL", default="BUY")
    args += opt("--position-type", "day or overnight", default="day")
    args += opt("--quantity", "Quantity")
    args += opt("--old-product", "From product", default="MIS")
    args += opt("--new-product", "To product", default="CNC")
    change(kite, "portfolio", "convert", *args)


def gtt_place(kite, two_leg):
    """Single trigger (BUY or SELL), or a two-leg stop-loss + target SELL."""
    name = symbol()
    exchange, tradingsymbol = name.split(":", 1)
    side = "SELL" if two_leg else ask("BUY or SELL", default="SELL").upper()
    quantity = int(ask("Quantity"))
    product = ask("Product", default="CNC").upper()
    labels = ("Stop-loss", "Target") if two_leg else ("Order",)
    triggers, orders = [], []
    for label in labels:
        triggers.append(float(ask(f"{label} trigger price")))
        orders.append(dict(exchange=exchange, tradingsymbol=tradingsymbol, transaction_type=side,
                           quantity=quantity, order_type="LIMIT", product=product,
                           price=float(ask(f"{label} limit price"))))
    last = kite.read("market", "ltp", name)[name]["last_price"]
    if two_leg and not triggers[0] < last < triggers[1]:
        raise ValueError(f"need stop-loss trigger < last price ({last}) < target trigger")
    condition = dict(exchange=exchange, tradingsymbol=tradingsymbol,
                     trigger_values=triggers, last_price=last)
    change(kite, "gtt", "place", "--type", "two-leg" if two_leg else "single",
           "--condition-json", json.dumps(condition), "--orders-json", json.dumps(orders))


def candles(kite):
    name = symbol()
    matches = kite.read("market", "resolve", name)["matches"]
    if not matches:
        raise ValueError(f"instrument not found: {name}")
    match = next((m for m in matches
                  if f"{m.get('exchange')}:{m.get('tradingsymbol')}" == name), matches[0])
    interval = ask("Interval (minute, 5minute, 15minute, 60minute, day)", default="day")
    start, end = ask("From (YYYY-MM-DD)"), ask("To (YYYY-MM-DD)")
    extra = ["--oi"] if yes("Include open interest?") else []
    if match.get("exchange") in ("NFO", "BFO", "MCX", "CDS") and yes("Continuous futures data?"):
        extra.append("--continuous")
    kite.show("historical", "candles", "--instrument-token", str(match["instrument_token"]),
              "--interval", interval, "--from", f"{start} 00:00:00", "--to", f"{end} 23:59:59",
              *extra)


def watchlist_change(action, *labels):
    def run(kite):
        change(kite, "watchlist", action, *[ask(label) for label in labels])
    return run


def manage_orders(kite):
    """Pick an open order by number, then modify or cancel it."""
    live_orders = [o for o in kite.read("orders", "list")
                   if o["status"] != "COMPLETE" and not basics.dead(o)]
    dashboard.order_table(live_orders, "✏️ Open orders")
    order = ui.pick(live_orders, "Order", lambda o: f"{o['transaction_type']} {o['quantity']} "
                    f"{o['tradingsymbol']} {o['status']} ({o['order_id']})")
    if not order:
        return
    index = ui.choose("Order action", ["Modify", "Cancel order"])
    action = "" if index is None else str(index + 1)
    target = dict(order_id=order["order_id"], variety=order.get("variety", "regular"),
                  parent_order_id=order.get("parent_order_id"))
    if action == "1":
        extra = (opt("--quantity", "New quantity (Enter to keep)", optional=True)
                 + opt("--price", "New price (Enter to keep)", optional=True)
                 + opt("--trigger-price", "New trigger (Enter to keep)", optional=True))
        if extra:
            change(kite, "orders", "modify", *flags(**target), *extra)
    elif action == "2":
        change(kite, "orders", "cancel", *flags(**target))


def alert_create(kite, cross=False):
    args = opt("--name", "Alert name") + ["--lhs", symbol()]
    args += opt("--operator", "Operator (>=, <=, >, <, ==)", default=">=")
    if cross:
        args += ["--rhs", symbol("Compare with (EXCHANGE:SYMBOL)")]
        args += opt("--attribute", "Field", default="LastTradedPrice")
        args += opt("--rhs-attribute", "Other field", default="LastTradedPrice")
    else:
        args += opt("--value", "Price")
    change(kite, "alerts", "create", *args)


def alert_actions(kite, alert):
    uuid = alert["uuid"]
    index = ui.choose("Alert action", ["History", "Details", "Modify", "Enable", "Disable", "Delete"])
    action = "" if index is None else str(index + 1)
    if action in ("1", "2"):
        kite.show("alerts", "history" if action == "1" else "get", uuid)
    elif action == "3":
        commands.alert_modify(kite, uuid)
    elif action == "4":
        change(kite, "alerts", "enable", uuid,
               warning="An alert-to-order (ATO) alert can place orders once enabled.")
    elif action == "5":
        change(kite, "alerts", "disable", uuid)
    elif action == "6":
        change(kite, "alerts", "delete", uuid)


def tui(kite):
    if kite.live or yes("The terminal UI can place REAL orders even in paper mode. Open it?"):
        kite.show("tui")


def split(line, windows=os.name == "nt"):
    """Like shlex.split, but Windows paths keep their backslashes."""
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    if windows:
        lexer.escape = ""
    return list(lexer)


def any_command(kite):
    print("Type any command, for example: kite margins basket --file basket.json")
    args = split(ask("Command"))
    if args[:1] == ["kite"]:
        args = args[1:]
    if not args or args[0] == "tui":
        return tui(kite)
    confirm = any(a.startswith("--confirm") for a in args)
    if confirm:
        if not kite.live and not kite.not_money(args):
            print("❌ Paper mode: --confirm is blocked. Restart without --paper to send.")
            return
        if not yes(kite.warning + "This sends a LIVE change. Continue?"):
            return
    if confirm:
        circuit.check_command(kite, args)
    with kite.real_account(confirm):
        kite.show(*args)


# ---------- manual orders ----------
def place(kite, plan):
    basics.show_login(kite)
    # AMO is for live orders only. A paper order simply waits for the market to open.
    amo = basics.confirm_amo() if kite.live else False
    if not kite.live and not basics.market_open():
        print("ℹ️  Market is closed. The paper order will wait for it to open.")
    if amo is None:
        return
    loaders = {"2": sheets.load_file, "3": sheets.load_google}
    while True:
        index = ui.choose("📊 Order Options", ["Use Code Input", "Use CSV/Excel File Input",
                                              "Use Google Sheets Input"])
        if index is None:
            return
        source = str(index + 1)
        if source == "1":
            if not plan:
                print("❌ No order.json in this folder. See the README.")
                continue
            chosen = plan
        else:
            chosen = loaders[source](kite)
            if not chosen:  # Back
                continue
        return bracket.place_bracket(kite, chosen, amo)


def track_entry(kite):
    basics.show_login(kite)
    print("\n📋 Enter Entry Order Details:")
    bracket.track_entry(kite, ask("🔢 Entry Order ID"))


def track_exits(kite):
    basics.show_login(kite)
    print("\n📋 Enter SL/Target Order Details:")
    target_id, sl_id = ask("🎯 Target Order ID"), ask("🛑 Stop Loss Order ID")
    price = ask("Entry price, for the P&L result (Enter to skip)", optional=True)
    monitoring.monitor(kite, target_id, sl_id, float(price) if price else None)


def upgrade(kite):
    release = kite.read("upgrade", "--check")
    print(f"Installed {release.get('installed')} | latest {release.get('latest')}")
    if release.get("update_available") and yes("Install the latest release now?"):
        kite.show("upgrade")


def submenus(order_plan):
    """{title: [(icon, label, hint, action)]}. Each feature appears once."""
    return {
        "🎯 Manual Order": [
            ("🛒", "Place order", "entry + stop-loss + target", lambda k: place(k, order_plan)),
            ("⏳", "Track entry order", "add exits after it fills",
             track_entry),
            ("📡", "Track SL / target", "cancel the other on a fill",
             track_exits),
        ],
        "📝 Orders & GTT": [
            ("📋", "Order book", "today's orders", show("orders", "list")),
            ("🔦", "Filter order book", "by status or symbol", commands.order_book),
            ("🆕", "New single order", "no stop-loss or target", commands.new_order),
            ("🔧", "Modify / cancel", "pick from open orders", manage_orders),
            ("🔎", "Order history", "one order's states",
             show("orders", "get", then=lambda: [ask("Order ID")])),
            ("🤝", "Trades", "today's fills", show("orders", "trades")),
            ("📌", "GTT list", "", show("gtt", "list")),
            ("🔍", "GTT details", "", show("gtt", "get", then=lambda: [ask("Trigger ID")])),
            ("🎯", "New GTT", "single trigger", lambda k: gtt_place(k, False)),
            ("🔰", "New GTT pair", "stop-loss + target", lambda k: gtt_place(k, True)),
            ("📝", "Modify GTT", "triggers, prices, quantity", commands.gtt_modify),
            ("❌", "Delete GTT", "",
             lambda k: change(k, "gtt", "delete", *opt("--trigger-id", "Trigger ID"))),
        ],
        "💼 Portfolio & Funds": [
            ("📊", "Dashboard", "funds, holdings, positions, orders", dashboard.show_all),
            ("🧾", "Summary", "totals and day movers", show("portfolio", "summary")),
            ("📈", "Holdings", "", show("portfolio", "holdings")),
            ("📌", "Positions", "", show("portfolio", "positions")),
            ("🧩", "Grouped positions", "by underlying", commands.positions_grouped),
            ("🏷️", "MTF holdings", "", show("portfolio", "holdings", "--mtf")),
            ("💰", "Margins", "full breakdown", show("user", "margins")),
            ("🧮", "Margin calculator", "from a JSON file", commands.margin_calculator),
            ("🔨", "Auctions", "", show("portfolio", "auctions")),
            ("🔓", "Authorise holdings", "CDSL link", show("portfolio", "authorise")),
            ("🔁", "Convert position", "e.g. MIS to CNC", convert),
        ],
        "📉 Market Data": [
            ("💹", "Last price", "", show("market", "ltp", then=lambda: [symbol()])),
            ("📊", "OHLC", "", show("market", "ohlc", then=lambda: [symbol()])),
            ("📖", "Quote and depth", "", show("market", "quote", then=lambda: [symbol()])),
            ("🔍", "Search instruments", "",
             show("market", "search", then=lambda: [ask("Search text")])),
            ("🧭", "Instrument details", "token and lot size",
             show("market", "resolve", then=lambda: [symbol()])),
            ("📅", "Historical candles", "", candles),
            ("🔗", "Option chain", "expiry, strikes, watch, save", commands.option_chain),
            ("📡", "Live ticks", "mode, limit, timeout, save", commands.stream_ticks),
            ("🖥️", "Live ticks screen", "kite stream tui", commands.stream_screen),
            ("📥", "Download instruments", "JSON file", commands.download_instruments),
            ("🗃️", "Instrument cache", "info, refresh, clear", commands.cache),
        ],
        "⭐ Watchlists": [
            ("📋", "All watchlists", "", show("watchlist", "list")),
            ("👀", "Open one", "", show("watchlist", "show", then=lambda: [ask("Name or ID")])),
            ("➕", "Create", "", watchlist_change("create", "Name")),
            ("📦", "Bulk create", "from CSV or typed symbols", watchlists.bulk_create),
            ("📝", "Rename", "", watchlist_change("rename", "Name or ID", "New name")),
            ("📥", "Add instrument", "", watchlist_change("add", "Name or ID", "EXCHANGE:SYMBOL")),
            ("📤", "Remove instrument", "",
             watchlist_change("remove", "Name or ID", "EXCHANGE:SYMBOL")),
            ("❌", "Delete", "", watchlist_change("delete", "Name or ID")),
        ],
        "🔔 Price Alerts": [
            ("📋", "View and manage", "history, modify, enable, delete", alerts.manage),
            ("🔦", "List by status", "", commands.alerts_by_status),
            ("☑️", "Enable / disable / delete", "tick several", commands.alerts_selected),
            ("➕", "New alert", "price level", alert_create),
            ("🔀", "New comparison alert", "two instruments", lambda k: alert_create(k, cross=True)),
            ("📥", "Bulk create", "from CSV", alerts.bulk_create),
            ("📤", "Export active", "to CSV", alerts.export),
            ("🧹", "Bulk delete", "all, active or disabled", alerts.cleanup),
            ("🔄", "Re-enable all disabled", "", alerts.reactivate),
            ("🧺", "Alert-to-order baskets", "opens terminal UI", tui),
        ],
        "🏦 Mutual Funds": [
            ("📈", "Holdings", "", show("mf", "holdings")),
            ("🔁", "SIPs", "", show("mf", "sips")),
            ("📝", "Orders", "", show("mf", "orders")),
            ("🔍", "Search funds", "", show("mf", "search", then=lambda: [ask("Fund name or ISIN")])),
            ("🔎", "One order", "", show("mf", "order", then=lambda: [ask("Order ID")])),
            ("📚", "Fund list", "first 50", show("mf", "instruments")),
        ],
        "🔐 Account & Setup": [
            ("🔑", "Login", "", show("auth", "login")),
            ("🚪", "Logout", "", logout),
            ("👤", "Profile", "", show("user", "profile")),
            ("🩺", "Health check", "kite doctor", show("doctor")),
            ("📦", "Version and upgrade", "", upgrade),
            ("🔩", "Config", "secrets hidden", show("config", "show")),
            ("📁", "Config file path", "", show("config", "path")),
            ("⌨️", "Shell completions", "Tab-complete kite", commands.completions),
            ("📱", "Test phone alert", "Telegram", notify.test),
            ("❓", "Kite help", "", show("--help")),
        ],
    }


def main_menu(kite, order_plan):
    menus = submenus(order_plan)

    def entry(title, hint):
        icon, label = title.split(" ", 1)
        return icon, label, hint, title

    home = [
        ("START", [entry("🔐 Account & Setup", "login, health, upgrade")]),
        ("TRADE", [("🤖", "Auto Trader", "watch plans, trade by itself", setup.menu),
                   entry("🎯 Manual Order", "entry, stop-loss, target"),
                   entry("📝 Orders & GTT", "book, modify, cancel"),
                   ("📡", "Track open trades", "SL / target live screen",
                    lambda k: recover.run(k, order_plan, from_menu=True))]),
        ("RISK CONTROL", [("🚧", "Loss limits", "per trade, day, week, month", limits.menu),
                          ("🚨", "Kill switch", "press K: cancel and close", killswitch.run)]),
        ("MONITOR", [entry("💼 Portfolio & Funds", "dashboard, holdings"),
                     entry("📉 Market Data", "prices, charts data, options"),
                     entry("⭐ Watchlists", "your lists"),
                     entry("🔔 Price Alerts", "single and bulk")]),
        ("MORE", [entry("🏦 Mutual Funds", "holdings, SIPs"),
                  ("💻", "Terminal UI", "kite tui", tui),
                  ("💬", "Run a command", "any kite command", any_command)]),
    ]
    while True:
        chosen = ui.menu("KITE", home, kite.live, back="Exit", hotkeys={"k": killswitch.run})
        if chosen is None:
            print("👋 Exiting... Have a profitable day!")
            return
        if callable(chosen):
            run(kite, chosen)
            if ui.hold and kite.pause:
                input("\n↩️  Press Enter for the menu...")
            continue
        while True:
            action = ui.menu(chosen, [("", menus[chosen])], kite.live)
            if action is None:
                break
            run(kite, action)
            if ui.hold and kite.pause:
                input("\n↩️  Press Enter for the menu...")


def run(kite, action):
    ui.hold = False
    name = ui.last
    ui.begin(name)
    try:
        action(kite)
    except (Cancel, KeyboardInterrupt):
        print("\n↩️  Cancelled.")
    except (KiteError, ValueError, KeyError, OSError, ImportError) as e:
        print(f"❌ Error: {e}")
        ui.hold = True
    except EOFError:
        raise
    except Exception as e:  # e.g. a Google Sheets error: show it, keep the menu running
        print(f"!!! ❌ Unexpected error, stopped ({type(e).__name__}): {e}")
        ui.hold = True
    if ui.hold:
        ui.end(name)

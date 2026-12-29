"""Every menu, each feature listed once. Changes are previewed first, and never sent with --paper."""
import json
import shlex

from . import alerts, dashboard, orders, sheets, ui
from .kite import KiteError, flags


class Cancel(Exception):
    pass


def ask(label, default=None, optional=False):
    value = input(f"✏️  {label}" + (f" [{default}]" if default else "") + ": ").strip()
    value = value or default
    if not value and not optional:
        raise Cancel
    return value


def yes(label):
    return input(f"⚠️  {label} (Y/N): ").strip().upper() == "Y"


def opt(flag, label, **kwargs):
    value = ask(label, **kwargs)
    return [flag, value] if value else []


def symbol(label="Instrument (EXCHANGE:SYMBOL)"):
    return ask(label, default="NSE:INFY").upper()


def change(kite, *args, warning=None):
    """Preview with the CLI's dry run, then confirm before sending."""
    if kite.paper and args[0] == "orders":
        if yes("Apply to the PAPER order?"):
            kite.write(*args)
            print("✅ Paper order updated.")
        return
    if kite.show(*args, "--dry-run") != 0 or not kite.live:
        return
    if yes((warning + " " if warning else "") + "Send this LIVE?"):
        kite.show(*args, "--confirm")  # never retried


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
    interval = ask("Interval (minute, 5minute, 15minute, 60minute, day)", default="day")
    start, end = ask("From (YYYY-MM-DD)"), ask("To (YYYY-MM-DD)")
    kite.show("historical", "candles", "--instrument-token", str(matches[0]["instrument_token"]),
              "--interval", interval, "--from", f"{start} 00:00:00", "--to", f"{end} 23:59:59")


def watchlist_change(action, *labels):
    def run(kite):
        change(kite, "watchlist", action, *[ask(label) for label in labels])
    return run


def manage_orders(kite):
    """Pick an open order by number, then modify or cancel it."""
    live_orders = [o for o in kite.read("orders", "list")
                   if o["status"] != "COMPLETE" and not orders.dead(o)]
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
        extra = (opt("--name", "New name (Enter to keep)", optional=True)
                 + opt("--operator", "New operator (Enter to keep)", optional=True)
                 + opt("--value", "New price (Enter to keep)", optional=True))
        if extra:
            change(kite, "alerts", "modify", uuid, *extra)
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


def any_command(kite):
    print("Type any command, for example: kite margins basket --file basket.json")
    args = shlex.split(ask("Command"))
    if args[:1] == ["kite"]:
        args = args[1:]
    if not args or args[0] == "tui":
        return tui(kite)
    if any(a.startswith("--confirm") for a in args):
        if not kite.live:
            print("❌ Paper mode: --confirm is blocked. Restart without --paper to send.")
            return
        if not yes("This sends a LIVE change. Continue?"):
            return
    kite.show(*args)


# ---------- bracket orders ----------
def place(kite, plan):
    orders.show_login(kite)
    # AMO is for live orders only. A paper order simply waits for the market to open.
    amo = orders.confirm_amo() if kite.live else False
    if not kite.live and not orders.market_open():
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
        return orders.place_bracket(kite, chosen, amo)


def track_entry(kite):
    orders.show_login(kite)
    print("\n📋 Enter Entry Order Details:")
    orders.track_entry(kite, ask("🔢 Entry Order ID"))


def track_exits(kite):
    orders.show_login(kite)
    print("\n📋 Enter SL/Target Order Details:")
    target_id, sl_id = ask("🎯 Target Order ID"), ask("🛑 Stop Loss Order ID")
    price = ask("Entry price, for the P&L result (Enter to skip)", optional=True)
    orders.monitor(kite, target_id, sl_id, float(price) if price else None)


def upgrade(kite):
    kite.show("upgrade", "--check")
    if yes("Install the latest release now?"):
        kite.show("upgrade")


def submenus(order_plan):
    """{title: [(icon, label, hint, action)]}. Each feature appears once."""
    return {
        "🎯 Bracket Orders": [
            ("🛒", "Place order", "entry + stop-loss + target", lambda k: place(k, order_plan)),
            ("⏳", "Track entry order", "add exits after it fills",
             track_entry),
            ("📡", "Track SL / target", "cancel the other on a fill",
             track_exits),
        ],
        "📝 Orders & GTT": [
            ("📋", "Order book", "today's orders", show("orders", "list")),
            ("🔧", "Modify / cancel", "pick from open orders", manage_orders),
            ("🔎", "Order history", "one order's states",
             show("orders", "get", then=lambda: [ask("Order ID")])),
            ("🤝", "Trades", "today's fills", show("orders", "trades")),
            ("📌", "GTT list", "", show("gtt", "list")),
            ("🔍", "GTT details", "", show("gtt", "get", then=lambda: [ask("Trigger ID")])),
            ("🎯", "New GTT", "single trigger", lambda k: gtt_place(k, False)),
            ("🔰", "New GTT pair", "stop-loss + target", lambda k: gtt_place(k, True)),
            ("❌", "Delete GTT", "",
             lambda k: change(k, "gtt", "delete", *opt("--trigger-id", "Trigger ID"))),
        ],
        "💼 Portfolio & Funds": [
            ("📊", "Dashboard", "funds, holdings, positions, orders", dashboard.show_all),
            ("🧾", "Summary", "totals and day movers", show("portfolio", "summary")),
            ("📈", "Holdings", "", show("portfolio", "holdings")),
            ("📌", "Positions", "", show("portfolio", "positions")),
            ("💰", "Margins", "full breakdown", show("user", "margins")),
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
            ("🔗", "Option chain", "",
             show("options", "chain", then=lambda: [ask("Underlying", default="NIFTY")])),
            ("📡", "Live ticks", "10 ticks or 30 s", show("stream", "ticks", then=lambda: [symbol()])),
            ("🔄", "Refresh instruments", "local cache", show("market", "cache", "refresh")),
        ],
        "⭐ Watchlists": [
            ("📋", "All watchlists", "", show("watchlist", "list")),
            ("👀", "Open one", "", show("watchlist", "show", then=lambda: [ask("Name or ID")])),
            ("➕", "Create", "", watchlist_change("create", "Name")),
            ("📝", "Rename", "", watchlist_change("rename", "Name or ID", "New name")),
            ("📥", "Add instrument", "", watchlist_change("add", "Name or ID", "EXCHANGE:SYMBOL")),
            ("📤", "Remove instrument", "",
             watchlist_change("remove", "Name or ID", "EXCHANGE:SYMBOL")),
            ("❌", "Delete", "", watchlist_change("delete", "Name or ID")),
        ],
        "🔔 Price Alerts": [
            ("📋", "View and manage", "history, modify, enable, delete", alerts.manage),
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
        ],
        "🔐 Account & Setup": [
            ("🔑", "Login", "", show("auth", "login")),
            ("🚪", "Logout", "", logout),
            ("👤", "Profile", "", show("user", "profile")),
            ("🩺", "Health check", "kite doctor", show("doctor")),
            ("📦", "Version and upgrade", "", upgrade),
            ("🔩", "Config", "secrets hidden", show("config", "show")),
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
        ("TRADE", [entry("🎯 Bracket Orders", "place and track"),
                   entry("📝 Orders & GTT", "book, modify, cancel")]),
        ("MONITOR", [entry("💼 Portfolio & Funds", "dashboard, holdings"),
                     entry("📉 Market Data", "prices, charts data, options"),
                     entry("⭐ Watchlists", "your lists"),
                     entry("🔔 Price Alerts", "single and bulk")]),
        ("MORE", [entry("🏦 Mutual Funds", "holdings, SIPs"),
                  ("💻", "Terminal UI", "kite tui", tui),
                  ("💬", "Run a command", "any kite command", any_command)]),
    ]
    while True:
        chosen = ui.menu("KITE", home, kite.live, back="Exit")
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
    if ui.hold:
        ui.end(name)

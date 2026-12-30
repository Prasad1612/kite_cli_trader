"""Option chain, live ticks, shell completions, alert controls and other `kite` commands."""
import json
import os
from datetime import date, datetime

from ..market import instruments
from ..safety import limits
from ..ui import common as ui
from ..core.kite import KiteError, flags
from ..ui.prompts import ask, change, opt, symbol, whole, yes

SAVE_DIR = os.path.join("Output", "Market")


def pick_one(title, choices):
    index = ui.choose(title, choices)
    return None if index is None else choices[index]


def saved_path(name):
    return os.path.join(SAVE_DIR, f"{name}_{datetime.now():%Y%m%d_%H%M%S}.jsonl")


def run_until_stopped(kite, args, to=None):
    """For commands that keep printing. Ctrl+C returns to the menu."""
    try:
        kite.show(*args, to=to)
    except KeyboardInterrupt:
        print("\n⏹️  Stopped.")
    if to and os.path.exists(to):
        print(f"💾 Saved {to}")


# ---------- market ----------
def option_chain(kite):
    underlying = ask("Underlying (NIFTY, BANKNIFTY...)", default="NIFTY").upper()
    expiry = ask("Expiry (nearest or YYYY-MM-DD)", default="nearest").lower()
    if expiry != "nearest":
        date.fromisoformat(expiry)  # ValueError for a mistyped date
    strikes = whole("Strikes each side of ATM (0-25)", 10, 0, 25)
    view = ui.choose("Option chain view", ["Show once", "Watch every 5 s (Ctrl+C stops)",
                                           "Save one snapshot (JSON)",
                                           "Record every 5 s (JSON lines)"])
    if view is None:
        return
    args = ["options", "chain", underlying, "--expiry", expiry, "--strikes", str(strikes)]
    if view in (1, 3):
        args.append("--watch")
    to = None
    if view >= 2:
        args.append("--json")
        to = saved_path(f"chain_{underlying}")
        if view == 3:
            print("⏺️  Recording. Ctrl+C stops.")
    run_until_stopped(kite, args, to)


def stream_ticks(kite):
    text = ask("Instruments or tokens, comma separated", default="NSE:INFY")
    names = [n.strip().upper() for n in text.split(",") if n.strip()]  # "NIFTY 50" has a space
    numeric = [n.isdigit() for n in names]
    if not names or (any(numeric) and not all(numeric)):
        raise ValueError("enter EXCHANGE:SYMBOL names, or numeric tokens, not both")
    mode = pick_one("Detail", ["quote", "ltp", "full"])
    if mode is None:
        return
    limit = whole("Stop after how many ticks (0 = no limit)", 10)
    seconds = whole("Stop after how many seconds (0 = no timeout)", 30)
    output = ui.choose("Output", ["Table", "JSON on screen", "Save JSON to a file"])
    if output is None:
        return
    args = ["stream", "ticks", "--mode", mode, "--limit", str(limit),
            "--timeout-seconds", str(seconds)]
    args += ["--tokens", *names] if all(numeric) else names
    if output:
        args.append("--json")
    if not limit and not seconds:
        print("ℹ️  No limit set. Ctrl+C stops.")
    run_until_stopped(kite, args, saved_path("ticks") if output == 2 else None)


def stream_screen(kite):
    tokens = ask("Instrument tokens (Enter for your watchlist)", optional=True)
    run_until_stopped(kite, ["stream", "tui", *(["--tokens", tokens] if tokens else [])])


def download_instruments(kite):
    path = ask("Save all instruments to", default=os.path.join(SAVE_DIR, "instruments.json"))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    kite.show("market", "instruments", "--out", path)


def cache(kite):
    action = pick_one("Instrument cache", ["info", "refresh", "path", "clear"])
    if action and (action != "clear" or yes("Delete the local instrument cache?")):
        kite.show("market", "cache", action)


# ---------- orders, portfolio, margins ----------
def order_book(kite):
    status = ask("Status, e.g. OPEN or COMPLETE (Enter for all)", optional=True)
    name = ask("Symbol (Enter for all)", optional=True)
    args = flags(status=status, tradingsymbol=name and name.upper())
    if kite.paper and args:
        rows = [o for o in kite.read("orders", "list")
                if (not status or o["status"] == status.upper()
                    or (status.upper() == "OPEN" and o["status"] == "TRIGGER PENDING"))
                and (not name or o["tradingsymbol"] == name.upper())]
        from .dashboard import order_table

        order_table(rows, "📝 Paper orders")
        return
    kite.show("orders", "list", *args)


def new_order(kite):
    """A single order, without the stop-loss and target of a bracket."""
    name = symbol()
    exchange, tradingsymbol = name.split(":", 1)
    if kite.paper and exchange not in ("NSE", "NFO", "BSE", "BFO"):
        raise ValueError("paper mode supports NSE, NFO, BSE and BFO")
    side = ask("BUY or SELL", default="BUY").upper()
    kind = ask("Order type (MARKET, LIMIT, SL, SL-M)", default="LIMIT").upper()
    product = ask("Product (CNC, MIS, NRML)", default="CNC").upper()
    if side not in ("BUY", "SELL") or kind not in ("MARKET", "LIMIT", "SL", "SL-M"):
        raise ValueError("check BUY/SELL and the order type")
    if product not in ("CNC", "MIS", "NRML"):
        raise ValueError("product must be CNC, MIS or NRML")
    print(f"💹 Last price: ₹{kite.last_price(name)}")
    order = dict(exchange=exchange, tradingsymbol=tradingsymbol, transaction_type=side,
                 order_type=kind, product=product, quantity=whole("Quantity", 1, 1))
    if kind in ("LIMIT", "SL"):
        order["price"] = float(ask("Limit price"))
    if kind in ("SL", "SL-M"):
        order["trigger_price"] = float(ask("Trigger price"))
    if kind in ("MARKET", "SL-M"):
        order["market_protection"] = -1
    instruments.check(kite, exchange, tradingsymbol, order["quantity"],
                      price=order.get("price"), trigger=order.get("trigger_price"))
    over = limits.warnings(kite)  # no stop-loss here, so only limits already reached
    if over and not limits.allow(over):
        return print("❌ Cancelled by user.")
    change(kite, "orders", "place", *flags(**order))


def positions_grouped(kite):
    group = pick_one("Group positions by", ["underlying", "underlying-expiry"])
    if group:
        kite.show("portfolio", "positions", "--group-by", group)


def margin_calculator(kite):
    kind = pick_one("Calculate", ["orders", "basket", "charges"])
    if not kind:
        return
    path = ask("JSON array file")
    extra = []
    if kind == "basket" and yes("Include current positions?"):
        extra = ["--consider-positions"]
    kite.show("margins", kind, "--file", path, *extra)


# ---------- GTT ----------
def gtt_modify(kite):
    """Change the trigger and limit prices of a stored GTT. Enter keeps a value."""
    trigger_id = ask("Trigger ID")
    stored = kite.read("gtt", "get", trigger_id)
    kind = stored.get("type")
    if kind not in ("single", "two-leg"):
        raise ValueError(f"use 'Run a command' for a {kind} GTT")
    old = stored["condition"]
    name = f"{old['exchange']}:{old['tradingsymbol']}"
    labels = ["Stop-loss", "Target"] if kind == "two-leg" else ["Order"]
    triggers, legs = [], []
    for label, trigger, leg in zip(labels, old["trigger_values"], stored["orders"]):
        triggers.append(float(ask(f"{label} trigger price", default=str(trigger))))
        new = {k: leg[k] for k in ("exchange", "tradingsymbol", "transaction_type",
                                   "quantity", "order_type", "product", "price") if k in leg}
        new["price"] = float(ask(f"{label} limit price", default=str(leg["price"])))
        new["quantity"] = whole(f"{label} quantity", leg["quantity"], 1)
        legs.append(new)
    last = kite.last_price(name)
    if kind == "two-leg" and not triggers[0] < last < triggers[1]:
        raise ValueError(f"need stop-loss trigger < last price ({last}) < target trigger")
    condition = dict(exchange=old["exchange"], tradingsymbol=old["tradingsymbol"],
                     trigger_values=triggers, last_price=last)
    change(kite, "gtt", "modify", "--trigger-id", trigger_id, "--type", kind,
           "--condition-json", json.dumps(condition), "--orders-json", json.dumps(legs))


# ---------- alerts ----------
def alerts_by_status(kite):
    status = pick_one("Alert status", ["enabled", "disabled", "deleted"])
    if status:
        kite.show("alerts", "list", "--status", status)


def alert_modify(kite, uuid):
    print("Press Enter to keep a value.")
    extra = []
    for flag, label in (("--name", "Name"), ("--lhs", "Instrument (EXCHANGE:SYMBOL)"),
                        ("--attribute", "Field, e.g. LastTradedPrice, VolumeTraded"),
                        ("--operator", "Operator (>=, <=, >, <, ==)"),
                        ("--value", "Compare with a number")):
        extra += opt(flag, label, optional=True)
    if "--value" not in extra:
        extra += opt("--rhs", "Or compare with EXCHANGE:SYMBOL", optional=True)
        extra += opt("--rhs-attribute", "Other instrument's field", optional=True)
    if extra:
        change(kite, "alerts", "modify", uuid, *extra)


def alerts_selected(kite):
    """Tick several alerts, then enable, disable or delete them together."""
    rows = [a for a in kite.read("alerts", "list") if a["status"] != "deleted"]
    if not rows:
        print("ℹ️  No alerts.")
        return
    picked = ui.multi("Tick alerts", [f"{a['name']} ({a['status']})" for a in rows])
    if not picked:
        return
    action = pick_one("Do what", ["enable", "disable", "delete"])
    if not action:
        return
    warning = " ATO alerts can place orders once enabled." if action == "enable" else ""
    if not yes(f"{kite.warning}{action.title()} {len(picked)} alert(s)?{warning}"):
        return
    ids = [rows[i]["uuid"] for i in picked]
    if action == "delete":
        with kite.real_account():
            result = kite.write("alerts", "delete", *ids)
        if result is not None:
            print(f"🗑️  Deleted {len(ids)} alert(s).")
        return
    for i, uuid in zip(picked, ids):
        try:
            with kite.real_account():
                result = kite.write("alerts", action, uuid)
            if result is not None:
                print(f"✅ {action.title()}d {rows[i]['name']}")
        except KiteError as e:
            print(f"❌ {rows[i]['name']}: {e}")


# ---------- setup ----------
# shell: (file name, how to switch it on)
SHELLS = {
    "powershell": ("kite.ps1", "Add this line to your $PROFILE:  . \"{path}\""),
    "bash": ("kite.bash", "Add this line to ~/.bashrc:  source \"{path}\""),
    "zsh": ("_kite", "Copy to a folder in $fpath, e.g. ~/.zfunc/_kite, then run compinit"),
    "fish": ("kite.fish", "Copy to ~/.config/fish/completions/kite.fish"),
    "elvish": ("kite.elv", "Add to rc.elv:  eval (slurp < \"{path}\")"),
}


def completions(kite):
    print("Completions make Tab finish `kite` commands and options in your own shell.")
    shell = pick_one("Shell", list(SHELLS))
    if not shell:
        return
    action = ui.choose("Script", ["Save to a file", "Print on screen"])
    if action is None:
        return
    if action == 1:
        kite.show("completions", shell)
        return
    name, how = SHELLS[shell]
    path = os.path.abspath(os.path.join("Output", "Completions", name))
    if kite.show("completions", shell, to=path) == 0:
        print(f"💾 Saved {path}")
        print("➡️  " + how.format(path=path))
        print("   Then open a new terminal and type:  kite opt<Tab>")

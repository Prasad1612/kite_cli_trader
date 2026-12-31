"""Start-up for `python kite_cli.py` and the `kite-cli-trader` command."""
import json
import os
import sys

from .core import config, logs
from .features import dashboard
from .market import holidays
from .safety import circuit, killswitch, notify
from .trading import background, recover
from .trading.orders import basics
from .ui import common as ui, menus
from .core.kite import Kite

ORDER_FILE = "order.json"  # read by the command, from the folder you run it in


def startup_check(kite):
    """Show what is already at the exchange before anything new is placed."""
    try:
        waiting, positions = killswitch.waiting(kite), killswitch.running(kite)
    except Exception as e:  # a failed check must never stop the program
        print(f"⚠️  Could not check waiting orders and positions: {e}")
        return
    if not (waiting or positions):
        print("✅ Startup check: no waiting order and no open position.")
        return
    if waiting:
        dashboard.order_table(waiting, "⏳ Already waiting (do not place these again)")
    stops = {}  # quantity still waiting in stop-loss orders
    for o in waiting:
        if o.get("order_type") in ("SL", "SL-M"):
            key = (*killswitch.key(o), o["transaction_type"])
            stops[key] = stops.get(key, 0) + o["quantity"] - o.get("filled_quantity", 0)
    for p in positions:
        side = "SELL" if p["quantity"] > 0 else "BUY"
        covered, size = stops.get((*killswitch.key(p), side), 0), abs(p["quantity"])
        protected = covered == size
        note = ("stop-loss order waiting" if protected else "NO stop-loss order" if not covered
                else f"stop-loss covers only {covered} of {size}" if covered < size
                else f"stop-loss quantity {covered} is MORE than the position {size}")
        print(f"{'📌' if protected else '!!!'} Open: {p['tradingsymbol']} {p['quantity']} "
              f"({p.get('product')}), {note}")


def apply_rules():
    try:
        rules = config.load()
        where = os.path.abspath(config.FILE)
        if not os.path.exists(config.FILE):  # never overwrites your file
            config.save({})
            print(f"🆕 config.yaml was not found, so it was created: {where}")
            print("⚠️  Loss limits are OFF. To change any rule, edit this file, save and restart.")
        else:
            print(f"⚙️  Rules read from {where}. To change them, edit, save and restart.")
    except (OSError, ValueError) as e:
        raise SystemExit(f"!!! {e}\nNothing was started. Correct the file and run again.")
    circuit.SAFE_ZONE_PERCENT = rules["safe_zone_percent"]
    basics.GAP_EXIT_PERCENT = rules["gap_exit_percent"]
    basics.POLL_SECONDS = rules["poll_seconds"]
    basics.AUDIT_SECONDS = rules["audit_seconds"]


def run(order_data, press_enter=False, enable_logging=False, charges=True, mouse=True):
    options = set(sys.argv[1:])
    unknown = options - {"--paper", "--live", "--kill"}
    if unknown:  # a mistyped --paper must never fall through to live
        raise SystemExit(f"Unknown option {' '.join(sorted(unknown))}. "
                         "Use --paper for paper trading, or no option for LIVE.")
    os.system("")  # turns on colours in the Windows console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    notify.install("--paper" not in options)  # before logging, so menus stay out of the log
    year = basics.datetime.now(basics.IST).year
    if not holidays.year_listed(year):
        print(f"⚠️  No {year} holidays listed. Add them to {holidays.FILE}.")
    if enable_logging:
        logs.setup()
    ui.mouse = mouse
    ui.live = "--paper" not in options
    kite = Kite(live="--paper" not in options, pause=press_enter,
                charges=charges)
    try:
        if "--kill" in options:  # nothing may delay the kill switch
            menus.run(kite, killswitch.run)
        apply_rules()  # after --kill: a wrong config.yaml must not delay the kill switch
        startup_check(kite)
        recover.run(kite, order_data)
        background.start(kite)
        menus.main_menu(kite, order_data)
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        background.stop()


def cli():
    order_data = {}
    if os.path.exists(ORDER_FILE):
        try:
            with open(ORDER_FILE, encoding="utf-8-sig") as f:
                order_data = json.load(f)
        except ValueError as e:
            raise SystemExit(f"{ORDER_FILE} is not valid JSON: {e}")
    run(order_data)

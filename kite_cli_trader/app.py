"""Start-up for `python main.py` and the `kite-cli-trader` command."""
import json
import os
import sys

from . import logs, toolbox, ui
from .kite import Kite

ORDER_FILE = "order.json"  # read by the command, from the folder you run it in


def run(order_data, press_enter=False, enable_logging=False, charges=True, mouse=True):
    options = set(sys.argv[1:])
    unknown = options - {"--paper", "--live"}
    if unknown:  # a mistyped --paper must never fall through to live
        raise SystemExit(f"Unknown option {' '.join(sorted(unknown))}. "
                         "Use --paper for paper trading, or no option for LIVE.")
    os.system("")  # turns on colours in the Windows console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if enable_logging:
        logs.setup()
    ui.mouse = mouse
    ui.live = "--paper" not in options
    kite = Kite(live="--paper" not in options, pause=press_enter,
                charges=charges)
    try:
        toolbox.main_menu(kite, order_data)
    except (KeyboardInterrupt, EOFError):
        print()


def cli():
    order_data = {}
    if os.path.exists(ORDER_FILE):
        try:
            with open(ORDER_FILE, encoding="utf-8-sig") as f:
                order_data = json.load(f)
        except ValueError as e:
            raise SystemExit(f"{ORDER_FILE} is not valid JSON: {e}")
    run(order_data)

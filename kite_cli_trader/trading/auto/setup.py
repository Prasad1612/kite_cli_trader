"""Auto Trader menu: pick files and plans, then start."""
import os
from . import planfile, store, trader
from ...safety import limits
from ...ui import common as ui


# ---------- menu ----------
def choose_sources():
    kind = ui.choose("🤖 Trade plans from", ["CSV / Excel files", "Google Sheets (PyTrade)"])
    if kind is None:
        return None
    if kind == 0:
        names = planfile.find_files()
        load = planfile.read_rows
    else:
        import gspread

        book = gspread.service_account(filename="credentials/credentials.json").open("PyTrade")
        tabs = {w.title: w for w in book.worksheets()}
        names = list(tabs)
        load = lambda name: tabs[name].get_all_records()
    if not names:
        raise ValueError("no trade files in Input/Orders")
    picked = ui.multi("Tick files / tabs", names)
    return [(names[i], load(names[i])) for i in picked] if picked else None


def menu(kite):
    ui.hold = True
    sources = choose_sources()
    if not sources:
        return
    plans = planfile.collect(sources)
    if not plans:
        raise ValueError("no usable trade rows")
    ui.table("📋 Watch list (top row has priority)",
             [">No", "Symbol", "Side", ">Qty", ">Entry", ">Target", ">SL", "Risk:Reward", "File"],
             [[str(i), p["symbol"], p["side"], str(p["qty"]), f"{p['entry']:.2f}",
               f"{p['target']:.2f}", f"{p['trigger']:.2f}",
               ui.rr_bar(p["entry"], p["trigger"], p["target"]), os.path.basename(p["source"])]
              for i, p in enumerate(plans, 1)])
    picked = ui.multi("Tick the plans to watch", [f"{p['side']} {p['symbol']} @ {p['entry']}"
                                                  for p in plans])
    if not picked:
        return
    together = store.settings()["max_open_trades"]
    mode = ui.choose("Trading mode", ["One trade at a time", f"Up to {together} trades together"])
    if mode is None:
        return
    lock = store.only_one(kite)
    try:
        engine = trader.Engine(kite, [plans[i] for i in picked], 1 if mode == 0 else together)
        limits.room(kite, engine.cfg, store.now().date())  # a wrong limit setting stops the start
        if engine.state["halted"]:
            print(f"⛔ Halted today: {engine.state['halted']}")
            if input("Type RESUME to allow new trades: ").strip().upper() == "RESUME":
                engine.state["halted"] = ""
        if kite.live:
            print("🔴 LIVE: entries will be sent with NO further approval.")
            if input("Type START to begin: ").strip().upper() != "START":
                return print("Not started.")
        engine.run()
    finally:
        lock.close()

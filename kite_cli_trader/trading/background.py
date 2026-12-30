"""While you are in the menus: when one exit fills, cancel the other one.

It only ever CANCELS. It never places or changes an order, and it does not write the saved
trades: Track open trades (or the next start) books the result as before. It rests while
another screen is watching the trades itself.
"""
import contextlib
import sys
import threading
import time
from datetime import datetime

from . import recover
from ..safety import notify
from .auto import store
from .orders import basics
from ..core.kite import flags

_busy = threading.RLock()  # held during one check
_paused = 0
_notes = []  # shown before the next menu, so a menu is never drawn over
_said = set()
_stop = threading.Event()
_thread = None


@contextlib.contextmanager
def paused():
    """Another part of the program is watching. Waits for a running check to end."""
    global _paused
    with _busy:
        _paused += 1
    try:
        yield
    finally:
        with _busy:
            _paused -= 1


def note(key, message):
    if key in _said:
        return
    _said.add(key)
    _notes.append((f"[{datetime.now():%H:%M:%S}]", message))
    watcher = notify.unwrap(sys.stdout)[1]
    if watcher:  # the phone hears now, not when a menu is next opened
        watcher.alert(message)
    with contextlib.suppress(Exception):
        sys.__stdout__.write("\a")
        sys.__stdout__.flush()


def flush():
    watcher = notify.unwrap(sys.stdout)[1]
    while _notes:
        moment, message = _notes.pop(0)
        if watcher:  # already sent: do not send it again
            watcher.seen[message] = time.monotonic()
        print(f"{moment} {message}")


def open_trades(kite):
    """Saved trades that have both a stop-loss and a target order."""
    found = []
    for path in (recover.path(kite), store.state_path(kite)):
        with store.files:
            saved = store.load(path)
        found += [t for t in saved.get("trades", [])
                  if t.get("state") == "open" and t.get("sl_id") and t.get("target_id")]
    return found


def check(kite):
    """One look at the order book."""
    with _busy:
        if _paused:
            return
        trades = open_trades(kite)
        if not trades:
            return
        book = {str(o["order_id"]): o for o in kite.read("orders", "list")}
        for t in trades:
            cancel_other(kite, t, book)


def cancel_other(kite, t, book):
    symbol = t["plan"]["symbol"]
    pair = [book.get(str(t[k])) for k in ("sl_id", "target_id")]
    if any(o is None or o["tradingsymbol"] != symbol for o in pair):
        return  # an earlier day's order: Track open trades sorts it out
    done = [o for o in pair if o["status"] == "COMPLETE"]
    if len(done) == 2:
        note((t["sl_id"], "both"), f"!!! {symbol}: BOTH exits filled. Check your position in Kite.")
        return
    filled = sum(o["filled_quantity"] for o in t.get("old", []) + pair)
    if not done:
        if any(o["filled_quantity"] for o in pair):
            note((t["sl_id"], "part"),
                 f"!!! {symbol}: an exit is partly filled. Open Track open trades.")
        return
    other = pair[0] if pair[1] is done[0] else pair[1]
    if not basics.live_order(other):
        return
    if filled < t["qty"]:
        note((t["sl_id"], "short"), f"!!! {symbol}: the filled exit is smaller than the trade. "
                                    "Nothing cancelled. Open Track open trades.")
        return
    kite.write("orders", "cancel", *flags(order_id=other["order_id"]))
    note((t["sl_id"], "done"), f"🔗 {symbol}: one exit filled, cancel sent for the other "
                               f"({other['order_id']}).")


def _loop(kite, seconds):
    while not _stop.is_set():
        try:
            check(kite)
        except Exception as e:  # keep trying: one failed check must not end the watching
            note(("error", str(e)), f"!!! Background check failed: {e}. Trying again.")
        _stop.wait(seconds)


def start(kite):
    global _thread
    try:
        seconds = store.settings()["check_seconds"]
    except Exception:
        seconds = 5
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(kite, seconds), daemon=True)
    _thread.start()


def stop():
    global _thread
    _stop.set()
    if _thread:
        _thread.join(timeout=70)
        _thread = None
    flush()

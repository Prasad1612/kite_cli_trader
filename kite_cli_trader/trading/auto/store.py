"""Settings, the saved day and the lock that allows only one Auto Trader."""
import json
import os
import threading
import time
from datetime import datetime, time as clock
from ..orders import basics


SETTINGS = dict(check_seconds=5,       # how often prices and orders are checked
                near_percent=0.20,     # place the entry when LTP is this close to entry_price
                cancel_percent=1.0,    # cancel an unfilled entry if LTP moves this far away
                entry_minutes=10,      # cancel an unfilled entry after this long
                max_trades=3,          # filled trades per day
                last_entry="15:00",    # no new entries from this time
                square_off="15:12",    # MIS trades are closed by the program
                trade_loss_on=False,                          # loss limits are set from the
                daily_loss_on=False, daily_loss_limit=0,
                weekly_loss_on=False, weekly_loss_limit=0,    # "Loss limits" menu
                monthly_loss_on=False, monthly_loss_limit=0)
SETTINGS_FILE = "auto_settings.json"
ACTIVE = ("placing", "entry", "open", "closing")


def now():
    return datetime.now(basics.IST)


def at(text):
    return clock(*map(int, text.split(":")))


def say(message):
    print(f"[{now():%H:%M:%S}] {message}")


def settings():
    values = dict(SETTINGS)
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, encoding="utf-8-sig") as f:
            values.update(json.load(f))
    return values


# ---------- saved day ----------
def state_path(kite):
    return os.path.join("Output", "Auto", f"day_{'live' if kite.live else 'paper'}.json")


files = threading.RLock()  # the background watcher reads while others save


def load(path):
    """The saved file, or {} if there is none."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_state(kite, path=None):
    """Today's saved trades. Unfinished trades of an earlier day are carried into today."""
    path = path or state_path(kite)
    today = now().date().isoformat()
    carried = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        if state["date"] == today:
            return state
        carried = [dict(t, carried=True) for t in state["trades"] if t["state"] in ACTIVE]
    return dict(date=today, taken=0, wins=0, losses=0, halted="", used=[], trades=carried)


def save_state(kite, state, path=None):
    path = path or state_path(kite)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with files:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(path + ".tmp", path)


def halt_today(kite, why):
    state = load_state(kite)
    state["halted"] = why
    state["killed"] = time.time_ns()  # tells a running auto trader, even in another window
    save_state(kite, state)


def kill_stamp(kite):
    """When the kill switch was last used today, as saved on disk."""
    try:
        with open(state_path(kite), encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    return state.get("killed") if state.get("date") == now().date().isoformat() else None


def only_one(kite):
    """Hold a lock file so two auto traders cannot run on the same account folder."""
    os.makedirs(os.path.join("Output", "Auto"), exist_ok=True)
    handle = open(state_path(kite) + ".lock", "w")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise ValueError("another auto trader is already running")
    return handle

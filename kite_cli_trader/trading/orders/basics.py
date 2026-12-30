"""Constants and small order-book helpers shared by the order flow."""
import math
import time
from datetime import datetime, time as clock, timedelta, timezone
from ...market import holidays
from ...safety import killswitch
from ...core.kite import KiteError


IST = timezone(timedelta(hours=5, minutes=30))
POLL_SECONDS = 3
GAP_EXIT_PERCENT = 1.0  # SL limit not filling and price this far past it: exit at market
AUDIT_SECONDS = 30  # how often SL / target quantity is compared with the open position
GREEN, RED, MAGENTA, RESET = "\033[92m", "\033[91m", "\033[95m", "\033[0m"


def ask(prompt):
    return input(prompt).strip().upper() == "Y"


def market_open():
    """09:15-15:30 IST on a trading day (see holidays.py)."""
    now = datetime.now(IST)
    return holidays.trading_day(now.date()) and clock(9, 15) <= now.time() < clock(15, 30)


def show_login(kite):
    profile = kite.read("user", "profile")
    print(f"✅ Logged in as: 🧔 {profile.get('user_name')} ({profile.get('user_id')})")


def confirm_amo():
    """Returns True for AMO, False if the market is open, None to cancel."""
    if market_open():
        return False
    print("\n" + "=" * 50)
    print(f"        ❌ Market is currently {RED}CLOSED{RESET} ❌")
    print("=" * 50 + "\n")
    while True:
        answer = input(f"⚠️  Do you want to place {GREEN}AMO Order{RESET} ? (Y/N): ").strip().upper()
        if answer == "Y":
            print("✅ Proceeding with AMO entry order only...")
            return True
        if answer == "N":
            print("❌ Cancelled by user due to market closure.")
            return None
        print("❌ Invalid input. Please enter Y or N.")


def dead(order):
    return order["status"] == "REJECTED" or order["status"].startswith("CANCELLED")


def latest(kite, order_id):
    return kite.read("orders", "get", str(order_id))[-1]


def poll(kite, order_id):
    """Like latest(), but waits out network and session errors."""
    failures = 0
    while True:
        try:
            return latest(kite, order_id)
        except KiteError as e:
            print(f"🔁 Cannot read order {order_id}: {e}")
            print("Retrying. If the session expired, run `kite auth login` in another terminal.")
            failures += 1
            if failures == 3:
                print(f"!!! Cannot read order {order_id}. Nothing is being watched until this works.")
            time.sleep(30)


def check_prices(side, entry, target, trigger, limit, sl_type):
    """Reject plans whose prices are on the wrong side of each other."""
    sign = 1 if side == "BUY" else -1
    if sl_type not in ("SL", "SL-M"):
        raise ValueError("sl_type must be SL or SL-M")
    if not all(math.isfinite(p) and p > 0 for p in (entry, target, trigger)):
        raise ValueError("prices must be positive numbers")
    if not sign * trigger < sign * entry < sign * target:
        order = "stop < entry < target" if side == "BUY" else "target < entry < stop"
        raise ValueError(f"for a {side}, prices must satisfy {order}")
    if sl_type == "SL" and not (limit > 0 and sign * limit <= sign * trigger):
        raise ValueError("stop_loss_limit is on the wrong side of stop_loss_trigger")


def live_order(order):
    return order["status"] != "COMPLETE" and not dead(order)


def ltp(kite, exchange, symbol):
    key = f"{exchange}:{symbol}"
    return kite.read("market", "ltp", key)[key]["last_price"]


def waiting_for(kite, exchange, symbol):
    """Orders still waiting at the exchange for this instrument."""
    return [o for o in killswitch.waiting(kite)
            if (o["exchange"], o["tradingsymbol"]) == (exchange, symbol)]


def already_waiting(kite, exchange, symbol):
    found = waiting_for(kite, exchange, symbol)
    for o in found:
        print(f"❌ Waiting order {o['order_id']}: {o['transaction_type']} {o['quantity']} "
              f"{symbol} ({o['status']}). Not placing a duplicate.")
    return bool(found)

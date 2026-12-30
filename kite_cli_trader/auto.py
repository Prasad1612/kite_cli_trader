"""Auto trader: watch many plans, place LIMIT entries near the price, protect, stop on a win.

tick() never waits for a fill, so one loop can look after several trades.
Everything is saved after each change, so a restart carries on with the same counts.
After a restart, each unfinished trade is compared with the order book first, and a
missing stop-loss or target is placed (see restore).
"""
import csv
import glob
import json
import os
import threading
import time
from datetime import datetime, time as clock

from . import charges, holidays, instruments, killswitch, limits, live, orders, sheets, ui
from .kite import KiteError, flags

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
    return datetime.now(orders.IST)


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


# ---------- plans ----------
def normalize(row):
    """One clean LIMIT plan from a file row, or ValueError."""
    word = lambda k, d="": str(row.get(k, d)).strip().upper()
    p = dict(exchange=word("segment"), symbol=word("symbol"), product=word("product_type"),
             side=word("side"), sl_type=word("sl_type", "SL-M"), qty=float(row.get("quantity", 0)),
             entry=float(row.get("entry_price", 0)), target=float(row.get("target_price", 0)),
             trigger=float(row.get("stop_loss_trigger", 0)),
             limit=float(row.get("stop_loss_limit") or 0))
    if (p["exchange"] not in ("NSE", "NFO") or p["product"] not in ("MIS", "CNC", "NRML")
            or p["side"] not in ("BUY", "SELL") or not p["symbol"]):
        raise ValueError("check segment, symbol, product_type and side")
    if p["qty"] <= 0 or p["qty"] != int(p["qty"]):
        raise ValueError("quantity must be a positive whole number")
    orders.check_prices(p["side"], p["entry"], p["target"], p["trigger"], p["limit"], p["sl_type"])
    p["qty"] = int(p["qty"])
    p["id"] = ":".join(str(p[k]) for k in ("exchange", "symbol", "side", "entry", "target", "trigger"))
    return p


def find_files():
    found = glob.glob(os.path.join("Input", "Orders", "*.csv")) + \
        glob.glob(os.path.join("Input", "Orders", "*.xlsx"))
    return sorted(f for f in found if not os.path.basename(f).startswith("~$"))


def read_rows(path):
    if path.endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    from openpyxl import load_workbook

    values = list(sheets.sheet_of(load_workbook(path, data_only=True)).iter_rows(values_only=True))
    return [dict(zip(values[0], row)) for row in values[1:]] if values else []


def collect(sources):
    """sources: [(name, rows)]. Bad rows are reported and skipped; repeats are dropped."""
    plans = {}
    for name, rows in sources:
        try:
            for row in sheets.tidy(rows):
                try:
                    p = normalize(row)
                    plans.setdefault(p["id"], dict(p, source=name))
                except (ValueError, TypeError) as e:
                    print(f"⚠️  {name} row {row['_row'] + 2} skipped: {e}")
        except ValueError as e:
            print(f"⚠️  {name}: {e}")
    return list(plans.values())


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


class Engine:
    watch_only = False  # True: look after saved trades, place no new entries
    label = "AUTO TRADER"

    def __init__(self, kite, plans, slots, config=None):
        self.kite, self.plans, self.slots = kite, plans, slots
        self.too_risky, self.failures = set(), 0
        self.audits = {}  # per trade: when its exit quantities are next checked
        self.prices = {}  # symbol -> last price seen, for the screen
        self.waiting_said = set()
        self.cfg = config or settings()
        self.state = self.read_state()
        for t in self.active():
            t["recheck"] = True  # compare with the order book before anything else

    def read_state(self):
        return load_state(self.kite)

    # ---------- restart ----------
    def lookup(self, t, order_id):
        """The order, or None. An earlier day's order may no longer be readable."""
        if not order_id:
            return None
        try:
            return orders.latest(self.kite, order_id)
        except (KiteError, IndexError):
            if t.get("carried"):
                return None
            raise

    def exit_orders(self, t):
        """Waiting orders that would close this trade and belong to no other trade."""
        plan = t["plan"]
        side = "SELL" if plan["side"] == "BUY" else "BUY"
        taken = {other.get(k) for other in self.state["trades"] if other is not t
                 for k in ("sl_id", "target_id") if other["state"] in ACTIVE}
        return [o for o in orders.waiting_for(self.kite, plan["exchange"], plan["symbol"])
                if o["transaction_type"] == side and o.get("product") == plan["product"]
                and o["order_id"] not in taken]

    def find_entry(self, t):
        """A crash while sending: is the entry in the order book after all?"""
        plan = t["plan"]
        used = {other.get("entry_id") for other in self.state["trades"]}
        for o in self.kite.read("orders", "list"):
            if (o["order_id"] not in used and not orders.dead(o)
                    and (o["exchange"], o["tradingsymbol"], o["transaction_type"], o.get("product"),
                         o.get("order_type"), o.get("price"), o.get("quantity"))
                    == (plan["exchange"], plan["symbol"], plan["side"], plan["product"],
                        "LIMIT", plan["entry"], plan["qty"])):
                return o["order_id"]
        return None

    def drop(self, t, why):
        t["state"], t["note"] = "dropped", why
        t.pop("recheck", None)
        say(f"⚠️  {t['plan']['symbol']}: {why}")

    def restore(self, t):
        """Bring a saved trade back in line with the order book, placing what is missing.

        Returns False if the normal step must not run for it this time. A KiteError goes
        to tick(), which tries again before doing anything else with this trade.
        """
        plan = t["plan"]
        if t["state"] == "placing":
            found = self.find_entry(t)
            if not found:
                self.drop(t, "the entry is not in the order book, so nothing was placed")
                return False
            t.update(state="entry", entry_id=found)
            say(f"🔗 {plan['symbol']}: found entry {found} in the order book.")
        if t["state"] == "closing":
            order = self.lookup(t, t.get("close_id"))
            if order and not orders.dead(order):
                t.pop("recheck")
                return True
            t.update(state="open", sl_id=None, target_id=None)  # the close did not happen
        if t["state"] == "entry":
            if t.get("carried") and self.lookup(t, t["entry_id"]) is None:
                self.drop(t, "cannot read the entry of an earlier day. Check Kite for a position")
                return False
            t.pop("recheck")
            return True
        return self.restore_exits(t)

    def restore_exits(self, t):
        plan = t["plan"]
        symbol, sign = plan["symbol"], 1 if plan["side"] == "BUY" else -1
        current = []
        for key, price_field in (("sl_id", "trigger_price"), ("target_id", "price")):
            order = self.lookup(t, t.get(key))
            if order and not orders.dead(order):
                current.append(order)
                if order.get(price_field):  # keep a price you changed by hand
                    plan["trigger" if key == "sl_id" else "target"] = order[price_field]
            else:
                if order and order["filled_quantity"]:
                    t["old"].append(order)
                t[key] = None
        filled = sum(o["filled_quantity"] for o in t["old"] + current)
        remaining = t["qty"] - filled
        if remaining <= 0:
            for o in current:
                if orders.live_order(o) and self.cancel(o["order_id"]) is None:
                    self.manual(t, "the other exit order is not confirmed cancelled")
                    return False
            t.pop("recheck")
            self.finish(t, self.exits(t))
            return False
        if any(o["status"] == "COMPLETE" for o in current):
            t.pop("recheck")
            return True  # step_open cancels the other side

        if not (t["sl_id"] and t["target_id"]):  # use what already waits at the exchange
            waiting = self.exit_orders(t)
            for key, kinds, field, price in (("sl_id", ("SL", "SL-M"), "trigger_price",
                                              plan["trigger"]),
                                             ("target_id", ("LIMIT",), "price", plan["target"])):
                found = sorted((o for o in waiting if o["order_type"] in kinds),
                               key=lambda o: o.get(field) != price)
                if not t[key] and found:
                    t[key] = found[0]["order_id"]
                    say(f"🔗 {symbol}: {'stop-loss' if key == 'sl_id' else 'target'} {t[key]} "
                        "is already waiting, not placed again.")

        held = self.held(t, remaining)
        if not held:
            if t["sl_id"] or t["target_id"]:
                t.pop("recheck")
                return True  # step_open sees it was closed and cancels the exits
            self.drop(t, "no open position any more, so no exits are placed")
            return False
        if held < remaining and plan["product"] != "CNC":
            t["qty"] -= remaining - held
            remaining = held
        t["gone"] = 0
        if t["sl_id"] and t["target_id"]:
            t.pop("recheck")
            say(f"🔒 {symbol}: stop-loss and target are both waiting.")
            return True
        if self.kite.live and not orders.market_open():
            if symbol not in self.waiting_said:
                self.waiting_said.add(symbol)
                say(f"!!! {symbol}: market is closed. The missing exit is placed when it opens, "
                    "if the program is still running.")
            return bool(t["sl_id"])

        side = "SELL" if sign > 0 else "BUY"
        if not t["sl_id"]:
            last = self.price(plan)
            if sign * last <= sign * plan["trigger"]:
                t.pop("recheck")
                self.close_now(t, f"price ₹{last} is already past the stop-loss")
                return False
            extra = dict(trigger_price=plan["trigger"])
            if plan["sl_type"] == "SL":
                extra["price"] = plan["limit"]
            try:
                t["sl_id"] = self.place(plan, side, remaining, plan["sl_type"], **extra)
            except KiteError as e:
                t.pop("recheck")
                if e.unknown or plan["product"] == "CNC":
                    self.manual(t, f"stop-loss not placed ({e}). For CNC, authorise holdings")
                else:
                    self.halt("a stop-loss was refused")
                    self.close_now(t, f"stop-loss refused: {e}")
                return False
            say(f"🔒 {symbol}: missing stop-loss placed @ ₹{plan['trigger']} ({t['sl_id']})")
            self.save()
        if not t["target_id"]:
            try:
                t["target_id"] = self.place(plan, side, remaining, "LIMIT", price=plan["target"])
            except KiteError as e:
                if e.unknown:
                    self.manual(t, "target outcome unknown")
                    return False
                say(f"⚠️  Target order refused ({e}). The program will watch the target itself.")
            else:
                say(f"🎯 {symbol}: missing target placed @ ₹{plan['target']} ({t['target_id']})")
        t.pop("recheck")
        return True

    def sync_kill(self):
        """Stop new entries if the kill switch was used since we last looked."""
        stamp = kill_stamp(self.kite)
        if stamp and stamp != self.state.get("killed"):
            self.state.update(killed=stamp, halted="kill switch used")
            say("⛔ Kill switch used. No new trades today.")

    def save(self):
        self.sync_kill()  # never overwrite a kill made from another window
        save_state(self.kite, self.state)

    def active(self):
        return [t for t in self.state["trades"] if t["state"] in ACTIVE]

    def halt(self, why):
        self.state["halted"] = why
        say(f"⛔ No new trades today: {why}")
        self.save()

    def manual(self, t, why):
        """Stop touching this trade. The person has to look at it."""
        t["state"], t["note"] = "manual", why
        say(f"!!! {t['plan']['symbol']}: {why}. ACT IN KITE.\a")
        self.halt(why)

    def price(self, plan):
        last = orders.ltp(self.kite, plan["exchange"], plan["symbol"])
        self.prices[plan["symbol"]] = last
        return last

    def cancel(self, order_id):
        """The order's final state, or None if it could not be confirmed."""
        try:
            if orders.live_order(orders.latest(self.kite, order_id)):
                self.kite.write("orders", "cancel", *flags(order_id=order_id))
        except KiteError as e:
            say(f"Cancel {order_id}: {e}")
        for _ in range(5):
            order = orders.latest(self.kite, order_id)
            if not orders.live_order(order):
                return order
            orders.time.sleep(1)
        return None

    def place(self, plan, side, qty, kind, **extra):
        if kind in ("MARKET", "SL-M"):
            extra["market_protection"] = -1
        return self.kite.write("orders", "place", *flags(
            exchange=plan["exchange"], tradingsymbol=plan["symbol"], transaction_type=side,
            quantity=qty, product=plan["product"], order_type=kind, **extra))["order_id"]

    def blocked(self):
        """Why no new entry may be placed now, or ''."""
        s, moment = self.state, now()
        if s["halted"]:
            return s["halted"]
        if s["wins"]:
            return "a trade won today"
        if s["taken"] >= self.cfg["max_trades"]:
            return "daily trade limit reached"
        try:
            left = limits.room(self.kite, self.cfg, moment.date())
        except (KiteError, ValueError) as e:  # no new entry unless the limit can be checked
            return f"loss limit cannot be checked: {e}"
        if left and left[0] <= 0:
            return f"{left[1]} loss limit reached"
        if (not holidays.trading_day(moment.date())
                or moment.time() >= at(self.cfg["last_entry"])):
            return "entry time is over"
        return "" if moment.time() >= clock(9, 15) else "waiting for 09:15"

    def risk(self, plan, quantity=None):
        """Loss if the stop is hit, before slippage and charges."""
        stop = plan["limit"] if plan["sl_type"] == "SL" else plan["trigger"]
        return abs(plan["entry"] - stop) * (quantity or plan["qty"])

    def fits_limits(self, plan):
        """False if the stop-loss risks more than one trade may, or if this trade and the
        open ones could together break a day, week or month limit."""
        cap = limits.trade_limit(self.cfg, plan["entry"] * plan["qty"])
        if cap is not None and self.risk(plan) > cap + 1e-9:
            return self.refuse(plan, f"stop-loss risks ₹{self.risk(plan):.2f}, more than the "
                                     f"per trade limit of ₹{cap:.2f}")
        left = limits.room(self.kite, self.cfg, now().date())
        if left:
            at_risk = self.risk(plan) + sum(self.risk(t["plan"], t.get("qty"))
                                            for t in self.active())
            if at_risk > left[0] + 1e-9:
                return self.refuse(plan, f"₹{at_risk:.2f} at risk, but the {left[1]} limit "
                                         f"leaves ₹{left[0]:.2f}")
        self.too_risky.discard(plan["id"])
        return True

    def refuse(self, plan, why):
        if plan["id"] not in self.too_risky:
            self.too_risky.add(plan["id"])
            say(f"⚠️  {plan['symbol']} not taken: {why}.")
        return False

    def finished(self):
        if self.watch_only:
            return not self.active()
        reason = self.blocked()
        return not self.active() and reason not in ("", "waiting for 09:15")

    # ---------- one cycle ----------
    def tick(self):
        self.sync_kill()
        failed = False
        steps = dict(entry=self.step_entry, open=self.step_open, closing=self.step_closing)
        for t in self.active():
            try:
                if not t.get("recheck") or self.restore(t):
                    if t["state"] in steps:
                        steps[t["state"]](t)
            except KiteError as e:
                say(f"🔁 {t['plan']['symbol']}: {e}. Trying again.")
                failed = True
            self.save()
        self.failures = self.failures + 1 if failed else 0
        if self.failures == 3:
            say("!!! Cannot reach Kite. Open trades are not being watched properly.")
        if not self.watch_only and not self.blocked():
            try:
                self.look_for_entries()
            except (KiteError, ValueError) as e:
                say(f"🔁 Cannot check entries: {e}")

    def look_for_entries(self):
        for plan in self.plans:
            active = self.active()
            pending = sum(t["state"] == "entry" for t in active)
            if (self.blocked() or len(active) >= self.slots
                    or self.state["taken"] + pending >= self.cfg["max_trades"]):
                return
            if plan["id"] in self.state["used"] or any(
                    t["plan"]["symbol"] == plan["symbol"] for t in active):
                continue
            try:
                last = self.price(plan)
            except KiteError as e:
                say(f"{plan['symbol']}: {e}")
                continue
            sign = 1 if plan["side"] == "BUY" else -1
            near = abs(last - plan["entry"]) / plan["entry"] * 100 <= self.cfg["near_percent"]
            if (near and sign * plan["trigger"] < sign * last < sign * plan["target"]
                    and self.fits_limits(plan)):
                self.enter(plan, last)

    def enter(self, plan, last):
        held = any(p["tradingsymbol"] == plan["symbol"] and p["quantity"]
                   for p in self.kite.read("portfolio", "positions")["net"])
        if held or any(o["tradingsymbol"] == plan["symbol"] for o in killswitch.waiting(self.kite)):
            say(f"{plan['symbol']}: already has a position or order, skipped.")
            self.state["used"].append(plan["id"])
            return
        try:
            instruments.check(self.kite, plan["exchange"], plan["symbol"], plan["qty"],
                              entry=plan["entry"], target=plan["target"],
                              trigger=plan["trigger"], limit=plan["limit"])
        except ValueError as e:
            say(f"{plan['symbol']}: skipped. {e}")
            self.state["used"].append(plan["id"])
            return
        if self.kite.live:
            query = sheets.margin_query(self.kite, dict(
                segment=plan["exchange"], symbol=plan["symbol"], side=plan["side"],
                product_type=plan["product"], quantity=plan["qty"], entry_price=plan["entry"]))
            if (sheets.required_amount(self.kite, query)
                    > self.kite.read("user", "margins")["equity"]["net"]):
                say(f"{plan['symbol']}: not enough margin, skipped.")
                self.state["used"].append(plan["id"])
                return
        t = dict(plan=plan, state="placing", since=now().isoformat(), old=[], gone=0)
        self.state["trades"].append(t)
        self.state["used"].append(plan["id"])
        self.save()  # before sending, so a crash can never send it twice
        if self.state["halted"]:  # kill switch used while we were checking
            t["state"], t["note"] = "dropped", self.state["halted"]
            return self.save()
        say(f"🎯 {plan['symbol']} LTP ₹{last} is near entry ₹{plan['entry']}")
        try:
            t["entry_id"] = self.place(plan, plan["side"], plan["qty"], "LIMIT", price=plan["entry"])
        except KiteError as e:
            if e.unknown:
                return self.manual(t, "entry outcome unknown")
            t["state"], t["note"] = "dropped", str(e)
            say(f"❌ Entry refused: {e}")
        else:
            t["state"] = "entry"
            say(f"✅ LIMIT {plan['side']} {plan['qty']} {plan['symbol']} placed ({t['entry_id']})")
        self.save()

    def step_entry(self, t):
        plan, order = t["plan"], orders.latest(self.kite, t["entry_id"])
        rearm = False
        if orders.live_order(order):
            why = ""
            last = self.price(plan)
            sign = 1 if plan["side"] == "BUY" else -1
            if order["filled_quantity"]:
                why = "partly filled, cancelling the rest"
            elif self.blocked():
                why = self.blocked()
            elif (abs(last - plan["entry"]) / plan["entry"] * 100 > self.cfg["cancel_percent"]
                  or sign * last >= sign * plan["target"]):
                why, rearm = "price moved away", True
            elif (now() - datetime.fromisoformat(t["since"])).total_seconds() \
                    >= self.cfg["entry_minutes"] * 60:
                why = "not filled in time"
            if not why:
                return
            say(f"{plan['symbol']}: {why}")
            order = self.cancel(t["entry_id"])
            if order is None:
                return say("!!! Entry cancel not confirmed. Trying again.")
        if order["filled_quantity"]:
            return self.protect(t, order)
        t["state"], t["note"] = "dropped", order["status"]
        if rearm:
            self.state["used"].remove(plan["id"])
        say(f"{plan['symbol']}: entry {order['status']}, no trade counted.")

    def counted(self):
        return f" (trade {self.state['taken']}/{self.cfg['max_trades']})"

    def protect(self, t, order):
        plan = t["plan"]
        exit_side = "SELL" if plan["side"] == "BUY" else "BUY"
        t.update(state="open", qty=order["filled_quantity"], price=order["average_price"],
                 sl_id=None, target_id=None)
        self.state["taken"] += 1
        self.save()
        say(f"✅ {plan['symbol']} filled {t['qty']} @ ₹{t['price']}{self.counted()}")
        extra = dict(trigger_price=plan["trigger"])
        if plan["sl_type"] == "SL":
            extra["price"] = plan["limit"]
        try:
            t["sl_id"] = self.place(plan, exit_side, t["qty"], plan["sl_type"], **extra)
        except KiteError as e:
            if e.unknown:
                return self.manual(t, "stop-loss outcome unknown")
            self.halt("a stop-loss was refused")
            return self.close_now(t, f"stop-loss refused: {e}")
        self.save()
        try:
            t["target_id"] = self.place(plan, exit_side, t["qty"], "LIMIT", price=plan["target"])
        except KiteError as e:
            if e.unknown:
                return self.manual(t, "target outcome unknown")
            say(f"⚠️  Target order refused ({e}). The program will watch the target itself.")

    def exits(self, t):
        ids = [t[k] for k in ("sl_id", "target_id") if t.get(k)]
        return t["old"] + [orders.latest(self.kite, i) for i in ids]

    def step_open(self, t):
        if not t["sl_id"]:  # a close was interrupted after the stop-loss was cancelled
            plan = t["plan"]
            if plan["product"] != "CNC" and not self.held(t, t["qty"]):
                return self.manual(t, "no open position found, so no close order was sent")
            return self.close_now(t, "finishing an interrupted close")
        plan, found = t["plan"], self.exits(t)
        filled = sum(o["filled_quantity"] for o in found)
        if filled >= t["qty"]:
            for o in found:
                if orders.live_order(o) and self.cancel(o["order_id"]) is None:
                    return self.manual(t, "the other exit order is not confirmed cancelled")
            found = self.exits(t)
            if sum(o["filled_quantity"] for o in found) > t["qty"]:
                return self.manual(t, "both exits filled, you may hold a reverse position")
            return self.finish(t, found)
        stop = orders.latest(self.kite, t["sl_id"])
        if orders.dead(stop):
            if stop["status"] == "REJECTED":
                self.halt("a stop-loss was rejected")
                return self.close_now(t, "stop-loss rejected")
            return self.manual(t, "stop-loss was cancelled outside the program, NO STOP")
        if t["target_id"]:
            target = orders.latest(self.kite, t["target_id"])
            if orders.dead(target):
                say(f"⚠️  {plan['symbol']}: target {target['status']}. Watching it here instead.")
                t["old"].append(target)
                t["target_id"] = None
        remaining = t["qty"] - filled
        held = self.held(t, remaining)
        partly = plan["product"] != "CNC" and 0 < held < remaining
        t["part"] = t.get("part", 0) + 1 if partly else 0
        if t["part"] >= 2:
            say(f"!!! {plan['symbol']}: partly closed outside the program. {held} left.")
            t.update(qty=filled + held, part=0)
        if not held:  # also after one exit had partly filled
            t["gone"] += 1
            if t["gone"] >= 2:  # twice, in case positions lag behind the fill
                for o in found:
                    if orders.live_order(o):
                        self.cancel(o["order_id"])
                return self.manual(t, "position was closed outside the program")
            return
        t["gone"] = 0
        for o in found:  # after a partial fill or manual close, shrink the exits
            wanted = o["filled_quantity"] + t["qty"] - filled
            if orders.live_order(o) and o.get("quantity", 0) > wanted:
                self.kite.write("orders", "modify",
                                *flags(order_id=o["order_id"], quantity=wanted))
        last = self.price(plan)
        sign = 1 if plan["side"] == "BUY" else -1
        if not t["target_id"] and sign * last >= sign * plan["target"]:
            return self.close_now(t, "target reached")
        if plan["sl_type"] == "SL" and stop["status"] == "OPEN" and sign * last < sign * plan["limit"]:
            return self.close_now(t, "price jumped past the stop-loss limit")
        if plan["product"] == "MIS" and now().time() >= at(self.cfg["square_off"]):
            return self.close_now(t, "square-off time")
        changed = orders.audit(self.kite, self.audits.setdefault(t.get("entry_id"), {}),
                               found, t["qty"] - filled)
        if changed:
            wanted, row = changed
            if wanted > t["qty"] - filled and row and row.get("average_price"):
                t["price"] = row["average_price"]  # includes what was added by hand
            t["qty"] = filled + wanted

    def held(self, t, quantity):
        """How much of `quantity` of this trade is still an open position."""
        plan = t["plan"]
        if t.get("carried") and self.kite.live and plan["product"] == "CNC" and plan["side"] == "BUY":
            return self.in_holdings(plan, quantity)  # bought earlier: no longer a position
        return orders.still_held(self.kite, dict(
            exchange=plan["exchange"], tradingsymbol=plan["symbol"], product=plan["product"],
            transaction_type=plan["side"], filled_quantity=quantity))

    def in_holdings(self, plan, quantity):
        """Shares still owned: holdings plus today's CNC position (negative once sold)."""
        def same(row):
            return (row["tradingsymbol"], row["exchange"]) == (plan["symbol"], plan["exchange"])

        owned = sum(r["quantity"] + (r.get("t1_quantity") or 0)
                    for r in self.kite.read("portfolio", "holdings") or [] if same(r))
        owned += sum(r["quantity"] for r in self.kite.read("portfolio", "positions")["net"]
                     if same(r) and r.get("product") == "CNC")
        return max(0, min(owned, quantity))

    def close_now(self, t, why):
        say(f"📤 Closing {t['plan']['symbol']}: {why}")
        for key in ("sl_id", "target_id"):
            if t.get(key):
                order = self.cancel(t[key])
                if order is None:
                    return self.manual(t, "could not cancel an exit order before closing")
                t["old"].append(order)
                t[key] = None
        left = t["qty"] - sum(o["filled_quantity"] for o in t["old"])
        if left <= 0:
            return self.finish(t, t["old"])
        if t["plan"]["product"] != "CNC":  # part may have been closed by hand: do not oversell
            try:
                held = self.held(t, left)
            except KiteError as e:
                say(f"⚠️  Cannot check the position before closing: {e}")
                held = 0
            # 0 can be positions lagging just after a fill, so the full close still goes
            if 0 < held < left:
                t["qty"] -= left - held
                left = held
        side = "SELL" if t["plan"]["side"] == "BUY" else "BUY"
        try:
            t["close_id"] = self.place(t["plan"], side, left, "MARKET")
        except KiteError as e:
            return self.manual(t, f"close order failed: {e}")
        t["state"] = "closing"

    def step_closing(self, t):
        order = orders.latest(self.kite, t["close_id"])
        if order["status"] == "COMPLETE":
            self.finish(t, t["old"] + [order])
        elif orders.dead(order):
            self.manual(t, "close order was rejected")
        else:
            t["waits"] = t.get("waits", 0) + 1
            if t["waits"] == 6:
                say(f"!!! {t['plan']['symbol']}: the close order has not filled. Check it in Kite.\a")

    def finish(self, t, found):
        found = [o for o in found if o["filled_quantity"]]
        value = sum(o["average_price"] * o["filled_quantity"] for o in found)
        sign = 1 if t["plan"]["side"] == "BUY" else -1
        pnl = (value - t["price"] * t["qty"]) * sign
        if self.kite.charges:
            entry = dict(found[0], order_id=None, order_type="LIMIT",
                         transaction_type=t["plan"]["side"])
            totals = charges.fetch(self.kite, [charges.leg(entry, t["price"], t["qty"]),
                                               *map(charges.leg, found)])
            pnl -= sum(totals or [])
        self.record(t, pnl)

    def record(self, t, pnl):
        won = pnl > 0
        limits.record(self.kite, t.get("entry_id"), pnl, now().date())
        t.update(state="done", pnl=round(pnl, 2))
        self.state["wins" if won else "losses"] += 1
        say(f"{'🎉 WIN' if won else '🛑 LOSS'} {t['plan']['symbol']} ₹{pnl:+.2f}"
            + (". No more trades today." if won else ""))

    def after_kill(self, closed):
        """The kill switch was used: no new trades, and let go of what it touched."""
        self.halt("kill switch used")
        for t in self.active():
            plan = t["plan"]
            hit = (plan["exchange"], plan["symbol"], plan["product"]) in closed
            try:
                if t["state"] == "open":
                    # only the live exits: an older rejected target is not the kill switch
                    dead = any(orders.dead(orders.latest(self.kite, t[k]))
                               for k in ("sl_id", "target_id") if t.get(k))
                    if hit or dead:
                        self.manual(t, "handled by the kill switch"
                                    if hit else "exit cancelled by the kill switch, check the stop")
                        self.state["halted"] = "kill switch used"
                elif t["state"] == "entry" and hit:
                    self.manual(t, "handled by the kill switch")
                    self.state["halted"] = "kill switch used"
            except KiteError as e:
                say(f"🔁 {plan['symbol']}: {e}")
        self.save()

    # ---------- screen ----------
    def run(self):
        live.watch([self])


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


# ---------- menu ----------
def choose_sources():
    kind = ui.choose("🤖 Trade plans from", ["CSV / Excel files", "Google Sheets (PyTrade)"])
    if kind is None:
        return None
    if kind == 0:
        names = find_files()
        load = read_rows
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
    plans = collect(sources)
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
    mode = ui.choose("Trading mode", ["One trade at a time", "Up to 3 trades together"])
    if mode is None:
        return
    lock = only_one(kite)
    try:
        engine = Engine(kite, [plans[i] for i in picked], 1 if mode == 0 else 3)
        limits.room(kite, engine.cfg, now().date())  # a wrong limit setting stops the start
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

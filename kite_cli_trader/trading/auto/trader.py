"""The Auto Trader engine: entries and the one-cycle loop."""
from datetime import datetime, time as clock
from . import closing, restore, store
from ...features import sheets
from ...market import holidays, instruments
from ...safety import circuit, killswitch, limits
from ...ui import live
from ..orders import basics
from ...core.kite import KiteError, flags


class Engine(restore.RestoreMixin, closing.ClosingMixin):
    watch_only = False  # True: look after saved trades, place no new entries

    label = "AUTO TRADER"

    def __init__(self, kite, plans, slots, config=None):
        self.kite, self.plans, self.slots = kite, plans, slots
        self.too_risky, self.failures = set(), 0
        self.audits = {}  # per trade: when its exit quantities are next checked
        self.prices = {}  # symbol -> last price seen, for the screen
        self.waiting_said = set()
        self.unsafe_said = set()  # one big warning per plan, not one every cycle
        self.cfg = config or store.settings()
        self.state = self.read_state()
        for t in self.active():
            t["recheck"] = True  # compare with the order book before anything else

    def read_state(self):
        return store.load_state(self.kite)

    def sync_kill(self):
        """Stop new entries if the kill switch was used since we last looked."""
        stamp = store.kill_stamp(self.kite)
        if stamp and stamp != self.state.get("killed"):
            self.state.update(killed=stamp, halted="kill switch used")
            store.say("⛔ Kill switch used. No new trades today.")

    def save(self):
        self.sync_kill()  # never overwrite a kill made from another window
        store.save_state(self.kite, self.state)

    def active(self):
        return [t for t in self.state["trades"] if t["state"] in store.ACTIVE]

    def halt(self, why):
        self.state["halted"] = why
        store.say(f"⛔ No new trades today: {why}")
        self.save()

    def manual(self, t, why):
        """Stop touching this trade. The person has to look at it."""
        t["state"], t["note"] = "manual", why
        store.say(f"!!! {t['plan']['symbol']}: {why}. ACT IN KITE.\a")
        self.halt(why)

    def price(self, plan):
        last = basics.ltp(self.kite, plan["exchange"], plan["symbol"])
        self.prices[plan["symbol"]] = last
        return last

    def cancel(self, order_id):
        """The order's final state, or None if it could not be confirmed."""
        try:
            if basics.live_order(basics.latest(self.kite, order_id)):
                self.kite.write("orders", "cancel", *flags(order_id=order_id))
        except KiteError as e:
            store.say(f"Cancel {order_id}: {e}")
        for _ in range(5):
            order = basics.latest(self.kite, order_id)
            if not basics.live_order(order):
                return order
            basics.time.sleep(1)
        return None

    def place(self, plan, side, qty, kind, **extra):
        if kind in ("MARKET", "SL-M"):
            extra["market_protection"] = -1
        if kind != "MARKET":  # closing at market is never blocked
            circuit.check(self.kite, plan["exchange"], plan["symbol"],
                          {"Price": extra.get("price"), "Trigger": extra.get("trigger_price")},
                          exit_order=True)
        return self.kite.write("orders", "place", *flags(
            exchange=plan["exchange"], tradingsymbol=plan["symbol"], transaction_type=side,
            quantity=qty, product=plan["product"], order_type=kind, **extra))["order_id"]

    def blocked(self):
        """Why no new entry may be placed now, or ''."""
        s, moment = self.state, store.now()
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
                or moment.time() >= store.at(self.cfg["last_entry"])):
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
        left = limits.room(self.kite, self.cfg, store.now().date())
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
            store.say(f"⚠️  {plan['symbol']} not taken: {why}.")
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
                store.say(f"🔁 {t['plan']['symbol']}: {e}. Trying again.")
                failed = True
            self.save()
        self.failures = self.failures + 1 if failed else 0
        if self.failures == 3:
            store.say("!!! Cannot reach Kite. Open trades are not being watched properly.")
        if not self.watch_only and not self.blocked():
            try:
                self.look_for_entries()
            except (KiteError, ValueError) as e:
                store.say(f"🔁 Cannot check entries: {e}")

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
                store.say(f"{plan['symbol']}: {e}")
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
            store.say(f"{plan['symbol']}: already has a position or order, skipped.")
            self.state["used"].append(plan["id"])
            return
        try:
            instruments.check(self.kite, plan["exchange"], plan["symbol"], plan["qty"],
                              entry=plan["entry"], target=plan["target"],
                              trigger=plan["trigger"], limit=plan["limit"])
        except ValueError as e:
            store.say(f"{plan['symbol']}: skipped. {e}")
            self.state["used"].append(plan["id"])
            return
        unsafe = circuit.problems(
            self.kite, plan["exchange"], plan["symbol"],
            {"Entry": plan["entry"], "Target": plan["target"], "Stop-loss trigger": plan["trigger"],
             "Stop-loss limit": plan["limit"] if plan["sl_type"] == "SL" else 0},
            quantity=plan["qty"], entry=True)
        if unsafe:  # not marked as used: it is taken later if it becomes safe
            if plan["id"] not in self.unsafe_said:
                self.unsafe_said.add(plan["id"])
                circuit.warn(plan["exchange"], plan["symbol"], unsafe)
            return
        if self.kite.live:
            query = sheets.margin_query(self.kite, dict(
                segment=plan["exchange"], symbol=plan["symbol"], side=plan["side"],
                product_type=plan["product"], quantity=plan["qty"], entry_price=plan["entry"]))
            if (sheets.required_amount(self.kite, query)
                    > self.kite.read("user", "margins")["equity"]["net"]):
                store.say(f"{plan['symbol']}: not enough margin, skipped.")
                self.state["used"].append(plan["id"])
                return
        t = dict(plan=plan, state="placing", since=store.now().isoformat(), old=[], gone=0)
        self.state["trades"].append(t)
        self.state["used"].append(plan["id"])
        self.save()  # before sending, so a crash can never send it twice
        if self.state["halted"]:  # kill switch used while we were checking
            t["state"], t["note"] = "dropped", self.state["halted"]
            return self.save()
        store.say(f"🎯 {plan['symbol']} LTP ₹{last} is near entry ₹{plan['entry']}")
        try:
            t["entry_id"] = self.place(plan, plan["side"], plan["qty"], "LIMIT", price=plan["entry"])
        except KiteError as e:
            if e.unknown:
                return self.manual(t, "entry outcome unknown")
            t["state"], t["note"] = "dropped", str(e)
            store.say(f"❌ Entry refused: {e}")
        else:
            t["state"] = "entry"
            store.say(f"✅ LIMIT {plan['side']} {plan['qty']} {plan['symbol']} placed ({t['entry_id']})")
        self.save()

    def step_entry(self, t):
        plan, order = t["plan"], basics.latest(self.kite, t["entry_id"])
        rearm = False
        if basics.live_order(order):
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
            elif (store.now() - datetime.fromisoformat(t["since"])).total_seconds() \
                    >= self.cfg["entry_minutes"] * 60:
                why = "not filled in time"
            if not why:
                return
            store.say(f"{plan['symbol']}: {why}")
            order = self.cancel(t["entry_id"])
            if order is None:
                return store.say("!!! Entry cancel not confirmed. Trying again.")
        if order["filled_quantity"]:
            return self.protect(t, order)
        t["state"], t["note"] = "dropped", order["status"]
        if rearm:
            self.state["used"].remove(plan["id"])
        store.say(f"{plan['symbol']}: entry {order['status']}, no trade counted.")

    def counted(self):
        return f" (trade {self.state['taken']}/{self.cfg['max_trades']})"

    # ---------- screen ----------
    def run(self):
        live.watch([self])

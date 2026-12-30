"""Protect a filled entry, watch its exits, close it and record the result."""
from . import store
from ...market import charges
from ...safety import limits
from ..orders import basics, monitoring
from ...core.kite import KiteError, flags


class ClosingMixin:
    """Part of Engine. Protect a filled entry, watch its exits, close it and record the result."""

    def protect(self, t, order):
        plan = t["plan"]
        exit_side = "SELL" if plan["side"] == "BUY" else "BUY"
        quantity = order["filled_quantity"]
        if t.get("resumed"):  # exits for a closed position would open a new one
            t.update(qty=quantity)
            held = self.held(t, quantity)
            if not held:
                t["gone"] += 1
                if t["gone"] >= 2:  # twice, in case positions lag behind the fill
                    self.drop(t, "!!! the entry filled but no position is open now, so no "
                                 "stop-loss or target is placed. Check Kite")
                return
            quantity = held
            t.pop("resumed")
        t.update(state="open", qty=quantity, price=order["average_price"],
                 sl_id=None, target_id=None)
        self.state["taken"] += 1
        self.save()
        store.say(f"✅ {plan['symbol']} filled {t['qty']} @ ₹{t['price']}{self.counted()}")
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
            store.say(f"⚠️  Target order refused ({e}). The program will watch the target itself.")

    def exits(self, t):
        ids = [t[k] for k in ("sl_id", "target_id") if t.get(k)]
        return t["old"] + [basics.latest(self.kite, i) for i in ids]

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
                if basics.live_order(o) and self.cancel(o["order_id"]) is None:
                    return self.manual(t, "the other exit order is not confirmed cancelled")
            found = self.exits(t)
            if sum(o["filled_quantity"] for o in found) > t["qty"]:
                return self.manual(t, "both exits filled, you may hold a reverse position")
            return self.finish(t, found)
        stop = basics.latest(self.kite, t["sl_id"])
        if basics.dead(stop):
            if stop["status"] == "REJECTED":
                self.halt("a stop-loss was rejected")
                return self.close_now(t, "stop-loss rejected")
            return self.manual(t, "stop-loss was cancelled outside the program, NO STOP")
        if t["target_id"]:
            target = basics.latest(self.kite, t["target_id"])
            if basics.dead(target):
                store.say(f"⚠️  {plan['symbol']}: target {target['status']}. Watching it here instead.")
                t["old"].append(target)
                t["target_id"] = None
        remaining = t["qty"] - filled
        held = self.held(t, remaining)
        partly = plan["product"] != "CNC" and 0 < held < remaining
        t["part"] = t.get("part", 0) + 1 if partly else 0
        if t["part"] >= 2:
            store.say(f"!!! {plan['symbol']}: partly closed outside the program. {held} left.")
            t.update(qty=filled + held, part=0)
        if not held:  # also after one exit had partly filled
            t["gone"] += 1
            if t["gone"] >= 2:  # twice, in case positions lag behind the fill
                for o in found:
                    if basics.live_order(o):
                        self.cancel(o["order_id"])
                return self.manual(t, "position was closed outside the program")
            return
        t["gone"] = 0
        for o in found:  # after a partial fill or manual close, shrink the exits
            wanted = o["filled_quantity"] + t["qty"] - filled
            if basics.live_order(o) and o.get("quantity", 0) > wanted:
                self.kite.write("orders", "modify",
                                *flags(order_id=o["order_id"], quantity=wanted))
        last = self.price(plan)
        sign = 1 if plan["side"] == "BUY" else -1
        if not t["target_id"] and sign * last >= sign * plan["target"]:
            return self.close_now(t, "target reached")
        if plan["sl_type"] == "SL" and stop["status"] == "OPEN" and sign * last < sign * plan["limit"]:
            return self.close_now(t, "price jumped past the stop-loss limit")
        if plan["product"] == "MIS" and store.now().time() >= store.at(self.cfg["square_off"]):
            return self.close_now(t, "square-off time")
        changed = monitoring.audit(self.kite, self.audits.setdefault(t.get("entry_id"), {}),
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
        return monitoring.still_held(self.kite, dict(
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
        store.say(f"📤 Closing {t['plan']['symbol']}: {why}")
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
                store.say(f"⚠️  Cannot check the position before closing: {e}")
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
        order = basics.latest(self.kite, t["close_id"])
        if order["status"] == "COMPLETE":
            self.finish(t, t["old"] + [order])
        elif basics.dead(order):
            self.manual(t, "close order was rejected")
        else:
            t["waits"] = t.get("waits", 0) + 1
            if t["waits"] == 6:
                store.say(f"!!! {t['plan']['symbol']}: the close order has not filled. Check it in Kite.\a")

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
        limits.record(self.kite, t.get("entry_id"), pnl, store.now().date())
        t.update(state="done", pnl=round(pnl, 2))
        self.state["wins" if won else "losses"] += 1
        store.say(f"{'🎉 WIN' if won else '🛑 LOSS'} {t['plan']['symbol']} ₹{pnl:+.2f}"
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
                    dead = any(basics.dead(basics.latest(self.kite, t[k]))
                               for k in ("sl_id", "target_id") if t.get(k))
                    if hit or dead:
                        self.manual(t, "handled by the kill switch"
                                    if hit else "exit cancelled by the kill switch, check the stop")
                        self.state["halted"] = "kill switch used"
                elif t["state"] == "entry" and hit:
                    self.manual(t, "handled by the kill switch")
                    self.state["halted"] = "kill switch used"
            except KiteError as e:
                store.say(f"🔁 {plan['symbol']}: {e}")
        self.save()

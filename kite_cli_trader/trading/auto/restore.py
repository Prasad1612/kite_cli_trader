"""Bring saved trades back in line with the order book after a restart."""
from . import store
from ..orders import basics
from ...core.kite import KiteError


class RestoreMixin:
    """Part of Engine. Bring saved trades back in line with the order book after a restart."""

    # ---------- restart ----------
    def lookup(self, t, order_id):
        """The order, or None. An earlier day's order may no longer be readable."""
        if not order_id:
            return None
        try:
            return basics.latest(self.kite, order_id)
        except (KiteError, IndexError):
            if t.get("carried"):
                return None
            raise

    def exit_orders(self, t):
        """Waiting orders that would close this trade and belong to no other trade."""
        plan = t["plan"]
        side = "SELL" if plan["side"] == "BUY" else "BUY"
        taken = {other.get(k) for other in self.state["trades"] if other is not t
                 for k in ("sl_id", "target_id") if other["state"] in store.ACTIVE}
        return [o for o in basics.waiting_for(self.kite, plan["exchange"], plan["symbol"])
                if o["transaction_type"] == side and o.get("product") == plan["product"]
                and o["order_id"] not in taken]

    def find_entry(self, t):
        """A crash while sending: is the entry in the order book after all?"""
        plan = t["plan"]
        used = {other.get("entry_id") for other in self.state["trades"]}
        for o in self.kite.read("orders", "list"):
            if (o["order_id"] not in used and not basics.dead(o)
                    and (o["exchange"], o["tradingsymbol"], o["transaction_type"], o.get("product"),
                         o.get("order_type"), o.get("price"), o.get("quantity"))
                    == (plan["exchange"], plan["symbol"], plan["side"], plan["product"],
                        "LIMIT", plan["entry"], plan["qty"])):
                return o["order_id"]
        return None

    def drop(self, t, why):
        t["state"], t["note"] = "dropped", why
        t.pop("recheck", None)
        store.say(f"⚠️  {t['plan']['symbol']}: {why}")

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
            store.say(f"🔗 {plan['symbol']}: found entry {found} in the order book.")
        if t["state"] == "closing":
            order = self.lookup(t, t.get("close_id"))
            if order and not basics.dead(order):
                t.pop("recheck")
                return True
            t.update(state="open", sl_id=None, target_id=None)  # the close did not happen
        if t["state"] == "entry":
            if t.get("carried") and self.lookup(t, t["entry_id"]) is None:
                self.drop(t, "cannot read the entry of an earlier day. Check Kite for a position")
                return False
            order = self.lookup(t, t["entry_id"])
            if order and not basics.live_order(order) and order["filled_quantity"]:
                t["resumed"] = True  # it filled while nobody watched: check it is still open
            t.pop("recheck")
            return True
        return self.restore_exits(t)

    def restore_exits(self, t):
        plan = t["plan"]
        symbol, sign = plan["symbol"], 1 if plan["side"] == "BUY" else -1
        current = []
        for key, price_field in (("sl_id", "trigger_price"), ("target_id", "price")):
            order = self.lookup(t, t.get(key))
            if order and not basics.dead(order):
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
                if basics.live_order(o) and self.cancel(o["order_id"]) is None:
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
                    store.say(f"🔗 {symbol}: {'stop-loss' if key == 'sl_id' else 'target'} {t[key]} "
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
            store.say(f"🔒 {symbol}: stop-loss and target are both waiting.")
            return True
        if self.kite.live and not basics.market_open():
            if symbol not in self.waiting_said:
                self.waiting_said.add(symbol)
                store.say(f"!!! {symbol}: market is closed. The missing exit is placed when it opens, "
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
            store.say(f"🔒 {symbol}: missing stop-loss placed @ ₹{plan['trigger']} ({t['sl_id']})")
            self.save()
        if not t["target_id"]:
            try:
                t["target_id"] = self.place(plan, side, remaining, "LIMIT", price=plan["target"])
            except KiteError as e:
                if e.unknown:
                    self.manual(t, "target outcome unknown")
                    return False
                store.say(f"⚠️  Target order refused ({e}). The program will watch the target itself.")
            else:
                store.say(f"🎯 {symbol}: missing target placed @ ₹{plan['target']} ({t['target_id']})")
        t.pop("recheck")
        return True

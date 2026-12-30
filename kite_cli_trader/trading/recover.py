"""Never lose a stop-loss or target across a restart.

Manual Order trades are saved in Output/Bracket/. At start-up, run() takes those and
the unfinished Auto Trader trades, compares each with the order book, places what is
missing and keeps watching. An open position nothing knows about is offered for
protection with prices you type.
"""
import contextlib
import os
from datetime import datetime

from ..market import instruments
from ..safety import killswitch, limits
from ..ui import common as ui, live
from .auto import planfile, store, trader
from .orders import basics
from ..core.kite import KiteError

_held = {}  # lock files this program holds: path -> [handle, depth]


def mode(kite):
    return "live" if kite.live else "paper"


def path(kite):
    return os.path.join("Output", "Bracket", f"{mode(kite)}.json")


# ---------- one watcher per trade, across windows ----------
def lock(kite, entry_id):
    """False if another window is already watching this trade."""
    name = os.path.join("Output", "Bracket", f"{mode(kite)}-{entry_id}.lock")
    if name in _held:
        _held[name][1] += 1
        return True
    os.makedirs(os.path.dirname(name), exist_ok=True)
    handle = open(name, "w")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _held[name] = [handle, 1]
    return True


def unlock(kite, entry_id):
    name = os.path.join("Output", "Bracket", f"{mode(kite)}-{entry_id}.lock")
    if name not in _held:
        return
    _held[name][1] -= 1
    if not _held[name][1]:
        _held.pop(name)[0].close()
        with contextlib.suppress(OSError):
            os.remove(name)


@contextlib.contextmanager
def watching(kite, entry_id):
    taken = bool(entry_id) and safely(lock, kite, entry_id)
    try:
        yield
    finally:
        if taken:
            unlock(kite, entry_id)


# ---------- the saved Manual Order trades ----------
def safely(action, *args, **kwargs):
    """Saving must never stop an order from being placed or watched."""
    try:
        return action(*args, **kwargs)
    except (OSError, ValueError, KeyError, TypeError, KiteError) as e:
        print(f"!!! Trade not saved for restart ({e}). Keep this window open.")
        return None


def trades(kite):
    return store.load_state(kite, path(kite))


def change(kite, edit):
    state = trades(kite)
    edit(state["trades"])
    store.save_state(kite, state, path(kite))


def new_trade(entry_id, plan, **fields):
    plan = dict(plan, id=str(entry_id))
    return dict(dict(plan=plan, state="entry", entry_id=str(entry_id), since=store.now().isoformat(),
                     old=[], gone=0), **fields)


def put(kite, trade):
    def edit(rows):
        rows[:] = [t for t in rows if t.get("entry_id") != trade["entry_id"]] + [trade]

    change(kite, edit)


def remember_entry(kite, entry_id, exits):
    def save():
        order = basics.latest(kite, entry_id)
        put(kite, new_trade(entry_id, dict(
            exits, exchange=order["exchange"], symbol=order["tradingsymbol"],
            product=order["product"], side=order["transaction_type"],
            qty=order["quantity"], entry=order.get("price") or order.get("average_price") or 0)))

    safely(save)


def remember(kite, filled, target, trigger, limit, sl_type):
    """The entry has filled and its exits are about to be sent."""
    def save():
        plan = dict(exchange=filled["exchange"], symbol=filled["tradingsymbol"],
                    product=filled["product"], side=filled["transaction_type"], sl_type=sl_type,
                    target=target, trigger=trigger, limit=limit, qty=filled["filled_quantity"],
                    entry=filled.get("average_price") or 0)
        put(kite, new_trade(filled["order_id"], plan, state="open", sl_id=None, target_id=None,
                            qty=plan["qty"], price=plan["entry"]))

    safely(save)


def update(kite, entry_id, **fields):
    def edit(rows):
        for t in rows:
            if t.get("entry_id") == str(entry_id):
                t.update(fields)

    safely(change, kite, edit)


def entry_of(kite, sl_id):
    found = safely(trades, kite) or {"trades": []}
    return next((t["entry_id"] for t in found["trades"] if t.get("sl_id") == sl_id), None)


def forget(kite, sl_id):
    def edit(rows):
        rows[:] = [t for t in rows if t.get("sl_id") != sl_id]

    safely(change, kite, edit)


def forget_unfilled(kite, entry_id):
    """Drop the saved trade if its entry ended without any fill."""
    def check():
        order = basics.latest(kite, entry_id)
        if basics.dead(order) and not order["filled_quantity"]:
            change(kite, lambda rows: rows.__setitem__(
                slice(None), [t for t in rows if t.get("entry_id") != str(entry_id)]))

    safely(check)


# ---------- watching saved Manual Order trades ----------
class Guard(trader.Engine):
    """Auto Trader's exit handling for your own trades: no limits, counts or square-off."""

    watch_only = True
    label = "SL / TARGET GUARD"

    def __init__(self, kite):
        self.mine = set()  # entry IDs this window watches
        config = dict(store.settings(), square_off="23:59")
        super().__init__(kite, [], 0, config)
        for t in self.state["trades"]:
            if t["state"] in store.ACTIVE:
                if lock(kite, t["entry_id"]):
                    self.mine.add(t["entry_id"])
                else:
                    print(f"ℹ️  {t['plan']['symbol']}: another window is watching it.")
        for t in self.active():  # only now known: compare each with the order book first
            t["recheck"] = True

    def read_state(self):
        return trades(self.kite)

    def add(self, trade):
        if lock(self.kite, trade["entry_id"]):
            self.mine.add(trade["entry_id"])
            self.state["trades"].append(trade)
            self.save()

    def release(self):
        for entry_id in self.mine:
            unlock(self.kite, entry_id)

    def active(self):
        return [t for t in super().active() if t["entry_id"] in self.mine]

    def save(self):
        saved = trades(self.kite)  # other windows' trades are kept as they are
        ours = {t["entry_id"]: t for t in self.state["trades"] if t["entry_id"] in self.mine}
        rows = [ours.pop(t["entry_id"], t) for t in saved["trades"]]
        saved["trades"] = [t for t in rows + list(ours.values()) if t["state"] in store.ACTIVE]
        store.save_state(self.kite, saved, path(self.kite))

    def sync_kill(self):
        pass  # there are no new entries to stop

    def halt(self, why):
        self.save()

    def counted(self):
        return ""

    def step_entry(self, t):
        """Your entry is never cancelled for you: wait for it, then add the exits."""
        order = basics.latest(self.kite, t["entry_id"])
        if basics.live_order(order):
            return
        if order["filled_quantity"]:
            return self.protect(t, order)
        self.drop(t, f"entry {order['status']}, nothing to protect")

    def record(self, t, pnl):
        safely(limits.record, self.kite, t["entry_id"], pnl, store.now().date())
        t.update(state="done", pnl=round(pnl, 2))
        store.say(f"{'🎉 WIN' if pnl > 0 else '🛑 LOSS'} {t['plan']['symbol']} ₹{pnl:+.2f}")


# ---------- start-up ----------
def unknown_positions(kite, engines):
    """Open positions with no stop-loss that no saved trade covers."""
    stops = {(*killswitch.key(o), o["transaction_type"]) for o in killswitch.waiting(kite)
             if o.get("order_type") in ("SL", "SL-M")}
    tracked = {(t["plan"]["exchange"], t["plan"]["symbol"], t["plan"]["product"])
               for e in engines for t in e.state["trades"] if t["state"] in store.ACTIVE}
    return [p for p in killswitch.running(kite)
            if killswitch.key(p) not in tracked
            and (*killswitch.key(p), "SELL" if p["quantity"] > 0 else "BUY") not in stops]


def saved_plans(kite, order_data):
    """(where from, plan) for every stop-loss and target the program already knows."""
    found = []
    for name, file in (("Auto Trader record", store.state_path(kite)),
                       ("Manual Order record", path(kite))):
        try:
            found += [(name, t["plan"]) for t in store.load(file).get("trades", [])][::-1]
        except (OSError, ValueError, KeyError) as e:
            print(f"⚠️  {file} not read: {e}")
    sources = [("order_data in kite_cli.py", [order_data])] if order_data else []
    for file in planfile.find_files():
        try:
            sources.append((os.path.basename(file), planfile.read_rows(file)))
        except Exception as e:  # a locked or damaged file must not stop the start
            print(f"⚠️  {file} not read: {e}")
    for name, rows in sources:
        found += [(name, plan) for plan in planfile.collect([(name, rows)])]
    return found


def matching(plans, position, side):
    """Saved plans for this position, the same prices listed once."""
    out = {}
    for name, p in plans:
        if ((p["exchange"], p["symbol"], p["product"], p["side"])
                == (position["exchange"], position["tradingsymbol"], position["product"], side)):
            out.setdefault((p["trigger"], p["target"], p["sl_type"], p["limit"]), (name, p))
    return list(out.values())


def fits(kite, position, side, last, plan):
    """Raises ValueError if these exits cannot be placed now."""
    basics.check_prices(side, last, plan["target"], plan["trigger"], plan["limit"], plan["sl_type"])
    instruments.check(kite, position["exchange"], position["tradingsymbol"],
                      target=plan["target"], trigger=plan["trigger"], limit=plan["limit"])


def approve(kite, position, side, last, found):
    """Show saved exits and ask. Returns (plan or None, whether to type new prices)."""
    quantity, average = abs(position["quantity"]), position.get("average_price") or last
    usable, rows = [], []
    for name, plan in found:
        try:
            fits(kite, position, side, last, plan)
        except ValueError as e:
            print(f"⚠️  {name}: SL ₹{plan['trigger']} / target ₹{plan['target']} cannot be used "
                  f"at ₹{last} ({e}).")
            continue
        usable.append(plan)
        sign = 1 if side == "BUY" else -1
        rows.append([str(len(usable)), name, plan["sl_type"], f"[red]{plan['trigger']:,.2f}[/]",
                     f"[green]{plan['target']:,.2f}[/]",
                     ui.money(sign * (plan["trigger"] - average) * quantity, True),
                     ui.money(sign * (plan["target"] - average) * quantity, True)])
    if not usable:
        return None, True
    ui.table(f"📋 Saved stop-loss / target: {position['tradingsymbol']} {side} {quantity} "
             f"@ ₹{average} (last ₹{last})",
             [">No", "From", "SL type", ">Stop-loss", ">Target", ">At SL ₹", ">At target ₹"], rows)
    which = "Y = place it" if len(usable) == 1 else f"1-{len(usable)} = place that row"
    answer = input(f"✅ Approve? ({which}, E = type new prices, N = leave it): ").strip().upper()
    if answer == "Y" and len(usable) == 1:
        return usable[0], False
    if len(usable) > 1 and answer.isdigit() and 0 < int(answer) <= len(usable):
        return usable[int(answer) - 1], False
    return None, answer == "E"


def type_exits(kite, position, side, last):
    """Prices you type, or None."""
    symbol = position["tradingsymbol"]
    text = input("🛑 Stop-loss trigger (Enter = leave it): ").strip()
    if not text:
        return None
    try:
        plan = dict(sl_type="SL-M", trigger=float(text), limit=0,
                    target=float(input("🎯 Target: ")))
        fits(kite, position, side, last, plan)
    except ValueError as e:
        print(f"❌ {e}. Nothing placed for {symbol}.")
        return None
    if input(f"✅ Place SL ₹{plan['trigger']} and target ₹{plan['target']} for {symbol}? (Y/N): "
             ).strip().upper() != "Y":
        return None
    return plan


def ask_exits(kite, position, plans=()):
    """An approved trade for a position with no stop-loss, or None to leave it alone."""
    symbol, quantity = position["tradingsymbol"], abs(position["quantity"])
    side = "BUY" if position["quantity"] > 0 else "SELL"
    last = basics.ltp(kite, position["exchange"], symbol)
    print(f"\n!!! {symbol} {side} {quantity} has NO stop-loss. Avg ₹{position.get('average_price')}"
          f", last ₹{last}.")
    exits, typed = approve(kite, position, side, last, matching(plans, position, side))
    if typed:
        exits = type_exits(kite, position, side, last)
    if not exits:
        print(f"!!! {symbol} is left with NO stop-loss.")
        return None
    plan = dict(exchange=position["exchange"], symbol=symbol, product=position["product"],
                side=side, sl_type=exits["sl_type"], target=exits["target"],
                trigger=exits["trigger"], limit=exits["limit"], qty=quantity,
                entry=position.get("average_price") or last)
    entry_id = f"hand-{symbol}-{datetime.now():%H%M%S}"
    return new_trade(entry_id, plan, state="open", sl_id=None, target_id=None, qty=quantity,
                     price=plan["entry"], recheck=True, approved=True)


def needs_orders(engine, t):
    """Would looking after this trade place an order that you have not approved?"""
    if t.get("approved"):
        return False
    try:
        if t["state"] == "entry":
            return bool(basics.latest(engine.kite, t["entry_id"])["filled_quantity"])
        exits = [basics.latest(engine.kite, t[k]) for k in ("sl_id", "target_id")]
        if sum(o["filled_quantity"] for o in t.get("old", []) + exits) >= t["qty"]:
            return False  # already exited: only the result is left to record
        return any(basics.dead(o) for o in exits)
    except (KiteError, KeyError, IndexError):
        return True  # no ID, or it cannot be read


def show(engines):
    ui.table("🔒 Unfinished trades: checking stop-loss and target",
             ["From", "Symbol", "Side", ">Qty", ">SL", ">Target", "Saved state"],
             [["Auto" if type(e) is trader.Engine else "Manual", t["plan"]["symbol"],
               t["plan"]["side"], str(t.get("qty") or t["plan"]["qty"]),
               f"{t['plan']['trigger']:.2f}", f"{t['plan']['target']:.2f}",
               t["state"] + (" (earlier day)" if t.get("carried") else "")]
              for e in engines for t in e.active()])


def track_next(engines):
    """The status after the check, then your choice. True to open the live tracking screen."""
    ui.console.print()
    ui.console.print(live.header(engines))
    ui.console.print(live.board(engines))
    return ui.choose("What next?", ["Track orders (live screen)"], back="Main menu") == 0


def run(kite, order_data=None, from_menu=False):
    from . import background  # here, because background imports this module

    with background.paused():
        check(kite, order_data, from_menu)


def check(kite, order_data, from_menu):
    """Check every saved trade. Called when the program starts and by Track open trades."""
    auto_lock, guard = None, None
    try:
        engines = []
        try:
            auto_lock = store.only_one(kite)
        except ValueError:
            print("ℹ️  Auto Trader is running in another window. Its trades are left to it.")
        if auto_lock:
            engine = trader.Engine(kite, [], 3)
            engine.watch_only = True
            if engine.active():
                engines.append(engine)
        guard = Guard(kite)
        unknown = unknown_positions(kite, engines + [guard])
        plans = saved_plans(kite, order_data) if unknown else []
        for position in unknown:
            trade = ask_exits(kite, position, plans)
            if trade:
                guard.add(trade)
        if guard.active():
            engines.append(guard)
        if not engines or not any(e.active() for e in engines):
            if from_menu:
                print("✅ Nothing to track: no unfinished trade.")
            return
        show(engines)
        if (any(needs_orders(e, t) for e in engines for t in e.active())
                and not basics.ask("✅ Place the missing SL / target orders and watch? (Y/N): ")):
            print("!!! Not checked. A trade may be without a stop-loss.")
            return
        for e in engines:
            e.tick()  # places what is missing before you choose what to do next
        print()
        if all(e.finished() for e in engines):
            print("✅ Nothing left to track.")
        elif from_menu or track_next(engines):
            live.watch(engines)
        else:
            print("ℹ️  While this program stays open, a filled exit cancels the other one in the "
                  "background.\n    Use 📡 Track open trades for the live screen.")
    except Exception as e:  # start-up must reach the menu, where the kill switch is
        print(f"!!! Could not finish checking saved trades: {e}\n!!! Check orders in Kite now.")
    finally:
        if guard:
            guard.release()
        if auto_lock:
            auto_lock.close()

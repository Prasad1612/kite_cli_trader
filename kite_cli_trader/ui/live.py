"""The Auto Trader screen: one board redrawn in place, with recent activity below it.

In a real terminal the board stays put and every printed line goes to the Activity box
(and to the log). Otherwise the board is printed each time a trade changes.
"""
import sys
import time
from collections import deque
from datetime import datetime

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.measure import Measurement
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import common as ui, keys
from ..safety import killswitch, limits, notify
from ..trading.auto import store
from ..core.logs import ANSI, log

STATE = {"placing": ("SENDING", "yellow"), "entry": ("WAIT FILL", "bold yellow"),
         "open": ("RUNNING", "bold cyan"), "closing": ("CLOSING", "bold magenta"),
         "done": ("DONE", "dim"), "dropped": ("CANCELLED", "dim"),
         "manual": ("CHECK KITE", "bold white on red")}


KEYS = ("  [bold white on red] K [/] kill switch    "
        "[bold black on white] Q [/] stop watching")


def colour_of(line):
    """Colour for one activity line."""
    for marks, style in ((("!!!", "❌", "🛑 LOSS", "⛔"), "bold red"),
                         (("🎉", "✅"), "green"), (("⚠️", "🔁", "📤"), "yellow"),
                         (("🔒", "🔗", "🎯"), "cyan"), (("📝",), "magenta")):
        if any(mark in line for mark in marks):
            return style
    return "white"


def signed(value):
    if value is None:
        return Text("-", style="dim")
    return Text(f"{value:+,.2f}", style="bold green" if value > 0
                else "bold red" if value < 0 else "white")


def side_text(side):
    return Text(side, style="bold green" if side == "BUY" else "bold red")


def running_pnl(engine, t):
    if "pnl" in t:
        return t["pnl"]
    last = engine.prices.get(t["plan"]["symbol"])
    if t["state"] not in ("open", "closing") or last is None or t.get("price") is None:
        return None
    return (last - t["price"]) * t["qty"] * (1 if t["plan"]["side"] == "BUY" else -1)


def exits_text(t):
    """Whether the stop-loss and target orders are in place."""
    if t["state"] not in ("open", "closing"):
        return Text("-", style="dim")
    if t["state"] == "closing":
        return Text("closing", style="magenta")
    out = Text()
    out.append("SL ✓" if t.get("sl_id") else "SL ✗",
               style="green" if t.get("sl_id") else "bold white on red")
    out.append("  ")
    out.append("TGT ✓" if t.get("target_id") else "TGT ✗",
               style="green" if t.get("target_id") else "bold yellow")
    return out


def rows_of(engines):
    """One dict per line of the board: the trades, then the plans still being watched."""
    rows = []
    for e in engines:
        for t in e.state["trades"]:
            if e.label == "SL / TARGET GUARD" and t not in e.active() and "pnl" not in t:
                continue
            plan, pnl = t["plan"], running_pnl(e, t)
            last = e.prices.get(plan["symbol"]) if t["state"] != "done" else None
            label, style = STATE.get(t["state"], (t["state"], "white"))
            rows.append(dict(plan=plan, qty=t.get("qty") or plan["qty"], last=last,
                             entry=t.get("price") or plan["entry"], pnl=pnl,
                             exits=exits_text(t), status=Text(label, style=style)))
        traded = set(e.state.get("used", []))
        for plan in e.plans:
            if plan["id"] in traded:
                continue
            last = e.prices.get(plan["symbol"])
            away = (f"{abs(last - plan['entry']) / plan['entry'] * 100:.2f}% away"
                    if last is not None else "watching")
            over = plan["id"] in e.too_risky
            rows.append(dict(plan=plan, qty=plan["qty"], last=last, entry=plan["entry"], pnl=None,
                             exits=Text("-", style="dim"),
                             status=Text("OVER LIMIT" if over else away,
                                         style="bold red" if over else "blue")))
    return rows


def price(value):
    return f"{value:,.2f}" if value is not None else "-"


COLUMNS = {  # name: (justify, cell)
    "Symbol": ("left", lambda r: Text(r["plan"]["symbol"], style="bold")),
    "Side": ("left", lambda r: side_text(r["plan"]["side"])),
    "Qty": ("right", lambda r: str(r["qty"])),
    "Entry": ("right", lambda r: price(r["entry"])),
    "LTP": ("right", lambda r: price(r["last"])),
    "SL": ("right", lambda r: Text(price(r["plan"]["trigger"]), style="red")),
    "Target": ("right", lambda r: Text(price(r["plan"]["target"]), style="green")),
    "Risk:Reward": ("left", lambda r: Text("-", style="dim") if r["entry"] is None else
                    ui.rr_bar(r["entry"], r["plan"]["trigger"], r["plan"]["target"], r["last"])),
    "P&L ₹": ("right", lambda r: signed(r["pnl"])),
    "SL / TGT": ("left", lambda r: r["exits"]),
    "Status": ("left", lambda r: r["status"]),
}
# Left out one by one, in this order, until the board fits the window.
OPTIONAL = ("Qty", "Entry", "SL", "Target", "Side", "Risk:Reward", "LTP")


def board(engines, console=None):
    """The board with as many columns as the window has room for."""
    console = console or ui.console
    rows, names = rows_of(engines), list(COLUMNS)
    options = console.options.update(max_width=1000)  # measure the width it would like
    for drop in (*OPTIONAL, None):
        table = Table(box=box.ROUNDED, header_style="bold cyan")
        for name in names:
            table.add_column(name, justify=COLUMNS[name][0], no_wrap=True)
        for row in rows:
            table.add_row(*[COLUMNS[name][1](row) for name in names])
        if drop is None or Measurement.get(console, options, table).maximum <= console.width - ui.GAP:
            break
        names.remove(drop)
    # Not stretched to the window: the spare room on the right means a slightly narrower
    # window (VS Code adds a list for a second terminal) does not wrap the printed lines.
    return Padding(table, (0, 0, 0, ui.GAP), expand=False)


def header(engines):
    first = engines[0]
    real = first.kite.live
    line = Text()
    line.append(" LIVE " if real else " PAPER ", style=f"bold white on {'red' if real else 'green'}")
    auto = next((e for e in engines if e.label == "AUTO TRADER"), None)
    if auto:
        s = auto.state
        line.append(f"   Trades {s['taken']}/{auto.cfg['max_trades']}", style="bold")
        line.append(f"   Win {s['wins']}", style="bold green")
        line.append(f"   Loss {s['losses']}", style="bold red")
    values = [(t["state"], running_pnl(e, t)) for e in engines for t in e.state["trades"]]
    line.append("   Running ")
    line.append_text(signed(sum(v for state, v in values if state != "done" and v is not None)))
    line.append("   Closed ")
    line.append_text(signed(sum(v for state, v in values if state == "done" and v is not None)))
    if auto:
        line.append(limits_text(auto))
    reason = auto.blocked() if auto and not auto.watch_only else ""
    if reason:
        line.append(f"\n⛔ No new entries: {reason}", style="yellow")
    elif all(e.watch_only for e in engines):
        line.append("\nWatching saved trades only. No new entries.", style="yellow")
    return line


def limits_text(engine):
    """The switched-on loss limits, as one line."""
    cfg = engine.cfg
    parts = []
    if cfg.get("trade_loss_on"):
        parts.append(f"per trade {limits.described(cfg, 'trade')}")
    try:
        left = limits.room(engine.kite, cfg)
    except Exception:  # blocked() already says why
        left = None
    if left:
        parts.append(f"{left[1]} limit: ₹{max(left[0], 0):,.2f} left")
    return "\nLoss limits: " + " | ".join(parts) if parts else ""


class Capture:
    """Stands in for stdout while the board is up: finished lines go to Activity."""

    def __init__(self, stream, events, alerts=None):
        self.real, self.events, self.partial = stream, events, ""
        self.alerts = alerts  # phone alerts must keep working while the board is up

    def write(self, data):
        if data.startswith("\r"):  # a price line redrawn in place: the board shows prices
            return len(data)
        if "\a" in data:
            self.real.write("\a")
        *lines, self.partial = (self.partial + data.replace("\a", "")).split("\n")
        for line in lines:
            line = ANSI.sub("", line).replace("\ufe0f", "").rstrip()  # keeps borders aligned
            if line:
                self.events.append(line)
                log.info(line)
                if self.alerts:
                    self.alerts.alert(line)
        return len(data)

    def flush(self):
        pass

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"


class Screen:
    def __init__(self, engines, key_line=KEYS):
        self.engines, self.events = engines, deque(maxlen=200)
        self.key_line = key_line
        self.size = None
        self.saved = sys.stdout
        # past the log and phone-alert copies, so redraws reach neither
        self.terminal, self.alerts = notify.unwrap(sys.stdout)
        self.live = None

    def render(self):
        console = self.live.console
        width, height = console.size
        title = " + ".join(e.label for e in self.engines)
        top = Panel(header(self.engines), title=f"[bold cyan]🤖 {title}[/]",
                    subtitle=f"[dim]updated {datetime.now():%H:%M:%S}[/]", border_style="cyan")
        middle = board(self.engines, console)
        keys_line = Text.from_markup(self.key_line)
        keys_line.no_wrap, keys_line.overflow = True, "ellipsis"
        used = sum(len(console.render_lines(part, console.options)) for part in (top, middle))
        room = max(1, height - used - 3)  # two borders and the key line
        activity = Text(no_wrap=True, overflow="ellipsis")
        for i, line in enumerate(list(self.events)[-room:]):
            activity.append(("\n" if i else "") + line, style=colour_of(line))
        return Group(top, middle, Panel(activity, title="[bold]Activity[/]", title_align="left",
                                        border_style="bright_black"), keys_line)

    def start(self):
        sys.stdout = Capture(self.terminal, self.events, self.alerts)
        # A full screen of its own, so resizing the window leaves no broken lines behind.
        self.live = Live(console=Console(file=self.terminal), auto_refresh=False, screen=True,
                         redirect_stdout=False, redirect_stderr=False)
        self.live.start()
        self.size = self.live.console.size

    def stop(self, keep=False):
        """Close the full screen. `keep` prints the last view in the normal terminal."""
        console = self.live.console if self.live else None
        if self.live:
            self.live.stop()
            self.live = None
        sys.stdout = self.saved
        if keep and console:
            console.print(header(self.engines))
            console.print(board(self.engines, console))
            for line in list(self.events)[-6:]:
                console.print(Text(line, style=colour_of(line)))

    def refresh(self):
        self.live.update(self.render(), refresh=True)

    def wait(self, seconds):
        """Wait for a key, redrawing at once if the window is resized."""
        end = time.monotonic() + seconds
        while True:
            key = keys.wait(max(0, min(0.3, end - time.monotonic())))
            if key or time.monotonic() >= end:
                return key
            if self.live.console.size != self.size:
                self.size = self.live.console.size
                self.refresh()


class Plain:
    """Not a terminal (piped or tests): print the board when a trade changes."""

    def __init__(self, engines):
        self.engines, self.shown, self.beat = engines, None, 0

    def start(self):
        print("⌨️   K = kill switch | Q = stop watching")

    def stop(self, keep=False):
        pass

    def wait(self, seconds):
        return keys.wait(seconds)

    def refresh(self):
        view = [(t["state"], t.get("pnl"), t.get("sl_id"), t.get("target_id"))
                for e in self.engines for t in e.state["trades"]]
        if view != self.shown:
            ui.console.print(header(self.engines))
            ui.console.print(board(self.engines))
            self.shown = view
        if self.beat % 12 == 0:  # about once a minute
            print(f"[{datetime.now():%H:%M:%S}] 👀 watching "
                  f"{sum(len(e.active()) for e in self.engines)} active trade(s)")
        self.beat += 1


def watch(engines):
    from ..trading import background  # here, because it imports modules that import this one

    with background.paused():  # this screen does the watching itself
        follow(engines)


def follow(engines):
    """Run the engines until there is nothing left to do, or you press Q."""
    ui.hold = True
    terminal = sys.stdin.isatty() and sys.stdout.isatty()
    screen = Screen(engines) if terminal else Plain(engines)
    screen.start()
    finished = False
    try:
        while True:
            for e in engines:
                e.tick()
            screen.refresh()
            if all(e.finished() for e in engines):
                finished = True
                break
            key = screen.wait(engines[0].cfg["check_seconds"])
            if key == "k":
                screen.stop()  # the kill switch needs the whole terminal
                first = engines[0]
                closed = killswitch.run(first.kite)
                # it may fail halfway: the saved halt shows that it did act
                if closed is not None or store.load_state(first.kite)["halted"]:
                    for e in engines:
                        e.after_kill(closed or set())
                screen.start()
            elif key == "q":
                break
    except KeyboardInterrupt:
        pass
    finally:
        screen.stop(keep=True)
    if finished:
        auto_engine = next((e for e in engines if not e.watch_only), None)
        print(f"Finished for today: {auto_engine.blocked()}." if auto_engine
              else "✅ Nothing left to watch.")
    elif any(e.active() for e in engines):
        print("ℹ️  Live screen stopped. While the program stays open, a filled exit still cancels "
              "the other one.\n⚠️  Missing exits are NOT placed in the background (also for an entry "
              "that fills now). Use 📡 Track open trades.")

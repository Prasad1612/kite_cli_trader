"""The Auto Trader screen for one manual trade: board, Activity box and key line.

Only in a real terminal. Otherwise every method does nothing but wait for a key,
so the lines print one below the other as before.
"""
import contextlib
import sys
from collections import deque

from . import keys, live

KEYS = ("  [bold white on blue] M [/] modify    [bold white on red] K [/] kill switch    "
        "[bold black on white] Ctrl+C [/] stop watching")


class Events(deque):
    """Activity lines. A warning is drawn at once, as the program may be busy retrying."""
    screen = None

    def append(self, line):
        super().append(line)
        if self.screen and self.screen.live and line.startswith(("!!!", "🔁", "🚨")):
            self.screen.refresh()


class View:
    label, watch_only = "MANUAL TRADE", False

    def __init__(self, kite):
        self.kite, self.plans, self.prices, self.too_risky = kite, [], {}, set()
        self.state, self.screen = {"trades": []}, None

    def active(self):
        return self.state["trades"]

    def show(self, state, symbol, side, qty, entry, target, trigger, last,
             sl_id=None, target_id=None):
        """Draw the trade as it is now. The first call opens the screen."""
        if not (sys.stdin.isatty() and (self.screen or sys.stdout.isatty())):
            return
        plan = dict(symbol=symbol, side=side, qty=qty, entry=entry, target=target,
                    trigger=trigger)
        self.state["trades"] = [dict(plan=plan, state=state, qty=qty, price=entry,
                                     sl_id=sl_id, target_id=target_id)]
        self.prices = {symbol: last}
        if not self.screen:
            self.screen = live.Screen([self], KEYS)
            self.screen.events = Events(maxlen=200)
            self.screen.events.screen = self.screen
            self.screen.start()
        self.screen.refresh()

    def wait(self, seconds):
        return self.screen.wait(seconds) if self.screen and self.screen.live else keys.wait(seconds)

    @contextlib.contextmanager
    def paused(self):
        """Give the whole terminal to a prompt, then bring the board back."""
        was_open = bool(self.screen and self.screen.live)
        self.close()
        try:
            yield
        finally:
            if was_open:
                self.screen.start()

    def close(self):
        """Leave the full screen and keep the last view in the terminal."""
        if self.screen and self.screen.live:
            self.screen.stop(keep=True)

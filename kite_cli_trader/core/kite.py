"""The only module that talks to the `kite` binary."""
import json
import os
import shutil
import subprocess
import sys

from . import paper
from ..ui import common as ui
from .logs import command, log


KITE = os.environ.get("KITE_BIN", "kite")


class KiteError(Exception):
    """A command failed. `unknown` means a live write MAY have gone through."""

    def __init__(self, message, unknown=False):
        super().__init__(message)
        self.unknown = unknown


class Kite:
    def __init__(self, live=False, pause=False, charges=True):
        self.live = live
        self.pause = pause
        self.charges = charges
        self.paper = None if live else paper.Broker(self.last_price, KiteError)
        if not shutil.which(KITE):
            raise SystemExit("`kite` not found. Install it: https://github.com/zerodha/kite-cli#installation")

    def last_price(self, key):
        data = self.run_json("market", "ltp", key)
        if key not in data:
            raise KiteError(f"no price for {key}")
        return data[key]["last_price"]

    def read(self, *args, write=False):
        """Parsed data. In paper mode, orders and positions come from the paper account."""
        if self.paper:
            if args[:2] == ("orders", "get"):
                return self.paper.get(args[2])
            if args[:2] == ("orders", "list"):
                return self.paper.sync()
            if args[:2] == ("portfolio", "positions"):
                return self.paper.positions()
        return self.run_json(*args, write=write)

    def block_confirm(self, args):
        if not self.live and any(str(a).startswith("--confirm") for a in args):
            raise KiteError("paper mode never sends changes to Kite")

    def run_json(self, *args, write=False):
        """Run a command with --json and return the parsed data."""
        self.block_confirm(args)
        try:
            proc = subprocess.run([KITE, "--json", *args], capture_output=True,
                                  text=True, encoding="utf-8", timeout=60)
        except subprocess.TimeoutExpired:
            raise KiteError("kite timed out", unknown=write)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise KiteError(proc.stderr.strip() or "unreadable output", unknown=write)
        if proc.returncode != 0:
            error = data.get("error", {}) if isinstance(data, dict) else {}
            raise KiteError(error.get("message", "command failed"),
                            unknown=error.get("outcome") == "unknown")
        return data

    def write(self, *args):
        """Send a change. Paper mode fills orders on the paper account; other changes
        only print the CLI's dry run and return None."""
        if self.paper and args[0] == "orders":
            if args[1] == "place":
                return self.paper.place(args[2:])
            return self.paper.change(args[1], args[2:])
        if not self.live:
            self.show(*args, "--dry-run")
            return None
        # Never retried here: a retry could place the same order twice.
        log.info("SEND %s", command(args))
        try:
            result = self.read(*args, "--confirm", write=True)
        except KiteError as e:
            log.error("FAILED%s: %s", " (outcome UNKNOWN)" if e.unknown else "", e)
            raise
        log.info("ACCEPTED %s", result)
        return result

    def show(self, *args, to=None):
        """Let `kite` print its own output (tables, previews, login prompts).
        `to` saves that output in a file instead."""
        if args[0] not in ("tui", "auth"):
            ui.hold = True
        self.block_confirm(args)
        if self.paper:
            if args[:2] in (("orders", "list"), ("orders", "trades"), ("orders", "get")):
                self.paper.show(args[1], *args[2:3])
                return 0
            if args[:2] == ("portfolio", "positions"):
                self.paper.show("positions")
                return 0
        sys.stdout.flush()
        if to:
            os.makedirs(os.path.dirname(to) or ".", exist_ok=True)
            with open(to, "w", encoding="utf-8") as f:
                code = subprocess.run([KITE, *args], stdout=f).returncode
        else:
            code = subprocess.run([KITE, *args]).returncode
        log.info("RAN %s (exit %s)", command(args), code)
        return code


def flags(**kwargs):
    """flags(order_id="1", price=2) -> ["--order-id", "1", "--price", "2"]"""
    out = []
    for key, value in kwargs.items():
        if value is not None:
            out += ["--" + key.replace("_", "-"), str(value)]
    return out

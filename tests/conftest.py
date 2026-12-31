"""A fake `kite` program. No test can reach your account or send a real order."""
import json
import types
from datetime import datetime

import pytest

from kite_cli_trader.core import kite as kite_module, paper
from kite_cli_trader.trading import background
from kite_cli_trader.trading.auto import store
from kite_cli_trader.trading.orders import basics
from kite_cli_trader.ui import common as ui

OPEN_TIME = datetime(2026, 12, 29, 11, 0, tzinfo=paper.IST)  # a Tuesday


class FakeKite:
    """Stands in for subprocess.run, so the real kite.py code is what gets tested."""

    def __init__(self):
        self.price, self.required, self.available = 10.4, 500.0, 1000.0
        self.positions, self.alerts = [], []
        self.book = {}      # live order book
        self.calls = []     # every command, as a tuple without "kite" and "--json"
        self.fail = set()   # commands that fail, e.g. {("margins", "orders")}
        self.circuits, self.freeze = (5.0, 20.0), 100000
        self.depth = {side: [{"quantity": 100}] for side in ("buy", "sell")}

    def sent(self):
        """Commands that would have changed something at Kite."""
        return [c for c in self.calls if "--confirm" in c]

    def placed(self):
        return [options(c) for c in self.sent() if c[:2] == ("orders", "place")]

    def run(self, command, **kwargs):
        args = tuple(a for a in command[1:] if a != "--json")
        self.calls.append(args)
        if args[:2] in self.fail:
            error = {"error": {"message": "unavailable"}}
            return types.SimpleNamespace(returncode=1, stdout=json.dumps(error), stderr="")
        reply = self.reply(args) if "--json" in command else None
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(reply), stderr="")

    def reply(self, args):
        head = args[:2]
        if head == ("market", "ltp"):
            return {args[2]: {"last_price": self.price}}
        if head == ("market", "quote"):
            lower, upper = self.circuits
            return {args[2]: {"last_price": self.price, "lower_circuit_limit": lower,
                              "upper_circuit_limit": upper, "depth": self.depth}}
        if head == ("market", "resolve"):
            exchange, symbol = args[2].split(":", 1)
            return {"matches": [dict(exchange=exchange, tradingsymbol=symbol, tick_size=0.01,
                                     lot_size=1, freeze_quantity=self.freeze)]}
        if head == ("portfolio", "positions"):
            return {"net": self.positions}
        if head == ("user", "margins"):
            return {"equity": {"net": self.available}}
        if head == ("margins", "orders"):
            return [{"total": self.required}]
        if head == ("margins", "charges"):
            return [{"charges": {"total": 0.1}} for _ in json.loads(args[3])]
        if head == ("alerts", "list"):
            return self.alerts
        if head == ("orders", "place"):
            o, number = options(args), str(len(self.book) + 1)
            self.book[number] = dict(
                order_id=number, exchange=o["exchange"], tradingsymbol=o["tradingsymbol"],
                transaction_type=o["transaction_type"], product=o["product"],
                order_type=o["order_type"], quantity=int(o["quantity"]), filled_quantity=0,
                average_price=0, status="OPEN")
            return {"order_id": number}
        if head == ("orders", "list"):
            return list(self.book.values())
        if head == ("orders", "get"):
            return [self.book[args[2]]]
        if head == ("orders", "cancel"):
            self.book[options(args)["order_id"]]["status"] = "CANCELLED"
            return {}
        if head == ("orders", "modify"):
            o = options(args)
            self.book[o["order_id"]]["quantity"] = int(o["quantity"])
            return {}
        return {}

    def fill(self, number, price, quantity=None):
        order = self.book[number]
        quantity = quantity or order["quantity"]
        order.update(filled_quantity=quantity, average_price=price,
                     status="COMPLETE" if quantity == order["quantity"] else "OPEN")


def options(args):
    return {a[2:].replace("-", "_"): b for a, b in zip(args, args[1:]) if a.startswith("--")}


@pytest.fixture(autouse=True)
def fake(monkeypatch, tmp_path):
    """Every test: fake kite, frozen clock, empty temporary folder."""
    exchange = FakeKite()
    monkeypatch.setattr(kite_module.subprocess, "run", exchange.run)
    monkeypatch.setattr(kite_module.shutil, "which", lambda name: name)
    monkeypatch.setattr(paper, "now", lambda: OPEN_TIME)
    waits = []

    def sleep(seconds):  # a bug must fail the test, not wait for a fill forever
        waits.append(seconds)
        if len(waits) > 100:
            pytest.fail("still waiting after 100 polls")

    monkeypatch.setattr(basics.time, "sleep", sleep)
    monkeypatch.setattr(ui, "hold", False)
    monkeypatch.chdir(tmp_path)  # the paper book and CSV files stay out of your project
    return exchange


@pytest.fixture
def answer(monkeypatch):
    """Set what the user types at every prompt."""
    def set_answer(text):
        monkeypatch.setattr("builtins.input", lambda *a: text)
    set_answer("Y")
    return set_answer


@pytest.fixture
def plan():
    return dict(segment="NSE", product_type="MIS", side="BUY", entry_order_type="LIMIT",
                sl_type="SL-M", symbol="IDEA", quantity=1, entry_price=10.4,
                target_price=11.0, stop_loss_trigger=10.2, stop_loss_limit=10.19)


@pytest.fixture
def live():
    return kite_module.Kite(live=True)


@pytest.fixture
def practice():
    return kite_module.Kite(live=False)


@pytest.fixture
def clock(monkeypatch):
    """Auto Trader sees the same frozen time."""
    monkeypatch.setattr(store, "now", lambda: OPEN_TIME)


@pytest.fixture
def market_clock(clock, monkeypatch):
    """Frozen time, and the market is open."""
    monkeypatch.setattr(basics, "market_open", lambda: True)


@pytest.fixture
def clean_notes():
    background._notes.clear()
    background._said.clear()

"""The paper account and the guard that stops paper mode sending anything."""
import io
import sys
from datetime import datetime

import pytest

from kite_cli_trader import app
from kite_cli_trader.core import paper
from kite_cli_trader.ui import common as ui, menus
from kite_cli_trader.core.kite import KiteError, flags
from helpers import place


def get(kite, number):
    return kite.read("orders", "get", number)[-1]


@pytest.fixture
def started(monkeypatch):
    """Run app.run without opening the menu; returns the Kite objects it made."""
    made = []
    monkeypatch.setattr(app.menus, "main_menu", lambda kite, plan: made.append(kite))
    monkeypatch.setattr(app.os, "system", lambda command: 0)
    monkeypatch.setattr(ui, "live", True)
    monkeypatch.setattr(ui, "mouse", True)

    def start(*args):
        monkeypatch.setattr(sys, "argv", ["main.py", *args])
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
        app.run({})
        return made[-1]
    return start


def test_limit_waits_then_fills(practice, fake):
    number = place(practice)
    assert get(practice, number)["status"] == "OPEN"
    fake.price = 9.9
    assert get(practice, number)["status"] == "COMPLETE"


@pytest.mark.parametrize("kind", ["SL", "SL-M"])
def test_stop_loss_triggers(practice, fake, kind):
    number = place(practice, transaction_type="SELL", order_type=kind,
                   trigger_price=10.2, price=10.1 if kind == "SL" else None)
    assert get(practice, number)["status"] == "TRIGGER PENDING"
    fake.price = 10.15
    assert get(practice, number)["status"] == "COMPLETE"


def test_crossed_trigger_is_rejected(practice, fake):
    number = place(practice, transaction_type="SELL", order_type="SL-M",
                   trigger_price=11, price=None)
    assert get(practice, number)["status"] == "REJECTED"


def test_modify_and_cancel(practice):
    number = place(practice)
    practice.write("orders", "modify", *flags(order_id=number, quantity=3))
    assert get(practice, number)["quantity"] == 3
    practice.write("orders", "cancel", *flags(order_id=number))
    assert get(practice, number)["status"] == "CANCELLED"
    with pytest.raises(KiteError):
        practice.write("orders", "cancel", *flags(order_id=number))


def test_profit_and_loss(practice, fake):
    place(practice, order_type="MARKET", price=None)
    practice.read("orders", "list")
    fake.price = 11.4
    position = practice.read("portfolio", "positions")["net"][0]
    assert (position["quantity"], position["pnl"]) == (1, 1.0)


def test_mis_square_off(practice, monkeypatch):
    place(practice, order_type="MARKET", price=None)
    practice.read("orders", "list")
    monkeypatch.setattr(paper, "now", lambda: datetime(2026, 12, 29, 15, 26, tzinfo=paper.IST))
    assert practice.read("portfolio", "positions")["net"][0]["quantity"] == 0


def test_no_fill_when_market_is_closed(practice, monkeypatch):
    monkeypatch.setattr(paper, "now", lambda: datetime(2026, 12, 29, 8, 0, tzinfo=paper.IST))
    number = place(practice, order_type="MARKET", price=None)
    assert get(practice, number)["status"] == "OPEN"


@pytest.mark.parametrize("flag", ["--confirm", "--confirm=true"])
def test_confirm_is_blocked(practice, fake, flag):
    for method in (practice.show, practice.read):
        with pytest.raises(KiteError):
            method("alerts", "delete", "abc", flag)
    assert fake.calls == []


def test_other_changes_are_only_previewed(practice, fake, answer):
    practice.write("alerts", "delete", "abc")
    menus.change(practice, "gtt", "delete", "--trigger-id", "1")
    assert fake.sent() == []
    assert all("--dry-run" in c for c in fake.calls)


@pytest.mark.parametrize("args, is_live", [((), True), (("--live",), True),
                                           (("--paper",), False),
                                           (("--paper", "--live"), False)])
def test_start_up_mode(started, args, is_live):
    assert started(*args).live is is_live
    assert ui.live is is_live


def test_mistyped_option_never_goes_live(started):
    with pytest.raises(SystemExit):
        started("--papr")


def test_paper_sends_approved_watchlists_and_price_alerts_only(fake, practice):
    fake.alerts = [dict(uuid="s", type="simple"), dict(uuid="a", type="ato")]
    with practice.real_account():
        practice.write("watchlist", "create", "Swing")
        practice.write("alerts", "enable", "s")
        practice.write("alerts", "enable", "a")  # would place orders: dry run only
        practice.write("gtt", "delete", "--trigger-id", "1")
        for args in (("gtt", "place"), ("portfolio", "convert"), ("tui",),
                     ("request", "post", "/orders/regular"), ("alerts", "create", "--type", "ato")):
            with pytest.raises(KiteError):
                practice.block_confirm([*args, "--confirm"])
    assert [c[:2] for c in fake.sent()] == [("watchlist", "create"), ("alerts", "enable")]
    assert fake.sent()[1][2] == "s"
    practice.write("watchlist", "create", "Later")  # not approved: dry run
    assert len(fake.sent()) == 2

"""The paper account and the guard that stops paper mode sending anything."""
from datetime import datetime

import pytest

from kite_cli_trader import paper, toolbox
from kite_cli_trader.kite import KiteError, flags


def place(kite, **changes):
    order = dict(exchange="NSE", tradingsymbol="IDEA", transaction_type="BUY",
                 order_type="LIMIT", quantity=1, product="MIS", price=10.0)
    order.update(changes)
    return kite.write("orders", "place", *flags(**order))["order_id"]


def get(kite, number):
    return kite.read("orders", "get", number)[-1]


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
    toolbox.change(practice, "gtt", "delete", "--trigger-id", "1")
    assert fake.sent() == []
    assert all("--dry-run" in c for c in fake.calls)

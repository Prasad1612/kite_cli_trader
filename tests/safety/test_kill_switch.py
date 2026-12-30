"""Kill switch, and what it records."""
import os

import pytest

from kite_cli_trader.safety import killswitch, limits
from kite_cli_trader.trading import recover
from kite_cli_trader.trading.auto import store
from kite_cli_trader.trading.orders import basics, monitoring
from kite_cli_trader.ui import common as ui, keys
from helpers import place, typed


def paper_trade(kite):
    """A filled entry with its stop-loss and target still waiting."""
    place(kite, order_type="MARKET", price=None)
    kite.read("orders", "list")
    stop = place(kite, transaction_type="SELL", order_type="SL-M", trigger_price=10.2, price=None)
    target = place(kite, transaction_type="SELL", price=11.0)
    return target, stop


def quantity(kite):
    return sum(p["quantity"] for p in kite.read("portfolio", "positions")["net"])


def statuses(kite):
    return [o["status"] for o in kite.read("orders", "list")]


@pytest.fixture
def trade_to_kill(monkeypatch, fake, live):
    live.charges = False
    monkeypatch.setattr(basics, "market_open", lambda: True)
    monkeypatch.setattr(ui, "interactive", lambda: False)
    answers = iter(["ALL", "Y"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers, "N"))
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=2)]
    for number, kind in (("1", "SL-M"), ("2", "LIMIT")):
        fake.book[number] = dict(order_id=number, exchange="NSE", tradingsymbol="IDEA",
                                 product="MIS", transaction_type="SELL", order_type=kind,
                                 quantity=2, filled_quantity=0, average_price=0, status="OPEN")
    recover.put(live, recover.new_trade("9", dict(
        exchange="NSE", symbol="IDEA", product="MIS", side="BUY", sl_type="SL-M", trigger=10.2,
        target=11.0, limit=0, qty=2, entry=10.4), state="open", sl_id="1", target_id="2",
        qty=2, price=10.4))


def fill_market_orders(monkeypatch, fake, price):
    reply = fake.reply

    def answer(args):
        out = reply(args)
        if args[:2] == ("orders", "place"):
            fake.fill(out["order_id"], price)
        return out

    monkeypatch.setattr(fake, "reply", answer)


@pytest.fixture
def timer(monkeypatch):
    seconds = [0]
    monkeypatch.setattr(basics.time, "monotonic", lambda: seconds[0])
    return seconds


def run(e, timer, *moments):
    for timer[0] in moments:
        e.tick()


def held(quantity):
    return dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=quantity)


def test_all_cancels_then_closes(practice, fake, monkeypatch):
    paper_trade(practice)
    typed(monkeypatch, "ALL", "Y")
    killswitch.run(practice)
    assert statuses(practice) == ["COMPLETE", "CANCELLED", "CANCELLED", "COMPLETE"]
    assert quantity(practice) == 0
    assert fake.sent() == []


def test_closing_a_position_also_cancels_its_exits(practice, monkeypatch):
    paper_trade(practice)
    typed(monkeypatch, "P", "Y")
    killswitch.run(practice)
    assert "TRIGGER PENDING" not in statuses(practice) and "OPEN" not in statuses(practice)
    assert quantity(practice) == 0


@pytest.mark.parametrize("answers", [("",), ("ALL", "N")])
def test_backing_out_changes_nothing(practice, monkeypatch, answers):
    paper_trade(practice)
    before = statuses(practice)
    typed(monkeypatch, *answers)
    assert killswitch.run(practice) is None
    assert statuses(practice) == before


def test_stuck_cancel_leaves_that_position_alone(live, fake, monkeypatch):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="SELL", quantity=1, status="OPEN", filled_quantity=0)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1)]
    fake.fail = {("orders", "cancel"), ("gtt", "list")}
    original = fake.reply
    monkeypatch.setattr(fake, "reply", lambda a: list(fake.book.values())
                        if a[:2] == ("orders", "list") else original(a))
    typed(monkeypatch, "ALL", "Y")
    killswitch.run(live)
    assert fake.placed() == []


def test_holdings_sold_today_are_not_bought_back(live, fake):
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="CNC", quantity=-5)]
    assert killswitch.running(live) == []


def test_kill_switch_while_monitoring_stops_it(practice, monkeypatch, capsys):
    target, stop = paper_trade(practice)
    monkeypatch.setattr(keys, "wait", lambda s: "k")
    typed(monkeypatch, "ALL", "Y")
    monitoring.monitor(practice, target, stop)
    assert quantity(practice) == 0
    assert "Monitoring stopped" in capsys.readouterr().out


@pytest.mark.usefixtures("trade_to_kill")
def test_loss_is_recorded_once(monkeypatch, fake, live):
    fill_market_orders(monkeypatch, fake, 10.0)
    killswitch.run(live)
    assert limits.totals(live)["daily"] == -0.8


@pytest.mark.usefixtures("trade_to_kill")
def test_unfilled_close_records_nothing(fake, live, capsys):
    killswitch.run(live)
    assert limits.totals(live)["daily"] == 0
    assert "add it by hand" in capsys.readouterr().out


@pytest.mark.usefixtures("trade_to_kill")
def test_bookkeeping_error_never_stops_the_kill(monkeypatch, fake, live):
    fill_market_orders(monkeypatch, fake, 10.0)
    monkeypatch.setattr(limits, "record", lambda *a: 1 / 0)
    assert killswitch.run(live) == {("NSE", "IDEA", "MIS")}


def test_kill_switch_typo_does_not_end_the_live_screen(monkeypatch, fake, practice, capsys):
    fake.positions = []
    practice.write("orders", "place", "--exchange", "NSE", "--tradingsymbol", "IDEA",
                   "--transaction-type", "BUY", "--quantity", "1", "--product", "MIS",
                   "--order-type", "LIMIT", "--price", "9")
    monkeypatch.setattr(ui, "interactive", lambda: False)
    for text in ("al", "1;2", "9"):
        monkeypatch.setattr("builtins.input", lambda *a: text)
        assert killswitch.run(practice) is None
        assert "Nothing was cancelled or closed" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_damaged_state_file_does_not_block_kill_switch(fake, live, answer, monkeypatch):
    os.makedirs("Output/Auto")
    with open(store.state_path(live), "w") as f:
        f.write("{broken")
    fake.positions = [held(10)]
    monkeypatch.setattr(killswitch, "ask", lambda *a: "ALL")
    monkeypatch.setattr(killswitch, "waiting", lambda k: [])
    monkeypatch.setattr(killswitch, "triggers", lambda k: [])
    killswitch.run(live)
    assert fake.placed()[0]["transaction_type"] == "SELL"

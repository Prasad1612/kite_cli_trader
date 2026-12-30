from datetime import datetime

import pytest

from kite_cli_trader import auto, paper

ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", quantity=1,
           entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(auto, "now", lambda: datetime(2026, 12, 29, 11, 0, tzinfo=paper.IST))


def engine(live, slots, symbols="ABCD"):
    live.charges = False
    plans = auto.collect([("t.csv", [dict(ROW, symbol=s) for s in symbols])])
    return auto.Engine(live, plans, slots, dict(auto.SETTINGS))


def fill_entry(fake, e, number):
    fake.fill(number, 10.4)
    symbol = fake.book[number]["tradingsymbol"]
    fake.positions.append(dict(exchange="NSE", tradingsymbol=symbol, product="MIS", quantity=1))
    e.tick()


def close(fake, e, order, price):
    fake.positions.clear()
    fake.fill(order, price)
    e.tick()


def test_loss_then_next_plan_then_win_stops(fake, live):
    e = engine(live, 1)
    e.tick()
    assert len(fake.placed()) == 1 and fake.placed()[0]["order_type"] == "LIMIT"
    fill_entry(fake, e, "1")             # stop is order 2, target 3
    close(fake, e, "2", 10.2)
    assert e.state["losses"] == 1 and fake.book["3"]["status"] == "CANCELLED"
    assert fake.book["4"]["tradingsymbol"] == "B"
    fill_entry(fake, e, "4")
    close(fake, e, "6", 11.0)
    e.tick()
    assert e.state["wins"] == 1 and len(fake.book) == 6 and e.finished()


def test_parallel_places_three_only_and_survives_restart(fake, live):
    e = engine(live, 3)
    e.tick()
    e.tick()
    assert [o["tradingsymbol"] for o in fake.book.values()] == ["A", "B", "C"]
    again = engine(live, 3)
    again.tick()
    assert len(fake.book) == 3


def test_win_cancels_other_pending_entries(fake, live):
    e = engine(live, 3)
    e.tick()
    fill_entry(fake, e, "1")
    close(fake, e, "5", 11.0)
    e.tick()
    assert fake.book["2"]["status"] == fake.book["3"]["status"] == "CANCELLED"
    assert e.state["taken"] == 1


def test_far_price_places_nothing(fake, live):
    fake.price = 10.6
    engine(live, 1).tick()
    assert not fake.placed()


def test_paper_round_trip(fake, practice):
    e = engine(practice, 1, "A")
    e.tick()
    e.tick()                 # paper entry fills at the last price
    fake.price = 11.0
    e.tick()                 # target fills
    e.tick()
    assert e.state["wins"] == 1 and not fake.sent()


def test_panel_click_or_type(monkeypatch):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from kite_cli_trader import panel

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("all\r")
        assert panel.show("t", "h", ["row"], [("Back", "", "button")]) == "all"

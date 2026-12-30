"""Auto Trader: entries, results and the next plan."""
import pytest

from kite_cli_trader.trading.auto import store
from helpers import auto_engine, close, fill_entry


@pytest.mark.usefixtures("clock")
def test_loss_then_next_plan_then_win_stops(fake, live):
    e = auto_engine(live, 1)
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


@pytest.mark.usefixtures("clock")
def test_parallel_places_three_only_and_survives_restart(fake, live):
    e = auto_engine(live, 3)
    e.tick()
    e.tick()
    assert [o["tradingsymbol"] for o in fake.book.values()] == ["A", "B", "C"]
    again = auto_engine(live, 3)
    again.tick()
    assert len(fake.book) == 3


@pytest.mark.usefixtures("clock")
def test_win_cancels_other_pending_entries(fake, live):
    e = auto_engine(live, 3)
    e.tick()
    fill_entry(fake, e, "1")
    close(fake, e, "5", 11.0)
    e.tick()
    assert fake.book["2"]["status"] == fake.book["3"]["status"] == "CANCELLED"
    assert e.state["taken"] == 1


@pytest.mark.usefixtures("clock")
def test_far_price_places_nothing(fake, live):
    fake.price = 10.6
    auto_engine(live, 1).tick()
    assert not fake.placed()


@pytest.mark.usefixtures("clock")
def test_paper_round_trip(fake, practice):
    e = auto_engine(practice, 1, "A")
    e.tick()
    e.tick()                 # paper entry fills at the last price
    fake.price = 11.0
    e.tick()                 # target fills
    e.tick()
    assert e.state["wins"] == 1 and not fake.sent()


@pytest.mark.usefixtures("clock")
def test_kill_from_another_window_stops_entries(fake, live):
    e = auto_engine(live, 1)
    store.halt_today(live, "kill switch used")  # as `--kill` in a second terminal does
    e.tick()
    assert not fake.placed() and e.state["halted"]
    assert store.load_state(live)["halted"]  # the auto_engine did not overwrite it


@pytest.mark.usefixtures("clock")
def test_resume_after_kill_still_works(fake, live):
    store.halt_today(live, "kill switch used")
    e = auto_engine(live, 1)
    e.state["halted"] = ""  # the RESUME prompt
    e.tick()
    assert len(fake.placed()) == 1


@pytest.mark.usefixtures("clock")
def test_old_rejected_target_is_not_blamed_on_kill_switch(fake, live):
    e = auto_engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    fake.book["3"]["status"] = "REJECTED"
    e.tick()
    e.after_kill(set())
    assert e.state["trades"][0]["state"] == "open"

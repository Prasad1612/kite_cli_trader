"""In the menus, a filled exit cancels the other one, and nothing else is sent."""
import pytest

from kite_cli_trader import background, recover


@pytest.fixture(autouse=True)
def clean():
    background._notes.clear()
    background._said.clear()


def trade(kite, fake, done=True):
    for number, kind in (("1", "SL-M"), ("2", "LIMIT")):
        fake.book[number] = dict(order_id=number, tradingsymbol="IDEA", order_type=kind,
                                 status="OPEN", quantity=1, filled_quantity=0)
    if done:
        fake.fill("2", 11.0)
    plan = dict(symbol="IDEA")
    recover.put(kite, recover.new_trade("9", plan, state="open", sl_id="1", target_id="2", qty=1))


def test_filled_target_cancels_stop(live, fake):
    trade(live, fake)
    background.check(live)
    background.check(live)
    assert fake.book["1"]["status"] == "CANCELLED"
    assert [c[:2] for c in fake.sent()] == [("orders", "cancel")]
    assert len(background._notes) == 1


def test_nothing_filled_nothing_sent(live, fake):
    trade(live, fake, done=False)
    background.check(live)
    assert not fake.sent()


def test_rests_while_another_screen_watches(live, fake):
    trade(live, fake)
    with background.paused():
        background.check(live)
    assert not fake.sent()

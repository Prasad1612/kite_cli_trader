"""Plan checks, the margin rule and the live bracket flow."""
import pytest

from kite_cli_trader import orders


@pytest.mark.parametrize("side, entry, target, stop, limit, kind", [
    ("BUY", 10, 11, 9, 0, "SL-M"),
    ("BUY", 10, 11, 9, 8.9, "SL"),
    ("SELL", 10, 9, 11, 11.1, "SL"),
])
def test_good_prices(side, entry, target, stop, limit, kind):
    orders.check_prices(side, entry, target, stop, limit, kind)


@pytest.mark.parametrize("side, entry, target, stop, limit, kind", [
    ("BUY", 10, 9, 8, 0, "SL-M"),              # target below entry
    ("BUY", 10, 11, 10.5, 0, "SL-M"),          # stop above entry
    ("SELL", 10, 11, 12, 0, "SL-M"),           # target above entry
    ("BUY", 10, 11, 9, 9.5, "SL"),             # limit above trigger
    ("BUY", 10, float("nan"), 9, 0, "SL-M"),
    ("BUY", 10, 11, 9, 0, "STOP"),
])
def test_bad_prices_are_refused(side, entry, target, stop, limit, kind):
    with pytest.raises(ValueError):
        orders.check_prices(side, entry, target, stop, limit, kind)


@pytest.mark.parametrize("field, value", [
    ("segment", "BSE"), ("product_type", "XYZ"), ("side", "HOLD"),
    ("quantity", 0), ("quantity", 1.5), ("target_price", 9),
])
def test_bad_plan_sends_nothing(live, fake, plan, answer, field, value):
    with pytest.raises(ValueError):
        orders.place_bracket(live, dict(plan, **{field: value}), False)
    assert fake.sent() == []


@pytest.mark.parametrize("amo", [False, True])
def test_live_low_margin_sends_nothing(live, fake, plan, answer, amo):
    fake.available = 100
    orders.place_bracket(live, plan, amo)
    assert fake.sent() == []


def test_live_margin_unreadable_sends_nothing(live, fake, plan, answer):
    fake.fail = {("margins", "orders")}
    with pytest.raises(Exception):
        orders.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_paper_low_margin_is_allowed(practice, fake, plan, answer, monkeypatch, capsys):
    fake.available = 100
    monkeypatch.setattr(orders, "wait_for_entry", lambda *a: None)
    orders.place_bracket(practice, plan, False)
    assert len(practice.paper.load()) == 1
    assert "Not enough margin" in capsys.readouterr().out
    assert fake.sent() == []


def test_saying_no_sends_nothing(live, fake, plan, answer):
    answer("N")
    orders.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_open_position_blocks_a_new_order(live, fake, plan, answer):
    fake.positions = [{"tradingsymbol": "IDEA", "exchange": "NSE", "quantity": 1}]
    orders.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_amo_places_the_entry_only(live, fake, plan, answer):
    orders.place_bracket(live, plan, True)
    assert [o["variety"] for o in fake.placed()] == ["amo"]


@pytest.mark.parametrize("winner, loser, price", [("3", "2", 11.0), ("2", "3", 10.2)])
def test_bracket_cancels_the_other_exit(live, fake, plan, answer, monkeypatch,
                                        winner, loser, price):
    original = fake.reply

    def market(args):
        if args[:2] == ("orders", "get"):
            if args[2] == "1":
                fake.fill("1", 10.4)
            elif args[2] == winner:
                fake.fill(winner, price)
        return original(args)

    monkeypatch.setattr(fake, "reply", market)
    orders.place_bracket(live, plan, False)
    assert [(o["transaction_type"], o["order_type"]) for o in fake.placed()] == [
        ("BUY", "LIMIT"), ("SELL", "SL-M"), ("SELL", "LIMIT")]  # stop-loss first
    assert fake.book[loser]["status"] == "CANCELLED"
    assert fake.book[winner]["status"] == "COMPLETE"


def test_stop_loss_failure_warns_and_skips_target(live, fake, answer, capsys):
    fake.fail = {("orders", "place")}
    filled = dict(exchange="NSE", tradingsymbol="IDEA", transaction_type="BUY",
                  filled_quantity=1, product="MIS")
    orders.place_exits(live, filled, 11, 10, 0, "SL-M")
    assert len(fake.sent()) == 1
    assert "UNPROTECTED" in capsys.readouterr().out


def test_partial_target_fill_shrinks_the_stop(live, fake, monkeypatch):
    for number, kind in (("1", "LIMIT"), ("2", "SL-M")):
        fake.book[number] = dict(order_id=number, quantity=10, filled_quantity=0,
                                 status="OPEN", order_type=kind, average_price=0)
    fake.fill("1", 11, quantity=4)

    def stop(seconds):
        raise KeyboardInterrupt  # leave after one round

    monkeypatch.setattr(orders.time, "sleep", stop)
    orders.monitor(live, "1", "2")
    assert fake.book["2"]["quantity"] == 6

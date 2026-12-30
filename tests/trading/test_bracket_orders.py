"""Manual Order: plan checks, entry, stop-loss and target."""
import pytest

from kite_cli_trader.market import charges
from kite_cli_trader.safety import killswitch
from kite_cli_trader.trading.orders import basics, bracket, editing, monitoring
from kite_cli_trader.ui import common as ui, keys
from helpers import place, typed


def paper_trade(kite):
    """A filled entry with its stop-loss and target still waiting."""
    place(kite, order_type="MARKET", price=None)
    kite.read("orders", "list")
    stop = place(kite, transaction_type="SELL", order_type="SL-M", trigger_price=10.2, price=None)
    target = place(kite, transaction_type="SELL", price=11.0)
    return target, stop


def held(quantity):
    return dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=quantity)


@pytest.fixture
def timer(monkeypatch):
    seconds = [0]
    monkeypatch.setattr(basics.time, "monotonic", lambda: seconds[0])
    return seconds


def waiting_order(**extra):
    return dict(dict(order_id="77", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                     transaction_type="BUY", order_type="LIMIT", quantity=1,
                     status="OPEN", price=10.4), **extra)


@pytest.mark.parametrize("side, entry, target, stop, limit, kind", [
    ("BUY", 10, 11, 9, 0, "SL-M"),
    ("BUY", 10, 11, 9, 8.9, "SL"),
    ("SELL", 10, 9, 11, 11.1, "SL"),
])
def test_good_prices(side, entry, target, stop, limit, kind):
    basics.check_prices(side, entry, target, stop, limit, kind)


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
        basics.check_prices(side, entry, target, stop, limit, kind)


@pytest.mark.parametrize("field, value", [
    ("segment", "BSE"), ("product_type", "XYZ"), ("side", "HOLD"),
    ("quantity", 0), ("quantity", 1.5), ("target_price", 9),
])
def test_bad_plan_sends_nothing(live, fake, plan, answer, field, value):
    with pytest.raises(ValueError):
        bracket.place_bracket(live, dict(plan, **{field: value}), False)
    assert fake.sent() == []


@pytest.mark.parametrize("amo", [False, True])
def test_live_low_margin_sends_nothing(live, fake, plan, answer, amo):
    fake.available = 100
    bracket.place_bracket(live, plan, amo)
    assert fake.sent() == []


def test_live_margin_unreadable_sends_nothing(live, fake, plan, answer):
    fake.fail = {("margins", "orders")}
    with pytest.raises(Exception):
        bracket.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_paper_low_margin_is_allowed(practice, fake, plan, answer, monkeypatch, capsys):
    fake.available = 100
    monkeypatch.setattr(bracket, "wait_for_entry", lambda *a: None)
    bracket.place_bracket(practice, plan, False)
    assert len(practice.paper.load()) == 1
    assert "Not enough margin" in capsys.readouterr().out
    assert fake.sent() == []


def test_saying_no_sends_nothing(live, fake, plan, answer):
    answer("N")
    bracket.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_open_position_blocks_a_new_order(live, fake, plan, answer):
    fake.positions = [{"tradingsymbol": "IDEA", "exchange": "NSE", "quantity": 1}]
    bracket.place_bracket(live, plan, False)
    assert fake.sent() == []


def test_amo_places_the_entry_only(live, fake, plan, answer):
    bracket.place_bracket(live, plan, True)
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
    bracket.place_bracket(live, plan, False)
    assert [(o["transaction_type"], o["order_type"]) for o in fake.placed()] == [
        ("BUY", "LIMIT"), ("SELL", "SL-M"), ("SELL", "LIMIT")]  # stop-loss first
    assert fake.book[loser]["status"] == "CANCELLED"
    assert fake.book[winner]["status"] == "COMPLETE"


def test_stop_loss_failure_warns_and_skips_target(live, fake, answer, capsys):
    fake.fail = {("orders", "place")}
    filled = dict(exchange="NSE", tradingsymbol="IDEA", transaction_type="BUY",
                  filled_quantity=1, product="MIS")
    bracket.place_exits(live, filled, 11, 10, 0, "SL-M")
    assert len(fake.sent()) == 1
    assert "UNPROTECTED" in capsys.readouterr().out


def test_partial_target_fill_shrinks_the_stop(live, fake, monkeypatch):
    for number, kind in (("1", "LIMIT"), ("2", "SL-M")):
        fake.book[number] = dict(order_id=number, quantity=10, filled_quantity=0,
                                 status="OPEN", order_type=kind, average_price=0)
    fake.fill("1", 11, quantity=4)

    def stop(seconds):
        raise KeyboardInterrupt  # leave after one round

    monkeypatch.setattr(basics.time, "sleep", stop)
    monitoring.monitor(live, "1", "2")
    assert fake.book["2"]["quantity"] == 6


def test_modify_entry_and_planned_target_until_filled(practice, fake, monkeypatch):
    presses = iter(["m", "m"])

    def wait(seconds):
        key = next(presses, None)
        if key is None:
            fake.price = 10.1  # now the entry fills
        return key

    monkeypatch.setattr(keys, "wait", wait)
    choices = iter([0, 3])  # change price, then change target / stop-loss
    monkeypatch.setattr(ui, "choose", lambda *a: next(choices))
    typed(monkeypatch, "10.15", "Y", "11.5", "9.9")
    number = place(practice)
    plan = dict(target=11.0, trigger=9.5, limit=0, sl_type="SL-M")
    filled = bracket.wait_for_entry(practice, number, plan)
    assert filled["average_price"] == 10.1 and filled["price"] == 10.15
    assert (plan["target"], plan["trigger"]) == (11.5, 9.9)


@pytest.mark.parametrize("index, answers, field, value", [
    (0, ("10.3", "Y"), "trigger_price", 10.3),
    (1, ("11.4", "Y"), "price", 11.4),
])
def test_modify_exit(practice, monkeypatch, index, answers, field, value):
    target, stop = paper_trade(practice)
    monkeypatch.setattr(ui, "choose", lambda *a: index)
    typed(monkeypatch, *answers)
    editing.modify_exit(practice, target, stop)
    assert practice.read("orders", "get", stop if index == 0 else target)[-1][field] == value


def test_stop_above_market_is_refused(practice, monkeypatch):
    target, stop = paper_trade(practice)
    monkeypatch.setattr(ui, "choose", lambda *a: 0)
    typed(monkeypatch, "10.5")
    with pytest.raises(ValueError):
        editing.modify_exit(practice, target, stop)


@pytest.mark.usefixtures("clock")
def test_bracket_monitor_increases_exits(fake, live, timer, monkeypatch):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT"),
                 "s": dict(common, order_id="s", order_type="SL-M")}
    fake.positions = [held(15)]

    def wait(seconds):
        timer[0] += 31
        if timer[0] > 100:
            raise KeyboardInterrupt

    monkeypatch.setattr(bracket.keys, "wait", wait)
    monitoring.monitor(live, "t", "s")
    assert fake.book["t"]["quantity"] == fake.book["s"]["quantity"] == 15


@pytest.mark.usefixtures("clock")
def test_waiting_order_blocks_a_duplicate(fake, live, answer, plan, monkeypatch, capsys):
    monkeypatch.setattr(killswitch, "waiting", lambda k: [waiting_order()])
    bracket.place_bracket(live, plan, False)
    assert not fake.placed() and "77" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_track_entry_places_nothing_for_a_closed_position(fake, live, monkeypatch, capsys):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="BUY", quantity=1, filled_quantity=1,
                          average_price=10.4, price=10.4, status="COMPLETE", order_type="LIMIT")
    replies = iter(["11", "10.2", "SL-M", "Y"])
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))
    bracket.track_entry(live, "1")
    assert not fake.sent() and "already closed" in capsys.readouterr().out


def test_cnc_same_day_is_intraday_and_a_later_sell_pays_dp():
    def one(side, day, product="CNC"):
        return dict(exchange="NSE", tradingsymbol="IDEA", transaction_type=side,
                    product=product, quantity=1, day=day)

    parts, dp = charges.split_cnc([one("BUY", "d1"), one("SELL", "d1")])
    assert [o["product"] for _, o in parts] == ["MIS", "MIS"] and dp == [0, 0]
    parts, dp = charges.split_cnc([one("BUY", "d1"), one("SELL", "d2")])
    assert [o["product"] for _, o in parts] == ["CNC", "CNC"] and dp == [0, charges.DP_CHARGE]

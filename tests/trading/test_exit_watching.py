"""While a trade is open: manual closes, quantities, gaps and warnings."""
import pytest

from kite_cli_trader.safety import killswitch
from kite_cli_trader.trading.auto import planfile, store, trader
from kite_cli_trader.trading.orders import basics, bracket, monitoring
from helpers import TEN_ROW


def exits(fake, product="MIS"):
    for number, kind in (("1", "LIMIT"), ("2", "SL-M")):
        fake.book[number] = dict(order_id=number, exchange="NSE", tradingsymbol="IDEA",
                                 product=product, transaction_type="SELL", quantity=10,
                                 filled_quantity=0, status="OPEN", order_type=kind,
                                 average_price=0)


def rounds(monkeypatch, count):
    seen = []

    def sleep(seconds):
        seen.append(seconds)
        if len(seen) >= count:
            raise KeyboardInterrupt

    monkeypatch.setattr(basics.time, "sleep", sleep)


def held(quantity):
    return dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=quantity)


def live_trade(fake, live):
    live.charges = False
    e = trader.Engine(live, planfile.collect([("t.csv", [TEN_ROW])]), 1, dict(store.SETTINGS))
    e.tick()
    fake.fill("1", 10.4)
    fake.positions.append(held(10))
    e.tick()
    return e, e.state["trades"][0]


@pytest.fixture
def timer(monkeypatch):
    seconds = [0]
    monkeypatch.setattr(basics.time, "monotonic", lambda: seconds[0])
    return seconds


def run(e, timer, *moments):
    for timer[0] in moments:
        e.tick()


def gap_book(fake, price=10.0):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.price = price


@pytest.mark.usefixtures("clock")
def test_manual_close_cancels_both_exits(live, fake, monkeypatch):
    exits(fake)
    rounds(monkeypatch, 10)
    monitoring.monitor(live, "1", "2")  # no position at all
    assert fake.book["1"]["status"] == fake.book["2"]["status"] == "CANCELLED"


@pytest.mark.usefixtures("clock")
def test_partial_manual_close_shrinks_exits(live, fake, monkeypatch):
    exits(fake)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=6)]
    rounds(monkeypatch, 3)
    monitoring.monitor(live, "1", "2")
    assert fake.book["1"]["quantity"] == fake.book["2"]["quantity"] == 6


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("product, quantity", [("MIS", 10), ("CNC", 0)])
def test_exits_stay_when_held_or_unknowable(live, fake, monkeypatch, product, quantity):
    exits(fake, product)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product=product,
                           quantity=quantity)]
    rounds(monkeypatch, 4)
    monitoring.monitor(live, "1", "2")
    assert fake.book["1"]["status"] == fake.book["2"]["status"] == "OPEN"


@pytest.mark.usefixtures("clock")
def test_close_never_sells_more_than_is_held(fake, live):
    e, t = live_trade(fake, live)
    fake.positions[:] = [held(4)]  # 6 sold by hand
    e.close_now(t, "square-off time")
    assert fake.placed()[-1]["quantity"] == "4"
    fake.fill(t["close_id"], 10.4)
    e.tick()
    assert t["pnl"] == 0


@pytest.mark.usefixtures("clock")
def test_interrupted_close_with_no_position_sends_nothing(fake, live):
    e, t = live_trade(fake, live)
    fake.book["2"]["status"] = fake.book["3"]["status"] = "CANCELLED"
    t["old"], t["sl_id"], t["target_id"] = [fake.book["2"], fake.book["3"]], None, None
    fake.positions.clear()
    sent = len(fake.placed())
    e.tick()
    assert len(fake.placed()) == sent and t["state"] == "manual"


@pytest.mark.usefixtures("clock")
def test_unfilled_close_order_warns(fake, live, capsys):
    e, t = live_trade(fake, live)
    e.close_now(t, "square-off time")
    for _ in range(8):
        e.tick()
    assert "has not filled" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_stop_limit_jumped_warns(fake, live, monkeypatch, capsys):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.positions, fake.price = [held(1)], 10.15

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(bracket.keys, "wait", stop)
    monitoring.monitor(live, "t", "s")
    assert "NOT FILLING" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_unreadable_positions_after_fill_is_loud(fake, live, capsys):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="BUY", quantity=10, filled_quantity=4,
                          average_price=10.4, status="CANCELLED")
    fake.fail.add(("portfolio", "positions"))
    assert bracket.wait_for_entry(live, "1") is None
    assert "NO stop-loss" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("position", [4, 15])
def test_exits_follow_the_position(fake, live, timer, position):
    e, t = live_trade(fake, live)
    fake.positions[:] = [held(position)]
    run(e, timer, 0, 5, 31, 37)
    assert fake.book["2"]["quantity"] == fake.book["3"]["quantity"] == position
    assert t["qty"] == position


@pytest.mark.usefixtures("clock")
def test_exit_edited_by_hand_is_restored_after_two_reads(fake, live, timer):
    e, t = live_trade(fake, live)
    fake.book["2"]["quantity"] = 3
    run(e, timer, 0, 31)
    assert fake.book["2"]["quantity"] == 3  # seen once, not changed yet
    run(e, timer, 37)
    assert fake.book["2"]["quantity"] == 10


@pytest.mark.usefixtures("clock")
def test_no_increase_when_other_exit_orders_exist(fake, live, timer, monkeypatch):
    e, t = live_trade(fake, live)
    other = dict(fake.book["2"], order_id="99")
    monkeypatch.setattr(killswitch, "waiting", lambda k: [other])
    fake.positions[:] = [held(15)]
    run(e, timer, 0, 31, 37)
    assert fake.book["2"]["quantity"] == fake.book["3"]["quantity"] == 10


@pytest.mark.usefixtures("clock")
def test_gap_of_one_percent_exits_at_market(fake, live, monkeypatch):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.positions, fake.price = [held(10)], 10.0
    reply = fake.reply

    def filling(args):
        result = reply(args)
        if args[:2] == ("orders", "place"):
            fake.fill(result["order_id"], 10.0)
        return result

    monkeypatch.setattr(fake, "reply", filling)
    monitoring.monitor(live, "t", "s")
    assert fake.book["t"]["status"] == fake.book["s"]["status"] == "CANCELLED"
    assert [(o["order_type"], o["quantity"]) for o in fake.placed()] == [("MARKET", "10")]


@pytest.mark.usefixtures("clock")
def test_gap_with_unreadable_positions_still_warns(fake, live, monkeypatch, capsys):
    gap_book(fake)
    fake.fail.add(("portfolio", "positions"))

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(bracket.keys, "wait", stop)
    monitoring.monitor(live, "t", "s")
    assert "NOT FILLING" in capsys.readouterr().out and not fake.sent()


@pytest.mark.usefixtures("clock")
def test_gap_exit_warns_about_extra_quantity(fake, live, capsys):
    gap_book(fake)
    fake.positions = [held(15)]
    monitoring.gap_exit(live, "t", "s", 10, None)
    assert "5 more" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_auto_sees_manual_close_after_a_partial_exit(fake, live):
    from helpers import AUTO_ROW

    live.charges = False
    e = trader.Engine(live, planfile.collect([("t", [dict(AUTO_ROW, symbol="A", quantity=10)])]), 1,
                    dict(store.SETTINGS))
    e.tick()
    fake.fill("1", 10.4)
    fake.positions = [dict(exchange="NSE", tradingsymbol="A", product="MIS", quantity=10)]
    e.tick()
    fake.fill("3", 11.0, quantity=4)  # target partly fills
    fake.positions = []               # then the rest is sold by hand
    e.tick()
    e.tick()
    assert fake.book["2"]["status"] == fake.book["3"]["status"] == "CANCELLED"

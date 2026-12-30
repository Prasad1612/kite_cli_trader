"""Manual closes, loss limits, tick / lot checks, phone alerts and holidays."""
from datetime import date, datetime

import pytest

from kite_cli_trader import auto, holidays, instruments, limits, notify, orders, paper
from test_auto import clock, engine, fill_entry, close  # noqa: F401  (clock is a fixture)

DAY = date(2026, 12, 29)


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

    monkeypatch.setattr(orders.time, "sleep", sleep)


def test_manual_close_cancels_both_exits(live, fake, monkeypatch):
    exits(fake)
    rounds(monkeypatch, 10)
    orders.monitor(live, "1", "2")  # no position at all
    assert fake.book["1"]["status"] == fake.book["2"]["status"] == "CANCELLED"


def test_partial_manual_close_shrinks_exits(live, fake, monkeypatch):
    exits(fake)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=6)]
    rounds(monkeypatch, 3)
    orders.monitor(live, "1", "2")
    assert fake.book["1"]["quantity"] == fake.book["2"]["quantity"] == 6


@pytest.mark.parametrize("product, quantity", [("MIS", 10), ("CNC", 0)])
def test_exits_stay_when_held_or_unknowable(live, fake, monkeypatch, product, quantity):
    exits(fake, product)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product=product,
                           quantity=quantity)]
    rounds(monkeypatch, 4)
    orders.monitor(live, "1", "2")
    assert fake.book["1"]["status"] == fake.book["2"]["status"] == "OPEN"


def test_week_and_month_totals(live):
    for day, pnl in ((1, -100), (28, -20), (29, -5)):
        limits.record(live, day, pnl, date(2026, 12, day))
    assert limits.totals(live, DAY) == dict(daily=-5, weekly=-25, monthly=-125)


@pytest.mark.parametrize("period", limits.PERIODS)
def test_reached_limit_blocks_only_when_on(fake, live, period):
    e = engine(live, 1)
    limits.record(live, "x", -100, DAY)
    e.cfg[f"{period}_loss_limit"] = 100
    assert not e.blocked()
    e.cfg[f"{period}_loss_on"] = True
    e.tick()
    assert "loss limit" in e.blocked() and not fake.placed()


def test_trade_too_big_for_what_is_left_is_not_taken(fake, live):
    e = engine(live, 3)
    e.cfg.update(daily_loss_on=True, daily_loss_limit=0.5)  # each plan risks about 0.20
    e.tick()
    assert len(fake.placed()) == 2


def test_auto_result_is_recorded(fake, live):
    e = engine(live, 1, "A")
    e.tick()
    fill_entry(fake, e, "1")
    close(fake, e, "2", 10.2)
    assert limits.totals(live, DAY)["daily"] == pytest.approx(-0.2)


def test_tick_and_lot(fake, live, monkeypatch):
    normal = fake.reply
    info = dict(exchange="NFO", tradingsymbol="X", tick_size=0.05, lot_size=65)
    monkeypatch.setattr(fake, "reply", lambda a: {"matches": [info]}
                        if a[:2] == ("market", "resolve") else normal(a))
    instruments.check(live, "NFO", "X", 130, price=10.15)
    with pytest.raises(ValueError, match="lot size"):
        instruments.check(live, "NFO", "X", 100)
    with pytest.raises(ValueError, match="tick size"):
        instruments.check(live, "NFO", "X", 65, price=10.12)


def test_holidays(monkeypatch):
    assert not holidays.trading_day(date(2027, 1, 26))
    assert holidays.trading_day(date(2027, 1, 27))
    assert paper.session_day(datetime(2027, 1, 25, 16, 0)) == "2027-01-27"
    with open(holidays.FILE, "w", encoding="utf-8") as f:
        f.write("2027-01-27  # added by hand\n")
    assert not holidays.trading_day(date(2027, 1, 27))


def test_only_warnings_reach_the_phone(monkeypatch):
    import io
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, text: sent.append(text))
    watcher = notify.Watcher(io.StringIO(), ("t", "c"), "LIVE")
    watcher.write("all fine\n!!! NO STOP-LOSS\n!!! NO STOP-LOSS\n")
    watcher.queue.join()
    assert sent == ["[LIVE] !!! NO STOP-LOSS"]

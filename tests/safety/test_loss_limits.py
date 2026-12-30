"""Loss limits in rupees or percent."""
from datetime import date

import pytest

from kite_cli_trader.safety import limits
from kite_cli_trader.trading.auto import planfile, store, trader
from kite_cli_trader.trading.orders import bracket
from kite_cli_trader.ui import common as ui
from helpers import TEN_ROW, auto_engine, close, fill_entry


def limit_engine(kite, **cfg):
    kite.charges = False
    return trader.Engine(kite, planfile.collect([("t.csv", [dict(TEN_ROW)])]), 1, dict(store.SETTINGS, **cfg))


def percent_day(value, **more):
    return dict(daily_loss_on=True, daily_loss_type="percent", daily_loss_percent=value, **more)


BRACKET = dict(segment="NSE", product_type="MIS", side="BUY", entry_order_type="LIMIT",
               sl_type="SL-M", symbol="IDEA", quantity=10, entry_price=10.4,
               target_price=11.0, stop_loss_trigger=10.2)


DAY = date(2026, 12, 29)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("pct, placed", [(1, 0), (2, 1)])  # 1.04 and 2.08 of 104.00
def test_per_trade_percent_of_trade_amount(fake, live, pct, placed):
    limit_engine(live, trade_loss_on=True, trade_loss_type="percent", trade_loss_percent=pct).tick()
    assert len(fake.placed()) == placed


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("rupees, placed", [(1.5, 0), (2, 1)])
def test_per_trade_amount(fake, live, rupees, placed):
    limit_engine(live, trade_loss_on=True, trade_loss_type="amount", trade_loss_limit=rupees).tick()
    assert len(fake.placed()) == placed


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("pct, placed", [(0.1, 0), (0.2, 1)])  # 1.00 and 2.00 of 1000
def test_day_percent_of_starting_margin(fake, live, pct, placed):
    limit_engine(live, **percent_day(pct)).tick()
    assert len(fake.placed()) == placed


@pytest.mark.usefixtures("clock")
def test_starting_margin_does_not_move_during_the_day(fake, live):
    cfg = percent_day(1)
    assert limits.room(live, cfg)[0] == 10
    fake.available = 200
    assert limits.room(live, cfg)[0] == 10


@pytest.mark.usefixtures("clock")
def test_fixed_capital(fake, live):
    cfg = percent_day(2, capital_source="fixed", capital_amount=50000)
    assert limits.room(live, cfg) == (1000, "daily")


@pytest.mark.usefixtures("clock")
def test_unreadable_margin_places_nothing(fake, live):
    fake.fail.add(("user", "margins"))
    e = limit_engine(live, **percent_day(1))
    e.tick()
    assert not fake.placed() and "cannot be checked" in e.blocked()


@pytest.mark.usefixtures("clock")
def test_menu_sets_percent(fake, live, monkeypatch):
    picks = iter([0, 1])  # per trade, % of trade amount
    monkeypatch.setattr(ui, "choose", lambda *a, **k: next(picks))
    monkeypatch.setattr(limits, "ask", lambda *a, **k: "1.5")
    limits.menu(live)
    assert limits.trade_limit(limits.load(limits.SETTINGS_FILE), 1000) == 15


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("pick, placed", [(None, 0), (0, 0), (1, 1)])
def test_manual_trade_over_limit_needs_a_click(fake, live, monkeypatch, pick, placed):

    live.charges = False
    limits.write(limits.SETTINGS_FILE, dict(trade_loss_on=True, trade_loss_limit=1))
    monkeypatch.setattr(ui, "choose", lambda *a, **k: pick)
    monkeypatch.setattr("builtins.input", lambda *a: "Y")  # typing Y alone is not enough
    monkeypatch.setattr(bracket, "wait_and_protect", lambda *a: None)
    bracket.place_bracket(live, dict(BRACKET), False)
    assert len(fake.placed()) == placed


@pytest.mark.usefixtures("clock")
def test_manual_warnings_include_open_and_lost(fake, live):
    limits.write(limits.SETTINGS_FILE, dict(daily_loss_on=True, daily_loss_limit=5))
    assert not limits.warnings(live, 2, 100)
    limits.record(live, "x", -4)
    assert "at risk" in limits.warnings(live, 2, 100)[0]
    limits.record(live, "y", -1)
    assert "already reached" in limits.warnings(live)[0]


@pytest.mark.usefixtures("clock")
def test_week_and_month_totals(live):
    for day, pnl in ((1, -100), (28, -20), (29, -5)):
        limits.record(live, day, pnl, date(2026, 12, day))
    assert limits.totals(live, DAY) == dict(daily=-5, weekly=-25, monthly=-125)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("period", limits.PERIODS)
def test_reached_limit_blocks_only_when_on(fake, live, period):
    e = auto_engine(live, 1)
    limits.record(live, "x", -100, DAY)
    e.cfg[f"{period}_loss_limit"] = 100
    assert not e.blocked()
    e.cfg[f"{period}_loss_on"] = True
    e.tick()
    assert "loss limit" in e.blocked() and not fake.placed()


@pytest.mark.usefixtures("clock")
def test_trade_too_big_for_what_is_left_is_not_taken(fake, live):
    e = auto_engine(live, 3)
    e.cfg.update(daily_loss_on=True, daily_loss_limit=0.5)  # each plan risks about 0.20
    e.tick()
    assert len(fake.placed()) == 2


@pytest.mark.usefixtures("clock")
def test_auto_result_is_recorded(fake, live):
    e = auto_engine(live, 1, "A")
    e.tick()
    fill_entry(fake, e, "1")
    close(fake, e, "2", 10.2)
    assert limits.totals(live, DAY)["daily"] == pytest.approx(-0.2)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("text", ["nan", "inf"])
def test_bad_hand_pnl_is_refused(fake, live, monkeypatch, text):
    from kite_cli_trader.safety import limits
    from kite_cli_trader.ui import common as ui

    monkeypatch.setattr(ui, "choose", lambda *a, **k: 5)
    monkeypatch.setattr(limits, "ask", lambda *a, **k: text)
    with pytest.raises(ValueError):
        limits.menu(live)
    assert limits.totals(live)["daily"] == 0

"""Regressions for the fixed bugs, and the added menu commands."""
import pytest

from kite_cli_trader import alerts, auto, commands, dashboard, orders, toolbox, ui
from test_auto import ROW, clock, engine, fill_entry  # noqa: F401  (clock is a fixture)


def typed(monkeypatch, *values):
    replies = iter(values)
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))


def test_kill_from_another_window_stops_entries(fake, live):
    e = engine(live, 1)
    auto.halt_today(live, "kill switch used")  # as `--kill` in a second terminal does
    e.tick()
    assert not fake.placed() and e.state["halted"]
    assert auto.load_state(live)["halted"]  # the engine did not overwrite it


def test_resume_after_kill_still_works(fake, live):
    auto.halt_today(live, "kill switch used")
    e = engine(live, 1)
    e.state["halted"] = ""  # the RESUME prompt
    e.tick()
    assert len(fake.placed()) == 1


def test_restart_without_stop_loss_id_adopts_the_waiting_one(fake, live, monkeypatch):
    e = engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    e.state["trades"][0]["sl_id"] = None
    e.save()
    monkeypatch.setattr(orders, "market_open", lambda: True)
    again = engine(live, 1)
    before = len(fake.placed())
    again.tick()
    assert again.state["trades"][0]["sl_id"] == "2" and len(fake.placed()) == before


def test_interrupted_close_is_finished(fake, live):
    e = engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    fake.book["2"]["status"] = "CANCELLED"
    trade = e.state["trades"][0]
    trade["old"], trade["sl_id"] = [fake.book["2"]], None
    e.tick()
    assert trade["state"] == "closing" and fake.placed()[-1]["order_type"] == "MARKET"


def test_old_rejected_target_is_not_blamed_on_kill_switch(fake, live):
    e = engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    fake.book["3"]["status"] = "REJECTED"
    e.tick()
    e.after_kill(set())
    assert e.state["trades"][0]["state"] == "open"


def test_bulk_alerts_with_a_comparison_alert(fake, live):
    fake.alerts = [dict(lhs_tradingsymbol="A", lhs_exchange="NSE", operator=">",
                        rhs_type="instrument", rhs_constant=None)]
    import os
    os.makedirs(os.path.dirname(alerts.INPUT))
    with open(alerts.INPUT, "w", encoding="utf-8") as f:
        f.write("symbol,exchange,operator,price\nIDEA,NSE,>=,11\n")
    alerts.bulk_create(live)
    assert len(fake.sent()) == 1


def test_t1_holdings_are_counted(monkeypatch):
    seen = []
    monkeypatch.setattr(dashboard, "table", lambda title, cols, rows: seen.extend(rows))
    dashboard.book("h", [dict(tradingsymbol="A", exchange="NSE", quantity=0, t1_quantity=5,
                              average_price=10, last_price=11, pnl=5)])
    assert seen[0][2] == "5" and "+10.00" in seen[0][6]


def test_windows_paths_survive():
    assert toolbox.split(r"margins basket --file C:\x\b.json", windows=True)[-1] == r"C:\x\b.json"


def test_option_chain_and_ticks_arguments(fake, live, monkeypatch):
    choices = iter([1])
    monkeypatch.setattr(ui, "choose", lambda *a, **k: next(choices))
    typed(monkeypatch, "banknifty", "", "5")
    commands.option_chain(live)
    assert fake.calls[-1] == ("options", "chain", "BANKNIFTY", "--expiry", "nearest",
                              "--strikes", "5", "--watch")
    choices = iter([2, 0])
    typed(monkeypatch, "nse:nifty 50, nse:infy", "0", "60")
    commands.stream_ticks(live)
    assert fake.calls[-1] == ("stream", "ticks", "--mode", "full", "--limit", "0",
                              "--timeout-seconds", "60", "NSE:NIFTY 50", "NSE:INFY")


@pytest.mark.parametrize("mode", ["live", "practice"])
def test_new_order_and_alert_selection_stay_safe(fake, request, monkeypatch, mode):
    kite = request.getfixturevalue(mode)
    typed(monkeypatch, "", "", "", "", "1", "10", "N")
    commands.new_order(kite)
    fake.alerts = [dict(uuid="u1", name="a", status="enabled")]
    monkeypatch.setattr(ui, "multi", lambda *a: [0])
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 2)
    typed(monkeypatch, "N")
    commands.alerts_selected(kite)
    assert fake.sent() == []

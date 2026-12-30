"""Price alerts and Telegram warnings."""
import io
import os
import sys

import pytest

from kite_cli_trader import app
from kite_cli_trader.features import alerts
from kite_cli_trader.safety import notify
from kite_cli_trader.ui import common as ui, live
from helpers import Terminal


@pytest.mark.parametrize("is_live", [True, False])
def test_bulk_alerts(fake, answer, monkeypatch, is_live):
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 0)  # the first file
    answer("Y" if is_live else "N")
    os.makedirs(os.path.dirname(alerts.INPUT))
    with open(alerts.INPUT, "w", encoding="utf-8") as f:
        f.write("name,symbol,exchange,operator,price,tags\n"
                "a,IDEA,NSE,>=,11,\nb,INFY,NSE,>=,1500,\nc,BAD,NSE,>=,oops,\n")
    fake.alerts = [dict(lhs_tradingsymbol="INFY", lhs_exchange="NSE", operator=">=",
                        rhs_constant=1500)]
    alerts.bulk_create(app.Kite(live=is_live))
    assert len(fake.sent()) == (1 if is_live else 0)  # duplicate and bad row skipped
    assert os.path.exists(alerts.ERRORS)


@pytest.mark.usefixtures("clock")
def test_bulk_alerts_with_a_comparison_alert(fake, live, answer, monkeypatch):
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 0)
    fake.alerts = [dict(lhs_tradingsymbol="A", lhs_exchange="NSE", operator=">",
                        rhs_type="instrument", rhs_constant=None)]
    import os
    os.makedirs(os.path.dirname(alerts.INPUT))
    with open(alerts.INPUT, "w", encoding="utf-8") as f:
        f.write("symbol,exchange,operator,price\nIDEA,NSE,>=,11\n")
    alerts.bulk_create(live)
    assert len(fake.sent()) == 1


@pytest.mark.usefixtures("clock")
def test_only_warnings_reach_the_phone(monkeypatch):
    import io
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, text: sent.append(text))
    watcher = notify.Watcher(io.StringIO(), ("t", "c"), "LIVE")
    watcher.write("all fine\n!!! NO STOP-LOSS\n!!! NO STOP-LOSS\n")
    watcher.queue.join()
    assert sent == ["[LIVE] !!! NO STOP-LOSS"]


@pytest.mark.usefixtures("clock")
def test_repeated_auto_warning_is_sent_once(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, text: sent.append(text))
    watcher = notify.Watcher(io.StringIO(), ("t", "c"), "LIVE")
    watcher.write("[10:00:00] !!! Entry cancel not confirmed.\n"
                  "[10:00:05] !!! Entry cancel not confirmed.\n")
    watcher.queue.join()
    assert len(sent) == 1


@pytest.mark.usefixtures("market_clock")
def test_live_screen_still_sends_phone_alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, text: sent.append(text))
    watcher = notify.Watcher(Terminal(), ("t", "c"), "LIVE")
    monkeypatch.setattr(sys, "stdout", watcher)
    screen = live.Screen([])
    live.Capture(screen.terminal, screen.events, screen.alerts).write("!!! NO STOP\n")
    watcher.queue.join()
    assert sent == ["[LIVE] !!! NO STOP"]

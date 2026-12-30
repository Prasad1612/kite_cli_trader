"""Bugs found on review."""
import io
from datetime import date

from kite_cli_trader import holidays, notify, orders
from test_auto import clock, engine, fill_entry  # noqa: F401  (clock is a fixture)


def test_auto_sees_manual_close_after_a_partial_exit(fake, live):
    from test_auto import ROW
    from kite_cli_trader import auto

    live.charges = False
    e = auto.Engine(live, auto.collect([("t", [dict(ROW, symbol="A", quantity=10)])]), 1,
                    dict(auto.SETTINGS))
    e.tick()
    fake.fill("1", 10.4)
    fake.positions = [dict(exchange="NSE", tradingsymbol="A", product="MIS", quantity=10)]
    e.tick()
    fake.fill("3", 11.0, quantity=4)  # target partly fills
    fake.positions = []               # then the rest is sold by hand
    e.tick()
    e.tick()
    assert fake.book["2"]["status"] == fake.book["3"]["status"] == "CANCELLED"


def test_track_entry_places_nothing_for_a_closed_position(fake, live, monkeypatch, capsys):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="BUY", quantity=1, filled_quantity=1,
                          average_price=10.4, price=10.4, status="COMPLETE", order_type="LIMIT")
    replies = iter(["11", "10.2", "SL-M", "Y"])
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))
    orders.track_entry(live, "1")
    assert not fake.sent() and "already closed" in capsys.readouterr().out


def test_repeated_auto_warning_is_sent_once(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, text: sent.append(text))
    watcher = notify.Watcher(io.StringIO(), ("t", "c"), "LIVE")
    watcher.write("[10:00:00] !!! Entry cancel not confirmed.\n"
                  "[10:00:05] !!! Entry cancel not confirmed.\n")
    watcher.queue.join()
    assert len(sent) == 1


def test_a_typo_in_holidays_file_does_not_stop_the_program(capsys):
    with open(holidays.FILE, "w", encoding="utf-8") as f:
        f.write("26-01-2028\n2028-01-27\n")
    assert not holidays.trading_day(date(2028, 1, 27))
    assert "26-01-2028" in capsys.readouterr().out

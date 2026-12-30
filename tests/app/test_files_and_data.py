"""Trade files, holdings, charges, tick / lot sizes and holidays."""
import csv
import os
from datetime import date, datetime

import pytest

from kite_cli_trader.core import paper
from kite_cli_trader.features import dashboard, sheets
from kite_cli_trader.market import charges, holidays, instruments


def test_csv_plans_get_margin_and_ratio(live, fake, plan, monkeypatch):
    os.makedirs(os.path.dirname(sheets.CSV_FILE))
    with open(sheets.CSV_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, plan)
        writer.writeheader()
        writer.writerow(plan)
    monkeypatch.setattr(sheets, "choose", lambda *a, **k: 0)
    chosen = sheets.load_file(live)
    assert (chosen["required_amount"], chosen["risk_reward"]) == (500.0, 3.0)
    with open(sheets.CSV_FILE, newline="", encoding="utf-8-sig") as f:
        assert next(csv.DictReader(f))["required_amount"] == "500.0"
    assert fake.sent() == []


def test_excel_plans(live, plan, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    os.makedirs(os.path.dirname(sheets.EXCEL_FILE))
    book = openpyxl.Workbook()
    book.active.append(list(plan))
    book.active.append(list(plan.values()))
    book.save(sheets.EXCEL_FILE)
    monkeypatch.setattr(sheets, "choose", lambda *a, **k: 0)
    assert sheets.load_file(live)["symbol"] == "IDEA"


def test_charges_failure_does_not_raise(live, fake):
    fake.fail = {("margins", "charges")}
    assert charges.fetch(live, [{}]) is None


@pytest.mark.usefixtures("clock")
def test_t1_holdings_are_counted(monkeypatch):
    seen = []
    monkeypatch.setattr(dashboard, "table", lambda title, cols, rows: seen.extend(rows))
    dashboard.book("h", [dict(tradingsymbol="A", exchange="NSE", quantity=0, t1_quantity=5,
                              average_price=10, last_price=11, pnl=5)])
    assert seen[0][2] == "5" and "+10.00" in seen[0][6]


@pytest.mark.usefixtures("clock")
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


@pytest.mark.usefixtures("clock")
def test_holidays(monkeypatch):
    assert not holidays.trading_day(date(2027, 1, 26))
    assert holidays.trading_day(date(2027, 1, 27))
    assert paper.session_day(datetime(2027, 1, 25, 16, 0)) == "2027-01-27"
    with open(holidays.FILE, "w", encoding="utf-8") as f:
        f.write("2027-01-27  # added by hand\n")
    assert not holidays.trading_day(date(2027, 1, 27))


@pytest.mark.usefixtures("clock")
def test_a_typo_in_holidays_file_does_not_stop_the_program(capsys):
    with open(holidays.FILE, "w", encoding="utf-8") as f:
        f.write("26-01-2028\n2028-01-27\n")
    assert not holidays.trading_day(date(2028, 1, 27))
    assert "26-01-2028" in capsys.readouterr().out

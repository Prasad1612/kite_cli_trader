"""Start-up options, trade files, alerts, charges and menu colours."""
import csv
import io
import os
import sys

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output

from kite_cli_trader import alerts, app, charges, selector, sheets, toolbox, ui


@pytest.fixture
def started(monkeypatch):
    """Run app.run without opening the menu; returns the Kite objects it made."""
    made = []
    monkeypatch.setattr(app.toolbox, "main_menu", lambda kite, plan: made.append(kite))
    monkeypatch.setattr(app.os, "system", lambda command: 0)
    monkeypatch.setattr(ui, "live", True)
    monkeypatch.setattr(ui, "mouse", True)

    def start(*args):
        monkeypatch.setattr(sys, "argv", ["main.py", *args])
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
        app.run({})
        return made[-1]
    return start


@pytest.mark.parametrize("args, is_live", [((), True), (("--live",), True),
                                           (("--paper",), False),
                                           (("--paper", "--live"), False)])
def test_start_up_mode(started, args, is_live):
    assert started(*args).live is is_live
    assert ui.live is is_live


def test_mistyped_option_never_goes_live(started):
    with pytest.raises(SystemExit):
        started("--papr")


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


@pytest.mark.parametrize("is_live", [True, False])
def test_bulk_alerts(fake, is_live):
    os.makedirs(os.path.dirname(alerts.INPUT))
    with open(alerts.INPUT, "w", encoding="utf-8") as f:
        f.write("name,symbol,exchange,operator,price,tags\n"
                "a,IDEA,NSE,>=,11,\nb,INFY,NSE,>=,1500,\nc,BAD,NSE,>=,oops,\n")
    fake.alerts = [dict(lhs_tradingsymbol="INFY", lhs_exchange="NSE", operator=">=",
                        rhs_constant=1500)]
    alerts.bulk_create(app.Kite(live=is_live))
    assert len(fake.sent()) == (1 if is_live else 0)  # duplicate and bad row skipped
    assert os.path.exists(alerts.ERRORS)


def test_charges_failure_does_not_raise(live, fake):
    fake.fail = {("margins", "charges")}
    assert charges.fetch(live, [{}]) is None


def test_menu_actions_are_all_callable():
    for items in toolbox.submenus({}).values():
        assert all(callable(action) for *_, action in items)


@pytest.mark.parametrize("is_live, colour", [(True, "48;5;52"), (False, "48;5;22")])
def test_selection_colour(monkeypatch, is_live, colour):
    monkeypatch.setattr(selector, "create_output", lambda **k: None)
    screen = io.StringIO()
    with create_pipe_input() as keys:
        keys.send_text("\r")
        chosen = selector.select("KITE", [("", [("first", "", "Row", "")])], live=is_live,
                                 input=keys,
                                 output=Vt100_Output(screen, lambda: Size(30, 80)))
    assert chosen == "first"
    assert colour in screen.getvalue()

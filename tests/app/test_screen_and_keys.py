"""Menus, clicks, key presses and command input."""
import io
import sys
import types

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output

from kite_cli_trader.features import commands
from kite_cli_trader.ui import common as ui, keys, menus, selector
from helpers import typed


@pytest.mark.usefixtures("clock")
def test_panel_click_or_type(monkeypatch):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from kite_cli_trader.ui import panel

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("all\r")
        assert panel.show("t", "h", ["row"], [("Back", "", "button")]) == "all"


def test_menu_actions_are_all_callable():
    for items in menus.submenus({}).values():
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


@pytest.mark.usefixtures("market_clock")
@pytest.mark.parametrize("presses, expected", [(["\xe0", "K"], None), (["\x00", "Q"], None),
                                               (["K"], "k")])
def test_windows_arrow_keys_are_not_commands(monkeypatch, presses, expected):
    queue = list(presses)
    fake = types.SimpleNamespace(kbhit=lambda: bool(queue), getwch=lambda: queue.pop(0))
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(keys.sys, "platform", "win32")
    monkeypatch.setattr(keys.sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(keys.time, "sleep", lambda s: None)
    assert keys.wait(0.05) == expected


@pytest.mark.usefixtures("clock")
def test_windows_paths_survive():
    assert menus.split(r"margins basket --file C:\x\b.json", windows=True)[-1] == r"C:\x\b.json"


@pytest.mark.usefixtures("clock")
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


@pytest.mark.usefixtures("clock")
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

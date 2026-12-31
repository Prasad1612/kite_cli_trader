"""Orders outside the circuit safe zone or above the freeze quantity are never sent."""
import pytest

from kite_cli_trader.safety import circuit
from kite_cli_trader.trading.orders import bracket
from kite_cli_trader.ui import prompts
from helpers import auto_engine


@pytest.mark.parametrize("change", [
    dict(circuits=(5.0, 10.9)),   # target above the upper circuit
    dict(circuits=(10.3, 20.0)),  # stop-loss below the lower circuit
    dict(circuits=(5.0, 11.02)),  # target inside the circuit but not the safe zone
    dict(circuits=(0, 0)),        # limits unknown
    dict(freeze=0, fail={("market", "resolve")}),
    dict(depth={"buy": [{"quantity": 5}], "sell": [{"quantity": 0}]}),
])
def test_unsafe_bracket_is_not_sent(fake, live, answer, plan, market_clock, change, capsys):
    live.charges = False
    vars(fake).update(change)
    with pytest.raises(circuit.Blocked):
        bracket.place_bracket(live, plan, False)
    assert not fake.sent()
    assert "ORDER NOT SENT" in capsys.readouterr().out


def test_quantity_above_freeze_is_not_sent(fake, live, answer, plan, market_clock):
    live.charges = False
    fake.freeze = 5
    with pytest.raises(circuit.Blocked):
        bracket.place_bracket(live, dict(plan, quantity=6), False)
    assert not fake.sent()


def test_auto_trader_skips_unsafe_plan_and_warns_once(fake, live, market_clock, capsys):
    fake.circuits = (5.0, 10.9)
    engine = auto_engine(live, 1, "A")
    engine.tick()
    engine.tick()
    assert not fake.sent()
    assert capsys.readouterr().out.count("ORDER NOT SENT") == 1


def test_exit_is_judged_by_the_real_circuits(fake, live):
    fake.circuits = (10.2, 11.0)
    circuit.check(live, "NSE", "IDEA", {"Target": 11.0, "Trigger": 10.2}, exit_order=True)
    with pytest.raises(circuit.Blocked):
        circuit.check(live, "NSE", "IDEA", {"Target": 11.5}, exit_order=True)
    fake.fail = {("market", "quote")}
    circuit.check(live, "NSE", "IDEA", {"Trigger": 10.2}, exit_order=True)


def test_menu_order_outside_circuits_is_not_sent(fake, live, answer):
    with pytest.raises(circuit.Blocked):
        prompts.change(live, "orders", "place", "--exchange", "NSE", "--tradingsymbol", "IDEA",
                       "--quantity", "1", "--price", "25")
    assert not fake.sent()

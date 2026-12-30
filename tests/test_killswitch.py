"""Kill switch and modify-while-waiting, on the paper account and the fake live kite."""
import pytest

from kite_cli_trader import keys, killswitch, orders, ui
from kite_cli_trader.kite import flags


def typed(monkeypatch, *answers):
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))


def place(kite, **changes):
    order = dict(exchange="NSE", tradingsymbol="IDEA", transaction_type="BUY",
                 order_type="LIMIT", quantity=1, product="MIS", price=10.0)
    order.update(changes)
    return kite.write("orders", "place", *flags(**order))["order_id"]


def open_trade(kite):
    """A filled entry with its stop-loss and target still waiting."""
    place(kite, order_type="MARKET", price=None)
    kite.read("orders", "list")
    stop = place(kite, transaction_type="SELL", order_type="SL-M", trigger_price=10.2, price=None)
    target = place(kite, transaction_type="SELL", price=11.0)
    return target, stop


def statuses(kite):
    return [o["status"] for o in kite.read("orders", "list")]


def quantity(kite):
    return sum(p["quantity"] for p in kite.read("portfolio", "positions")["net"])


def test_all_cancels_then_closes(practice, fake, monkeypatch):
    open_trade(practice)
    typed(monkeypatch, "ALL", "Y")
    killswitch.run(practice)
    assert statuses(practice) == ["COMPLETE", "CANCELLED", "CANCELLED", "COMPLETE"]
    assert quantity(practice) == 0
    assert fake.sent() == []


def test_closing_a_position_also_cancels_its_exits(practice, monkeypatch):
    open_trade(practice)
    typed(monkeypatch, "P", "Y")
    killswitch.run(practice)
    assert "TRIGGER PENDING" not in statuses(practice) and "OPEN" not in statuses(practice)
    assert quantity(practice) == 0


@pytest.mark.parametrize("answers", [("",), ("ALL", "N")])
def test_backing_out_changes_nothing(practice, monkeypatch, answers):
    open_trade(practice)
    before = statuses(practice)
    typed(monkeypatch, *answers)
    assert killswitch.run(practice) is None
    assert statuses(practice) == before


def test_stuck_cancel_leaves_that_position_alone(live, fake, monkeypatch):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="SELL", quantity=1, status="OPEN", filled_quantity=0)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1)]
    fake.fail = {("orders", "cancel"), ("gtt", "list")}
    original = fake.reply
    monkeypatch.setattr(fake, "reply", lambda a: list(fake.book.values())
                        if a[:2] == ("orders", "list") else original(a))
    typed(monkeypatch, "ALL", "Y")
    killswitch.run(live)
    assert fake.placed() == []


def test_holdings_sold_today_are_not_bought_back(live, fake):
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="CNC", quantity=-5)]
    assert killswitch.running(live) == []


def test_modify_entry_and_planned_target_until_filled(practice, fake, monkeypatch):
    presses = iter(["m", "m"])

    def wait(seconds):
        key = next(presses, None)
        if key is None:
            fake.price = 10.1  # now the entry fills
        return key

    monkeypatch.setattr(keys, "wait", wait)
    choices = iter([0, 3])  # change price, then change target / stop-loss
    monkeypatch.setattr(ui, "choose", lambda *a: next(choices))
    typed(monkeypatch, "10.15", "Y", "11.5", "9.9")
    number = place(practice)
    plan = dict(target=11.0, trigger=9.5, limit=0, sl_type="SL-M")
    filled = orders.wait_for_entry(practice, number, plan)
    assert filled["average_price"] == 10.1 and filled["price"] == 10.15
    assert (plan["target"], plan["trigger"]) == (11.5, 9.9)


@pytest.mark.parametrize("index, answers, field, value", [
    (0, ("10.3", "Y"), "trigger_price", 10.3),
    (1, ("11.4", "Y"), "price", 11.4),
])
def test_modify_exit(practice, monkeypatch, index, answers, field, value):
    target, stop = open_trade(practice)
    monkeypatch.setattr(ui, "choose", lambda *a: index)
    typed(monkeypatch, *answers)
    orders.modify_exit(practice, target, stop)
    assert practice.read("orders", "get", stop if index == 0 else target)[-1][field] == value


def test_stop_above_market_is_refused(practice, monkeypatch):
    target, stop = open_trade(practice)
    monkeypatch.setattr(ui, "choose", lambda *a: 0)
    typed(monkeypatch, "10.5")
    with pytest.raises(ValueError):
        orders.modify_exit(practice, target, stop)


def test_kill_switch_while_monitoring_stops_it(practice, monkeypatch, capsys):
    target, stop = open_trade(practice)
    monkeypatch.setattr(keys, "wait", lambda s: "k")
    typed(monkeypatch, "ALL", "Y")
    orders.monitor(practice, target, stop)
    assert quantity(practice) == 0
    assert "Monitoring stopped" in capsys.readouterr().out

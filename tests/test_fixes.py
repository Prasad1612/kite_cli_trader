import os
from datetime import datetime

import pytest

from kite_cli_trader import auto, killswitch, orders, paper

ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", symbol="IDEA",
           quantity=10, entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(auto, "now", lambda: datetime(2026, 12, 29, 11, 0, tzinfo=paper.IST))


def held(quantity):
    return dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=quantity)


def open_trade(fake, live):
    live.charges = False
    e = auto.Engine(live, auto.collect([("t.csv", [ROW])]), 1, dict(auto.SETTINGS))
    e.tick()
    fake.fill("1", 10.4)
    fake.positions.append(held(10))
    e.tick()
    return e, e.state["trades"][0]


def test_close_never_sells_more_than_is_held(fake, live):
    e, t = open_trade(fake, live)
    fake.positions[:] = [held(4)]  # 6 sold by hand
    e.close_now(t, "square-off time")
    assert fake.placed()[-1]["quantity"] == "4"
    fake.fill(t["close_id"], 10.4)
    e.tick()
    assert t["pnl"] == 0


def test_interrupted_close_with_no_position_sends_nothing(fake, live):
    e, t = open_trade(fake, live)
    fake.book["2"]["status"] = fake.book["3"]["status"] = "CANCELLED"
    t["old"], t["sl_id"], t["target_id"] = [fake.book["2"], fake.book["3"]], None, None
    fake.positions.clear()
    sent = len(fake.placed())
    e.tick()
    assert len(fake.placed()) == sent and t["state"] == "manual"


def test_unfilled_close_order_warns(fake, live, capsys):
    e, t = open_trade(fake, live)
    e.close_now(t, "square-off time")
    for _ in range(8):
        e.tick()
    assert "has not filled" in capsys.readouterr().out


def test_stop_limit_jumped_warns(fake, live, monkeypatch, capsys):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.positions, fake.price = [held(1)], 10.15

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(orders.keys, "wait", stop)
    orders.monitor(live, "t", "s")
    assert "NOT FILLING" in capsys.readouterr().out


def test_unreadable_positions_after_fill_is_loud(fake, live, capsys):
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="BUY", quantity=10, filled_quantity=4,
                          average_price=10.4, status="CANCELLED")
    fake.fail.add(("portfolio", "positions"))
    assert orders.wait_for_entry(live, "1") is None
    assert "NO stop-loss" in capsys.readouterr().out


def test_damaged_state_file_does_not_block_kill_switch(fake, live, answer, monkeypatch):
    os.makedirs("Output/Auto")
    with open(auto.state_path(live), "w") as f:
        f.write("{broken")
    fake.positions = [held(10)]
    monkeypatch.setattr(killswitch, "ask", lambda *a: "ALL")
    monkeypatch.setattr(killswitch, "waiting", lambda k: [])
    monkeypatch.setattr(killswitch, "triggers", lambda k: [])
    killswitch.run(live)
    assert fake.placed()[0]["transaction_type"] == "SELL"


@pytest.fixture
def timer(monkeypatch):
    seconds = [0]
    monkeypatch.setattr(orders.time, "monotonic", lambda: seconds[0])
    return seconds


def run(e, timer, *moments):
    for timer[0] in moments:
        e.tick()


@pytest.mark.parametrize("position", [4, 15])
def test_exits_follow_the_position(fake, live, timer, position):
    e, t = open_trade(fake, live)
    fake.positions[:] = [held(position)]
    run(e, timer, 0, 5, 31, 37)
    assert fake.book["2"]["quantity"] == fake.book["3"]["quantity"] == position
    assert t["qty"] == position


def test_exit_edited_by_hand_is_restored_after_two_reads(fake, live, timer):
    e, t = open_trade(fake, live)
    fake.book["2"]["quantity"] = 3
    run(e, timer, 0, 31)
    assert fake.book["2"]["quantity"] == 3  # seen once, not changed yet
    run(e, timer, 37)
    assert fake.book["2"]["quantity"] == 10


def test_no_increase_when_other_exit_orders_exist(fake, live, timer, monkeypatch):
    e, t = open_trade(fake, live)
    other = dict(fake.book["2"], order_id="99")
    monkeypatch.setattr(killswitch, "waiting", lambda k: [other])
    fake.positions[:] = [held(15)]
    run(e, timer, 0, 31, 37)
    assert fake.book["2"]["quantity"] == fake.book["3"]["quantity"] == 10


def test_bracket_monitor_increases_exits(fake, live, timer, monkeypatch):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT"),
                 "s": dict(common, order_id="s", order_type="SL-M")}
    fake.positions = [held(15)]

    def wait(seconds):
        timer[0] += 31
        if timer[0] > 100:
            raise KeyboardInterrupt

    monkeypatch.setattr(orders.keys, "wait", wait)
    orders.monitor(live, "t", "s")
    assert fake.book["t"]["quantity"] == fake.book["s"]["quantity"] == 15


def test_gap_of_one_percent_exits_at_market(fake, live, monkeypatch):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.positions, fake.price = [held(10)], 10.0
    reply = fake.reply

    def filling(args):
        result = reply(args)
        if args[:2] == ("orders", "place"):
            fake.fill(result["order_id"], 10.0)
        return result

    monkeypatch.setattr(fake, "reply", filling)
    orders.monitor(live, "t", "s")
    assert fake.book["t"]["status"] == fake.book["s"]["status"] == "CANCELLED"
    assert [(o["order_type"], o["quantity"]) for o in fake.placed()] == [("MARKET", "10")]


def waiting_order(**extra):
    return dict(dict(order_id="77", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                     transaction_type="BUY", order_type="LIMIT", quantity=1,
                     status="OPEN", price=10.4), **extra)


def test_waiting_order_blocks_a_duplicate(fake, live, answer, plan, monkeypatch, capsys):
    monkeypatch.setattr(killswitch, "waiting", lambda k: [waiting_order()])
    orders.place_bracket(live, plan, False)
    assert not fake.placed() and "77" in capsys.readouterr().out


def test_restart_adopts_waiting_target(fake, live, monkeypatch):
    e, t = open_trade(fake, live)
    t["target_id"] = None
    e.save()
    target = waiting_order(order_id="3", transaction_type="SELL", price=11.0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [target])
    again = auto.Engine(live, e.plans, 1, dict(auto.SETTINGS))
    again.tick()
    assert again.state["trades"][0]["target_id"] == "3"


def test_startup_check_lists_orders(fake, live, monkeypatch, capsys):
    from kite_cli_trader import app

    monkeypatch.setattr(killswitch, "waiting", lambda k: [waiting_order()])
    fake.positions = [held(5)]
    app.startup_check(live)
    out = capsys.readouterr().out
    assert "77" in out and "NO stop-loss" in out


def gap_book(fake, price=10.0):
    common = dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=10,
                  filled_quantity=0, average_price=0, status="OPEN", transaction_type="SELL")
    fake.book = {"t": dict(common, order_id="t", order_type="LIMIT", price=11.0),
                 "s": dict(common, order_id="s", order_type="SL", price=10.19)}
    fake.price = price


def test_gap_with_unreadable_positions_still_warns(fake, live, monkeypatch, capsys):
    gap_book(fake)
    fake.fail.add(("portfolio", "positions"))

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(orders.keys, "wait", stop)
    orders.monitor(live, "t", "s")
    assert "NOT FILLING" in capsys.readouterr().out and not fake.sent()


def test_gap_exit_warns_about_extra_quantity(fake, live, capsys):
    gap_book(fake)
    fake.positions = [held(15)]
    orders.gap_exit(live, "t", "s", 10, None)
    assert "5 more" in capsys.readouterr().out


def test_startup_counts_stop_quantity(fake, live, monkeypatch, capsys):
    from kite_cli_trader import app

    stop = waiting_order(transaction_type="SELL", order_type="SL-M", quantity=3,
                         status="TRIGGER PENDING", filled_quantity=0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [stop])
    fake.positions = [held(10)]
    app.startup_check(live)
    assert "only 3 of 10" in capsys.readouterr().out


def test_network_blip_at_restart_does_not_halt(fake, live, monkeypatch):
    e, t = open_trade(fake, live)
    t["target_id"] = None
    e.save()
    fake.fail.add(("orders", "list"))
    again = auto.Engine(live, e.plans, 1, dict(auto.SETTINGS))
    again.tick()
    assert not again.state["halted"] and again.state["trades"][0]["state"] == "open"
    fake.fail.clear()
    target = waiting_order(order_id="3", transaction_type="SELL", price=11.0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [target])
    again.tick()
    assert again.state["trades"][0]["target_id"] == "3"


@pytest.mark.parametrize("text", ["nan", "inf"])
def test_bad_hand_pnl_is_refused(fake, live, monkeypatch, text):
    from kite_cli_trader import limits, ui

    monkeypatch.setattr(ui, "choose", lambda *a, **k: 5)
    monkeypatch.setattr(limits, "ask", lambda *a, **k: text)
    with pytest.raises(ValueError):
        limits.menu(live)
    assert limits.totals(live)["daily"] == 0

"""Restarts must never leave a trade without its stop-loss and target."""
import types
from datetime import datetime

import pytest

from kite_cli_trader.core import paper
from kite_cli_trader.safety import killswitch
from kite_cli_trader.trading import recover
from kite_cli_trader.trading.auto import planfile, store, trader
from kite_cli_trader.trading.orders import basics
from helpers import TEN_ROW, auto_engine, fill_entry


IDEA_ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", symbol="IDEA",
           quantity=1, entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


def paper_engine(kite):
    kite.charges = False
    return trader.Engine(kite, planfile.collect([("t.csv", [dict(IDEA_ROW)])]), 1, dict(store.SETTINGS))


def waiting(kite):
    return sorted(o["order_type"] for o in kite.paper.sync()
                  if o["status"] in ("OPEN", "TRIGGER PENDING"))


def filled(kite):
    """A paper auto trade with stop-loss and target waiting."""
    e = paper_engine(kite)
    e.tick()
    e.tick()
    assert e.state["trades"][0]["target_id"]
    return e


def cancel(kite, *keys):
    book = kite.paper.load()
    for o in book:
        if o["order_id"] in keys:
            o["status"] = "CANCELLED"
    kite.paper.save(book)


def bracket_entry(kite):
    number = kite.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA",
                               "--transaction-type", "BUY", "--order-type", "LIMIT",
                               "--quantity", "1", "--product", "MIS", "--price", "10.4"])
    recover.remember_entry(kite, number["order_id"],
                           dict(target=11.0, trigger=10.2, limit=0, sl_type="SL-M"))
    return number["order_id"]


def open_idea(kite):
    kite.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA", "--transaction-type",
                      "BUY", "--order-type", "MARKET", "--quantity", "1", "--product", "MIS"])
    kite.paper.sync()


def resumed(fake, live_kite, held):
    """An entry that filled while the program was closed."""
    fake.book["1"] = dict(order_id="1", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                          transaction_type="BUY", order_type="LIMIT", quantity=2,
                          filled_quantity=2, average_price=10.4, status="COMPLETE")
    if held:
        fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS",
                               quantity=held)]
    live_kite.charges = False
    recover.put(live_kite, recover.new_trade("1", dict(
        exchange="NSE", symbol="IDEA", product="MIS", side="BUY", sl_type="SL-M",
        trigger=10.2, target=11.0, limit=0, qty=2, entry=10.4)))
    guard = recover.Guard(live_kite)
    for _ in range(3):
        guard.tick()
    guard.release()


def waiting_order(**extra):
    return dict(dict(order_id="77", exchange="NSE", tradingsymbol="IDEA", product="MIS",
                     transaction_type="BUY", order_type="LIMIT", quantity=1,
                     status="OPEN", price=10.4), **extra)


def held(quantity):
    return dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=quantity)


def live_trade(fake, live):
    live.charges = False
    e = trader.Engine(live, planfile.collect([("t.csv", [TEN_ROW])]), 1, dict(store.SETTINGS))
    e.tick()
    fake.fill("1", 10.4)
    fake.positions.append(held(10))
    e.tick()
    return e, e.state["trades"][0]


@pytest.mark.usefixtures("market_clock")
def test_both_waiting_places_nothing_new(practice):
    filled(practice)
    count = len(practice.paper.load())
    again = paper_engine(practice)
    again.tick()
    assert len(practice.paper.load()) == count and waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
@pytest.mark.parametrize("lost", [("sl_id",), ("target_id",), ("sl_id", "target_id")])
def test_missing_exits_are_placed_again(practice, lost):
    t = filled(practice).state["trades"][0]
    cancel(practice, *(t[k] for k in lost))
    again = paper_engine(practice)
    again.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
def test_crash_before_any_exit(practice):
    e = filled(practice)
    t = e.state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    t.update(sl_id=None, target_id=None)
    e.save()
    paper_engine(practice).tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
def test_price_already_past_stop_closes(fake, practice):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    fake.price = 10.0
    again = paper_engine(practice)
    again.tick()
    again.tick()
    assert again.state["losses"] == 1 and not waiting(practice)
    assert practice.paper.positions()["net"][0]["quantity"] == 0


@pytest.mark.usefixtures("market_clock")
def test_position_already_closed_places_nothing(practice):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    practice.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA", "--transaction-type",
                          "SELL", "--order-type", "MARKET", "--quantity", "1", "--product", "MIS"])
    practice.paper.sync()
    again = paper_engine(practice)
    again.tick()
    assert not waiting(practice) and again.state["trades"][0]["state"] == "dropped"


@pytest.mark.usefixtures("market_clock")
def test_crash_while_sending_entry_finds_it(practice):
    e = paper_engine(practice)
    e.tick()
    t = e.state["trades"][0]
    t.update(state="placing")
    del t["entry_id"]
    e.save()
    again = paper_engine(practice)
    again.tick()
    assert again.state["trades"][0]["state"] == "open" and waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
def test_next_day_nrml_gets_exits_again(practice, monkeypatch):
    row = dict(IDEA_ROW, product_type="NRML")
    practice.charges = False
    e = trader.Engine(practice, planfile.collect([("t.csv", [row])]), 1, dict(store.SETTINGS))
    e.tick()
    e.tick()
    later = datetime(2026, 12, 30, 10, 0, tzinfo=paper.IST)
    monkeypatch.setattr(store, "now", lambda: later)
    monkeypatch.setattr(paper, "now", lambda: later)
    assert not waiting(practice)  # day orders expired overnight
    again = trader.Engine(practice, [], 1, dict(store.SETTINGS))
    again.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
def test_bracket_trade_is_finished_after_restart(fake, practice):
    practice.charges = False
    bracket_entry(practice)
    guard = recover.Guard(practice)
    guard.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]
    guard.release()
    again = recover.Guard(practice)
    again.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]
    fake.price = 11.0
    again.tick()
    again.tick()
    assert not waiting(practice) and not recover.trades(practice)["trades"]
    again.release()


@pytest.mark.usefixtures("market_clock")
def test_second_window_leaves_the_trade_alone(practice):
    bracket_entry(practice)
    first = recover.Guard(practice)
    assert first.active()
    held, recover._held = recover._held, {}
    try:
        assert not recover.Guard(practice).active()
    finally:
        recover._held = held
        first.release()


@pytest.mark.usefixtures("market_clock")
def test_hand_position_without_stop_is_offered(fake, practice, monkeypatch):
    practice.charges = False
    practice.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA", "--transaction-type",
                          "BUY", "--order-type", "MARKET", "--quantity", "2", "--product", "MIS"])
    practice.paper.sync()
    answers = iter(["10.2", "11", "Y"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    guard = recover.Guard(practice)
    found = recover.unknown_positions(practice, [guard])
    guard.add(recover.ask_exits(practice, found[0]))
    guard.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]
    guard.release()


@pytest.mark.usefixtures("market_clock")
def test_live_market_closed_waits(fake, live, monkeypatch):
    live.charges = False
    e = paper_engine(live)
    e.tick()
    fake.fill("1", 10.4)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1)]
    t = e.state["trades"][0]
    t.update(state="open", qty=1, price=10.4, sl_id=None, target_id=None)
    e.save()
    monkeypatch.setattr(basics, "market_open", lambda: False)
    again = paper_engine(live)
    again.tick()
    assert len(fake.placed()) == 1 and again.state["trades"][0]["state"] == "open"
    monkeypatch.setattr(basics, "market_open", lambda: True)
    again.tick()
    assert [o["order_type"] for o in fake.placed()] == ["LIMIT", "SL-M", "LIMIT"]


@pytest.mark.usefixtures("market_clock")
@pytest.mark.parametrize("reply, placed", [("Y", True), ("N", False), ("", False)])
def test_saved_exits_need_approval(fake, practice, monkeypatch, reply, placed):
    practice.charges = False
    open_idea(practice)
    monkeypatch.setattr("builtins.input", lambda *a: reply)
    monkeypatch.setattr(recover.ui, "choose", lambda *a, **k: None)
    recover.run(practice, dict(IDEA_ROW))
    assert waiting(practice) == (["LIMIT", "SL-M"] if placed else [])


@pytest.mark.usefixtures("market_clock")
def test_missing_order_is_not_placed_without_approval(practice, monkeypatch):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["target_id"])
    monkeypatch.setattr("builtins.input", lambda *a: "N")
    recover.run(practice)
    assert waiting(practice) == ["SL-M"]


@pytest.mark.usefixtures("market_clock")
@pytest.mark.parametrize("pick, tracked", [(0, 1), (None, 0)])
def test_start_asks_track_or_menu(practice, monkeypatch, pick, tracked):
    filled(practice)
    seen = []
    monkeypatch.setattr(recover.ui, "choose", lambda *a, **k: pick)
    monkeypatch.setattr(recover.live, "watch", seen.append)
    recover.run(practice)
    assert len(seen) == tracked and waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.usefixtures("market_clock")
@pytest.mark.parametrize("held, quantities", [(0, []), (1, [1, 1]), (2, [2, 2])])
def test_no_exits_for_a_position_already_closed(fake, live, held, quantities):
    resumed(fake, live, held)
    assert [int(o["quantity"]) for o in fake.placed()] == quantities


@pytest.mark.usefixtures("market_clock")
def test_filled_exit_does_not_ask_to_place_orders(fake, live):
    for number, status, filled in (("1", "CANCELLED", 0), ("2", "COMPLETE", 1)):
        fake.book[number] = dict(order_id=number, status=status, filled_quantity=filled)
    trade = dict(state="open", sl_id="1", target_id="2", qty=1, old=[])
    assert not recover.needs_orders(types.SimpleNamespace(kite=live), trade)


@pytest.mark.usefixtures("market_clock")
def test_restart_places_a_missing_stop_loss_and_does_not_close(fake, live):
    """The program closed between the entry fill and the stop-loss."""
    live.charges = False
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1)]
    recover.put(live, recover.new_trade("9", dict(
        exchange="NSE", symbol="IDEA", product="MIS", side="BUY", sl_type="SL-M", trigger=10.2,
        target=11.0, limit=0, qty=1, entry=10.4), state="open", sl_id=None, target_id=None,
        qty=1, price=10.4))
    guard = recover.Guard(live)
    guard.tick()
    guard.release()
    assert [o["order_type"] for o in fake.placed()] == ["SL-M", "LIMIT"]


@pytest.mark.usefixtures("market_clock")
def test_restart_after_the_background_cancel_only_books_the_result(fake, live):
    live.charges = False
    for number, status, filled in (("1", "CANCELLED", 0), ("2", "COMPLETE", 1)):
        fake.book[number] = dict(order_id=number, status=status, filled_quantity=filled,
                                 average_price=11.0 if filled else 0, tradingsymbol="IDEA")
    recover.put(live, recover.new_trade("9", dict(
        exchange="NSE", symbol="IDEA", product="MIS", side="BUY", sl_type="SL-M", trigger=10.2,
        target=11.0, limit=0, qty=1, entry=10.4), state="open", sl_id="1", target_id="2",
        qty=1, price=10.4))
    guard = recover.Guard(live)
    guard.tick()
    guard.release()
    assert not fake.sent() and not recover.trades(live)["trades"]
    assert round(sum(r["pnl"] for r in __import__("json").load(
        open("Output/Auto/pnl_live.json")).values()), 2) == 0.6


@pytest.mark.usefixtures("clock")
def test_restart_adopts_waiting_target(fake, live, monkeypatch):
    e, t = live_trade(fake, live)
    t["target_id"] = None
    e.save()
    target = waiting_order(order_id="3", transaction_type="SELL", price=11.0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [target])
    again = trader.Engine(live, e.plans, 1, dict(store.SETTINGS))
    again.tick()
    assert again.state["trades"][0]["target_id"] == "3"


@pytest.mark.usefixtures("clock")
def test_startup_check_lists_orders(fake, live, monkeypatch, capsys):
    from kite_cli_trader import app

    monkeypatch.setattr(killswitch, "waiting", lambda k: [waiting_order()])
    fake.positions = [held(5)]
    app.startup_check(live)
    out = capsys.readouterr().out
    assert "77" in out and "NO stop-loss" in out


@pytest.mark.usefixtures("clock")
def test_startup_counts_stop_quantity(fake, live, monkeypatch, capsys):
    from kite_cli_trader import app

    stop = waiting_order(transaction_type="SELL", order_type="SL-M", quantity=3,
                         status="TRIGGER PENDING", filled_quantity=0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [stop])
    fake.positions = [held(10)]
    app.startup_check(live)
    assert "only 3 of 10" in capsys.readouterr().out


@pytest.mark.usefixtures("clock")
def test_network_blip_at_restart_does_not_halt(fake, live, monkeypatch):
    e, t = live_trade(fake, live)
    t["target_id"] = None
    e.save()
    fake.fail.add(("orders", "list"))
    again = trader.Engine(live, e.plans, 1, dict(store.SETTINGS))
    again.tick()
    assert not again.state["halted"] and again.state["trades"][0]["state"] == "open"
    fake.fail.clear()
    target = waiting_order(order_id="3", transaction_type="SELL", price=11.0)
    monkeypatch.setattr(killswitch, "waiting", lambda k: [target])
    again.tick()
    assert again.state["trades"][0]["target_id"] == "3"


@pytest.mark.usefixtures("clock")
def test_restart_without_stop_loss_id_adopts_the_waiting_one(fake, live, monkeypatch):
    e = auto_engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    e.state["trades"][0]["sl_id"] = None
    e.save()
    monkeypatch.setattr(basics, "market_open", lambda: True)
    again = auto_engine(live, 1)
    before = len(fake.placed())
    again.tick()
    assert again.state["trades"][0]["sl_id"] == "2" and len(fake.placed()) == before


@pytest.mark.usefixtures("clock")
def test_interrupted_close_is_finished(fake, live):
    e = auto_engine(live, 1)
    e.tick()
    fill_entry(fake, e, "1")
    fake.book["2"]["status"] = "CANCELLED"
    trade = e.state["trades"][0]
    trade["old"], trade["sl_id"] = [fake.book["2"]], None
    e.tick()
    assert trade["state"] == "closing" and fake.placed()[-1]["order_type"] == "MARKET"

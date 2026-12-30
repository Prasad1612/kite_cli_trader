"""Restarts must never leave a trade without its stop-loss and target."""
from datetime import datetime

import pytest

from kite_cli_trader import auto, orders, paper, recover

ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", symbol="IDEA",
           quantity=1, entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(auto, "now", lambda: datetime(2026, 12, 29, 11, 0, tzinfo=paper.IST))
    monkeypatch.setattr(orders, "market_open", lambda: True)


def engine(kite):
    kite.charges = False
    return auto.Engine(kite, auto.collect([("t.csv", [dict(ROW)])]), 1, dict(auto.SETTINGS))


def filled(kite):
    """A paper auto trade with stop-loss and target waiting."""
    e = engine(kite)
    e.tick()
    e.tick()
    assert e.state["trades"][0]["target_id"]
    return e


def waiting(kite):
    return sorted(o["order_type"] for o in kite.paper.sync()
                  if o["status"] in ("OPEN", "TRIGGER PENDING"))


def cancel(kite, *keys):
    book = kite.paper.load()
    for o in book:
        if o["order_id"] in keys:
            o["status"] = "CANCELLED"
    kite.paper.save(book)


def test_both_waiting_places_nothing_new(practice):
    filled(practice)
    count = len(practice.paper.load())
    again = engine(practice)
    again.tick()
    assert len(practice.paper.load()) == count and waiting(practice) == ["LIMIT", "SL-M"]


@pytest.mark.parametrize("lost", [("sl_id",), ("target_id",), ("sl_id", "target_id")])
def test_missing_exits_are_placed_again(practice, lost):
    t = filled(practice).state["trades"][0]
    cancel(practice, *(t[k] for k in lost))
    again = engine(practice)
    again.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


def test_crash_before_any_exit(practice):
    e = filled(practice)
    t = e.state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    t.update(sl_id=None, target_id=None)
    e.save()
    engine(practice).tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


def test_price_already_past_stop_closes(fake, practice):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    fake.price = 10.0
    again = engine(practice)
    again.tick()
    again.tick()
    assert again.state["losses"] == 1 and not waiting(practice)
    assert practice.paper.positions()["net"][0]["quantity"] == 0


def test_position_already_closed_places_nothing(practice):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["sl_id"], t["target_id"])
    practice.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA", "--transaction-type",
                          "SELL", "--order-type", "MARKET", "--quantity", "1", "--product", "MIS"])
    practice.paper.sync()
    again = engine(practice)
    again.tick()
    assert not waiting(practice) and again.state["trades"][0]["state"] == "dropped"


def test_crash_while_sending_entry_finds_it(practice):
    e = engine(practice)
    e.tick()
    t = e.state["trades"][0]
    t.update(state="placing")
    del t["entry_id"]
    e.save()
    again = engine(practice)
    again.tick()
    assert again.state["trades"][0]["state"] == "open" and waiting(practice) == ["LIMIT", "SL-M"]


def test_next_day_nrml_gets_exits_again(practice, monkeypatch):
    row = dict(ROW, product_type="NRML")
    practice.charges = False
    e = auto.Engine(practice, auto.collect([("t.csv", [row])]), 1, dict(auto.SETTINGS))
    e.tick()
    e.tick()
    later = datetime(2026, 12, 30, 10, 0, tzinfo=paper.IST)
    monkeypatch.setattr(auto, "now", lambda: later)
    monkeypatch.setattr(paper, "now", lambda: later)
    assert not waiting(practice)  # day orders expired overnight
    again = auto.Engine(practice, [], 1, dict(auto.SETTINGS))
    again.tick()
    assert waiting(practice) == ["LIMIT", "SL-M"]


def bracket_entry(kite):
    number = kite.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA",
                               "--transaction-type", "BUY", "--order-type", "LIMIT",
                               "--quantity", "1", "--product", "MIS", "--price", "10.4"])
    recover.remember_entry(kite, number["order_id"],
                           dict(target=11.0, trigger=10.2, limit=0, sl_type="SL-M"))
    return number["order_id"]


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


def test_live_market_closed_waits(fake, live, monkeypatch):
    live.charges = False
    e = engine(live)
    e.tick()
    fake.fill("1", 10.4)
    fake.positions = [dict(exchange="NSE", tradingsymbol="IDEA", product="MIS", quantity=1)]
    t = e.state["trades"][0]
    t.update(state="open", qty=1, price=10.4, sl_id=None, target_id=None)
    e.save()
    monkeypatch.setattr(orders, "market_open", lambda: False)
    again = engine(live)
    again.tick()
    assert len(fake.placed()) == 1 and again.state["trades"][0]["state"] == "open"
    monkeypatch.setattr(orders, "market_open", lambda: True)
    again.tick()
    assert [o["order_type"] for o in fake.placed()] == ["LIMIT", "SL-M", "LIMIT"]


def open_idea(kite):
    kite.paper.place(["--exchange", "NSE", "--tradingsymbol", "IDEA", "--transaction-type",
                      "BUY", "--order-type", "MARKET", "--quantity", "1", "--product", "MIS"])
    kite.paper.sync()


@pytest.mark.parametrize("reply, placed", [("Y", True), ("N", False), ("", False)])
def test_saved_exits_need_approval(fake, practice, monkeypatch, reply, placed):
    practice.charges = False
    open_idea(practice)
    monkeypatch.setattr("builtins.input", lambda *a: reply)
    monkeypatch.setattr(recover.ui, "choose", lambda *a, **k: None)
    recover.run(practice, dict(ROW))
    assert waiting(practice) == (["LIMIT", "SL-M"] if placed else [])


def test_missing_order_is_not_placed_without_approval(practice, monkeypatch):
    t = filled(practice).state["trades"][0]
    cancel(practice, t["target_id"])
    monkeypatch.setattr("builtins.input", lambda *a: "N")
    recover.run(practice)
    assert waiting(practice) == ["SL-M"]


@pytest.mark.parametrize("pick, tracked", [(0, 1), (None, 0)])
def test_start_asks_track_or_menu(practice, monkeypatch, pick, tracked):
    filled(practice)
    seen = []
    monkeypatch.setattr(recover.ui, "choose", lambda *a, **k: pick)
    monkeypatch.setattr(recover.live, "watch", seen.append)
    recover.run(practice)
    assert len(seen) == tracked and waiting(practice) == ["LIMIT", "SL-M"]

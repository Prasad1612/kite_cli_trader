"""Bulk watchlists and groups."""
import csv
import os

import pytest

from kite_cli_trader.features import watchlists
from kite_cli_trader.ui import common as ui


@pytest.fixture
def account(fake, monkeypatch):
    """One editable list holding INFY, and one of Kite's own lists."""
    normal = fake.reply

    def reply(args):
        if args[:2] == ("watchlist", "list"):
            return [{"name": "s", "items": [{"id": 1, "name": "My IT", "is_static": False},
                                            {"id": 2, "name": "Nifty 50", "is_static": True}]}]
        if args[:2] == ("watchlist", "show"):
            return {"groups": [{"items": [{"exchange": "NSE", "tradingsymbol": "INFY"}]}]}
        return normal(args)

    fake.reply = reply
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 0)
    os.makedirs(os.path.dirname(watchlists.INPUT))
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,symbol,exchange\nmy it,infy,NSE\nMy IT,TCS,\nMy IT,TCS,NSE\n"
                "Banks,NSE:HDFCBANK,\nNifty 50,SBIN,NSE\nBanks,,NSE\n")
    return fake


def test_bulk_create_skips_what_exists(account, live, answer):
    watchlists.bulk_create(live)
    assert [c[:4] for c in account.sent()] == [
        ("watchlist", "add", "my it", "NSE:TCS"),
        ("watchlist", "create", "Banks", "--confirm"),
        ("watchlist", "add", "Banks", "NSE:HDFCBANK")]
    with open(watchlists.ERRORS, encoding="utf-8") as f:
        assert [r["symbol"] for r in csv.DictReader(f)] == ["", "SBIN"]


@pytest.mark.parametrize("mode, reply", [("live", "N"), ("practice", "N")])
def test_bulk_create_sends_nothing(account, request, answer, mode, reply):
    answer(reply)
    watchlists.bulk_create(request.getfixturevalue(mode))
    assert account.sent() == []


@pytest.mark.parametrize("honoured", [True, False])
def test_group_adds_are_read_back(fake, live, answer, monkeypatch, honoured):
    groups = [{"id": "GROUP:default", "name": "Default", "weight": 1, "items": []},
              {"id": "GROUP:b", "name": "Banks", "weight": 2, "items": []}]
    normal = fake.reply

    def reply(args):
        if args[:2] == ("watchlist", "list"):
            return [{"items": [{"id": 7, "name": "Stocks"}]}]
        if args[:2] == ("watchlist", "show"):
            return {"groups": groups}
        if args[:2] == ("market", "resolve"):
            exchange, symbol = args[2].split(":")
            return {"matches": [{"exchange": exchange, "tradingsymbol": symbol}]}
        if args[:2] == ("request", "post"):
            form = dict(a.split("=", 1) for a in args if "=" in a)
            groups[1 if honoured else 0]["items"].append(dict(form, weight=2.0001))
        return normal(args)

    fake.reply = reply
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 0)
    os.makedirs(os.path.dirname(watchlists.INPUT))
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,group,symbol\nStocks,banks,SBIN\nStocks,Banks,PNB\nStocks,IT,INFY\n")
    watchlists.bulk_create(live)
    posts = [c for c in fake.sent() if c[0] == "request"]
    assert len(posts) == (2 if honoured else 1)  # stops after a misplaced add
    assert posts[0][2] == "/api/marketwatch/7/items" and "group=GROUP:b" in posts[0]
    assert "watch_id=7" in posts[0] and "segment=NSE" in posts[0]
    # IT is not on the list, so it was asked for: the first group
    assert fake.sent()[-1][:4] == ("watchlist", "add", "Stocks", "NSE:INFY")
    if honoured:
        assert not os.path.exists(watchlists.ERRORS)
    else:
        with open(watchlists.ERRORS, encoding="utf-8") as f:
            assert [r["symbol"] for r in csv.DictReader(f)] == ["SBIN", "PNB"]


def test_bulk_create_asks_only_for_what_is_missing(account, live, answer, monkeypatch):
    asked = []

    def pick(title, labels, **kwargs):
        asked.append(title)
        return 0

    monkeypatch.setattr(ui, "choose", pick)
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,symbol\nMy IT,TCS\n1,SBIN\n")  # a name and an ID
    watchlists.bulk_create(live)
    assert len(asked) == 2  # CSV or typed, and which file
    assert [c[2:4] for c in account.sent()] == [("My IT", "NSE:TCS"), ("My IT", "NSE:SBIN")]

    del asked[:]
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,symbol\n,HDFCBANK\n")
    watchlists.bulk_create(live)
    assert asked[2] == "No watchlist in the file. Upload into"
    assert account.sent()[-1][2:4] == ("My IT", "NSE:HDFCBANK")


def test_a_refused_group_add_is_not_repeated(fake, live, answer, monkeypatch):
    normal = fake.reply

    def reply(args):
        if args[:2] == ("watchlist", "list"):
            return [{"items": [{"id": 7, "name": "Stocks"}]}]
        if args[:2] == ("watchlist", "show"):
            return {"groups": [{"id": "a", "name": "Default"}, {"id": "b", "name": "Banks"}]}
        if args[:2] == ("market", "resolve"):
            return {"matches": [{"exchange": "NSE", "tradingsymbol": args[2].split(":")[1]}]}
        return normal(args)

    fake.reply = reply
    fake.fail = {("request", "post")}
    monkeypatch.setattr(ui, "choose", lambda *a, **k: 0)
    os.makedirs(os.path.dirname(watchlists.INPUT))
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,group,symbol\nStocks,Banks,SBIN\nStocks,Banks,PNB\n")
    watchlists.bulk_create(live)
    assert len(fake.sent()) == 1


def test_bulk_create_writes_watch_id_into_the_csv(account, live, answer):
    watchlists.bulk_create(live)
    with open(watchlists.INPUT, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    ids = {r["symbol"]: r["watch_id"] for r in rows}
    assert ids["TCS"] == "1" and ids["infy"] == "1"  # added, and already there
    assert ids["SBIN"] == "" and ids["NSE:HDFCBANK"] == ""  # refused; fake never lists "Banks"
    assert len(rows) == 6


def test_watch_id_in_the_csv_is_used_without_asking(account, live, answer, monkeypatch):
    asked = []
    monkeypatch.setattr(ui, "choose", lambda title, *a, **k: asked.append(title) or 0)
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,symbol,watch_id\nStocks,TCS,1\n")
    watchlists.bulk_create(live)
    assert len(asked) == 2  # CSV or typed, and which file
    assert [c[:4] for c in account.sent()] == [("watchlist", "add", "My IT", "NSE:TCS")]


def test_a_group_made_on_kite_web_is_picked_up_and_its_id_saved(fake, live, answer, monkeypatch):
    groups = [{"id": "GROUP:default", "name": "Default", "items": []}]
    normal = fake.reply

    def reply(args):
        if args[:2] == ("watchlist", "list"):
            return [{"items": [{"id": 7, "name": "Stocks"}]}]
        if args[:2] == ("watchlist", "show"):
            return {"groups": groups}
        if args[:2] == ("market", "resolve"):
            return {"matches": [{"exchange": "NSE", "tradingsymbol": "SBIN"}]}
        if args[:2] == ("request", "post"):
            groups[1]["items"].append({"exchange": "NSE", "tradingsymbol": "SBIN"})
        return normal(args)

    def typed(prompt=""):
        if "press Enter" in prompt:  # the user makes the group in Kite Web
            groups.append({"id": "GROUP:b", "name": "Banks", "items": []})
        return "Y"

    fake.reply = reply
    monkeypatch.setattr("builtins.input", typed)
    # CSV, the file, then the last choice: create it on Kite Web
    monkeypatch.setattr(ui, "choose",
                        lambda title, labels, **k: len(labels) - 1 if "Group" in title else 0)
    os.makedirs(os.path.dirname(watchlists.INPUT))
    with open(watchlists.INPUT, "w", encoding="utf-8") as f:
        f.write("watchlist,group,symbol\nStocks,Banks,SBIN\n")
    watchlists.bulk_create(live)
    with open(watchlists.INPUT, encoding="utf-8-sig") as f:
        saved = next(csv.DictReader(f))
    assert (saved["group"], saved["watch_id"], saved["group_id"]) == ("Banks", "7", "GROUP:b")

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
                "Banks,NSE:HDFCBANK,\nNifty 50,SBIN,NSE\n,BAD,NSE\n")
    return fake


def test_bulk_create_skips_what_exists(account, live, answer):
    watchlists.bulk_create(live)
    assert [c[:4] for c in account.sent()] == [
        ("watchlist", "add", "my it", "NSE:TCS"),
        ("watchlist", "create", "Banks", "--confirm"),
        ("watchlist", "add", "Banks", "NSE:HDFCBANK")]
    with open(watchlists.ERRORS, encoding="utf-8") as f:
        assert [r["symbol"] for r in csv.DictReader(f)] == ["BAD", "SBIN"]


@pytest.mark.parametrize("mode, reply", [("live", "N"), ("practice", "Y")])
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
    posts = fake.sent()
    assert len(posts) == (2 if honoured else 1)  # stops after a misplaced add
    assert posts[0][2] == "/api/marketwatch/7/items" and "group=GROUP:b" in posts[0]
    with open(watchlists.ERRORS, encoding="utf-8") as f:
        assert [r["symbol"] for r in csv.DictReader(f)] == (
            ["INFY"] if honoured else ["INFY", "SBIN", "PNB"])

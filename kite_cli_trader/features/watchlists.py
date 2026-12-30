"""Bulk create watchlists and fill their groups, from a CSV file or typed.

Groups are made on Kite Web: `kite` cannot create them. `kite watchlist add` only fills
the first group, so a named group is filled with the request Kite itself uses, sent
through `kite request`. Each such add is read back to make sure it landed there.
"""
import csv
import os
import time
from urllib.parse import quote

from ..ui import common as ui
from ..core.kite import KiteError
from ..ui.prompts import ask, yes

INPUT = os.path.join("Input", "Watchlist", "1. Add_bulk_watchlist.csv")
ERRORS = os.path.join("Output", "Watchlist", "2. watchlist_errors.csv")
FIELDS = ["watchlist", "group", "symbol", "exchange", "error"]


def same(text):
    """Compare as Kite's CLI does: ignore case and spaces."""
    return "".join(text.split()).upper()


def row(name, group, symbol, exchange=""):
    """A clean (watchlist, group, "EXCHANGE:SYMBOL"). NSE unless told otherwise."""
    name, group, symbol, exchange = (str(v or "").strip() for v in (name, group, symbol, exchange))
    if ":" in symbol:
        exchange, symbol = symbol.split(":", 1)
    if not name or not symbol.strip():
        raise ValueError("watchlist and symbol are required")
    return name, group, f"{(exchange or 'NSE').strip().upper()}:{symbol.strip().upper()}"


def read_csv():
    if not os.path.exists(INPUT):
        raise ValueError(f"create {INPUT} with columns watchlist,group,symbol,exchange")
    rows, bad = [], []
    with open(INPUT, newline="", encoding="utf-8-sig") as f:
        for line in csv.DictReader(f):
            line = {k.strip().lower(): v for k, v in line.items() if k}
            try:
                rows.append(row(*(line.get(k) for k in ("watchlist", "group", "symbol",
                                                          "exchange"))))
            except ValueError as e:
                bad.append({**line, "error": str(e)})
    return rows, bad


def typed():
    name = ask("Watchlist name")
    group = ask("Group made on Kite Web (Enter for the first group)", optional=True)
    symbols = ask("Symbols, comma separated (e.g. INFY, NSE:TCS, BSE:SBIN)")
    return [row(name, group, s) for s in symbols.split(",") if s.strip()], []


def lists(kite):
    return {str(item.get("name") or "").upper(): item
            for section in kite.read("watchlist", "list") or []
            for item in section.get("items") or []}


def detail(kite, watch):
    return kite.read("watchlist", "show", str(watch)).get("groups") or []


def key(item):
    return same(f"{item.get('exchange')}:{item.get('tradingsymbol')}")


def find_group(groups, name):
    return next((g for g in groups if same(str(g.get("name") or "")) == same(name)), None)


def plan(kite, rows):
    """What has to be done: [(name, is_new, [(group, instrument)])], and what cannot be."""
    catalog = lists(kite)
    wanted = {}  # upper name -> (name, {compare key: (group, instrument)}), file order kept
    for name, group, instrument in rows:
        wanted.setdefault(name.upper(), (name, {}))[1].setdefault(same(instrument),
                                                                  (group, instrument))
    work, bad = [], []
    for upper, (name, items) in wanted.items():
        found = catalog.get(upper)
        if found and found.get("is_static"):
            bad += [failed(name, i, "Kite's own list, cannot be edited", g)
                    for g, i in items.values()]
            continue
        groups = detail(kite, found["id"]) if found else []
        have = {key(i) for g in groups for i in g.get("items") or []}
        todo = []
        for compare, (group, instrument) in items.items():
            if compare in have:
                print(f"⚠️  {name}: {instrument} is already on the list, skipped.")
            elif group and not find_group(groups, group):
                bad.append(failed(name, instrument,
                                  f"make the group '{group}' on Kite Web, then run again", group))
            else:
                todo.append((group, instrument))
        if todo or not found:
            work.append((name, not found, todo))
    return work, bad


def failed(name, instrument, error, group=""):
    exchange, symbol = instrument.split(":", 1)
    return dict(watchlist=name, group=group, symbol=symbol, exchange=exchange, error=error)


def add_to_group(kite, name, group, instrument):
    """True once the instrument is seen in the group, False if it went somewhere else."""
    matches = kite.read("market", "resolve", instrument).get("matches") or []
    match = next((m for m in matches if key(m) == same(instrument)), None)
    if not match:
        raise ValueError("instrument not found")
    watch = lists(kite)[name.upper()]["id"]
    target = find_group(detail(kite, watch), group)
    if not target:
        raise ValueError(f"group '{group}' is gone")
    items = target.get("items") or []
    weight = float((items[-1] if items else target).get("weight") or 0) + 0.0001
    form = dict(exchange=match["exchange"], tradingsymbol=match["tradingsymbol"],
                weight=round(weight, 4), group=target["id"])
    args = ["request", "post", f"/api/marketwatch/{quote(str(watch), safe=':')}/items"]
    for field, value in form.items():
        args += ["--form", f"{field}={value}"]
    kite.write(*args)
    seen = find_group(detail(kite, watch), group) or {}
    return any(key(i) == same(instrument) for i in seen.get("items") or [])


def apply(kite, work):
    """Create and add, one command at a time. Nothing is retried."""
    bad, groups_work = [], True
    for name, is_new, items in work:
        if is_new:
            try:
                kite.write("watchlist", "create", name)
                print(f"✅ Created watchlist {name}")
            except KiteError as e:
                print(f"❌ {name}: {e}")
                bad += [failed(name, i, f"list not created: {e}", g) for g, i in items]
                continue
        for group, instrument in items:
            where = f"{name} / {group}" if group else name
            try:
                if not group:
                    kite.write("watchlist", "add", name, instrument)
                elif not groups_work:
                    bad.append(failed(name, instrument, "not sent: group add failed", group))
                    continue
                elif not add_to_group(kite, name, group, instrument):
                    groups_work = False  # do not keep sending rows to the wrong place
                    raise ValueError("sent, but not seen in that group. Check it in Kite")
                print(f"✅ {where}: added {instrument}")
            except (KiteError, ValueError, KeyError) as e:
                note = " (may have been added)" if getattr(e, "unknown", False) else ""
                print(f"❌ {where}: {instrument}: {e}{note}")
                bad.append(failed(name, instrument, f"{e}{note}", group))
            time.sleep(0.3)  # go easy on Kite's rate limit
    return bad


def save_errors(bad):
    os.makedirs(os.path.dirname(ERRORS), exist_ok=True)
    with open(ERRORS, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(bad)
    print(f"💾 {len(bad)} row(s) not done. See {ERRORS}")


def bulk_create(kite):
    ui.hold = True
    source = ui.choose("Bulk watchlist from", ["CSV file", "Type the symbols"])
    if source is None:
        return
    rows, bad = read_csv() if source == 0 else typed()
    work, refused = plan(kite, rows)
    bad += refused
    for item in refused:
        print(f"⚠️  {item['watchlist']}: {item['symbol']}: {item['error']}")
    if work:
        table = []
        for name, is_new, items in work:
            by_group = {}
            for group, instrument in items:
                by_group.setdefault(group, []).append(instrument)
            for group, names in by_group.items() or [("", [])]:
                table.append([ui.text(name), "new" if is_new else "existing",
                              ui.text(group or "(first)"), ui.text(", ".join(names))])
        ui.table("⭐ To be done", ["Watchlist", "List", "Group", "Instruments"], table)
        if not kite.live:
            print("🧪 Paper mode: preview only, nothing was sent.")
        elif yes("Send this LIVE to your Kite watchlists?"):
            bad += apply(kite, work)
    else:
        print("ℹ️  Nothing to add.")
    if bad:
        save_errors(bad)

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
from ..ui.prompts import ask, pick_file, yes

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
    if not symbol.strip():
        raise ValueError("symbol is required")
    return name, group, f"{(exchange or 'NSE').strip().upper()}:{symbol.strip().upper()}"


def read_csv(path=None):
    path = path or INPUT
    if not os.path.exists(path):
        raise ValueError(f"create {path} with columns watchlist,group,symbol,exchange")
    rows, bad, ids = [], [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for line in csv.DictReader(f):
            line = {k.strip().lower(): v for k, v in line.items() if k}
            try:
                rows.append(row(*(line.get(k) for k in ("watchlist", "group", "symbol",
                                                          "exchange"))))
                ids.append(str(line.get("watch_id") or "").strip())
            except ValueError as e:
                bad.append({**line, "error": str(e)})
    return rows, bad, ids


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
    # `kite request` uses Kite's older API, which also wants watch_id and segment
    form = dict(watch_id=watch, segment=match.get("segment") or match["exchange"], exchange=match["exchange"], tradingsymbol=match["tradingsymbol"],
                weight=round(weight, 4), group=target["id"])
    args = ["request", "post", f"/api/marketwatch/{quote(str(watch), safe=':')}/items"]
    for field, value in form.items():
        args += ["--form", f"{field}={value}"]
    kite.write(*args)
    seen = find_group(detail(kite, watch), group) or {}
    return any(key(i) == same(instrument) for i in seen.get("items") or [])


def is_first(kite, name, group):
    found = lists(kite).get(name.upper())
    groups = detail(kite, found["id"]) if found else []
    return bool(groups) and find_group(groups[:1], group) is not None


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
                if group and is_first(kite, name, group):
                    group = ""  # `kite watchlist add` fills it, no raw request needed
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
                if group and isinstance(e, KiteError) and not note and groups_work:
                    groups_work = False  # Kite refused the request: do not repeat it
                    print("ℹ️  Other group rows are not sent. Run again and pick 'First group'.")
            time.sleep(0.3)  # go easy on Kite's rate limit
    return bad


def save_errors(bad):
    os.makedirs(os.path.dirname(ERRORS), exist_ok=True)
    with open(ERRORS, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(bad)
    print(f"💾 {len(bad)} row(s) not done. See {ERRORS}")


def complete(kite, rows, ids=()):
    """Keep what the rows say, and ask only for what is missing or not on Kite.

    `ids` is the file's watch_id column: it wins over the name. A blank group means the first group, or is asked
    for when the watchlist had to be asked too. None means back."""
    catalog = lists(kite)
    by_id = {str(w.get("id")): w["name"] for w in catalog.values()}
    editable = [w for w in catalog.values() if not w.get("is_static")]
    groups_of, moved, chosen, result = {}, {}, {}, []
    notes = set()  # printed once each

    def groups(name):
        if name not in groups_of:
            found = catalog.get(name.upper())
            groups_of[name] = detail(kite, found["id"]) if found else []
        return groups_of[name]

    for number, (name, group, instrument) in enumerate(rows):
        watch_id, note = ids[number] if number < len(ids) else "", None
        if watch_id in by_id:
            if name and name.upper() != by_id[watch_id].upper():
                note = f"ℹ️  watch_id {watch_id} is '{by_id[watch_id]}': used, not '{name}'."
            name = by_id[watch_id]
        elif watch_id:
            note = f"⚠️  watch_id {watch_id} is not on Kite: the watchlist column is used."
        if note and note not in notes:
            notes.add(note)
            print(note)
        if name.upper() not in catalog:
            name = by_id.get(name, name)
        asked_list = not name or (group and name.upper() not in catalog)
        if asked_list:  # no watchlist, or a new one that cannot have this group yet
            if name not in moved:
                new = f"Create '{name}' (no groups)" if name else "A new watchlist"
                why = f"'{name}' is not on Kite" if name else "No watchlist in the file"
                index = ui.choose(f"{why}. Upload into",
                                  [*(f"{w['name']}  (ID {w['id']})" for w in editable), new])
                if index is None:
                    return None
                moved[name] = (editable[index]["name"] if index < len(editable)
                               else name or ask("New watchlist name"))
            was, name = name, moved[name]
            if name == was:
                group = ""  # a new list only has its first group
        named = [str(g["name"]) for g in groups(name) if g.get("name")]
        wanted = group and not find_group(groups(name), group)  # not on that list
        if name.upper() in catalog and named and (wanted or (asked_list and not group)):
            if (name, group) not in chosen:
                label = f"Group '{group}' is not on {name}" if group else f"Group of {name}"
                create = [f"Create '{group}' on Kite Web now, then check again"] if wanted else []
                while (name, group) not in chosen:
                    index = ui.choose(f"{label}. Use", ["First group", *named, *create])
                    if index is None:
                        return None
                    if index <= len(named):
                        chosen[name, group] = named[index - 1] if index else ""
                        continue
                    ask(f"In Kite Web, add the group '{group}' to {name}, then press Enter",
                        optional=True)
                    groups_of.pop(name)  # read the list again
                    if find_group(groups(name), group):
                        print(f"✅ Found group '{group}' on {name}.")
                        chosen[name, group] = group
                    else:
                        print(f"⚠️  '{group}' is still not on {name}. Check the spelling.")
            group = chosen[name, group]
        elif wanted and name.upper() in catalog:
            group = ""  # the list has no named group to pick
        result.append((name, group, instrument))
    return result


def record(kite, path, rows, work, bad):
    """Write into the CSV where each row went: watchlist, group and watch_id.

    `rows` are the file's good lines, in order. A row that failed is left as it was."""
    catalog = lists(kite)
    refused = {(b["watchlist"].upper(), same(f"{b['exchange']}:{b['symbol']}")) for b in bad}
    sent = {(name.upper(), same(i)) for name, _, items in work for _, i in items}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers, lines = list(reader.fieldnames or []), list(reader)
    columns = {h.strip().lower(): h for h in headers}
    groups = {}
    for column in ("watchlist", "group", "watch_id", "group_id"):
        if column not in columns:
            columns[column] = column
            headers.append(column)
    waiting = iter(rows)
    for line in lines:
        clean = {k.strip().lower(): v for k, v in line.items() if k}
        try:
            row(*(clean.get(k) for k in ("watchlist", "group", "symbol", "exchange")))
        except ValueError:
            continue
        name, group, instrument = next(waiting)
        done = (name.upper(), same(instrument))
        if done in refused or name.upper() not in catalog:
            continue
        line[columns["watchlist"]] = name
        line[columns["watch_id"]] = catalog[name.upper()]["id"]
        if done in sent:
            line[columns["group"]] = group
            watch = catalog[name.upper()]["id"]
            if watch not in groups:
                groups[watch] = detail(kite, watch)
            found = (find_group(groups[watch], group) if group
                     else next(iter(groups[watch]), None))
            line[columns["group_id"]] = (found or {}).get("id", "")
    try:
        with open(path + ".tmp", "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(lines)
        os.replace(path + ".tmp", path)
        print(f"💾 watch_id written into {path}")
    except OSError as e:
        print(f"⚠️  Could not update the CSV file (is it open in Excel?): {e}")


def bulk_create(kite):
    ui.hold = True
    source = ui.choose("Bulk watchlist from", ["CSV file", "Type the symbols"])
    if source is None:
        return
    path = None
    if source == 0:
        path = pick_file(INPUT)
        if path is None:
            return
        rows, bad, ids = read_csv(path)
        ui.table(f"📄 {ui.text(os.path.basename(path))}: {len(rows)} row(s)",
                 ["Watchlist", "Group", "Instrument", "watch_id"],
                 [[ui.text(value) for value in (*line, number)] for line, number in zip(rows, ids)])
    else:
        (rows, bad), ids = typed(), []
    rows = complete(kite, rows, ids)
    if rows is None:
        return
    work, refused = plan(kite, rows)
    bad += refused
    for item in refused:
        print(f"⚠️  {item['watchlist']}: {item['symbol']}: {item['error']}")
    if work:
        table, catalog = [], lists(kite)
        for name, is_new, items in work:
            by_group = {}
            for group, instrument in items:
                by_group.setdefault(group, []).append(instrument)
            for group, names in by_group.items() or [("", [])]:
                number = "new" if is_new else ui.text(catalog[name.upper()]["id"])
                table.append([ui.text(name), number,
                              ui.text(group or "(first)"), ui.text(", ".join(names))])
        ui.table("⭐ To be done", ["Watchlist", "ID", "Group", "Instruments"], table)
        if yes(kite.warning + "Send to your Kite watchlists with --confirm?"):
            with kite.real_account():
                bad += apply(kite, work)
                if path:
                    record(kite, path, rows, work, bad)
    else:
        print("ℹ️  Nothing to add.")
    if bad:
        save_errors(bad)

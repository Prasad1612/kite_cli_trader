"""Price alerts: CSV bulk create/export, cleanup, re-enable and history."""
import csv
import os

from ..ui import common as ui
from ..core.kite import KiteError, flags
from ..ui.prompts import pick_file, yes
from ..ui.common import pick, table, text

INPUT = os.path.join("Input", "Alert", "1. Add_bulk_alerts.csv")
ERRORS = os.path.join("Output", "Alert", "2. alerts_errors.csv")
EXPORT = os.path.join("Output", "Alert", "3. Active Alerts.csv")
FIELDS = ["uuid", "name", "lhs_tradingsymbol", "lhs_exchange", "operator",
          "rhs_constant", "status", "created_at", "updated_at"]


def alerts(kite, status=None):
    return kite.read("alerts", "list", *flags(status=status))


def save(path, rows, fields):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"💾 Saved {path}")


def command(row):
    """One CSV row -> (what makes it a duplicate, the kite command)."""
    symbol, exchange = row["symbol"].strip().upper(), row["exchange"].strip().upper()
    operator, price = row["operator"].strip(), float(row["price"])
    if not symbol or not exchange or operator not in (">=", "<=", ">", "<", "=="):
        raise ValueError("check symbol, exchange and operator")
    name = (row.get("name") or "").strip() or f"{symbol} Alert"
    tags = [t.strip() for t in (row.get("tags") or "").split(",") if t.strip()]
    if tags:  # `alerts create` has no tags flag, so post the form directly
        form = dict(name=name, type="simple", lhs_exchange=exchange, lhs_tradingsymbol=symbol,
                    lhs_attribute="LastTradedPrice", operator=operator, rhs_type="constant",
                    rhs_constant=price)
        args = ["request", "post", "/alerts"]
        for pair in [*form.items(), *(("tags", t) for t in tags)]:
            args += ["--form", f"{pair[0]}={pair[1]}"]
    else:
        args = ["alerts", "create", *flags(name=name, lhs=f"{exchange}:{symbol}",
                                           operator=operator, value=price)]
    return (symbol, exchange, operator, price), args


def bulk_create(kite):
    ui.hold = True
    path = pick_file(INPUT)
    if path is None:
        return
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    active = {(a["lhs_tradingsymbol"], a["lhs_exchange"], a["operator"], float(a["rhs_constant"]))
              for a in alerts(kite, "enabled")
              # comparison alerts and other fields are not duplicates of a price alert
              if a.get("rhs_type") != "instrument" and a.get("rhs_constant") is not None
              and a.get("lhs_attribute", "LastTradedPrice") == "LastTradedPrice"}
    errors, todo, preview = [], [], []
    for row in rows:
        try:
            key, args = command(row)
            status = "already active, skip" if key in active else "new"
            if status == "new":
                todo.append((row, key, args))
                active.add(key)
        except (ValueError, KeyError, AttributeError) as e:
            status = f"error: {e}"
            errors.append({**row, "error": str(e)})
        preview.append([text(row.get(k) or "") for k in
                        ("symbol", "exchange", "operator", "price", "name", "tags")]
                       + [text(status)])
    table(f"📄 {text(os.path.basename(path))}: {len(rows)} row(s)",
          ["Symbol", "Exchange", "Op", ">Price", "Name", "Tags", "Status"], preview)
    if not todo:
        print("ℹ️  No new alerts to create.")
    elif not yes(f"{kite.warning}Create {len(todo)} alert(s) on Kite?"):
        print("❌ Cancelled. Nothing was sent.")
    else:
        for row, (symbol, _, operator, price), args in todo:
            try:
                with kite.real_account():
                    kite.write(*args)
                print(f"✅ Created alert: {symbol} {operator} {price}")
            except KiteError as e:
                print(f"❌ Failed: {symbol}: {e}")
                errors.append({**row, "error": str(e)})
    if errors:
        save(ERRORS, errors, [k for k in errors[0] if k])


def export(kite):
    ui.hold = True
    rows = alerts(kite, "enabled")
    if rows:
        save(EXPORT, rows, FIELDS)
    else:
        print("ℹ️  No active alerts found.")


def cleanup(kite):
    index = ui.choose("🧹 Cleanup Options", ["💣 Delete ALL alerts (Active + Triggered/Disabled)",
                                             "⚡ Delete only ACTIVE alerts",
                                             "💤 Delete only TRIGGERED/DISABLED alerts"])
    choice = "" if index is None else str(index + 1)
    wanted = {"1": {"enabled", "disabled"}, "2": {"enabled"}, "3": {"disabled"}}
    if choice not in wanted:
        return
    ids = [a["uuid"] for a in alerts(kite)
           if a["status"] in wanted[choice]]
    if ids and yes(f"{kite.warning}Delete {len(ids)} alerts?"):
        with kite.real_account():
            result = kite.write("alerts", "delete", *ids)
        if result is not None:
            print(f"🗑️  Deleted {len(ids)} alerts.")
    elif not ids:
        print("ℹ️  No matching alerts found to delete.")


def reactivate(kite):
    ui.hold = True
    disabled = alerts(kite, "disabled")
    if not disabled:
        print("ℹ️  No disabled alerts found.")
        return
    for a in disabled:
        print(f"- {a['name']} ({a['type']})")
    # Enabling an alert-to-order (ATO) alert re-arms its orders.
    if not yes(kite.warning + "Re-enable all of these? ATO alerts can place orders."):
        return
    for a in disabled:
        try:
            with kite.real_account():  # paper: an ATO alert is still not sent
                result = kite.write("alerts", "enable", a["uuid"])
            if result is not None:
                print(f"✅ Enabled {a['name']}")
        except KiteError as e:
            print(f"❌ Failed: {a['name']}: {e}")


def manage(kite):
    """Pick an alert by number, then act on it. No UUID typing."""
    from ..ui.menus import alert_actions

    rows = alerts(kite)
    table("🔔 Alerts", [">No", "Name", "Symbol", "Condition", "Status"],
          [[str(i), text(a["name"]), text(a["lhs_tradingsymbol"]),
            text(f"{a['operator']} {a.get('rhs_constant') or a.get('rhs_tradingsymbol')}"),
            a["status"]] for i, a in enumerate(rows, 1)])
    alert = pick(rows, "Alert", lambda a: f"{a['name']} ({a['status']})")
    if alert:
        alert_actions(kite, alert)

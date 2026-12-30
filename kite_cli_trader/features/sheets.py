"""Trade plans from a CSV file, an Excel file or the 'PyTrade' Google Sheet.

All use the same columns as `order_data` in kite_cli.py, one trade per row. Required
amount and Risk:Reward are calculated, and written back to CSV and Excel files.
"""
import csv
import json
import os

from ..core.kite import KiteError
from ..ui.common import choose, rr_bar, table, text

CSV_FILE = os.path.join("Input", "Orders", "Trade Plans.csv")
EXCEL_FILE = os.path.join("Input", "Orders", "Trade Plans.xlsx")
REQUIRED, RATIO = "required_amount", "risk_reward"


# ---------- sources: each returns a plan, or None for Back ----------
def load_file(kite):
    """Use the only trade file there is; with both CSV and Excel, ask which."""
    found = [path for path in (CSV_FILE, EXCEL_FILE) if os.path.exists(path)]
    if not found:
        raise ValueError(f"no trade file. Create {CSV_FILE} or {EXCEL_FILE}")
    loaders = {CSV_FILE: load_csv, EXCEL_FILE: load_excel}
    if len(found) == 1:
        print(f"📄 Using {found[0]}")
        return loaders[found[0]](kite)
    while True:
        index = choose("📂 Which file?", [f"CSV   ({CSV_FILE})", f"Excel ({EXCEL_FILE})"])
        if index is None:
            return None
        plan = loaders[found[index]](kite)
        if plan:
            return plan


def load_google(kite):
    import gspread  # only needed for this option

    client = gspread.service_account(filename="credentials/credentials.json")
    plans = tidy(client.open("PyTrade").worksheet("Trade Plans").get_all_records())
    calculate(kite, plans)
    return pick(plans)


def load_csv(kite):
    with open(CSV_FILE, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers, rows = list(reader.fieldnames or []), list(reader)
    plans = tidy(rows)
    calculate(kite, plans)
    try:
        save_csv(headers, rows, plans)
    except OSError as e:
        print(f"⚠️  Could not update the CSV file (is it open in Excel?): {e}")
    return pick(plans)


def load_excel(kite):
    """Reads the 'Trade Plans' tab, or the first tab if there is none."""
    from openpyxl import load_workbook  # only needed for this option

    # data_only: a formula cell gives the value Excel last saved, not the formula
    book = load_workbook(EXCEL_FILE, data_only=True)
    values = list(sheet_of(book).iter_rows(values_only=True))
    headers = values[0] if values else ()
    plans = tidy([dict(zip(headers, row)) for row in values[1:]])
    calculate(kite, plans)
    try:
        save_excel(plans)
    except OSError as e:
        print(f"⚠️  Could not update the Excel file (close it in Excel): {e}")
    return pick(plans)


# ---------- reading and calculating ----------
def tidy(rows):
    """Plans with clean column names. `_row` remembers the line each came from."""
    plans = []
    for index, row in enumerate(rows):
        plan = {str(k).strip().lower(): v for k, v in row.items() if k and v not in (None, "")}
        plan.pop(REQUIRED, None)  # always calculated afresh
        plan.pop(RATIO, None)
        if plan:
            plans.append(dict(plan, _row=index))
    if not plans:
        raise ValueError("there are no trade rows")
    return plans


def word(plan, key):
    return str(plan.get(key, "-")).strip().upper()


def margin_query(kite, plan):
    """The order in the form Kite's margin calculator takes."""
    market = word(plan, "entry_order_type") == "MARKET"
    price = 0 if market else float(plan["entry_price"])
    return dict(variety="regular", exchange=word(plan, "segment"),
                tradingsymbol=word(plan, "symbol"), transaction_type=word(plan, "side"),
                order_type="MARKET" if market else "LIMIT",
                quantity=int(float(plan["quantity"])), product=word(plan, "product_type"),
                price=price, trigger_price=0)


def required_amount(kite, query):
    """Kite's margin for this one order.

    One order per request, like the Order Summary. Rows are separate trade ideas,
    so a BUY and a SELL of one symbol must not be calculated together.
    """
    data = kite.read("margins", "orders", "--input-json", json.dumps([query]))
    return round(float(data[0]["total"]), 2)


def calculate(kite, plans):
    """Add required amount (Kite's margin) and Risk:Reward. A bad row is left blank."""
    queries = {}
    for i, plan in enumerate(plans):
        try:
            queries[i] = margin_query(kite, plan)
            if queries[i]["order_type"] == "MARKET":
                entry = kite.last_price(f"{queries[i]['exchange']}:{queries[i]['tradingsymbol']}")
            else:
                entry = queries[i]["price"]
            risk = abs(entry - float(plan["stop_loss_trigger"]))
            plan[RATIO] = round(abs(float(plan["target_price"]) - entry) / risk, 2)
        except (KiteError, ValueError, KeyError, TypeError, ZeroDivisionError):
            pass
    for i, query in queries.items():
        try:
            plans[i][REQUIRED] = required_amount(kite, query)
        except (KiteError, ValueError, KeyError, IndexError, TypeError) as e:
            print(f"⚠️  Row {i + 1}: required amount unavailable: {e}")


# ---------- writing the two columns back ----------
def save_csv(headers, rows, plans):
    names = {h.strip().lower(): h for h in headers}
    for column in (REQUIRED, RATIO):
        if column not in names:
            names[column] = column
            headers.append(column)
    by_row = {p["_row"]: p for p in plans}
    for index, row in enumerate(rows):
        for column in (REQUIRED, RATIO):
            row[names[column]] = by_row.get(index, {}).get(column, "")
    with open(CSV_FILE + ".tmp", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(CSV_FILE + ".tmp", CSV_FILE)


def sheet_of(book):
    return book["Trade Plans"] if "Trade Plans" in book.sheetnames else book.worksheets[0]


def save_excel(plans):
    from openpyxl import load_workbook

    book = load_workbook(EXCEL_FILE)
    # Saving would drop the stored results of formulas, so leave such a file alone.
    if any(c.data_type == "f" for s in book.worksheets for row in s.iter_rows() for c in row):
        print("ℹ️  The Excel file has formulas, so it is not changed. Results are shown below.")
        return
    sheet = sheet_of(book)
    names = {str(c.value).strip().lower(): c.column for c in sheet[1] if c.value}
    for column in (REQUIRED, RATIO):
        if column not in names:
            names[column] = max(names.values(), default=0) + 1
            cell = sheet.cell(1, names[column], column)
            sheet.column_dimensions[cell.column_letter].width = 19
        for plan in plans:
            sheet.cell(plan["_row"] + 2, names[column]).value = plan.get(column)
    book.save(EXCEL_FILE + ".tmp")
    os.replace(EXCEL_FILE + ".tmp", EXCEL_FILE)


# ---------- terminal ----------
def number(value):
    """Two decimals for numbers; anything else is shown as typed."""
    if value is None:
        return "-"
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return text(value)


def show(plans):
    """The rows as an aligned table, the same for every source."""
    rows = []
    for i, p in enumerate(plans, 1):
        side = word(p, "side")
        colour = {"BUY": "green", "SELL": "red"}.get(side, "yellow")
        entry = "MARKET" if word(p, "entry_order_type") == "MARKET" else number(p.get("entry_price"))
        # SL has a limit price; SL-M shows its type instead
        sl_type = word(p, "sl_type")
        limit = number(p.get("stop_loss_limit")) if sl_type == "SL" else text(sl_type)
        try:
            ratio = rr_bar(float(p["entry_price"]), float(p["stop_loss_trigger"]),
                           float(p["target_price"]))
        except (KeyError, TypeError, ValueError):  # e.g. a MARKET entry has no price
            ratio = f"1:{p[RATIO]:.1f}" if RATIO in p else "-"
        rows.append([str(i), text(f"{word(p, 'segment')}:{word(p, 'symbol')}"),
                     text(word(p, "product_type")), f"[{colour}]{text(side)}[/]",
                     text(p.get("quantity", "-")), entry, number(p.get("target_price")),
                     number(p.get("stop_loss_trigger")), limit, number(p.get(REQUIRED)), ratio])
    table("📋 Trade Plans", [">No", "Symbol", "Type", "Side", ">Qty", ">Entry", ">Target",
                            ">SL", ">Limit", ">Required ₹", ">Risk:Reward"], rows)


def pick(plans):
    """Show the rows and return the chosen one, or None for Back."""
    show(plans)
    index = choose("👉 Row to execute",
                   [f"{word(p, 'side')} {p.get('quantity', '-')} "
                    f"{word(p, 'segment')}:{word(p, 'symbol')}" for p in plans])
    if index is None:
        return None
    return {k: v for k, v in plans[index].items() if k != "_row"}

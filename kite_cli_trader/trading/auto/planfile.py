"""Read trade plans from CSV / Excel rows."""
import csv
import glob
import os
from ...features import sheets
from ..orders import basics


# ---------- plans ----------
def normalize(row):
    """One clean LIMIT plan from a file row, or ValueError."""
    word = lambda k, d="": str(row.get(k, d)).strip().upper()
    p = dict(exchange=word("segment"), symbol=word("symbol"), product=word("product_type"),
             side=word("side"), sl_type=word("sl_type", "SL-M"), qty=float(row.get("quantity", 0)),
             entry=float(row.get("entry_price", 0)), target=float(row.get("target_price", 0)),
             trigger=float(row.get("stop_loss_trigger", 0)),
             limit=float(row.get("stop_loss_limit") or 0))
    if (p["exchange"] not in ("NSE", "NFO") or p["product"] not in ("MIS", "CNC", "NRML")
            or p["side"] not in ("BUY", "SELL") or not p["symbol"]):
        raise ValueError("check segment, symbol, product_type and side")
    if p["qty"] <= 0 or p["qty"] != int(p["qty"]):
        raise ValueError("quantity must be a positive whole number")
    basics.check_prices(p["side"], p["entry"], p["target"], p["trigger"], p["limit"], p["sl_type"])
    p["qty"] = int(p["qty"])
    p["id"] = ":".join(str(p[k]) for k in ("exchange", "symbol", "side", "entry", "target", "trigger"))
    return p


def find_files():
    found = glob.glob(os.path.join("Input", "Orders", "*.csv")) + \
        glob.glob(os.path.join("Input", "Orders", "*.xlsx"))
    return sorted(f for f in found if not os.path.basename(f).startswith("~$"))


def read_rows(path):
    if path.endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    from openpyxl import load_workbook

    values = list(sheets.sheet_of(load_workbook(path, data_only=True)).iter_rows(values_only=True))
    return [dict(zip(values[0], row)) for row in values[1:]] if values else []


def collect(sources):
    """sources: [(name, rows)]. Bad rows are reported and skipped; repeats are dropped."""
    plans = {}
    for name, rows in sources:
        try:
            for row in sheets.tidy(rows):
                try:
                    p = normalize(row)
                    plans.setdefault(p["id"], dict(p, source=name))
                except (ValueError, TypeError) as e:
                    print(f"⚠️  {name} row {row['_row'] + 2} skipped: {e}")
        except ValueError as e:
            print(f"⚠️  {name}: {e}")
    return list(plans.values())

"""NSE weekday holidays. `kite` has no command for them.

2027 dates: NSE circulars CMTR/78111 and FAOP/78112 of 22 December 2026. Add later
changes, or a new year, to holidays.txt (one YYYY-MM-DD per line) where you run it.
Muhurat sessions are treated as closed.
"""
import os
from datetime import date

FILE = "holidays.txt"
warned = set()
NSE = """2026-12-25
2027-01-26 2027-03-10 2027-03-22 2027-03-26 2027-04-14 2027-04-15 2027-04-19
2027-05-17 2027-06-16 2027-10-29"""


def dates():
    days = set(NSE.split())
    if os.path.exists(FILE):
        with open(FILE, encoding="utf-8-sig") as f:
            for line in f:
                text = line.split("#")[0].strip()
                if not text:
                    continue
                try:
                    days.add(date.fromisoformat(text).isoformat())
                except ValueError:
                    if text not in warned:
                        warned.add(text)
                        print(f"⚠️  {FILE}: '{text}' is not YYYY-MM-DD, ignored.")
    return days


def trading_day(day):
    """Not a weekend and not a listed holiday."""
    return day.weekday() < 5 and day.isoformat() not in dates()


def year_listed(year):
    return any(d.startswith(f"{year}-") for d in dates())

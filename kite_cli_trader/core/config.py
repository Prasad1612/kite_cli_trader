"""Trading rules from config.yaml. A wrong value is an error, never silently ignored."""
import json
import os
import re

import yaml

FILE = "config.yaml"
OLD_FILE = "auto_settings.json"  # used before config.yaml

TEMPLATE = """# Trading rules. Change the value after ":" and save, then restart the program.

# --- Auto Trader entry ---
near_percent: 0.2          # place the entry when price is this % close to entry_price
cancel_percent: 1.0        # cancel an unfilled entry if price moves this % away
entry_minutes: 10          # cancel an unfilled entry after this many minutes
max_trades: 3              # filled trades per day
max_open_trades: 3         # trades together, in "together" mode
last_entry: "15:00"        # no new entry from this time
square_off: "15:12"        # MIS trades are closed at this time
check_seconds: 5           # how often Auto Trader checks prices

# --- Safety (all orders) ---
safe_zone_percent: 0.5     # new orders stay this % inside upper and lower circuit
gap_exit_percent: 1.0      # price this % past the SL limit: exit at market
poll_seconds: 3            # how often a waiting manual order is checked
audit_seconds: 30          # how often SL / target quantity is checked

# --- Loss limits (on: true or false, type: amount or percent) ---
trade_loss_on: false
trade_loss_type: amount
trade_loss_limit: 0        # rupees
trade_loss_percent: 0      # % of trade amount

daily_loss_on: false
daily_loss_type: amount
daily_loss_limit: 0
daily_loss_percent: 0      # % of capital

weekly_loss_on: false
weekly_loss_type: amount
weekly_loss_limit: 0
weekly_loss_percent: 0

monthly_loss_on: false
monthly_loss_type: amount
monthly_loss_limit: 0
monthly_loss_percent: 0

capital_source: margin     # margin (day's starting margin) or fixed
capital_amount: 0          # used when capital_source is fixed
"""
DEFAULTS = yaml.safe_load(TEMPLATE)


def read(path):
    if not os.path.exists(path):
        return TEMPLATE
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def checked(name, value):
    default = DEFAULTS[name]
    if name in ("last_entry", "square_off"):
        if type(value) is int:  # YAML reads an unquoted 15:00 as the number 900
            value = "{:02d}:{:02d}".format(*divmod(value, 60))
        ok = isinstance(value, str) and re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", value)
        value = value.zfill(5) if ok else value
    elif isinstance(default, bool):
        ok = isinstance(value, bool)
    elif name.endswith("_type"):
        ok = value in ("amount", "percent")
    elif name == "capital_source":
        ok = value in ("margin", "fixed")
    else:
        ok = type(value) in (int, float) and 0 <= value < float("inf")
        if name in ("max_trades", "max_open_trades"):
            ok = ok and type(value) is int
        if name in ("check_seconds", "poll_seconds", "audit_seconds", "max_open_trades"):
            ok = ok and value >= 1
        if name == "safe_zone_percent":
            ok = ok and value < 20
    if not ok:
        raise ValueError(f"{FILE}: wrong value for {name}: {value!r}")
    return value


def load():
    if os.path.exists(OLD_FILE):  # keep the limits you had already set
        with open(OLD_FILE, encoding="utf-8-sig") as f:
            old = json.load(f)
        save({k: v for k, v in old.items() if k in DEFAULTS})
        os.replace(OLD_FILE, OLD_FILE + ".old")
        print(f"ℹ️  Your {OLD_FILE} settings were copied into {FILE}.")
    text = read(FILE)
    try:
        found = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"{FILE} cannot be read: {e}")
    if not isinstance(found, dict):
        raise ValueError(f"{FILE}: write each rule as  name: value")
    for name in found:
        if name not in DEFAULTS:
            raise ValueError(f"{FILE}: unknown rule {name!r}. Check the spelling")
        if len(re.findall(rf"(?m)^{name}\s*:", text)) > 1:
            raise ValueError(f"{FILE}: {name} is written twice")
    values = {k: checked(k, v) for k, v in {**DEFAULTS, **found}.items()}
    if values["last_entry"] > values["square_off"]:
        raise ValueError(f"{FILE}: last_entry must not be after square_off")
    return values


def save(changes):
    """Rewrite only the changed values, so your comments stay."""
    text = read(FILE)
    for name, value in changes.items():
        value = checked(name, value)
        word = (str(value).lower() if isinstance(value, bool)
                else f'"{value}"' if name in ("last_entry", "square_off") else str(value))
        line = re.compile(rf"(?m)^({name}[ \t]*:[ \t]*)[^#\r\n]*?([ \t]*(#.*)?)$")
        text, count = line.subn(lambda m: m[1] + word + m[2], text)
        if not count:
            text = text.rstrip("\n") + f"\n{name}: {word}\n"
    with open(FILE + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(FILE + ".tmp", FILE)

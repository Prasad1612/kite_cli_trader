"""Loss limits, each switched on or off.

Per trade: rupees, or % of the trade amount (entry price x quantity).
Daily, weekly, monthly: rupees, or % of capital (the day's starting margin or a fixed amount).
Results of Auto Trader and Manual Order trades are counted (after charges when
CHARGES is on), plus any amount you add by hand.
"""
import json
import math
import os
from datetime import datetime, timedelta, timezone

from rich.panel import Panel

from ..ui import common as ui
from ..ui.prompts import ask

IST = timezone(timedelta(hours=5, minutes=30))
PERIODS = ("daily", "weekly", "monthly")
SETTINGS_FILE = "auto_settings.json"


def today():
    return datetime.now(IST).date()


def path(kite):
    return os.path.join("Output", "Auto", f"pnl_{'live' if kite.live else 'paper'}.json")


def load(file):
    """{} if there is no file. A damaged file is an error, never read as no loss."""
    if not os.path.exists(file):
        return {}
    with open(file, encoding="utf-8-sig") as f:
        return json.load(f)


def write(file, data):
    os.makedirs(os.path.dirname(file) or ".", exist_ok=True)
    with open(file + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(file + ".tmp", file)


def record(kite, key, pnl, day=None):
    book = load(path(kite))
    day = (day or today()).isoformat()
    book[f"{day}:{key}"] = dict(date=day, pnl=round(pnl, 2))
    write(path(kite), book)


def totals(kite, day=None):
    day = day or today()
    start = dict(daily=day, weekly=day - timedelta(days=day.weekday()), monthly=day.replace(day=1))
    book = load(path(kite)).values()
    return {p: round(sum(r["pnl"] for r in book
                         if start[p].isoformat() <= r["date"] <= day.isoformat()), 2)
            for p in PERIODS}


def capital(kite, cfg, day=None):
    """What the % of day, week and month limits is taken of.

    The starting margin is read once a day and saved, so the limit does not move as you trade.
    Paper mode reads it from your real account.
    """
    if cfg.get("capital_source") == "fixed":
        amount = float(cfg.get("capital_amount") or 0)
        if not amount > 0:
            raise ValueError("set the capital amount in Loss limits")
        return amount
    day = (day or today()).isoformat()
    file = os.path.join("Output", "Auto", f"capital_{'live' if kite.live else 'paper'}.json")
    saved = load(file)
    if saved.get("date") == day:
        return saved["amount"]
    equity = kite.read("user", "margins").get("equity", {})
    amount = float(equity.get("available", {}).get("opening_balance") or equity.get("net") or 0)
    if not amount > 0:
        raise ValueError("the starting margin is 0. Set a fixed capital in Loss limits")
    write(file, dict(date=day, amount=amount))
    return amount


def percent(cfg, name):
    value = float(cfg.get(f"{name}_loss_percent") or 0)
    if not 0 < value <= 100:
        raise ValueError(f"{name} loss limit is on but has no percentage")
    return value


def amount(cfg, name):
    value = float(cfg.get(f"{name}_loss_limit") or 0)
    if not value > 0:
        raise ValueError(f"{name} loss limit is on but has no amount")
    return value


def period_limit(kite, cfg, period, day=None):
    """The day / week / month limit in rupees."""
    if cfg.get(f"{period}_loss_type") == "percent":
        return round(capital(kite, cfg, day) * percent(cfg, period) / 100, 2)
    return amount(cfg, period)


def trade_limit(cfg, trade_amount):
    """Most one trade may risk at its stop-loss, in rupees, or None if there is no limit."""
    if not cfg.get("trade_loss_on"):
        return None
    if cfg.get("trade_loss_type") == "percent":
        return round(trade_amount * percent(cfg, "trade") / 100, 2)
    return amount(cfg, "trade")


def room(kite, cfg, day=None):
    """(rupees still allowed to lose, period) for the tightest switched-on limit, or None."""
    on = [p for p in PERIODS if cfg.get(f"{p}_loss_on")]
    if not on:
        return None
    made = totals(kite, day)
    return min((period_limit(kite, cfg, p, day) + made[p], p) for p in on)


# ---------- manual trades ----------
def open_risk(kite):
    """What the running Auto Trader and Manual Order trades lose if their stops are hit."""
    total = 0.0
    for folder, name in (("Auto", f"day_{'live' if kite.live else 'paper'}.json"),
                         ("Bracket", f"{'live' if kite.live else 'paper'}.json")):
        for t in load(os.path.join("Output", folder, name)).get("trades", []):
            if t["state"] in ("placing", "entry", "open", "closing"):
                p = t["plan"]
                stop = p["limit"] if p["sl_type"] == "SL" else p["trigger"]
                total += abs(p["entry"] - stop) * (t.get("qty") or p["qty"])
    return total


def warnings(kite, risk=0.0, trade_amount=0.0):
    """Why a trade of your own would break a limit. Empty if it would not.
    Without a risk (an order with no stop-loss) only limits already used up are reported."""
    try:
        cfg, found = load(SETTINGS_FILE), []
        cap = trade_limit(cfg, trade_amount) if risk else None
        if cap is not None and risk > cap + 1e-9:
            found.append(f"This trade risks ₹{risk:,.2f}. The per trade limit is ₹{cap:,.2f} "
                         f"({described(cfg, 'trade')}).")
        left = room(kite, cfg)
        if left:
            at_risk = risk + open_risk(kite) if risk else 0.0
            if left[0] <= 0:
                found.append(f"The {left[1]} loss limit is already reached.")
            elif at_risk > left[0] + 1e-9:
                found.append(f"₹{at_risk:,.2f} at risk with open trades, but the {left[1]} "
                             f"limit leaves ₹{left[0]:,.2f}.")
        return found
    except Exception as e:  # an unchecked limit must be seen, not skipped
        return [f"The loss limits could not be checked: {e}"]


def allow(found):
    """Show the warnings and ask for a click. True to place the order anyway."""
    body = "\n".join(f"• {ui.text(line)}" for line in found)
    ui.console.print(Panel(body, title="[bold]⚠ LOSS LIMIT WARNING[/]", border_style="red",
                           style="bold yellow", expand=False))
    return ui.choose("Over the loss limit. What now?",
                     ["Do not place", "Place anyway"]) == 1


# ---------- menu ----------
def described(cfg, name):
    """How a limit is set, in words."""
    if not cfg.get(f"{name}_loss_on"):
        return "-"
    if cfg.get(f"{name}_loss_type") == "percent":
        base = "trade amount" if name == "trade" else "capital"
        return f"{float(cfg.get(f'{name}_loss_percent') or 0):g}% of {base}"
    return f"₹{float(cfg.get(f'{name}_loss_limit') or 0):,.2f}"


def overview(kite, cfg):
    made = totals(kite)
    rows = []
    for name in ("trade", *PERIODS):
        on = bool(cfg.get(f"{name}_loss_on"))
        limit = left = "-"
        if on and name != "trade":
            try:
                value = period_limit(kite, cfg, name)
                limit = ui.money(value)
                remaining = value + made[name]
                left = f"[{'green' if remaining > 0 else 'bold red'}]{remaining:,.2f}[/]"
            except Exception as e:  # show the screen, so the setting can be corrected
                limit = f"[red]{ui.text(e)}[/]"
        rows.append(["per trade" if name == "trade" else name,
                     "[bold green]ON[/]" if on else "[dim]off[/]", described(cfg, name), limit,
                     "-" if name == "trade" else ui.money(made[name], True), left])
    ui.table(f"🚧 Auto Trader loss limits ({'LIVE' if kite.live else 'paper'})",
             ["Limit", "State", "Set as", ">Limit ₹", ">P&L so far ₹", ">Left ₹"], rows)
    base = (f"fixed ₹{float(cfg.get('capital_amount') or 0):,.2f}"
            if cfg.get("capital_source") == "fixed" else "day's starting margin")
    ui.console.print(f"[dim]Capital for % limits: {base}[/]")


def ask_number(label, default, most=None):
    value = float(ask(label, default=str(default or "")))
    if not (math.isfinite(value) and value > 0 and (most is None or value <= most)):
        raise ValueError("the value must be more than 0" + (f", at most {most}" if most else ""))
    return value


def choose_capital(cfg):
    index = ui.choose("Capital for % limits", ["Day's starting margin", "A fixed amount"])
    if index is None:
        return False
    if index == 1:
        cfg["capital_amount"] = ask_number("Capital in ₹", cfg.get("capital_amount"))
    cfg["capital_source"] = "fixed" if index == 1 else "margin"
    return True


def menu(kite):
    ui.hold = True
    cfg = load(SETTINGS_FILE)
    overview(kite, cfg)
    index = ui.choose("Change", ["Per trade", "Daily", "Weekly", "Monthly",
                                 "Capital for % limits", "Add a P&L amount by hand"])
    if index is None:
        return
    if index == 5:
        value = float(ask("Amount in ₹ (a loss is negative, e.g. -500)"))
        if not math.isfinite(value):
            raise ValueError("the amount must be a number")
        record(kite, f"hand-{datetime.now(IST):%H%M%S%f}", value)
        print("✅ Added to today.")
        return
    if index == 4:
        if choose_capital(cfg):
            write(SETTINGS_FILE, cfg)
            print("✅ Capital saved. It applies when Auto Trader is next started.")
        return
    name = ("trade", *PERIODS)[index]
    title = "Per trade" if name == "trade" else name.title()
    base = "trade amount" if name == "trade" else "capital"
    action = ui.choose(f"{title} limit", ["Set in ₹", f"Set as % of {base}", "Turn off"])
    if action is None:
        return
    if action == 0:
        cfg[f"{name}_loss_limit"] = ask_number("Largest loss allowed in ₹",
                                               cfg.get(f"{name}_loss_limit"))
    elif action == 1:
        cfg[f"{name}_loss_percent"] = ask_number(f"Largest loss as % of {base}",
                                                 cfg.get(f"{name}_loss_percent"), 100)
    if action < 2:
        cfg[f"{name}_loss_type"] = "percent" if action == 1 else "amount"
    cfg[f"{name}_loss_on"] = action < 2
    write(SETTINGS_FILE, cfg)
    print(f"✅ {title} loss limit {described(cfg, name) if action < 2 else 'off'}. "
          "It applies when Auto Trader is next started.")

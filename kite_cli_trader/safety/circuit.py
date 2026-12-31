"""Circuit limit and freeze quantity guard. An order that fails it is never sent."""
import json

from ..core.kite import KiteError

SAFE_ZONE_PERCENT = 0.5  # replaced at start-up by safe_zone_percent in config.yaml
DERIVATIVES = ("NFO", "BFO")


class Blocked(KiteError):
    """Not sent. A KiteError, so every caller treats it like a refused order."""


def problems(kite, exchange, symbol, levels, quantity=None, entry=False, exit_order=False):
    """Why this order must not be sent; an empty list if it is safe.

    levels: {"Target": 11.0, ...}; empty and zero prices are skipped.
    entry: a new position, so the last price and a locked stock are checked too.
    exit_order: protects an open position. Only the real circuits block it, and it
    still goes if they cannot be read, so a data error never removes a stop-loss.
    """
    key, found = f"{exchange}:{symbol}", []
    try:
        quote = kite.read("market", "quote", key)[key]
        lower = float(quote["lower_circuit_limit"])
        upper = float(quote["upper_circuit_limit"])
        last = float(quote["last_price"])
        if not 0 < lower < upper:
            raise ValueError("no circuit limits")
    except (KiteError, KeyError, TypeError, ValueError) as e:
        if exit_order:
            print(f"⚠️  {symbol}: circuit limits not checked ({e}). Sending the exit anyway.")
            return []
        return [f"Circuit limits cannot be read ({e})"]

    margin = 0 if exit_order else SAFE_ZONE_PERCENT / 100
    low, high = round(lower * (1 + margin), 2), round(upper * (1 - margin), 2)
    if entry:
        levels = dict(levels, **{"Last price": last})
    for name, price in levels.items():
        if price and not low <= float(price) <= high:
            found.append(f"{name} ₹{float(price):g} is outside the safe zone ₹{low:g} to ₹{high:g} "
                         f"(circuits ₹{lower:g} to ₹{upper:g})")

    if entry:
        from ..trading.orders import basics  # here: basics imports the safety package

        depth = quote.get("depth") or {}
        if basics.market_open():  # the book is empty when the market is closed
            for side, who in (("buy", "buyers"), ("sell", "sellers")):
                if not any(row.get("quantity") for row in depth.get(side) or []):
                    found.append(f"No {who} in the market depth: the stock looks frozen at a circuit")

    if quantity and not exit_order:
        found += freeze_problems(kite, exchange, symbol, int(quantity))
    return found


def freeze_problems(kite, exchange, symbol, quantity):
    try:
        matches = kite.read("market", "resolve", f"{exchange}:{symbol}")["matches"]
        info = next(m for m in matches
                    if (m.get("exchange"), m.get("tradingsymbol")) == (exchange, symbol))
    except (KiteError, KeyError, TypeError, StopIteration) as e:
        return [f"Freeze quantity cannot be read ({e or 'instrument not found'})"]
    freeze = int(info.get("freeze_quantity") or 0)
    if not freeze:
        return (["Kite gave no freeze quantity for this contract"]
                if exchange in DERIVATIVES else [])
    if quantity > freeze:
        return [f"Quantity {quantity} is above the freeze quantity {freeze}"]
    return []


def warn(exchange, symbol, found):
    """The big warning."""
    bar = "🚨" * 30
    print(f"\a\n{bar}\n!!! ORDER NOT SENT: {exchange}:{symbol}")
    for why in found:
        print(f"!!!  ❌ {why}")
    print(f"{bar}\n")


def check(kite, exchange, symbol, levels, **options):
    """Print the big warning and raise Blocked if the order is not safe."""
    found = problems(kite, exchange, symbol, levels, **options)
    if found:
        warn(exchange, symbol, found)
        raise Blocked("; ".join(found))


def check_command(kite, args):
    """The same guard for orders and GTTs typed in the menus."""
    args = [str(a) for a in args]
    group, action = (args + ["", ""])[:2]
    if group not in ("orders", "gtt") or action not in ("place", "modify"):
        return
    o = {}
    for i, a in enumerate(args):
        if a.startswith("--"):
            name, eq, value = a[2:].partition("=")
            o[name.replace("-", "_")] = value if eq else (args[i + 1:i + 2] or [""])[0]
    try:
        if group == "gtt":
            orders = json.loads(o["orders_json"])
            triggers = json.loads(o["condition_json"])["trigger_values"]
        elif action == "modify":
            now = kite.read("orders", "get", o["order_id"])[-1]
            orders = [dict(now, quantity=o.get("quantity"), price=o.get("price"),
                           trigger_price=o.get("trigger_price"))]
        else:
            orders = [o]
        for i, order in enumerate(orders):
            levels = {"Price": order.get("price"), "Trigger": order.get("trigger_price")}
            if group == "gtt":
                levels["Trigger"] = triggers[i]
            check(kite, order["exchange"], order["tradingsymbol"], levels,
                  quantity=order.get("quantity"),
                  entry=group == "orders" and action == "place")
    except Blocked:
        raise
    except (KiteError, KeyError, IndexError, TypeError, ValueError) as e:
        warn("?", "?", [f"The order cannot be checked ({e!r})"])
        raise Blocked("order cannot be checked")

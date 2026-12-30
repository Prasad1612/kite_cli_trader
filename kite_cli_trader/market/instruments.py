"""Tick size and lot size, checked before an order is sent."""
from decimal import Decimal

from ..core.kite import KiteError


def find(kite, exchange, symbol):
    """The instrument's record, or None if Kite could not tell us."""
    try:
        matches = kite.read("market", "resolve", f"{exchange}:{symbol}")["matches"]
    except (KiteError, KeyError, TypeError) as e:
        print(f"⚠️  Tick / lot size not checked for {symbol}: {e}")
        return None
    for m in matches:
        if m.get("exchange") == exchange and m.get("tradingsymbol") == symbol:
            return m
    raise ValueError(f"instrument not found: {exchange}:{symbol}")


def check(kite, exchange, symbol, quantity=None, **prices):
    """ValueError if a price is off the tick or the quantity is not whole lots."""
    info = find(kite, exchange, symbol)
    if not info:
        return
    lot = int(info.get("lot_size") or 1)
    # MCX and currency quantities are entered in lots, so there is nothing to divide
    if quantity and lot > 1 and exchange in ("NSE", "BSE", "NFO", "BFO") and int(quantity) % lot:
        raise ValueError(f"{symbol}: quantity must be a multiple of the lot size {lot}")
    tick = Decimal(str(info.get("tick_size") or 0))
    for name, price in prices.items():
        if price and tick and Decimal(str(round(float(price), 4))) % tick:
            below = Decimal(str(round(float(price), 4))) // tick * tick
            raise ValueError(f"{symbol}: {name} {price} is not a multiple of the tick size "
                             f"{tick}. Try {below} or {below + tick}")

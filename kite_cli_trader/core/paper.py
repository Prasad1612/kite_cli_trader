"""Paper account: an order book that behaves like Kite's, filled from real last prices.

The same bracket code runs live and paper; only the orders end up here. Orders are
checked whenever the program reads them. No depth or partial fills.
"""
import functools
import json
import os
import sys
import threading
from datetime import datetime, time as clock, timedelta, timezone

from ..market.holidays import trading_day
from ..ui.common import money, table

IST = timezone(timedelta(hours=5, minutes=30))
BOOK = os.path.join("Output", "Paper", "Paper Orders.json")
OPEN_AT, CLOSE_AT = clock(9, 15), clock(15, 30)
# Zerodha's usual MIS auto square-off times. They can change.
SQUARE_OFF = {"NSE": clock(15, 25), "NFO": clock(15, 26),
              "BSE": clock(15, 25), "BFO": clock(15, 26)}
PENDING = ("OPEN", "TRIGGER PENDING")


def now():
    return datetime.now(IST)


BOOK_LOCK = threading.RLock()  # the background watcher uses the book too


def in_front():
    """False in the background watcher, which must not print over a menu."""
    return threading.current_thread() is threading.main_thread()


def locked(method):
    @functools.wraps(method)
    def run(*args):
        with BOOK_LOCK:
            return method(*args)
    return run


def screen(text):
    """Redraw one line in place. Terminal only, not the log."""
    if not in_front():
        return
    out = getattr(sys.stdout, "stream", sys.stdout)
    out.write(f"\r\033[K{text}")
    out.flush()


def session_day(moment):
    """The trading day an order placed now belongs to."""
    day = moment.date()
    if moment.time() >= CLOSE_AT:
        day += timedelta(days=1)
    while not trading_day(day):
        day += timedelta(days=1)
    return day.isoformat()


def past(order_day, at):
    moment = now()
    today = moment.date().isoformat()
    return today > order_day or (today == order_day and moment.time() >= at)


def options(args):
    return {args[i][2:].replace("-", "_"): args[i + 1]
            for i in range(len(args) - 1) if args[i].startswith("--")}


class Broker:
    def __init__(self, price_of, error):
        self.price_of, self.error = price_of, error  # price_of("NSE:IDEA") -> last price

    # ---------- storage ----------
    def load(self):
        if not os.path.exists(BOOK):
            return []
        with open(BOOK, encoding="utf-8") as f:
            return json.load(f)

    def save(self, book):
        os.makedirs(os.path.dirname(BOOK), exist_ok=True)
        with open(BOOK + ".tmp", "w", encoding="utf-8") as f:
            json.dump(book, f, indent=1)
        os.replace(BOOK + ".tmp", BOOK)

    def find(self, book, order_id):
        for o in book:
            if o["order_id"] == str(order_id).upper():
                return o
        raise self.error(f"no paper order {order_id}")

    def price(self, order):
        return self.price_of(f"{order['exchange']}:{order['tradingsymbol']}")

    # ---------- matching ----------
    def fill(self, order, price):
        order.update(status="COMPLETE", filled_quantity=order["quantity"], average_price=price,
                     filled_at=now().isoformat())
        if not in_front():
            return
        screen("")
        print(f"📝 PAPER {order['order_id']}: {order['transaction_type']} {order['quantity']} "
              f"{order['tradingsymbol']} filled @ ₹{price}")

    def cancel_order(self, order, why):
        order.update(status="CANCELLED", status_message=why)

    def match(self, order, last):
        buy = order["transaction_type"] == "BUY"
        if order["status"] == "TRIGGER PENDING":
            if not (last >= order["trigger_price"] if buy else last <= order["trigger_price"]):
                return
            if order["order_type"] == "SL-M":
                return self.fill(order, last)
            order["status"] = "OPEN"  # SL: the limit order is now working
        if order["order_type"] == "MARKET":
            self.fill(order, last)
        elif last <= order["price"] if buy else last >= order["price"]:
            self.fill(order, (min if buy else max)(order["price"], last))

    @locked
    def sync(self):
        """Apply prices, day expiry and MIS square-off to the book."""
        book = self.load()
        for o in book:
            if o["status"] not in PENDING:
                continue
            end = SQUARE_OFF[o["exchange"]] if o["product"] == "MIS" else CLOSE_AT
            moment = now()
            if past(o["day"], end):
                self.cancel_order(o, "expired at the end of the session")
            elif o["day"] == moment.date().isoformat() and moment.time() >= OPEN_AT:
                self.match(o, self.price(o))
        for (exchange, symbol, product), p in self.holdings(book).items():
            if product == "MIS" and p["qty"] and past(p["day"], SQUARE_OFF[exchange]):
                order = self.new(book, exchange=exchange, tradingsymbol=symbol, product=product,
                                 transaction_type="SELL" if p["qty"] > 0 else "BUY",
                                 quantity=abs(p["qty"]), order_type="MARKET")
                if in_front():
                    print("\n⏰ MIS square-off (paper).")
                self.fill(order, self.price(order))
        self.save(book)
        return book

    # ---------- orders ----------
    def new(self, book, **fields):
        order = dict(order_id=f"P{len(book) + 1}", variety="regular", price=0, trigger_price=0,
                     filled_quantity=0, average_price=0, status="OPEN", status_message="",
                     day=session_day(now()), order_timestamp=f"{now():%Y-%m-%d %H:%M:%S}")
        order.update(fields)
        book.append(order)
        return order

    @locked
    def place(self, args):
        o = options(args)
        book = self.sync()
        order = self.new(book, variety=o.get("variety", "regular"), exchange=o["exchange"],
                         tradingsymbol=o["tradingsymbol"], transaction_type=o["transaction_type"],
                         order_type=o["order_type"], quantity=int(o["quantity"]),
                         product=o["product"], price=float(o.get("price", 0)),
                         trigger_price=float(o.get("trigger_price", 0)))
        if order["order_type"] in ("SL", "SL-M"):
            last, buy = self.price(order), order["transaction_type"] == "BUY"
            order["status"] = "TRIGGER PENDING"
            if last >= order["trigger_price"] if buy else last <= order["trigger_price"]:
                order.update(status="REJECTED",
                             status_message=f"trigger price already crossed (last ₹{last})")
        self.save(book)
        return {"order_id": order["order_id"]}

    @locked
    def change(self, action, args):
        o = options(args)
        book = self.sync()
        order = self.find(book, o.get("order_id"))
        if order["status"] not in PENDING:
            raise self.error(f"order {order['order_id']} is already {order['status']}")
        if action == "cancel":
            self.cancel_order(order, "cancelled by you")
        else:
            for field, kind in (("quantity", int), ("price", float), ("trigger_price", float)):
                if field in o:
                    order[field] = kind(o[field])
            if "order_type" in o:
                order["order_type"] = o["order_type"]
        self.save(book)
        return {"order_id": order["order_id"]}

    # ---------- positions ----------
    def holdings(self, book):
        """Net quantity, average and booked P&L per (exchange, symbol, product)."""
        out = {}
        for o in sorted((o for o in book if o["status"] == "COMPLETE"),
                        key=lambda o: o["filled_at"]):
            key = (o["exchange"], o["tradingsymbol"], o["product"])
            p = out.setdefault(key, {"qty": 0, "avg": 0.0, "booked": 0.0, "day": o["day"]})
            qty = o["quantity"] if o["transaction_type"] == "BUY" else -o["quantity"]
            price = o["average_price"]
            if p["qty"] * qty >= 0:  # opening or adding
                p["avg"] = (p["avg"] * abs(p["qty"]) + price * abs(qty)) / abs(p["qty"] + qty)
                p["day"] = o["day"]
            else:
                closed = min(abs(qty), abs(p["qty"]))
                p["booked"] += closed * (price - p["avg"]) * (1 if p["qty"] > 0 else -1)
                if abs(qty) > abs(p["qty"]):
                    p["avg"], p["day"] = price, o["day"]
            p["qty"] += qty
        return out

    @locked
    def positions(self):
        net = []
        for (exchange, symbol, product), p in self.holdings(self.sync()).items():
            last = self.price_of(f"{exchange}:{symbol}")
            net.append(dict(exchange=exchange, tradingsymbol=symbol, product=product,
                            quantity=p["qty"], average_price=p["avg"] if p["qty"] else 0,
                            last_price=last,
                            pnl=round(p["booked"] + (last - p["avg"]) * p["qty"], 2)))
        return {"net": net}

    @locked
    def get(self, order_id):
        order = self.find(self.sync(), order_id)
        if order["status"] not in PENDING:
            screen("")
        else:  # the live price line while waiting
            last = self.price(order)
            held = self.holdings(self.load()).get(
                (order["exchange"], order["tradingsymbol"], order["product"]))
            pnl = (f" | P&L ₹{(last - held['avg']) * held['qty']:+.2f}"
                   if held and held["qty"] else "")
            screen(f"📊 [{now():%H:%M:%S}] {order['tradingsymbol']} ₹{last}{pnl}")
        return [order]

    def show(self, what, order_id=None):
        """Printed versions of the order book, trades and positions."""
        if what == "positions":
            table("📌 Paper positions", ["Symbol", ">Qty", ">Avg", ">LTP", ">P&L ₹"],
                  [[p["tradingsymbol"], str(p["quantity"]), money(p["average_price"]),
                    money(p["last_price"]), money(p["pnl"], True)]
                   for p in self.positions()["net"]])
            return
        sides = {"BUY": "green", "SELL": "red"}
        states = {"COMPLETE": "green", "REJECTED": "bold red", "CANCELLED": "dim",
                  "OPEN": "yellow", "TRIGGER PENDING": "magenta"}

        def paint(value, colours):
            return f"[{colours.get(value, 'white')}]{value}[/]"

        orders = [self.find(self.sync(), order_id)] if what == "get" else self.sync()
        if what == "trades":
            orders = [o for o in orders if o["status"] == "COMPLETE"]
        table(f"📝 Paper {'trades' if what == 'trades' else 'orders'}",
              ["ID", "Time", "Symbol", "Side", "Type", ">Qty", ">Price", ">Trigger", ">Filled @",
               "Status"],
              [[o["order_id"], o["order_timestamp"], o["tradingsymbol"],
                paint(o["transaction_type"], sides), o["order_type"], str(o["quantity"]), money(o["price"]), money(o["trigger_price"]),
                money(o["average_price"]), paint(o["status"], states)] for o in orders])

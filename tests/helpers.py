"""Set-up code used by more than one test file."""
from kite_cli_trader.trading.auto import planfile, store, trader
from kite_cli_trader.core.kite import flags


AUTO_ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", quantity=1,
           entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


TEN_ROW = dict(segment="NSE", product_type="MIS", side="BUY", sl_type="SL-M", symbol="IDEA",
           quantity=10, entry_price=10.4, target_price=11.0, stop_loss_trigger=10.2)


def auto_engine(live, slots, symbols="ABCD"):
    live.charges = False
    plans = planfile.collect([("t.csv", [dict(AUTO_ROW, symbol=s) for s in symbols])])
    return trader.Engine(live, plans, slots, dict(store.SETTINGS))


def fill_entry(fake, e, number):
    fake.fill(number, 10.4)
    symbol = fake.book[number]["tradingsymbol"]
    fake.positions.append(dict(exchange="NSE", tradingsymbol=symbol, product="MIS", quantity=1))
    e.tick()


def close(fake, e, order, price):
    fake.positions.clear()
    fake.fill(order, price)
    e.tick()


def place(kite, **changes):
    order = dict(exchange="NSE", tradingsymbol="IDEA", transaction_type="BUY",
                 order_type="LIMIT", quantity=1, product="MIS", price=10.0)
    order.update(changes)
    return kite.write("orders", "place", *flags(**order))["order_id"]


def typed(monkeypatch, *answers):
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))


class Terminal:
    def write(self, data):
        return len(data)

    def flush(self):
        pass

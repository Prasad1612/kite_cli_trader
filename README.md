# kite-cli-trader

Bracket orders, paper trading, a dashboard, price alerts and menus for Zerodha Kite,
built on the official [kite CLI](https://github.com/zerodha/kite-cli).

**Unofficial. Not made or endorsed by Zerodha. Real orders can lose real money.**

No `kiteconnect`, API secret or `credentials/config.json` is needed. Written against kite 0.3.0.

## Live or paper

| Command (from source) | Mode | Selection bar and box border |
|---|---|---|
| `python kite_cli.py` | 🔴 **LIVE: orders are real** | Red |
| `python kite_cli.py --paper` | 🧪 Paper: real prices, simulated orders | Green |

With no option the program is **LIVE**. A mistyped option stops it with an error.

## Setup

You need Python 3.12 or newer and the `kite` program.

1. Install `kite`.

   ```powershell
   # Windows (PowerShell)
   irm https://raw.githubusercontent.com/zerodha/kite-cli/main/scripts/install.ps1 | iex
   ```

   ```sh
   # Linux / macOS
   curl -fsSL https://raw.githubusercontent.com/zerodha/kite-cli/main/scripts/install.sh | sh
   ```

2. Log in and check: `kite auth login`, then `kite doctor`. Sessions expire daily around 06:00 IST.
3. In the project folder: `pip install -r requirements.txt`
4. Start with `python kite_cli.py --paper`.

Paper mode still reads your account (margins, holdings), so it needs a login.
If `kite` is not on your PATH, set the `KITE_BIN` environment variable to its full path.

## Install from PyPI

Install the `kite` program and log in first (steps 1 and 2 above), then:

```sh
pip install -U kite-cli-trader
pip install -U "kite-cli-trader[sheets,excel]"   # for Google Sheets and Excel
```

Save this as `kite_cli.py` in your trading folder:

```python
"""
pip install -U kite-cli-trader

Run : 
    python kite_cli.py            LIVE: orders are real    or
    python kite_cli.py --paper    paper trade: real prices, simulated orders.
"""

from kite_cli_trader.app import run

PRESS_ENTER                 = False             # After a result:     True  = wait for "Press Enter for the menu...",   False = the menu returns by itself
MOUSE                       = True              # True = click menus with the mouse,  False = keyboard only (mouse wheel scrolls as usual)

CHARGES                     = True              # True = show brokerage + taxes and net P&L (live and paper),  False = hide
enable_logging              = False             # Toggle True to enable logging


order_data = {
    "segment"               : "NSE"     ,       # "NSE" or "NFO"
    "product_type"          : "MIS"     ,       # "MIS" or "CNC" or "NRML"
    "side"                  : "BUY"     ,       # "BUY" or "SELL"
    "entry_order_type"      : "LIMIT"   ,       # "LIMIT" or "MARKET"
    "sl_type"               : "SL-M"    ,       # choose: "SL" or "SL-M"

    "symbol"                : "IDEA"    ,       # e.g. "IDEA", "RELIANCE", or "NIFTY24JUL20000CE"
    "quantity"              : 1         ,       # Must match lot size for options; 1+ for stocks
    "entry_price"           : 10.50     ,       # Only used if LIMIT order
    "target_price"          : 11.00     ,
    "stop_loss_trigger"     : 10.26     ,
    "stop_loss_limit"       : 10.25             # only used if SL (not SL-M)
}

if __name__ == "__main__":
    run(order_data, PRESS_ENTER, enable_logging, CHARGES, MOUSE)
```

```sh
python kite_cli.py --paper    # paper trade
python kite_cli.py            # LIVE: orders are real
```

Trade files, credentials, logs and the paper account are looked for in the folder you run it from.

You can also run `kite-cli-trader` (**LIVE**) or `kite-cli-trader --paper`, which reads
`order.json` for "Use Code Input".

**Upgrade old installs.** Version 0.0.1 worked differently (`--live` was needed to trade).
With the current version, no option means **LIVE**.

## Menu

| Group | Menu | What is in it |
|---|---|---|
| Start | Account & Setup | Login, logout, profile, health check, upgrade, config, help |
| Trade | Bracket Orders | Place order, Track entry order, Track SL / target |
| Trade | Orders & GTT | Order book, modify / cancel, history, trades, GTT list, create, delete |
| Monitor | Portfolio & Funds | Dashboard, holdings, positions, margins, auctions, authorise, convert |
| Monitor | Market Data | Price, OHLC, depth, search, candles, option chain, live ticks |
| Monitor | Watchlists | List, open, create, rename, add, remove, delete |
| Monitor | Price Alerts | Manage, create, compare, bulk create, export, bulk delete, re-enable |
| More | Mutual Funds | Holdings, SIPs, orders, search |
| More | Terminal UI | `kite tui` |
| More | Run a command | Any `kite` command |

**Keys:** Up/Down or Tab move, Right or Enter opens, Left or Esc goes back, or click a row.
Number keys jump to a row; press Enter to open it. `0` is Back / Exit. Y/N questions are typed.

Changes show a preview or ask first, except **Bulk create** for alerts. In paper mode nothing is sent to Kite, except login and
logout, and whatever you do inside the terminal UI, which is **always live**.

## Bracket orders

1. Choose **Bracket Orders > Place order**, then the input: code, CSV/Excel or Google Sheets.
2. Check the order summary (margin, profit, loss, risk:reward, charges) and answer Y.
3. The program waits for the entry to fill, places the stop-loss, then the target.
4. When one exit fills, it cancels the other.

A new order is refused if you already have an open position in that symbol.
Pending orders are not checked, so look at the order book before placing again.

`Ctrl+C` stops waiting or monitoring. It does **not** cancel orders. Resume with
**Track entry order** or **Track SL / target**.

If the market is closed in live mode you are offered an AMO, which places the **entry only**.
Add the exits after it fills with **Track entry order**.

### Order fields

| Field | Values |
|---|---|
| `segment` | `NSE` or `NFO` |
| `product_type` | `MIS`, `CNC` or `NRML` |
| `side` | `BUY` or `SELL` |
| `entry_order_type` | `LIMIT` or `MARKET` |
| `sl_type` | `SL` or `SL-M` |
| `symbol` | e.g. `IDEA`, or an NFO contract |
| `quantity` | Whole number; a multiple of the lot size for F&O |
| `entry_price` | Used for `LIMIT` |
| `target_price`, `stop_loss_trigger` | Required |
| `stop_loss_limit` | Used for `SL` only |

For a BUY: stop-loss < entry < target. For a SELL: target < entry < stop-loss.

### Where "Use Code Input" reads from

- `python Kite_cli.py: the `order_data` block in that file.
- `kite-cli-trader` command: `order.json` in the folder you run it from.

```json
{"segment": "NSE", "product_type": "MIS", "side": "BUY", "entry_order_type": "LIMIT",
 "sl_type": "SL-M", "symbol": "IDEA", "quantity": 1, "entry_price": 10.40,
 "target_price": 11.00, "stop_loss_trigger": 10.22, "stop_loss_limit": 10.20}
```

### CSV or Excel

Edit `Input/Orders/Trade Plans.csv` or `Input/Orders/Trade Plans.xlsx`, one trade per row, with the
columns above. If both exist, you are asked which. Excel uses the `Trade Plans` tab, or the first tab.

`required_amount` (Kite's margin) and `risk_reward` (before charges) are calculated and written back.
Close the file in Excel first. A workbook with formulas is not changed; saving any other workbook
may drop its charts or images.

### Google Sheets

1. Put a Google service account key at `credentials/credentials.json`.
2. Name the spreadsheet `PyTrade`, with a tab named `Trade Plans` using the same columns.
3. Share the spreadsheet with the service account's email address.

Keep the key private and out of version control.

## Price alerts in bulk

Create `Input/Alert/1. Add_bulk_alerts.csv` (not included):

```csv
name,symbol,exchange,operator,price,tags
IDEA breakout,IDEA,NSE,>=,11.00,
```

`operator` is one of `>=`, `<=`, `>`, `<`, `==`. `name` and `tags` are optional; separate several
tags with commas inside quotes. An alert already active with the same symbol, exchange, operator
and price is skipped. In live mode, **Bulk create** sends the rows without asking again.

Failed rows go to `Output/Alert/2. alerts_errors.csv`. **Export active** writes
`Output/Alert/3. Active Alerts.csv`.

## Paper trading

Orders go to a paper account that fills them from real last prices. The same bracket code runs
as live, including the order book, modify, cancel, trades, positions and the Dashboard.

- Orders are checked only while the program is reading them. Keep the window open.
- Nothing fills outside 09:15-15:30 IST on weekdays. Exchange holidays are not detected.
- There is no AMO. An order placed while the market is closed waits for the next open.
- MIS is squared off at 15:25 (NSE) or 15:26 (NFO). Unfilled orders expire with the session.
- No slippage, depth or partial fills, so live results will differ.
- Funds and holdings are your real ones. GTT and alert changes only show a preview.
- The paper account is `Output/Paper/Paper Orders.json`. Delete it to start again.

## Settings in ` kite_cli.py`

| Setting | Default | Effect |
|---|---|---|
| `PRESS_ENTER` | `False` | `True` waits for Enter after a result |
| `enable_logging` | `False` | `True` writes `logs/kite_cli_trader.log` |
| `CHARGES` | `True` | Show Kite's estimated charges and net P&L |
| `MOUSE` | `True` | `False` leaves the mouse for scrolling and selecting text |

These apply to `Kite_cli.py`. The `kite-cli-trader` command uses `CHARGES` and `MOUSE` on,
the other two off. DP charges on delivery sells are not included.

The log holds this program's messages, the `kite` commands run and replies to live orders.
It can contain account figures, so keep it private.

## Before trading live

- This is **not** an exchange bracket order. Stop-loss and target are two separate orders, linked
  only while this program runs. If it stops, both stay live and both can fill.
- A second exit order may need extra margin and be rejected. Watch for the `!!!` warnings.
- If an order is reported as not confirmed, check `kite orders list` before placing it again.
- MIS positions are squared off by Zerodha, or you may close one by hand. Then cancel leftover exits.
- For CNC positions, consider a two-leg GTT (**Orders & GTT > New GTT pair**), which runs on
  Kite's servers.
- Start with quantity 1 and watch it in Kite.

## Project layout

```text
kite_cli.py                 settings, code-input order, start
kite_cli_trader/
  app.py                start-up and options
  toolbox.py            menus
  orders.py             bracket order flow
  paper.py              paper account
  kite.py               the only module that runs `kite`
  sheets.py             CSV, Excel and Google Sheets plans
  alerts.py             bulk alerts
  dashboard.py          funds, holdings, positions, orders
  charges.py            brokerage and taxes
  selector.py, ui.py    menus, tables, colours
  logs.py               optional log file
Input/Orders/           trade plan files
```

## License

MIT

## Tests

```sh
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

The tests use a fake `kite`, so they need no login and send no orders. The Excel test is skipped
if `openpyxl` is not installed. Google Sheets, the real `kite` program and the look of the menus
on your screen are not covered.

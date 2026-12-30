# kite-cli-trader

Manual orders, paper trading, a dashboard, price alerts and menus for Zerodha Kite,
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

## How to use (first day)

1. `kite auth login`, then `kite doctor`.
2. `pip install -r requirements.txt`
3. `python kite_cli.py --paper` (nothing is sent to Kite).
4. **Market Data > Last price**, to check the connection.
5. Edit `Input/Orders/Trade Plans.csv` with today's prices, then **Manual Order > Place order**.
6. Watch it in **Portfolio & Funds > Dashboard**.
7. Run without `--paper` only when you want real orders. Start with quantity 1.

Move with the arrow keys and Enter; Esc goes back. `Ctrl+C` stops a watch or stream.

### Option chain, live ticks and alerts

| Menu | You can choose |
|---|---|
| Market Data > Option chain | underlying, expiry, 0-25 strikes; show once, watch every 5 s, save or record JSON |
| Market Data > Live ticks | many instruments or tokens; `ltp`/`quote`/`full`; tick limit; timeout; table, JSON or file |
| Price Alerts | list by status; modify any field; tick several to enable, disable or delete |

Saved data goes to `Output/Market/`. The same things as plain commands:

```sh
kite options chain NIFTY --strikes 5 --watch
kite stream ticks NSE:INFY "NSE:NIFTY 50" --mode full --limit 0 --timeout-seconds 60
kite alerts modify UUID --value 1600          # preview; add --confirm to send
```

### Shell completions

`kite completions <shell>` prints a script on the screen. Your shell loads it so that Tab
finishes `kite` commands and options. It changes nothing by itself and needs no login.
It completes `kite` only, not this program. Regenerate it after `kite upgrade`.

Use **Account & Setup > Shell completions**, or:

| Shell | Set up |
|---|---|
| PowerShell | `kite completions powershell >> $PROFILE` |
| bash | `echo 'source <(kite completions bash)' >> ~/.bashrc` |
| zsh | `kite completions zsh > ~/.zfunc/_kite` (add `~/.zfunc` to `fpath` before `compinit`) |
| fish | `kite completions fish > ~/.config/fish/completions/kite.fish` |
| elvish | add `eval (kite completions elvish \| slurp)` to `rc.elv` |

For zsh, create the folder first (`mkdir -p ~/.zfunc`). For PowerShell, create the profile first if it is
missing (`New-Item -Force $PROFILE`) and run that line only once.

## Auto Trader

`python kite_cli.py --paper` > **Auto Trader**. Pick CSV/Excel files (several at once, from
`Input/Orders/`) or Google Sheet tabs, tick the plans, then choose one trade at a time or up to 3 together.
Live mode asks you to type `START` once; after that entries need no approval.

- Every 5 s: if LTP is within 0.20% of `entry_price` (and between stop and target), a LIMIT entry is placed.
  Rows higher in the list go first. A price that jumps across this band between two checks is missed.
- After the fill: stop-loss, then target; when one fills the other is cancelled.
- At most 3 filled trades a day. After the first win (net of charges when `CHARGES` is on) no new entry
  is placed and waiting entries are cancelled. Trades already open run to their exit, so with 3 together
  you can finish with more than one result.
- An unfilled entry is cancelled if LTP moves 1% away, reaches the target, or after 10 minutes.
- No new entry after 15:00. MIS trades are closed at 15:12.
- Counts are saved in `Output/Auto/`, so a restart does not reset them.
- Change these with `auto_settings.json`, e.g. `{"near_percent": 0.1, "max_trades": 2}`.

The program must stay running: nothing is watched or cancelled while it is stopped or the computer sleeps.

**Kill switch:** press `K` on the home menu or while Auto Trader runs, or start with `--kill`.
Click rows and buttons, or type `ALL`, `O`, `P` or `1,3`. Using it stops new auto trades for the day.

## Restart: stop-loss and target are checked

Every start (live or `--paper`) compares unfinished Auto Trader and Manual Order trades with the
order book, places what is missing (after you approve), shows the status and asks what next:
**Track orders** (live screen, `Q` returns to the menu) or **Main menu**. You can start tracking later
with **Track open trades** in the menu.

| Found at start | What happens |
|---|---|
| Stop-loss and target waiting | Kept, nothing new is placed |
| One or both missing | Waiting orders for it are reused, otherwise placed again |
| Price already past the stop-loss | Position is closed at market |
| Position already closed | Nothing is placed |
| Entry still waiting | Waited for, then protected (Auto Trader entries keep their cancel rules) |
| Earlier day's CNC / NRML trade still open | Placed again (day orders expire overnight) |
| Open position the program does not know, with no stop-loss | Shows SL / target from your trade files, `order_data` or saved trades and asks you to approve (`E` = type new, `N` = leave it) |

- It asks for approval before placing missing orders, in live and `--paper`.
- A stop-loss you cancelled yourself is placed again on the next start, if the position is still open.
- With the market closed, missing orders go in when it opens, only if the program is still running.
- CNC sold from holdings needs authorisation (**Authorise holdings**), or the order is refused.
- Trades are saved in `Output/Auto/` and `Output/Bracket/`. Do not delete these files during a trade.

## Menu

| Group | Menu | What is in it |
|---|---|---|
| Start | Account & Setup | Login, logout, profile, health check, upgrade, config, help |
| Trade | Manual Order | Place order, Track entry order, Track SL / target |
| Trade | Orders & GTT | Order book and filter, single order, modify / cancel, history, trades, GTT list, create, modify, delete |
| Monitor | Portfolio & Funds | Dashboard, summary, holdings, MTF, positions, margins and calculator, auctions, authorise, convert |
| Monitor | Market Data | Price, OHLC, depth, search, candles, option chain, live ticks, instruments and cache |
| Monitor | Watchlists | List, open, create, bulk create, rename, add, remove, delete |
| Monitor | Price Alerts | Manage, list by status, act on several, create, compare, bulk create, export, bulk delete, re-enable |
| More | Mutual Funds | Holdings, SIPs, orders, one order, fund list, search |
| More | Terminal UI | `kite tui` |
| More | Run a command | Any `kite` command |

**Keys:** Up/Down or Tab move, Right or Enter opens, Left or Esc goes back, or click a row.
Number keys jump to a row; press Enter to open it. `0` is Back / Exit. Y/N questions are typed.

Changes show a preview or ask first, except **Bulk create** for alerts. In paper mode nothing is sent to Kite, except login and
logout, and whatever you do inside the terminal UI, which is **always live**.

## Manual orders

1. Choose **Manual Order > Place order**, then the input: code, CSV/Excel or Google Sheets.
2. Check the order summary (margin, profit, loss, risk:reward, charges) and answer Y.
3. The program waits for the entry to fill, places the stop-loss, then the target.
4. When one exit fills, it cancels the other.

A new order is refused if you already have an open position in that symbol.
A new order is also refused while an order for that symbol is waiting.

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

- `python kite_cli.py`: the `order_data` block in that file.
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

## Watchlists in bulk

Choose **Watchlists > Bulk create**, then a CSV file or typed symbols. Edit
`Input/Watchlist/1. Add_bulk_watchlist.csv`, one instrument per row:

```csv
watchlist,group,symbol,exchange
Stocks,Banks,HDFCBANK,NSE
Stocks,IT,INFY,NSE
```

A blank `exchange` means NSE. Missing lists are created, instruments already on a list are
skipped, and Kite's own lists are not touched. You see a preview and are asked once. Paper mode
only previews. Rows not done are saved in `Output/Watchlist/2. watchlist_errors.csv`.

**Groups:** first create the watchlist and its groups on Kite Web, since `kite` cannot create
groups. A blank `group` means the first group. Filling a named group goes through
`kite request` and is experimental: each add is read back, and group adds stop if one does not
land where expected. Try one stock first.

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
- Nothing fills outside 09:15-15:30 IST on weekdays. Listed exchange holidays are skipped.
- There is no AMO. An order placed while the market is closed waits for the next open.
- MIS is squared off at 15:25 (NSE) or 15:26 (NFO). Unfilled orders expire with the session.
- No slippage, depth or partial fills, so live results will differ.
- Funds and holdings are your real ones. GTT and alert changes only show a preview.
- The paper account is `Output/Paper/Paper Orders.json`. Delete it to start again.

## Settings in `kite_cli.py`

| Setting | Default | Effect |
|---|---|---|
| `PRESS_ENTER` | `False` | `True` waits for Enter after a result |
| `enable_logging` | `False` | `True` writes `logs/kite_cli_trader.log` |
| `CHARGES` | `True` | Show Kite's estimated charges and net P&L |
| `MOUSE` | `True` | `False` leaves the mouse for scrolling and selecting text |

These apply to `kite_cli.py`. The `kite-cli-trader` command uses `CHARGES` and `MOUSE` on,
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
  limits.py             Auto Trader loss limits
  instruments.py        tick and lot size checks
  notify.py             Telegram phone alerts
  holidays.py           NSE holidays
  commands.py           option chain, ticks, completions, alerts, GTT modify
  prompts.py            menu questions and confirmations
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

## Safety checks

**Quantity check:** every 30 s, Manual Order monitoring and Auto Trader compare the stop-loss and target quantity with the open position and modify them if they differ (up or down). A mismatch is confirmed 5 s later before anything changes. Increases are skipped if the symbol has other exit orders. CNC follows the trade's own quantity.

**Duplicate protection:** waiting orders and open positions are listed at start-up. A Manual Order entry is not placed while the symbol has a waiting order, and asks again if the same order already filled today.

**SL limit gap (Manual Order monitoring):** if a triggered SL limit order is not filling and the price is 1% past the limit, both exits are cancelled and the position is closed at market. Change `GAP_EXIT_PERCENT` in `orders.py`.

**Closed by hand?** While Manual Order monitoring or Auto Trader runs, MIS and NRML positions
are checked. If you close one yourself, both exits are cancelled; if you close part, they are
reduced. It takes two checks in a row. CNC Manual Order exits are **not** covered, and nothing is
watched while the program is stopped. The entry order stays `COMPLETE` when you exit, so the
position is checked, not the entry order ID.

**Loss limits** (home menu, under Auto Trade), each on or off, all off at first:

| Limit | In ₹ | Or as % of | What it does |
|---|---|---|---|
| Per trade | yes | trade amount (entry x quantity) | Skips a plan whose stop-loss risks more |
| Daily, weekly (from Monday), monthly | yes | capital | Stops new entries |

For **Manual Order**, a trade over a limit shows a warning and is placed only if you choose
**Place anyway**. Their results count towards the day, week and month limits. **New single order**
warns only once a limit is already reached.

Capital is the day's starting margin (read once a day from your account, also in paper mode) or a
fixed amount you enter. Week and month % limits use the same figure as that day.
No new auto entry is placed once a limit is reached, or if the stop-loss risk of open
trades plus the new one exceeds what is left. Open trades are not closed. Finished Auto
Trader and Manual Order trades count, after charges when `CHARGES` is on. The kill switch,
single orders, manual closes and trades marked `manual` are **not** counted: use **Add a P&L amount by hand**.
Gaps and slippage can lose more than the limit. Restart Auto Trader after a change.

**Tick and lot size** are checked before bracket, single and auto orders. If Kite cannot supply
them, you see a warning and Kite's own checks apply.

**Phone alerts:** make a bot with `@BotFather`, send it a message, and save
`credentials/telegram.json` as `{"bot_token": "...", "chat_id": "..."}` (keep it private). Lines
with `!!!` or `⛔` are sent to Telegram. Test with **Account & Setup > Test phone alert**.
Nothing is sent if the program or computer is off.

**Holidays:** `kite` has no holiday command. 2026-12-25 and NSE's 2027 list are built in. Add
changes or later years to `holidays.txt`, one `YYYY-MM-DD` per line.

## Modify while waiting, and the kill switch

Keep the window open. No Enter is needed for `M` or `K`.

| When | Press `M` to |
|---|---|
| Entry not filled | change price, change to MARKET, change quantity, change planned target / stop-loss, cancel entry |
| Stop-loss / target not hit | change the stop-loss trigger (and limit) or the target price |

Press `K` (or choose **Kill switch** on the home menu):

| Type | Effect |
|---|---|
| `ALL` | cancel every waiting order and close every position |
| `O` | cancel waiting orders only |
| `P` | close all positions, cancelling their waiting orders first |
| `1,3` | only those rows |

- Orders are cancelled and confirmed before positions are closed. If a cancel is not confirmed, that position is left open: run the kill switch again.
- Positions are closed with MARKET orders. Holdings from earlier days are not sold.
- GTT triggers are deleted only if you answer `Y` to the separate question (live only).
- Screen updates pause while a menu is open. Orders at the exchange stay live, but the other exit is not cancelled until you return.

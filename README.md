# kite-cli-trader

Bracket-style orders, an Auto Trader, paper trading, loss limits, a kill switch, a dashboard and
price alerts for Zerodha Kite, built on the official [kite CLI](https://github.com/zerodha/kite-cli).

**Unofficial. Not made or endorsed by Zerodha. Real orders can lose real money.**

No `kiteconnect`, API secret or `credentials/config.json` is needed. Written against kite 0.3.0.

> ⚠️ **With no option the program is LIVE.** Start with `--paper`.

**Contents:** [Live or paper](#live-or-paper) · [Setup](#setup) · [First day](#first-day) ·
[Menu](#menu) · [Manual orders](#manual-orders) · [Auto Trader](#auto-trader) ·
[Safety features](#safety-features) · [Restart](#restart) · [Paper trading](#paper-trading) ·
[Market data, watchlists, alerts](#market-data-watchlists-and-alerts) · [Settings and files](#settings-and-files) ·
[Before trading live](#before-trading-live) · [Development](#development)

## Live or paper

| Command (from source) | Mode | Selection bar and box border |
|---|---|---|
| `python kite_cli.py` | 🔴 **LIVE: orders are real** | Red |
| `python kite_cli.py --paper` | 🧪 Paper: real prices, simulated orders | Green |
| `python kite_cli.py --kill` | Opens the kill switch first (add `--paper` for the paper account) | As above |

A mistyped option stops the program with an error, so a typo never falls through to live.

## Setup

You need **Python 3.12 or newer**, the **`kite` program** and a Zerodha account.

**1. Install `kite`**

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/zerodha/kite-cli/main/scripts/install.ps1 | iex
```

```sh
# Linux / macOS
curl -fsSL https://raw.githubusercontent.com/zerodha/kite-cli/main/scripts/install.sh | sh
```

**2. Log in and check**

```sh
kite auth login
kite doctor
```

Sessions expire daily around 06:00 IST. Paper mode reads your account (margins, holdings), so it
needs a login too. If `kite` is not on your PATH, set `KITE_BIN` to its full path.

**3a. Run from source**

```sh
pip install -r requirements.txt
python kite_cli.py --paper
```

`requirements.txt` also installs the Google Sheets and Excel libraries.

**3b. Or install from PyPI**

```sh
pip install -U kite-cli-trader
pip install -U "kite-cli-trader[sheets,excel]"   # for Google Sheets and Excel
```

Then either run the command:

```sh
kite-cli-trader --paper      # paper
kite-cli-trader              # LIVE
```

or save this as `kite_cli.py` in your trading folder, which lets you change settings:

```python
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

All files (trade plans, credentials, logs, saved trades, the paper account) are read from and
written to **the folder you run the program from**. The PyPI package does not create the `Input/`
folder; make it yourself when you use file input.

**Updating a source copy:** replace the old `kite_cli_trader/` folder, do not copy over it. Your
`Input/`, `Output/`, `credentials/` and settings files stay as they are.

**Older installs:** if your copy needed `--live` to trade, update it. Now no option means **LIVE**.

## First day

1. `kite auth login`, then `kite doctor`.
2. `python kite_cli.py --paper` (no orders are sent to Kite).
3. **Market Data > Last price**, to check the connection.
4. Put today's prices in `Input/Orders/Trade Plans.csv`, then **Manual Order > Place order**.
5. Watch it in **Portfolio & Funds > Dashboard**.
6. Set **Loss limits** before trying Auto Trader.
7. Run without `--paper` only when you want real orders. Start with quantity 1.

## Menu

| Group | Menu | What is in it |
|---|---|---|
| Start | Account & Setup | Login, logout, profile, health check, upgrade, config, shell completions, phone alert test, help |
| Trade | Auto Trader | Watch many plans and trade them by itself |
| Trade | Manual Order | Place order, Track entry order, Track SL / target |
| Trade | Orders & GTT | Order book and filter, new single order, modify / cancel, history, trades, GTT list, details, create, modify, delete |
| Trade | Track open trades | Check saved trades and open the SL / target live screen |
| Risk control | Loss limits | Per trade, day, week, month |
| Risk control | Kill switch | Cancel waiting orders, close positions |
| Monitor | Portfolio & Funds | Dashboard, summary, holdings, MTF, positions (also grouped), margins and calculator, auctions, authorise, convert |
| Monitor | Market Data | Price, OHLC, depth, search, instrument details, candles, option chain, live ticks, instruments and cache |
| Monitor | Watchlists | List, open, create, bulk create, rename, add, remove, delete |
| Monitor | Price Alerts | Manage, list by status, act on several, create, compare, bulk create, export, bulk delete, re-enable, ATO baskets |
| More | Mutual Funds | Holdings, SIPs, orders, one order, fund list, search |
| More | Terminal UI | `kite tui` |
| More | Run a command | Any `kite` command |

**Keys**

| Key | Where | Does |
|---|---|---|
| Up / Down / Tab | menus | move |
| Right / Enter, or click | menus | open |
| Left / Esc | menus | back |
| Number keys | menus | jump to a row (then Enter); `0` is Back / Exit |
| `K` | home menu, live screen, order monitoring | kill switch |
| `M` | Manual Order monitoring | modify or cancel |
| `Q` | live screen | stop watching |
| `Ctrl+C` | watch or stream | stop. It does **not** cancel orders |

Y/N questions are typed. No Enter is needed for `M`, `K` or `Q` while watching.

## Screen demo

`python demo_screens.py` shows every screen with made-up data. No login, no orders.

## Manual orders

One entry order, then a stop-loss and a target. When one exit fills, the other is cancelled.

1. **Manual Order > Place order**, then pick the input: code, CSV/Excel or Google Sheets.
2. Check the summary (margin, profit, loss, risk:reward, charges) and answer Y.
3. The program waits for the fill, places the stop-loss, then the target.

In a terminal, the wait and the monitoring use the same live board as Auto Trader: M = modify,
K = kill switch, Ctrl+C = stop watching.

A new order is refused if that symbol already has an open position or a waiting order. If the same
order already filled today, you are asked again. In live mode it is also refused when the margin is
not enough.

`Ctrl+C` stops waiting or monitoring. Resume with **Track entry order** or **Track SL / target**.

If the market is closed in live mode you are offered an AMO, which places the **entry only**. After
it fills, start the program again (or use **Track entry order**) to add the exits.

### Modify while waiting

| When | `M` lets you change |
|---|---|
| Entry not filled | price, switch to MARKET, quantity, planned target / stop-loss, or cancel the entry |
| Exits waiting | stop-loss trigger (and limit) or target price |

### Order fields

| Field | Values |
|---|---|
| `segment` | `NSE` or `NFO` |
| `product_type` | `MIS`, `CNC` or `NRML` |
| `side` | `BUY` or `SELL` |
| `entry_order_type` | `LIMIT` or `MARKET` |
| `sl_type` | `SL` or `SL-M` |
| `symbol` | e.g. `IDEA`, or an NFO contract |
| `quantity` | whole number; a multiple of the lot size for F&O |
| `entry_price` | used for `LIMIT` |
| `target_price`, `stop_loss_trigger` | required |
| `stop_loss_limit` | required for `SL` only |

For a BUY: stop-loss < entry < target. For a SELL: target < entry < stop-loss.
Tick size and lot size are checked before the order is sent. If Kite cannot supply them, you see a
warning and Kite's own checks apply.

### Where the order comes from

**Code input.** `python kite_cli.py` uses its `order_data` block. The `kite-cli-trader` command
reads `order.json`:

```json
{"segment": "NSE", "product_type": "MIS", "side": "BUY", "entry_order_type": "LIMIT",
 "sl_type": "SL-M", "symbol": "IDEA", "quantity": 1, "entry_price": 10.40,
 "target_price": 11.00, "stop_loss_trigger": 10.22, "stop_loss_limit": 10.20}
```

**CSV or Excel.** `Input/Orders/Trade Plans.csv` or `.xlsx`, one trade per row, with the columns
above. If both exist, you are asked which. Excel uses the `Trade Plans` tab, or the first tab.
`required_amount` (Kite's margin) and `risk_reward` (before charges) are **written back into the
file**. Close it in Excel first. A workbook with formulas is not changed; saving any other workbook
may drop its charts or images.

**Google Sheets.**

1. Put a Google service account key at `credentials/credentials.json`.
2. Name the spreadsheet `PyTrade`, with a tab `Trade Plans` using the same columns.
3. Share it with the service account's email address.

## Auto Trader

Home menu > **Auto Trader**. Pick CSV/Excel files from `Input/Orders/` (several at once) or Google
Sheet tabs, tick the plans, then choose one trade at a time or up to 3 together. Rows higher in the
list have priority. In live mode you type `START` once; **after that, entries need no approval**.

**Entry**

- Entries are always **LIMIT** orders at `entry_price`. `entry_order_type` is ignored.
- Every 5 s: if LTP is within 0.20% of `entry_price` (and between stop and target), the entry is
  placed. A price that jumps across this band between two checks is missed.
- An unfilled entry is cancelled if LTP moves 1% away or reaches the target (the plan is watched
  again), or after 10 minutes (the plan is finished for the day).
- A partly filled entry has the rest cancelled, and the filled part is protected.
- A symbol that already has a position or a waiting order is skipped.

**Exit**

- After the fill: stop-loss, then target. When one fills, the other is cancelled.
- If the stop-loss is refused or rejected, the position is closed at market and new entries stop.
- If the target is refused, the program watches the target itself and closes at market.
- If an `SL` order has triggered and the price is past its limit, the trade is closed at market.
- MIS trades are closed at 15:12.

**Daily rules**

- At most 3 filled trades a day.
- After the first win (net of charges when `CHARGES` is on), no new entry is placed and waiting
  entries are cancelled. Trades already open run to their exit, so with 3 together you can finish
  with more than one result.
- No new entry before 09:15, after 15:00, or on a weekend or listed holiday.
- Counts are saved in `Output/Auto/`, so a restart does not reset them.
- If trading was halted today, type `RESUME` at start to allow new entries again.

Only one Auto Trader can run per folder for each mode (live or paper). The program must stay running: nothing is placed or
closed while it is stopped or the computer sleeps.

### `config.yaml`

All trading rules, one per line with a comment. Edit, save and restart. A misspelled name or wrong value stops the start. The **Loss limits** menu writes to the same file. Run the program from the folder that holds it.

### Kill switch

Press `K`, choose **Kill switch** on the home menu, or start with `--kill`. Click rows and buttons,
or type:

| Type | Effect |
|---|---|
| `ALL` | cancel every waiting order and close every position |
| `O` | cancel waiting orders only |
| `P` | close all positions, cancelling their waiting orders first |
| `1,3` | only those rows |

- It covers your whole account, including orders and positions this program did not create.
- Orders are cancelled and confirmed before positions are closed. If a cancel is not confirmed,
  that position is left open: run the kill switch again.
- Positions are closed with MARKET orders. Holdings from earlier days are not sold.
- GTT triggers are deleted only if you answer `Y` to the separate question (live only).
- Using it stops new Auto Trader entries for the day.

### Loss limits

Each limit is on or off; all are off at first.

| Limit | In ₹ | Or as % of | What it does |
|---|---|---|---|
| Per trade | yes | trade amount (entry x quantity) | skips a plan whose stop-loss risks more |
| Daily, weekly (from Monday), monthly | yes | capital | stops new entries |

- **Capital** is the day's starting margin (read once a day from your account, also in paper mode)
  or a fixed amount you enter. Week and month % limits use the same figure.
- No new auto entry is placed once a limit is reached, or if the stop-loss risk of open trades plus
  the new one exceeds what is left. Open trades are not closed.
- **Manual Order** shows a warning and places the trade only if you choose **Place anyway**.
  **New single order** warns only once a limit is already reached.
- Finished Auto Trader and Manual Order trades count, after charges when `CHARGES` is on. The kill
  switch adds the saved trades it closes. Single orders, manual closes and trades marked `manual`
  are **not** counted: use **Add a P&L amount by hand**.
- Gaps and slippage can lose more than the limit. Restart Auto Trader after a change.

### Watching your exits

| Check | What happens |
|---|---|
| Quantity | Every 30 s, Manual Order monitoring and Auto Trader make the exit quantity match the open position. A mismatch is confirmed 5 s later first. Increases are skipped if the symbol has other exit orders. CNC follows the trade's own quantity. |
| Closed by hand | For MIS and NRML: if you close a position yourself, both exits are cancelled; if you close part, they are reduced. It takes two checks in a row. CNC Manual Order exits are **not** covered. |
| SL not filling (Manual Order) | If a triggered `SL` order is not filling and price is 1% past the limit, both exits are cancelled and the position is closed at market (`GAP_EXIT_PERCENT` in `trading/orders/basics.py`). |
| Background | While you are in the menus, when one exit of a saved trade fills, a cancel is sent for the other. It only cancels; it never places missing orders. |

### Phone alerts (Telegram)

Make a bot with `@BotFather`, send it a message, and save `credentials/telegram.json`:

```json
{"bot_token": "...", "chat_id": "..."}
```

Or set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Lines with `!!!` or `⛔` are sent. Test with
**Account & Setup > Test phone alert**. Nothing is sent if the program or computer is off.

## Restart

Every start (live or `--paper`) compares unfinished Auto Trader and Manual Order trades with the
order book, places what is missing (after you approve), shows the status and asks what next:
**Track orders** or **Main menu**.

| Found at start | What happens |
|---|---|
| Stop-loss and target waiting | Kept, nothing new is placed |
| One or both missing | Waiting orders for it are reused, otherwise placed again |
| Price already past the stop-loss | Position is closed at market |
| Position already closed | Nothing is placed |
| Entry still waiting | Waited for, then protected (Auto Trader entries keep their cancel rules) |
| Earlier day's CNC / NRML trade still open | Placed again (day orders expire overnight) |
| Open position with no stop-loss that the program does not know | Shows SL / target from your trade files, `order_data` or saved trades and asks you to approve (`E` = type new, `N` = leave it) |

- A stop-loss you cancelled yourself is placed again on the next start, if the position is open.
- With the market closed, missing orders go in when it opens, only if the program is still running.
- CNC sold from holdings needs authorisation (**Authorise holdings**), or the order is refused.
- Trades are saved in `Output/Auto/` and `Output/Bracket/`. Do not delete them during a trade.

## Paper trading

Orders go to a local paper account that fills them from real last prices. The same bracket code
runs as live, including order book, modify, cancel, trades, positions and the Dashboard.

- Orders are checked only while the program is reading them. Keep the window open.
- Nothing fills outside 09:15-15:30 IST on weekdays. Listed holidays are skipped.
- There is no AMO. An order placed while the market is closed waits for the next open.
- MIS is squared off at 15:25 (NSE) or 15:26 (NFO). Unfilled orders expire with the session.
- No slippage, depth or partial fills, so live results will differ.
- Funds and holdings are your real ones. GTT and alert changes only show a preview.
- The paper account is `Output/Paper/Paper Orders.json`. It keeps orders from **all days**, so
  "today's orders" also lists older ones. Delete the file to start again.

**What is still real in paper mode:** login, logout, `kite` upgrade, the instrument cache and
anything you do in the terminal UI (which can place **real orders**).

**Watchlists and simple price alerts** also change your real account in paper mode, after a Y/N.
Every other `--confirm` command (orders, GTT, position convert, alert-to-order) is blocked.

In live mode, changes show a preview or ask first.

**Bulk create** (watchlists and alerts): pick a CSV from `Input/Watchlist` or `Input/Alert` (or
type a path), check the rows shown, then confirm. A watchlist file is used as written (name or
ID; a `watch_id` column wins over the name). After an upload, the list, group and `watch_id` used are written into the CSV. You are asked only for what is missing: a blank watchlist, or a list or group that is not
on Kite.

## Market data, watchlists and alerts

| Menu | You can choose |
|---|---|
| Market Data > Option chain | underlying, expiry, 0-25 strikes; show once, watch every 5 s, save or record JSON |
| Market Data > Live ticks | names or tokens; `ltp` / `quote` / `full`; tick limit; timeout; table, JSON or file |
| Price Alerts | list by status; modify any field; tick several to enable, disable or delete |

Saved market data goes to `Output/Market/`. The same things as plain commands:

```sh
kite options chain NIFTY --strikes 5 --watch
kite stream ticks NSE:INFY "NSE:NIFTY 50" --mode full --limit 0 --timeout-seconds 60
kite alerts modify UUID --value 1600          # preview; add --confirm to send
```

### Watchlists in bulk

**Watchlists > Bulk create**, then a CSV file or typed symbols. The CSV is
`Input/Watchlist/1. Add_bulk_watchlist.csv`:

```csv
watchlist,group,symbol,exchange
Stocks,Banks,HDFCBANK,NSE
Stocks,IT,INFY,NSE
```

A blank `exchange` means NSE. Missing lists are created, instruments already on a list are skipped,
and Kite's own lists are not touched. You see a preview and are asked once, in paper
mode too. Rows not done are saved in `Output/Watchlist/2. watchlist_errors.csv`.

**Groups:** create the watchlist and its groups on Kite Web first, since `kite` cannot create
groups. A blank `group` means the first group. Filling a named group goes through `kite request`
and is experimental: each add is read back, and group adds stop if one does not land where
expected. Try one stock first.

### Price alerts in bulk

Create `Input/Alert/1. Add_bulk_alerts.csv` (not included):

```csv
name,symbol,exchange,operator,price,tags
IDEA breakout,IDEA,NSE,>=,11.00,
```

`operator` is one of `>=`, `<=`, `>`, `<`, `==`. `exchange` is **required** here. `name` and `tags`
are optional; separate several tags with commas inside quotes. An active alert with the same
symbol, exchange, operator and price is skipped. In live mode the rows are **sent without asking**.

Failed rows go to `Output/Alert/2. alerts_errors.csv`. **Export active** writes
`Output/Alert/3. Active Alerts.csv`.

### Shell completions

These complete `kite` commands (not this program). Use **Account & Setup > Shell completions**, or:

| Shell | Set up |
|---|---|
| PowerShell | `kite completions powershell >> $PROFILE` |
| bash | `echo 'source <(kite completions bash)' >> ~/.bashrc` |
| zsh | `kite completions zsh > ~/.zfunc/_kite` (add `~/.zfunc` to `fpath` before `compinit`) |
| fish | `kite completions fish > ~/.config/fish/completions/kite.fish` |
| elvish | add `eval (kite completions elvish \| slurp)` to `rc.elv` |

Run these once, and again after `kite upgrade` if you saved the script to a file. For zsh, run
`mkdir -p ~/.zfunc` first. For PowerShell, create a missing profile with `New-Item -Force $PROFILE`.

## Settings and files

### Settings in `kite_cli.py`

| Setting | Default | `kite-cli-trader` command uses |
|---|---|---|
| `PRESS_ENTER` | `False` | off |
| `enable_logging` | `False` | off |
| `CHARGES` | `True` | on |
| `MOUSE` | `True` | on |

Charges are Kite's estimate, with two Zerodha rules added:

- A CNC buy and sell of the same stock on the same day is charged as intraday.
- A CNC sale from your demat account adds the DP charge (₹15.34 per stock per day, `DP_CHARGE` in `market/charges.py`).

Kite's order window shows one order only and no DP charge, so it differs from the whole-trade figure.

### Files

| Path | What it is |
|---|---|
| `Input/Orders/` | trade plan files |
| `Input/Watchlist/`, `Input/Alert/` | bulk input CSVs |
| `Output/Auto/` | Auto Trader trades, P&L for loss limits, day's capital |
| `Output/Bracket/` | Manual Order trades, for restart |
| `Output/Paper/` | paper account |
| `Output/Market/`, `Output/Completions/` | saved market data and completion scripts |
| `config.yaml` | Auto Trader and loss limit settings |
| `order.json` | code input for the `kite-cli-trader` command |
| `holidays.txt` | extra holidays, one `YYYY-MM-DD` per line |
| `credentials/` | Google key and Telegram token |
| `logs/kite_cli_trader.log` | only when logging is on |

**Holidays:** `kite` has no holiday command. 2026-12-25 and NSE's 2027 weekday holidays are built
in. Add changes or later years to `holidays.txt`. Muhurat sessions are treated as closed.

**Keep private.** `credentials/`, `logs/` and `Output/` can hold keys or account figures. If you use
Git, the included `.gitignore` already leaves out:

```gitignore
credentials/
logs/
Output/
order.json
```

## Before trading live

- This is **not** an exchange bracket order. Stop-loss and target are two separate orders, linked
  only while this program runs. If it stops, both stay live and both can fill.
- A second exit order may need extra margin and be rejected. Watch for the `!!!` warnings.
- If an order is reported as not confirmed, check `kite orders list` before placing it again.
- MIS positions are squared off by Zerodha, or you may close one by hand. Then cancel leftover exits.
- For CNC positions, consider a two-leg GTT (**Orders & GTT > New GTT pair**), which runs on
  Kite's servers.
- Screen updates pause while a menu is open over monitoring. Orders stay live at the exchange, but
  the other exit is not cancelled until you return.
- Zerodha allows one active Kite CLI session per account.
- Start with quantity 1 and watch it in Kite.

## Development

### How it fits together

```text
ui/menus ─┬─ manual orders (trading/orders) ─┐
          ├─ Auto Trader (trading/auto) ─────┼─> core/kite.py ─┬─ live:  `kite` subprocess
          ├─ restart guard (trading/recover) ┤                 └─ paper: core/paper.py
          └─ kill switch (safety/killswitch) ┘
```

`core/kite.py` is the only module that runs `kite`. It never retries a write, and in paper mode it
allows `--confirm` only for approved watchlist and simple price alert changes.

### Project layout

```text
kite_cli.py                 settings, code-input order, start
kite_cli_trader/
  app.py                    start-up and options
  core/
    kite.py                 runs `kite`
    paper.py                paper account
    logs.py                 optional log file
  trading/
    orders/                 manual orders
      basics.py             constants, market hours, price checks, order look-ups
      summary.py            order summary before you approve
      bracket.py            place entry, wait for the fill, place exits
      editing.py            change waiting orders (M key)
      monitoring.py         watch the exits, gap exit, quantity checks
    auto/                   Auto Trader
      setup.py              pick files and plans, start
      planfile.py           read plan rows
      store.py              settings, saved day, single-instance lock
      trader.py             entries and the main cycle
      restore.py            match saved trades to the order book
      closing.py            protect, watch, close, record
    recover.py              restart checks, saved Manual Order trades
    background.py           cancels the other exit while you are in menus
  safety/
    killswitch.py           cancel and close
    limits.py               loss limits
    notify.py               Telegram alerts
  market/
    instruments.py          tick and lot size checks
    holidays.py             NSE holidays
    charges.py              brokerage and taxes
  features/
    sheets.py               CSV, Excel and Google Sheets plans
    alerts.py               bulk alerts
    watchlists.py           bulk watchlists
    commands.py             option chain, ticks, completions, single orders, GTT modify
    dashboard.py            funds, holdings, positions, orders
  ui/
    menus.py                all menus
    live.py                 Auto Trader / tracking screen
    manual.py               the same screen for one manual trade
    common.py               tables, colours, menu helpers
    selector.py, panel.py   clickable menus and checklists
    prompts.py, keys.py     questions, single key presses
tests/
  app/  safety/  trading/   tests with a fake `kite`
Input/                      sample trade plans and watchlist
```

**Where to change things:** menu entries in `ui/menus.py`; start a new `kite` feature in
`features/`; anything that places orders belongs in `trading/` or `safety/`.

### Tests

```sh
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest                              # everything
python -m pytest tests/safety                 # one group
```

The tests use a fake `kite`, so they need no login and send no orders. The Excel test is skipped if
`openpyxl` is not installed. Google Sheets, the real `kite` program and the look of the menus on
your screen are not covered.

## License

MIT

## Circuit limit and freeze quantity guard

Before sending, the program reads the circuit limits, market depth and freeze quantity
from Kite (`kite_cli_trader/safety/circuit.py`). A failed check prints **ORDER NOT SENT**
with the reason.

- New entries: entry, target, stop-loss and last price must be at least 0.5%
  (`SAFE_ZONE_PERCENT`) inside both circuits, the stock must have buyers and sellers,
  and the quantity must not exceed the freeze quantity. If any of this cannot be read,
  nothing is sent.
- Stop-loss and target of a filled position: held back only if outside the real circuits.
- Cancels and market closes (kill switch, square-off) are never blocked.
- Not covered: `kite tui`, baskets, and alert-to-order (ATO) alerts.

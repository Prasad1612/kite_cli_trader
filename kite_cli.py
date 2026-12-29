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

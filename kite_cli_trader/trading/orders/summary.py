"""The order summary shown before you approve a trade."""
from . import basics


def print_summary(exchange, product, side, symbol, quantity, price, kind,
                  target, sl_type, trigger, limit, required, available, costs=None):
    profit = abs(target - price) * quantity
    loss = abs(price - trigger) * quantity
    percent = lambda amount: amount / required * 100 if required else 0
    side_colour = basics.GREEN if side == "BUY" else basics.RED
    print("\n📋 Order Summary:")
    print("━" * 18 + "\n")
    print(f"💰 Available: ₹{available:.2f} | Required: ₹{required:.2f}")
    print(f"\n🏢 Exchange : {exchange} | MIS/CNC: {product} | B/S: {side_colour}{side}{basics.RESET}")
    print(f"\n🪙  Symbol : {symbol} | Qty: {quantity}")
    print(f"📈 Entry  : ₹{price} ({kind})")
    print(f"🎯 Target : ₹{target}")
    print(f"🛑 SL Type: {sl_type} | Trigger: ₹{trigger}"
          + (f" | Limit: ₹{limit}" if sl_type == "SL" else ""))
    print(f"\n💰 Capital Used  : ₹{required:.2f}")
    print(f"📈 Target Profit : {basics.GREEN} ₹{profit:.2f} ({percent(profit):.2f}%) {basics.RESET}")
    print(f"📉 Max Loss      : {basics.RED} ₹{loss:.2f} ({percent(loss):.2f}%) {basics.RESET}")
    print(f"\n⚖️  Risk:Reward   : {profit / loss:.2f} : 1")
    if costs:
        win, lose = profit - costs[0], loss + costs[1]
        print(f"\n🧮 Charges       : ₹{costs[0]:.2f} at target | ₹{costs[1]:.2f} at stop-loss")
        print(f"📈 Net Profit    : {basics.GREEN if win > 0 else basics.RED} ₹{win:.2f} ({percent(win):.2f}%) {basics.RESET}")
        print(f"📉 Net Loss      : {basics.RED} ₹{lose:.2f} ({percent(lose):.2f}%) {basics.RESET}")
        print(f"⚖️  Net R:R       : {win / lose:.2f} : 1")
        print("ℹ️  Charges are Kite's estimate. Slippage is not included.")
    else:
        print("ℹ️  Before charges and slippage.")

"""Test an exchange connection on its DEMO / TESTNET account before going live.

This script does NOT touch the bot. It only checks that your API key works and that you can
place and close a tiny order on the exchange's demo environment.

Setup:
    pip install ccxt
    # Put your DEMO API key in environment variables (never in code or config files):
    #   Windows (PowerShell):  $env:EXCHANGE_API_KEY="..." ; $env:EXCHANGE_SECRET="..."
    #   macOS / Linux:         export EXCHANGE_API_KEY="..." EXCHANGE_SECRET="..."

Usage:
    python examples/exchange_demo_test.py                      # binance demo: balance + price only
    python examples/exchange_demo_test.py --exchange bybit
    python examples/exchange_demo_test.py --order              # also buy and sell a tiny amount (demo)
    python examples/exchange_demo_test.py --futures --order    # same on USDT perpetual futures (demo)

Real-money mode exists only so you can check a LIVE key is read-only-safe; it refuses to place
orders unless you pass --live AND type the confirmation phrase.
"""
import argparse
import os
import sys

try:
    import ccxt
except ImportError:
    sys.exit("Install ccxt first:  pip install ccxt")


def connect(name, futures, live, password=None):
    key, secret = os.environ.get("EXCHANGE_API_KEY"), os.environ.get("EXCHANGE_SECRET")
    if not key or not secret:
        sys.exit("Set EXCHANGE_API_KEY and EXCHANGE_SECRET environment variables first (demo keys!).")
    opts = {"apiKey": key, "secret": secret, "enableRateLimit": True,
            "options": {"defaultType": "swap" if futures else "spot"}}
    if password:                      # some exchanges (e.g. OKX) also need an API passphrase
        opts["password"] = password
    ex = getattr(ccxt, name)(opts)
    if not live:
        try:
            ex.enable_demo_trading(True)          # e.g. Binance Demo Trading, Bybit demo
            print("Using the exchange's DEMO TRADING environment.")
        except Exception:
            ex.set_sandbox_mode(True)             # fallback: the exchange's testnet
            print("Using the exchange's TESTNET (sandbox) environment.")
    else:
        print("!!! LIVE environment - real money !!!")
    return ex


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchange", default="binance", help="ccxt exchange id, e.g. binance, bybit, okx")
    ap.add_argument("--symbol", default=None, help="default BTC/USDT (spot) or BTC/USDT:USDT (futures)")
    ap.add_argument("--futures", action="store_true", help="use USDT perpetual futures instead of spot")
    ap.add_argument("--order", action="store_true", help="place a tiny market BUY, then SELL it back")
    ap.add_argument("--live", action="store_true", help="use the LIVE environment (real money)")
    a = ap.parse_args()

    symbol = a.symbol or ("BTC/USDT:USDT" if a.futures else "BTC/USDT")
    ex = connect(a.exchange, a.futures, a.live, os.environ.get("EXCHANGE_PASSWORD"))

    ex.load_markets()
    if symbol not in ex.markets:
        sys.exit(f"{symbol} is not available on {a.exchange} ({'futures' if a.futures else 'spot'}).")
    m = ex.market(symbol)

    bal = ex.fetch_balance()
    quote = m["quote"]
    print(f"Balance: {bal.get('free', {}).get(quote, 0)} {quote} free")
    price = ex.fetch_ticker(symbol)["last"]
    print(f"{symbol} last price: {price}")

    if not a.order:
        print("Connection OK. Add --order to test a tiny buy + sell.")
        return
    if a.live:
        phrase = "I understand this uses real money"
        if input(f'Type "{phrase}" to place a REAL order: ').strip() != phrase:
            sys.exit("Cancelled.")

    # Smallest order the exchange accepts (respecting minimum amount and minimum notional value)
    min_amt = (m.get("limits", {}).get("amount", {}) or {}).get("min") or 0
    min_cost = (m.get("limits", {}).get("cost", {}) or {}).get("min") or 10
    amount = max(min_amt, (min_cost * 1.2) / price)
    amount = float(ex.amount_to_precision(symbol, amount))
    print(f"Placing market BUY {amount} {symbol} (~{amount * price:.2f} {quote}) ...")
    buy = ex.create_order(symbol, "market", "buy", amount)
    print("  order id:", buy.get("id"), "status:", buy.get("status"))

    params = {"reduceOnly": True} if a.futures else {}
    if not a.futures:   # spot fees may be taken from the coin you bought, so sell what you actually hold
        held = ex.fetch_balance().get("free", {}).get(m["base"], amount) or amount
        amount = float(ex.amount_to_precision(symbol, min(amount, held)))
    print(f"Placing market SELL {amount} {symbol} to close ...")
    sell = ex.create_order(symbol, "market", "sell", amount, None, params)
    print("  order id:", sell.get("id"), "status:", sell.get("status"))
    print("Done. Check the orders in the exchange's demo interface.")


if __name__ == "__main__":
    main()

# Going live with real money

> **Read this whole page before you connect any real money.**
> This bot is shipped as a **paper trading** bot. It does not place real orders until you (or a developer)
> add the code described in Step 6. Nothing here is financial advice.

---

## Before you start: is it ready?

Only consider real money when **all** of these are true:

- [ ] You have paper traded for **at least 3 months** (ideally through both up and down markets).
- [ ] The paper results roughly match what the backtest says to expect (including a losing month or two).
- [ ] You understand that a **drawdown of −40% to −50% is possible** and you will not panic-sell.
- [ ] The money you will use is money you can afford to lose completely.
- [ ] You have a server (VPS) to run it 24/7 — a laptop that sleeps will miss signals and stop-losses.

---

## Step 1 — Check what is allowed where you live

The default mode is **Futures (BUY & SELL)**, which needs perpetual futures / short selling.
These products are **restricted or banned for retail traders in many countries**. Spot mode (BUY only) is
available almost everywhere.

| Region | Situation (late 2026 — rules change often, verify yourself) | What to use |
|---|---|---|
| United Kingdom | Crypto derivatives are banned for retail clients by the FCA. | **Spot mode** only (`"allow_short": false`). |
| European Union | Perpetual futures are increasingly treated like CFDs, with leverage caps (2:1 on crypto) and suitability tests. | Spot mode, or futures on an EU-licensed venue. |
| United States | Offshore exchanges block US residents. Regulated perpetual-style futures are offered by CFTC-regulated venues. | Spot mode, or a CFTC-regulated futures venue. |
| Australia | Some global exchanges do not offer futures to Australian retail clients. In late 2026 OKX and Coinbase launched retail perpetual futures with knowledge/suitability checks and a 2:1 leverage cap on crypto. | Spot mode, or futures on an exchange licensed for Australian retail derivatives. |
| Everywhere else | Check your local financial regulator. | Start with Spot mode. |

**If futures are not available to you, set `"allow_short": false`** (Spot mode). The bot then only holds BUY
positions or cash. In the backtest, Spot mode with the safeguards actually had a *higher* return and a smaller
drawdown than Futures mode.

Also remember **tax**: in most countries every trade is a taxable event. Keep the trade history the bot records.

---

## Step 2 — Choose an exchange

Pick an exchange that ticks all of these boxes:

1. **Licensed / registered in your country** for the product you need (spot or futures).
2. **Official trading API** with a **demo or testnet environment** so you can test without real money.
3. **Supported by [ccxt](https://github.com/ccxt/ccxt)** — the open-source Python library that talks to 100+
   exchanges with the same code. This makes switching exchanges a one-word change.
4. **Liquid markets** for the 5 coins (BTC, ETH, SOL, XRP, BNB) against USDT or USD, with low fees.
5. Good security: 2FA, API key permissions, IP whitelisting, withdrawal address whitelist.

Commonly used exchanges with demo environments and ccxt support include **Binance, Bybit, OKX, Kraken and
Coinbase**. Which ones you can use, and whether futures are available, depends entirely on your country and on the
entity of that exchange that serves your country (for example Binance Australia or Binance.US are separate from
Binance global and offer fewer products). Note that BNB is Binance's own coin and may not be listed elsewhere —
remove it from `assets` if your exchange does not have it.

---

## Step 3 — Secure your exchange account

1. Turn on **2FA with an authenticator app** (not SMS).
2. Turn on the **withdrawal address whitelist** if the exchange offers it.
3. Set an **anti-phishing code** so you can recognise genuine emails.
4. Never share your password, 2FA codes or API secret with anyone — including "support" agents who contact you.

---

## Step 4 — Create an API key safely

In the exchange's **API Management** page create a key with:

| Permission | Setting |
|---|---|
| Read / view | ✅ On |
| Spot trading (and Futures, if you use Futures mode) | ✅ On |
| **Withdrawals / transfers** | ❌ **OFF — never enable this** |
| IP restriction | ✅ Only your VPS IP address |

With withdrawals off and the key locked to your server's IP, even a leaked key cannot move your money out.

**Store the key as environment variables on the server, never in `config.json` or in Git:**

```bash
sudo systemctl edit trading-ai
```
Add:
```
[Service]
Environment=EXCHANGE_API_KEY=your_key EXCHANGE_SECRET=your_secret
```
Then `sudo systemctl restart trading-ai`. If a key is ever exposed (screenshot, chat, public repo), delete it on the
exchange immediately and create a new one.

---

## Step 5 — Test on the exchange's demo account first

Most exchanges have a demo environment with fake balances and real market prices — for example **Binance Demo
Trading** (spot and futures), Bybit demo trading and OKX demo trading. Demo accounts use **separate API keys**:
create them inside the demo environment.

Then run the included test script:

```bash
pip install ccxt
export EXCHANGE_API_KEY="your_DEMO_key"
export EXCHANGE_SECRET="your_DEMO_secret"

python examples/exchange_demo_test.py                     # balance + price
python examples/exchange_demo_test.py --order             # tiny buy + sell on spot (demo)
python examples/exchange_demo_test.py --futures --order   # tiny buy + close on USDT perpetuals (demo)
python examples/exchange_demo_test.py --exchange bybit    # another exchange
```

If this works, your key, permissions and exchange connection are fine.

---

## Step 6 — Connect the bot to real orders

The bot is built so that **one function** decides every trade: `trade()` in `app.py`. Today it only updates the
paper account. Going live means making it send a real order and record the real result.

### What needs to be built

1. **A `broker.py` module** (using ccxt) with:
   - `connect()` — reads `EXCHANGE_API_KEY` / `EXCHANGE_SECRET` from environment variables, supports demo mode.
   - `place_order(asset, delta_units)` — maps `BTC` → `BTC/USDT` (spot) or `BTC/USDT:USDT` (perpetual), rounds the
     amount with `amount_to_precision`, respects the exchange's minimum order size, sends a market order and returns
     the **real fill price, amount and fee**.
   - `fetch_positions()` / `fetch_balance()` — what the account really holds.
2. **New settings in `config.json`**:
   - `"live": false` — master switch, **off by default**.
   - `"exchange": "binance"`, `"demo": true` — which exchange and whether to use its demo environment.
   - `"dry_run": true` — log the orders that *would* be sent without sending them.
3. **Changes in `app.py`**:
   - `trade()` calls `broker.place_order()` when `live` is on, and uses the real fill price and fee instead of the
     simulated ones. If the order fails, the paper state must **not** change.
   - Position sizing uses the **real account balance** instead of `start_usd`.
   - **Reconcile at start-up and before every daily check**: compare `state.json` with the exchange's real
     positions and fix any difference (e.g. a manual trade, a partial fill, a liquidation).
   - For futures: set **1x leverage, isolated margin** for every symbol before the first order.
   - Place an **exchange-side stop-loss order** with every new position, as a backup to the bot's own 10-second
     check (the bot cannot protect you while the server is down).
   - A dashboard badge that clearly shows **LIVE / DEMO / PAPER**.
4. **Safety rails**:
   - Maximum order value and maximum total exposure, checked before every order.
   - A kill switch: the dashboard's **Stop bot** button plus a way to close all positions.
   - The existing single-instance lock (prevents two bots sending double orders) must stay.

### Ready-made prompt for an AI coding assistant

If you use an AI coding tool (such as Claude Code), you can paste this prompt in the bot folder:

```
Add optional live trading to this paper trading bot using the ccxt library, without changing the strategy logic.
Requirements:
1. Create broker.py with connect(), place_order(asset, delta_units) and fetch_positions(). Read EXCHANGE_API_KEY,
   EXCHANGE_SECRET (and optional EXCHANGE_PASSWORD) from environment variables only. Support the exchange's demo
   environment (ccxt enable_demo_trading, falling back to set_sandbox_mode).
2. Add config keys: "live": false, "exchange": "binance", "demo": true, "dry_run": true, "max_order_usd": 500.
   Live trading must stay OFF unless live=true.
3. In app.py, make trade() send a market order through broker.place_order() when live is on. Use the real fill
   price, amount and fee. If the order fails, do not change state.json, and log the error.
4. Size positions from the real account balance when live. Map assets to spot symbols (BTC/USDT) or USDT perpetual
   symbols (BTC/USDT:USDT) depending on allow_short. For perpetuals set 1x leverage and isolated margin.
5. Reconcile state.json with the exchange's real positions at start-up and before each daily signal check.
6. Place an exchange-side stop-loss order for every new position at the configured stop_loss distance, and cancel
   it when the position closes.
7. Show a LIVE / DEMO / PAPER badge in the dashboard top bar.
8. Never log or display API secrets. Add tests that run against a mocked exchange.
Test everything in demo mode first and show me the results before enabling live mode.
```

---

## Step 7 — Go live small

1. Run the live version in **demo mode for 2–4 weeks** and compare it with the paper bot.
2. Switch to real money with a **small amount first** (for example 5–10% of what you eventually plan to use).
3. Check every day for the first weeks: are the exchange positions the same as the dashboard? Are fees as expected?
4. Only increase the amount after a full month without surprises.

---

## Final checklist

- [ ] Product (spot / futures) is legal for you and offered to you by the exchange
- [ ] 2FA on, withdrawal whitelist on
- [ ] API key: trade + read only, **no withdrawals**, locked to your server IP
- [ ] Keys stored as environment variables, not in files or Git
- [ ] Demo test script works
- [ ] Live code tested in demo mode for weeks
- [ ] `live`, `dry_run` and `max_order_usd` set deliberately
- [ ] Starting with a small amount you can afford to lose

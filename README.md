# Trading AI — Crypto Trend-Following Bot (Paper Trading)

A self-hosted crypto trading bot with a live web dashboard. It trades **BTC, ETH, SOL, XRP and BNB** using
trend-following strategies that it re-selects every month, with a stop-loss and portfolio volatility targeting.

> **It starts with $10,000 of dummy money.** Nothing touches a real exchange, no API key is needed, and no real
> money is ever at risk. Run it for a few months first and see how it behaves before you even think about real money.

![Dashboard](docs/screenshot.png)
*Dashboard screenshot (example data).*

---

## ⚠️ Disclaimer

This project is for **education and research only**. It is **not financial advice**. Backtest results do not guarantee
future returns. Crypto is extremely volatile and you can lose all the money you trade with. If you connect this bot to
real money (see [docs/LIVE_TRADING.md](docs/LIVE_TRADING.md)), you do so entirely at your own risk.

---

## Table of contents

1. [Features](#features)
2. [How the bot trades](#how-the-bot-trades)
3. [Backtest results](#backtest-results)
4. [Install from zero (Windows)](#install-from-zero-windows)
5. [Install on macOS / Linux](#install-on-macos--linux)
6. [Using the dashboard](#using-the-dashboard)
7. [Settings (config.json)](#settings-configjson)
8. [Run it 24/7 on a cloud server (VPS)](#run-it-247-on-a-cloud-server-vps)
9. [Open the dashboard on your phone](#open-the-dashboard-on-your-phone)
10. [Troubleshooting](#troubleshooting)
11. [Going live with real money](#going-live-with-real-money)
12. [Project structure](#project-structure)

---

## Features

- 📈 **Live dashboard** at `http://127.0.0.1:5000` — equity chart vs BTC buy & hold, live prices, open positions,
  trade history, activity log and a 10-year backtest.
- 🤖 **Fully automatic** — checks signals once a day, opens/closes positions on its own, checks the stop-loss every
  10 seconds.
- 🔀 **Two modes** — *Futures* (BUY and SELL / long and short, like forex) or *Spot* (BUY only). Switch with one click.
- 🛡️ **Risk controls** — 12% stop-loss per position and a 30% portfolio volatility target that shrinks positions when
  the market gets wild.
- 🗓️ **30-day report** — every 30 days the dashboard shows a full summary: return, profit/loss, drawdown, win rate,
  best/worst day and results per coin.
- 💵 **Paper money by default** — starts with $10,000 of simulated cash. Reset any time.
- 🖥️ **No console window** on Windows — everything is controlled from the browser. Optional auto-start with Windows.
- ☁️ **One-command server install** for running 24/7 on a cheap Ubuntu VPS.

---

## How the bot trades

1. **Every month**, for each coin, the bot tests 68 strategy variations (34 parameter sets from 4 trend-following families, each with and without volatility scaling) on the last
   2 years of daily data and picks the one with the best Sharpe ratio (return relative to risk). If none of them made
   money, that coin stays in cash for the month.

   | Family | Idea |
   |---|---|
   | EMA cross | Up-trend when a fast moving average is above a slow one |
   | Donchian breakout | Enter when price breaks the N-day high / low (the "Turtle Traders" system) |
   | Time-series momentum | Up-trend when price is higher than X days ago |
   | SMA regime | Up-trend when price is above its 50–200 day average |

2. **Every day at 00:00 UTC** it computes the signal for each coin and opens, adds to, reduces or closes positions.
   In Futures mode a down-trend means a **SELL** (short) position, so it can profit when prices fall.
3. **Every 10 seconds** it fetches live prices and checks the **stop-loss**: if a position is down 12% from its entry
   price it is closed immediately, and the bot will not re-enter that direction until the signal flips.
4. **Volatility targeting**: position sizes are scaled so the whole portfolio aims for ~30% annual volatility.
5. Costs are simulated: 0.10% fee + 0.05% slippage per side, plus ~10%/year funding for short positions.

There is **no fixed take-profit**: trend-following makes most of its money from a few big trends, so positions are
held until the trend reverses or the stop-loss is hit.

---

## Backtest results

Out-of-sample backtest, **Jan 2015 – Nov 2026**, equal-weight portfolio of the 5 coins. Each month the bot only used
data from *before* that month (walk-forward), exactly like it does live.

| Mode | CAGR | Sharpe | Max drawdown | Profitable months | Worst month |
|---|---|---|---|---|---|
| Spot (buy only), no safeguards | +47.9% | 1.16 | −62.2% | 41% | −26.9% |
| Futures (buy & sell), no safeguards | +26.0% | 0.70 | −80.6% | 54% | −29.7% |
| **Spot + stop-loss 12% + vol target 30%** | +38.1% | 1.34 | −41.9% | 48% | −12.3% |
| **Futures + stop-loss 12% + vol target 30%** (default) | +26.7% | 0.89 | −47.4% | 55% | −21.3% |
| Buy & hold (benchmark) | +101.6% | 1.26 | −84.5% | 58% | −37.0% |

What this tells you, honestly:

- Over this period simply **holding crypto made far more money**, but it also fell **−84%** at its worst.
  The bot gives up a lot of upside in exchange for much smaller drawdowns.
- The bot earns most of its money in strong trends (up *or* down) and tends to go sideways or lose in choppy markets.
- A **−47% drawdown is still possible**. Only trade money you can afford to see cut in half.
- Your own numbers will differ: click **Update data & backtest** to run it on the latest data.

---

## Install from zero (Windows)

You do **not** need to know how to code. Follow these steps once.

### Step 1 — Install Python

1. Go to <https://www.python.org/downloads/> and download the latest **Python 3** (3.10 or newer).
2. Run the installer. **Important:** on the first screen, tick **"Add python.exe to PATH"**, then click
   **Install Now**.
3. Check it worked: press `Win + R`, type `cmd`, press Enter, and type:
   ```
   python --version
   ```
   You should see something like `Python 3.12.x`.

### Step 2 — Download the bot

- **Easy way:** on this GitHub page click the green **Code** button → **Download ZIP**. Unzip it somewhere simple,
  for example `D:\Trading AI\claude-crypto-master`.
- **With Git:** `git clone https://github.com/vibecodermaniac/claude-crypto-master.git`

### Step 3 — Start it

Double-click **`Trading AI.vbs`** (or `run.bat`) in the bot folder.

What happens the first time:

1. It installs the Python packages it needs (`flask`, `pandas`, `numpy`, `requests`) — about 1 minute.
2. Your browser opens the dashboard at **http://127.0.0.1:5000**.
3. In the background it downloads ~10 years of daily prices and runs the backtest. A blue banner says
   *"Running: Downloading ~10 years of price data..."*. This can take a few minutes.
4. At the next daily check (00:00 UTC) — or right away if you click **Check signals now** — it opens its first
   positions with the $10,000 of paper money.

There is **no black console window**. The bot runs silently in the background; the dashboard is your control panel.

### Step 4 — Every day after that

- Just open **http://127.0.0.1:5000** in your browser to check on it.
- If you restarted the computer, double-click `Trading AI.vbs` again — or turn on
  **Start automatically with Windows** in the dashboard so you never have to.
- The bot only runs while your computer is on and awake. To run it 24/7, put it on a server
  (see [VPS section](#run-it-247-on-a-cloud-server-vps)).

---

## Install on macOS / Linux

```bash
cd claude-crypto-master            # the folder you downloaded
python3 -m pip install -r requirements.txt
python3 app.py
```

Then open <http://127.0.0.1:5000>. Leave the terminal open (or run it with `nohup python3 app.py &`).
The "Start automatically with Windows" switch only works on Windows.

---

## Using the dashboard

**Top bar**

| Item | What it does |
|---|---|
| **Bot running** | Green dot = the bot is alive. Red = not responding (start it again). |
| **Next signal check** | When the next daily signal check happens (00:00 UTC by default). |
| **FUTURES / SPOT MODE** | Current mode. Futures = BUY and SELL. Spot = BUY only. |
| **Check signals now** | Runs the daily signal check immediately. |
| **Update data & backtest** | Re-downloads prices and re-runs the 10-year backtest. |
| **Switch to Spot / Futures** | Changes mode. The bot re-selects strategies and adjusts positions right away. |
| **Start automatically with Windows** | Starts the bot silently when you log in to Windows. |
| **Reset** | Starts paper trading again from $10,000. All history is deleted. |
| **Stop bot** | Shuts the bot down completely until you start it again. |

**Cards**

- **Equity** — current value of the paper account (cash + open positions).
- **Return since start** — profit/loss since the last reset.
- **vs BTC buy & hold** — how much better/worse the bot is doing than simply buying BTC on day 1 and holding.
- **Open positions** — how many coins have a position, split into BUY and SELL.
- **Day X / 30** — progress through the current 30-day period.

**Sections**

- **Equity chart** — yellow line = the bot, dashed grey line = $10,000 put into BTC on day 1 and held.
- **Bot activity** — the live log: every signal check, trade, stop-loss and error.
- **Results so far / 30-day results** — the running report for the current 30 days. On day 30 it becomes the
  final report and a new period starts. Past periods are listed in *History per 30 days*.
- **Positions & this month's strategy** — every coin, its position, entry price, live price, open PnL and which
  strategy the bot picked this month.
- **Trade history** — every OPEN / ADD / REDUCE / CLOSE with price, value, realized PnL and reason.
- **10-year backtest** — the table above, computed on your machine, with a monthly return bar chart.

---

## Settings (config.json)

Edit `config.json` with any text editor, then restart the bot.

| Key | Default | Meaning |
|---|---|---|
| `assets` | BTC, ETH, SOL, XRP, BNB | Coins to trade (each needs a data source in `data.py`). |
| `start_usd` | `10000` | Paper money balance after a reset. |
| `allow_short` | `true` | `true` = Futures mode (BUY & SELL), `false` = Spot mode (BUY only). |
| `max_exposure` | `1.0` | Total position size as a multiple of equity (1.0 = no leverage). |
| `rebalance_threshold` | `0.25` | Only resize a position if it changes by more than 25% of its target. |
| `run_hour_utc` | `0` | Hour (UTC) of the daily signal check. |
| `stop_loss` | `0.12` | Close a position when it is 12% against its entry price. `0` = off. |
| `portfolio_vol_target` | `0.3` | Target annual portfolio volatility (30%). `0` = off. |
| `phone_access` | `false` | Allow other devices on your network to open the dashboard. Needs a password. |
| `dashboard_password` | `""` | Password for access from other devices (the computer itself never needs it). |

> Never commit your real password to a public repository. On a server, pass it as the `DASH_PASSWORD` environment
> variable instead (the install script does this for you).

---

## Run it 24/7 on a cloud server (VPS)

Your laptop does not need to stay on. A small Ubuntu server (1 vCPU, 1 GB RAM, ~US$5–6/month at providers like
Vultr, DigitalOcean or Hetzner) is enough.

1. **Create the server**: Ubuntu 22.04 or 24.04 LTS. Note its IP address and root password.
2. **Copy the bot to the server** (run on your own computer, in PowerShell or a terminal):
   ```
   scp -r "D:\Trading AI\claude-crypto-master" root@YOUR_SERVER_IP:/root/claude-crypto-master
   ```
   Or on the server: `git clone https://github.com/vibecodermaniac/claude-crypto-master.git /root/claude-crypto-master`
3. **Log in to the server**:
   ```
   ssh root@YOUR_SERVER_IP
   ```
4. **Install and start** (pick your own strong dashboard password):
   ```
   cd /root/claude-crypto-master
   sudo bash setup_server.sh YOUR_STRONG_PASSWORD
   ```
   The script installs Python, creates a virtual environment, downloads data, runs the backtest, creates a
   `systemd` service that restarts the bot if it crashes, and opens port 5000 in the firewall.
5. **Open the dashboard** from any device: `http://YOUR_SERVER_IP:5000` — any username, your password.

Useful commands on the server:

```bash
systemctl status trading-ai        # is it running?
journalctl -u trading-ai -n 50     # last 50 log lines
systemctl restart trading-ai       # restart after updating files
systemctl stop trading-ai          # stop
```

**Updating the bot later**: copy the changed files again with `scp` (or `git pull`) into `/opt/trading-ai/`, then
`systemctl restart trading-ai`. Restarting does **not** reset your paper account — positions, history and the day
counter are stored in `state.json`.

**Security tips**: the dashboard uses plain HTTP with a password. Use a long password, keep the server updated
(`apt update && apt upgrade`), and consider SSH keys instead of a root password.

---

## Open the dashboard on your phone

- **Bot on a VPS**: open `http://YOUR_SERVER_IP:5000` on your phone. Works anywhere, even when your laptop is off.
- **Bot on your computer**: set `"phone_access": true` and a `"dashboard_password"` in `config.json`, restart, and
  open the address shown in the top bar (e.g. `http://192.168.1.20:5000`) on a phone connected to the **same Wi-Fi**.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard is empty / "Bot not responding" | The bot is not running. Double-click `Trading AI.vbs` again. |
| `python` is not recognized | Reinstall Python and tick **Add python.exe to PATH**. |
| Numbers stay at $10,000 | Positions open at the daily check. Click **Check signals now**. |
| "Data too short" or download errors in the log | Your network blocks the price APIs (Bitstamp / Binance public data). Try another network, then click **Update data & backtest**. |
| Two copies running | Not possible: a second copy exits automatically to prevent double orders. |
| Position not closing | Normal for trend-following. It closes when the trend reverses or at the 12% stop-loss. |

---

## Going live with real money

This repository **only paper trades**. It never places real orders.

If after months of paper trading you want to connect a real exchange, read
**[docs/LIVE_TRADING.md](docs/LIVE_TRADING.md)** first. It covers which exchanges to consider, the rules in different
countries (futures and short selling are restricted in many places), how to create a safe API key, how to test on an
exchange's demo account, and how to wire the bot to real orders step by step.

---

## Project structure

```
app.py              Bot engine + web dashboard (Flask)
strategies.py       The 4 trend-following strategy families
backtest.py         Monthly walk-forward backtest (writes results.json)
data.py             Downloads daily prices from public APIs (no key needed)
config.json         Settings
Trading AI.vbs      Windows launcher (no console window)
run.bat / start_bot.bat   Same launcher, as .bat files
setup_server.sh     One-command install on an Ubuntu server
docs/               Screenshot and the live-trading guide
examples/           Example script for testing an exchange demo account
```

Files created while the bot runs — `state.json` (your paper account), `bot.log`, `server.log`, `results.json` and
the `data/` folder — are listed in `.gitignore` and are never uploaded.

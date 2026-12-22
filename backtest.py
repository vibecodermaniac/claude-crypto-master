"""Backtest of the 'switch strategy every month' method, exactly how the bot works.
At the start of each month: from all strategies + parameters, pick the one with the best Sharpe over the last 2 years.
If no candidate has Sharpe > 0, the bot stays in cash. That strategy is then run for one month (out-of-sample).
Run: python backtest.py  -> results.json"""
import json, pathlib
import numpy as np, pandas as pd
from data import load, SYMBOLS
from strategies import candidates, position

FEE, SLIP = 0.001, 0.0005          # per side
COST = FEE + SLIP
SHORT_DAILY = 0.10 / 365           # short borrow/funding cost ~10%/year
TRAIN = 730                        # selection window: 2 years

def strat_returns(df, pos):
    p = pos.shift(1).fillna(0)                       # signal at close t, position held on bar t+1
    turn = p.diff().abs().fillna(p.abs())
    return p * df["close"].pct_change().fillna(0) - turn * COST - p.clip(upper=0).abs() * SHORT_DAILY

def sharpe(r):
    s = r.std()
    return 0.0 if not s or np.isnan(s) else float(r.mean() / s * np.sqrt(365))

def pick_best(rets, end_i, train=TRAIN):
    best, bs = None, 0.0
    for k, r in rets.items():
        s = sharpe(r.iloc[max(0, end_i - train):end_i])
        if s > bs: best, bs = k, s
    return best, bs

def all_candidates(df, allow_short):
    poss, rets = {}, {}
    for name, p in candidates():
        k = (name, json.dumps(p, sort_keys=True))
        poss[k] = position(df, name, p, allow_short); rets[k] = strat_returns(df, poss[k])
    return poss, rets

def monthly_switch(df, allow_short):
    poss, rets = all_candidates(df, allow_short)
    idx = df.index; months = idx.to_period("M")
    starts = [i for i in range(TRAIN, len(idx)) if i == TRAIN or months[i] != months[i - 1]]
    segs, picks, prev = [], [], None
    for j, st in enumerate(starts):
        en = starts[j + 1] if j + 1 < len(starts) else len(idx)
        k, s = pick_best(rets, st)
        seg = rets[k].iloc[st:en].copy() if k else pd.Series(0.0, index=idx[st:en])
        old = poss[prev].iloc[st - 1] if prev else 0.0
        new = poss[k].iloc[st - 1] if k else 0.0
        own_old = poss[k].iloc[st - 2] if k else 0.0
        seg.iloc[0] -= max(0.0, abs(new - old) - abs(new - own_old)) * COST   # cost of switching strategy
        segs.append(seg); prev = k
        picks.append(dict(month=str(months[st]), strategy=k[0] if k else "CASH",
                          params=json.loads(k[1]) if k else {}, train_sharpe=round(s, 2)))
    return pd.concat(segs), picks

def final_positions(df, allow_short):
    """Daily positions produced by the monthly strategy switch (same as monthly_switch)."""
    poss, rets = all_candidates(df, allow_short)
    idx = df.index; months = idx.to_period("M")
    starts = [i for i in range(TRAIN, len(idx)) if i == TRAIN or months[i] != months[i - 1]]
    pos = pd.Series(0.0, index=idx)
    for j, st in enumerate(starts):
        en = starts[j + 1] if j + 1 < len(starts) else len(idx)
        k, _ = pick_best(rets, st)
        if k: pos.iloc[st:en] = poss[k].iloc[st:en]
    return pos, starts[0]

def simulate_sl(df, pos, start, sl):
    """Run positions with stop-loss sl (from the entry price, checked against daily high/low).
    After a stop, that direction is blocked until the signal flips - same as the live bot."""
    o, h, l, c = (df[x].to_numpy() for x in ("open", "high", "low", "close"))
    sig = pos.to_numpy(); n = len(c); r = np.zeros(n)
    held = 0.0; entry = 0.0; blocked = 0
    for t in range(start + 1, n):
        want = sig[t - 1]; d = np.sign(want)
        if blocked and d != blocked: blocked = 0
        if blocked: want = 0.0
        if np.sign(want) != np.sign(held) and want != 0: entry = c[t - 1]
        r[t] -= abs(want - held) * COST; held = want
        if held == 0: continue
        sgn = np.sign(held); ret = sgn * (c[t] / c[t - 1] - 1); fund = abs(held) * SHORT_DAILY if sgn < 0 else 0
        if sl:
            stop = entry * (1 - sgn * sl)
            if (sgn > 0 and l[t] <= stop) or (sgn < 0 and h[t] >= stop):
                px = stop if (sgn > 0 and o[t] > stop) or (sgn < 0 and o[t] < stop) else o[t]   # gap: filled at the open
                r[t] += abs(held) * sgn * (px / c[t - 1] - 1) - abs(held) * COST - fund
                blocked = int(sgn); held = 0.0; continue
        r[t] += abs(held) * ret - fund
    return pd.Series(r[start:], index=df.index[start:])

def vol_target(port, vt, win=30):
    """Scale the portfolio daily so its volatility is ~vt per year, using only the previous 30 days."""
    if not vt: return port
    rv = port.rolling(win).std().shift(1) * np.sqrt(365)
    return port * (vt / rv).clip(upper=1.0).fillna(0)

def metrics(r):
    r = r.dropna()
    eq = (1 + r).cumprod(); yrs = len(r) / 365
    m = (1 + r).groupby(r.index.to_period("M")).prod() - 1
    meq = (1 + m).cumprod()
    slope = np.polyfit(np.arange(len(meq)), np.log(meq.to_numpy()), 1)[0] if len(meq) > 2 else 0.0
    return dict(cagr=float(eq.iloc[-1] ** (1 / yrs) - 1), sharpe=sharpe(r), maxdd=float((eq / eq.cummax() - 1).min()),
                total=float(eq.iloc[-1] - 1), months=int(len(m)), pos_months=float((m > 0).mean()),
                trend_per_month=float(np.exp(slope) - 1), worst_month=float(m.min()), best_month=float(m.max()),
                start=str(r.index[0].date()), end=str(r.index[-1].date()),
                monthly=[[str(k), round(float(v), 4)] for k, v in m.items()],
                equity=[[str(d.date()), round(float(v), 4)] for d, v in eq.iloc[::7].items()])

def main():
    data = {}
    for sym in SYMBOLS:
        try: df = load(sym)
        except FileNotFoundError: print(sym, ": no data yet"); continue
        if df.index.tz is not None: df.index = df.index.tz_localize(None)
        if len(df) < TRAIN + 400: print(sym, ": data too short, skipped"); continue
        data[sym] = df
    if not data: print("No data. Run python data.py first."); return
    res = {"cost_per_side": COST, "train_days": TRAIN, "portfolio": {}, "assets": {}}
    for mode, short in (("long_only", False), ("long_short", True)):
        series = {}
        for sym, df in data.items():
            r, picks = monthly_switch(df, short); series[sym] = r
            res["assets"].setdefault(sym, {})[mode] = {k: v for k, v in metrics(r).items() if k not in ("equity",)} | {"last_picks": picks[-6:]}
        res["portfolio"][mode] = metrics(pd.concat(series.values(), axis=1).mean(axis=1).dropna())
    # risk settings used by the bot (config.json)
    try: cfgj = json.loads(pathlib.Path(__file__).with_name("config.json").read_text())
    except Exception: cfgj = {}
    sl, vt = cfgj.get("stop_loss", 0), cfgj.get("portfolio_vol_target", 0)
    res["risk"] = {"stop_loss": sl, "portfolio_vol_target": vt}
    if sl or vt:
        for mode, short in (("long_only_risk", False), ("long_short_risk", True)):
            parts = [simulate_sl(df, *final_positions(df, short), sl) for df in data.values()]
            res["portfolio"][mode] = metrics(vol_target(pd.concat(parts, axis=1).mean(axis=1).dropna(), vt))
    first = pd.Timestamp(res["portfolio"]["long_only"]["start"])
    bh = pd.concat([df["close"].pct_change() for df in data.values()], axis=1).loc[first:].mean(axis=1).fillna(0)
    res["portfolio"]["buy_hold"] = metrics(bh)
    pathlib.Path(__file__).with_name("results.json").write_text(json.dumps(res, indent=1))
    print(f"\nOut-of-sample test period: {res['portfolio']['long_only']['start']} to {res['portfolio']['long_only']['end']}")
    print(f"{'mode':<12}{'CAGR':>8}{'Sharpe':>8}{'MaxDD':>8}{'Mo+':>7}{'Trend/mo':>10}{'Worst month':>14}")
    for k, m in res["portfolio"].items():
        print(f"{k:<12}{m['cagr']:>8.1%}{m['sharpe']:>8.2f}{m['maxdd']:>8.1%}{m['pos_months']:>7.0%}{m['trend_per_month']:>10.2%}{m['worst_month']:>14.1%}")

if __name__ == "__main__":
    main()

"""Trend strategies. Each function returns a raw trend 1 (up) / 0 (down), decided at the CLOSE of bar t.
position() turns it into a target position: long-only (0..1) or long/short (-1..1), with optional volatility targeting."""
import numpy as np, pandas as pd

def volscale(close, vol_target, win=30):
    if not vol_target: return pd.Series(1.0, index=close.index)
    rv = close.pct_change().rolling(win).std() * np.sqrt(365)
    return (vol_target / rv).clip(upper=1.0).fillna(0)

def ema_cross(df, fast, slow):
    c = df["close"]
    return (c.ewm(span=fast, adjust=False).mean() > c.ewm(span=slow, adjust=False).mean()).astype(float)

def donchian(df, n_in, n_out):
    c = df["close"].to_numpy()
    up = df["high"].rolling(n_in).max().shift(1).to_numpy()
    dn = df["low"].rolling(n_out).min().shift(1).to_numpy()
    pos = np.zeros(len(c)); cur = 0.0
    for i in range(len(c)):
        if np.isnan(up[i]) or np.isnan(dn[i]): continue
        if cur == 0 and c[i] > up[i]: cur = 1.0
        elif cur == 1 and c[i] < dn[i]: cur = 0.0
        pos[i] = cur
    return pd.Series(pos, index=df.index)

def tsmom(df, lookback):
    c = df["close"]
    return (c > c.shift(lookback)).astype(float)

def sma_regime(df, n):
    c = df["close"]
    return (c > c.rolling(n).mean()).astype(float)

FUNCS = {"ema_cross": ema_cross, "donchian": donchian, "tsmom": tsmom, "sma_regime": sma_regime}

GRIDS = {
    "ema_cross":  [dict(fast=f, slow=s) for f in (10, 20, 30, 50) for s in (50, 100, 150, 200) if f < s],
    "donchian":   [dict(n_in=a, n_out=b) for a in (20, 40, 55, 100) for b in (10, 20, 40) if b < a],
    "tsmom":      [dict(lookback=l) for l in (30, 60, 90, 120, 180, 252)],
    "sma_regime": [dict(n=n) for n in (50, 100, 150, 200)],
}
VOL_TARGETS = (0.0, 0.6)

def candidates():
    for name, grid in GRIDS.items():
        for p in grid:
            for v in VOL_TARGETS:
                yield name, {**p, "vol_target": v}

def position(df, name, params, allow_short=False):
    p = dict(params); vt = p.pop("vol_target", 0.0)
    raw = FUNCS[name](df, **p)
    # warm-up bars (indicator not ready yet) = flat
    side = (raw * 2 - 1) if allow_short else raw
    return (side * volscale(df["close"], vt)).fillna(0)

"""Download daily OHLCV data from public APIs (no API key needed). Run: python data.py"""
import sys, time, pathlib
import numpy as np, pandas as pd

DATA = pathlib.Path(__file__).parent / "data"
DATA.mkdir(exist_ok=True)
# name -> (source, pair)
SYMBOLS = {
    "BTC": ("bitstamp", "btcusd"),    # data since 2011
    "ETH": ("bitstamp", "ethusd"),    # since 2017
    "XRP": ("bitstamp", "xrpusd"),    # since 2017
    "SOL": ("binance", "SOLUSDT"),    # since 2020
    "BNB": ("binance", "BNBUSDT"),    # since 2017
}

def _bitstamp(pair, start="2013-01-01"):
    import requests
    url = f"https://www.bitstamp.net/api/v2/ohlc/{pair}/"
    ts = int(pd.Timestamp(start, tz="UTC").timestamp()); rows = []
    while ts < time.time():
        r = requests.get(url, params={"step": 86400, "limit": 1000, "start": ts}, timeout=30)
        r.raise_for_status()
        o = r.json()["data"]["ohlc"]
        if not o:                      # no data in this period yet (coin not listed) -> skip ahead
            ts += 1000 * 86400; continue
        rows += o
        last = int(o[-1]["timestamp"])
        if last <= ts: break
        ts = last + 86400
    df = pd.DataFrame(rows)
    df.index = pd.to_datetime(df["timestamp"].astype(int), unit="s", utc=True)
    return df[["open", "high", "low", "close", "volume"]].astype(float)

def _binance(pair, start="2017-01-01"):
    import requests
    url = "https://data-api.binance.vision/api/v3/klines"
    ts = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000); rows = []
    while ts < time.time() * 1000:
        r = requests.get(url, params={"symbol": pair, "interval": "1d", "startTime": ts, "limit": 1000}, timeout=30)
        r.raise_for_status()
        k = r.json()
        if not k: break
        rows += k
        ts = k[-1][0] + 86400000
        if len(k) < 2: break
    df = pd.DataFrame(rows).iloc[:, :6]
    df.columns = ["t", "open", "high", "low", "close", "volume"]
    df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df[["open", "high", "low", "close", "volume"]].astype(float)

def synthetic(n=3650, seed=1):
    """ONLY for testing the code. Not real data."""
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0006, 0.035, n)
    c = 100 * np.exp(np.cumsum(r))
    idx = pd.date_range(end=pd.Timestamp.now("UTC").normalize(), periods=n, freq="D")
    return pd.DataFrame({"open": c, "high": c * 1.02, "low": c * 0.98, "close": c, "volume": 1.0}, index=idx)

def price_now(sym):
    import requests
    src, pair = SYMBOLS[sym]
    if src == "bitstamp":
        return float(requests.get(f"https://www.bitstamp.net/api/v2/ticker/{pair}/", timeout=15).json()["last"])
    return float(requests.get("https://data-api.binance.vision/api/v3/ticker/price", params={"symbol": pair}, timeout=15).json()["price"])

def load(sym):
    return pd.read_csv(DATA / f"{sym}.csv", index_col=0, parse_dates=True)

def fetch_latest(sym, bars=400):
    src, pair = SYMBOLS[sym]
    start = (pd.Timestamp.now("UTC") - pd.Timedelta(days=bars)).strftime("%Y-%m-%d")
    return (_bitstamp if src == "bitstamp" else _binance)(pair, start)

if __name__ == "__main__":
    if "--synthetic" in sys.argv:
        for i, s in enumerate(SYMBOLS):
            synthetic(seed=i).to_csv(DATA / f"{s}.csv"); print("synthetic", s)
        sys.exit()
    for s, (src, pair) in SYMBOLS.items():
        try:
            df = (_bitstamp if src == "bitstamp" else _binance)(pair)
            df = df[~df.index.duplicated()].sort_index()
            df.to_csv(DATA / f"{s}.csv")
            print(f"{s}: {len(df)} days  {df.index[0].date()} -> {df.index[-1].date()}")
        except Exception as e:
            print(f"{s}: FAILED ({e})")

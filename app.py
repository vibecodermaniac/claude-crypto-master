"""Trading AI - paper trading bot + dashboard at http://127.0.0.1:5000 (simulated money).
Runs without a console window (pythonw). Everything is controlled from the dashboard.
- Start of each month: pick the best strategy (Sharpe over the last 2 years) per asset; if none is good -> cash.
- Every day (run_hour_utc): OPEN / ADD / REDUCE / CLOSE positions.
- Every 10 seconds: live prices for the dashboard. Every hour: record equity for the chart."""
import sys, os, json, pathlib, threading, time, subprocess, datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent
os.chdir(ROOT)
if sys.stdout is None or sys.stderr is None:          # running via pythonw (no window)
    _f = open(ROOT / "server.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _f

from flask import Flask, jsonify, render_template_string, request
import numpy as np
import pandas as pd
import data as D
from strategies import position
from backtest import all_candidates, pick_best, COST, SHORT_DAILY, TRAIN

CFG, STATE, RES, LOG = ROOT / "config.json", ROOT / "state.json", ROOT / "results.json", ROOT / "bot.log"
app = Flask(__name__)
def dash_password(): return os.environ.get("DASH_PASSWORD") or cfg().get("dashboard_password", "")

def lan_ip():
    import socket
    try:
        k = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); k.connect(("8.8.8.8", 80)); ip = k.getsockname()[0]; k.close(); return ip
    except Exception: return None

@app.before_request
def _auth():
    pw = dash_password()
    if not pw or request.remote_addr in ("127.0.0.1", "::1"): return None
    a = request.authorization
    if not a or a.password != pw:
        from flask import Response
        return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Trading AI"'})
lock = threading.RLock()
LIVE = {"px": {}, "t": None}
JOB = {"running": False, "step": "", "last": None}
STARTED = None

def now(): return dt.datetime.now(dt.timezone.utc)
def cfg(): return json.loads(CFG.read_text())
def log(msg):
    line = f"{now():%Y-%m-%d %H:%M} UTC  {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f: f.write(line + "\n")

def new_state():
    c = cfg()
    return {"start": now().isoformat(timespec="minutes"), "start_cash": c["start_usd"], "cash": float(c["start_usd"]),
            "pos": {a: {"units": 0.0, "entry": 0.0} for a in c["assets"]}, "sel": {}, "trades": [],
            "equity_hist": [], "last_px": {}, "bench_btc": None, "realized": 0.0, "last_signal_date": None, "last_mark": None}

def load_state(): return json.loads(STATE.read_text()) if STATE.exists() else new_state()
def save(s):
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(s, indent=1)); tmp.replace(STATE)

def side(u): return "BUY" if u > 1e-12 else "SELL" if u < -1e-12 else "FLAT"
def px_of(s, a): return LIVE["px"].get(a) or s["last_px"].get(a) or s["pos"].get(a, {}).get("entry", 0.0)
def equity(s): return s["cash"] + sum(p["units"] * px_of(s, a) for a, p in s["pos"].items())

def closed_bars(df):
    if df.index.tz is not None: df.index = df.index.tz_localize(None)
    return df.iloc[:-1] if df.index[-1].date() >= now().date() else df

def trade(s, a, new_units, px, why):
    p = s["pos"][a]; old = p["units"]; delta = new_units - old
    if abs(delta * px) < 1: return
    s["cash"] -= delta * px + abs(delta * px) * COST
    o, n = side(old), side(new_units)
    def rec(action, units, pnl=None):
        s["trades"].append({"time": f"{now():%Y-%m-%d %H:%M}", "asset": a, "action": action, "price": round(px, 4),
                            "usd": round(abs(units * px), 2), "pnl": None if pnl is None else round(pnl, 2), "why": why})
        log(f"{action} {a} @ {px:,.4f}  ${abs(units * px):,.0f}" + ("" if pnl is None else f"  PnL ${pnl:,.2f}"))
    if o != n:
        if o != "FLAT":
            pnl = (px - p["entry"]) * old; s["realized"] += pnl; rec(f"CLOSE {o}", old, pnl)
        if n != "FLAT":
            p["entry"] = px; rec(f"OPEN {n}", new_units)
    elif abs(new_units) > abs(old):
        p["entry"] = (p["entry"] * abs(old) + px * abs(delta)) / abs(new_units); rec(f"ADD {n}", delta)
    else:
        pnl = (px - p["entry"]) * (-delta); s["realized"] += pnl; rec(f"REDUCE {n}", delta, pnl)
    p["units"] = new_units
    if n == "FLAT": p["entry"] = 0.0

def refresh_prices(assets):
    for a in assets:
        try: LIVE["px"][a] = D.price_now(a)
        except Exception: pass
    LIVE["t"] = now().isoformat()

def mark(s):
    refresh_prices(list(s["pos"]) + ["BTC"])
    s["last_px"].update(LIVE["px"])
    if s["bench_btc"] is None and "BTC" in s["last_px"]: s["bench_btc"] = s["last_px"]["BTC"]
    bench = s["start_cash"] * s["last_px"]["BTC"] / s["bench_btc"] if s["bench_btc"] else s["start_cash"]
    s["equity_hist"].append([now().strftime("%Y-%m-%dT%H:%MZ"), round(equity(s), 2), round(bench, 2)])
    s["last_mark"] = now().strftime("%Y-%m-%d %H")

def run_signals(force_reselect=False):
    with lock:
        c, s = cfg(), load_state()
        month = now().strftime("%Y-%m"); targets = {}; strat_rets = {}
        log("Daily signal check...")
        for a in c["assets"]:
            s["pos"].setdefault(a, {"units": 0.0, "entry": 0.0})
            try:
                df = closed_bars(D.fetch_latest(a, TRAIN + 450))
                sel = s["sel"].get(a)
                if force_reselect or not sel or sel["month"] != month or sel.get("short") != c["allow_short"]:
                    poss, rets = all_candidates(df, c["allow_short"])
                    k, sh = pick_best(rets, len(df))
                    sel = {"short": c["allow_short"], "month": month, "strategy": k[0] if k else "CASH", "params": json.loads(k[1]) if k else {}, "train_sharpe": round(sh, 2)}
                    s["sel"][a] = sel
                    log(f"{a}: strategy {month} -> {sel['strategy']} {sel['params']} (2-yr Sharpe {sh:.2f})")
                if sel["strategy"] == "CASH":
                    targets[a] = 0.0; strat_rets[a] = df["close"].pct_change().iloc[-31:] * 0
                else:
                    ps = position(df, sel["strategy"], sel["params"], c["allow_short"])
                    targets[a] = float(ps.iloc[-1])
                    strat_rets[a] = (ps.shift(1) * df["close"].pct_change()).iloc[-31:]
                blk = s["pos"][a].get("blocked", 0)
                if blk and np.sign(targets[a]) != blk:
                    s["pos"][a]["blocked"] = 0; log(f"{a}: stop-loss block released (signal changed direction)")
                elif blk:
                    log(f"{a}: still blocked after stop-loss, waiting for the signal to change direction"); targets[a] = 0.0
                s["last_px"][a] = D.price_now(a); LIVE["px"][a] = s["last_px"][a]
            except Exception as e:
                log(f"ERROR {a}: {e}")
        for a, p in s["pos"].items():
            if p["units"] < 0 and a in s["last_px"]: s["cash"] -= abs(p["units"] * s["last_px"][a]) * SHORT_DAILY
        scale = 1.0; vt = c.get("portfolio_vol_target", 0)
        if vt and strat_rets:
            port = pd.concat(strat_rets.values(), axis=1).fillna(0).mean(axis=1).iloc[-30:]
            rv = float(port.std() * np.sqrt(365))
            scale = min(1.0, vt / rv) if rv > 0 else 1.0
            log(f"30-day portfolio volatility {rv:.0%} -> position size {scale:.0%} (target {vt:.0%})")
        s["vol_scale"] = scale
        per = equity(s) * c["max_exposure"] * scale / len(c["assets"])
        for a, tgt in targets.items():
            px = s["last_px"][a]; cur = s["pos"][a]["units"]; new = tgt * per / px
            if side(new) == side(cur) and abs(new - cur) * px < c["rebalance_threshold"] * per:
                log(f"{a}: keep {side(cur)} (target {tgt:+.2f})"); continue
            trade(s, a, new, px, f"{s['sel'][a]['strategy']} target {tgt:+.2f}")
        s["last_signal_date"] = now().date().isoformat()
        mark(s); save(s)

def run_job():
    """Download data + run the backtest in the background, without a window."""
    if JOB["running"]: return
    JOB.update(running=True)
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
    try:
        for step, script in (("Downloading ~10 years of price data", "data.py"), ("Running backtest", "backtest.py")):
            JOB["step"] = step; log(step + "...")
            r = subprocess.run([sys.executable, script], cwd=ROOT, capture_output=True, text=True, creationflags=flags)
            for line in (r.stdout + r.stderr).splitlines():
                if line.strip() and "Warning" not in line: log("  " + line.strip())
            if r.returncode: log(f"{script} failed (code {r.returncode})"); break
        else: log("Data & backtest finished.")
    finally:
        JOB.update(running=False, step="", last=now().isoformat())

def scheduler():
    while True:
        try:
            c, s = cfg(), load_state(); n = now()
            if s["last_signal_date"] != n.date().isoformat() and n.hour >= c["run_hour_utc"]:
                run_signals()
            elif s["last_mark"] != n.strftime("%Y-%m-%d %H"):
                with lock: s = load_state(); mark(s); save(s)
        except Exception as e:
            log(f"scheduler error: {e}")
        time.sleep(30)

def check_stops():
    sl = cfg().get("stop_loss", 0)
    if not sl: return
    with lock:
        s = load_state(); hit = False
        for a, p in s["pos"].items():
            u, e, px = p["units"], p["entry"], LIVE["px"].get(a)
            if not u or not e or not px: continue
            loss = (e - px) / e if u > 0 else (px - e) / e
            if loss >= sl:
                log(f"{a}: STOP LOSS hit (loss {loss:.1%} from entry {e:,.4f})")
                p["blocked"] = 1 if u > 0 else -1
                s["last_px"][a] = px
                trade(s, a, 0.0, px, f"STOP LOSS {sl:.0%}"); hit = True
        if hit: save(s)

def live_prices():
    while True:
        try:
            refresh_prices(cfg()["assets"] + ["BTC"])
            check_stops()
        except Exception as e:
            log(f"live/stop error: {e}")
        time.sleep(10)

# ---------- autostart Windows ----------
def startup_file():
    ad = os.environ.get("APPDATA")
    return pathlib.Path(ad) / "Microsoft/Windows/Start Menu/Programs/Startup/TradingAI.vbs" if ad else None

def launcher_vbs(open_browser):
    return ('Set sh = CreateObject("WScript.Shell")\r\n'
            f'sh.CurrentDirectory = "{ROOT}"\r\n'
            'sh.Run "pythonw app.py", 0, False\r\n' +
            ('WScript.Sleep 4000\r\nsh.Run "http://127.0.0.1:5000"\r\n' if open_browser else ''))

PAGE = r"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Trading AI</title>
<style>
:root{--bg:#0b0e11;--panel:#161a1e;--panel2:#1e2329;--line:#2b3139;--line2:#363c45;--tx:#eaecef;--mut:#848e9c;--dim:#5e6673;
--up:#0ecb81;--dn:#f6465d;--upbg:rgba(14,203,129,.12);--dnbg:rgba(246,70,93,.12);--acc:#f0b90b;--accbg:rgba(240,185,11,.12);
--f:Inter,"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,sans-serif;--mono:"Cascadia Mono","JetBrains Mono",Consolas,ui-monospace,monospace}
*{box-sizing:border-box}html{color-scheme:dark}
body{margin:0;background:var(--bg);color:var(--tx);font:13px/1.45 var(--f);font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
button,input{font:inherit}
.g{color:var(--up)}.r{color:var(--dn)}.m{color:var(--mut)}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
svg.i{width:14px;height:14px;flex:none}
/* top bar */
.top{position:sticky;top:0;z-index:20;background:rgba(11,14,17,.94);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.top-in{max-width:1480px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;gap:10px 18px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:9px}
.logo{width:28px;height:28px;border-radius:7px;background:var(--acc);display:grid;place-items:center;color:#0b0e11}
.logo svg{width:17px;height:17px}
.brand h1{font-size:15px;margin:0;font-weight:700}
.chip{font-size:10px;font-weight:700;letter-spacing:.07em;padding:2px 6px;border-radius:4px;background:var(--panel2);color:var(--mut);border:1px solid var(--line)}
.status{display:flex;align-items:center;gap:8px 12px;flex-wrap:wrap;font-size:12px;color:var(--mut)}
.status b{color:var(--tx);font-weight:500}
.live{display:inline-flex;align-items:center;gap:7px;color:var(--tx);font-weight:600}
.dot{width:8px;height:8px;border-radius:50%;background:var(--up);animation:pulse 2s infinite}
.dot.off{background:var(--dn);animation:none}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(14,203,129,.55)}70%{box-shadow:0 0 0 7px rgba(14,203,129,0)}100%{box-shadow:0 0 0 0 rgba(14,203,129,0)}}
.sep{width:1px;height:14px;background:var(--line2)}
.mode{font-size:11px;font-weight:700;letter-spacing:.05em;padding:4px 8px;border-radius:4px;white-space:nowrap}
.mode.fut{background:var(--accbg);color:var(--acc);box-shadow:inset 0 0 0 1px rgba(240,185,11,.35)}
.mode.spot{background:var(--upbg);color:var(--up);box-shadow:inset 0 0 0 1px rgba(14,203,129,.35)}
.actions{margin-left:auto;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.btn{display:inline-flex;align-items:center;gap:6px;min-height:34px;padding:0 12px;border-radius:6px;border:1px solid var(--line2);background:var(--panel2);color:var(--tx);cursor:pointer;font-weight:500;font-size:12.5px;transition:background .15s,border-color .15s,opacity .15s;white-space:nowrap}
.btn:hover{background:#2b3139;border-color:#474d57}
.btn.pri{background:var(--acc);border-color:var(--acc);color:#0b0e11;font-weight:600}.btn.pri:hover{background:#f8d12f}
.btn.dan{background:transparent;border-color:rgba(246,70,93,.55);color:var(--dn)}.btn.dan:hover{background:var(--dnbg)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.sw{display:inline-flex;align-items:center;gap:8px;font-size:12px;color:var(--mut);cursor:pointer;padding:0 6px;min-height:34px;user-select:none}
.sw input{appearance:none;-webkit-appearance:none;width:30px;height:17px;border-radius:9px;background:var(--line2);position:relative;cursor:pointer;margin:0;transition:background .15s;flex:none}
.sw input::after{content:"";position:absolute;top:2px;left:2px;width:13px;height:13px;border-radius:50%;background:var(--tx);transition:transform .15s}
.sw input:checked{background:var(--up)}.sw input:checked::after{transform:translateX(13px)}
/* ticker */
.ticker{border-bottom:1px solid var(--line);background:var(--panel)}
.ticker-in{max-width:1480px;margin:0 auto;padding:0 16px;display:flex;overflow-x:auto;scrollbar-width:none}
.tk{display:flex;flex-direction:column;justify-content:center;padding:8px 22px 8px 0;margin-right:22px;border-right:1px solid var(--line);min-width:130px;flex:none}
.tk:last-child{border-right:0}
.tk .s{font-size:11px;color:var(--mut);font-weight:600;letter-spacing:.03em}.tk .s i{font-style:normal;color:var(--dim);font-weight:500}
.tk .p{font-size:15px;font-weight:600;transition:color .4s}
.tk .c{font-size:11.5px;font-weight:500}
.tk-note{margin-left:auto;align-self:center;font-size:11px;color:var(--dim);white-space:nowrap;padding-left:12px;flex:none}
/* layout */
.wrap{max-width:1480px;margin:0 auto;padding:12px 16px 32px;display:flex;flex-direction:column;gap:10px}
.banner{display:none;align-items:center;gap:10px;padding:10px 14px;border-radius:8px;background:rgba(59,130,246,.1);border:1px solid rgba(59,130,246,.4);color:#bfdbfe;font-size:12.5px}
.spin{width:14px;height:14px;border:2px solid rgba(191,219,254,.3);border-top-color:#bfdbfe;border-radius:50%;animation:spin .8s linear infinite;flex:none}
@keyframes spin{to{transform:rotate(360deg)}}
.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px;min-width:0}
.kpi .l{font-size:11.5px;color:var(--mut)}
.kpi .v{font-size:22px;font-weight:600;margin-top:3px;letter-spacing:-.01em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi .sub{font-size:11.5px;color:var(--mut);margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.prog{height:4px;background:var(--line);border-radius:2px;margin-top:7px;overflow:hidden}.prog i{display:block;height:100%;background:var(--acc);border-radius:2px;width:0;transition:width .3s}
.row{display:grid;grid-template-columns:minmax(0,2.1fr) minmax(0,1fr);gap:10px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:8px;min-width:0;display:flex;flex-direction:column}
.ph{display:flex;align-items:center;justify-content:space-between;gap:6px 14px;padding:10px 14px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.ph h2{margin:0;font-size:12.5px;font-weight:600;letter-spacing:.02em}
.meta{font-size:11.5px;color:var(--mut);display:flex;gap:6px 14px;flex-wrap:wrap;align-items:center}
.meta b{color:var(--tx);font-weight:600}
.lgi{display:inline-flex;align-items:center;gap:6px}.lgi i{width:14px;height:0;border-top:2px solid;display:inline-block}
.chart{position:relative;padding:6px 0 4px}
.chart canvas{display:block;width:100%}
.chart canvas.ov{position:absolute;left:0;top:6px;cursor:crosshair;touch-action:pan-y}
.tip{position:absolute;pointer-events:none;background:#0b0e11;border:1px solid var(--line2);border-radius:6px;padding:7px 10px;font-size:11.5px;line-height:1.55;white-space:nowrap;box-shadow:0 6px 18px rgba(0,0,0,.5);display:none;z-index:5}
.tip .t{color:var(--mut);margin-bottom:2px}.tip .k{display:flex;justify-content:space-between;gap:16px}
.cap{font-size:11.5px;color:var(--mut);padding:0 14px 12px}
/* tables */
.tw{overflow:auto}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{position:sticky;top:0;background:var(--panel);color:var(--mut);font-weight:500;font-size:11.5px;text-align:right;padding:8px 14px;border-bottom:1px solid var(--line);white-space:nowrap;z-index:1}
td{padding:8px 14px;text-align:right;border-bottom:1px solid rgba(43,49,57,.6);white-space:nowrap}
th:first-child,td:first-child,th.l,td.l{text-align:left}
tbody tr:hover td{background:rgba(255,255,255,.025)}
tbody tr:last-child td{border-bottom:0}
.asset{display:inline-flex;align-items:center;gap:8px;font-weight:600}
.coin{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;font-size:10px;font-weight:800;color:#0b0e11;flex:none}
.tag{display:inline-block;padding:2px 7px;border-radius:4px;font-size:11px;font-weight:700;letter-spacing:.03em;line-height:1.5;white-space:nowrap}
.tag.BUY{background:var(--upbg);color:var(--up)}.tag.SELL{background:var(--dnbg);color:var(--dn)}.tag.FLAT{background:var(--panel2);color:var(--mut)}
.tag.o-BUY{color:var(--up);box-shadow:inset 0 0 0 1px rgba(14,203,129,.55)}.tag.o-SELL{color:var(--dn);box-shadow:inset 0 0 0 1px rgba(246,70,93,.55)}
.strat{color:var(--mut);font-family:var(--mono);font-size:11.5px;max-width:280px;overflow:hidden;text-overflow:ellipsis}
.foot{display:flex;gap:6px 22px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--line);font-size:12px;color:var(--mut)}
.foot b{font-weight:600;color:var(--tx)}.foot b.g{color:var(--up)}.foot b.r{color:var(--dn)}
.empty{padding:28px 14px;text-align:center;color:var(--mut);font-size:12.5px}
.scroll{max-height:440px}
tr.act td{background:rgba(240,185,11,.06)}tr.act td:first-child{box-shadow:inset 2px 0 0 var(--acc)}
.mini{font-size:10px;font-weight:700;letter-spacing:.05em;color:var(--acc);margin-left:6px;padding:1px 5px;border-radius:3px;background:var(--accbg)}
.btinfo{padding:10px 14px 0;font-size:12px;color:var(--mut)}.btinfo b{color:var(--tx)}
/* 30-day report */
.rhead{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}.rbadge{font-size:10.5px;font-weight:700;letter-spacing:.05em;padding:2px 7px;border-radius:4px}
.rbadge.fin{color:#0b0e11;background:var(--up)}.rbadge.run{color:var(--acc);background:var(--accbg)}
.rhero{display:flex;gap:10px 28px;align-items:flex-end;flex-wrap:wrap;padding:14px 14px 4px}.rhero .big{font-size:30px;font-weight:700;letter-spacing:-.02em}.rhero .lbl{font-size:11.5px;color:var(--mut)}
.rgrid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;padding:10px 14px 14px}
.rc{border:1px solid var(--line);border-radius:7px;padding:10px 12px;min-width:0}.rc .l{font-size:11px;color:var(--mut)}.rc .v{font-size:16.5px;font-weight:600;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.rc .sub{font-size:11px;color:var(--mut);margin-top:1px}
.rsub{font-size:12px;font-weight:600;color:var(--mut);padding:4px 14px 6px;text-transform:uppercase;letter-spacing:.04em}
.rnote{padding:0 14px 12px;font-size:12px;color:var(--mut)}
@media (max-width:960px){.rgrid{grid-template-columns:repeat(2,minmax(0,1fr))}.rhero .big{font-size:24px}}
/* log */
.logp .box{position:relative;flex:1;min-height:0}
.log{position:absolute;inset:0;font:11.5px/1.65 var(--mono);color:#b7bdc6;margin:0;padding:10px 14px;overflow:auto;white-space:pre-wrap;word-break:break-word}
.log .e{color:var(--dn)}.log .b{color:var(--up)}.log .s{color:#ff8a9a}.log .h{color:var(--acc)}.log .ts{color:var(--dim)}
#off{display:none;max-width:520px;margin:15vh auto;text-align:center;padding:36px}
#off h1{font-size:20px;margin:0 0 8px}
@media (max-width:1180px){.row{grid-template-columns:minmax(0,1fr)}.logp{height:340px}.kpi .v{font-size:19px}}
@media (max-width:960px){.kpis{grid-template-columns:repeat(6,minmax(0,1fr))}.kpi{grid-column:span 2}.kpi:nth-child(n+4){grid-column:span 3}.actions{margin-left:0;width:100%}.btn,.sw{min-height:40px}.tk-note{display:none}}
@media (max-width:520px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.kpi,.kpi:nth-child(n+4){grid-column:auto}.kpi:first-child{grid-column:1/-1}.top{position:static!important}.actions{gap:6px}.actions .btn{padding:7px 10px;font-size:12.5px;min-height:36px}.actions .sw{font-size:12px}.status{font-size:12.5px}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style></head><body>
<div id=main>
<header class=top><div class=top-in>
 <div class=brand><div class=logo><svg viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2.4 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/></svg></div>
  <h1>Trading AI</h1><span class=chip title="Paper trading - simulated money">PAPER</span></div>
 <div class=status>
  <span class=live><span class=dot id=dot></span><span id=alive>Connecting...</span></span>
  <span class=sep></span><span>Prices updated <b id=ago>-</b></span>
  <span class=sep></span><span>Next signal check <b id=nxt>-</b></span>
  <span id=modeTag class=mode></span>
  <span class=sep></span><span id=phone title="Open this address in your phone browser (same Wi-Fi as this computer)"></span>
 </div>
 <div class=actions>
  <button class="btn pri" id=runBtn onclick="act('/api/run',this)"><svg class=i viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></svg>Check signals now</button>
  <button class=btn id=jobBtn onclick="act('/api/job',this)"><svg class=i viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>Update data &amp; backtest</button>
  <button class=btn id=modeBtn disabled onclick="if(confirm(this.dataset.q))act('/api/mode',this)"><svg class=i viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/></svg><span id=modeTxt>Mode</span></button>
  <label class=sw><input type=checkbox id=auto onchange="fetch('/api/autostart',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({on:this.checked})})">Start automatically with Windows</label>
  <button class=btn id=resetBtn onclick="if(confirm('Reset paper trading to the starting balance? All history will be deleted.'))act('/api/reset',this)"><svg class=i viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>Reset</button>
  <button class="btn dan" id=stopBtn onclick="if(confirm('Stop the bot? Trading stops until you open Trading AI again.'))stop()"><svg class=i viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true><path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/></svg>Stop bot</button>
 </div>
</div></header>
<div class=ticker><div class=ticker-in id=tick><span class=tk-note id=tkNote title="Change is measured from the price when this dashboard was opened">change since dashboard opened</span></div></div>
<main class=wrap>
 <div class=banner id=banner role=status><span class=spin></span><span id=bannerTxt></span></div>
 <section class=kpis>
  <div class=kpi><div class=l>Equity</div><div class=v id=k1>-</div><div class=sub id=k1s>&nbsp;</div></div>
  <div class=kpi><div class=l>Return since start</div><div class=v id=k2>-</div><div class=sub id=k2s>&nbsp;</div></div>
  <div class=kpi><div class=l>vs BTC buy &amp; hold</div><div class=v id=k3>-</div><div class=sub id=k3s>&nbsp;</div></div>
  <div class=kpi><div class=l>Open positions</div><div class=v id=k5>-</div><div class=sub id=k5s>&nbsp;</div></div>
  <div class=kpi><div class=l>Day</div><div class=v id=k4>-</div><div class=prog><i id=k4p></i></div></div>
 </section>
 <div class=row>
  <section class=panel>
   <div class=ph><h2>Equity: bot vs BTC buy &amp; hold</h2>
    <div class=meta><span class=lgi><i style="border-color:var(--acc)"></i>Bot <b id=lvB>-</b></span><span class=lgi><i style="border-color:#848e9c;border-top-style:dashed"></i>BTC buy &amp; hold <b id=lvK>-</b></span></div></div>
   <div class=chart id=c1w><canvas id=c1 aria-label="Bot equity chart compared with BTC buy and hold" role=img></canvas><canvas id=c1o class=ov aria-hidden=true></canvas><div class=tip id=t1></div></div>
  </section>
  <section class="panel logp"><div class=ph><h2>Bot activity</h2><span class=meta>last 60 log lines</span></div><div class=box><pre class=log id=lg></pre></div></section>
 </div>
 <section class=panel id=repP><div class=ph><div class=rhead><h2 id=repH>30-day results</h2><span id=repB></span></div><div class=meta id=repMeta></div></div><div id=rep><div class=empty>Calculating...</div></div></section>
 <section class=panel><div class=ph><h2>Positions &amp; this month's strategy</h2><div class=meta id=posMeta></div></div><div class=tw id=pos></div><div class=foot id=posFoot></div></section>
 <section class=panel><div class=ph><h2>Trade history</h2><div class=meta id=trMeta></div></div><div class="tw scroll" id=tr><div class=empty>No trades yet. Positions are opened at the signal check.</div></div></section>
 <section class=panel><div class=ph><h2>10-year backtest - monthly strategy switch (out-of-sample)</h2><div class=meta id=btMeta></div></div>
  <div id=bt><div class=empty>No results yet. Click "Update data &amp; backtest".</div></div>
  <div class=chart id=c2w><canvas id=c2 aria-label="Monthly return chart" role=img></canvas><canvas id=c2o class=ov aria-hidden=true></canvas><div class=tip id=t2></div></div>
  <div class=cap id=c2l></div></section>
</main>
</div>
<div id=off class=panel><h1>Bot stopped</h1><p class=m>To start it again, double-click <b>Trading AI.vbs</b> in the bot folder (or run <b>python app.py</b>).</p></div>
<script>
const $=id=>document.getElementById(id);
const nf=(a,b)=>new Intl.NumberFormat('en-US',{minimumFractionDigits:a,maximumFractionDigits:b});
const N0=nf(0,0),N1=nf(1,1),N2=nf(2,2);
const usd=v=>(v<0?'-$':'$')+N2.format(Math.abs(v));
const pct=v=>(v>=0?'+':'')+N2.format(v*100)+'%';
const cl=v=>v>=0?'g':'r';
const fmtPx=v=>v>=100?N2.format(v):v.toLocaleString('en-US',{maximumSignificantDigits:5});
const fmtU=v=>v>=1000?N2.format(v):v.toLocaleString('en-US',{maximumSignificantDigits:5});
const DT=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const DTX=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const DTD=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric'});
const DTN=new Intl.DateTimeFormat('en-US',{weekday:'short',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const MO=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const parseT=t=>Date.parse(t.length>16?t:t.replace(' ','T')+'Z');
const esc=s=>String(s).replace(/[&<>"]/g,c=>c=='&'?'&amp;':c=='<'?'&lt;':c=='>'?'&gt;':'&quot;');
const C={acc:'#f0b90b',up:'#0ecb81',dn:'#f6465d',mut:'#848e9c',dim:'#5e6673',grid:'#1e2329',bench:'#848e9c'};
const FONT='11px Inter,"Segoe UI",system-ui,sans-serif';
const COIN={BTC:'#f7931a',ETH:'#627eea',SOL:'#14f195',XRP:'#aab4c3',BNB:'#f0b90b'};
const coin=a=>`<span class=asset><span class=coin style="background:${COIN[a]||'#5e6673'}">${esc(a.slice(0,1))}</span>${esc(a)}</span>`;
const dash='<span class=m>-</span>';

async function act(u,b){if(b)b.disabled=true;try{await fetch(u,{method:'POST'})}catch(e){}setTimeout(()=>{if(b)b.disabled=false;load()},800)}
async function stop(){try{await fetch('/api/stop',{method:'POST'})}catch(e){}$('main').style.display='none';$('off').style.display='block'}

function setup(c,h){const d=window.devicePixelRatio||1,w=c.clientWidth;c.width=Math.round(w*d);c.height=Math.round(h*d);c.style.height=h+'px';const x=c.getContext('2d');x.setTransform(d,0,0,d,0,0);x.clearRect(0,0,w,h);x.font=FONT;return [x,w,h]}
function niceStep(r,n){const raw=r/n,p=Math.pow(10,Math.floor(Math.log10(raw))),f=raw/p;return (f<1.5?1:f<3?2:f<7?5:10)*p}
function ticksOf(mn,mx,n){const st=niceStep(mx-mn,n),out=[];for(let v=Math.ceil(mn/st)*st;v<=mx+st*1e-9;v+=st)out.push(+v.toFixed(10));return {out,st}}
function showTip(tip,html,px,py){const box=tip.parentElement;tip.innerHTML=html;tip.style.display='block';const w=tip.offsetWidth,h=tip.offsetHeight,W=box.clientWidth;
 let l=px+14;if(l+w>W-4)l=px-w-14;if(l<4)l=4;tip.style.left=l+'px';tip.style.top=Math.max(4,Math.min(py-h/2,box.clientHeight-h-4))+'px'}
function axisTag(x,y,txt,bg,fg,x0,w){x.fillStyle=bg;x.fillRect(x0,y-8,w,16);x.fillStyle=fg;x.textAlign='left';x.textBaseline='middle';x.fillText(txt,x0+5,y+.5)}

/* ---------- equity chart ---------- */
const EQH=320;let EQ=null;
function drawEq(h){const c=$('c1');const [x,W,H]=setup(c,EQH);setup($('c1o'),EQH);$('t1').style.display='none';
 const pts=h.map(r=>({t:parseT(r[0]),b:+r[1],k:+r[2]})).filter(p=>isFinite(p.t));
 if(pts.length<2){x.fillStyle=C.mut;x.textAlign='center';x.textBaseline='middle';x.fillText('The chart fills in automatically every hour. Not enough data yet.',W/2,H/2);EQ=null;return}
 let mn=Infinity,mx=-Infinity;pts.forEach(p=>{mn=Math.min(mn,p.b,p.k);mx=Math.max(mx,p.b,p.k)});
 if(mx-mn<1){mn-=50;mx+=50}const pad=(mx-mn)*.1;mn-=pad;mx+=pad;
 const {out:yt,st}=ticksOf(mn,mx,5),dec=st<1?2:0,fa=v=>'$'+nf(dec,dec).format(v),last=pts[pts.length-1];
 const R=Math.ceil(Math.max(...yt.map(v=>x.measureText(fa(v)).width),x.measureText(usd(last.b)).width,x.measureText(usd(last.k)).width))+16;
 const L=14,T=10,B=26,pw=W-L-R,ph=H-T-B,t0=pts[0].t,t1=last.t,span=Math.max(t1-t0,1);
 const X=t=>L+(t-t0)/span*pw,Y=v=>T+(mx-v)/(mx-mn)*ph;
 x.lineWidth=1;x.strokeStyle=C.grid;x.fillStyle=C.mut;x.textBaseline='middle';x.textAlign='left';
 yt.forEach(v=>{const y=Math.round(Y(v))+.5;x.beginPath();x.moveTo(L,y);x.lineTo(L+pw,y);x.stroke();x.fillText(fa(v),L+pw+8,y)});
 const n=Math.max(2,Math.floor(pw/130)),fx=span<3*864e5?DTX:DTD;x.textBaseline='top';
 for(let i=0;i<=n;i++){const t=t0+span*i/n,xx=Math.round(X(t))+.5;x.strokeStyle=C.grid;x.beginPath();x.moveTo(xx,T);x.lineTo(xx,T+ph);x.stroke();
  x.fillStyle=C.mut;x.textAlign=i==0?'left':i==n?'right':'center';x.fillText(fx.format(t),xx,T+ph+8)}
 const path=k=>{x.beginPath();pts.forEach((p,i)=>i?x.lineTo(X(p.t),Y(p[k])):x.moveTo(X(p.t),Y(p[k])))};
 x.lineJoin='round';x.setLineDash([4,4]);x.strokeStyle=C.bench;x.lineWidth=1.5;path('k');x.stroke();x.setLineDash([]);
 const g=x.createLinearGradient(0,T,0,T+ph);g.addColorStop(0,'rgba(240,185,11,.22)');g.addColorStop(1,'rgba(240,185,11,0)');
 path('b');x.lineTo(X(t1),T+ph);x.lineTo(X(t0),T+ph);x.closePath();x.fillStyle=g;x.fill();
 path('b');x.strokeStyle=C.acc;x.lineWidth=2;x.stroke();
 let yb=Y(last.b),yk=Y(last.k);if(Math.abs(yb-yk)<17){if(yk>=yb)yk=yb+17;else yk=yb-17}
 axisTag(x,yk,usd(last.k),'#474d57','#eaecef',L+pw+2,R-2);axisTag(x,yb,usd(last.b),C.acc,'#0b0e11',L+pw+2,R-2);
 EQ={pts,X,Y,T,ph}}
function hoverEq(e){if(!EQ)return;const o=$('c1o'),mx=e.clientX-o.getBoundingClientRect().left,{pts,X,Y,T,ph}=EQ;
 let bi=0,bd=Infinity;pts.forEach((p,i)=>{const d=Math.abs(X(p.t)-mx);if(d<bd){bd=d;bi=i}});
 const p=pts[bi],px=Math.round(X(p.t))+.5,[x]=setup(o,EQH);
 x.strokeStyle='rgba(234,236,239,.35)';x.setLineDash([3,3]);x.beginPath();x.moveTo(px,T);x.lineTo(px,T+ph);x.stroke();x.setLineDash([]);
 [[p.k,C.bench],[p.b,C.acc]].forEach(([v,col])=>{x.beginPath();x.arc(px,Y(v),4,0,7);x.fillStyle=col;x.fill();x.lineWidth=2;x.strokeStyle='#161a1e';x.stroke()});
 const d=p.b/p.k-1;
 showTip($('t1'),`<div class=t>${DT.format(p.t)}</div><div class=k><span style="color:${C.acc}">Bot</span><b>${usd(p.b)}</b></div><div class=k><span class=m>BTC buy &amp; hold</span><b>${usd(p.k)}</b></div><div class=k><span class=m>Difference</span><b class=${cl(d)}>${pct(d)}</b></div>`,px,Y(p.b)+6)}
function leave(o,t){const c=$(o),x=c.getContext('2d');x.setTransform(1,0,0,1,0,0);x.clearRect(0,0,c.width,c.height);$(t).style.display='none'}

/* ---------- monthly bars ---------- */
const BRH=210;let BR=null;
function drawBars(m){const c=$('c2');const [x,W,H]=setup(c,m&&m.length?BRH:1);setup($('c2o'),m&&m.length?BRH:1);$('t2').style.display='none';BR=null;if(!m||!m.length)return;
 const lim=Math.max(...m.map(v=>Math.abs(v[1])),.01)*1.08,{out:yt,st}=ticksOf(-lim,lim,4),d=st*100<1?1:0,fa=v=>(v>0?'+':'')+nf(d,d).format(v*100)+'%';
 const R=Math.ceil(Math.max(...yt.map(v=>x.measureText(fa(v)).width)))+16,L=14,T=8,B=24,pw=W-L-R,ph=H-T-B,bw=pw/m.length,Y=v=>T+(lim-v)/(2*lim)*ph;
 x.lineWidth=1;x.textBaseline='middle';x.textAlign='left';
 yt.forEach(v=>{const y=Math.round(Y(v))+.5;x.strokeStyle=v===0?'#474d57':C.grid;x.beginPath();x.moveTo(L,y);x.lineTo(L+pw,y);x.stroke();x.fillStyle=C.mut;x.fillText(fa(v),L+pw+8,y)});
 const gap=bw>3?1:0;m.forEach((v,i)=>{const y0=Y(0),y1=Y(v[1]);x.fillStyle=v[1]>=0?C.up:C.dn;x.fillRect(L+i*bw,Math.min(y0,y1),Math.max(bw-gap,1),Math.max(Math.abs(y1-y0),v[1]?1:0))});
 const every=Math.max(1,Math.ceil(40/(bw*12)));x.fillStyle=C.mut;x.textBaseline='top';x.textAlign='center';
 m.forEach((v,i)=>{const [yy,mm]=v[0].split('-');if(mm==='01'&&(+yy)%every===0)x.fillText(yy,L+i*bw+bw/2,T+ph+8)});
 BR={m,L,T,pw,ph,bw,Y}}
function hoverBars(e){if(!BR)return;const o=$('c2o'),mx=e.clientX-o.getBoundingClientRect().left,{m,L,T,ph,bw,Y}=BR,i=Math.floor((mx-L)/bw);
 const [x]=setup(o,BRH);if(i<0||i>=m.length){$('t2').style.display='none';return}
 x.fillStyle='rgba(234,236,239,.08)';x.fillRect(L+i*bw-1,T,bw+1,ph);
 const [yy,mm]=m[i][0].split('-'),v=m[i][1];
 showTip($('t2'),`<div class=t>${MO[+mm-1]} ${yy}</div><div class=k><span class=m>Return</span><b class=${cl(v)}>${pct(v)}</b></div>`,L+i*bw+bw/2,Y(v))}

/* ---------- ticker ---------- */
const FIRST={},PREV={},DIR={};
function renderTick(live){const box=$('tick'),note=$('tkNote');
 Object.entries(live).forEach(([a,v])=>{let el=$('tk-'+a);
  if(!el){el=document.createElement('div');el.className='tk';el.id='tk-'+a;el.innerHTML=`<span class=s>${esc(a)}<i> / USD</i></span><span class=p></span><span class=c></span>`;box.insertBefore(el,note)}
  if(FIRST[a]==null)FIRST[a]=v;
  if(PREV[a]!=null&&v!==PREV[a])DIR[a]=v>PREV[a]?'g':'r';PREV[a]=v;
  const ch=v/FIRST[a]-1,p=el.querySelector('.p'),c=el.querySelector('.c');
  p.textContent='$'+fmtPx(v);p.className='p '+(DIR[a]||'');c.textContent=pct(ch);c.className='c '+(Math.abs(ch)<1e-9?'m':cl(ch))})}

/* ---------- log ---------- */
let lastLog=null;
function renderLog(t){if(t===lastLog)return;lastLog=t;const lg=$('lg'),bottom=lg.scrollTop+lg.clientHeight>=lg.scrollHeight-5;
 lg.innerHTML=t.split('\n').map(l=>{const m=l.match(/^(\d{4}-\d\d-\d\d \d\d:\d\d UTC)(.*)$/),ts=m?m[1]:'',body=m?m[2]:l;
  const k=/ERROR|error|failed/.test(body)?'e':/\bBUY\b/.test(body)?'b':/\bSELL\b/.test(body)?'s':/RESET|Mode switched|stopped|started|Autostart/.test(body)?'h':'';
  return (ts?`<span class=ts>${esc(ts)}</span>`:'')+(k?`<span class=${k}>${esc(body)}</span>`:esc(body))}).join('\n');
 if(bottom||lg.dataset.init!=='1'){lg.scrollTop=lg.scrollHeight;lg.dataset.init='1'}}

/* ---------- main render ---------- */
let S=null,R=null,resLoaded=0,btKey='',liveT=null;
function tickAgo(){if(!liveT){$('ago').textContent='-';return}const s=Math.max(0,Math.round((Date.now()-Date.parse(liveT))/1000));$('ago').textContent=s<60?s+'s ago':Math.floor(s/60)+'m ago'}
function setOffline(){$('alive').textContent='Bot not responding - start it again';$('dot').classList.add('off')}
function renderRep(R){
 if(!R.length){$('rep').innerHTML='<div class=empty>No data yet.</div>';return}
 const D=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric'});
 const done=R.filter(r=>r.final),cur=R[R.length-1],show=cur.final?cur:(done.length&&cur.days<3?done[done.length-1]:cur);
 const fin=show.final,end=new Date(show.end);
 $('repH').textContent=fin?`30-day results${R.length>1?' (period '+show.n+')':''}`:`Results so far - day ${show.days} of 30`;
 $('repB').innerHTML=fin?'<span class="rbadge fin">FINAL</span>':'<span class="rbadge run">RUNNING</span>';
 $('repMeta').textContent=D.format(new Date(show.start))+' - '+D.format(new Date(+end-864e5))+(fin?'':' (final report '+D.format(end)+')');
 const opt=v=>v==null?dash:`<span class=${cl(v)}>${pct(v)}</span>`,u=v=>v==null?dash:`<span class=${cl(v)}>${usd(v)}</span>`;
 const cells=[
  ['Starting balance (period)',usd(show.eq_start),''],
  [(fin?'Ending':'Current')+' equity',usd(show.eq_end),''],
  ['vs BTC buy & hold',opt(show.ret-show.bench_ret),'BTC '+pct(show.bench_ret)],
  ['Max drawdown',`<span class=r>${pct(show.max_dd)}</span>`,'deepest fall from a peak'],
  ['Trades opened / closed',show.opens+' / '+show.closes,show.stops?show.stops+' hit stop-loss':'0 hit stop-loss'],
  ['Win rate (closed positions)',show.win_rate==null?dash:Math.round(show.win_rate*100)+'%',show.wins+' wins, '+show.losses+' losses'],
  ['Realized PnL',u(show.realized),'from positions already closed'],
  ['Best / worst day',(show.best_day==null?dash:opt(show.best_day))+' / '+(show.worst_day==null?dash:opt(show.worst_day)),'daily equity change']];
 let html=`<div class=rhero><div><div class=lbl>${fin?'Result':'So far'}</div><div class="big ${cl(show.ret)}">${pct(show.ret)}</div></div><div><div class=lbl>Profit/loss</div><div class="big ${cl(show.pnl)}" style="font-size:22px">${usd(show.pnl)}</div></div></div>`+
  '<div class=rgrid>'+cells.map(c=>`<div class=rc><div class=l>${c[0]}</div><div class=v>${c[1]}</div><div class=sub>${c[2]}</div></div>`).join('')+'</div>';
 const pa=Object.entries(show.per_asset||{});
 if(pa.length) html+='<div class=rsub>Per asset</div><div class=tw><table><thead><tr><th class=l>Asset<th>Positions closed<th>Realized PnL'+(fin?'':'<th>Open PnL now<th>Total')+'</tr></thead><tbody>'+
  pa.map(([a,d])=>{const o=d.open||0;return `<tr><td class=l>${coin(a)}<td>${d.closes}<td>${u(d.realized)}`+(fin?'':`<td>${d.open==null?dash:u(o)}<td>${u(d.realized+o)}`)+'</tr>'}).join('')+'</tbody></table></div>';
 if(done.length) html+='<div class=rsub style="margin-top:10px">History per 30 days</div><div class=tw><table><thead><tr><th class=l>Period<th>Dates<th>Return<th>Profit/loss<th>vs BTC<th>Drawdown<th>Trades<th>Win rate</tr></thead><tbody>'+
  done.map(r=>`<tr><td class=l>Period ${r.n}<td class=m>${D.format(new Date(r.start))} - ${D.format(new Date(+new Date(r.end)-864e5))}<td>${opt(r.ret)}<td>${u(r.pnl)}<td>${opt(r.ret-r.bench_ret)}<td class=r>${pct(r.max_dd)}<td>${r.opens}/${r.closes}<td>${r.win_rate==null?dash:Math.round(r.win_rate*100)+'%'}</tr>`).join('')+'</tbody></table></div>';
 if(!fin) html+=`<div class=rnote>Numbers can still change until day 30. Open positions are valued at the current price.</div>`;
 $('rep').innerHTML=html}
function render(s){
 $('dot').classList.remove('off');$('alive').textContent='Bot running';liveT=s.live_t;tickAgo();
 $('nxt').textContent=DTN.format(new Date(s.next_signal));
 $('auto').checked=s.autostart;
 $('phone').innerHTML=s.phone_url?('Open on phone: <b>'+s.phone_url+'</b>'):'';
 const mt=$('modeTag');mt.className='mode '+(s.allow_short?'fut':'spot');mt.textContent=s.allow_short?'FUTURES MODE: BUY & SELL':'SPOT MODE: BUY ONLY';
 const mb=$('modeBtn');mb.disabled=false;$('modeTxt').textContent=s.allow_short?'Switch to Spot (Buy only)':'Switch to Futures (Buy & Sell)';
 mb.dataset.q=s.allow_short?'Switch to Spot mode? All SELL positions will be closed.':'Switch to Futures mode (Buy & Sell)? The bot will re-select strategies and immediately open BUY/SELL positions.';
 $('banner').style.display=s.job.running?'flex':'none';$('bannerTxt').textContent=s.job.running?('Running: '+s.job.step+'... (can take a few minutes, see Bot activity)'):'';$('jobBtn').disabled=s.job.running;
 renderTick(s.live);
 const eq=s.equity,ret=eq/s.start_cash-1,h=s.equity_hist,bench=h.length?h[h.length-1][2]:s.start_cash,opn=s.positions.filter(p=>p.side!='FLAT');
 const nb=opn.filter(p=>p.side=='BUY').length,ns=opn.length-nb;
 $('k1').textContent=usd(eq);$('k1s').textContent='Starting balance '+usd(s.start_cash);
 $('k2').innerHTML=`<span class=${cl(ret)}>${pct(ret)}</span>`;$('k2s').innerHTML=`PnL <span class=${cl(eq-s.start_cash)}>${usd(eq-s.start_cash)}</span>`;
 $('k3').innerHTML=`<span class=${cl(eq-bench)}>${pct(eq/bench-1)}</span>`;$('k3s').textContent='BTC buy & hold '+usd(bench);
 $('k5').textContent=opn.length+' / '+s.positions.length;$('k5s').innerHTML=`<span class=g>${nb} BUY</span> &middot; <span class=r>${ns} SELL</span>`;
 renderRep(s.reports||[]);
 const pd_=Math.floor((s.days-1)/30)+1,dd_=((s.days-1)%30)+1;$('k4').innerHTML=dd_+' / 30'+(pd_>1?` <span class=m style="font-size:12px;font-weight:500">period ${pd_}</span>`:'');$('k4p').style.width=Math.min(100,dd_/30*100)+'%';
 if(h.length){$('lvB').textContent=usd(h[h.length-1][1]);$('lvK').textContent=usd(h[h.length-1][2])}
 drawEq(h);
 let upnl=0;
 $('pos').innerHTML='<table><thead><tr><th>Asset<th class=l>Position<th>Size<th>Value<th>Entry price<th>Live price<th>Open PnL<th>PnL %<th class=l>This month\'s strategy</tr></thead><tbody>'+s.positions.map(p=>{
  const fl=p.side=='FLAT',u=p.price?Math.abs(p.value)/p.price:0;if(!fl)upnl+=p.upnl;
  return `<tr><td>${coin(p.asset)}<td class=l><span class="tag ${p.side}">${p.side}</span><td>${fl?dash:fmtU(u)+' <span class=m>'+esc(p.asset)+'</span>'}<td>${fl?dash:usd(Math.abs(p.value))}`+
   `<td>${p.entry?'$'+fmtPx(p.entry):dash}<td>${p.price?'$'+fmtPx(p.price):dash}<td class=${fl?'m':cl(p.upnl)}>${fl?'-':usd(p.upnl)}<td class=${fl?'m':cl(p.upnl)}>${fl?'-':pct(p.upnl_pct)}<td class="l strat" title="${esc(p.strategy)}">${esc(p.strategy)}</tr>`}).join('')+'</tbody></table>';
 $('posMeta').innerHTML=`<span class=g>${nb} BUY</span><span class=r>${ns} SELL</span><span>${s.positions.length-opn.length} FLAT</span>`;
 $('posFoot').innerHTML=`<span>Cash <b>${usd(s.cash)}</b></span><span>Open PnL <b class=${cl(upnl)}>${usd(upnl)}</b></span><span>Realized PnL <b class=${cl(s.realized)}>${usd(s.realized)}</b></span><span>Total trades <b>${N0.format(s.trades.length)}</b></span>`;
 $('trMeta').innerHTML=s.trades.length?`<span>${N0.format(s.trades.length)} trades</span><span>${s.trades.length>40?'showing last 40':''}</span>`:'';
 $('tr').innerHTML=!s.trades.length?'<div class=empty>No trades yet. Positions are opened at the signal check.</div>':'<table><thead><tr><th>Time<th class=l>Asset<th class=l>Action<th>Price<th>Value<th>Realized PnL<th class=l>Reason</tr></thead><tbody>'+s.trades.slice(-40).reverse().map(t=>{
  const sd=t.action.includes('BUY')?'BUY':t.action.includes('SELL')?'SELL':'FLAT',out=/^(CLOSE|REDUCE)/.test(t.action),tc=sd=='FLAT'?'FLAT':out?'o-'+sd:sd;
  return `<tr><td class=m>${DT.format(parseT(t.time))}<td class=l>${coin(t.asset)}<td class=l><span class="tag ${tc}">${esc(t.action)}</span><td>$${fmtPx(t.price)}<td>${usd(t.usd)}<td class=${t.pnl==null?'m':cl(t.pnl)}>${t.pnl==null?'-':usd(t.pnl)}<td class="l strat" title="${esc(t.why)}">${esc(t.why)}</tr>`}).join('')+'</tbody></table>';
 renderLog(s.log)}
function renderBT(force){if(!S)return;const mode=(S.allow_short?'long_short':'long_only')+(R&&R.portfolio&&R.portfolio[(S.allow_short?'long_short':'long_only')+'_risk']?'_risk':''),key=resLoaded+'|'+mode+'|'+$('c2w').clientWidth;if(!force&&key===btKey)return;btKey=key;
 if(!R||!R.portfolio){drawBars([]);return}
 const P=R.portfolio,rk=R.risk||{},rl=' + SL '+N0.format((rk.stop_loss||0)*100)+'% + vol '+N0.format((rk.portfolio_vol_target||0)*100)+'%',n={long_only:'Spot (Buy only), no safeguards',long_short:'Futures (Buy & Sell), no safeguards',long_only_risk:'Spot'+rl,long_short_risk:'Futures'+rl,buy_hold:'Buy & hold (benchmark)'};
 $('btMeta').innerHTML=`<span>Period <b>${esc(P.long_only.start)}</b> to <b>${esc(P.long_only.end)}</b></span><span>Cost <b>${N2.format(R.cost_per_side*100)}%</b>/side</span>`;
 $('bt').innerHTML=`<div class=btinfo>Bot mode: <b>${n[mode]}</b></div><div class=tw><table><thead><tr><th>Mode<th>CAGR<th>Sharpe<th>Max drawdown<th>Profitable months<th>Trend line/month<th>Worst month</tr></thead><tbody>`+
  Object.entries(P).map(([k,m])=>`<tr${k==mode?' class=act':''}><td>${n[k]||esc(k)}${k==mode?'<span class=mini>ACTIVE</span>':''}<td class=${cl(m.cagr)}>${pct(m.cagr)}<td>${N2.format(m.sharpe)}<td class=r>${pct(m.maxdd)}<td>${N0.format(m.pos_months*100)}%<td class=${cl(m.trend_per_month)}>${pct(m.trend_per_month)}<td class=r>${pct(m.worst_month)}</tr>`).join('')+'</tbody></table></div>';
 drawBars(P[mode].monthly);$('c2l').textContent='Monthly return ('+n[mode]+'). Green = profitable month, red = loss. Hover over a bar for details.'}
async function load(){let s;try{s=await (await fetch('/api/status')).json()}catch(e){setOffline();return}
 S=s;render(s);
 if(s.results_mtime!==resLoaded){try{R=await (await fetch('/api/results')).json();resLoaded=s.results_mtime}catch(e){}}
 renderBT()}
$('c1o').addEventListener('pointermove',hoverEq);$('c1o').addEventListener('pointerleave',()=>leave('c1o','t1'));
$('c2o').addEventListener('pointermove',hoverBars);$('c2o').addEventListener('pointerleave',()=>leave('c2o','t2'));
let rz;window.addEventListener('resize',()=>{clearTimeout(rz);rz=setTimeout(()=>{if(S){drawEq(S.equity_hist);renderBT(true)}},150)});
load();setInterval(load,5000);setInterval(tickAgo,1000);
</script></body></html>"""

@app.get("/")
def index(): return render_template_string(PAGE)

def _ts(text):
    try:
        if "T" in text:
            return dt.datetime.strptime(text.replace("Z", ""), "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def period_reports(s, live_eq, live_bench, live_upnl):
    """One report per 30-day block since the last reset. The running block is marked final=False."""
    start = dt.datetime.fromisoformat(s["start"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=dt.timezone.utc)
    hist = [(t, float(r[1]), float(r[2]) if len(r) > 2 else None) for r in s["equity_hist"] if (t := _ts(r[0]))]
    trades = [(t, x) for x in s["trades"] if (t := _ts(x["time"]))]
    n, out, k = now(), [], 0
    while True:
        a = start + dt.timedelta(days=30 * k)
        b = a + dt.timedelta(days=30)
        if a > n:
            break
        final = n >= b
        before = [h for h in hist if h[0] < a]
        inside = [h for h in hist if a <= h[0] < b]
        eq0 = s["start_cash"] if k == 0 or not before else before[-1][1]
        bm0 = s["start_cash"] if k == 0 or not before else (before[-1][2] or s["start_cash"])
        if final:
            eq1 = inside[-1][1] if inside else eq0
            bm1 = (inside[-1][2] if inside and inside[-1][2] else bm0)
        else:
            eq1, bm1 = live_eq, live_bench
        series = [eq0] + [h[1] for h in inside] + ([] if final else [live_eq])
        peak, mdd = series[0], 0.0
        for v in series:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1 if peak else 0)
        days = {}
        for h in inside:
            days[h[0].date()] = h[1]
        dv = list(days.values())
        dchg = [dv[i] / dv[i - 1] - 1 for i in range(1, len(dv)) if dv[i - 1]]
        tw = [x for t, x in trades if a <= t < b]
        closes = [x for x in tw if x.get("pnl") is not None]
        wins = [x for x in closes if x["pnl"] > 0]
        per = {}
        for x in closes:
            per.setdefault(x["asset"], {"realized": 0.0, "closes": 0})
            per[x["asset"]]["realized"] += x["pnl"]
            per[x["asset"]]["closes"] += 1
        if not final:
            for asset, u in live_upnl.items():
                per.setdefault(asset, {"realized": 0.0, "closes": 0})["open"] = round(u, 2)
        out.append({
            "n": k + 1, "final": final, "start": a.isoformat(), "end": b.isoformat(),
            "days": min(30, (min(n, b) - a).days + (0 if final else 1)),
            "eq_start": round(eq0, 2), "eq_end": round(eq1, 2), "pnl": round(eq1 - eq0, 2),
            "ret": (eq1 / eq0 - 1) if eq0 else 0, "bench_ret": (bm1 / bm0 - 1) if bm0 else 0,
            "max_dd": mdd, "best_day": max(dchg) if dchg else None, "worst_day": min(dchg) if dchg else None,
            "opens": sum(1 for x in tw if x["action"].startswith("OPEN")), "closes": len(closes),
            "wins": len(wins), "losses": len(closes) - len(wins),
            "win_rate": (len(wins) / len(closes)) if closes else None,
            "realized": round(sum(x["pnl"] for x in closes), 2),
            "stops": sum(1 for x in tw if "STOP LOSS" in (x.get("why") or "")),
            "best_trade": max((x["pnl"] for x in closes), default=None),
            "worst_trade": min((x["pnl"] for x in closes), default=None),
            "per_asset": {a_: {kk: round(vv, 2) if isinstance(vv, float) else vv for kk, vv in d.items()} for a_, d in sorted(per.items())},
        })
        k += 1
    return out


@app.get("/api/status")
def status():
    c, s = cfg(), load_state()
    positions = []
    for a, p in s["pos"].items():
        px = px_of(s, a); upnl = (px - p["entry"]) * p["units"] if p["units"] else 0.0
        positions.append(dict(asset=a, side=side(p["units"]), value=p["units"] * px, entry=p["entry"], price=px, upnl=upnl,
                              upnl_pct=upnl / abs(p["units"] * p["entry"]) if p["units"] and p["entry"] else 0.0,
                              strategy=(lambda x: f"{x['strategy']} {x['params']}" if x else "-")(s["sel"].get(a))))
    eq = equity(s)
    hist = list(s["equity_hist"])
    if s["bench_btc"] and LIVE["px"].get("BTC"):
        hist.append([now().strftime("%Y-%m-%dT%H:%MZ"), round(eq, 2), round(s["start_cash"] * LIVE["px"]["BTC"] / s["bench_btc"], 2)])
    n = now(); nxt = n.replace(hour=c["run_hour_utc"], minute=0, second=0, microsecond=0)
    if nxt <= n or s["last_signal_date"] == n.date().isoformat(): nxt += dt.timedelta(days=1)
    sf = startup_file()
    lg = LOG.read_text(encoding="utf-8").splitlines()[-60:] if LOG.exists() else []
    return jsonify(start_cash=s["start_cash"], cash=s["cash"], equity=eq, realized=s["realized"], positions=positions,
                   trades=s["trades"], equity_hist=hist, reports=period_reports(s, eq, (hist[-1][2] if hist and len(hist[-1]) > 2 else s['start_cash']), {p['asset']: p['upnl'] for p in positions if p['side'] != 'FLAT'}), days=(n - dt.datetime.fromisoformat(s["start"])).days + 1,
                   live={a: v for a, v in LIVE["px"].items()}, live_t=LIVE["t"], next_signal=nxt.isoformat(),
                   allow_short=c["allow_short"], job=JOB, phone_url=(f"http://{lan_ip()}:{os.environ.get('PORT', '5000')}" if c.get("phone_access") and not os.environ.get("HOST") else None), autostart=bool(sf and sf.exists()),
                   results_mtime=RES.stat().st_mtime if RES.exists() else 0, log="\n".join(lg))

@app.get("/api/results")
def results(): return jsonify(json.loads(RES.read_text()) if RES.exists() else {})

@app.post("/api/run")
def run(): threading.Thread(target=run_signals, daemon=True).start(); return jsonify(ok=True)

@app.post("/api/job")
def job(): threading.Thread(target=run_job, daemon=True).start(); return jsonify(ok=True)

@app.post("/api/mode")
def mode():
    with lock:
        c = cfg(); c["allow_short"] = not c["allow_short"]; CFG.write_text(json.dumps(c, indent=2))
        log("Mode switched to " + ("FUTURES (Buy & Sell)" if c["allow_short"] else "SPOT (Buy only)"))
    threading.Thread(target=run_signals, kwargs={"force_reselect": True}, daemon=True).start(); return jsonify(ok=True)

@app.post("/api/reset")
def reset():
    with lock: save(new_state()); log("RESET: paper trading restarted from the starting balance")
    threading.Thread(target=run_signals, daemon=True).start(); return jsonify(ok=True)

@app.post("/api/autostart")
def autostart():
    sf = startup_file()
    if not sf: return jsonify(ok=False)
    if request.get_json(force=True).get("on"):
        sf.write_text(launcher_vbs(open_browser=False)); log("Autostart on: the bot starts automatically at Windows login")
    elif sf.exists():
        sf.unlink(); log("Autostart off")
    return jsonify(ok=True)

@app.post("/api/stop")
def stop():
    log("Bot stopped from the dashboard")
    threading.Timer(0.5, lambda: os._exit(0)).start(); return jsonify(ok=True)

def single_instance():
    """Lock so only ONE bot runs. A second instance exits immediately."""
    import socket
    for _ in range(10):                                  # give an old instance time to shut down (e.g. killed by Trading AI.vbs)
        k = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"): k.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            k.bind(("127.0.0.1", 5099)); k.listen(1); return k
        except OSError:
            k.close(); time.sleep(1)
    return None

if __name__ == "__main__":
    _INSTANCE_LOCK = single_instance()
    if _INSTANCE_LOCK is None:
        log("The bot is already running in another process. Second instance cancelled (prevents double orders).")
        sys.exit(0)
    if not STATE.exists(): save(new_state()); log(f"Paper trading started, balance ${cfg()['start_usd']:,}")
    log("Bot started (no window). Dashboard: http://127.0.0.1:5000")
    threading.Thread(target=live_prices, daemon=True).start()
    st = load_state()
    if st["sel"] and any(v.get("short") != cfg()["allow_short"] for v in st["sel"].values()):
        threading.Thread(target=run_signals, kwargs={"force_reselect": True}, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    if not RES.exists() or not any((ROOT / "data").glob("*.csv")):
        threading.Thread(target=run_job, daemon=True).start()
    import logging; logging.getLogger("werkzeug").setLevel(logging.ERROR)
    if cfg().get("phone_access") and not dash_password(): log("phone_access needs dashboard_password in config.json; phone access disabled")
    host = os.environ.get("HOST") or ("0.0.0.0" if cfg().get("phone_access") and dash_password() else "127.0.0.1")
    if host == "0.0.0.0": log(f"Phone access on: http://{lan_ip()}:5000 (password in config.json)")
    app.run(host=host, port=int(os.environ.get("PORT", "5000")))

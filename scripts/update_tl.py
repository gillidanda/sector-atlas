#!/usr/bin/env python3
"""TraderLion growth scanner (rules from The Trader's Handbook, Moglen et al.) -> tl.js

Runs every stock on the site through the book's gates, after the close:
  1. Market cycle  - Nifty 50 vs its 21 EMA (ON / OFF, day count, phase) + breadth.
  2. TIGERS        - Theme, Innovation, Growth, Edges, Relative strength, Setup.
                     Innovation can't be judged from data: it is left for you ("?").
                     A stock passes with 4 or more of the 6, and E and S must both pass.
  3. Setup         - base breakout (first 1-3 bases), launch pad, gapper, key MA pullback.
  4. Entry tactic  - pivot (buy point) and logical stop. No position sizing.
Plus the SNIPE specialist scans: HV1, 5%+ gap-ups, strong closes on Nifty down days.

Candles: the Dhan history cached by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl), Yahoo
for anything missing, and the newest days from nse-data/*.csv files.

Run:  python scripts/update_tl.py   (after update_perf.py)
"""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tl.js"
OHLC_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"

MIN_BARS = 150
MIN_ADR = 3.0          # % average daily range, last 20 days
MIN_VALUE = 2e7        # Rs 2 crore median daily traded value, last 20 days
MIN_PRICE = 10
NSE_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}


def log(m):
    print(m, flush=True)


# ------------------------------------------------------------------ inputs
def load_sectors():
    txt = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA(?:_ALL)?=(\[.*?\]);\s*(?:let DATA=DATA_ALL;\s*)?const CAPN", txt, re.S)
    data = json.loads(m.group(1))
    out = {}
    for sec in data:
        for sub in sec["s"]:
            for t in sub["x"]:
                out[t[0]] = (sec["n"], sub["n"])
    return out


def load_fund():
    try:
        return json.loads((ROOT / "data" / "fund.json").read_text())
    except Exception:
        return {}


def yahoo(symbols):
    """Fallback candles from Yahoo for stocks Dhan did not return."""
    out = {}
    try:
        import yfinance as yf
    except Exception:
        return out
    for i in range(0, len(symbols), 150):
        chunk = symbols[i:i + 150]
        try:
            df = yf.download([s + ".NS" for s in chunk], period="14mo", interval="1d", auto_adjust=True,
                             group_by="ticker", threads=True, progress=False)
        except Exception as e:
            log(f"Yahoo batch failed: {e}")
            continue
        for s in chunk:
            try:
                x = (df[s + ".NS"] if len(chunk) > 1 else df)[["Open", "High", "Low", "Close", "Volume"]]
            except KeyError:
                continue
            x = x.dropna(subset=["Open", "High", "Low", "Close"])
            if len(x):
                x = x.copy()
                x.columns = ["o", "h", "l", "c", "v"]
                x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
                out[s] = x
    return out


def nse_days(tickers):
    """{date: {ticker: (o,h,l,c,v)}} from nse-data/*.csv (Dhan snapshots first, NSE bhavcopy overrides)."""
    want, out = set(tickers), {}
    for f in sorted((ROOT / "nse-data").glob("*.csv")):
        try:
            df = pd.read_csv(f, skipinitialspace=True, dtype=str)
            df.columns = [c.strip() for c in df.columns]
            df = df.apply(lambda c: c.str.strip())
            df = df[df["SERIES"].isin(NSE_SERIES) & df["SYMBOL"].isin(want)]
            num = lambda v: float(v) if v not in (None, "", "-") and pd.notna(v) else np.nan
            for r in df.to_dict("records"):
                d = pd.to_datetime(r["DATE1"], format="%d-%b-%Y")
                c = num(r.get("CLOSE_PRICE"))
                if not c or np.isnan(c):
                    continue
                o, h, l = num(r.get("OPEN_PRICE")), num(r.get("HIGH_PRICE")), num(r.get("LOW_PRICE"))
                out.setdefault(d, {})[r["SYMBOL"]] = (o, h, l, c, num(r.get("TTL_TRD_QNTY")))
        except Exception as e:
            log(f"Skipping {f.name}: {e}")
    return out


def add_latest(bars, nse):
    """Append NSE / Dhan-snapshot days newer than the history (Dhan history can lag a day)."""
    for d in sorted(nse):
        for t, (o, h, l, c, v) in nse[d].items():
            x = bars.get(t)
            if x is None or not len(x) or d <= x.index[-1]:
                continue
            if x.index[-1] < d - pd.Timedelta(days=6):
                continue  # too big a gap to bridge safely
            prev = float(x["c"].iloc[-1])
            if prev > 0 and abs(c / prev - 1) > 0.25:
                continue  # probably a split the history has not caught yet
            if any(np.isnan(z) for z in (o, h, l)):
                o, h, l = prev, max(prev, c), min(prev, c)   # no candle: best guess from the close
            bars[t] = pd.concat([x, pd.DataFrame({"o": [o], "h": [h], "l": [l], "c": [c], "v": [v]}, index=[d])])


def nifty(as_of=None):
    """Nifty 50 daily candles: Dhan (index id 13) first, then Yahoo."""
    try:
        import requests
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import dhan_prices as dp
        cid = os.environ.get("DHAN_CLIENT_ID", "").strip()
        tok = None
        try:
            tok = dp.TOKEN_FILE.read_text().strip() or None
        except OSError:
            pass
        if cid and not tok:
            tok = dp.get_token(cid)
        if cid and tok:
            body = {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0,
                    "oi": False, "fromDate": (date.today() - timedelta(days=450)).isoformat(),
                    "toDate": (date.today() + timedelta(days=1)).isoformat()}
            r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, timeout=30,
                              headers={"access-token": tok, "client-id": cid, "Content-Type": "application/json"})
            j = r.json() if r.ok else {}
            if j.get("timestamp"):
                idx = (pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata")
                       .normalize().tz_localize(None))
                x = pd.DataFrame({"o": j["open"], "h": j["high"], "l": j["low"], "c": j["close"]}, index=idx, dtype=float)
                x = x[~x.index.duplicated(keep="last")].sort_index()
                # today's index close from Dhan's quote, if the history is a day behind
                try:
                    q = requests.post("https://api.dhan.co/v2/marketfeed/ohlc", json={"IDX_I": [13]}, timeout=30,
                                      headers={"access-token": tok, "client-id": cid, "Content-Type": "application/json"})
                    v = ((q.json().get("data") or {}).get("IDX_I") or {}).get("13") or {}
                    lp, o = v.get("last_price"), v.get("ohlc") or {}
                    if as_of is not None and x.index[-1] < as_of and lp:
                        x.loc[as_of] = [o.get("open") or lp, o.get("high") or lp, o.get("low") or lp, lp]
                    elif x.index[-1] < (as_of or x.index[-1]):
                        log(f"Nifty quote not usable: HTTP {q.status_code} {str(q.text)[:200]}")
                except Exception as e:
                    log(f"Nifty quote failed: {e}")
                log(f"Nifty from Dhan: {len(x)} days, last {x.index[-1].date()}")
                return x
    except Exception as e:
        log(f"Nifty from Dhan failed: {e}")
    try:
        import yfinance as yf
        df = yf.download("^NSEI", period="15mo", interval="1d", auto_adjust=False, progress=False)
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        x = df[["Open", "High", "Low", "Close"]].dropna()
        x.columns = ["o", "h", "l", "c"]
        x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
        log(f"Nifty from Yahoo: {len(x)} days")
        return x
    except Exception as e:
        log(f"Nifty from Yahoo failed: {e}")
    return None


# ------------------------------------------------------------------ helpers
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def sma(s, n):
    return s.rolling(n).mean()


def pct(a, b):
    return (a / b - 1) * 100 if b else np.nan


def r1(v, n=1):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), n)


# ------------------------------------------------------------------ layer 1: market cycle
def market_cycle(nx):
    c, l = nx["c"], nx["l"]
    e21 = ema(c, 21)
    on, start, below, hist = False, None, 0, []
    for i in range(len(c)):
        if c.iloc[i] > e21.iloc[i]:
            below = 0
            if not on:
                on, start = True, i
        else:
            below += 1
            if on and below >= 2 and i > 0 and c.iloc[i] < l.iloc[i - 1]:
                on, start = False, i
        hist.append(on)
    day = len(c) - start if start is not None else 0
    if not on:
        phase, act = "OFF", "Mostly cash. No new trades for beginners; build the watchlist from stocks showing relative strength."
    elif day <= 3:
        phase, act = "New cycle", "Best reward-to-risk of the cycle. Start small on the strongest leaders; add after the first trades work."
    elif day <= 6:
        phase, act = "Stress test", "Days 4-6 usually test a new cycle. Stops should be at breakeven or in profit."
    elif day <= 40:
        phase, act = "Established", "Normal exposure. Add as trades keep working."
    else:
        phase, act = "Late cycle", "Many weeks in: be stricter, add smaller, skip laggards only now breaking out."
    s10, s200 = sma(c, 10), sma(c, 200)
    last = float(c.iloc[-1])
    return {
        "on": on, "day": int(day), "phase": phase, "act": act,
        "close": r1(last, 2), "chg": r1(pct(last, c.iloc[-2])),
        "e21": r1(e21.iloc[-1], 2), "d21": r1(pct(last, e21.iloc[-1])),
        "st": bool(last > s10.iloc[-1] and s10.iloc[-1] > s10.iloc[-2]),
        "it": bool(last > e21.iloc[-1] and e21.iloc[-1] > e21.iloc[-2]),
        "lt": bool(len(c) >= 205 and last > s200.iloc[-1] and s200.iloc[-1] > s200.iloc[-5]),
        "asOf": c.index[-1].strftime("%Y-%m-%d"),
    }


# ------------------------------------------------------------------ per-stock work
def growth(f):
    """(sales YoY %, EPS YoY %, prior quarter passes 25%?) from data/fund.json, None if unknown."""
    if not f or not f.get("q"):
        return None, None, False
    q = f["q"]
    ds = sorted(q)
    def yoy(dk, key):
        d = pd.Timestamp(dk)
        prev = [k for k in ds if abs((pd.Timestamp(k) - (d - pd.DateOffset(years=1))).days) <= 20]
        if not prev:
            return None
        a, b = q[dk].get(key), q[prev[0]].get(key)
        if a is None or b is None or b <= 0:
            return None
        return (a / b - 1) * 100
    last = ds[-1]
    gs, ge = yoy(last, "s"), yoy(last, "e")
    prior = ds[-2] if len(ds) > 1 else None
    pp = False
    if prior:
        ps, pe = yoy(prior, "s"), yoy(prior, "e")
        pp = (ps is not None and ps >= 25) or (pe is not None and pe >= 25)
    return gs, ge, pp


def base_info(x, lookback=130):
    """Current base: from the highest high of the last `lookback` days to today."""
    h, l, c, v = x["h"], x["l"], x["c"], x["v"]
    w = h.iloc[-lookback:]
    i_hi = int(np.argmax(w.values))
    hi = float(w.iloc[i_hi])
    length = len(w) - 1 - i_hi          # days since the high
    seg = x.iloc[-(length + 1):] if length > 0 else x.iloc[-1:]
    lo = float(seg["l"].min())
    return hi, length, (hi - lo) / hi * 100 if hi else 0, seg


def base_count(x):
    """Bases in the current move: new highs after 25+ days without one and an 8%+ pullback,
    counted from the 12-month low."""
    h, l = x["h"].values, x["l"].values
    i0 = int(np.argmin(l[-260:])) + max(0, len(l) - 260)
    hi, hi_i, lo_since, n = h[i0], i0, l[i0], 0
    for i in range(i0 + 1, len(h)):
        if h[i] > hi:
            if i - hi_i >= 25 and (hi - lo_since) / hi >= 0.08:
                n += 1
            hi, hi_i, lo_since = h[i], i, l[i]
        else:
            lo_since = min(lo_since, l[i])
    return n


def analyse(t, x, nx, ndown):
    """Everything except the cross-sectional parts (RS rank, theme). None if not liquid."""
    o, h, l, c, v = x["o"], x["h"], x["l"], x["c"], x["v"].fillna(0)
    last, prev = float(c.iloc[-1]), float(c.iloc[-2])
    rng = (h - l).replace(0, np.nan)
    adr = float(((h / l - 1) * 100).iloc[-20:].mean())
    value = float((c * v).iloc[-20:].median())
    if not (np.isfinite(adr) and np.isfinite(value)) or last < MIN_PRICE or adr < MIN_ADR or value < MIN_VALUE:
        return None
    s10, e21, s50, e65, s200 = sma(c, 10), ema(c, 21), sma(c, 50), ema(c, 65), sma(c, 200)
    v50 = v.rolling(50).mean()
    cr = ((c - l) / rng).fillna(0.5)
    up = c > c.shift(1)
    L = lambda s: float(s.iloc[-1])
    has200 = len(c) >= 200 and np.isfinite(L(s200))

    # ---------- relative strength
    nc = nx["c"].reindex(c.index).ffill()
    rs = c / nc
    rs_e21 = ema(rs, 21)
    rs_hi = float(rs.iloc[-252:].max())
    rs_nh = bool(L(rs) >= rs_hi * 0.995)
    rs_up = bool(L(rs) > L(rs_e21) and L(rs_e21) > float(rs_e21.iloc[-6]))
    r3 = pct(last, float(c.iloc[-64])) if len(c) > 64 else np.nan
    # correction days: Nifty down 0.5%+ in the last 60 sessions
    sr = c.pct_change()
    dd = [d for d in ndown if d in sr.index]
    corr = float((sr.loc[dd] > nx["c"].pct_change().reindex(dd)).mean() * 100) if len(dd) >= 5 else None

    # ---------- edges
    edges = []
    hv_i = None
    for k in range(1, 11):          # HV1 in the last 10 sessions
        i = len(v) - k
        if i < 251:
            break
        if v.iloc[i] > v.iloc[i - 250:i].max() and up.iloc[i] and cr.iloc[i] > 0.4 and v.iloc[i] * c.iloc[i] >= 3e7:
            hv_i = i
            break
    if hv_i is not None:
        edges.append("HV1")
    if np.isfinite(L(v50)) and len(v50) > 25 and L(v50) > float(v50.iloc[-21]) * 1.20:
        edges.append("Rising volume")
    spikes = int(((v > 4 * v50.shift(1)) & up & (cr > 0.5)).iloc[-60:].sum())
    if spikes >= 2:
        edges.append("Volume spikes")
    tight = ((rng / c * 100 < 0.6 * adr) & (v < 0.75 * v50)).iloc[-10:].sum()
    if tight >= 3:
        edges.append("Tight & quiet")
    ma_hold = None
    for name, ma in (("21 EMA", e21), ("50 SMA", s50)):
        touch = ((l <= ma * 1.01) & (c >= ma)).iloc[-60:].sum()
        under = (c < ma).iloc[-60:].sum()
        if touch >= 2 and under <= 3 and last > L(ma):
            ma_hold = name
            break
    if ma_hold:
        edges.append("Holds " + ma_hold)
    # 30%+ run into a high made in the last 3 months, and still holding most of it
    hi63 = float(h.iloc[-63:].max())
    i_h = len(h) - 63 + int(np.argmax(h.iloc[-63:].values))
    lo_before = float(l.iloc[max(0, i_h - 63):i_h + 1].min())
    if pct(hi63, lo_before) >= 30 and last >= hi63 * 0.8:
        edges.append("Big prior move")
    gap = (o > h.shift(1)) & (o >= c.shift(1) * 1.04) & (v >= 1.5 * v50.shift(1))
    gaps6 = int(gap.iloc[-126:].sum())
    if gap.iloc[-60:].any() and gaps6 <= 2:
        edges.append("Early gap-up")
    if corr is not None and corr > 60:
        edges.append("RS in corrections")

    # ---------- setups and entry tactics
    hi, blen, depth, bseg = base_info(x)
    stage2 = bool(has200 and last > L(s50) > L(s200) and L(s200) >= float(s200.iloc[-21]))
    nb = base_count(x)
    setups = []   # (name, tactic, pivot, stop, note)
    reject = None

    # Base (5+ weeks), tightening, in a longer uptrend
    if stage2 and blen >= 25 and depth <= 35:
        half = len(bseg) // 2
        r_left = float(bseg["h"].iloc[:half].max() - bseg["l"].iloc[:half].min())
        r_right = float(bseg["h"].iloc[-10:].max() - bseg["l"].iloc[-10:].min())
        tightening = r_right < 0.6 * r_left
        heavy_down = int(((c < c.shift(1)) & (v > 1.5 * v50)).iloc[-len(bseg):].sum())
        bnum = nb + 1
        if bnum >= 4:
            reject = f"Late-stage base (#{bnum})"
        elif heavy_down >= 4 and not tightening:
            reject = "Wide, loose base with heavy-volume down days"
        else:
            sw = float(h.iloc[-11:-1].max())            # right-side swing high (consolidation pivot)
            stop = float(l.iloc[-5:].min())             # below the recent higher low
            if ma_hold == "21 EMA" or abs(pct(stop, L(e21))) < 2:
                stop = min(stop, L(e21) * 0.99)
            if last > hi * 0.999 and v.iloc[-1] >= 1.25 * v50.iloc[-1]:
                setups.append(("Base breakout", "Breakout today", hi, float(l.iloc[-1]), f"Base #{bnum}, {blen} days, {depth:.0f}% deep"))
            elif tightening and sw < hi and last < sw:
                setups.append(("Base", "Consolidation pivot", sw, stop, f"Base #{bnum}, {blen} days, {depth:.0f}% deep, tightening"))
            elif tightening:
                setups.append(("Base", "Base breakout pivot", hi, stop, f"Base #{bnum}, {blen} days, {depth:.0f}% deep, tightening"))

    # Launch pad: 10/21/50/65/200 averages bunched in a consolidation
    if has200:
        mas = [L(s10), L(e21), L(s50), L(e65), L(s200)]
        spread = (max(mas) - min(mas)) / last * 100
        r20 = pct(float(h.iloc[-20:].max()), float(l.iloc[-20:].min()))
        if spread <= 6 and r20 <= 18 and last >= min(mas) and last <= max(mas) * 1.05:
            setups.append(("Launch pad", "Consolidation pivot", float(h.iloc[-10:].max()),
                           min(float(l.iloc[-5:].min()), min(mas) * 0.99), f"Averages within {spread:.1f}%"))

    # Gapper: 5%+ gap on huge volume, first or second gap of the move
    g5 = (o >= c.shift(1) * 1.05) & (v >= 2 * v50.shift(1))
    if g5.iloc[-1] and gaps6 <= 2:
        setups.append(("Gapper", "Gapper day 1", float(h.iloc[-1]), float(l.iloc[-1]), f"Gap {pct(float(o.iloc[-1]), prev):.1f}% on {v.iloc[-1] / v50.iloc[-2]:.1f}x volume"))
    else:
        for k in (2, 3, 4):
            if len(g5) > k and g5.iloc[-k] and gaps6 <= 2:
                gd = len(c) - k
                glow, gclose = float(l.iloc[gd]), float(c.iloc[gd])
                if float(l.iloc[gd:].min()) >= glow:
                    piv = gclose if last < gclose else float(h.iloc[gd:].max())
                    setups.append(("Gapper", "Gapper HVC", piv, float(l.iloc[-1]) if last >= gclose else float(l.iloc[gd:].min()),
                                   f"Gapped {k - 1} day{'s' if k > 2 else ''} ago"))
                break

    # Key moving average pullback (stock that respects the average, quiet pullback)
    if stage2 and ma_hold:
        ma = e21 if ma_hold == "21 EMA" else s50
        if L(l) <= L(ma) * 1.015 and last >= L(ma) and v.iloc[-1] < v50.iloc[-1] and r3 > 0:
            setups.append(("MA pullback", ma_hold + " pullback", float(h.iloc[-1]), L(ma) * 0.99, "Quiet pullback to " + ma_hold))

    # Oops reversal: opened under yesterday's low, closed back above it
    if stage2 and o.iloc[-1] < l.iloc[-2] and last > l.iloc[-2] and cr.iloc[-1] > 0.5:
        setups.append(("Oops reversal", "Oops reversal", float(h.iloc[-1]), float(l.iloc[-1]), "Reclaimed yesterday's low"))

    best_setup = None
    for s in setups:
        name, tac, piv, stop, note = s
        if not (piv and stop and stop < piv):
            continue
        sd = (piv - stop) / piv * 100
        if sd > 8:          # no tight, logical stop -> no trade
            continue
        dp = pct(piv, last)  # % the price must rise to reach the pivot (negative = above it)
        cand = {"st": name, "tac": tac, "pv": round(piv, 2), "sl": round(stop, 2), "sd": round(sd, 1),
                "dp": round(dp, 1), "nt": note}
        if best_setup is None or abs(dp) < abs(best_setup["dp"]):
            best_setup = cand

    return {
        "s": t, "p": round(last, 2), "r": r1(pct(last, prev)), "adr": round(adr, 1), "tv": round(value / 1e7, 1),
        "r3": r3, "rsnh": rs_nh, "rsup": rs_up, "corr": r1(corr, 0), "ed": edges, "bc": nb + 1,
        "stage2": stage2, "set": best_setup, "rej": reject,
        "hv1": bool(hv_i == len(v) - 1), "gap": r1(pct(float(o.iloc[-1]), prev)),
        "volx": r1(v.iloc[-1] / v50.iloc[-2], 1) if np.isfinite(v50.iloc[-2]) and v50.iloc[-2] > 0 else None,
        "cr": r1(cr.iloc[-1] * 100, 0),
        "a21": bool(last > L(e21)), "a50": bool(last > L(s50)), "a200": bool(has200 and last > L(s200)),
    }


# ------------------------------------------------------------------ main
def main():
    sectors = load_sectors()
    tickers = sorted(sectors)
    bars = {}
    if OHLC_FILE.exists():
        try:
            bars = pd.read_pickle(OHLC_FILE)
            log(f"Candles from Dhan cache: {len(bars)} stocks")
        except Exception as e:
            log(f"Dhan cache unreadable: {e}")
    missing = [t for t in tickers if t not in bars]
    if missing:
        log(f"Fetching {len(missing)} stocks from Yahoo")
        bars.update(yahoo(missing))
    add_latest(bars, nse_days(tickers))

    # every stock measured on the same day: the latest day most stocks have
    counts = pd.Series([x.index[-1] for x in bars.values() if len(x)]).value_counts()
    as_of = max(d for d, n in counts.items() if n >= 0.7 * counts.max())
    nx = nifty(as_of)
    if nx is None or len(nx) < 60:
        sys.exit("No Nifty data: keeping the old tl.js")
    nx = nx[nx.index <= as_of]
    if nx.index[-1] != as_of:
        log(f"Note: Nifty's last day is {nx.index[-1].date()}, stocks {as_of.date()}")
    cycle = market_cycle(nx)
    nchg = nx["c"].pct_change()
    ndown = list(nchg[nchg <= -0.005].index[-60:])
    nifty_down_today = bool(nchg.iloc[-1] <= -0.003)

    rows, above = [], {"a21": 0, "a50": 0, "a200": 0, "n": 0}
    for t, x in bars.items():
        if t not in sectors:
            continue
        x = x[x.index <= as_of]
        x = x[(x[["o", "h", "l", "c"]] > 0).all(axis=1)]
        if len(x) < MIN_BARS or x.index[-1] != as_of:
            continue
        # breadth over every stock with enough history
        c = x["c"]
        above["n"] += 1
        above["a21"] += int(c.iloc[-1] > ema(c, 21).iloc[-1])
        above["a50"] += int(c.iloc[-1] > sma(c, 50).iloc[-1])
        above["a200"] += int(len(c) >= 200 and c.iloc[-1] > sma(c, 200).iloc[-1])
        try:
            a = analyse(t, x, nx, ndown)
        except Exception as e:
            log(f"{t}: {e}")
            continue
        if a:
            a["sec"], a["sub"] = sectors[t]
            rows.append(a)
    if not rows:
        sys.exit("No stocks analysed: keeping the old tl.js")

    # breadth 5 sessions ago, for the "sharp drop" warning
    def breadth_on(k):
        n = a = 0
        for x in bars.values():
            x = x[x.index <= as_of]
            if len(x) < 60 + k:
                continue
            c = x["c"].iloc[:-k] if k else x["c"]
            n += 1
            a += int(c.iloc[-1] > sma(c, 50).iloc[-1])
        return round(a / n * 100) if n else None
    b_now = {k: round(above[k] / above["n"] * 100) for k in ("a21", "a50", "a200")} if above["n"] else {}
    b_then = breadth_on(5)

    # ---------- cross-sectional: RS rank, theme
    df = pd.DataFrame(rows)
    df["rk"] = (df["r3"].rank(pct=True) * 99).round().fillna(0).astype(int)
    sub_str = df.groupby("sub")["r3"].median()
    sub_n = df.groupby("sub")["r3"].size()
    sub_str = sub_str[sub_n >= 3]
    sub_rank = sub_str.rank(pct=True)
    df["inrank"] = df.groupby("sub")["r3"].rank(ascending=False, method="first")
    fund = load_fund()

    out = []
    for r, rk_, inr_ in zip(rows, df["rk"], df["inrank"]):   # original dicts keep None as None
        r = {**r, "rk": int(rk_), "inrank": float(inr_)}
        sr = sub_rank.get(r["sub"])
        T = bool(sr is not None and sr >= 0.75 and r["inrank"] <= 3)
        gs, ge, pp = growth(fund.get(r["s"]))
        G = bool((gs is not None and gs >= 25) or (ge is not None and ge >= 25))
        E = len(r["ed"]) >= 1
        R = bool(r["rk"] >= 80 and (r["rsup"] or r["rsnh"]))
        st = r["set"]
        S = st is not None   # a rejected base never produces a base setup; other setups still count
        # late cycle: skip laggards only now breaking out
        if S and cycle["phase"] == "Late cycle" and r["rk"] < 85 and st["st"] in ("Base breakout", "Base"):
            S, r["rej"] = False, "Laggard breaking out late in the cycle"
        score = int(T) + int(G) + int(E) + int(R) + int(S)   # I (Innovation) is yours to judge
        row = {
            "s": r["s"], "p": r["p"], "r": r["r"], "sc": score,
            "T": int(T), "G": int(G) if (gs is not None or ge is not None) else None, "E": int(E), "R": int(R), "S": int(S),
            "ed": r["ed"], "rk": int(r["rk"]), "rsnh": int(r["rsnh"]), "corr": r["corr"],
            "gs": r1(gs, 0), "ge": r1(ge, 0), "acc": int(pp and G), "ths": r1((sr or 0) * 99, 0) if sr is not None else None,
            "adr": r["adr"], "tv": r["tv"], "bc": r["bc"], "rej": r["rej"],
        }
        if st:
            row.update(st)
        out.append(row)

    for k in ("T", "G", "E", "R", "S"):
        log(f"  {k} passes: {sum(1 for x in out if x[k])}")
    log(f"  setups found: {sum(1 for r in rows if r['set'])}, rejected: {sum(1 for r in rows if r['rej'])}, stage 2: {sum(1 for r in rows if r['stage2'])}")
    log("  score spread: " + str(pd.Series([x["sc"] for x in out]).value_counts().sort_index().to_dict()))

    def prio(x):  # strongest theme, most edges and RS, closest to the pivot
        return (-(x["ths"] or 0) * 0.3 - len(x["ed"]) * 8 - x["rk"] * 0.4 + abs(x.get("dp", 9)) * 3)

    strict = sorted([x for x in out if x["sc"] >= 4 and x["E"] and x["S"]], key=prio)
    near = sorted([x for x in out if x["sc"] == 3 and x["S"]], key=prio)
    weekly = [x["s"] for x in strict[:15]]
    daily = [x["s"] for x in strict if -1.5 <= x.get("dp", 99) <= 1.5][:5]

    by = {r["s"]: r for r in rows}
    hv1 = [{"s": r["s"], "p": r["p"], "r": r["r"], "volx": r["volx"], "cr": r["cr"]} for r in rows if r["hv1"]]
    gaps = [{"s": r["s"], "p": r["p"], "r": r["r"], "gap": r["gap"], "volx": r["volx"]} for r in rows
            if r["gap"] is not None and r["gap"] >= 5 and (r["volx"] or 0) >= 1.25]
    hcr = [{"s": r["s"], "p": r["p"], "r": r["r"], "cr": r["cr"], "volx": r["volx"]} for r in rows
           if nifty_down_today and (r["cr"] or 0) >= 70 and (r["r"] or 0) > 0] if nifty_down_today else []
    hv1.sort(key=lambda z: -(z["volx"] or 0))
    gaps.sort(key=lambda z: -(z["gap"] or 0))
    hcr.sort(key=lambda z: -(z["r"] or 0))

    payload = {
        "asOf": as_of.strftime("%Y-%m-%d"),
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n": len(bars), "liq": len(rows),
        "cycle": cycle,
        "breadth": {**b_now, "n": above["n"], "a50_5d": b_then},
        "niftyDown": nifty_down_today,
        "rows": strict, "near": near[:60],
        "weekly": weekly, "daily": daily,
        "hv1": hv1[:50], "gaps": gaps[:50], "hcr": hcr[:50],
    }
    OUT.write_text("const TL=" + json.dumps(payload, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    log(f"Wrote tl.js: {len(rows)} liquid of {len(bars)}; {len(strict)} pass, {len(near)} near; "
        f"cycle {cycle['phase']} day {cycle['day']}; HV1 {len(hv1)}, gaps {len(gaps)}, strong closes {len(hcr)}")


if __name__ == "__main__":
    main()

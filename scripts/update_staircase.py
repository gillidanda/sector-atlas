#!/usr/bin/env python3
"""Staircase screener -> staircase.js (Staircase page).

A staircase: quick rises (weeks of +8% or more) separated by flat rests of 3+ weeks that dip no more
than 25%, at least twice in a row, in a stock up 40%+ over 12 months, near its high, in an uptrend
(price > 10-week avg > rising 40-week avg), that never fell more than 25% from a high during the climb
and made most (60%+) of its gain in the rise weeks. Rules were set from the top-50 six-month winners of
every half-year since 2021 and tested week by week on 2021-2026 (see the page for the odds).

Each staircase stock gets a status from its daily prices:
  Watch      resting 2+ weeks after its last rise
  Get ready  resting 4+ weeks, rest dip <= 15%, tight now (last 2 weeks' swings <= 6%), within 5% of the
             breakout level
  Buy zone   closed above the breakout level in the last 3 sessions and is no more than 5% above it
  Extended   more than 5% above the breakout level: don't chase
  Failed     fell back below the breakout level, or closed below the rest's low
Breakout level = highest high of the current rest (before the last 3 sessions). Stop = the rest's low or
8% below the breakout level, whichever is closer.

Candles: Dhan history cached by update_perf.py, plus the newest days from nse-data (so a breakout shows
the same evening). Run after update_earnings.py.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "staircase.js"
OHLC_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
RISE_WEEK = np.log(1.08)
REST_MIN = 3          # weeks
RESTDD = 0.25
SHARE = 0.60
MAXDD = 0.25
NEAR = 0.15
GMIN = 0.40
TIGHT = 0.06          # average weekly swing (high-low)/close over the last 2 weeks
MIN_TURNOVER = 1e7    # Rs 1 crore a day
NSE_SERIES = {"EQ", "BE"}


def load_js(name):
    t = (ROOT / name).read_text(encoding="utf-8")
    return json.loads(t[t.index("{"):t.rstrip().rstrip(";").rindex("}") + 1])


def add_daily_files(bars):
    """Append the newest days from nse-data (Dhan snapshot / NSE bhavcopy) that the history lacks."""
    rows = {}
    for f in sorted((ROOT / "nse-data").glob("*.csv")):
        try:
            df = pd.read_csv(f, skipinitialspace=True, dtype=str)
            df.columns = [c.strip() for c in df.columns]
            df = df.apply(lambda c: c.str.strip())
            if not {"OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE"} <= set(df.columns):
                continue
            df = df[df["SERIES"].isin(NSE_SERIES) & df["SYMBOL"].isin(bars.keys())]
            for r in df.itertuples(index=False):
                d = pd.to_datetime(r.DATE1, format="%d-%b-%Y")
                rows.setdefault(r.SYMBOL, {})[d] = (float(r.OPEN_PRICE), float(r.HIGH_PRICE), float(r.LOW_PRICE),
                                                     float(r.CLOSE_PRICE), float(r.TTL_TRD_QNTY))
        except Exception as e:
            print(f"{f.name} skipped: {e}")
    for s, days in rows.items():
        df = bars[s]
        new = {d: v for d, v in days.items() if d > df.index[-1] and v[3] > 0}
        if new and abs(new[min(new)][3] / float(df["c"].iloc[-1]) - 1) <= 0.35:
            bars[s] = pd.concat([df, pd.DataFrame([new[d] for d in sorted(new)], index=sorted(new),
                                                  columns=["o", "h", "l", "c", "v"], dtype=float)])


def legs_in(r):
    n = len(r)
    burst = r >= RISE_WEEK
    cl, i = [], 0
    while i < n:
        if burst[i]:
            j = i
            while j + 1 < n and (burst[j + 1] or (j + 2 < n and burst[j + 2] and r[j + 1] > 0)):
                j += 1
            cl.append([i, j])
            i = j + 1
        else:
            i += 1
    legs = []
    for a in cl:
        if legs and a[0] - legs[-1][1] - 1 < REST_MIN:
            legs[-1][1] = a[1]
        else:
            legs.append(a[:])
    return legs


def analyse(d):
    """d: daily candles (o,h,l,c,v). Returns a dict for staircase stocks, else None."""
    d = d.dropna(subset=["c"])
    if len(d) < 260:
        return None
    last_day = d.index[-1]
    wk = d.resample("W-FRI").agg({"h": "max", "l": "min", "c": "last", "v": "sum"}).dropna(subset=["c"])
    done = wk[wk.index <= last_day]          # completed weeks only (a week ends on Friday)
    if len(done) < 57:
        return None
    wc = done["c"].values.astype(float)
    w = wc[-53:]
    r = np.diff(np.log(w))
    G = w[-1] / w[0] - 1
    s10, s40, s40b = wc[-10:].mean(), wc[-40:].mean(), wc[-44:-4].mean()
    if not (G >= GMIN and w[-1] > s10 > s40 and s40 >= s40b and w[-1] >= w.max() * (1 - NEAR)):
        return None
    legs = legs_in(r)
    if len(legs) < 2:
        return None
    chain = 1
    for k in range(1, len(legs)):
        a, b = legs[k - 1][1] + 1, legs[k][0] - 1
        seg = w[a + 1:b + 2]
        hi = w[legs[k - 1][0]:b + 2].max()
        ok = -0.15 <= seg[-1] / seg[0] - 1 <= 0.12 and 1 - seg.min() / hi <= RESTDD
        chain = chain + 1 if ok else 1
    share = r[r >= RISE_WEEK].sum() / np.log(1 + G)
    sg = w[legs[0][0]:]
    mdd = float(np.max(1 - sg / np.maximum.accumulate(sg)))
    if chain < 2 or share < SHARE or mdd > MAXDD:
        return None
    wdates = done.index[-53:]
    e = legs[-1][1]                      # last rise ends with week e+1 of w
    rest_weeks = len(w) - 2 - e
    close = float(d["c"].iloc[-1])
    if rest_weeks < REST_MIN:
        # the stock rose recently and has no new base yet: judge it against the rest before that rise
        a, b = legs[-2][1] + 1, legs[-1][0] - 1
        start, end = wdates[a], wdates[b + 1]
        rest = d[(d.index > start) & (d.index <= end)]
        pivot, low = float(rest["h"].max()), float(rest["l"].min())
        dist = close / pivot - 1
        status = "buy" if 0 <= dist <= 0.05 else ("extended" if dist > 0.05 else "failed")
    else:
        rest = d[d.index > wdates[e + 1]]
        base = rest.iloc[:-3] if len(rest) > 6 else rest
        pivot, low = float(base["h"].max()), float(base["l"].min())
        first = float(base["c"].iloc[0])
        if pivot / first - 1 > 0.15 or 1 - low / pivot > RESTDD:
            return None                  # drifting up or too deep: not a flat rest
        broke = bool((rest["c"].iloc[-3:] > pivot).any())
        dist = close / pivot - 1
        if broke:
            status = "failed" if close < pivot else ("buy" if dist <= 0.05 else "extended")
        elif close < low:
            status = "failed"
        else:
            status = "watch"
    depth = 1 - low / pivot
    last10 = d.iloc[-10:]
    sw = [(c["h"].max() - c["l"].min()) / c["c"].iloc[-1] for c in (last10.iloc[:5], last10.iloc[5:]) if len(c)]
    tight_v = float(np.mean(sw))
    tight = tight_v <= TIGHT
    if status == "watch" and rest_weeks >= 4 and depth <= 0.15 and tight and dist >= -0.05:
        status = "ready"
    vol = float(d["v"].iloc[-10:].mean() / d["v"].iloc[-60:-10].mean()) if d["v"].iloc[-60:-10].mean() > 0 else None
    big_drops = int((np.diff(np.log(wc[-27:])) <= np.log(0.92)).sum())
    choppy = depth > 0.15 or big_drops >= 2
    stop = max(low, pivot * 0.92)
    # mini chart: 52 weekly closes (+ this week so far), rise spans, rest start, breakout level
    spark = [round(float(x), 2) for x in w[1:]]
    if wk.index[-1] > done.index[-1]:
        spark.append(round(close, 2))
    rises = [[a, b] for a, b in legs]
    return {"st": status, "steps": chain, "rw": int(rest_weeks), "depth": round(depth * 100, 1),
            "pv": round(pivot, 2), "lo": round(low, 2), "c": round(close, 2), "dist": round(dist * 100, 1),
            "stop": round(stop, 2), "risk": round((close / stop - 1) * 100, 1) if close > stop else None,
            "tight": tight, "tv": round(tight_v * 100, 1), "vol": None if vol is None else round(vol, 2),
            "chop": choppy, "sp": spark, "ri": rises, "rs0": int(e + 1)}


# What each market state meant for staircase stocks, week by week 2021-2026 (breadth = % of stocks above
# their 200-day / 40-week average; direction = change over 4 weeks, +-5 points)
ODDS = {"rising": {"up": 67, "down": 25, "ret": 6.7, "bo": 42},
        "flat": {"up": 61, "down": 32, "ret": 3.6, "bo": 33},
        "falling": {"up": 52, "down": 41, "ret": -0.2, "bo": 27}}


def market(bars, perf):
    closes = pd.DataFrame({s: d["c"] for s, d in bars.items() if s in perf and len(d) >= 220}).sort_index()
    closes = closes.iloc[-300:]
    n_ok = closes.notna().sum(axis=1)
    closes = closes[n_ok >= 0.5 * n_ok.max()]
    s200 = closes.rolling(200, min_periods=180).mean()
    s50 = closes.rolling(50, min_periods=45).mean()
    valid = s200.notna() & closes.notna()
    above200 = ((closes > s200) & valid).sum(axis=1) / valid.sum(axis=1) * 100
    v50 = s50.notna() & closes.notna()
    above50 = ((closes > s50) & v50).sum(axis=1) / v50.sum(axis=1) * 100
    hi = closes.rolling(250, min_periods=200).max()
    lo = closes.rolling(250, min_periods=200).min()
    highs = (closes >= hi * 0.999).sum(axis=1)
    lows = (closes <= lo * 1.001).sum(axis=1)
    chg = closes.pct_change(fill_method=None)
    b_now, b_1w, b_4w = (float(above200.iloc[-k]) for k in (1, 6, 21))
    d4 = b_now - b_4w
    direction = "rising" if d4 >= 5 else ("falling" if d4 <= -5 else "flat")
    nifty = None
    try:
        for g in load_js("indices.js")["g"]:
            for x in g["x"]:
                if x["n"] == "Nifty 500":
                    nifty = {k: x.get(k) for k in ("c", "a21", "a50", "a200", "fh", "w", "m", "q")}
    except Exception:
        pass
    above_idx = not nifty or bool(nifty.get("a200"))
    if direction == "rising":
        light = "green" if above_idx else "amber"
    elif direction == "falling":
        light = "red" if (b_now < 70 or not above_idx) else "amber"
    else:
        light = "green" if (b_now >= 70 and above_idx) else ("red" if (not above_idx and b_now < 40) else "amber")
    return {"light": light, "breadth": round(b_now, 1), "b1w": round(b_1w, 1), "b4w": round(b_4w, 1),
            "dir": direction, "above50": round(float(above50.iloc[-1]), 1),
            "adv": int((chg.iloc[-1] > 0).sum()), "dec": int((chg.iloc[-1] < 0).sum()),
            "highs": int(highs.iloc[-1]), "lows": int(lows.iloc[-1]),
            "highs10": round(float(highs.iloc[-10:].mean()), 1), "lows10": round(float(lows.iloc[-10:].mean()), 1),
            "trend": [round(float(x), 1) for x in above200.iloc[-60:]],
            "nifty": nifty, "odds": ODDS[direction], "allodds": ODDS}


def main(bars=None):
    perf = load_js("perf.js")["d"]
    if bars is None:
        if not OHLC_FILE.exists():
            sys.exit("No Dhan candles cached: keeping the old staircase.js")
        bars = pd.read_pickle(OHLC_FILE)
    bars = {s: d for s, d in bars.items() if s in perf and len(d)}
    add_daily_files(bars)
    try:
        earn = load_js("earnings.js")["d"]
    except Exception:
        earn = {}
    h6 = {s: v.get("h") for s, v in perf.items() if v.get("h") is not None}
    order = sorted(h6, key=h6.get)
    rating = {s: 1 + round(i / max(1, len(order) - 1) * 98) for i, s in enumerate(order)}
    out = {}
    for s, d in bars.items():
        c = d["c"].dropna()
        if len(c) < 60 or c.iloc[-1] < 20 or (c * d["v"]).iloc[-50:].median() < MIN_TURNOVER:
            continue
        try:
            x = analyse(d)
        except Exception as e:
            print(f"{s}: {e}")
            continue
        if x:
            x["rt"] = rating.get(s)
            x["er"] = (earn.get(s) or {}).get("er")
            x["c33"] = bool((earn.get(s) or {}).get("c33"))
            out[s] = x
    # readiness score 0-100: tightness 30, base depth 20, weeks resting 15, steps 10, price rating 15, earnings 10
    if out:
        df = pd.DataFrame({s: {"tv": -x["tv"], "dp": -x["depth"], "rw": min(x["rw"], 8), "steps": min(x["steps"], 5),
                               "rt": x["rt"] or 0, "er": x["er"] or 0} for s, x in out.items()}).T.astype(float)
        p = df.rank(pct=True)
        sc = 30 * p.tv + 20 * p.dp + 15 * p.rw + 10 * p.steps + 15 * p.rt + 10 * p.er
        for s in out:
            out[s]["score"] = int(round(sc[s]))
    mk = market(bars, perf)
    asof = str(max(d.index[-1] for d in bars.values()).date())
    res = {"asOf": asof, "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "m": mk, "d": out}
    OUT.write_text("// Generated by scripts/update_staircase.py\nconst STAIR=" +
                   json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    cnt = pd.Series([x["st"] for x in out.values()]).value_counts().to_dict() if out else {}
    print(f"Staircase: {len(out)} stocks {cnt}; market {mk['light']} (breadth {mk['breadth']}%, {mk['dir']})")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--zip":   # local test: candles from the OHLCV zip
        import io
        import zipfile
        z = zipfile.ZipFile(sys.argv[2])
        bars = {}
        for n in z.namelist():
            if n.startswith("stocks/") and n.endswith(".csv"):
                d = pd.read_csv(io.BytesIO(z.read(n)), parse_dates=["Date"], index_col="Date")
                d = d[d.index >= "2025-04-01"]
                if len(d):
                    bars[n[7:-4]] = d.rename(columns={"Open": "o", "High": "h", "Low": "l", "Close": "c",
                                                      "Volume": "v"})[["o", "h", "l", "c", "v"]].astype(float)
        main(bars)
    else:
        main()

#!/usr/bin/env python3
"""Next-day watchlist -> watch.js

Runs every stock on the site through written-down Stockbee (Pradeep Bonde)
and Qullamaggie (Kristjan Kullamagi) setup rules, keeps the ones that pass,
and ranks them by how ready they look for a breakout on the next session.

watch.js defines:  const WATCH = {asOf, updated, n, g, rows:[...], prev:{...}, hist:[...]}
  n    stocks scanned, g stocks that passed the tradability gate
  rows qualifiers, best readiness first (see ROW KEYS below)
  prev how yesterday's list did today (forward check, no hindsight)
  hist last 30 forward checks

GATE (every stock)
  G1  at least 130 daily bars
  G2  20-day average traded value >= Rs 5 crore
  G3  price >= Rs 20
  G4  today's bar is not frozen (high == low, e.g. circuit-locked)

STOCKBEE - Bullish anticipation (all must pass)
  S1  trend: TI65 = avg close 7d / avg close 65d >= 1.05,
      or Double Trouble: close / lowest low of 252d >= 1.8
  S2  quiet day: today's change between -1% and +1%
  S3  no 3+ up closes in a row (2LYNCH "not up 3 days")
  S4  orderly: no -4% day in the last 10 sessions
  S5  holding up: close above the 20-day average and within 15% of the 60-day high

QULLAMAGGIE - Breakout setup (all must pass)
  Q1  leader: in the top 10% of all stocks over 1, 3 or 6 months
  Q2  big move first: a 30%+ rise into the 60-day high
  Q3  volatile enough: ADR(20) >= 3.5%
  Q4  consolidating: high made 3 to 40 sessions ago, pullback from it <= 25%,
      close within 15% of it
  Q5  surfing the averages: 10-day avg > 20-day avg and close above the 20-day avg
  Q6  tightening: last 5 sessions span <= 2.5 ADRs

READINESS (0-100) for every qualifier
  25  tightness       last-5-day span in ADRs (0.5 or less = full, 3 = none)
  20  close to pivot  distance to the base high in ADRs (0.5 or less = full, 2.5 = none)
  15  quiet today     NR7 / inside day / change within 1%
  15  volume dry-up   5-day avg volume vs 50-day (0.6x = full, 1.2x = none)
  10  on the averages above 10 and 20-day, within 1 ADR of the 10-day
  15  strength        best 1/3/6-month percentile and TI65
  +5  passes both methods (capped at 100)
  Grade A >= 75, B >= 60, C below.

NEXT-DAY PLAN
  buy above = today's high + 0.1%   (both methods enter when the stock breaks out)
  stop      = today's low, but never more than 1 ADR under the entry (Qullamaggie)

ROW KEYS: s ticker, m method SB/QM/SB+QM, sc readiness, gr grade, k score parts [t,p,q,v,a,s],
  p close, r day %, adr ADR %, ti TI65, run prior move %, dh days since high, tg tightness in ADRs,
  vd volume ratio, pv pivot (base high), bs buy above, sl stop, rk risk %, nr7, ins inside day

Run:  python scripts/update_watch.py   (needs perf.js for the stock list)
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "watch.js"
BATCH = 150
MIN_BARS = 130
MIN_VALUE = 5e7      # Rs 5 crore average daily traded value
MIN_PRICE = 20
MAX_ROWS = 120
NSE_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}


# ---------------------------------------------------------------- data
def universe():
    txt = (ROOT / "perf.js").read_text(encoding="utf-8")
    perf = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", txt, re.S).group(1))
    return sorted(perf["d"].keys())


def fetch(symbols):
    import yfinance as yf
    df = yf.download([s + ".NS" for s in symbols], period="14mo", interval="1d",
                     auto_adjust=True, group_by="ticker", threads=True, progress=False)
    out = {}
    for s in symbols:
        try:
            sub = df[s + ".NS"] if len(symbols) > 1 else df
            x = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
        except KeyError:
            continue
        x = x[(x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
        if len(x):
            x = x.copy()
            x.columns = ["o", "h", "l", "c", "v"]
            x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
            x = drop_live_bar(x)
            if len(x):
                out[s] = x
    return out


def drop_live_bar(x, now=None):
    """Ignore today's bar while NSE is still trading (before 15:45 IST): it is not a finished candle."""
    now = now or datetime.now(timezone.utc) + pd.Timedelta(hours=5, minutes=30)
    today = pd.Timestamp(now.date())
    if len(x) and x.index[-1] == today and (now.hour, now.minute) < (15, 45):
        return x.iloc[:-1]
    return x


def load_nse():
    """Official NSE bhavcopy bars from nse-data/ -> {date: {ticker: (o, h, l, c, v, prev_close)}}."""
    out = {}
    for f in sorted((ROOT / "nse-data").glob("*.csv")):
        try:
            df = pd.read_csv(f, skipinitialspace=True, dtype=str)
            df.columns = [c.strip() for c in df.columns]
            df = df.apply(lambda c: c.str.strip())
            df = df[df["SERIES"].isin(NSE_SERIES)]
            day = {}
            for r in df.itertuples(index=False):
                if r.SYMBOL not in day:
                    day[r.SYMBOL] = tuple(float(x) for x in (r.OPEN_PRICE, r.HIGH_PRICE, r.LOW_PRICE,
                                                              r.CLOSE_PRICE, r.TTL_TRD_QNTY, r.PREV_CLOSE))
            if day:
                date = pd.to_datetime(df["DATE1"].iloc[0], format="%d-%b-%Y")
                out.setdefault(date, {}).update(day)
        except Exception as e:  # a bad file must never stop the scan
            print(f"Skipping {f.name}: {e}")
    return out


def fill_from_nse(data, nse):
    """Add NSE's official bar for any day Yahoo is missing (Yahoo drops recent days mid-session).
    Only when NSE's previous close matches Yahoo's last close within 3% (no unadjusted split)."""
    added = 0
    for date in sorted(nse):
        for s, x in list(data.items()):
            bar = nse[date].get(s)
            if bar is None or date in x.index:
                continue
            before = x[x.index < date]
            if not len(before) or (len(x) and x.index[-1] > date):
                continue
            o, h, l, c, v, prev = bar
            if min(o, h, l, c) <= 0 or prev <= 0 or abs(prev / float(before.c.iloc[-1]) - 1) > 0.03:
                continue
            data[s] = pd.concat([x, pd.DataFrame(dict(o=[o], h=[h], l=[l], c=[c], v=[v]), index=[date])])
            added += 1
    print(f"NSE files filled {added} missing bars")
    return data


# ---------------------------------------------------------------- measures
def clip01(x):
    return float(min(1.0, max(0.0, x)))


def measures(x):
    """All indicators as of the last bar. x: DataFrame o,h,l,c,v (oldest first)."""
    o, h, l, c, v = (x[k].to_numpy(float) for k in "ohlcv")
    n = len(c)
    i = n - 1
    if n < MIN_BARS:
        return None
    adr = float(np.mean(h[-20:] / l[-20:] - 1) * 100)
    value20 = float(np.mean(c[-20:] * v[-20:]))
    sma = lambda k: float(np.mean(c[-k:]))
    s10, s20, s50 = sma(10), sma(20), sma(50)
    ti65 = float(np.mean(c[-7:]) / np.mean(c[-65:]))
    dt = float(c[i] / np.min(l[-252:]))
    chg = float(c[i] / c[i - 1] - 1)
    rets = c[1:] / c[:-1] - 1
    streak = 0
    for r in rets[::-1]:
        if r > 0:
            streak += 1
        else:
            break
    drop4 = bool(np.any(rets[-10:] <= -0.04))
    # 60-day base
    w = 60
    hh_idx = n - w + int(np.argmax(h[-w:]))
    hh = float(h[hh_idx])
    dh = i - hh_idx
    low_since = float(np.min(l[hh_idx:]))
    depth = 1 - low_since / hh
    pre = l[max(0, hh_idx - 63):hh_idx + 1]
    run = hh / float(np.min(pre)) - 1
    span5 = (np.max(h[-5:]) - np.min(l[-5:])) / c[i]
    tight = float(span5 / (adr / 100)) if adr > 0 else 9.0
    pivot_adr = float((hh - c[i]) / c[i] / (adr / 100)) if adr > 0 else 9.0
    rng = h - l
    nr7 = bool(rng[i] <= np.min(rng[-7:]) + 1e-12)
    inside = bool(h[i] <= h[i - 1] and l[i] >= l[i - 1])
    v50 = float(np.mean(v[-50:]))
    vdry = float(np.mean(v[-5:]) / v50) if v50 > 0 else 1.0
    r1m = float(c[i] / c[max(0, i - 21)] - 1)
    r3m = float(c[i] / c[max(0, i - 63)] - 1)
    r6m = float(c[i] / c[max(0, i - 126)] - 1)
    return dict(n=n, adr=adr, value20=value20, s10=s10, s20=s20, s50=s50, ti65=ti65, dt=dt,
                chg=chg, streak=streak, drop4=drop4, hh=hh, dh=dh, depth=depth, run=run,
                tight=tight, pivot_adr=pivot_adr, nr7=nr7, inside=inside, vdry=vdry,
                r1m=r1m, r3m=r3m, r6m=r6m, c=float(c[i]), h=float(h[i]), l=float(l[i]),
                frozen=bool(h[i] <= l[i]))


def gate(M):
    return (M is not None and M["n"] >= MIN_BARS and M["value20"] >= MIN_VALUE
            and M["c"] >= MIN_PRICE and not M["frozen"])


def stockbee(M):
    return all([
        M["ti65"] >= 1.05 or M["dt"] >= 1.8,
        abs(M["chg"]) <= 0.01,
        M["streak"] < 3,
        not M["drop4"],
        M["c"] > M["s20"] and M["c"] >= 0.85 * M["hh"],
    ])


def qullamaggie(M, pct):
    return all([
        max(pct) >= 0.90,
        M["run"] >= 0.30,
        M["adr"] >= 3.5,
        3 <= M["dh"] <= 40 and M["depth"] <= 0.25 and M["c"] >= 0.85 * M["hh"],
        M["s10"] > M["s20"] and M["c"] > M["s20"],
        M["tight"] <= 2.5,
    ])


def readiness(M, pct, both):
    t = clip01((3 - M["tight"]) / 2.5)
    p = 1.0 if M["pivot_adr"] <= 0.5 else clip01((2.5 - M["pivot_adr"]) / 2.0)
    q = 0.35 * M["nr7"] + 0.30 * M["inside"] + 0.35 * (abs(M["chg"]) <= 0.01)
    v = clip01((1.2 - M["vdry"]) / 0.6)
    a = (0.4 * (M["c"] > M["s10"]) + 0.3 * (M["c"] > M["s20"])
         + 0.3 * (abs(M["c"] / M["s10"] - 1) <= M["adr"] / 100))
    s = 0.5 * max(pct) + 0.5 * clip01((M["ti65"] - 1) / 0.25)
    parts = [25 * t, 20 * p, 15 * q, 15 * v, 10 * a, 15 * s]
    total = min(100.0, sum(parts) + (5 if both else 0))
    return round(total), [round(x, 1) for x in parts]


def plan(M):
    bs = M["h"] * 1.001
    sl = max(M["l"], bs * (1 - M["adr"] / 100))
    return round(bs, 2), round(sl, 2), round((bs - sl) / bs * 100, 2)


def percentiles(ms):
    """Rank each stock's 1/3/6-month return against all gated stocks (0..1)."""
    keys = list(ms)
    out = {k: [0.0, 0.0, 0.0] for k in keys}
    for j, f in enumerate(("r1m", "r3m", "r6m")):
        vals = pd.Series({k: ms[k][f] for k in keys})
        rk = vals.rank(pct=True)
        for k in keys:
            out[k][j] = float(rk[k])
    return out


def build(data):
    """data: {sym: DataFrame}. Returns (rows, gated_count, as_of)."""
    ms = {}
    for s, x in data.items():
        try:
            M = measures(x)
        except Exception as e:
            print("skip", s, e)
            continue
        if gate(M):
            ms[s] = M
    # the session most stocks end on; stocks that didn't trade on it are left out
    last = pd.Series([data[s].index[-1] for s in ms])
    print("last bar dates:", {str(k.date()): int(v) for k, v in last.value_counts().head(4).items()})
    as_of = last.mode().max() if len(last) else None
    if as_of is not None and (last == as_of).mean() < 0.7:
        print("Stocks disagree on the latest session (data still updating?), not publishing")
        return [], 0, None
    ms = {s: M for s, M in ms.items() if data[s].index[-1] == as_of}
    pct = percentiles(ms) if ms else {}
    rows = []
    for s, M in ms.items():
        sb, qm = stockbee(M), qullamaggie(M, pct[s])
        if not (sb or qm):
            continue
        sc, parts = readiness(M, pct[s], sb and qm)
        bs, sl, rk = plan(M)
        rows.append(dict(
            s=s, m="SB+QM" if sb and qm else ("SB" if sb else "QM"), sc=sc,
            gr="A" if sc >= 75 else ("B" if sc >= 60 else "C"), k=parts,
            p=round(M["c"], 2), r=round(M["chg"] * 100, 2), adr=round(M["adr"], 1),
            ti=round(M["ti65"], 2), run=round(M["run"] * 100), dh=int(M["dh"]),
            tg=round(M["tight"], 1), vd=round(M["vdry"], 2), pv=round(M["hh"], 2),
            bs=bs, sl=sl, rk=rk, nr7=int(M["nr7"]), ins=int(M["inside"]),
            rs=round(max(pct[s]) * 100)))
    rows.sort(key=lambda r: (-r["sc"], r["rk"]))
    return rows[:MAX_ROWS], len(ms), as_of


# ---------------------------------------------------------------- forward check
def load_prev():
    if not OUT.exists():
        return None
    try:
        txt = OUT.read_text(encoding="utf-8")
        return json.loads(re.search(r"const WATCH=(\{.*\});?\s*$", txt, re.S).group(1))
    except Exception:
        return None


def check_prev(prev, data, as_of):
    """How yesterday's list did on the next session (the first bar after prev asOf)."""
    if not prev or not prev.get("rows") or not prev.get("asOf"):
        return None
    pd0 = pd.Timestamp(prev["asOf"])
    if as_of is None or as_of <= pd0:
        return None
    trig = win = stop = 0
    rets = []
    for r in prev["rows"]:
        x = data.get(r["s"])
        if x is None:
            continue
        nxt = x[x.index > pd0]
        if not len(nxt):
            continue
        b = nxt.iloc[0]
        if b.h < r["bs"]:
            continue
        trig += 1
        entry = max(r["bs"], b.o)          # gap above the trigger fills at the open
        if b.l <= r["sl"] and b.o > r["sl"]:
            ex = r["sl"]
            stop += 1
        elif b.o <= r["sl"]:
            ex = b.o
            stop += 1
        else:
            ex = b.c
        ret = ex / entry - 1
        rets.append(ret)
        win += ret > 0
    day = next((pd.Timestamp(d) for d in sorted(set().union(*[set(x.index) for x in data.values()]))
                if pd.Timestamp(d) > pd0), None) if data else None
    return dict(of=prev["asOf"], on=day.strftime("%Y-%m-%d") if day is not None else None,
                n=len(prev["rows"]), trig=trig, win=int(win), stop=stop,
                avg=round(float(np.mean(rets)) * 100, 2) if rets else None)


# ---------------------------------------------------------------- main
def main():
    syms = universe()
    print(f"Scanning {len(syms)} stocks")
    data = {}
    for k in range(0, len(syms), BATCH):
        data.update(fetch(syms[k:k + BATCH]))
        print(f"  {min(k + BATCH, len(syms))}/{len(syms)}")
    data = fill_from_nse(data, load_nse())
    raw = pd.Series([x.index[-1] for x in data.values()]).value_counts().head(4)
    print("raw last dates:", {str(k.date()): int(v) for k, v in raw.items()})
    rows, g, as_of = build(data)
    if as_of is None:
        print("No data, keeping the old file")
        return
    prev = load_prev()
    if prev and prev.get("asOf") == as_of.strftime("%Y-%m-%d"):
        print("Same session as last run, keeping the old file")
        return
    chk = check_prev(prev, data, as_of)
    hist = (prev or {}).get("hist", [])
    if chk:
        hist = (hist + [chk])[-30:]
    res = {"asOf": as_of.strftime("%Y-%m-%d"),
           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "n": len(syms), "g": g, "rows": rows, "prev": chk, "hist": hist}
    OUT.write_text("const WATCH=" + json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(f"gated={g} qualifiers={len(rows)} A={sum(r['gr'] == 'A' for r in rows)}")


if __name__ == "__main__":
    main()

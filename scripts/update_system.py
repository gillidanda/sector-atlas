#!/usr/bin/env python3
"""Price Action + Growth system -> system.js (+ system_charts.js)

Runs every stock on the site through the rule system distilled from Al Brooks
(Reading Price Charts Bar by Bar) and Moglen et al. (The Trader's Handbook), using
ONLY bars up to the last completed session. Nothing after that session is ever
read, so every plan is written before the next day exists ("Rule zero").

system.js defines:  const SYSTEM = {asOf, updated, n, g, regime, rows, all, prev, hist, prev5, hist5, book}
  regime  Nifty 50 market cycle (Moglen): ON after a close above the 21 EMA, OFF after
          2 closes below it with the 2nd under the prior day's low.
  rows    stocks with a valid setup today (TAKE or WAIT), best score first
  all     compact read of every tradable stock, for the chart reader (keys in F_KEYS)
  prev    how yesterday's TAKE list did on the next session (day-1 forward check)
  prev5   how the TAKE list of 5 sessions ago did over the next 5 sessions
system_charts.js defines: const SYSCHART = {sym: [[date,o,h,l,c,v,ema21,sma50],...]} for rows only

LAYERS (in order; a failed gate = no trade)
  L1 regime     Nifty cycle ON/OFF; days since ON; base size 5/10/15% by regime
  L2 gate       >=130 bars, 20d value >= Rs 5 cr, price >= Rs 20, ADR(20) >= 3%, bar not frozen
     TIGERS     price-measurable parts: E edges >=1, R 3-month RS rank >=80, S setup today,
                G quarterly sales or EPS growth >=25% YoY (fund.js; unknown if missing).
                T theme and I innovation can't be measured from prices: shown as "check".
  L3 setup      MA pullback, consolidation pivot, base breakout-ready, launch pad,
                gapper (HVC), key support reclaim
  L4 trigger    buy-stop 0.1% above the pivot/today's high; Brooks signal-bar checks
                (bull bar, close in upper half), second-entry rule after a strong bear run,
                Barb Wire filter, climax/extension filter; stop must be logical and <=5%
                (<=6% when ADR >= 5%)
  L5 size       position % = risk % / stop %, capped by regime base size (max 20%)
  L6 exits      +5% sell half, stop to cost; rest exits after 2 closes below the 21 EMA

Run:  python scripts/update_system.py   (needs perf.js for the stock list; fund.js optional)
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
OUT = ROOT / "system.js"
OUT_CH = ROOT / "system_charts.js"
CACHE = Path("/tmp/sa_ohlc.pkl")       # written by update_watch.py in the same job
INDEX = "^NSEI"
BATCH = 150
MIN_BARS = 130
MIN_VALUE = 5e7
MIN_PRICE = 20
MIN_ADR = 3.0
RISK_PCT = 0.5          # default risk per trade, % of capital (the page lets you change it)
MAX_ROWS = 150
CHART_BARS = 140

TIER_PTS = {"A": 40, "B": 30, "C": 20}
SETUP_INFO = {
    "pb":  ("MA pullback", "A"),        # two-legged pullback to a respected average (Brooks M2B)
    "pb1": ("MA pullback", "B"),        # one-legged pullback
    "cp":  ("Consolidation pivot", "B"),
    "bo":  ("Base breakout-ready", "C"),
    "lp":  ("Launch pad", "B"),
    "gp":  ("Gapper (HVC)", "B"),
    "rc":  ("Support reclaim", "B"),
}
# compact per-stock read for the chart reader (order matters: the page reads these by index)
F_KEYS = ["c", "r", "dcr", "bar", "ins", "nr7", "adr", "d21", "d50", "d200", "s200up", "dhi",
          "run", "dh", "dep", "tg", "vd", "rs", "rsh", "edges", "stage", "trend", "legs",
          "barb", "bear4", "ext", "clim", "e21", "s50", "s200", "setup", "vd1"]


# ---------------------------------------------------------------- data
def universe():
    txt = (ROOT / "perf.js").read_text(encoding="utf-8")
    perf = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", txt, re.S).group(1))
    return sorted(perf["d"].keys())


def load_data(syms):
    if CACHE.exists():
        try:
            data = pd.read_pickle(CACHE)
            if isinstance(data, dict) and len(data) > 0.5 * len(syms):
                print(f"Using {len(data)} stocks cached by update_watch.py")
                return data
        except Exception as e:
            print("cache unreadable:", e)
    from update_watch import fetch
    data = {}
    for k in range(0, len(syms), BATCH):
        data.update(fetch(syms[k:k + BATCH]))
        print(f"  {min(k + BATCH, len(syms))}/{len(syms)}")
    return data


def load_index():
    import yfinance as yf
    from update_watch import drop_live_bar
    x = yf.download(INDEX, period="3y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(x.columns, pd.MultiIndex):
        x.columns = x.columns.get_level_values(0)
    x = x[["Open", "High", "Low", "Close"]].dropna()
    x.columns = ["o", "h", "l", "c"]
    x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
    return drop_live_bar(x)


def load_fund():
    p = ROOT / "fund.js"
    if not p.exists():
        return {}
    try:
        txt = p.read_text(encoding="utf-8")
        return json.loads(re.search(r"const FUND=(\{.*\});?\s*$", txt, re.S).group(1)).get("d", {})
    except Exception as e:
        print("fund.js unreadable:", e)
        return {}


def cut(x, as_of):
    """Rule zero: never let a bar dated after the analysis session through."""
    return x[x.index <= as_of]


# ---------------------------------------------------------------- helpers
def ema(a, n):
    out = np.empty(len(a))
    k = 2 / (n + 1)
    out[0] = a[0]
    for j in range(1, len(a)):
        out[j] = a[j] * k + out[j - 1] * (1 - k)
    return out


def sma(a, n):
    s = pd.Series(a).rolling(n).mean().to_numpy()
    return s


def clip01(v):
    return float(min(1.0, max(0.0, v)))


def growth(fund_rec, as_of):
    """Latest quarter vs the same quarter a year earlier: (sales %, eps %) or None.
    Only quarters that ended at least 30 days before the session count (results are
    published after the quarter ends), to stay on the safe side of Rule zero."""
    if not fund_rec or not fund_rec.get("q"):
        return None
    rows = [r for r in fund_rec["q"] if pd.Timestamp(r[0]) <= as_of - pd.Timedelta(days=30)]
    if len(rows) < 2:
        return None
    rows.sort(key=lambda r: r[0], reverse=True)
    last = rows[0]
    t = pd.Timestamp(last[0])
    yago = [r for r in rows[1:] if abs((t - pd.Timestamp(r[0])).days - 365) <= 45]
    if not yago:
        return None
    y = yago[0]
    def g(a, b):
        if a is None or b is None or b <= 0:
            return None
        return (a / b - 1) * 100
    return g(last[1], y[1]), g(last[2], y[2])


# ---------------------------------------------------------------- regime
def regime(ix):
    c, l = ix["c"].to_numpy(float), ix["l"].to_numpy(float)
    e21 = ema(c, 21)
    s10 = sma(c, 10)
    s200 = sma(c, 200)
    on, since = False, None
    for j in range(1, len(c)):
        if not on and c[j] > e21[j]:
            on, since = True, j
        elif on and c[j] < e21[j] and c[j - 1] < e21[j - 1] and c[j] < l[j - 1]:
            on, since = False, j
    i = len(c) - 1
    days = i - since + 1 if since is not None else None
    up200 = bool(not np.isnan(s200[i]) and c[i] > s200[i] and s200[i] > s200[i - 20])
    up10 = bool(c[i] > s10[i] and s10[i] > s10[i - 1])
    if not on:
        phase, base = "off", 5
    elif days <= 3:
        phase, base = "start", 5
    elif days <= 6:
        phase, base = "stress", 10
    elif days > 45:
        phase, base = "late", 10
    else:
        phase, base = "trend", 15 if up200 else 10
    return dict(asOf=ix.index[-1].strftime("%Y-%m-%d"), on=on, days=days, phase=phase, base=base,
                c=round(float(c[i]), 2), e21=round(float(e21[i]), 2),
                d21=round((c[i] / e21[i] - 1) * 100, 2), up10=up10, up200=up200,
                s200=None if np.isnan(s200[i]) else round(float(s200[i]), 2))


# ---------------------------------------------------------------- per-stock read
def read(x, ix_c):
    """Everything the rules need, as of the last bar. x: DataFrame o,h,l,c,v."""
    o, h, l, c, v = (x[k].to_numpy(float) for k in "ohlcv")
    n = len(c)
    if n < MIN_BARS:
        return None
    i = n - 1
    rng = h - l
    adr = float(np.mean(h[-20:] / l[-20:] - 1) * 100)
    value20 = float(np.mean(c[-20:] * v[-20:]))
    e10, e21, e65 = ema(c, 10), ema(c, 21), ema(c, 65)
    s10, s50, s200 = sma(c, 10), sma(c, 50), sma(c, 200)
    has200 = not np.isnan(s200[i])
    s200up = bool(has200 and n > 220 and s200[i] > s200[i - 20])
    v50 = float(np.mean(v[-50:])) or 1.0
    dcr = float((c[i] - l[i]) / rng[i]) if rng[i] > 0 else 0.5
    body = c[i] - o[i]
    bar = "doji" if rng[i] > 0 and abs(body) < 0.2 * rng[i] else ("bull" if body > 0 else "bear")
    inside = bool(h[i] <= h[i - 1] and l[i] >= l[i - 1])
    nr7 = bool(rng[i] <= np.min(rng[-7:]) + 1e-12)
    hi252 = float(np.max(h[-252:]))
    # 60-day base (same construction as the watchlist page)
    w = min(60, n)
    hh_idx = n - w + int(np.argmax(h[-w:]))
    hh = float(h[hh_idx])
    dh = i - hh_idx
    depth = 1 - float(np.min(l[hh_idx:])) / hh
    pre = l[max(0, hh_idx - 63):hh_idx + 1]
    run = hh / float(np.min(pre)) - 1
    span5 = (np.max(h[-5:]) - np.min(l[-5:])) / c[i]
    tight = float(span5 / (adr / 100)) if adr > 0 else 9.0
    vd = float(np.mean(v[-5:]) / v50)
    # relative strength line vs Nifty
    rsl = None
    rsh = 0
    if ix_c is not None:
        al = ix_c.reindex(x.index).ffill().to_numpy(float)
        if not np.isnan(al[-1]):
            rsl = c / al
            w63 = rsl[-63:]
            rsh = int(np.nanmax(w63) > 0 and rsl[-1] >= 0.99 * np.nanmax(w63))
    r3m = float(c[i] / c[max(0, i - 63)] - 1)
    # edges (Moglen)
    edges = []
    for j in range(max(251, i - 9), i + 1):         # HV1 in the last 10 sessions
        if v[j] >= np.max(v[j - 250:j + 1]) and c[j] > c[j - 1] and rng[j] > 0 and (c[j] - l[j]) / rng[j] > 0.4:
            edges.append("HV1")
            break
    if n >= 100 and np.mean(v[-50:]) > 1.2 * np.mean(v[-100:-50]):
        edges.append("Rising volume")
    if tight <= 2.0 and vd <= 0.8:
        edges.append("Tight on low volume")
    above = float(np.mean(c[-40:] > e21[-40:]))
    touched = bool(np.any(np.abs(l[-40:] / e21[-40:] - 1) <= 0.015))
    respects21 = above >= 0.85 and touched
    if respects21:
        edges.append("Respects 21 EMA")
    if run >= 0.30:
        edges.append("Big prior move")
    gaps = [j for j in range(max(1, i - 119), i + 1)
            if o[j] / c[j - 1] - 1 >= 0.04 and v[j] >= 1.5 * np.mean(v[max(0, j - 50):j])]
    if gaps and gaps[-1] >= i - 30 and len(gaps) <= 2:
        edges.append("Early gap-up")
    # stage (Weinstein-style)
    if has200 and c[i] > s50[i] > s200[i] and s200up:
        stage = 2
    elif has200 and c[i] < s50[i] < s200[i] and s200[i] < s200[max(0, i - 20)]:
        stage = 4
    elif has200 and c[i] < s50[i] and c[i] > s200[i]:
        stage = 3
    elif not has200:
        stage = 2 if c[i] > s50[i] and s50[i] > s50[i - 10] else 0
    else:
        stage = 1
    # Brooks trend read on the daily chart
    if c[i] > e21[i] > s50[i] and e21[i] > e21[i - 5]:
        trend = "up"
    elif c[i] < e21[i] < s50[i] and e21[i] < e21[i - 5]:
        trend = "down"
    else:
        trend = "range"
    # pullback legs since the recent swing high (a bar with a higher high = end of a leg)
    sw = n - 15 + int(np.argmax(h[-15:])) if n >= 15 else 0
    # Each small bounce inside the pullback (a higher high followed by a lower high) ends a leg,
    # so legs = 1 + number of completed bounces; a bounce still in progress today counts too.
    legs = 0
    if sw < i and c[i] < h[sw]:
        legs = 1
        for j in range(sw + 2, i + 1):
            if h[j] > h[j - 1] and (j == i or h[j + 1] <= h[j]):
                legs += 1
    # Barb Wire: 3 heavily overlapping bars with a doji, near the 21 EMA
    def ov(a, b):
        top, bot = min(h[a], h[b]), max(l[a], l[b])
        return (top - bot) / max(1e-9, min(rng[a], rng[b])) if top > bot else 0.0
    dojis = sum(1 for j in (i - 2, i - 1, i) if rng[j] > 0 and abs(c[j] - o[j]) < 0.2 * rng[j])
    barb = int(ov(i, i - 1) > 0.7 and ov(i - 1, i - 2) > 0.7 and dojis >= 1
               and abs(c[i] / e21[i] - 1) <= adr / 100)
    # strong bear run: 4 of the last 5 bars bearish with falling closes (Brooks: wait for a 2nd entry)
    bear4 = int(sum(1 for j in range(i - 4, i + 1) if c[j] < o[j] and c[j] < c[j - 1]) >= 4)
    ext = float((c[i] / e21[i] - 1) / (adr / 100)) if adr > 0 else 0.0   # ADRs above the 21 EMA
    ups = 0
    for j in range(i, 0, -1):
        if c[j] > c[j - 1]:
            ups += 1
        else:
            break
    clim = int(ups >= 7 or ext >= 4)
    return dict(o=o, h=h, l=l, c=c, v=v, i=i, n=n, adr=adr, value20=value20, e10=e10, e21=e21,
                e65=e65, s10=s10, s50=s50, s200=s200, has200=has200, s200up=s200up, v50=v50,
                dcr=dcr, bar=bar, inside=inside, nr7=nr7, hi252=hi252, hh=hh, hh_idx=hh_idx, dh=dh,
                depth=depth, run=run, tight=tight, vd=vd, rsh=rsh, r3m=r3m, edges=edges,
                respects21=respects21, gaps=gaps, stage=stage, trend=trend, legs=legs, barb=barb,
                bear4=bear4, ext=ext, clim=clim, frozen=bool(h[i] <= l[i]))


def gate(R):
    return (R is not None and R["value20"] >= MIN_VALUE and R["c"][R["i"]] >= MIN_PRICE
            and R["adr"] >= MIN_ADR and not R["frozen"])


# ---------------------------------------------------------------- setups
def setups(R):
    """Every setup the stock shows today, as (key, trigger, stop, note)."""
    o, h, l, c, v, i = R["o"], R["h"], R["l"], R["c"], R["v"], R["i"]
    e21, s10, s50, e65, s200 = R["e21"], R["s10"], R["s50"], R["e65"], R["s200"]
    out = []
    stage2 = R["stage"] == 2
    trig_today = h[i] * 1.001

    # MA pullback (Brooks two-legged pullback to the EMA / Moglen key MA pullback)
    if stage2 and R["trend"] != "down":
        for name, ma in (("10 SMA", s10), ("21 EMA", e21), ("50 SMA", s50)):
            m = ma[i]
            respected = (name != "21 EMA" or R["respects21"]) and np.mean(c[-40:] > ma[-40:]) >= 0.75
            near = l[i] <= m * 1.015 and c[i] >= m * 0.99
            pulled = np.max(h[-10:]) > c[i] * 1.02
            quiet = np.mean(v[-3:]) < R["v50"]
            if respected and near and pulled and quiet:
                key = "pb" if R["legs"] >= 2 else "pb1"
                out.append((key, trig_today, min(l[i], m) * 0.995,
                            f"pullback to the {name} ({R['legs']} leg{'s' if R['legs'] != 1 else ''}) on light volume"))
                break

    # consolidation pivot on the right side of a base
    if stage2 and 5 <= R["dh"] <= 60 and R["depth"] <= 0.30:
        piv = float(np.max(h[i - 10:i]))
        hl_now, hl_before = float(np.min(l[-5:])), float(np.min(l[-15:-5]))
        if piv * 0.97 <= c[i] <= piv and R["tight"] <= 2.5 and hl_now > hl_before:
            key = "bo" if piv >= R["hh"] * 0.995 and R["dh"] >= 25 else "cp"
            stop = max(hl_now, e21[i]) if e21[i] < c[i] else hl_now
            out.append((key, piv * 1.001, stop * 0.995,
                        "pivot at the base high" if key == "bo" else "short-term pivot inside the base, higher low"))

    # launch pad: averages converge
    mas = [s10[i], e21[i], s50[i], e65[i]]
    spread = max(mas) / min(mas) - 1
    if (spread <= 0.03 and c[i] >= np.mean(mas) * 0.99 and R["has200"]
            and c[i] >= s200[i] * 0.97 and R["stage"] in (1, 2)):
        out.append(("lp", float(np.max(h[-5:])) * 1.001, float(np.min(l[-5:])) * 0.995,
                    f"10/21/50/65 averages within {spread * 100:.1f}% of each other"))

    # gapper: high-volume gap in the last 5 sessions, still holding
    recent = [j for j in R["gaps"] if j >= i - 4]
    if recent and len(R["gaps"]) <= 2:
        j = recent[-1]
        if v[j] >= 2 * R["v50"] and (h[j] - l[j]) > 0 and (c[j] - l[j]) / (h[j] - l[j]) >= 0.5 and c[i] >= l[j]:
            trig = max(c[j], h[i]) * 1.001 if j < i else c[j] * 1.001
            out.append(("gp", trig, float(np.min(l[j:i + 1])) * 0.995,
                        f"gap-up of {(o[j] / c[j - 1] - 1) * 100:.1f}% on {v[j] / R['v50']:.1f}x volume "
                        f"{'today' if j == i else str(i - j) + ' session(s) ago'}"))

    # key support reclaim / oops: undercut the 50 SMA or the 20-day low, closed back above
    lvl50 = s50[i]
    low20 = float(np.min(l[i - 22:i - 2]))
    for lvl, nm in ((lvl50, "50 SMA"), (low20, "20-day low")):
        if np.min(l[-3:]) < lvl < c[i] and c[i] > o[i] and R["stage"] in (1, 2, 3):
            out.append(("rc", trig_today, float(np.min(l[-3:])) * 0.995, f"undercut the {nm}, closed back above"))
            break
    return out


def evaluate(s, R, pct, gr, reg):
    """Run one gated stock through layers 2-6. Returns a row dict or None."""
    i = R["i"]
    c = R["c"][i]
    found = setups(R)
    if not found:
        return None
    max_stop = 6.0 if R["adr"] >= 5 else 5.0
    best = None
    for key, trig, stop, note in found:
        sp = (trig - stop) / trig * 100
        if stop >= trig or sp > max_stop or sp < 0.3:
            continue
        name, tier = SETUP_INFO[key]
        cand = (TIER_PTS[tier], -sp, key, trig, stop, sp, note)
        if best is None or cand > best:
            best = cand
    if best is None:
        return None
    _, _, key, trig, stop, sp, note = best
    name, tier = SETUP_INFO[key]
    rs = pct
    E = len(R["edges"]) >= 1
    Rk = rs >= 0.80
    G = None
    if gr is not None:
        sg, eg = gr
        vals = [x for x in (sg, eg) if x is not None]
        G = bool(vals) and max(vals) >= 25 if vals else None
    # hard gates: edges + RS (setup already present)
    if not (E and Rk):
        return None
    flags = []
    if R["clim"]:
        return None                     # climactic / extended: no tight logical stop, wait for a pullback
    if R["barb"] and key in ("cp", "bo", "lp"):
        flags.append("barb")            # Barb Wire: don't buy the breakout, wait
    weak = R["bar"] != "bull" or R["dcr"] < 0.5
    if weak:
        flags.append("weak bar")
    if R["bear4"]:
        flags.append("bear run")
    if not reg["on"]:
        flags.append("regime off")
    verdict = "WAIT" if flags else "TAKE"
    score = TIER_PTS[tier] + min(25, 5 * len(R["edges"])) + 15 * clip01((rs - 0.8) / 0.2)
    score += 10 if G else (-10 if G is False else 0)
    score += 10 if not weak else 0
    score -= 20 if not reg["on"] else 0
    score = int(round(max(0, min(100, score))))
    grade = "A" if score >= 75 else ("B" if score >= 60 else "C")
    base = reg["base"] + (5 if grade == "A" and len(R["edges"]) >= 3 and reg["on"] else 0)
    size = round(min(base, 20, RISK_PCT / sp * 100), 1)
    return dict(s=s, st=key, sn=name, tier=tier, v=verdict, sc=score, gr=grade, fl=flags, note=note,
                p=round(c, 2), r=round((c / R["c"][i - 1] - 1) * 100, 2), bs=round(trig, 2),
                sl=round(stop, 2), rk=round(sp, 2), sz=size, cap=min(base, 20), e21=round(R["e21"][i], 2),
                adr=round(R["adr"], 1), rs=round(rs * 100), ed=R["edges"],
                g=None if gr is None else [None if x is None else round(x) for x in gr],
                G=G, dcr=round(R["dcr"] * 100))


def features(R, pct, key):
    i = R["i"]
    c = R["c"][i]
    pc = lambda a: None if a is None or np.isnan(a) else round((c / a - 1) * 100, 1)
    vals = dict(
        c=round(c, 2), r=round((c / R["c"][i - 1] - 1) * 100, 2), dcr=round(R["dcr"] * 100),
        bar={"bull": 1, "bear": -1, "doji": 0}[R["bar"]], ins=int(R["inside"]), nr7=int(R["nr7"]),
        adr=round(R["adr"], 1), d21=pc(R["e21"][i]), d50=pc(R["s50"][i]),
        d200=pc(R["s200"][i]) if R["has200"] else None, s200up=int(R["s200up"]),
        dhi=round((c / R["hi252"] - 1) * 100, 1), run=round(R["run"] * 100), dh=int(R["dh"]),
        dep=round(R["depth"] * 100, 1), tg=round(R["tight"], 1), vd=round(R["vd"], 2),
        rs=round(pct * 100), rsh=R["rsh"], edges=R["edges"], stage=R["stage"], trend=R["trend"],
        legs=R["legs"], barb=R["barb"], bear4=R["bear4"], ext=round(R["ext"], 1), clim=R["clim"],
        e21=round(R["e21"][i], 2), s50=round(R["s50"][i], 2),
        s200=round(R["s200"][i], 2) if R["has200"] else None, setup=key,
        vd1=round(R["v"][i] / R["v50"], 2))
    return [vals[k] for k in F_KEYS]


# ---------------------------------------------------------------- forward checks (scoring only)
def check_day1(prev, data):
    """Day-1 result of the previous session's TAKE list. Uses bars AFTER that list was written."""
    if not prev or not prev.get("rows"):
        return None
    d0 = pd.Timestamp(prev["asOf"])
    trig = win = stop = skip = 0
    rets, day = [], None
    for r in prev["rows"]:
        if r.get("v") != "TAKE":
            continue
        x = data.get(r["s"])
        if x is None:
            continue
        nxt = x[x.index > d0]
        if not len(nxt):
            continue
        b = nxt.iloc[0]
        day = nxt.index[0]
        if b.h < r["bs"]:
            continue
        if b.o > r["bs"] * 1.015:        # opened too far above the trigger: the rules skip it
            skip += 1
            continue
        trig += 1
        entry = max(r["bs"], b.o)
        if b.l <= r["sl"]:
            ex = min(r["sl"], b.o)
            stop += 1
        else:
            ex = b.c
        ret = ex / entry - 1
        rets.append(ret)
        win += ret > 0
    n = sum(1 for r in prev["rows"] if r.get("v") == "TAKE")
    return dict(of=prev["asOf"], on=day.strftime("%Y-%m-%d") if day is not None else None, n=n,
                trig=trig, skip=skip, win=int(win), stop=stop,
                avg=round(float(np.mean(rets)) * 100, 2) if rets else None)


def check_day5(book, data):
    """5-session result for the oldest stored TAKE list that now has 5 bars after it."""
    out, keep = None, []
    for entry in book:
        d0 = pd.Timestamp(entry["asOf"])
        res = []
        ready = True
        for r in entry["rows"]:
            x = data.get(r["s"])
            if x is None:
                continue
            nxt = x[x.index > d0].iloc[:5]
            if len(nxt) < 5:
                ready = False
                break
            b0 = nxt.iloc[0]
            if b0.h < r["bs"] or b0.o > r["bs"] * 1.015:
                continue
            entry_px = max(r["bs"], b0.o)
            stopped = (nxt.l <= r["sl"]).any()
            hit5 = (nxt.h >= entry_px * 1.05).any()
            # system exit: stop first if stopped; else half at +5%, rest at day-5 close
            if stopped and not hit5:
                ret = r["sl"] / entry_px - 1
            elif hit5:
                ret = 0.5 * 0.05 + 0.5 * (max(nxt.iloc[-1].c, entry_px) / entry_px - 1)
            else:
                ret = nxt.iloc[-1].c / entry_px - 1
            res.append((stopped and not hit5, hit5, ret))
        if not ready:
            keep.append(entry)
            continue
        if out is None:
            out = dict(of=entry["asOf"], n=len(entry["rows"]), trig=len(res),
                       stop=sum(1 for x in res if x[0]), hit5=sum(1 for x in res if x[1]),
                       avg=round(float(np.mean([x[2] for x in res])) * 100, 2) if res else None)
        else:
            keep.append(entry)
    return out, keep


def load_prev():
    if not OUT.exists():
        return None
    try:
        txt = OUT.read_text(encoding="utf-8")
        return json.loads(re.search(r"const SYSTEM=(\{.*\});?\s*$", txt, re.S).group(1))
    except Exception:
        return None


# ---------------------------------------------------------------- main
def build(data, ix, fund):
    ix_c = ix["c"]
    reads = {}
    for s, x in data.items():
        try:
            R = read(x, ix_c)
        except Exception as e:
            print("skip", s, e)
            continue
        if R is not None:
            reads[s] = (R, x)
    last = pd.Series([x.index[-1] for _, x in reads.values()])
    if not len(last):
        return None
    as_of = last.mode().max()
    if (last == as_of).mean() < 0.7:
        print("Stocks disagree on the latest session (data still updating?), not publishing")
        return None
    # Rule zero for the index too: the regime is computed only from sessions up to as_of
    reg = regime(cut(ix, as_of))
    reads = {s: rx for s, rx in reads.items() if rx[1].index[-1] == as_of}
    gated = {s: R for s, (R, _) in reads.items() if gate(R)}
    pct = pd.Series({s: R["r3m"] for s, R in gated.items()}).rank(pct=True).to_dict() if gated else {}
    rows, allf = [], {}
    for s, R in gated.items():
        gr = growth(fund.get(s), as_of)
        row = evaluate(s, R, pct[s], gr, reg)
        if row:
            rows.append(row)
        allf[s] = features(R, pct[s], row["st"] if row else None)
    rows.sort(key=lambda r: (r["v"] != "TAKE", -r["sc"], r["rk"]))
    rows = rows[:MAX_ROWS]
    charts = {}
    for r in rows:
        R, x = reads[r["s"]]
        k = len(x)
        e21, s50 = R["e21"], R["s50"]
        sl = slice(max(0, k - CHART_BARS), k)
        charts[r["s"]] = [[d.strftime("%Y-%m-%d"), round(a, 2), round(b, 2), round(cc, 2), round(dd, 2),
                           int(vv), round(float(e), 2), None if np.isnan(m) else round(float(m), 2)]
                          for d, a, b, cc, dd, vv, e, m in zip(x.index[sl], R["o"][sl], R["h"][sl], R["l"][sl],
                                                               R["c"][sl], R["v"][sl], e21[sl], s50[sl])]
    return dict(as_of=as_of, reg=reg, rows=rows, all=allf, g=len(gated), charts=charts)


def _np(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return None if np.isnan(o) else float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    raise TypeError(type(o))


def main():
    syms = universe()
    print(f"System scan: {len(syms)} stocks")
    data = load_data(syms)
    ix = load_index()
    fund = load_fund()
    res = build(data, ix, fund)
    if res is None:
        print("No data, keeping the old file")
        return
    as_of = res["as_of"]
    prev = load_prev()
    if prev and prev.get("asOf") == as_of.strftime("%Y-%m-%d"):
        print("Same session as last run, keeping the old file")
        return
    d1 = check_day1(prev, data)
    hist = (prev or {}).get("hist", [])
    if d1:
        hist = (hist + [d1])[-60:]
    book = (prev or {}).get("book", [])
    if prev and prev.get("rows"):
        book = book + [{"asOf": prev["asOf"],
                        "rows": [{"s": r["s"], "bs": r["bs"], "sl": r["sl"]} for r in prev["rows"] if r["v"] == "TAKE"]}]
    d5, book = check_day5(book, data)
    hist5 = (prev or {}).get("hist5", [])
    if d5:
        hist5 = (hist5 + [d5])[-60:]
    out = {"asOf": as_of.strftime("%Y-%m-%d"),
           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "n": len(syms), "g": res["g"], "risk": RISK_PCT, "regime": res["reg"], "fk": F_KEYS,
           "rows": res["rows"], "all": res["all"], "prev": d1, "hist": hist, "prev5": d5,
           "hist5": hist5, "book": book[-10:]}
    OUT.write_text("const SYSTEM=" + json.dumps(out, separators=(",", ":"), default=_np) + ";\n", encoding="utf-8")
    OUT_CH.write_text("const SYSCHART=" + json.dumps(res["charts"], separators=(",", ":"), default=_np) + ";\n", encoding="utf-8")
    t = sum(r["v"] == "TAKE" for r in res["rows"])
    print(f"regime={res['reg']['phase']} gated={res['g']} setups={len(res['rows'])} take={t}")


if __name__ == "__main__":
    main()

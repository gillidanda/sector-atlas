#!/usr/bin/env python3
"""Daily momentum-burst / flag-breakout scan -> setups.js

Rules and models were learned from 1,212 hand-marked swing charts
(Stockbee momentum bursts + Qullamaggie flags and episodic pivots).

setups.js defines:  const SETUPS = {asOf, updated, n, t:[...], w:[...], e:[...]}
  t = TRIGGERS: today's bar is a breakout (launch) bar
  w = WATCHLIST: setup ready at today's close -> buy-stop above today's high tomorrow
  e = EP: gap-up episodic pivots today
Each row: s ticker, ty setup type, p close, r day %, pt setup points (0-8),
          sc model score 0-100 (if the model loaded), bs buy-stop, sl stop, sd stop distance in ADRs

Universe: the liquid stocks flagged l=1 in perf.js (run update_perf.py first).
Run:  python scripts/update_setups.py
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "mb"))
from mb_features import feats  # noqa: E402

BATCH = 150
MIN_BARS = 70

try:
    import joblib
    M = joblib.load(ROOT / "scripts" / "mb" / "models.joblib")
except Exception as e:  # rules still work without the model
    print("Model not loaded, using rules only:", e)
    M = None


def universe():
    txt = (ROOT / "perf.js").read_text(encoding="utf-8")
    perf = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", txt, re.S).group(1))
    d = perf["d"]
    liq = [s for s, v in d.items() if v.get("l") == 1]
    return liq or [s for s, v in d.items() if (v.get("v") or 0) >= 5]


def fetch(symbols):
    import yfinance as yf
    df = yf.download([s + ".NS" for s in symbols], period="10mo", interval="1d",
                     auto_adjust=True, group_by="ticker", threads=True, progress=False)
    out = {}
    for s in symbols:
        try:
            sub = df[s + ".NS"] if len(symbols) > 1 else df
            x = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
        except KeyError:
            continue
        x = x[(x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
        if len(x) >= MIN_BARS:
            x.columns = ["o", "h", "l", "c", "v"]
            x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
            out[s] = x
    return out


def points(F):
    chk = [
        F["run60"] >= 0.30,
        F["dist_ma50"] > 0 and F["ma50_slope"] > 0,
        F["ma_stack"] == 1,
        F["tight5"] <= 3.0,
        F["nr_prev"] <= 0.75 or F["prev_ret"] <= 0,
        abs(F["dist_ma10"]) <= 0.04,
        F["vcp"] <= 0.9,
        F["dist_ma20"] <= 0.15,
    ]
    return int(sum(bool(c) if c == c else False for c in chk))


def is_ep(F):
    return (F["gap"] >= 0.07 or (F["gap"] >= 0.04 and F["ret"] >= 0.15)) and F["clv"] >= 0.5


def is_trigger(F, pts):
    return (F["ret"] >= 0.03 or F["ret_atr"] >= 1.2) and F["clv"] >= 0.6 and F["bo5"] > 0 and pts >= 5


def setup_type(F):
    if is_ep(F): return "EP"
    if F["bars_since_hi"] <= 2: return "Continuation"
    if F["run60"] >= 0.30 and F["pullback"] <= 0.35: return "Flag"
    if F["pullback"] > 0.35: return "Recovery"
    return "Base breakout"


def score(model, cols, F):
    if M is None: return None
    try:
        x = np.array([[F[c] for c in cols]], float)
        return float(M[model].predict_proba(x)[0, 1])
    except Exception:
        return None


def scan(s, x):
    df = x.reset_index(drop=True)
    i = len(df) - 1
    rows = {}
    # ---- today's bar as a possible trigger / EP (setup measured as of yesterday)
    F = feats(df, i)
    ptsY = points(F)
    ts = score("trigger", M["T_cols"], F) if M else None
    adr = F["adr20"] or 1e-9
    base = dict(s=s, p=round(float(df.c[i]), 2), r=round(100 * F["ret"], 2))
    trig_model = ts is not None and ts >= M["thr_trigger"]
    if is_ep(F):
        rows["e"] = dict(base, ty="EP", pt=ptsY, sc=None if ts is None else round(100 * ts),
                         g=round(100 * F["gap"], 1), sl=round(float(df.l[i]), 2))
    if is_trigger(F, ptsY) or trig_model:
        rows["t"] = dict(base, ty=setup_type(F), pt=ptsY, sc=None if ts is None else round(100 * ts),
                         sl=round(float(df.l[i]), 2),
                         sd=round(float((df.c[i] - df.l[i]) / df.c[i] / adr), 2))
    # ---- watchlist for tomorrow: setup measured with data through today
    last = df.iloc[-1]
    df2 = pd.concat([df[["o", "h", "l", "c"]], pd.DataFrame([dict(o=last.c, h=last.c, l=last.c, c=last.c)])],
                    ignore_index=True)
    Fn = feats(df2, len(df2) - 1)
    ptsT = points(Fn)
    ws = score("setup", M["S_cols"], Fn) if M else None
    watch_model = ws is not None and ws >= M["thr_setup"]
    if (ptsT >= 6 or watch_model) and "t" not in rows and "e" not in rows:
        bs = float(df.h[i]) * 1.001
        sl = float(df.l[i])
        rows["w"] = dict(base, ty=setup_type(Fn), pt=ptsT, sc=None if ws is None else round(100 * ws),
                         bs=round(bs, 2), sl=round(sl, 2), sd=round(float((bs - sl) / bs / (Fn["adr20"] or 1e-9)), 2))
    return rows


def main():
    syms = universe()
    print(f"Scanning {len(syms)} stocks")
    out = {"t": [], "w": [], "e": []}
    as_of = None
    for k in range(0, len(syms), BATCH):
        got = fetch(syms[k:k + BATCH])
        for s, x in got.items():
            try:
                for key, row in scan(s, x).items():
                    out[key].append(row)
                d = x.index[-1]
                as_of = d if as_of is None or d > as_of else as_of
            except Exception as e:
                print("skip", s, e)
        print(f"  {min(k + BATCH, len(syms))}/{len(syms)}")
    key = lambda r: (-(r["sc"] if r.get("sc") is not None else -1), -r["pt"], -r["r"])
    for k in out: out[k].sort(key=key)
    out["w"] = out["w"][:150]
    res = {"asOf": as_of.strftime("%Y-%m-%d") if as_of is not None else None,
           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "n": len(syms), "model": M is not None, **out}
    (ROOT / "setups.js").write_text("const SETUPS=" + json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(f"triggers={len(out['t'])} watch={len(out['w'])} eps={len(out['e'])}")


if __name__ == "__main__":
    main()

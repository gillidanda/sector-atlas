#!/usr/bin/env python3
"""CAN SLIM screen (William O'Neil, How to Make Money in Stocks) -> canslim.js.

Checks each stock in perf.js against the letters the site has data for:
  C  latest quarter EPS up >= 25% on the same quarter a year earlier (base must be positive),
     and sales up >= 25% or sales growth speeding up over the last three quarters.
  A  yearly EPS up >= 25% in each of the last 3 years and ROE >= 17% (IndianAPI, data/ianapi.json).
  N  within 15% of the 52-week high and at / just through a base pivot:
     base = the last 7-65 weeks, depth at most 35%; pivot = the base's high.
  S  accumulation: up-day volume beats down-day volume over 50 days, and a breakout (if any)
     came on volume at least 40% above the 50-day average.
  L  RS Rating >= 80: 12-month price strength with the latest quarter counted twice
     (IBD style), ranked 1-99 against all stocks.
  I  FII + mutual fund/insurance holding rose over the last quarter (IndianAPI shareholding).
  M  Nifty 500 above its 21, 50 and 200-day averages = uptrend.
Buy point: pivot, do not buy more than 5% above it; stop 8% below the pivot.

Candles: the Dhan history cached by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl).
Run after update_perf.py, update_indices.py and update_fund.py.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "canslim.js"
OHLC_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"


def load_js(name, var):
    t = (ROOT / name).read_text(encoding="utf-8")
    return json.loads(t[t.index("{"):t.rstrip().rstrip(";").rindex("}") + 1])


def market():
    try:
        idx = load_js("indices.js", "IDX")
        for g in idx["g"]:
            for x in g["x"]:
                if x["n"] == "Nifty 500":
                    up = sum(int(x.get(k) or 0) for k in ("a21", "a50", "a200"))
                    st = ("Uptrend" if up == 3 else "Under pressure" if x.get("a200") else "Downtrend")
                    return {"st": st, "a21": x.get("a21"), "a50": x.get("a50"), "a200": x.get("a200"),
                            "fh": x.get("fh"), "c": x.get("c")}
    except Exception as e:
        print(f"Market check failed: {e}")
    return {"st": "Unknown"}


def growth(new, old):
    if new is None or old is None or old <= 0:
        return None
    return round((new / old - 1) * 100, 1)


def quarter_checks(q):
    """q: [[date, sales, eps, net, op], ...] newest first."""
    if not q:
        return None
    rows = sorted(q, key=lambda r: r[0], reverse=True)
    by = {r[0][:7]: r for r in rows}

    def ago(r):  # same quarter one year earlier
        d = pd.Timestamp(r[0]) - pd.DateOffset(years=1)
        return by.get(d.strftime("%Y-%m"))
    last = rows[0]
    prev = ago(last)
    if prev is None:
        return {"qd": last[0], "eps": None, "sal": None, "acc": None, "pass": None}
    eg = growth(last[2], prev[2])
    sg = growth(last[1], prev[1])
    # sales growth speeding up over the last three quarters (sequential QoQ growth, as YoY needs more history)
    acc = None
    if len(rows) >= 4 and all(r[1] and r[1] > 0 for r in rows[:4]):
        g = [rows[i][1] / rows[i + 1][1] - 1 for i in range(3)]
        acc = g[0] > g[1] > g[2]
    ok = eg is not None and eg >= 25 and ((sg is not None and sg >= 25) or bool(acc))
    return {"qd": last[0], "eps": eg, "sal": sg, "acc": acc, "pass": bool(ok)}


def annual_check(ia):
    """A: EPS growth >= 25% in each of the last 3 fiscal years, and ROE >= 17%."""
    ann = [r for r in (ia.get("ann") or []) if r[1] is not None]
    if len(ann) < 4:
        return None, None, ia.get("roe")
    g = []
    for i in range(3):
        new, old = ann[i][1], ann[i + 1][1]
        g.append(None if old is None or old <= 0 else round((new / old - 1) * 100, 1))
    roe = ia.get("roe") if ia.get("roe") is not None else ia.get("roe_ttm")
    ok = all(x is not None and x >= 25 for x in g) and roe is not None and roe >= 17
    return bool(ok), g, roe


def inst_check(ia):
    """I: FII + MF/insurance share of the company rose last quarter."""
    sh = ia.get("sh") or {}
    tot = {}
    for k in ("fii", "mf"):
        for d, v in sh.get(k) or []:
            if v is not None:
                tot[d] = tot.get(d, 0) + v
    ds = sorted(tot)
    if len(ds) < 2:
        return None, None, None
    now, prev = tot[ds[-1]], tot[ds[-2]]
    return bool(now > prev and now >= 1), round(now, 2), round(now - prev, 2)


def base_and_pivot(df):
    """Latest base: from the highest high 7-65 weeks back to today. Returns dict or None."""
    h, l, c, v = df["h"].values, df["l"].values, df["c"].values, df["v"].values
    n = len(c)
    if n < 60:
        return None
    look = min(n - 1, 325)
    # pivot = the highest high before the last 5 sessions, inside the last 325 sessions
    win = h[n - look:n - 5]
    if not len(win):
        return None
    i_piv = n - look + int(np.argmax(win))
    pivot = float(h[i_piv])
    low = float(np.min(l[i_piv:]))
    depth = (pivot - low) / pivot * 100
    last = float(c[-1])
    # breakout: a close above the pivot in the last 5 sessions
    bo = None
    for k in range(max(i_piv + 1, n - 5), n):
        if c[k] > pivot and (k == 0 or c[k - 1] <= pivot):
            bo = k
    length = (bo if bo is not None else n) - i_piv  # base length: pivot high to breakout (or today)
    av50 = float(np.nanmean(v[-51:-1])) if n > 51 else float(np.nanmean(v[:-1]))
    bo_vol = round(float(v[bo]) / av50, 2) if bo is not None and av50 else None
    dist = (last / pivot - 1) * 100
    if length < 25:  # high made under 5 weeks ago: no proper base yet (O'Neil: 5-7 weeks minimum)
        stage = "No base"
    elif depth > 35:
        stage = "Base too deep"
    elif last > pivot * 1.05:
        stage = "Extended"
    elif last > pivot:
        stage = "Breakout" if bo is not None else "Above pivot"
    elif last >= pivot * 0.95:
        stage = "Near pivot"
    else:
        stage = "In base"
    return {"piv": round(pivot, 2), "dep": round(depth, 1), "wk": round(length / 5), "dist": round(dist, 1),
            "stage": stage, "bov": bo_vol, "bod": str(df.index[bo].date()) if bo is not None else None}


def main(bars=None):
    perf = load_js("perf.js", "PERF")
    fund = load_js("fund.js", "FUND")["d"]
    ia_file = ROOT / "data" / "ianapi.json"
    IA = json.loads(ia_file.read_text()) if ia_file.exists() else {}
    if bars is None:
        if not OHLC_FILE.exists():
            sys.exit("No Dhan candles cached: keeping the old canslim.js")
        bars = pd.read_pickle(OHLC_FILE)
    # Dhan's daily history gets the newest day only early next morning: add it from nse-data
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_staircase import add_daily_files
    bars = {t: x for t, x in bars.items() if len(x)}
    add_daily_files(bars)
    syms = [s for s in perf["d"] if s in bars]
    # RS: IBD-style weighted 12-month performance, ranked 1-99
    raw = {}
    for s in syms:
        c = bars[s]["c"].dropna()
        if len(c) < 130:
            continue
        end = c.index[-1]

        def r(m):
            base = c[c.index <= end - pd.DateOffset(months=m)]
            return c.iloc[-1] / base.iloc[-1] - 1 if len(base) else None
        parts = [r(3), r(6), r(9), r(12)]
        if parts[0] is None or parts[1] is None:
            continue
        p = [x if x is not None else parts[1] for x in parts]  # younger stocks: fill with 6M
        raw[s] = 0.4 * p[0] + 0.2 * p[1] + 0.2 * p[2] + 0.2 * p[3]
    order = sorted(raw, key=raw.get)
    nrs = len(order)
    rs = {s: 1 + round(i / max(1, nrs - 1) * 98) for i, s in enumerate(order)}

    mk = market()
    out = {}
    for s in syms:
        df = bars[s].dropna(subset=["c"])
        if len(df) < 60:
            continue
        c, v = df["c"], df["v"].fillna(0)
        hi52 = float(df["h"].tail(250).max())
        last = float(c.iloc[-1])
        b = base_and_pivot(df)
        qc = quarter_checks((fund.get(s) or {}).get("q"))
        # S: up/down volume over 50 sessions
        ch = c.diff().tail(50)
        vv = v.tail(50)
        upv, dnv = float(vv[ch > 0].sum()), float(vv[ch < 0].sum())
        ud = round(upv / dnv, 2) if dnv > 0 else None
        av50 = float(v.iloc[-51:-1].mean()) if len(v) > 51 else float(v.mean())
        vr = round(float(v.iloc[-1]) / av50, 2) if av50 else None
        sh = (fund.get(s) or {}).get("sh")
        N = bool(b and last >= 0.85 * hi52 and b["stage"] in ("Near pivot", "Breakout", "Above pivot"))
        S = bool(ud is not None and ud >= 1 and (not b or b["bov"] is None or b["bov"] >= 1.4))
        L = rs.get(s, 0) >= 80
        C = qc["pass"] if qc else None
        ia = IA.get(s) or {}
        A, ag, roe = annual_check(ia) if ia.get("ann") else (None, None, None)
        I, inst, dinst = inst_check(ia) if ia.get("sh") else (None, None, None)
        letters = (C, A, N, S, L, I)
        sc = sum(1 for x in letters if x)
        tot = sum(1 for x in letters if x is not None)
        rec = {"rs": rs.get(s), "hi": round(last / hi52 * 100 - 100, 1), "ud": ud, "vr": vr,
               "C": C, "A": A, "N": N, "S": S, "L": L, "I": I, "sc": sc, "tot": tot}
        if ag:
            rec["ag"] = ag
        if roe is not None:
            rec["roe"] = round(roe, 1)
        if inst is not None:
            rec["inst"], rec["dinst"] = inst, dinst
        if qc:
            rec.update({"eps": qc["eps"], "sal": qc["sal"], "acc": qc["acc"], "qd": qc["qd"]})
        if sh:
            rec["fl"] = round(sh / 1e7, 1)  # shares, crore
        if b:
            rec.update(b)
            rec["buy"] = round(b["piv"] * 1.05, 2)
            rec["stop"] = round(b["piv"] * 0.92, 2)
        out[s] = rec
    asof = str(max(bars[s].index[-1] for s in syms).date())
    res = {"asOf": asof, "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "m": mk, "d": out}
    OUT.write_text("// Generated by scripts/update_canslim.py\nconst CANS=" +
                   json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    full = sum(1 for r in out.values() if r["sc"] == r["tot"] and r["tot"] >= 4)
    withA = sum(1 for r in out.values() if r["A"] is not None)
    print(f"CAN SLIM: {len(out)} stocks, {full} pass every letter checked; "
          f"{withA} have yearly data; market {mk['st']}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--zip":  # local test: candles from the OHLCV zip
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

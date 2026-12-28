#!/usr/bin/env python3
"""Sector orbit (RRG-style) data -> orbit.js

Daily closes of NSE sectoral and thematic indices from Dhan (since 2006 where available).
For each sector, against a benchmark (Nifty 500, or the average of all sectors):
  RS          = sector close / benchmark close
  RS-Ratio    = 100 * EMA(RS, 10) / SMA(RS, 63)          (trend of relative strength; 100 = in line)
  RS-Momentum = 100 + 10 * (RS-Ratio / RS-Ratio 10 days ago - 1) * 100 / 10
                (rate of change of RS-Ratio, centred on 100)
The exact JdK formulas are proprietary; this is a standard close approximation.

Consistency (on weekly points since the start of each index):
  * full orbits: the path's angle around (100, 100) turning one full circle clockwise,
    and how many weeks each orbit took
  * clockwise %: share of weekly steps turning clockwise
  * regularity: 100 x (1 - spread of orbit lengths / their average)
Each number is compared with the same sector's prices shuffled at random (the daily moves
kept, their order scrambled) 40 times, because this math pushes even random paths clockwise.

Run after update_indices.py (reuses the saved Dhan token).
  python scripts/update_orbit.py                 fetch from Dhan and write orbit.js
  python scripts/update_orbit.py --raw f.csv     also save the fetched closes
  python scripts/update_orbit.py --from f.csv    compute from saved closes (no Dhan)
"""
import json
import math
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "orbit.js"
sys.path.insert(0, str(Path(__file__).resolve().parent))

BENCH = {"n500": ("Nifty 500", 19)}
SECTORS = [  # (name, Dhan id, group)
    ("Bank", 25, "Sectoral"), ("Private Bank", 15, "Sectoral"), ("PSU Bank", 33, "Sectoral"),
    ("Financial Services", 27, "Sectoral"), ("IT", 29, "Sectoral"), ("Auto", 14, "Sectoral"),
    ("Pharma", 32, "Sectoral"), ("Healthcare", 447, "Sectoral"), ("FMCG", 28, "Sectoral"),
    ("Consumer Durables", 466, "Sectoral"), ("Metal", 31, "Sectoral"), ("Oil & Gas", 470, "Sectoral"),
    ("Realty", 34, "Sectoral"), ("Media", 30, "Sectoral"), ("Capital Markets", 803, "Sectoral"),
    ("Energy", 42, "Thematic"), ("Infrastructure", 43, "Thematic"), ("PSE", 41, "Thematic"),
    ("CPSE", 45, "Thematic"), ("Commodities", 39, "Thematic"), ("Consumption", 40, "Thematic"),
    ("MNC", 44, "Thematic"), ("Services", 46, "Thematic"), ("India Defence", 493, "Thematic"),
    ("India Manufacturing", 474, "Thematic"), ("Housing", 814, "Thematic"),
    ("India Digital", 473, "Thematic"), ("India Tourism", 815, "Thematic"),
]
WINDOWS = [("2023-01-01", None), ("2019-01-01", "2023-01-01"), ("2015-01-01", "2019-01-01"),
           ("2011-01-01", "2015-01-01"), ("2007-01-01", "2011-01-01"), ("2003-01-01", "2007-01-01")]
SHUFFLES = 40
DAILY_DAYS = 260          # last ~12 months shown day by day
SEED = 7


def log(m):
    print(m, flush=True)


# ------------------------------------------------------------------ data
def fetch_all():
    import requests
    import dhan_prices as dp
    cid = os.environ.get("DHAN_CLIENT_ID", "").strip()
    tok = None
    try:
        tok = dp.TOKEN_FILE.read_text().strip() or None
    except OSError:
        pass
    if cid and not tok:
        tok = dp.get_token(cid)
    if not (cid and tok):
        return backup()
    h = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
    to_default = (date.today() + timedelta(days=1)).isoformat()
    out = {}
    for name, sid in [(v[0], v[1]) for v in BENCH.values()] + [(s[0], s[1]) for s in SECTORS]:
        parts = []
        for frm, to in WINDOWS:
            body = {"securityId": str(sid), "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0,
                    "oi": False, "fromDate": frm, "toDate": to or to_default}
            j = {}
            for a in range(4):
                time.sleep(0.25)
                try:
                    r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=h, timeout=60)
                except Exception:
                    time.sleep(2); continue
                if r.status_code == 429 or r.status_code >= 500:
                    time.sleep(2 + a); continue
                j = r.json() if r.ok else {}
                break
            if not j.get("timestamp"):
                if parts:
                    break
                continue
            idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
            parts.append(pd.Series(j["close"], index=idx, dtype=float))
        if parts:
            s = pd.concat(parts)
            out[name] = s[~s.index.duplicated(keep="last")].sort_index()
            log(f"{name}: {len(out[name])} days from {out[name].index[0].date()}")
        else:
            log(f"{name}: no data")
        if not out and name == SECTORS[1][0]:          # Dhan answers nothing at all
            return backup()
    return pd.DataFrame(out).sort_index()


def backup():
    log("No index data from Dhan: using the saved history and NSE's daily files")
    try:
        import nse_backup
        x = nse_backup.index_frames()
        return pd.DataFrame({n: x[i]["c"] for n, i in [(v[0], v[1]) for v in BENCH.values()] + [(s[0], s[1]) for s in SECTORS] if i in x}).sort_index()
    except Exception as e:
        sys.exit(f"Index backup failed ({type(e).__name__}: {e}): keeping the old orbit.js")


def add_latest(px):
    """Dhan's history gets the newest day only early next morning: take that close from indices.js."""
    try:
        from update_indices import INDICES
        t = (ROOT / "indices.js").read_text(encoding="utf-8")
        rows = {r["n"]: r for g in json.loads(t[t.index("{"):t.rindex("}") + 1])["g"] for r in g["x"]}
        by_id = {sid: rows.get(n) for _, n, sid in INDICES}
        new = {}
        for name, sid in [(v[0], v[1]) for v in BENCH.values()] + [(s[0], s[1]) for s in SECTORS]:
            r = by_id.get(sid)
            if r and r.get("c") and name in px and pd.Timestamp(r["dt"]) > px.index[-1]:
                new.setdefault(pd.Timestamp(r["dt"]), {})[name] = float(r["c"])
        for d in sorted(new):
            if len(new[d]) >= 0.8 * px.shape[1]:
                px = pd.concat([px, pd.DataFrame([new[d]], index=[d], columns=px.columns, dtype=float)])
                log(f"Added {d.date()} from indices.js for {len(new[d])} indices")
    except Exception as e:
        log(f"Could not add the latest day: {e}")
    return px


# ------------------------------------------------------------------ RRG math
def rrg(close, bench):
    rs = close / bench
    ratio = 100 * rs.ewm(span=10, adjust=False).mean() / rs.rolling(63).mean()
    mom = 100 + 100 * (ratio / ratio.shift(10) - 1)
    return ratio, mom


def orbit_stats(x, y, sx, sy):
    """Weekly points -> (orbits, orbit lengths in weeks, clockwise share)."""
    a = np.unwrap(np.arctan2((y - 100) / sy, (x - 100) / sx))
    d = np.diff(a)
    if len(d) < 20:
        return 0, [], None
    cw = float((d < 0).mean())
    lengths, start, acc = [], 0, 0.0
    for i, step in enumerate(d):
        acc -= step                      # clockwise turning is a falling angle
        if acc >= 2 * math.pi:
            lengths.append(i + 1 - start)
            start, acc = i + 1, 0.0
        elif acc <= -2 * math.pi:        # a full turn the wrong way restarts the count
            start, acc = i + 1, 0.0
    return len(lengths), lengths, cw


def regularity(lengths):
    if len(lengths) < 3:
        return None
    m = np.mean(lengths)
    return max(0.0, 100 * (1 - np.std(lengths) / m)) if m else None


def weekly(s):
    return s.groupby(s.index.to_period("W-FRI")).last()


def analyse(px, bench_name):
    secs = [s[0] for s in SECTORS if s[0] in px.columns]
    if bench_name == "avg":
        rets = px[secs].pct_change(fill_method=None)
        bench = (1 + rets.mean(axis=1, skipna=True).fillna(0)).cumprod()
    else:
        bench = px[BENCH[bench_name][0]]
    res = {}
    for s in secs:
        c = px[s].dropna()
        c = c[c > 0]
        b = bench.reindex(c.index).ffill()
        x, y = rrg(c, b)
        ok = x.notna() & y.notna()
        if ok.sum() < 30:  # index too new for the RRG averages
            continue
        res[s] = (x[ok], y[ok], c, b)
    # common scale so the angle means the same on both axes
    allx = pd.concat([v[0] for v in res.values()]); ally = pd.concat([v[1] for v in res.values()])
    sx, sy = float((allx - 100).std()), float((ally - 100).std())
    rng = np.random.default_rng(SEED)
    stats = {}
    for s, (x, y, c, b) in res.items():
        wx, wy = weekly(x), weekly(y)
        n, lengths, cw = orbit_stats(wx.values, wy.values, sx, sy)
        # random baseline: same daily moves, order shuffled
        lr = np.diff(np.log(c.values))
        lr = np.where(np.isfinite(lr), lr, 0.0)
        rb_cw, rb_reg, rb_orb = [], [], []
        for _ in range(SHUFFLES):
            sh = pd.Series(np.exp(np.concatenate([[np.log(c.iloc[0])], np.log(c.iloc[0]) + np.cumsum(rng.permutation(lr))])),
                           index=c.index)
            rx, ry = rrg(sh, b)
            ok = rx.notna() & ry.notna()
            n2, l2, cw2 = orbit_stats(weekly(rx[ok]).values, weekly(ry[ok]).values, sx, sy)
            if cw2 is not None:
                rb_cw.append(cw2)
            rb_orb.append(n2)
            r2 = regularity(l2)
            if r2 is not None:
                rb_reg.append(r2)
        reg = regularity(lengths)
        years = (wx.index[-1].start_time - wx.index[0].start_time).days / 365.25
        cw_p = None if cw is None else float(np.mean([v >= cw for v in rb_cw])) if rb_cw else None
        st = {
            "since": x.index[0].strftime("%Y-%m-%d"), "years": round(years, 1),
            "orbits": n, "med": int(np.median(lengths)) if lengths else None,
            "min": int(min(lengths)) if lengths else None, "max": int(max(lengths)) if lengths else None,
            "len": lengths[-12:],
            "cw": None if cw is None else round(cw * 100, 1),
            "rcw": round(float(np.mean(rb_cw)) * 100, 1) if rb_cw else None,
            "cwp": None if cw_p is None else round(cw_p, 3),
            "reg": None if reg is None else round(reg),
            "rreg": round(float(np.mean(rb_reg))) if rb_reg else None,
            "rorb": round(float(np.mean(rb_orb)), 1) if rb_orb else None,
        }
        # verdict: does the real path rotate more steadily than its shuffled copies?
        if n < 3:
            v = "Too little history"
        else:
            beats_cw = cw_p is not None and cw_p <= 0.10
            beats_reg = reg is not None and st["rreg"] is not None and reg >= st["rreg"] + 10
            v = "Consistent" if beats_cw and beats_reg else "Somewhat" if beats_cw or beats_reg else "Random-like"
        st["v"] = v
        stats[s] = st
    return res, stats, sx, sy


def pack(series, start=None):
    s = series if start is None else series[series.index >= start]
    return [round(float(v) - 100, 2) for v in s.values]


def main():
    args = sys.argv[1:]
    if "--from" in args:
        px = pd.read_csv(args[args.index("--from") + 1], index_col=0, parse_dates=True)
    else:
        px = fetch_all()
        if "--raw" in args:
            px.to_csv(args[args.index("--raw") + 1])
    if px.empty or BENCH["n500"][0] not in px:
        sys.exit("No index data: keeping the old orbit.js")
    px = px[px.index.notna()].sort_index()
    if "--from" not in args:
        px = add_latest(px)
    px = px.where(px > 0)                      # Dhan sends 0 for some early days
    jump = px.pct_change(fill_method=None).abs() > 0.4
    px = px.mask(jump | jump.shift(-1, fill_value=False))   # drop one-day bad prints
    out = {"asOf": px.index[-1].strftime("%Y-%m-%d"),
           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "groups": {s[0]: s[2] for s in SECTORS}, "b": {}}
    for bname in ("n500", "avg"):
        res, stats, sx, sy = analyse(px, bname)
        dstart = px.index[-DAILY_DAYS]
        d_dates = [d for d in px.index if d >= dstart]
        w_dates = sorted({p.end_time.normalize() for v in res.values() for p in weekly(v[0]).index})
        daily, wk = {}, {}
        for s, (x, y, c, b) in res.items():
            xd, yd = x.reindex(d_dates), y.reindex(d_dates)
            daily[s] = [None if pd.isna(a) else [round(a - 100, 2), round(b_ - 100, 2)] for a, b_ in zip(xd.values, yd.values)]
            wx, wy = weekly(x), weekly(y)
            m = {p.end_time.normalize(): (a, b_) for p, a, b_ in zip(wx.index, wx.values, wy.values)}
            wk[s] = [None if d not in m else [round(m[d][0] - 100, 2), round(m[d][1] - 100, 2)] for d in w_dates]
        out["b"][bname] = {"sx": round(sx, 3), "sy": round(sy, 3), "stats": stats,
                           "d": {"dates": [d.strftime("%Y-%m-%d") for d in d_dates], "p": daily},
                           "w": {"dates": [min(d, px.index[-1]).strftime("%Y-%m-%d") for d in w_dates], "p": wk}}
        log(f"[{bname}] " + ", ".join(f"{s}: {v['v']} ({v['orbits']} orbits)" for s, v in stats.items()))
    def clean(o):
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [clean(v) for v in o]
        if isinstance(o, float) and not np.isfinite(o):
            return None
        return o
    out = clean(out)
    OUT.write_text("const ORB=" + json.dumps(out, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    log(f"Wrote orbit.js: {OUT.stat().st_size // 1024} KB, as of {out['asOf']}")


if __name__ == "__main__":
    main()

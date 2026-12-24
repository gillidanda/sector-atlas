#!/usr/bin/env python3
"""Daily market report -> report.js (Market report page).

Everything is worked out from the site's own files, with no download of its own:
  hist/*.json   daily closes (adjusted for splits), written by update_hist.py
  indices.js    index closes and changes, written by update_indices.py
  index.html    each stock's sector and company size
So run it after those two.

Per day, for the last 80 sessions:
  up4 / dn4     stocks that closed 4% or more above / below the day before
  r5 / r10      total up4 / total dn4 over 5 and 10 sessions (Stockbee's ratios)
  a10 .. a200   % of stocks above their 10, 20, 50 and 200-day average
For the newest day also: stocks 25% above their lowest / below their highest close of 65 sessions, the same with 13%
over 34 sessions (Stockbee's way), and stocks up or down 25% and 50% against 20 sessions ago; breadth by sector and by company size; Nifty 50 top movers.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "report.js"
SHOW = 80
MAS = (10, 20, 50, 200)
MIN_STOCKS = 5         # smaller sectors are left out of the sector table


def load_js(name):
    t = (ROOT / name).read_text(encoding="utf-8")
    return json.JSONDecoder().raw_decode(t[t.index("{"):])[0]


def load_closes():
    parts = []
    for f in sorted((ROOT / "hist").glob("20*.json")):
        h = json.loads(f.read_text())
        parts.append(pd.DataFrame(h["c"], index=pd.to_datetime(h["d"]), dtype=float))
    c = pd.concat(parts).sort_index()
    return c[~c.index.duplicated(keep="last")]


def load_groups():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA_ALL=") + len("const DATA_ALL="):])[0]
    return {t[0]: (sec["n"], t[1]) for sec in data for sub in sec["s"] for t in sub["x"]}


def pct(a, b):
    return round(100 * float(a) / float(b), 1) if b else None


def main():
    groups = load_groups()
    raw = load_closes()
    raw = raw[[s for s in raw.columns if s in groups]]
    if len(raw) < 260:
        sys.exit(f"Only {len(raw)} days of prices saved; kept the old report")
    c = raw.ffill(limit=5)                       # a stock may miss a few days
    traded = raw.notna()                         # but it only counts on days it traded
    day = (c / c.shift(1) - 1).where(traded)
    e = 1e-9
    up4, dn4 = (day >= .04 - e).sum(axis=1), (day <= -.04 + e).sum(axis=1)
    above, base = {}, {}
    for n in MAS:
        ma = c.rolling(n, min_periods=n).mean()
        ok = ma.notna() & traded
        above[n], base[n] = (c > ma) & ok, ok

    days = []
    for d in raw.index[-SHOW:]:
        i = raw.index.get_loc(d)
        r = {"d": d.strftime("%Y-%m-%d"), "up4": int(up4[d]), "dn4": int(dn4[d])}
        for k in (5, 10):
            down = int(dn4.iloc[i - k + 1:i + 1].sum())
            r[f"r{k}"] = round(int(up4.iloc[i - k + 1:i + 1].sum()) / max(down, 1), 2)
        for n in MAS:
            r[f"a{n}"] = pct(above[n].loc[d].sum(), base[n].loc[d].sum())
        days.append(r)

    last = raw.index[-1]

    def moved(n, x):
        ch = (c.loc[last] / c.iloc[-1 - n] - 1).where(traded.loc[last])
        return [int((ch >= x - e).sum()), int((ch <= -x + e).sum())]

    def swing(n, x):                             # from the lowest / highest close of the last n sessions
        w, p = c.iloc[-1 - n:], c.loc[last].where(traded.loc[last])
        return [int((p / w.min() - 1 >= x - e).sum()), int((p / w.max() - 1 <= -x + e).sum())]

    big = {"q25": swing(65, .25), "m25": moved(20, .25), "m50": moved(20, .50), "d13": swing(34, .13)}

    def breadth(stocks):
        return [pct(above[n].loc[last, stocks].sum(), base[n].loc[last, stocks].sum()) for n in MAS]

    secs = []
    for name in sorted({g[0] for g in groups.values()}):
        st = [s for s in raw.columns if groups[s][0] == name and traded.loc[last, s]]
        if len(st) >= MIN_STOCKS and not re.match(r"(new listings|others)", name, re.I):
            chg = day.loc[last, st].median()
            secs.append({"n": name, "k": len(st), "a": breadth(st), "c": round(100 * float(chg), 2)})
    secs.sort(key=lambda s: -(s["a"][2] or 0))
    caps = [{"n": n, "a": breadth([s for s in raw.columns if groups[s][1] == k])}
            for k, n in (("L", "Largecap"), ("M", "Midcap"), ("S", "Smallcap"))]

    asof = last.strftime("%Y-%m-%d")
    ix = {"dt": None, "main": [], "sec": [], "vix": None, "mv": []}
    try:
        g = {x["n"]: x["x"] for x in load_js("indices.js")["g"]}
        row = lambda x: {k: x.get(k) for k in ("n", "c", "d", "w", "m", "a21", "a50", "a200")}
        # an index whose own date differs from the report's date is left out, never mixed in
        broad = {x["n"]: x for x in g["Broad market"] if x.get("dt") == asof}
        ix["main"] = [row(broad[n]) for n in ("Nifty 50", "Sensex", "Nifty 500", "Nifty Midcap 100", "Nifty Smallcap 100",
                                               "Nifty Microcap 250") if n in broad]
        sect = [x for x in g["Sectoral"] if x.get("dt") == asof and x.get("d") is not None]
        ix["sec"] = sorted((row(x) for x in sect), key=lambda x: -x["d"])
        v = broad.get("India VIX")
        ix["vix"] = {"c": v["c"], "d": v["d"]} if v else None
        nifty = next((x for x in g["Broad market"] if x["n"] == "Nifty 50"), {})
        mv = sorted(([s, round(float(raw.loc[last, s]), 2), round(100 * float(day.loc[last, s]), 2)]
                     for s in nifty.get("k", []) if s in raw.columns and pd.notna(day.loc[last, s])), key=lambda r: -r[2])
        ix["mv"] = mv[:5] + mv[-5:] if len(mv) >= 10 else mv
        ix["dt"] = asof if ix["main"] else None
    except Exception as err:                     # the breadth part still works without the indices
        print(f"Index part skipped: {err}")

    t = day.loc[last].dropna()
    body = {"asOf": asof, "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "n": int(len(t)),
            "ad": [int((t > 0).sum()), int((t < 0).sum()), int((t == 0).sum())],
            "days": days, "big": big, "secs": secs, "caps": caps, "ix": ix}
    OUT.write_text("const REPORT=" + json.dumps(body, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + ";\n", encoding="utf-8")
    print(f"Wrote report.js: {asof}, {body['n']} stocks, {len(secs)} sectors, {len(ix['sec'])} sector indices")


if __name__ == "__main__":
    main()

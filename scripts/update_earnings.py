#!/usr/bin/env python3
"""Best earnings stocks -> earnings.js (Earnings page).

A stock qualifies when its earnings and sales keep rising:
  Quarters: EPS and sales both up on the same quarter a year earlier, for each of the latest
            quarters in a row (the streak). Year-on-year avoids seasonal swings.
  Years:    yearly EPS and yearly sales both up on the year before, for each of the latest years.
"Best" = at least 4 quarters and 3 years in a row.
Earnings Rating 1-99 (O'Neil / Minervini style), ranked against every stock: EPS growth (latest 12%,
4-quarter median 10%, acceleration 5%), sales growth (latest 8%, median 8%, acceleration 4%), net profit
growth 10%, net margin change 5%, 3-year EPS growth 10%, ROE 8%, consistency 20% (quarters of the last 4
with EPS and sales up, plus the quarterly and yearly rising streaks). "Code 33" (Minervini): EPS, sales and margins all
speeding up three quarters in a row. The page also lists shorter streaks.
The date each stock first made the best list is kept in data/earnings_hist.json.

Data: fund.js (quarters, Yahoo + IndianAPI) and data/ianapi.json (years). Run after update_fund.py.
"""
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "earnings.js"
HIST = ROOT / "data" / "earnings_hist.json"


def load_js(name):
    t = (ROOT / name).read_text(encoding="utf-8")
    return json.loads(t[t.index("{"):t.rstrip().rstrip(";").rindex("}") + 1])


def g(new, old):
    if new is None or old is None or old <= 0:
        return None
    return (new / old - 1) * 100


def quarter_streak(q):
    """q rows [date, sales, eps, net, op] newest first. Returns streak, latest EPS/sales growth, history."""
    by = {r[0][:7]: r for r in q}
    hist, streak, broke = [], 0, False
    for r in sorted(q, key=lambda r: r[0], reverse=True)[:8]:
        ago = by.get((pd.Timestamp(r[0]) - pd.DateOffset(years=1)).strftime("%Y-%m"))
        if not ago:
            break
        ge, gs = g(r[2], ago[2]), g(r[1], ago[1])
        up = ge is not None and gs is not None and ge > 0 and gs > 0
        hist.append([r[0], None if ge is None else round(ge, 1), None if gs is None else round(gs, 1)])
        if up and not broke:
            streak += 1
        else:
            broke = True
    return streak, hist


def year_streak(ann):
    """ann rows [end, eps, rev, ...] newest first."""
    rows = [r for r in ann if r[1] is not None and r[2] is not None]
    streak = 0
    for i in range(len(rows) - 1):
        if rows[i][1] > rows[i + 1][1] > 0 and rows[i][2] > rows[i + 1][2] > 0:
            streak += 1
        else:
            break
    cagr = None
    if len(rows) >= 4 and rows[3][1] > 0 and rows[0][1] > 0:
        cagr = round(((rows[0][1] / rows[3][1]) ** (1 / 3) - 1) * 100, 1)
    return streak, cagr, [[r[0][:4], r[1], r[2]] for r in rows[:5]]


def main():
    perf = load_js("perf.js")["d"]
    fund = load_js("fund.js")["d"]
    ia_file = ROOT / "data" / "ianapi.json"
    IA = json.loads(ia_file.read_text()) if ia_file.exists() else {}
    hist = json.loads(HIST.read_text()) if HIST.exists() else {}
    today = date.today().isoformat()
    out = {}
    allm, extra = {}, {}
    for s in perf:
        q = sorted((fund.get(s) or {}).get("q") or [], key=lambda r: r[0], reverse=True)
        by = {r[0][:7]: r for r in q}

        def yoy(r, i):
            ago = by.get((pd.Timestamp(r[0]) - pd.DateOffset(years=1)).strftime("%Y-%m"))
            return g(r[i], ago[i]) if ago else None

        def margin(r):
            return r[3] / r[1] * 100 if r and r[1] and r[3] is not None and r[1] > 0 else None
        eg = [yoy(r, 2) for r in q[:4]]          # EPS growth, newest first
        sg = [yoy(r, 1) for r in q[:4]]          # sales growth
        pg = [yoy(r, 3) for r in q[:4]]          # net profit growth
        mg = []                                  # net margin change vs a year earlier (points)
        for r in q[:4]:
            ago = by.get((pd.Timestamp(r[0]) - pd.DateOffset(years=1)).strftime("%Y-%m"))
            m1, m0 = margin(r), margin(ago)
            mg.append(None if m1 is None or m0 is None else m1 - m0)
        qs, _ = quarter_streak(q) if q else (0, [])
        ys, cagr, _ = year_streak((IA.get(s) or {}).get("ann") or [])
        roe = (IA.get(s) or {}).get("roe")

        def acc(x):  # latest growth minus the quarter before: positive = speeding up
            return x[0] - x[1] if len(x) > 1 and x[0] is not None and x[1] is not None else None
        # Minervini "code 33": EPS, sales and margins all speeding up for 3 quarters in a row
        def up3(x):
            return len(x) >= 3 and all(v is not None for v in x[:3]) and x[0] > x[1] > x[2]
        c33 = up3(eg) and up3(sg) and up3(mg)
        def med(x):
            v = sorted(a for a in x if a is not None)
            return v[len(v) // 2] if len(v) >= 3 else None
        ups = sum(1 for a, b in zip(eg, sg) if a is not None and b is not None and a > 0 and b > 0)
        allm[s] = (eg[0] if eg else None, med(eg), acc(eg), sg[0] if sg else None, med(sg), acc(sg),
                   pg[0] if pg else None, mg[0] if mg else None, cagr, roe, ups + min(qs, 8) / 2 + ys)
        extra[s] = {"pg": None if not pg or pg[0] is None else round(pg[0], 1),
                    "mg": None if not mg or mg[0] is None else round(mg[0], 1), "c33": c33,
                    "roe": None if roe is None else round(roe, 1)}
    cols = ["eps", "epsm", "eacc", "sal", "salm", "sacc", "prof", "marg", "cagr", "roe", "st"]
    # O'Neil / Minervini style: EPS, sales and profit growth, acceleration, margins, yearly growth, ROE
    # Consistency matters as much as the size of the jump: medians of the last 4 quarters and the streaks
    W = {"eps": .12, "epsm": .10, "eacc": .05, "sal": .08, "salm": .08, "sacc": .04, "prof": .10, "marg": .05,
         "cagr": .10, "roe": .08, "st": .20}
    df = pd.DataFrame.from_dict(allm, orient="index", columns=cols).astype(float)
    pct = df.rank(pct=True).fillna(0)
    comp = sum(pct[c] * w for c, w in W.items())
    rating = (1 + (comp.rank(pct=True, method="first") * 98).round()).clip(1, 99).astype(int).to_dict()
    for s in perf:
        q = (fund.get(s) or {}).get("q") or []
        qs, qh = quarter_streak(q) if q else (0, [])
        ys, cagr, yh = year_streak((IA.get(s) or {}).get("ann") or [])
        if not q and not yh:
            continue
        rec = {"qs": qs, "ys": ys, "qh": qh[:4], "yh": yh[:4], "er": rating.get(s)}
        rec.update({k: v for k, v in extra.get(s, {}).items() if v not in (None, False)})
        if cagr is not None:
            rec["cagr"] = cagr
        if qh:
            rec["eg"], rec["sg"] = qh[0][1], qh[0][2]
            rec["qd"] = qh[0][0]
        best = qs >= 4 and ys >= 3
        if best:
            hist.setdefault(s, today)
            rec["since"] = hist[s]
        else:
            hist.pop(s, None)
        out[s] = rec
    HIST.parent.mkdir(exist_ok=True)
    HIST.write_text(json.dumps(hist, separators=(",", ":"), sort_keys=True))
    res = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "d": out}
    OUT.write_text("// Generated by scripts/update_earnings.py\nconst EARN=" +
                   json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    nb = sum(1 for r in out.values() if r["qs"] >= 4 and r["ys"] >= 3)
    print(f"Earnings: {nb} best (4+ quarters and 3+ years rising), {len(out)} listed")


if __name__ == "__main__":
    main()

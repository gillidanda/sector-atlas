#!/usr/bin/env python3
"""Best earnings stocks -> earnings.js (Earnings page).

A stock qualifies when its earnings and sales keep rising:
  Quarters: EPS and sales both up on the same quarter a year earlier, for each of the latest
            quarters in a row (the streak). Year-on-year avoids seasonal swings.
  Years:    yearly EPS and yearly sales both up on the year before, for each of the latest years.
"Best" = at least 4 quarters and 3 years in a row.
Earnings Rating 1-99 (O'Neil / Minervini style), ranked against every stock, from the last 8 quarters
(each vs the same quarter a year earlier) and the yearly results: EPS 30% (latest, 8-quarter median,
quarters up out of 8, acceleration), sales 20% (latest, median, quarters up), net profit 15% (same),
net margin change 5%, 3-year EPS and sales growth 14%, ROE 7%, rising streaks 9%.
Fundamental Rating 1-99: only EPS and sales (the results card's two numbers), last 8 quarters year on year:
EPS 55% (latest 20%, median 20%, quarters up 10%, acceleration 5%), sales 45% (latest 15%, median 15%,
quarters up 10%, acceleration 5%).
Checklist: C = EPS +25% in each of the last 2 quarters; S = sales +25% or speeding up 3 quarters;
A = yearly EPS +25% a year over 3 years and up every year; R = ROE 17%+; E = EPS growth speeding up;
M = net margin up on a year ago. Code 33 (Minervini): EPS, sales and margins speeding up 3 quarters.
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
    allm, extra, sacc_map = {}, {}, {}
    for s in perf:
        q = sorted((fund.get(s) or {}).get("q") or [], key=lambda r: r[0], reverse=True)
        by = {r[0][:7]: r for r in q}

        def ago(r):
            return by.get((pd.Timestamp(r[0]) - pd.DateOffset(years=1)).strftime("%Y-%m"))

        def margin(r):
            return r[3] / r[1] * 100 if r and r[1] and r[3] is not None and r[1] > 0 else None
        eg, sg, pg, mg = [], [], [], []           # last 8 quarters, newest first, year-on-year
        for r in q[:8]:
            a0 = ago(r)
            if not a0:
                break
            eg.append(g(r[2], a0[2]))
            sg.append(g(r[1], a0[1]))
            pg.append(g(r[3], a0[3]))
            m1, m0 = margin(r), margin(a0)
            mg.append(None if m1 is None or m0 is None else m1 - m0)
        qs, _ = quarter_streak(q) if q else (0, [])
        ia = IA.get(s) or {}
        ys, cagr, _ = year_streak(ia.get("ann") or [])
        ann = [r for r in ia.get("ann") or [] if r[2] is not None]
        scagr = round(((ann[0][2] / ann[3][2]) ** (1 / 3) - 1) * 100, 1) \
            if len(ann) >= 4 and ann[3][2] > 0 and ann[0][2] > 0 else None
        roe = ia.get("roe")

        def med(x):
            v = sorted(a for a in x if a is not None)
            return v[len(v) // 2] if len(v) >= 3 else None

        def ups(x):
            return sum(1 for a in x if a is not None and a > 0)

        def first(x, i=0):
            return x[i] if len(x) > i else None
        e0, e1, e2 = first(eg), first(eg, 1), first(eg, 2)
        acc = None if e0 is None or e1 is None else e0 - e1

        def up3(x):
            return len(x) >= 3 and all(v is not None for v in x[:3]) and x[0] > x[1] > x[2]
        c33 = up3(eg) and up3(sg) and up3(mg)
        # O'Neil / Minervini checklist
        checks = {
            "C": e0 is not None and e1 is not None and e0 >= 25 and e1 >= 25,         # EPS +25% last 2 quarters
            "S": (first(sg) or -1) >= 25 or up3(sg),                                  # sales +25% or speeding up
            "A": cagr is not None and cagr >= 25 and ys >= 3,                         # yearly EPS +25%, 3 years up
            "R": roe is not None and roe >= 17,                                       # ROE 17%+
            "E": e0 is not None and e1 is not None and e0 > e1 and e0 > 0,            # EPS growth speeding up
            "M": (first(mg) or -1) > 0,                                               # net margin up on a year ago
        }
        s0, s1 = first(sg), first(sg, 1)
        sacc_map[s] = None if s0 is None or s1 is None else s0 - s1
        allm[s] = (e0, med(eg), ups(eg), acc, first(sg), med(sg), ups(sg), first(pg), med(pg), ups(pg),
                   first(mg), cagr, scagr, roe, min(qs, 8) + ys)
        extra[s] = {"pg": None if first(pg) is None else round(first(pg), 1),
                    "mg": None if first(mg) is None else round(first(mg), 1), "c33": c33,
                    "roe": None if roe is None else round(roe, 1), "scagr": scagr,
                    "eu": ups(eg), "su": ups(sg), "pu": ups(pg), "n8": len(eg),
                    "chk": "".join(k for k, v in checks.items() if v)}
    cols = ["eps", "epsm", "epsu", "eacc", "sal", "salm", "salu", "prof", "profm", "profu",
            "marg", "cagr", "scagr", "roe", "st"]
    # 8 quarters of EPS, sales and profit (size, typical level, how often up), speed-up, margins, years, ROE
    W = {"eps": .09, "epsm": .08, "epsu": .08, "eacc": .05,
         "sal": .06, "salm": .07, "salu": .07,
         "prof": .05, "profm": .05, "profu": .05,
         "marg": .05, "cagr": .08, "scagr": .06, "roe": .07, "st": .09}
    df = pd.DataFrame.from_dict(allm, orient="index", columns=cols).astype(float)
    pct = df.rank(pct=True).fillna(0)
    comp = sum(pct[c] * w for c, w in W.items())
    rating = (1 + (comp.rank(pct=True, method="first") * 98).round()).clip(1, 99).astype(int).to_dict()
    # Fundamental Rating: only EPS and sales, the two numbers on the results card (last 8 quarters, YoY)
    FW = {"eps": .20, "epsm": .20, "epsu": .10, "eacc": .05, "sal": .15, "salm": .15, "salu": .10, "sacc": .05}
    allm2 = {k: v for k, v in allm.items()}
    df2 = pd.DataFrame.from_dict({k: (v[0], v[1], v[2], v[3], v[4], v[5], v[6]) for k, v in allm2.items()},
                                 orient="index", columns=["eps", "epsm", "epsu", "eacc", "sal", "salm", "salu"]).astype(float)
    df2["sacc"] = pd.Series(sacc_map).astype(float)
    p2 = df2.rank(pct=True).fillna(0)
    comp2 = sum(p2[c] * w for c, w in FW.items())
    frating = (1 + (comp2.rank(pct=True, method="first") * 98).round()).clip(1, 99).astype(int).to_dict()
    for s in perf:
        q = (fund.get(s) or {}).get("q") or []
        qs, qh = quarter_streak(q) if q else (0, [])
        ys, cagr, yh = year_streak((IA.get(s) or {}).get("ann") or [])
        if not q and not yh:
            continue
        rec = {"qs": qs, "ys": ys, "er": rating.get(s), "fr": frating.get(s)}
        rec.update({k: v for k, v in extra.get(s, {}).items() if v not in (None, False, "")})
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

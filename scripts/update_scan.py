#!/usr/bin/env python3
"""Daily scan: combined momentum-leader rules -> scan.js

Rules combine Minervini (trend template + tight base), O'Neil (market direction + RS 80+),
Livermore (pivotal breakout from a tight range) and Qullamaggie / Stockbee checks.
Backtested on 419 liquid NSE stocks, Jun 2022 - Dec 2026, 0.4% costs (see SCAN.bt in scan.js).

scan.js defines:  const SCAN = {asOf, updated, n, mkt, s:[setups], w:[watch], b:[breakouts today], e:[EPs], tr:[forward-test trades], bt}
  s / w rows: s ticker, p close, rs RS rank, ba buy above, sl stop, rk risk %, tg target, d % away, bd badges, why (watch only)
  tr rows:    id, s ticker, sd setup date, ed entry date, en entry, sl stop, tg target, st status, xd exit date, xp exit price, res result %, lc last close, op open %, n sessions

Universe: the liquid stocks flagged l=1 in perf.js (run update_perf.py first).
Run:  python scripts/update_scan.py
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "scan.js"
BATCH = 150
MIN_BARS = 260
MIN_VALUE = 5e7          # Rs 5 Cr average daily traded value
COST = 0.004             # round-trip costs used for forward-test results
TIME_STOP = 40           # sessions
INDEX_SYMBOLS = ["^CRSLDX", "^NSEI"]   # Nifty 500, fallback Nifty 50

BACKTEST = {
    "universe": "419 liquid NSE stocks, Jun 2022 - Dec 2026, 0.4% round-trip costs, next-day buy-stop entry",
    "older": "Jun 2022 - Jun 2025: 349 trades, 44% won (39-50%), +2.5% per trade (+1.2 to +3.8). Random entries: +1.0%",
    "newer": "Jul 2025 - Dec 2026: 239 trades, 40% won (34-46%), +0.7% per trade (-0.7 to +2.1). Random entries: -0.9%",
    "portfolio": "10 positions, newer period: 8.6%/yr, worst drop 9%. Nifty 500 1.3%/yr, worst drop 14.8%",
    "verdict": "Beat every single trader's rule and random entries in both periods, but the recent edge is small and its range includes zero. A forward test, not advice.",
}


def r2(x):
    return None if x is None or x != x else round(float(x), 2)


def universe():
    txt = (ROOT / "perf.js").read_text(encoding="utf-8")
    perf = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", txt, re.S).group(1))
    d = perf["d"]
    liq = [s for s, v in d.items() if v.get("l") == 1]
    return liq or [s for s, v in d.items() if (v.get("v") or 0) >= 5]


def _clean(x):
    x = x[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
    x = x[(x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
    x.columns = ["o", "h", "l", "c", "v"]
    x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
    return x


def fetch(symbols):
    import yfinance as yf
    df = yf.download([s + ".NS" for s in symbols], period="18mo", interval="1d",
                     auto_adjust=True, group_by="ticker", threads=True, progress=False)
    out = {}
    for s in symbols:
        try:
            sub = df[s + ".NS"] if len(symbols) > 1 else df
            x = _clean(sub)
        except KeyError:
            continue
        if len(x) >= MIN_BARS:
            out[s] = x
    return out


def fetch_index():
    import yfinance as yf
    for sym in INDEX_SYMBOLS:
        try:
            df = yf.download(sym, period="18mo", interval="1d", auto_adjust=True, progress=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            if "Volume" not in df.columns:
                df["Volume"] = 0
            x = _clean(df)
            if len(x) >= 60:
                return sym, x
        except Exception as e:
            print("index fetch failed", sym, e)
    return None, None


# ---------------------------------------------------------------- features (mirror of the tested JS scanner)
def features(x):
    n = len(x)
    if n < MIN_BARS:
        return None
    O, H, L, C, V = (x[k].to_numpy(float) for k in "ohlcv")
    D = [d.strftime("%Y-%m-%d") for d in x.index]
    i = n - 1
    avg = lambda a, k, m: float(np.mean(a[k - m + 1:k + 1])) if k >= m - 1 else None
    rng = lambda a, b: (float(H[a:b].max()), float(L[a:b].min()))
    s50, s150, s200, s200b = avg(C, i, 50), avg(C, i, 150), avg(C, i, 200), avg(C, i - 21, 200)
    hi252, lo252 = float(H[i - 252:i].max()), float(L[i - 252:i].min())
    mx25, mn25 = rng(i - 24, i + 1)
    mx10, mn10 = rng(i - 9, i + 1)
    mx2, mn2 = rng(i - 39, i - 9)
    lo60 = float(L[i - 70:i - 10].min())
    tv = C * V
    rs = 0.4 * (C[i] / C[i - 63] - 1) + 0.2 * (C[i] / C[i - 126] - 1) + 0.2 * (C[i] / C[i - 189] - 1) + 0.2 * (C[i] / C[i - 252] - 1)
    pv, pb = rng(i - 25, i)
    m10b, n10b = rng(i - 10, i)
    adr_series = np.where(L > 0, H / L - 1, 0)
    return dict(D=D, O=O, H=H, L=L, C=C, V=V, i=i, date=D[i], c=float(C[i]), s50=s50, s150=s150, s200=s200, s200b=s200b,
                hi252=hi252, lo252=lo252, mx25=mx25, mn25=mn25, mx10=mx10, mn10=mn10, mx2=mx2, mn2=mn2, lo60=lo60,
                v10=avg(V, i, 10), v50=avg(V, i, 50), v10b=avg(V, i - 1, 10), v50b=avg(V, i - 1, 50),
                tv20=avg(tv, i, 20), adr=avg(adr_series, i, 20), rs=float(rs), pv=pv, pb=pb, m10b=m10b, n10b=n10b,
                frozen=O[i] == H[i] == L[i] == C[i])


def compute(data, idx_close, prev_setups, open_trades):
    """data: {sym: DataFrame o,h,l,c,v}; idx_close: pd.Series of index closes. Returns dict like the JS scanner."""
    F = {}
    last_dates = {}
    for s, x in data.items():
        f = features(x)
        if f:
            F[s] = f
            last_dates[f["date"]] = last_dates.get(f["date"], 0) + 1
    if not F:
        return None
    as_of = max(last_dates.items(), key=lambda kv: kv[1])[0]
    stale = [s for s in F if F[s]["date"] != as_of]
    for s in stale:
        del F[s]
    order = sorted(F, key=lambda s: F[s]["rs"])
    for k, s in enumerate(order):
        F[s]["rank"] = round(k / max(1, len(order) - 1) * 99)
    ic = idx_close.dropna()
    is50 = float(ic.iloc[-50:].mean())
    mkt = dict(d=ic.index[-1].strftime("%Y-%m-%d"), c=r2(ic.iloc[-1]), m50=r2(is50), on=bool(ic.iloc[-1] > is50))
    out = dict(asOf=as_of, mkt=mkt, s=[], w=[], b=[], e=[], newTrades=[], updates=[], stats=dict(scanned=len(F), stale=len(stale)))
    for s, f in F.items():
        c, i = f["c"], f["i"]
        if not (f["tv20"] and f["tv20"] >= MIN_VALUE) or f["frozen"]:
            continue
        trend = (c > f["s50"] > f["s150"] > f["s200"] and f["s200"] > f["s200b"]
                 and c >= 1.3 * f["lo252"] and c >= 0.75 * f["hi252"])
        t25 = (f["mx25"] - f["mn25"]) / f["mx25"]
        t10 = (f["mx10"] - f["mn10"]) / f["mx10"]
        tprev = (f["mx2"] - f["mn2"]) / f["mx2"]
        dry = f["v10"] < f["v50"]
        bd = []
        if trend and f["rank"] >= 70: bd.append("Minervini trend")
        if f["rank"] >= 80: bd.append("O'Neil RS %d" % f["rank"])
        if t10 <= 0.12 and t10 < 0.6 * tprev and dry: bd.append("VCP")
        if t25 <= 0.18: bd.append("Livermore range")
        if c >= 0.95 * f["hi252"]: bd.append("Near 52w high")
        if f["mx25"] / f["lo60"] >= 1.3: bd.append("Qulla 30% run")
        if c / f["C"][i - 1] >= 1.04 and f["V"][i] > f["V"][i - 1]: bd.append("Stockbee 4%")
        base = dict(s=s, p=r2(c), rs=f["rank"], adr=r2(f["adr"] * 100), bd=bd)
        bt25 = (f["pv"] - f["pb"]) / f["pv"]
        bt10 = (f["m10b"] - f["n10b"]) / f["m10b"]
        core = trend and bt25 <= 0.18 and f["v10b"] < f["v50b"]
        ba = r2(f["pv"] * 1.001)
        sl = r2(max(ba * 0.92, f["n10b"] * 0.995))
        plan = dict(pv=r2(f["pv"]), ba=ba, sl=sl, rk=r2((1 - sl / ba) * 100), tg=r2(ba * 1.2), bl=r2(f["n10b"]), d=r2((ba / c - 1) * 100))
        if mkt["on"] and core and f["rank"] >= 80 and bt10 <= 0.10 and f["pv"] * 0.95 <= c <= f["pv"]:
            out["s"].append({**base, **plan})
        elif core and f["rank"] >= 70 and bt10 <= 0.12 and f["pv"] * 0.92 <= c <= f["pv"]:
            why = ("market filter off" if not mkt["on"] else "RS below 80" if f["rank"] < 80
                   else "10-day range above 10%" if bt10 > 0.10 else "more than 5% below pivot")
            out["w"].append({**base, **plan, "why": why})
        core_b = trend and f["rank"] >= 80 and bt25 <= 0.18 and bt10 <= 0.10 and f["v10"] < f["v50"] * 1.3
        if core_b and f["pv"] < c <= f["pv"] * 1.05 and f["V"][i] >= 1.4 * f["v50"]:
            out["b"].append({**base, "pv": r2(f["pv"]), "vx": r2(f["V"][i] / f["v50"])})
        if f["O"][i] >= f["C"][i - 1] * 1.08 and c > f["O"][i] and f["V"][i] >= 3 * f["v50"] and f["C"][i - 1] <= f["C"][i - 120] * 1.25:
            out["e"].append({**base, "g": r2((f["O"][i] / f["C"][i - 1] - 1) * 100), "vx": r2(f["V"][i] / f["v50"]), "sl": r2(f["L"][i] * 0.995)})
    # yesterday's setups that triggered today -> new forward-test trades
    for p in prev_setups:
        f = F.get(p["s"])
        if not f or p.get("date", "") >= f["date"]:
            continue
        i = f["i"]
        if not f["H"][i] > p["ba"]:
            continue
        entry = max(float(f["O"][i]), p["ba"])
        if entry > p["ba"] * 1.05:
            continue
        sl = r2(max(entry * 0.92, (p.get("bl") or p["sl"]) * 0.995))
        stopped = f["L"][i] <= sl
        out["newTrades"].append(dict(id=f["date"] + "_" + p["s"], s=p["s"], sd=p.get("date"), ed=f["date"], en=r2(entry), sl=sl,
                                     tg=r2(entry * 1.2), st="stopped" if stopped else "open", xd=f["date"] if stopped else None,
                                     xp=sl if stopped else None, res=r2((sl / entry - 1 - COST) * 100) if stopped else None,
                                     mkt="on" if mkt["on"] else "off", n=0))
    # update open trades from their entry date (idempotent)
    for t in open_trades:
        f = F.get(t["s"])
        if not f or t["ed"] not in f["D"]:
            continue
        k0 = f["D"].index(t["ed"])
        res, n = None, 0
        for k in range(k0 + 1, f["i"] + 1):
            n += 1
            if f["L"][k] <= t["sl"]:
                res = ("stopped", f["D"][k], min(t["sl"], float(f["O"][k]))); break
            if f["H"][k] >= t["tg"]:
                res = ("target hit", f["D"][k], max(t["tg"], float(f["O"][k]))); break
            if n >= TIME_STOP:
                res = ("time exit", f["D"][k], float(f["C"][k])); break
        if res:
            out["updates"].append(dict(id=t["id"], st=res[0], xd=res[1], xp=r2(res[2]), res=r2((res[2] / t["en"] - 1 - COST) * 100), n=n))
        else:
            lc = float(f["C"][f["i"]])
            out["updates"].append(dict(id=t["id"], st="open", lc=r2(lc), op=r2((lc / t["en"] - 1) * 100), n=n))
    for k in ("s", "w", "b"):
        out[k].sort(key=lambda r: -r["rs"])
    out["w"] = out["w"][:60]
    return out


def load_prev():
    if not OUT.exists():
        return None
    try:
        return json.loads(re.search(r"const SCAN=(\{.*\});?\s*$", OUT.read_text(encoding="utf-8"), re.S).group(1))
    except Exception as e:
        print("could not read previous scan.js:", e)
        return None


def main():
    prev = load_prev() or {}
    syms = universe()
    print(f"Scanning {len(syms)} stocks")
    data = {}
    for k in range(0, len(syms), BATCH):
        data.update(fetch(syms[k:k + BATCH]))
        print(f"  {min(k + BATCH, len(syms))}/{len(syms)}")
    isym, ix = fetch_index()
    if ix is None:
        raise SystemExit("No index data; scan skipped")
    prev_setups = [dict(r, date=prev.get("asOf")) for r in prev.get("s", [])]
    trades = prev.get("tr", [])
    open_trades = [t for t in trades if t.get("st") == "open"]
    r = compute(data, ix["c"], prev_setups, open_trades)
    if not r:
        raise SystemExit("No usable data; scan skipped")
    if prev.get("asOf") == r["asOf"]:
        print("No new session since", r["asOf"], "- leaving scan.js unchanged")
        return
    by_id = {t["id"]: t for t in trades}
    for u in r["updates"]:
        if u["id"] in by_id:
            by_id[u["id"]].update(u)
    for t in r["newTrades"]:
        by_id.setdefault(t["id"], t)
    trades = sorted(by_id.values(), key=lambda t: (t.get("ed") or "", t["s"]), reverse=True)[:400]
    res = dict(asOf=r["asOf"], updated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), n=len(syms),
               idx=isym, mkt=r["mkt"], stats=r["stats"], s=r["s"], w=r["w"], b=r["b"], e=r["e"], tr=trades, bt=BACKTEST)
    OUT.write_text("const SCAN=" + json.dumps(res, separators=(",", ":")) + ";\n", encoding="utf-8")
    closed = [t for t in trades if t.get("st") not in (None, "open")]
    print(f"asOf={r['asOf']} market={'ON' if r['mkt']['on'] else 'OFF'} setups={len(r['s'])} watch={len(r['w'])} "
          f"breakouts={len(r['b'])} eps={len(r['e'])} new_trades={len(r['newTrades'])} closed_total={len(closed)}")


if __name__ == "__main__":
    main()

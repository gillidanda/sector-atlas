#!/usr/bin/env python3
"""One small file per trading day since 2015, for the "Past days" page (past.html).

data/past/days.json     every trading day that has a file, oldest first
data/past/symbols.json  stock symbols; a day file points at them by position, so names are only ever added at the end
data/past/YYYY/YYYY-MM-DD.bin   gzip of {"s":[...], "p":[...], "o":[...], "c":[...], "v":[...], "u":[...]}, one entry per stock:
   s  position in symbols.json (each number is the step from the one before)
   p  last close before that day, in paise
   o  open  minus last close, in paise
   c  close minus last close, in paise
   v  money traded that day, ₹ crore (close x shares, an estimate)
   (from 2027 also, for the setup charts: h = high minus the higher of open and close, l = lower of open and close
   minus low, both in paise; n = shares traded; x = Nifty 50 open, high, low, close)
   u  money traded on a usual day: the middle one of the 20 trading days before, ₹ crore (null = under 10 days known)
data/past/shares.json    {base, sh, splits, names}: number of shares on the base day, and every split/bonus after it
   (market cap on a day = its close x shares x the splits up to that day)
data/bars/N.bin         all daily candles of one stock to 2026-12-31 (made once); data/bars/YYYY-MM.bin: a finished month in one file
A file is never rewritten: its three prices are on the same basis, so its gains stay right after a later split.

Each evening: adds the days that are missing, from the candles cached by update_perf.py plus nse-data.
"""
import gzip
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "past"
CACHE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
MIN_STOCKS = 500          # fewer than this = a broken day, not a market day


def sig(x):
    """3 significant digits are enough for crores."""
    return None if x is None or not np.isfinite(x) else float(f"{x:.3g}")


def table(D):
    """D: date, sym, o, c, v (v already on the same basis as the prices). Adds last close, crore, usual day."""
    D = D[(D.o > 0) & (D.c > 0)].drop_duplicates(["sym", "date"], keep="last").sort_values(["sym", "date"], ignore_index=True)
    D["cr"] = D.c.astype(float) * D.v / 1e7
    g = D.groupby("sym", sort=False)
    D["p"] = g.c.shift()
    D["u"] = g.cr.transform(lambda x: x.shift().rolling(20, min_periods=10).median())
    return D[D.p > 0]


def write(T, days=None):
    """Write a file for each day of T (only those in days, if given). Returns the days written."""
    OUT.mkdir(parents=True, exist_ok=True)
    fs, fd = OUT / "symbols.json", OUT / "days.json"
    syms = json.loads(fs.read_text()) if fs.exists() else []
    have = set(json.loads(fd.read_text())) if fd.exists() else set()
    pos = {s: i for i, s in enumerate(syms)}
    done = []
    for d, x in T.groupby("date"):
        if (days is not None and d not in days) or len(x) < MIN_STOCKS:
            continue
        for s in sorted(set(x.sym) - set(pos)):
            pos[s] = len(syms)
            syms.append(s)
        x = x.assign(i=x.sym.map(pos)).sort_values("i")
        paise = lambda a: np.rint(a.astype(float) * 100).astype(int)
        p = paise(x.p)
        j = {"s": np.diff(x.i, prepend=0).tolist(), "p": p.tolist(), "o": (paise(x.o) - p).tolist(),
             "c": (paise(x.c) - p).tolist(), "v": [sig(a) for a in x.cr], "u": [sig(a) for a in x.u]}
        if "h" in x:
            o, c = paise(x.o), paise(x.c)
            j["h"] = (np.maximum(paise(x.h), np.maximum(o, c)) - np.maximum(o, c)).tolist()
            j["l"] = (np.minimum(o, c) - np.minimum(paise(x.l), np.minimum(o, c))).tolist()
            j["n"] = np.rint(x.v.fillna(0).astype(float)).astype(int).tolist()
            try:
                j["x"] = json.loads((ROOT / "data" / "nse-daily" / f"index-{d:%Y%m%d}.json").read_text())["nifty 50"]
            except (OSError, KeyError, ValueError):
                pass
        name = d.strftime("%Y-%m-%d")
        f = OUT / name[:4] / f"{name}.bin"
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(gzip.compress(json.dumps(j, separators=(",", ":")).encode(), 9, mtime=0))
        done.append(name)
    fs.write_text(json.dumps(syms, separators=(",", ":")))
    fd.write_text(json.dumps(sorted(have | set(done)), separators=(",", ":")))
    return done


def pack():
    """Put each finished month since 2027 into one file, so a chart does not need 20 small ones."""
    bars = ROOT / "data" / "bars"
    f = bars / "packs.json"
    packs = json.loads(f.read_text()) if f.exists() else []
    days = json.loads((OUT / "days.json").read_text())
    for m in sorted({d[:7] for d in days if d > "2026-12-31"} - {days[-1][:7]} - set(packs)):
        dd = [d for d in days if d[:7] == m]
        j = {"d": dd, "f": [json.loads(gzip.decompress((OUT / d[:4] / f"{d}.bin").read_bytes())) for d in dd]}
        (bars / f"{m}.bin").write_bytes(gzip.compress(json.dumps(j, separators=(",", ":")).encode(), 9, mtime=0))
        packs.append(m)
    f.write_text(json.dumps(packs))


def main():
    from update_staircase import add_daily_files
    bars = pd.read_pickle(CACHE)
    bars = {s: x for s, x in bars.items() if len(x)}
    add_daily_files(bars)
    have = json.loads((OUT / "days.json").read_text())
    last = pd.Timestamp(have[-1])
    t = (ROOT / "perf.js").read_text(encoding="utf-8")
    splits = json.JSONDecoder().raw_decode(t[t.index("{"):])[0].get("splits") or {}
    rows = []
    for s, x in bars.items():
        x = x[~x.index.duplicated(keep="last")].iloc[-60:]
        v = x["v"].to_numpy(float).copy()
        for e in splits.get(s, []):                      # prices are split-adjusted, share counts are not
            v[x.index < pd.Timestamp(e["ex"])] *= e["k"]
        rows.append(pd.DataFrame({"date": x.index, "sym": s, "o": x["o"].to_numpy(float), "h": x["h"].to_numpy(float),
                                  "l": x["l"].to_numpy(float), "c": x["c"].to_numpy(float), "v": v}))
    D = pd.concat(rows, ignore_index=True)
    new = {d for d in D.date.unique() if d > last}
    f = OUT / "shares.json"                              # share counts of new stocks, and new splits
    j = json.loads(f.read_text(encoding="utf-8"))
    fund = json.loads((ROOT / "data" / "fund.json").read_text())
    names = json.loads((ROOT / "data" / "ianapi.json").read_text())
    for s, e in splits.items():
        for x in e:
            if x["ex"] > j["base"] and s in j["sh"] and x["ex"] not in [y[0] for y in j["splits"].get(s, [])]:
                j["splits"].setdefault(s, []).append([x["ex"], x["k"]])
    for s in bars:
        sh = (fund.get(s) or {}).get("sh")
        if s not in j["sh"] and sh:
            j["sh"][s] = sh
            j["splits"].pop(s, None)
        if s not in j["names"] and (names.get(s) or {}).get("name"):
            j["names"][s] = names[s]["name"]
    f.write_text(json.dumps(j, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    done = write(table(D), new)
    pack()
    print("Past days added:", done or "none")


if __name__ == "__main__":
    main()

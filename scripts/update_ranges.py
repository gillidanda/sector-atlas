"""Price ranges of the last 1, 2, 3 ... trading days, as far back as the candles go, for the site's range filter and "4-week range" page.

A range only changes on the days that set a new high or low, so each list holds just those steps, as pairs:
[days, value, days, value, ...]. The value for N days is the one at the last step with days <= N.

data/days.json    {asOf, d:{SYM:[history, days, width %, ...]}}: highest high / lowest low - 1, every stock.
                  history = how many days the stock has.
                  Both files also have max: the longest range that can be asked for (most stocks go back that far).
data/ranges.json  {asOf, d:{SYM:{n, l:[lows], h:[highs], v, u:[[ago, max days, [lows], [highs]], ...]}}}: only stocks with
                  close above the 100- and 200-day EMA and the 100 above the 200 (from data/emas.json).
                  n = history, v = 5-day / 50-day volume. u = closed above its earlier range (of 1 to "max days" days)
                  in the last 3 days, and is still above it; oldest breakout first.

data/movers.json  {asOf, breadth, d:{SYM:[ADR %, had a 20% week in the last year (1/0), low and high of the last 10 days]}}:
                  for the "Big movers" page; stocks trading 1 crore+ a day. breadth = % of them above their 50-day EMA.

Candles: the Dhan history cached by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl) plus the newest days from nse-data.
Local test: python scripts/update_ranges.py --pkl bars.pkl
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from update_staircase import add_daily_files

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
OUT = ROOT / "data" / "ranges.json"
MOVERS = ROOT / "data" / "movers.json"
DAYS = ROOT / "data" / "days.json"    # for the "Range: last N days" filter


def boxes(x):
    """Lowest low and highest high of the last 1, 2, 3 ... days."""
    return (np.minimum.accumulate(x["l"].to_numpy(float)[::-1]),
            np.maximum.accumulate(x["h"].to_numpy(float)[::-1]))


def steps(a, digits):
    out, last = [], None
    for i, v in enumerate(a):
        v = round(float(v), digits)
        if v != last:
            out += [i + 1, v]
            last = v
    return out


def breakouts(x):
    c, out = x["c"].to_numpy(float), []
    for k in (3, 2, 1):
        if len(x) > k:
            lo, hi = boxes(x.iloc[:-k])
            n = int(np.searchsorted(hi, min(c[-k], c[-1])))    # hi only rises, so 1 ... n days are all broken
            if n:
                out.append([k - 1, n, steps(lo[:n], 2), steps(hi[:n], 2)])
    return out


def mover(x):
    c = x["c"].to_numpy(float)
    if len(c) < 130 or float((x["c"] * x["v"]).iloc[-20:].median()) < 1e7:
        return None
    week = c[5:] / c[:-5] - 1                            # gain of every 5-day stretch
    t = x.iloc[-10:]
    return [round(float(((x["h"] / x["l"] - 1) * 100).iloc[-20:].mean()), 2), int((week[-257:-5] >= .2).any()),
            round(float(t["l"].min()), 2), round(float(t["h"].max()), 2)]


def main(bars):
    bars = {s: x for s, x in bars.items() if len(x)}
    add_daily_files(bars)
    asof = max(x.index[-1] for x in bars.values())
    emas = json.loads((ROOT / "data" / "emas.json").read_text(encoding="utf-8"))["e"]
    out, seen, days, movers, up50 = {}, 0, {}, {}, []
    for s, x in sorted(bars.items()):
        if x.index[-1] != asof:
            continue
        x = x.dropna(subset=["o", "h", "l", "c"])
        x = x[(x[["o", "h", "l", "c"]] > 0).all(axis=1)]
        lo, hi = boxes(x)
        days[s] = [len(lo)] + steps((hi / lo - 1) * 100, 1)
        e = emas.get(s)
        m = mover(x)
        if m:
            movers[s] = m
            if e and e[3] is not None:
                up50.append(e[0] > e[3])
        if not e or len(e) < 6 or None in (e[4], e[5]):
            continue
        seen += 1
        if not (e[0] > e[4] > e[5]):
            continue
        out[s] = {"n": len(lo), "l": steps(lo, 2), "h": steps(hi, 2),
                  "v": round(float(x["v"].iloc[-5:].mean() / max(x["v"].iloc[-50:].mean(), 1)), 2), "u": breakouts(x)}
    longest = int(np.median([d[0] for d in days.values()]) - 10) if days else 0
    if seen < 500:
        sys.exit(f"Ranges: only {seen} stocks, keeping the old file")
    OUT.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "max": longest, "d": out}, separators=(",", ":")), encoding="utf-8")
    DAYS.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "max": longest, "d": days}, separators=(",", ":")), encoding="utf-8")
    if len(up50) >= 500:
        breadth = round(100 * sum(up50) / len(up50), 1)
        MOVERS.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "breadth": breadth, "d": movers}, separators=(",", ":")), encoding="utf-8")
        print(f"Big movers: {len(movers)} stocks, {breadth}% above the 50 EMA")
    print(f"Range by day: {len(days)} stocks")
    print(f"Range page: {len(out)} stocks above their 100 and 200 EMA, as of {asof:%Y-%m-%d}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--pkl":
        main(pd.read_pickle(sys.argv[2]))
    elif CACHE.exists():
        main(pd.read_pickle(CACHE))
    else:
        print("Ranges: no Dhan candle cache, keeping the old file.")

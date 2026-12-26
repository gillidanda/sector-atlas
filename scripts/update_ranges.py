"""Stocks moving sideways for 4 weeks in a long-term uptrend -> data/ranges.json, for the "4-week range" page.

Rules (the owner's): close above the 100- and 200-day EMA, 100-day above 200-day (from data/emas.json), and the last
20 trading days inside one range. Also: at least Rs 1 crore traded a day, and no clear drift up or down (the trend line
through the closes moves no more than 35% of the range's width). The page then filters by width and market cap.
  st "in"  still inside the range
  st "up"  closed above the top of its 20-day range within the last 3 days, and is still above it
Width = highest high / lowest low - 1, kept up to MAX_WIDTH.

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
WEEKS = ROOT / "data" / "weeks.json"    # for the "Range: last N weeks" filter
DAYS = 20
MAX_WIDTH = 20.0
DRIFT = 0.35
MIN_TURNOVER = 1e7


def box(w):
    """The range of these candles (low, high, width %), or None if they drift or swing too much."""
    hi, lo = float(w["h"].max()), float(w["l"].min())
    width = (hi / lo - 1) * 100
    drift = np.polyfit(np.arange(len(w)), w["c"] / w["c"].mean() * 100, 1)[0] * (len(w) - 1)
    return (lo, hi, width) if width <= MAX_WIDTH and abs(drift) <= DRIFT * width else None


def analyse(x):
    if len(x) < 85:
        return None
    if (x["c"] * x["v"]).tail(DAYS).median() < MIN_TURNOVER:
        return None
    c = float(x["c"].iloc[-1])
    r, st, ago = None, "in", 0
    for k in (3, 2, 1):                                  # did it close above an earlier range?
        b = box(x.iloc[-DAYS - k:-k])
        if b and float(x["c"].iloc[-k]) > b[1] and c > b[1]:
            r, st, ago = b, "up", k - 1
            break
    if r is None:
        r = box(x.iloc[-DAYS:])
        if r is None:
            return None
    lo, hi, width = r
    e = len(x) - DAYS - (ago + 1 if st == "up" else 0)   # first day of the range
    return {"st": st, "ago": ago, "lo": round(lo, 2), "hi": round(hi, 2), "w": round(width, 1),
            "pos": round((c - lo) / (hi - lo) * 100), "pre": round((float(x["c"].iloc[e - 1]) / float(x["c"].iloc[e - 41]) - 1) * 100),
            "vol": round(float(x["v"].iloc[-5:].mean() / x["v"].iloc[-50:].mean()), 2)}


def by_week(x):
    """Width % of the last 1, 2, 3 … 52 weeks (5 trading days each); stops where the stock's history stops."""
    n = min(len(x) // 5, 52)
    hi = np.maximum.accumulate(x["h"].to_numpy(float)[::-1][:n * 5])[4::5]
    lo = np.minimum.accumulate(x["l"].to_numpy(float)[::-1][:n * 5])[4::5]
    return [round(float(v), 1) for v in (hi / lo - 1) * 100]


def main(bars):
    bars = {s: x for s, x in bars.items() if len(x)}
    add_daily_files(bars)
    asof = max(x.index[-1] for x in bars.values())
    emas = json.loads((ROOT / "data" / "emas.json").read_text(encoding="utf-8"))["e"]
    out, seen, weeks = [], 0, {}
    for s, x in sorted(bars.items()):
        if x.index[-1] != asof:
            continue
        x = x.dropna(subset=["o", "h", "l", "c"])
        x = x[(x[["o", "h", "l", "c"]] > 0).all(axis=1)]
        weeks[s] = by_week(x)
        e = emas.get(s)
        if not e or len(e) < 6 or None in (e[4], e[5]):
            continue
        seen += 1
        if not (e[0] > e[4] > e[5]):
            continue
        r = analyse(x)
        if r:
            out.append({"s": s, **r})
    if seen < 500:
        sys.exit(f"Ranges: only {seen} stocks, keeping the old file")
    OUT.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "d": out}, separators=(",", ":")), encoding="utf-8")
    WEEKS.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "d": weeks}, separators=(",", ":")), encoding="utf-8")
    print(f"Range by week: {len(weeks)} stocks")
    print(f"4-week ranges: {len(out)} stocks, {sum(r['st'] == 'up' for r in out)} broke out, as of {asof:%Y-%m-%d}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--pkl":
        main(pd.read_pickle(sys.argv[2]))
    elif CACHE.exists():
        main(pd.read_pickle(CACHE))
    else:
        print("Ranges: no Dhan candle cache, keeping the old file.")

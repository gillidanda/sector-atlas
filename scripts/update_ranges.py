"""Price ranges of the last 1 to 52 weeks (a week = 5 trading days), for the site's range filter and "4-week range" page.

data/weeks.json   {asOf, d:{SYM:[width % for 1, 2, 3 ... weeks]}}: highest high / lowest low - 1, every stock.
data/ranges.json  {asOf, d:{SYM:{l:[lows], h:[highs], v, u:{weeks:[ago, low, high]}}}}: only stocks with close above the
                  100- and 200-day EMA and the 100 above the 200 (from data/emas.json). v = 5-day / 50-day volume.
                  u = closed above its earlier range of that many weeks in the last 3 days, and is still above it.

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
MAX_WEEKS = 52


def boxes(x):
    """Lowest low and highest high of the last 1, 2, 3 ... weeks; stops where the stock's history stops."""
    n = min(len(x) // 5, MAX_WEEKS) * 5
    lo = np.minimum.accumulate(x["l"].to_numpy(float)[::-1][:n])[4::5]
    hi = np.maximum.accumulate(x["h"].to_numpy(float)[::-1][:n])[4::5]
    return lo, hi


def breakouts(x):
    c, out = x["c"].to_numpy(float), {}
    for k in (1, 2, 3):                                  # the oldest breakout wins
        if len(x) > k + 5:
            for i, (lo, hi) in enumerate(zip(*boxes(x.iloc[:-k]))):
                if c[-k] > hi and c[-1] > hi:
                    out[str(i + 1)] = [k - 1, round(lo, 2), round(hi, 2)]
    return out


def main(bars):
    bars = {s: x for s, x in bars.items() if len(x)}
    add_daily_files(bars)
    asof = max(x.index[-1] for x in bars.values())
    emas = json.loads((ROOT / "data" / "emas.json").read_text(encoding="utf-8"))["e"]
    out, seen, weeks = {}, 0, {}
    for s, x in sorted(bars.items()):
        if x.index[-1] != asof:
            continue
        x = x.dropna(subset=["o", "h", "l", "c"])
        x = x[(x[["o", "h", "l", "c"]] > 0).all(axis=1)]
        lo, hi = boxes(x)
        weeks[s] = [round(float(v), 1) for v in (hi / lo - 1) * 100]
        e = emas.get(s)
        if not e or len(e) < 6 or None in (e[4], e[5]):
            continue
        seen += 1
        if not (e[0] > e[4] > e[5]):
            continue
        out[s] = {"l": [round(float(v), 2) for v in lo], "h": [round(float(v), 2) for v in hi],
                  "v": round(float(x["v"].iloc[-5:].mean() / max(x["v"].iloc[-50:].mean(), 1)), 2), "u": breakouts(x)}
    if seen < 500:
        sys.exit(f"Ranges: only {seen} stocks, keeping the old file")
    OUT.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "d": out}, separators=(",", ":")), encoding="utf-8")
    WEEKS.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "d": weeks}, separators=(",", ":")), encoding="utf-8")
    print(f"Range by week: {len(weeks)} stocks")
    print(f"Range page: {len(out)} stocks above their 100 and 200 EMA, as of {asof:%Y-%m-%d}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--pkl":
        main(pd.read_pickle(sys.argv[2]))
    elif CACHE.exists():
        main(pd.read_pickle(CACHE))
    else:
        print("Ranges: no Dhan candle cache, keeping the old file.")

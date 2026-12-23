"""Daily ADR history per stock, from the Dhan candles the nightly run already downloads.

Reads the candle cache written by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl: {SYM: DataFrame o,h,l,c,v}).
For each trading day: ADR = average of (high - low) / close * 100 over that day and the 19 days before it.
Writes data/adr_hist.json: {asOf, dates: [...], adr: {SYM: [value or null per date]}} for the last 252 days.
"""
import json
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
OUT = ROOT / "data" / "adr_hist.json"
KEEP_DAYS = 252
N = 20


def main():
    if not CACHE.exists():
        print("ADR history: no Dhan candle cache, skipped.")
        return
    bars = {t: x for t, x in pd.read_pickle(CACHE).items() if len(x)}
    # Dhan's daily history gets the newest day only early next morning: add it from nse-data
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_staircase import add_daily_files
    add_daily_files(bars)
    series = {}
    for sym, df in bars.items():
        df = df.dropna(subset=["h", "l", "c"])
        df = df[df["c"] > 0]
        if len(df) < N:
            continue
        rng = (df["h"] - df["l"]) / df["c"] * 100
        series[sym] = rng.rolling(N).mean().dropna()
    if not series:
        print("ADR history: no stock had enough candles.")
        return
    all_dates = sorted({d for s in series.values() for d in s.index})[-KEEP_DAYS:]
    dates = [d.strftime("%Y-%m-%d") for d in all_dates]
    idx = {d: i for i, d in enumerate(all_dates)}
    out = {}
    for sym, s in series.items():
        arr = [None] * len(all_dates)
        for d, v in s.items():
            if d in idx and v == v:
                arr[idx[d]] = round(float(v), 1)
        if any(x is not None for x in arr):
            out[sym] = arr
    OUT.write_text(json.dumps({"asOf": dates[-1], "dates": dates, "adr": out}, separators=(",", ":")),
                   encoding="utf-8")
    print(f"ADR history for {len(out)} stocks, {len(dates)} days, to {dates[-1]}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Daily closes by month -> hist/YYYY-MM.json + hist/index.json (for the "check a past date" box in Grid view).

The page uses them to rebuild the Week / Month / 1W / 1M / 3M / 6M table as it stood on any day of the last
year, with the same rules as update_perf.py. One file per month keeps loads small; a file is only rewritten
when its prices change. Separate from perf.js, so today's table is never touched.

Candles: the Dhan history cached by update_perf.py (about 20 months) plus the newest days from nse-data.
Local test: python scripts/update_hist.py --pkl panel.pkl  (a pickle of {symbol: DataFrame with column c}).
"""
import json
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "hist"
OHLC_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
KEEP_DAYS = 560          # 1 year of dates to pick + 6 months before the earliest one


def main(bars):
    sys.path.insert(0, str(ROOT / "scripts"))
    from update_staircase import add_daily_files
    add_daily_files(bars)
    closes = pd.DataFrame({s: d["c"] for s, d in bars.items() if len(d)}).sort_index()
    closes = closes[closes.index >= closes.index.max() - pd.Timedelta(days=KEEP_DAYS)]
    n = closes.notna().sum(axis=1)
    closes = closes[n >= 0.3 * n.max()]            # drop stray days with almost no prices
    # safety: a short or partial download must never wipe good history
    old = {}
    try:
        old = json.loads((OUT / "index.json").read_text())
    except Exception:
        pass
    span = (closes.index.max() - closes.index.min()).days
    if span < 400 or closes.shape[1] < 0.8 * old.get("n", 0):
        print(f"Price history: only {span} days / {closes.shape[1]} stocks this run; kept the saved history.")
        return
    OUT.mkdir(exist_ok=True)
    months = []
    for m, part in closes.groupby(closes.index.to_period("M")):
        key = str(m)
        months.append(key)
        body = {"d": [d.strftime("%Y-%m-%d") for d in part.index],
                "c": {s: [None if pd.isna(v) else round(float(v), 2) for v in part[s].values]
                      for s in part.columns if part[s].notna().any()}}
        text = json.dumps(body, separators=(",", ":"))
        f = OUT / f"{key}.json"
        if not f.exists() or f.read_text() != text:
            f.write_text(text)
    for f in OUT.glob("*.json"):                   # months that fell out of the window
        if f.stem not in months and f.name != "index.json":
            f.unlink()
    idx = {"months": months, "first": closes.index.min().strftime("%Y-%m-%d"),
           "last": closes.index.max().strftime("%Y-%m-%d"), "n": int(closes.shape[1])}
    (OUT / "index.json").write_text(json.dumps(idx))
    print(f"Price history: {len(months)} months, {idx['first']} to {idx['last']}, {closes.shape[1]} stocks")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--pkl":
        main(pd.read_pickle(sys.argv[2]))
    elif OHLC_FILE.exists():
        main(pd.read_pickle(OHLC_FILE))
    else:
        print("No Dhan price history this run; date-check history left as it was.")

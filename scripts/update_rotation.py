#!/usr/bin/env python3
"""Weekly sector / sub-sector returns for the last 12 months -> rotation.js (Rotation map, "Last 12 months").

For each week-end over the last 52 weeks it works out every stock's 1W / 1M / 3M / 6M return
(same calendar windows as update_perf.py) and keeps each group's median, the same number the
site uses for groups today. The page ranks the groups against each other for every week, so
the trail uses exactly the same strength and momentum as the current map.

Candles: the Dhan history cached by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl).
Run after update_perf.py.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "rotation.js"
OHLC_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
WEEKS = 52
OFFSETS = {"w": pd.DateOffset(weeks=1), "m": pd.DateOffset(months=1),
           "q": pd.DateOffset(months=3), "h": pd.DateOffset(months=6)}


def log(m):
    print(m, flush=True)


def load_groups():
    txt = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA(?:_ALL)?=(\[.*?\]);\s*(?:let DATA=DATA_ALL;\s*)?const CAPN", txt, re.S)
    data = json.loads(m.group(1))
    liq = set()
    try:
        p = (ROOT / "perf.js").read_text(encoding="utf-8")
        pd_ = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", p, re.S).group(1))["d"]
        liq = {s for s, v in pd_.items() if v.get("l") == 1}
    except Exception as e:
        log(f"No liquidity flags: {e}")
    return data, liq


def closes(bars):
    """Dates x tickers table of closes."""
    s = {t: x["c"] for t, x in bars.items() if x is not None and len(x)}
    df = pd.DataFrame(s).sort_index()
    return df[df.index.notna()]


def main(bars=None):
    data, liq = load_groups()
    if bars is None:
        if not OHLC_FILE.exists():
            sys.exit("No Dhan candles cached: keeping the old rotation.js")
        bars = pd.read_pickle(OHLC_FILE)
    # Dhan's daily history gets the newest day only early next morning: add it from nse-data
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_staircase import add_daily_files
    bars = {t: x for t, x in bars.items() if x is not None and len(x)}
    add_daily_files(bars)
    px = closes(bars)
    # trading days with enough stocks (ignore stray dates)
    cnt = px.notna().sum(axis=1)
    px = px[cnt >= 0.5 * cnt.max()]
    last = px.index[-1]
    # week-ends: the last trading day of each week, newest = the latest day
    wk = px.index.to_series().groupby(px.index.to_period("W-FRI")).max()
    dates = [d for d in wk.values if d <= last][-WEEKS - 1:]
    dates = [pd.Timestamp(d) for d in dates]
    if dates[-1] != last:
        dates.append(last)
    need = dates[0] - OFFSETS["h"]
    if px.index[0] > need:
        log(f"Note: history starts {px.index[0].date()}, 6M returns before {(px.index[0] + OFFSETS['h']).date()} are partial")
    ffill = px.ffill(limit=5)

    def rets(d):
        row = ffill.loc[d]
        out = {}
        for k, off in OFFSETS.items():
            base_idx = ffill.index[ffill.index <= d - off]
            if not len(base_idx):
                out[k] = pd.Series(np.nan, index=px.columns)
                continue
            base = ffill.loc[base_idx[-1]]
            r = (row / base - 1) * 100
            # a stock that did not trade on the day or the base day gives no return
            out[k] = r.where(px.loc[:d].iloc[-6:].notna().any())
        return out

    snaps = [rets(d) for d in dates]
    res = {}
    for uni in ("all", "liq"):
        keep = (lambda t: True) if uni == "all" else (lambda t: t in liq)
        sec_out, sub_out = {}, {}
        for sec in data:
            sec_list = [t[0] for sub in sec["s"] for t in sub["x"] if keep(t[0]) and t[0] in px.columns]
            for sub in sec["s"]:
                sub_list = [t[0] for t in sub["x"] if keep(t[0]) and t[0] in px.columns]
                if len(sub_list) >= 2:
                    sub_out[sec["n"] + "|" + sub["n"]] = [
                        [None if pd.isna(v) else round(float(v), 1) for v in (s[k][sub_list].median() for k in OFFSETS)]
                        for s in snaps]
            if sec_list:
                sec_out[sec["n"]] = [
                    [None if pd.isna(v) else round(float(v), 1) for v in (s[k][sec_list].median() for k in OFFSETS)]
                    for s in snaps]
        res[uni] = {"sec": sec_out, "sub": sub_out}
    payload = {"asOf": last.strftime("%Y-%m-%d"), "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "keys": list(OFFSETS), "dates": [d.strftime("%Y-%m-%d") for d in dates], "u": res}
    OUT.write_text("const ROT=" + json.dumps(payload, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    log(f"Wrote rotation.js: {len(dates)} weeks ({dates[0].date()} to {dates[-1].date()}), "
        f"{len(res['all']['sec'])} sectors, {len(res['all']['sub'])} sub-sectors, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()

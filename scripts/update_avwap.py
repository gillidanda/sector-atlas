"""Anchored VWAP lines per stock for the "AVWAP filters" box (Brian Shannon style, independent version).

AVWAP = sum(price * volume) / sum(volume) from an anchor day until now, price = (open+high+low+close)/4.
Lines, same as the owner's ChartScript indicator:
  ytd  from the first trading day of the year       apr  from 1 April (start of the financial year)
  hi   from the highest high of the last 252 days   lo   from the lowest low of the last 252 days
  gap  from the latest opening gap of 4% or more, up or down (last 252 days)
A stock listed after an anchor date uses its listing day. hi and lo restart when a new high or low forms.

Splits and bonuses: Dhan corrects old prices for them but NOT old volumes, which would bend every AVWAP that
starts before the split. data/splits.json lists them ({SYM: {ex-date: ratio}}; first filled from NSE's corporate
actions page, April 2025 to December 2026). New ones are found here every night by comparing the unadjusted
closes kept in nse-data with Dhan's corrected history, and from the "splits" list in perf.js.

Candles: the Dhan history cached by update_perf.py (RUNNER_TEMP/dhan_ohlc.pkl) plus the newest days from nse-data.
Writes data/avwap.json: {asOf, lines, a: {SYM: [close, [line values], [days since the anchor],
  [days since the close crossed above the line, null if not in the last 5 days], 5-day average, the day before's,
  50-day average, 10-day average, 20-day average (null if there are too few days),
  [is it sloping up? 1/0, null if unknown: ytd, apr, hi, lo, gap, 5-, 10-, 20-, 50-day average]]},
  Slope = against 5 trading days ago, but against the day before for the 5-day average (like the indicator's colour).
  days: the last 300 trading days}.
Writes data/avwap_days.bin for the "Your date" row: the line from EVERY one of those days, per stock in the order of
"a". First uint16 line / close * 10000 (0 = none; each value stored as the change from the day before it, which
packs smaller), then uint8 days since the cross (255 = none).
Local test: python scripts/update_avwap.py --pkl bars.pkl
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"
OUT = ROOT / "data" / "avwap.json"
OUT_DAYS = ROOT / "data" / "avwap_days.bin"
SPLITS = ROOT / "data" / "splits.json"
LINES = ["ytd", "apr", "hi", "lo", "gap"]
LOOK = 252
GAP = 0.04
CROSS = 5      # remember a cross for this many sessions
MIN_BARS = 2       # a new listing has a line from its first days
DAYS = 300


def raw_closes():
    """{SYM: {date: close as traded that day}} from the daily files in nse-data."""
    rows = {}
    for f in sorted((ROOT / "nse-data").glob("*.csv")):
        try:
            df = pd.read_csv(f, skipinitialspace=True, dtype=str)
            df.columns = [c.strip() for c in df.columns]
            for s, ser, d, c in zip(df["SYMBOL"], df["SERIES"], df["DATE1"], df["CLOSE_PRICE"]):
                if ser.strip() in ("EQ", "BE"):
                    rows.setdefault(s.strip(), {})[pd.to_datetime(d.strip(), format="%d-%b-%Y")] = float(c)
        except Exception as e:
            print(f"{f.name} skipped: {e}")
    return rows


def load_splits(bars):
    """Saved list + the ones update_perf.py noted + new ones found from the daily files. Saves the list back."""
    from update_perf import neat_ratio
    try:
        sp = json.loads(SPLITS.read_text(encoding="utf-8"))
    except Exception:
        sp = {}
    before = json.dumps(sp, sort_keys=True)

    def add(sym, ex, k, why):
        near = [e for e in sp.get(sym, {}) if abs((pd.Timestamp(e) - pd.Timestamp(ex)).days) <= 7]
        if not near:
            sp.setdefault(sym, {})[ex] = round(k, 4)
            print(f"Split/bonus added: {sym} x{k:g} on {ex} ({why})")

    try:
        t = (ROOT / "perf.js").read_text(encoding="utf-8")
        for s, ev in (json.JSONDecoder().raw_decode(t[t.index("{"):])[0].get("splits") or {}).items():
            for e in ev:
                add(s, e["ex"], e["k"], "perf.js")
    except Exception as e:
        print(f"perf.js splits not read: {e}")
    for s, days in raw_closes().items():
        c = bars[s]["c"] if s in bars else None
        if c is None:
            continue
        same = [d for d in sorted(days) if d in c.index and c[d] > 0]
        off = [d for d in same if neat_ratio(days[d] / float(c[d]))]
        if off:
            later = c.index[c.index > off[-1]]
            if len(later):
                add(s, later[0].strftime("%Y-%m-%d"), neat_ratio(days[off[-1]] / float(c[off[-1]])), "daily files")
    if json.dumps(sp, sort_keys=True) != before:
        SPLITS.write_text(json.dumps(dict(sorted(sp.items())), separators=(",", ":")), encoding="utf-8")
    return sp


def fix_splits(df, events):
    """Volumes before each ex-date in today's share count; prices too if the history has not been corrected yet."""
    df = df.copy()
    for ex, k in sorted(events.items()):
        old = df.index < pd.Timestamp(ex)
        if not old.any() or old.all():
            continue
        move = float(df["c"][~old].iloc[0]) / float(df["c"][old].iloc[-1])
        if abs(np.log(move * k)) < abs(np.log(move)):   # price really fell by the split ratio: not corrected
            df.loc[old, ["o", "h", "l", "c"]] /= k
        df.loc[old, "v"] *= k
    # A few Dhan histories change scale on the wrong day (e.g. JSWDULUX, 19 Feb 2026). A one-day jump the size of
    # the stock's own split can only be that, as NSE's daily limits rule it out: put older prices on today's scale.
    for k in {k for k in events.values() if k >= 2}:
        c = df["c"].to_numpy(float)
        move = np.log(c[1:] / c[:-1])
        for i in np.flatnonzero(np.abs(np.abs(move) - np.log(k)) < 0.2) + 1:
            df.iloc[:i, [df.columns.get_loc(x) for x in "ohlc"]] *= k if move[i - 1] > 0 else 1 / k
    return df


def analyse(df, days):
    df = df.dropna(subset=["o", "h", "l", "c"])
    df = df[(df[["o", "h", "l", "c"]] > 0).all(axis=1)]
    n = len(df)
    if n < MIN_BARS:
        return None
    o, h, l, c = (df[k].to_numpy(float) for k in "ohlc")
    v = np.nan_to_num(df["v"].to_numpy(float))
    pv = np.concatenate([[0], np.cumsum((o + h + l + c) / 4 * v)])
    cv = np.concatenate([[0], np.cumsum(v)])
    last = df.index[-1]
    apr = pd.Timestamp(last.year if last.month >= 4 else last.year - 1, 4, 1)
    s = max(0, n - LOOK)
    start = {"ytd": int(df.index.searchsorted(pd.Timestamp(last.year, 1, 1))),
             "apr": int(df.index.searchsorted(apr)),
             # the most recent bar wins a tie, like the indicator
             "hi": n - 1 - int(np.argmax(h[s:][::-1])),
             "lo": n - 1 - int(np.argmin(l[s:][::-1]))}
    g = np.flatnonzero(np.abs(o[1:] / c[:-1] - 1) >= GAP) + 1
    g = g[g >= s]
    start["gap"] = int(g[-1]) if len(g) else None

    vals, ages, cross, rise = [], [], [], []
    for k in LINES:
        a = start[k]
        if a is None or cv[n] - cv[a] <= 0:
            vals.append(None), ages.append(None), cross.append(None), rise.append(None)
            continue

        def line(i):
            q = cv[i + 1] - cv[a]
            return (pv[i + 1] - pv[a]) / q if q > 0 else None

        vals.append(round(line(n - 1), 2))
        ages.append(n - 1 - a)
        old = line(n - 6) if a <= n - 6 else None
        rise.append(None if old is None else int(line(n - 1) > old))
        x = None
        for i in range(n - 1, max(a, n - 1 - CROSS), -1):
            now, before = line(i), line(i - 1)
            if now and before and c[i] > now and c[i - 1] <= before:
                x = n - 1 - i
                break
        cross.append(x)
    # the line from every day in "days" (a stock listed later: from its listing day)
    A = df.index.searchsorted(days)
    A0 = np.minimum(A, n - 1)

    def lines(i):
        q = cv[i + 1] - cv[A0]
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where((A < n) & (A0 <= i) & (q > 0), (pv[i + 1] - pv[A0]) / q, np.nan)

    rel = np.nan_to_num(np.clip(np.round(lines(n - 1) / c[-1] * 10000), 1, 65535)).astype(np.uint16)
    ago = np.full(len(days), 255, np.uint8)
    for x in range(min(CROSS, n - 1) - 1, -1, -1):
        i = n - 1 - x
        ago[(c[i] > lines(i)) & (c[i - 1] <= lines(i - 1))] = x
    row = [round(c[-1], 2), vals, ages, cross, round(c[-5:].mean(), 2), round(c[-6:-1].mean(), 2),
           round(c[-50:].mean(), 2) if n >= 50 else None,
           round(c[-10:].mean(), 2) if n >= 10 else None, round(c[-20:].mean(), 2) if n >= 20 else None,
           rise + [int(c[-5:].mean() >= c[-6:-1].mean()) if n >= 6 else None] +
           [int(c[-w:].mean() > c[-w - 5:-5].mean()) if n >= w + 5 else None for w in (10, 20, 50)]]
    return row, np.diff(rel, prepend=np.uint16(0)), ago


def main(bars):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_staircase import add_daily_files
    bars = {t: x for t, x in bars.items() if len(x)}
    add_daily_files(bars)   # Dhan's daily history gets the newest day only early next morning
    splits = load_splits(bars)
    asof = max(x.index[-1] for x in bars.values())
    seen = pd.Series(0, index=sorted({d for x in bars.values() for d in x.index[-DAYS - 50:]}))
    for x in bars.values():
        seen[x.index[-DAYS - 50:]] += 1
    days = seen.index[seen >= 0.3 * seen.max()][-DAYS:]   # without stray days that have almost no prices
    out, rels, agos = {}, [], []
    for t, x in sorted(bars.items()):
        if (asof - x.index[-1]).days > 10:   # not trading any more: an old line would mislead
            continue
        r = analyse(fix_splits(x, splits[t]) if t in splits else x, days)
        if r:
            out[t] = r[0]
            rels.append(r[1])
            agos.append(r[2])
    if len(out) < 500:
        sys.exit(f"AVWAP: only {len(out)} stocks, keeping the old file")
    OUT.write_text(json.dumps({"asOf": asof.strftime("%Y-%m-%d"), "lines": LINES,
                               "days": [d.strftime("%Y-%m-%d") for d in days], "a": out},
                              separators=(",", ":")), encoding="utf-8")
    OUT_DAYS.write_bytes(np.array(rels, "<u2").tobytes() + np.array(agos, "u1").tobytes())
    print(f"AVWAP lines for {len(out)} stocks, as of {asof:%Y-%m-%d}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--pkl":
        main(pd.read_pickle(sys.argv[2]))
    elif CACHE.exists():
        main(pd.read_pickle(CACHE))
    else:
        print("AVWAP: no Dhan candle cache, keeping the old file.")

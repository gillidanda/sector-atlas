#!/usr/bin/env python3
"""Fetch end-of-day prices for every ticker in index.html and write perf.js.

perf.js defines one global:  const PERF = {asOf, updated, d: {TICKER: {p, w, m, q, h}}}
  p = last close, w/m/q/h = % return over 1 week / 1 month / 3 months / 6 months.

Price history comes from the Dhan Data API (adjusted for splits and bonuses) when the
Dhan secrets are set; Yahoo fills in any stock Dhan does not return, or everything if
Dhan is not set up. Files in nse-data/ (NSE "Full Bhavcopy" uploads and the daily
dhan_DDMMYYYY.csv) add or override the latest days.

Run:  python scripts/update_perf.py
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BATCH = 150
LIQUID_N = 1100  # keep the most-traded stocks, similar in size to 'actively traded' lists
PERIODS = {  # rolling windows: key -> pandas DateOffset
    "w": pd.DateOffset(weeks=1),   # rolling 1 week (used for strength/ratings)
    "m": pd.DateOffset(months=1),  # last 30-31 days
    "q": pd.DateOffset(months=3),  # last 90-91 days
    "h": pd.DateOffset(months=6),
}


def base_dates(last_date):
    """Calendar cut-offs. The base price is the last close ON OR BEFORE each date,
    so weekends and holidays are skipped automatically.
    tw = this week (so base = last close before Monday), tm = this month (last close of previous month)."""
    monday = last_date - pd.Timedelta(days=last_date.weekday())
    month_start = last_date.replace(day=1)
    d = {
        "tw": monday - pd.Timedelta(days=1),
        "tm": month_start - pd.Timedelta(days=1),
    }
    for k, off in PERIODS.items():
        d[k] = last_date - off
    return d


def load_tickers():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA(?:_ALL)?=(\[.*?\]);\s*(?:let DATA=DATA_ALL;\s*)?const CAPN", html, re.S)
    data = json.loads(m.group(1))
    return sorted({t[0] for sec in data for sub in sec["s"] for t in sub["x"]})


def compute_returns(close: pd.Series):
    """close: daily closes indexed by date. Returns (last_date, last_price, {key: pct|None})."""
    close = close.dropna()
    if len(close) < 2:
        return None
    last_date, last = close.index[-1], float(close.iloc[-1])
    out = {}
    for key, target in base_dates(last_date).items():
        base = close[close.index <= target]
        # no price on/before the target date -> stock listed too recently for this window
        out[key] = round((last / float(base.iloc[-1]) - 1) * 100, 2) if len(base) else None
    return last_date, last, out


def trend_info(close: pd.Series):
    """52-week-high distance and moving-average trend flags (EMA10/50/200 on daily closes)."""
    close = close.dropna()
    if len(close) < 60:
        return {}
    last = float(close.iloc[-1])
    hi = float(close[close.index > close.index[-1] - pd.DateOffset(years=1)].max())
    out = {"dh": round((last / hi - 1) * 100, 1)}  # % below the 52-week high (0 = at the high)
    e10 = float(close.ewm(span=10, adjust=False).mean().iloc[-1])
    e50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    out["a10"] = 1 if last > e10 else 0
    out["a50"] = 1 if last > e50 else 0
    if len(close) >= 200:
        e200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
        out["a200"] = 1 if last > e200 else 0
        out["u"] = 1 if (last > e50 and e50 > e200 and last > e200) else 0  # uptrend
    return out


def traded_value(close: pd.Series, vol: pd.Series):
    """Median daily traded value (Rs crore) over the last 20 sessions."""
    tv = (close * vol).dropna().tail(20)
    return round(float(tv.median()) / 1e7, 2) if len(tv) >= 10 else None


def fetch(symbols):
    """Download daily closes and volumes. Returns {symbol: (close_series, volume_series)}."""
    import yfinance as yf

    df = yf.download(
        [s + ".NS" for s in symbols], period="14mo", interval="1d",
        auto_adjust=True, group_by="ticker", threads=True, progress=False,
    )
    res = {}
    for s in symbols:
        try:
            sub = df[s + ".NS"] if len(symbols) > 1 else df
            col, vol = sub["Close"].copy(), sub["Volume"].copy()
        except KeyError:
            continue
        col.index = pd.to_datetime(col.index).tz_localize(None).normalize()
        vol.index = col.index
        col = col.dropna()
        if len(col) >= 2:
            res[s] = (col, vol.reindex(col.index))
    return res


NSE_SERIES = {"EQ", "BE", "BZ", "SM", "ST", "E1", "IV", "RR", "GB", "GS"}


HIST_URL = "https://api.dhan.co/v2/charts/historical"
HIST_DAYS = 600  # about 20 months: 12 months of weekly rotation history + 6-month returns
OHLC = {}        # {ticker: DataFrame o,h,l,c,v} from Dhan, cached for update_tl.py
OHLC_FILE = Path(__import__("os").environ.get("RUNNER_TEMP", "/tmp")) / "dhan_ohlc.pkl"


def fetch_dhan(tickers):
    """{ticker: (close, volume)} daily history from Dhan; {} if Dhan is not set up or fails."""
    import os
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date, timedelta
    try:
        import requests
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import dhan_prices as dp
    except Exception as e:
        print(f"Dhan history unavailable: {e}")
        return {}
    client_id = os.environ.get("DHAN_CLIENT_ID", "").strip()
    if not client_id:
        return {}
    token = None
    try:
        token = dp.TOKEN_FILE.read_text().strip() or None
    except OSError:
        pass
    if not token:
        token = dp.get_token(client_id)
    if not token:
        print("Dhan history: no usable token, using Yahoo.")
        return {}
    try:
        ids = dp.security_ids(tickers)
    except Exception as e:
        print(f"Dhan history: instrument list failed ({e}), using Yahoo.")
        return {}

    headers = {"access-token": token, "client-id": client_id, "Content-Type": "application/json",
               "Accept": "application/json"}
    frm = (date.today() - timedelta(days=HIST_DAYS)).isoformat()
    to = (date.today() + timedelta(days=1)).isoformat()   # toDate is not inclusive
    lock, last = threading.Lock(), [0.0]
    refused = [0]

    def wait_turn():  # stay under Dhan's 5 requests per second
        with lock:
            gap = 0.22 - (time.time() - last[0])
            if gap > 0:
                time.sleep(gap)
            last[0] = time.time()

    def one(item):
        t, sid = item
        if refused[0] >= 10:
            return t, None
        body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
                "expiryCode": 0, "oi": False, "fromDate": frm, "toDate": to}
        for attempt in range(3):
            wait_turn()
            try:
                r = requests.post(HIST_URL, headers=headers, json=body, timeout=30)
            except Exception:
                continue
            if r.status_code == 429:
                time.sleep(1 + attempt)
                continue
            if r.status_code in (401, 403):
                refused[0] += 1
                return t, None
            if not r.ok:
                return t, None
            j = r.json()
            ts, cl, vo = j.get("timestamp") or [], j.get("close") or [], j.get("volume") or []
            if not ts or len(ts) != len(cl):
                return t, None
            idx = (pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata")
                   .normalize().tz_localize(None))
            close = pd.Series(cl, index=idx, dtype=float)
            vol = pd.Series(vo if len(vo) == len(cl) else [float("nan")] * len(cl), index=idx, dtype=float)
            keep = ~close.index.duplicated(keep="last")
            try:  # full candles, saved for the TraderLion scanner (scripts/update_tl.py)
                op, hi, lo = j.get("open") or [], j.get("high") or [], j.get("low") or []
                if len(op) == len(hi) == len(lo) == len(cl):
                    OHLC[t] = pd.DataFrame({"o": op, "h": hi, "l": lo, "c": cl, "v": vol.values},
                                           index=idx, dtype=float)[keep].sort_index()
            except Exception:
                pass
            return t, (close[keep].sort_index(), vol[keep].sort_index())
        return t, None

    out = {}
    with ThreadPoolExecutor(4) as pool:
        for t, res in pool.map(one, ids.items()):
            if res is not None and len(res[0]):
                out[t] = res
    if refused[0] >= 10:
        print("Dhan history: requests refused (token or Data API subscription); using Yahoo for the rest.")
    print(f"Dhan history: {len(out)} of {len(tickers)} stocks.")
    if OHLC:
        try:
            pd.to_pickle(OHLC, OHLC_FILE)
        except Exception as e:
            print(f"Could not cache candles: {e}")
    return out


def load_nse(tickers):
    """Read nse-data/sec_bhavdata_full_*.csv -> {date: {ticker: (close, prev_close, volume)}}."""
    want, out = set(tickers), {}
    for f in sorted((ROOT / "nse-data").glob("*.csv")):
        try:
            df = pd.read_csv(f, skipinitialspace=True, dtype=str)
            df.columns = [c.strip() for c in df.columns]
            df = df.apply(lambda c: c.str.strip())
            df = df[df["SERIES"].isin(NSE_SERIES) & df["SYMBOL"].isin(want)]
            day = {}
            for r in df.itertuples(index=False):
                date = pd.to_datetime(r.DATE1, format="%d-%b-%Y")
                if r.SYMBOL not in day:
                    day[r.SYMBOL] = (float(r.CLOSE_PRICE), float(r.PREV_CLOSE), float(r.TTL_TRD_QNTY))
            if day:
                out.setdefault(date, {}).update(day)
                print(f"NSE file {f.name}: {len(day)} stocks for {date.date()}")
        except Exception as e:  # a bad file must never stop the update
            print(f"Skipping {f.name}: {e}")
    return out


SPLITS = {}   # {ticker: [{ex, k, sh0}]}: recent splits/bonuses, saved in perf.js; update_fund.py uses them for share counts


def neat_ratio(x):
    """Split/bonus size as a simple fraction (2, 5, 2.5, 1.5 ...), else None (e.g. a demerger)."""
    from fractions import Fraction
    f = Fraction(x).limit_denominator(5)
    return float(f) if (x >= 1.15 or x <= 0.6) and f and abs(float(f) / x - 1) < 0.005 else None


def save_split(t, date, ratio):
    k, ex = neat_ratio(ratio), date.strftime("%Y-%m-%d")
    if k and not any(e["ex"] == ex for e in SPLITS.get(t, [])):
        SPLITS.setdefault(t, []).append({"ex": ex, "k": round(k, 4)})
        print(f"Split/bonus found: {t} x{k:g} on {ex}")


def finish_splits(as_of):
    """Add the ones saved earlier, note the share count at the time, drop those over 400 days old."""
    try:
        t = (ROOT / "perf.js").read_text(encoding="utf-8")
        old = json.JSONDecoder().raw_decode(t[t.index("{"):])[0].get("splits") or {}
    except Exception:
        old = {}
    try:
        fund = json.loads((ROOT / "data" / "fund.json").read_text())
    except Exception:
        fund = {}
    cut, out = (as_of - pd.Timedelta(days=400)).strftime("%Y-%m-%d"), {}
    for s in set(old) | set(SPLITS):
        ev = {e["ex"]: e for e in SPLITS.get(s, [])}
        ev.update({e["ex"]: e for e in old.get(s, [])})   # keep the share count noted the first time
        for e in ev.values():
            e.setdefault("sh0", (fund.get(s) or {}).get("sh"))
        keep = [ev[x] for x in sorted(ev) if x >= cut and ev[x]["sh0"]]
        if keep:
            out[s] = keep
    return dict(sorted(out.items()))


def merge_nse(got, nse):
    """Put NSE's official closes into the Yahoo series, oldest day first."""
    for date in sorted(nse):
        # previous trading day = latest earlier date that most stocks have a price for
        counts = {}
        for c, _ in got.values():
            for d in c.index[c.index < date][-3:]:
                counts[d] = counts.get(d, 0) + 1
        busy = [d for d, n in counts.items() if n >= 0.5 * len(got)]
        prev_day = max(busy) if busy else None
        for t, (close, prev, vol) in nse[date].items():
            try:
                if t in got:
                    c, v = got[t]
                else:
                    empty = pd.DatetimeIndex([])
                    c, v = pd.Series(dtype=float, index=empty), pd.Series(dtype=float, index=empty)
                y = c.get(date)
                if y is not None and pd.notna(y) and abs(close / y - 1) > 0.03:
                    continue  # Yahoo already adjusted this day for a later split/bonus: keep Yahoo
                before = c[c.index < date]
                if len(before) and prev > 0 and before.index[-1] == prev_day:
                    ratio = prev / float(before.iloc[-1])
                    # On an ex-split/bonus day NSE's PREV_CLOSE is the OLD price. If the history is already
                    # adjusted (its last close is in line with today's close), scaling it again would be wrong.
                    done = abs(close / float(before.iloc[-1]) - 1) < abs(close / prev - 1)
                    if abs(ratio - 1) > 0.03 and done:
                        save_split(t, date, ratio)
                    if abs(ratio - 1) > 0.03 and not done:  # split/bonus not applied yet
                        c = c.copy()
                        c[c.index < date] *= ratio
                c = c.copy()
                v = v.copy()
                c[date] = close
                v[date] = vol
                c, v = c.sort_index(), v.sort_index()
                got[t] = (c, v.reindex(c.index))
            except Exception as e:  # one odd stock must never stop the update
                print(f"Skipping NSE price for {t} on {date.date()}: {e}")


def pick_as_of(series, coverage=0.85):
    """Latest date on which at least `coverage` of the stocks have a close.
    Yahoo fills the newest day in gradually, so this avoids mixing 'Monday' and 'Friday' prices."""
    counts = {}
    for close, _ in series.values():
        for d in close.index:
            counts[d] = counts.get(d, 0) + 1
    need = coverage * len(series)
    ok = [d for d, n in counts.items() if n >= need]
    return max(ok) if ok else max(counts)


def main():
    tickers = load_tickers()
    got = fetch_dhan(tickers)
    if len(got) < 0.5 * len(tickers):   # no Dhan: saved history + NSE's daily files (scripts/nse_backup.py)
        try:
            import nse_backup
            got = {**nse_backup.series(tickers), **got}
        except Exception as e:
            print(f"NSE backup not available ({type(e).__name__}: {e}), using Yahoo.")
    else:                               # a new symbol has only its own few days at Dhan: take the older ones from the backup
        try:
            import nse_backup
            new = [t for t in nse_backup.RENAMED if t in tickers and len(got.get(t, [()])[0]) < 250]
            bars = nse_backup.candles(new, ask_yahoo=False) if new else {}
            if bars:
                OHLC.update(bars)
                got.update({t: (x["c"], x["v"]) for t, x in bars.items()})
                pd.to_pickle(OHLC, OHLC_FILE)
        except Exception as e:
            print(f"Older prices of renamed stocks not available ({type(e).__name__}: {e})")
    todo = [t for t in tickers if t not in got]
    for i in range(0, len(todo), BATCH):  # Yahoo for whatever Dhan did not return
        got.update(fetch(todo[i:i + BATCH]))
    missing = [t for t in tickers if t not in got]
    if missing:  # one retry for anything a batch dropped
        for i in range(0, len(missing), BATCH):
            got.update(fetch(missing[i:i + BATCH]))

    if len(got) < 0.7 * len(tickers):
        sys.exit(f"Only {len(got)}/{len(tickers)} tickers returned data; keeping old perf.js")

    nse = load_nse(tickers)
    merge_nse(got, nse)

    as_of = pick_as_of(got)
    d = {}
    for t, (close, vol) in got.items():
        close = close[close.index <= as_of]  # every stock is measured on the SAME date
        if not len(close) or close.index[-1] != as_of:
            continue  # no price on that day (suspended or Yahoo has not filled it in yet)
        r = compute_returns(close)
        if r is None:
            continue
        _, price, rets = r
        try:
            tv = traded_value(close, vol.reindex(close.index))
        except Exception:
            tv = None
        try:
            ex = trend_info(close)
        except Exception:
            ex = {}
        d[t] = {"p": round(price, 2), **rets, "v": tv, **ex}
    ranked = sorted((t for t in d if d[t]["v"]), key=lambda t: -d[t]["v"])
    for i, t in enumerate(ranked):
        d[t]["l"] = 1 if i < LIQUID_N else 0
    for t in d:
        d[t].setdefault("l", 0)

    since = {k: v.strftime("%Y-%m-%d") for k, v in base_dates(as_of).items()}
    payload = {
        "asOf": as_of.strftime("%Y-%m-%d"),
        "since": since,
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(d),
        "splits": finish_splits(as_of),
        "d": d,
    }
    (ROOT / "perf.js").write_text(
        "const PERF=" + json.dumps(payload, separators=(",", ":")) + ";\n", encoding="utf-8"
    )
    print(f"Wrote perf.js: {len(d)}/{len(tickers)} tickers, as of {payload['asOf']}")


if __name__ == "__main__":
    main()

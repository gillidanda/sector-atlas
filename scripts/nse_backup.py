"""Free backup for the paid Dhan data, from NSE's own daily files.

  python scripts/nse_backup.py fetch   download the newest NSE files (stocks and indices); runs every night
  python scripts/nse_backup.py check   compare the backup with the Dhan candles of this run (data/backup_check.json)

update_perf.py, update_indices.py and update_orbit.py call candles() / index_frames() only when Dhan gives nothing,
so the site carries on by itself and goes back to Dhan as soon as Dhan answers again.

History  = parquet files of the price-history branch (saved from Dhan, prices adjusted for splits and bonuses)
New days = data/nse-daily/stocks-YYYYMMDD.csv.gz and index-YYYYMMDD.json, else any file in nse-data/
Splits   = NSE's file shows the OLD price as previous close on the day of a split. A big gap at the open is checked
           with Yahoo's split list; a gap no circuit allows is taken as a split even if Yahoo does not know it yet.
           Answers are kept in data/nse-daily/splits.json. Volumes stay as traded, the same as Dhan's.
"""
import gzip
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(os.environ.get("RUNNER_TEMP", "/tmp"))
BASE = Path(os.environ.get("PRICE_HISTORY", TMP / "ph" / "data"))     # copy of the price-history branch
DAILY = ROOT / "data" / "nse-daily"
NSE_DATA = ROOT / "nse-data"
USED = TMP / "nse_backup_used"
CANDLES = TMP / "dhan_ohlc.pkl"                                       # read by all the scanners
BHAV = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{}.csv"
SERIES = ("EQ", "BE", "BZ", "RR")     # RR = REITs (Embassy, Brookfield, Bagmane)
RATIOS = (1.5, 5 / 3, 2, 2.5, 3, 4, 5, 6, 7.5, 10, 11, 15, 20, 25, 50, 100)
COLS = ["o", "h", "l", "c", "v", "prev"]
RENAMED = {"TCIEXG": "TCIEXP"}        # new symbol: old symbol, so the older candles are still found


def log(m):
    print(m, flush=True)


# ---------------------------------------------------------------- download
def fetch():
    import requests
    import update_indices as ui
    DAILY.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    last = pd.Timestamp(now.date()) if now.hour >= 17 else pd.Timestamp(now.date()) - pd.Timedelta(days=1)
    try:
        shut = json.loads((DAILY / "holidays.json").read_text())
    except Exception:
        shut = []
    sess = requests.Session()
    sess.headers.update(ui.NSE_UA)
    ui.NSE_DEADLINE[0] = time.time() + 240
    end, new = time.time() + 240, [0, 0]
    # from a few days before the saved history ends (those days are used to match the index names)
    for d in pd.bdate_range(pd.Timestamp("2026-12-21"), last)[-90:]:
        k = d.strftime("%Y%m%d")
        if k in shut or time.time() > end:
            continue
        f, g, none = DAILY / f"stocks-{k}.csv.gz", DAILY / f"index-{k}.json", 0
        if not f.exists():
            try:
                r = sess.get(BHAV.format(d.strftime("%d%m%Y")), timeout=(5, 30))
                none += r.status_code == 404 or (r.ok and "SYMBOL" not in r.text[:200])      # holidays: a page, not a file
                x = parse(r.text) if r.ok else {}
                x = x.get(d)
                if x is not None and len(x) >= 1500:
                    f.write_bytes(gzip.compress(x.to_csv().encode(), mtime=0))
                    new[0] += 1
                    if (last - d).days <= 10:      # same place and format as the files uploaded by hand
                        (NSE_DATA / f"sec_bhavdata_full_{d:%d%m%Y}.csv").write_text(r.text, encoding="utf-8")
                elif not none:
                    log(f"{d.date()}: NSE stock file not usable (HTTP {r.status_code}, {0 if x is None else len(x)} stocks)")
            except Exception as e:
                log(f"{d.date()}: NSE stock file failed: {type(e).__name__}")
        if not g.exists():
            day = ui.nse_day(sess, d)
            none += day == {}
            if day:
                g.write_text(json.dumps(day, separators=(",", ":")))
                new[1] += 1
        if none == 2 and (last - d).days > 4:      # no file for stocks or indices days later: a holiday
            shut.append(k)
    (DAILY / "holidays.json").write_text(json.dumps(shut))
    log(f"NSE files: {new[0]} new stock days, {new[1]} new index days; newest stock file "
        + max([p.name[7:15] for p in DAILY.glob("stocks-*.csv.gz")], default="none"))


def parse(text):
    """{date: DataFrame by symbol} from a daily file in NSE's format."""
    x = pd.read_csv(io.StringIO(text), skipinitialspace=True, dtype=str)
    x.columns = [c.strip() for c in x.columns]
    if not {"SYMBOL", "SERIES", "DATE1", "OPEN_PRICE", "CLOSE_PRICE"} <= set(x.columns):
        return {}
    x = x.apply(lambda c: c.str.strip())
    x = x[x["SERIES"].isin(SERIES)].drop_duplicates("SYMBOL")
    y = pd.DataFrame({a: pd.to_numeric(x[b], errors="coerce") for a, b in
                      zip(COLS, ("OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY", "PREV_CLOSE"))})
    y.index = x["SYMBOL"].values
    y.index.name = "sym"
    ok = (y[["o", "h", "l", "c"]] > 0).all(axis=1)
    return {pd.to_datetime(d, format="%d-%b-%Y"): y[ok & (x["DATE1"] == d).values] for d in x["DATE1"].unique()}


def new_days(after):
    """{date: DataFrame} for every day after the saved history. Official file first, else Dhan's own daily file."""
    out = {}
    for f in sorted(NSE_DATA.glob("dhan_*.csv")) + sorted(NSE_DATA.glob("sec_*.csv")):
        try:
            for d, x in parse(f.read_text(encoding="utf-8")).items():
                if d > after and len(x) >= 1000:
                    out[d] = x
        except Exception as e:
            log(f"{f.name} skipped: {e}")
    for f in sorted(DAILY.glob("stocks-*.csv.gz")):
        d = pd.to_datetime(f.name[7:15])
        if d > after:
            out[d] = pd.read_csv(f, index_col="sym", keep_default_na=False, na_values=[""])
    return dict(sorted(out.items()))


# ---------------------------------------------------------------- splits
def yahoo_splits(sym):
    """{date: ratio} from Yahoo, or None if Yahoo does not answer."""
    try:
        import yfinance as yf
        h = yf.Ticker(sym + ".NS").history(period="1y", auto_adjust=False)
        if not len(h):
            return None
        s = h["Stock Splits"]
        return {d.tz_localize(None).normalize(): float(v) for d, v in s[s > 0].items()}
    except Exception:
        return None


def split_on(sym, d, before, o, known, ask):
    """How many new shares one old share became on day d (1 = no split)."""
    r = before / o
    if .93 <= r <= 1.075:
        return 1.0
    key = f"{sym} {d:%Y-%m-%d}"
    if key in known:
        return known[key]
    ys = yahoo_splits(sym) if ask[0] > 0 else None
    ask[0] -= 1
    near = [k for x, k in (ys or {}).items() if abs((x - d).days) <= 3 and abs(r / k - 1) < .25]
    if near:
        k = near[0]
    elif r > 1.27:                                   # further than any circuit allows
        k = min(RATIOS, key=lambda q: abs(r / q - 1))
        k = k if abs(r / k - 1) < .12 else 1.0
        if ys is None or k != 1:
            log(f"Split guessed from the price gap: {sym} x{k:g} on {d.date()} (gap {r:.2f})")
    else:
        k = 1.0
    if ys is not None:                               # ask again tomorrow if Yahoo did not answer
        known[key] = round(k, 6)
    if k != 1:
        log(f"Split/bonus: {sym} x{k:g} on {d.date()}")
    return k


# ---------------------------------------------------------------- stock candles
def candles(tickers, days=600, cut=None, ask_yahoo=True):
    """{sym: DataFrame o,h,l,c,v} like Dhan's history: saved history + every new day."""
    want = set(tickers)
    files = sorted(BASE.glob("candles-*.parquet"))[-3:]
    if not files:
        raise RuntimeError(f"no saved history in {BASE}")
    b = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    old = {o: n for n, o in RENAMED.items() if n in want}
    b["sym"] = b["sym"].replace(old)
    b = b[b["sym"].isin(want)].drop_duplicates(["sym", "date"], keep="last")
    if cut is not None:
        b = b[b["date"] <= cut]
    base_end = b["date"].max()
    bars = {}
    for s, x in b.sort_values("date").groupby("sym"):
        x = x.set_index("date")[["o", "h", "l", "c", "v"]].astype(float)
        gap = x.index.to_series().diff().dt.days
        if (gap > 200).any():                        # before a long gap: another company's old prices
            x = x[gap[gap > 200].index[-1]:]
        bars[s] = x
    f = DAILY / "splits.json"
    try:
        known = json.loads(f.read_text())
    except Exception:
        known = {}
    ask, add = [60 if ask_yahoo else 0], {}
    saved = set(bars)                                # a stock the saved history lacks (new listing): also its days before that
    new = new_days(base_end - pd.Timedelta(days=40))
    last = {s: float(x["c"].iloc[-1]) for s, x in bars.items()}
    for d, x in new.items():
        x = x.rename(index=old)
        x = x[x.index.isin(want if d > base_end else want - saved)]
        for s, o, h, l, c, v in zip(x.index, x["o"], x["h"], x["l"], x["c"], x["v"]):
            if s in last:
                k = split_on(s, d, last[s], o, known, ask)
                if k != 1:
                    if s in bars:
                        bars[s] = bars[s].copy()
                        bars[s][["o", "h", "l", "c"]] /= k
                    add[s] = [(q[0], q[1] / k, q[2] / k, q[3] / k, q[4] / k, q[5]) for q in add.get(s, [])]
            add.setdefault(s, []).append((d, o, h, l, c, v))
            last[s] = c
    for s, r in add.items():
        y = pd.DataFrame(r, columns=["date", "o", "h", "l", "c", "v"]).set_index("date").astype(float)
        bars[s] = pd.concat([bars[s], y]) if s in bars else y
    if known and cut is None:
        DAILY.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(dict(sorted(known.items())), indent=0))
    end = max(new, default=base_end)
    frm = end - pd.Timedelta(days=days)
    log(f"NSE backup: {len(bars)} stocks to {end.date()} ({sum(d > base_end for d in new)} days after the saved history)")
    return {s: x[x.index >= frm] for s, x in bars.items() if len(x[x.index >= frm])}


def series(tickers):
    """For update_perf.py: {ticker: (close, volume)}; also leaves the candles where the scanners look for them."""
    bars = candles(tickers)
    pd.to_pickle(bars, CANDLES)
    USED.write_text("1")
    return {s: (x["c"], x["v"]) for s, x in bars.items()}


# ---------------------------------------------------------------- indices
def index_frames():
    """{Dhan index id: DataFrame o,h,l,c}: saved history + NSE's daily index files (Sensex from Yahoo)."""
    x = pd.read_parquet(BASE / "indices.parquet")
    base = {int(i): g.set_index("date")[["o", "h", "l", "c"]].astype(float).sort_index() for i, g in x.groupby("id")}
    day = {pd.to_datetime(f.name[6:14]): json.loads(f.read_text()) for f in sorted(DAILY.glob("index-*.json"))}
    f = DAILY / "index_names.json"
    try:
        names = {int(k): v for k, v in json.loads(f.read_text()).items()}
    except Exception:
        names = {}
    for i, g in base.items():                        # which name in NSE's file has exactly this index's closes?
        if i in names:
            continue
        both = [d for d in day if d in g.index]
        hit = [n for n in (day[both[0]] if both else {})
               if all(n in day[d] and abs(day[d][n][3] / g.at[d, "c"] - 1) < 3e-4 for d in both)]
        if len(both) >= 2 and len(hit) == 1:
            names[i] = hit[0]
    if names:
        f.write_text(json.dumps(names, indent=0))
    out = {}
    for i, g in base.items():
        new = {d: v[names[i]] for d, v in day.items() if i in names and d > g.index[-1] and names[i] in v}
        out[i] = pd.concat([g, pd.DataFrame(new.values(), index=list(new), columns=["o", "h", "l", "c"], dtype=float)]) if new else g
    try:
        import yfinance as yf
        h = yf.Ticker("^BSESN").history(period="3mo", auto_adjust=False)
        h.index = h.index.tz_localize(None).normalize()
        h = h[["Open", "High", "Low", "Close"]].set_axis(["o", "h", "l", "c"], axis=1).dropna()
        h = h[(h.index > out[51].index[-1]) & (h.index <= max(day, default=out[51].index[-1]))]
        out[51] = pd.concat([out[51], h])
    except Exception as e:
        log(f"Sensex from Yahoo failed: {type(e).__name__}")
    log(f"NSE backup: {len(out)} indices, {len(names)} matched to NSE's names, newest day {max(day, default=pd.NaT)}")
    return out


# ---------------------------------------------------------------- nightly comparison with Dhan
def compare(a, b, days=20):
    """Share of candles (last `days` sessions) where backup a and Dhan b agree within 0.5%."""
    tail = lambda x: x[~x.index.duplicated(keep="last")].iloc[-days - 5:]      # Dhan can send a day twice
    p = pd.concat({s: tail(x) for s, x in a.items()})
    q = pd.concat({s: tail(x) for s, x in b.items()})
    p.index.names = q.index.names = ["sym", "date"]                             # else pandas joins on one level only
    m = p.join(q, how="inner", rsuffix="_d")
    ok = {k: ((m[k] / m[k + "_d"] - 1).abs() < .005) for k in "ohlc"}
    off = m[~ok["c"]].index.get_level_values(0)
    return m, {"candles": len(m), **{k: round(100 * float(v.mean()), 2) for k, v in ok.items()},
               "dhan_repeats": sum(bool(x.index.duplicated().any()) for x in b.values()),
               "stocks_off": {s: int(n) for s, n in off.value_counts().head(15).items()}}


def check():
    from update_perf import load_tickers
    if USED.exists() or not CANDLES.exists():
        return log("No Dhan candles this run: nothing to compare")
    b = pd.read_pickle(CANDLES)
    a = candles(load_tickers())
    _, r = compare(a, b)
    r = {"run": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), "to": str(max(x.index[-1] for x in a.values()).date()), "stocks": len(a), **r}
    try:
        i = index_frames()
        r["indices"], r["index_to"] = len(i), str(i[13].index[-1].date())
    except Exception as e:
        r["indices"] = f"failed: {e}"
    f = ROOT / "data" / "backup_check.json"
    try:
        old = json.loads(f.read_text())
    except Exception:
        old = []
    f.write_text(json.dumps((old + [r])[-30:], indent=0))
    log("Backup against Dhan: " + json.dumps(r))


if __name__ == "__main__":
    {"fetch": fetch, "check": check}[sys.argv[1] if len(sys.argv) > 1 else "fetch"]()

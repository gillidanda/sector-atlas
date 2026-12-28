"""One time: save every stock's daily candles since 2015 and every index's since 2003 from Dhan. Never prints the token."""
import json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import pandas as pd, requests
SITE = Path("site"); sys.path.insert(0, str(SITE / "scripts")); OUT = Path("data"); OUT.mkdir(exist_ok=True)
import dhan_prices as dp
import update_indices as ui
import update_orbit as uo

URL = "https://api.dhan.co/v2/charts/historical"
today = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize()
cid = os.environ["DHAN_CLIENT_ID"].strip()
time.sleep(42 - time.time() % 30)                        # use the login code 12 seconds after it changes, when it is surely valid
tok = dp.get_token(cid)
if not tok:
    sys.exit("No Dhan login")
H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json", "Accept": "application/json"}
lock, last = threading.Lock(), [0.0]


def ask(sid, seg, ins, frm, to):
    body = {"securityId": str(sid), "exchangeSegment": seg, "instrument": ins, "expiryCode": 0, "oi": False, "fromDate": frm, "toDate": to}
    for k in range(6):
        with lock:
            gap = .24 - (time.time() - last[0])
            if gap > 0:
                time.sleep(gap)
            last[0] = time.time()
        try:
            r = requests.post(URL, headers=H, json=body, timeout=60)
        except requests.RequestException:
            time.sleep(2 + k); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 + 2 * k); continue
        j = r.json() if r.ok else {}
        if not j.get("timestamp"):
            return None
        t = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
        x = pd.DataFrame({"date": t, "o": j["open"], "h": j["high"], "l": j["low"], "c": j["close"], "v": j.get("volume") or 0})
        return x[(x.c > 0) & (x.date < today)].drop_duplicates("date", keep="last")     # today's candle is not finished
    return "error"


TO = today.strftime("%Y-%m-%d")
names = dp.load_tickers(); ids = dp.security_ids(names)
def stock(it):
    s, sid = it
    a = ask(sid, "NSE_EQ", "EQUITY", "2015-01-01", TO)
    if isinstance(a, pd.DataFrame) and len(a):
        a.insert(1, "sym", s)
    return s, a
got, bad = [], []
with ThreadPoolExecutor(4) as pool:
    for n, (s, a) in enumerate(pool.map(stock, ids.items())):
        if isinstance(a, pd.DataFrame) and len(a):
            got.append(a)
        else:
            bad.append(s)
        if n % 300 == 0:
            print(n, "of", len(ids), flush=True)
if len(got) < .9 * len(ids):
    sys.exit(f"Only {len(got)} of {len(ids)} stocks came back: nothing saved")
D = pd.concat(got).sort_values(["date", "sym"], ignore_index=True)
for c in "ohlc":
    D[c] = D[c].astype("float32").round(2)
D["v"] = D.v.fillna(0).astype("int64")
for y, g in D.groupby(D.date.dt.year):
    g.reset_index(drop=True).to_parquet(OUT / f"candles-{y}.parquet", compression="zstd", index=False)

want = {}
for g, n, i in ui.INDICES:
    want.setdefault(i, n)
for n, i in [(v[0], v[1]) for v in uo.BENCH.values()] + [(s[0], s[1]) for s in uo.SECTORS]:
    want.setdefault(i, n)
X, ibad = [], []
for i, n in want.items():
    parts = []
    for a, b in uo.WINDOWS:
        x = ask(i, "IDX_I", "INDEX", a, b or TO)
        if isinstance(x, pd.DataFrame) and len(x):
            parts.append(x)
        elif parts:
            break
    if parts:
        x = pd.concat(parts).drop_duplicates("date").sort_values("date").drop(columns="v"); x.insert(1, "id", i); x.insert(2, "name", n); X.append(x)
    else:
        ibad.append(n)
X = pd.concat(X, ignore_index=True); X.to_parquet(OUT / "indices.parquet", compression="zstd", index=False)

# checks
last = D.date.max(); cnt = D.groupby("sym").date.agg(["min", "max", "size"]); chk = {}
for f in sorted((SITE / "nse-data").glob("sec_bhavdata_full_*.csv")):
    b = pd.read_csv(f, skipinitialspace=True); b.columns = b.columns.str.strip(); b = b[b.SERIES.str.strip().isin(["EQ", "BE", "BZ"])]
    b["sym"] = b.SYMBOL.str.strip(); d = pd.to_datetime(b.DATE1.str.strip().iloc[0], format="%d-%b-%Y")
    m = D[D.date == d].merge(b[["sym", "CLOSE_PRICE", "HIGH_PRICE", "LOW_PRICE"]], on="sym")
    if len(m):
        p = lambda q, k: round(100 * float(((m[q] / pd.to_numeric(m[k], errors="coerce") - 1).abs() < .002).mean()), 1)
        chk[d.strftime("%Y-%m-%d")] = [len(m), p("c", "CLOSE_PRICE"), p("h", "HIGH_PRICE"), p("l", "LOW_PRICE")]
r = D.sort_values(["sym", "date"]); jump = (r.groupby("sym").c.pct_change().abs() > .35).sum()
S = {"saved": TO, "stocks": int(cnt.shape[0]), "missing": sorted(set(names) - set(cnt.index)), "rows": len(D), "from": str(D.date.min().date()), "to": str(last.date()),
     "stocks_with_last_day": int((cnt["max"] == last).sum()), "bad_ohlc": int(((D.h < D[["o", "c"]].max(axis=1) - .02) | (D.l > D[["o", "c"]].min(axis=1) + .02)).sum()), "jumps_over_35pct": int(jump),
     "days_per_year": {int(y): int(n) for y, n in D.groupby(D.date.dt.year).date.nunique().items()}, "indices": len(X.id.unique()), "indices_missing": ibad, "index_from": str(X.date.min().date()), "index_to": str(X.date.max().date()), "vs_nse_file": chk}
(OUT / "summary.json").write_text(json.dumps(S, indent=1)); print("SUMMARY", json.dumps(S))
for f in sorted(OUT.iterdir()):
    print(f.name, round(f.stat().st_size / 1e6, 2), "MB")

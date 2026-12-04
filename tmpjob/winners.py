"""One-off: full daily OHLCV history from Dhan for every stock on the site -> zip of CSVs + index."""
import io, json, os, sys, time, threading, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import pandas as pd, requests
sys.path.insert(0, "scripts")
import dhan_prices as dp
cid = os.environ["DHAN_CLIENT_ID"].strip()
tok = dp.get_token(cid)
tickers = dp.load_tickers()
ids = dp.security_ids(tickers)
print("matched", len(ids), "of", len(tickers), flush=True)
H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
lock, last = threading.Lock(), [0.0]
def wait():
    with lock:
        g = 0.21 - (time.time() - last[0])
        if g > 0: time.sleep(g)
        last[0] = time.time()
# newest first, 4-year windows, back to 1995; stop at the first empty window once data has been found
WINDOWS = [("2023-01-01", "2026-12-05"), ("2019-01-01", "2023-01-01"), ("2015-01-01", "2019-01-01"),
           ("2011-01-01", "2015-01-01"), ("2007-01-01", "2011-01-01"), ("2003-01-01", "2007-01-01"),
           ("1999-01-01", "2003-01-01"), ("1995-01-01", "1999-01-01")]
errs, nreq = [], [0]
def get(sid, frm, to):
    body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "expiryCode": 0,
            "oi": False, "fromDate": frm, "toDate": to}
    for a in range(5):
        wait(); nreq[0] += 1
        try: r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=H, timeout=90)
        except Exception: time.sleep(2 + a); continue
        if r.status_code == 429 or r.status_code >= 500: time.sleep(2 + 2 * a); continue
        if not r.ok: return "none", r.text[:120]
        j = r.json()
        return ("data", j) if j.get("timestamp") else ("none", "")
    return "fail", "retries"
def one(item):
    t, sid = item
    parts, failed = [], False
    for frm, to in WINDOWS:
        st, j = get(sid, frm, to)
        if st == "fail": failed = True; break
        if st == "none":
            if parts: break
            continue
        idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
        parts.append(pd.DataFrame({"Open": j["open"], "High": j["high"], "Low": j["low"], "Close": j["close"],
                                   "Volume": j["volume"]}, index=idx))
    if not parts: return t, None, failed
    x = pd.concat(parts); x = x[~x.index.duplicated(keep="last")].sort_index()
    x.index.name = "Date"
    return t, x, failed
data, failed = {}, []
t0 = time.time()
with ThreadPoolExecutor(4) as ex:
    for k, (t, x, f) in enumerate(ex.map(one, ids.items())):
        if f: failed.append(t)
        if x is not None and len(x): data[t] = x
        if k % 200 == 0: print(k, "done", round(time.time() - t0), "s", nreq[0], "requests", flush=True)
print("got", len(data), "failed", len(failed), failed[:20], flush=True)

# --- check against NSE bhavcopy (actual traded closes) for the last available days
bhav = {}
for d in ["01122026", "02122026", "03122026", "30112026", "27112026"]:
    try:
        r = requests.get(f"https://raw.githubusercontent.com/gillidanda/sector-atlas/main/nse-data/sec_bhavdata_full_{d}.csv", timeout=30)
        if not r.ok: continue
        b = pd.read_csv(io.StringIO(r.text), skipinitialspace=True, dtype=str); b.columns = [c.strip() for c in b.columns]
        b = b.apply(lambda c: c.str.strip()); b = b[b.SERIES.isin(["EQ", "BE", "BZ", "SM", "ST"])]
        dd = pd.to_datetime(d, format="%d%m%Y")
        for _, r_ in b.iterrows(): bhav.setdefault(r_.SYMBOL, {})[dd] = float(r_.CLOSE_PRICE)
    except Exception as e:
        print("bhav", d, e)
match = mism = 0; mism_list = []
for t, x in data.items():
    for dd, c in bhav.get(t, {}).items():
        if dd in x.index:
            dc = float(x.at[dd, "Close"])
            if abs(dc / c - 1) <= 0.005: match += 1
            else:
                mism += 1
                if len(mism_list) < 30: mism_list.append((t, dd.strftime("%Y-%m-%d"), dc, c))
print("bhav check: match", match, "mismatch", mism, mism_list[:10], flush=True)

# --- build zip
rows, flags = [], []
os.makedirs("out", exist_ok=True)
zf = zipfile.ZipFile("out/nse_daily_ohlcv_dhan.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9)
for t in sorted(data):
    x = data[t]
    ch = x["Close"].pct_change()
    bad = x[(ch > 1.0) | (ch < -0.6)]
    for dd, r in bad.iterrows():
        prev = x["Close"].shift(1).loc[dd]
        flags.append([t, dd.strftime("%Y-%m-%d"), round(float(prev), 2), round(float(r.Close), 2), round(float(ch.loc[dd]) * 100, 1)])
    gaps = int((x.index.to_series().diff().dt.days > 15).sum())
    zero = int((x["Volume"] <= 0).sum())
    rows.append([t, x.index[0].strftime("%Y-%m-%d"), x.index[-1].strftime("%Y-%m-%d"), len(x),
                 round(float(x["Close"].iloc[-1]), 2), len(bad), gaps, zero])
    buf = io.StringIO()
    x.round(2).to_csv(buf, date_format="%Y-%m-%d")
    zf.writestr(f"stocks/{t}.csv", buf.getvalue())
idx = pd.DataFrame(rows, columns=["Stock", "First date", "Last date", "Trading days", "Last close",
                                  "Suspect jumps", "Gaps over 15 days", "Zero-volume days"])
missing = sorted(set(tickers) - set(data))
zf.writestr("index.csv", idx.to_csv(index=False))
zf.writestr("suspect_jumps.csv", pd.DataFrame(flags, columns=["Stock", "Date", "Previous close", "Close", "Change %"]).to_csv(index=False))
zf.writestr("missing_stocks.csv", "Stock\n" + "\n".join(missing) + "\n")
zf.writestr("README.txt", f"""NSE daily OHLCV from Dhan (adjusted for splits and bonuses), one file per stock, from the first day Dhan has to {max(x.index[-1] for x in data.values()).date()}.
Stocks: {len(data)} of {len(tickers)} on Sector Atlas. Missing (no Dhan data): {len(missing)}, listed in missing_stocks.csv.
index.csv: first and last date, trading days, last close, and quality checks for each stock.
suspect_jumps.csv: days where the close rose over 100% or fell over 60% in one day: check these, they are often unadjusted corporate actions.
Check against NSE bhavcopy closes (last days of Nov/Dec 2026): {match} matched within 0.5%, {mism} did not.
Prices are adjusted, so old prices will not match the prices actually traded on those days.
""")
zf.close()
idx.to_csv("out/index.csv", index=False)
print("zip MB", round(os.path.getsize("out/nse_daily_ohlcv_dhan.zip") / 1e6, 1), "rows", int(idx["Trading days"].sum()),
      "flags", len(flags), "missing", len(missing), flush=True)
print("first-date spread", idx["First date"].str[:4].value_counts().sort_index().to_dict())

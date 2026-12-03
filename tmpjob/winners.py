"""One-off: monthly / yearly / whole-period winners since 2015 from Dhan daily history."""
import json, os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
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
        g = 0.22 - (time.time() - last[0])
        if g > 0: time.sleep(g)
        last[0] = time.time()

def get(sid, frm, to):
    body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "expiryCode": 0,
            "oi": False, "fromDate": frm, "toDate": to}
    for a in range(4):
        wait()
        try:
            r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=H, timeout=60)
        except Exception:
            time.sleep(2); continue
        if r.status_code == 429: time.sleep(2 + a); continue
        if not r.ok: return None, r.status_code, r.text[:150]
        return r.json(), 200, ""
    return None, 0, "retries"

errs = []
def one(item):
    t, sid = item
    parts = []
    for frm, to in (("2014-12-01", "2019-01-01"), ("2019-01-01", "2023-01-01"), ("2023-01-01", "2026-12-05")):
        j, st, tx = get(sid, frm, to)
        if j is None:
            if len(errs) < 5: errs.append((t, frm, st, tx))
            continue
        if j.get("timestamp"):
            idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
            parts.append(pd.DataFrame({"c": j["close"], "v": j["volume"]}, index=idx))
    if not parts: return t, None
    x = pd.concat(parts); x = x[~x.index.duplicated(keep="last")].sort_index()
    return t, x

data = {}
with ThreadPoolExecutor(4) as ex:
    for t, x in ex.map(one, ids.items()):
        if x is not None and len(x): data[t] = x
print("got", len(data), "errors sample", errs, flush=True)

monthly, yearly, full, late = {}, {}, [], []
for t, x in data.items():
    m = x["c"].resample("ME").last().dropna()
    mv = x["v"].resample("ME").sum()
    for i in range(1, len(m)):
        a, b = m.iloc[i - 1], m.iloc[i]
        d0, d1 = m.index[i - 1], m.index[i]
        if (d1.year * 12 + d1.month) - (d0.year * 12 + d0.month) != 1 or a < 10 or d1 < pd.Timestamp("2015-01-01"): continue
        if mv.get(d1, 0) <= 0: continue
        monthly.setdefault(d1.strftime("%Y-%m"), []).append((t, round((b / a - 1) * 100, 1), round(a, 2), round(b, 2)))
    y = x["c"].resample("YE").last().dropna()
    for i in range(1, len(y)):
        a, b = y.iloc[i - 1], y.iloc[i]
        if y.index[i].year - y.index[i - 1].year != 1 or a < 10 or y.index[i].year < 2015: continue
        yearly.setdefault(str(y.index[i].year), []).append((t, round((b / a - 1) * 100, 1), round(a, 2), round(b, 2)))
    first = x.index[0]; last_c = float(x["c"].iloc[-1])
    if first <= pd.Timestamp("2015-01-01"):
        base = float(x["c"][x.index < pd.Timestamp("2015-01-01")].iloc[-1])
        if base >= 10: full.append((t, round((last_c / base - 1) * 100), round(base, 2), round(last_c, 2)))
    else:
        base = float(x["c"].iloc[0])
        if base >= 10: late.append((t, round((last_c / base - 1) * 100), round(base, 2), round(last_c, 2), first.strftime("%Y-%m-%d")))

out = {"asOf": max(x.index[-1] for x in data.values()).strftime("%Y-%m-%d"), "n": len(data),
       "monthly": {k: sorted(v, key=lambda z: -z[1])[:8] for k, v in sorted(monthly.items())},
       "yearly": {k: sorted(v, key=lambda z: -z[1])[:15] for k, v in sorted(yearly.items())},
       "full": sorted(full, key=lambda z: -z[1])[:40], "late": sorted(late, key=lambda z: -z[1])[:25],
       "nfull": len(full), "nlate": len(late)}
s = json.dumps(out, separators=(",", ":"))
print("RESULT_LEN", len(s))
for i in range(0, len(s), 4000):
    print("R%04d %s" % (i // 4000, s[i:i + 4000]))

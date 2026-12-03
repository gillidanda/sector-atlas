"""One-off: every stock's 2015 closes (31 Dec 2014 and 31 Dec 2015) from Dhan."""
import json, os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests
sys.path.insert(0, "scripts")
import dhan_prices as dp
cid = os.environ["DHAN_CLIENT_ID"].strip()
tok = dp.get_token(cid)
ids = dp.security_ids(dp.load_tickers())
H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
lock, last = threading.Lock(), [0.0]
def wait():
    with lock:
        g = 0.22 - (time.time() - last[0])
        if g > 0: time.sleep(g)
        last[0] = time.time()
def one(item):
    t, sid = item
    body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "expiryCode": 0,
            "oi": False, "fromDate": "2015-12-01", "toDate": "2019-01-05"}
    for a in range(4):
        wait()
        try: r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=H, timeout=60)
        except Exception: time.sleep(2); continue
        if r.status_code == 429: time.sleep(2 + a); continue
        if not r.ok: return t, None
        j = r.json()
        if not j.get("timestamp"): return t, None
        idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
        x = pd.DataFrame({"c": j["close"], "v": j["volume"]}, index=idx)
        res = {}
        for y in (2016, 2017, 2018):
            a0 = x[x.index < f"{y}-01-01"]; a1 = x[(x.index >= f"{y}-01-01") & (x.index < f"{y+1}-01-01")]
            if len(a0) and len(a1) and a0.index[-1] >= pd.Timestamp(f"{y-1}-12-20"):
                vt = (a1["c"] * a1["v"]).iloc[-60:].median()
                res[y] = [round(float(a0["c"].iloc[-1]), 2), round(float(a1["c"].iloc[-1]), 2), round(float(vt) / 1e7, 2)]
        return t, res or None
    return t, None
out = {}
with ThreadPoolExecutor(4) as ex:
    for t, v in ex.map(one, ids.items()):
        if v: out[t] = v
s = json.dumps(out, separators=(",", ":"))
print("GOT", len(out), "LEN", len(s))
for i in range(0, len(s), 4000): print("R%04d %s" % (i // 4000, s[i:i + 4000]))

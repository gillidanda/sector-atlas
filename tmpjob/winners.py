import os, sys, requests, pandas as pd
sys.path.insert(0, "scripts")
import dhan_prices as dp
cid = os.environ["DHAN_CLIENT_ID"].strip(); tok = dp.get_token(cid)
H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
day = pd.Timestamp("2026-07-14")
for k in range(8):
    d = day - pd.Timedelta(days=k)
    body = {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX", "interval": "5", "oi": False,
            "fromDate": d.strftime("%Y-%m-%d") + " 09:15:00", "toDate": d.strftime("%Y-%m-%d") + " 15:30:00"}
    r = requests.post("https://api.dhan.co/v2/charts/intraday", json=body, headers=H, timeout=60)
    j = r.json() if r.ok else {}
    if j.get("timestamp"):
        idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None)
        x = pd.DataFrame({"Open": j["open"], "High": j["high"], "Low": j["low"], "Close": j["close"]}, index=idx)
        x = x[x.index.normalize() == d]
        if len(x):
            x.index.name = "Time"
            print("DAY", d.date(), len(x))
            for line in x.round(2).to_csv(date_format="%Y-%m-%d %H:%M").splitlines():
                print("ROW|" + line)
            break
    print("no data for", d.date(), r.status_code, r.text[:150])

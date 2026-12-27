"""One-time: Nifty 50 index, 5-minute candles for the last 5 years, from Dhan. Not part of the site."""
import os, sys, time
from pathlib import Path
import pandas as pd, requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
OUT = Path("out"); OUT.mkdir(exist_ok=True)


def main():
    import dhan_prices as dp
    cid = os.environ["DHAN_CLIENT_ID"].strip()
    time.sleep(32 - time.time() % 30)                 # start with a fresh login code
    tok = dp.get_token(cid)
    if not tok:
        sys.exit("No Dhan login")
    H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json", "Accept": "application/json"}

    def ask(path, body):
        for k in range(6):
            time.sleep(.4)
            try:
                r = requests.post("https://api.dhan.co/v2/charts/" + path, headers=H, json=body, timeout=60)
            except requests.RequestException:
                time.sleep(2 + k); continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 + 2 * k); continue
            if not r.ok:
                try:
                    why = r.json().get("errorCode")
                except ValueError:
                    why = ""
                print("refused", r.status_code, why, body["fromDate"], flush=True); return None
            return r.json()
        print("no answer", body["fromDate"], flush=True)

    def frame(j):
        t = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None)
        return pd.DataFrame({q: j[q] for q in ("open", "high", "low", "close")}, index=t)

    base = {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX"}   # 13 = NIFTY 50
    end = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize()
    a, parts = end - pd.DateOffset(years=5), []
    while a <= end:
        b = min(a + pd.Timedelta(days=80), end)
        j = ask("intraday", {**base, "interval": "5", "oi": False, "fromDate": f"{a:%Y-%m-%d} 09:00:00", "toDate": f"{b:%Y-%m-%d} 23:55:00"})
        n = len((j or {}).get("timestamp") or [])
        print(f"{a:%Y-%m-%d} to {b:%Y-%m-%d}: {n}", flush=True)
        if n:
            parts.append(frame(j))
        a = b + pd.Timedelta(days=1)
    if not parts:
        sys.exit("No candles")
    x = pd.concat(parts); x = x[~x.index.duplicated()].sort_index()
    x.index.name = "t"
    d = x.reset_index()
    d.insert(0, "Date", d.t.dt.strftime("%Y-%m-%d")); d.insert(1, "Time", d.t.dt.strftime("%H:%M"))
    d = d.drop(columns="t").rename(columns=str.title)
    d.to_csv(OUT / "NIFTY50 5min 5 years.csv", index=False, float_format="%.2f")
    c = d.groupby("Date").size()
    print("rows", len(d), "days", len(c), c.index[0], c.index[-1]); print(c.value_counts().to_string())
    print("not 75:", c[c != 75].to_dict())
    j = ask("historical", {**base, "expiryCode": 0, "oi": False, "fromDate": c.index[0], "toDate": f"{end + pd.Timedelta(days=1):%Y-%m-%d}"})
    if j and j.get("timestamp"):
        y = frame(j); y.index = y.index.strftime("%Y-%m-%d"); y.index.name = "Date"
        y = y[~y.index.duplicated()]; y.rename(columns=str.title).to_csv(OUT / "NIFTY50 daily for checking.csv", float_format="%.2f")
        print("days in daily data but missing here:", sorted(set(y.index) - set(c.index)))


if __name__ == "__main__":
    main()

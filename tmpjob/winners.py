"""One-off: full daily OHLC history of Nifty indices from Dhan -> delivery/indices/*.csv"""
import io, os, sys, time
import pandas as pd, requests
sys.path.insert(0, "scripts")
import dhan_prices as dp
cid = os.environ["DHAN_CLIENT_ID"].strip()
tok = dp.get_token(cid)
H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
m = pd.read_csv("https://images.dhan.co/api-data/api-scrip-master.csv", dtype=str, low_memory=False)
ix = m[(m.SEM_EXM_EXCH_ID == "NSE") & (m.SEM_INSTRUMENT_NAME == "INDEX")]

want = {"NIFTY 50": ["NIFTY", "NIFTY 50"], "NIFTY SMALLCAP 100": ["NIFTY SMLCAP 100", "NIFTY SMALLCAP 100", "NIFTYSMLCAP100"],
        "NIFTY SMALLCAP 250": ["NIFTY SMLCAP 250", "NIFTY SMALLCAP 250", "NIFTYSMLCAP250"],
        "NIFTY MIDCAP 100": ["NIFTY MIDCAP 100", "NIFTYMIDCAP100"], "NIFTY 500": ["NIFTY 500", "NIFTY500"]}
def find(names):
    for n in names:
        for col in ("SEM_TRADING_SYMBOL", "SEM_CUSTOM_SYMBOL"):
            r = ix[ix[col].str.upper().str.replace("  ", " ") == n]
            if len(r): return r.SEM_SMST_SECURITY_ID.iloc[0]
    return None
WINDOWS = [("2023-01-01", "2026-12-05"), ("2019-01-01", "2023-01-01"), ("2015-01-01", "2019-01-01"), ("2011-01-01", "2015-01-01"),
           ("2007-01-01", "2011-01-01"), ("2003-01-01", "2007-01-01"), ("1999-01-01", "2003-01-01"), ("1995-01-01", "1999-01-01")]
os.makedirs("delivery/indices", exist_ok=True)
for name, alts in want.items():
    sid = find(alts)
    if name == "NIFTY 50" and not sid: sid = "13"
    print(name, "->", sid, flush=True)
    if not sid: continue
    parts = []
    for frm, to in WINDOWS:
        time.sleep(0.3)
        r = requests.post("https://api.dhan.co/v2/charts/historical", headers=H, timeout=90, json={
            "securityId": str(sid), "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0, "oi": False,
            "fromDate": frm, "toDate": to})
        j = r.json() if r.ok else {}
        if not j.get("timestamp") and frm.startswith("2023"):
            print("  resp", r.status_code, r.text[:300], flush=True)
            for body in ({"securityId": int(sid), "exchangeSegment": "IDX_I", "instrument": "INDEX", "fromDate": frm, "toDate": to},
                         {"securityId": str(sid), "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0, "fromDate": "2026-01-01", "toDate": "2026-12-04"}):
                time.sleep(0.4)
                r2 = requests.post("https://api.dhan.co/v2/charts/historical", headers=H, timeout=90, json=body)
                print("  try", body, r2.status_code, r2.text[:200], flush=True)
                if r2.ok and r2.json().get("timestamp"):
                    j = r2.json(); break
        if not j.get("timestamp"):
            if parts: break
            continue
        idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
        parts.append(pd.DataFrame({"Open": j["open"], "High": j["high"], "Low": j["low"], "Close": j["close"],
                                   "Volume": j.get("volume") or [0] * len(idx)}, index=idx))
    if not parts: print("  no data"); continue
    x = pd.concat(parts); x = x[~x.index.duplicated(keep="last")].sort_index(); x.index.name = "Date"
    fn = name.replace(" ", "_") + ".csv"
    x.round(2).to_csv(f"delivery/indices/{fn}", date_format="%Y-%m-%d")
    print(" ", fn, len(x), x.index[0].date(), x.index[-1].date(), "last close", x.Close.iloc[-1], flush=True)

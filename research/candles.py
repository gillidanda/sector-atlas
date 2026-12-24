"""One-time: 1-minute candles of each 20% day and the day before, one CSV per stock-day."""
import csv, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
OUT = Path("out"); OUT.mkdir(exist_ok=True)


def main():
    import dhan_prices as dp
    ev = [(s, d, float(g)) for s, d, g in csv.reader(open(HERE / "events.csv"))]
    cid = os.environ["DHAN_CLIENT_ID"].strip()
    time.sleep(32 - time.time() % 30)                 # start with a fresh login code
    tok = dp.get_token(cid)
    if not tok:
        sys.exit("No Dhan login")
    ids = dp.security_ids(sorted({s for s, _, _ in ev}))
    H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json", "Accept": "application/json"}
    lock, last, bad = threading.Lock(), [0.0], [0]

    def turn():
        with lock:
            w = .215 - (time.time() - last[0])
            if w > 0:
                time.sleep(w)
            last[0] = time.time()

    def one(e):
        s, d, want = e
        base = dict(symbol=s, big_day=d, day_before="", gain_pct="", candles_day_before="", candles_big_day="", file="", note="")
        if s not in ids:
            return {**base, "note": "stock not in Dhan list"}
        D = pd.Timestamp(d)
        body = {"securityId": str(ids[s]), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "1", "oi": False,
                "fromDate": f"{D - pd.Timedelta(days=12):%Y-%m-%d} 09:00:00", "toDate": f"{D:%Y-%m-%d} 15:45:00"}
        j, note = None, "no answer"
        for k in range(5):
            if bad[0] > 30:
                return {**base, "note": "login refused"}
            turn()
            try:
                r = requests.post("https://api.dhan.co/v2/charts/intraday", headers=H, json=body, timeout=40)
            except Exception:
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(1.5 + k); continue
            if r.status_code in (401, 403):
                bad[0] += 1
            if not r.ok:
                note = f"refused {r.status_code}"; break
            j = r.json(); break
        ts = (j or {}).get("timestamp") or []
        if not ts:
            return {**base, "note": note if j is None else "no candles"}
        x = pd.DataFrame({q: j[q] for q in ("open", "high", "low", "close", "volume")},
                         index=pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None))
        m = x.index.hour * 60 + x.index.minute
        x = x[(m >= 555) & (m < 930)]
        x = x[~x.index.duplicated()].sort_index()
        days = sorted(set(x.index.normalize()))
        if D not in days or days.index(D) == 0:
            return {**base, "note": "a day is missing"}
        B = days[days.index(D) - 1]
        b, g = x[x.index.normalize() == B], x[x.index.normalize() == D]
        gain = (float(g.close.iloc[-1]) / float(b.close.iloc[-1]) - 1) * 100
        name = f"{s.replace('&', 'and')}_{d}.csv"
        t = pd.concat([b.assign(day="day before"), g.assign(day="20% day")])
        t.insert(0, "date", t.index.strftime("%Y-%m-%d")); t.insert(1, "time", t.index.strftime("%H:%M"))
        t["volume"] = t.volume.astype("int64")
        t.to_csv(OUT / name, index=False)
        return {**base, "day_before": f"{B:%Y-%m-%d}", "gain_pct": round(gain, 2), "candles_day_before": len(b), "candles_big_day": len(g),
                "file": name, "note": "" if abs(gain - want) <= 1.5 else f"check: study had {want}%"}

    def safe(e):
        try:
            return one(e)
        except Exception as z:
            return dict(symbol=e[0], big_day=e[1], file="", note=type(z).__name__)

    rows = []
    with ThreadPoolExecutor(5) as pool:
        for n, r in enumerate(pool.map(safe, ev), 1):
            rows.append(r)
            if n % 300 == 0:
                print(n, "of", len(ev), "files", sum(bool(q["file"]) for q in rows), flush=True)
    t = pd.DataFrame(rows)
    t.to_csv(OUT / "0_LIST_OF_ALL_FILES.csv", index=False)
    print("files:", (t.file != "").sum(), "of", len(ev)); print(t.note.value_counts().to_string())
    if (t.file != "").sum() < 100:
        sys.exit("Too few files")


if __name__ == "__main__":
    main()

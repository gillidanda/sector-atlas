"""One-off: Qullamaggie-style flag breakouts and episodic pivots over the last year (Dhan daily candles)."""
import io, json, os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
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
# today's bar from the NSE bhavcopy on main, if Dhan history stops a day short
bhav = {}
try:
    r = requests.get("https://raw.githubusercontent.com/gillidanda/sector-atlas/main/nse-data/sec_bhavdata_full_03122026.csv", timeout=30)
    b = pd.read_csv(io.StringIO(r.text), skipinitialspace=True, dtype=str); b.columns = [c.strip() for c in b.columns]
    b = b.apply(lambda c: c.str.strip()); b = b[b.SERIES.isin(["EQ", "BE", "BZ", "SM", "ST"])]
    for _, x in b.iterrows():
        bhav[x.SYMBOL] = [float(x.OPEN_PRICE), float(x.HIGH_PRICE), float(x.LOW_PRICE), float(x.CLOSE_PRICE), float(x.TTL_TRD_QNTY)]
    print("bhav rows", len(bhav))
except Exception as e:
    print("bhav failed", e)
D3 = pd.Timestamp("2026-12-03")
def candles(t, sid):
    body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "expiryCode": 0,
            "oi": False, "fromDate": "2025-07-01", "toDate": "2026-12-05"}
    for a in range(4):
        wait()
        try: r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=H, timeout=60)
        except Exception: time.sleep(2); continue
        if r.status_code == 429: time.sleep(2 + a); continue
        if not r.ok: return None
        j = r.json()
        if not j.get("timestamp"): return None
        idx = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").normalize().tz_localize(None)
        x = pd.DataFrame({"o": j["open"], "h": j["high"], "l": j["low"], "c": j["close"], "v": j["volume"]}, index=idx, dtype=float)
        x = x[~x.index.duplicated(keep="last")].sort_index()
        if x.index[-1] < D3 and t in bhav and x.index[-1] >= D3 - pd.Timedelta(days=5):
            x.loc[D3] = bhav[t]
        return x[(x[["o", "h", "l", "c"]] > 0).all(axis=1)]
    return None

def outcome(x, i, entry, stop):
    c, l, h = x["c"].values, x["l"].values, x["h"].values
    n = len(c); s10 = x["c"].rolling(10).mean().values
    res = {"r5": None, "r20": None, "max20": None, "stopped": None, "qm": None}
    if i + 1 >= n: return res
    f5, f20 = min(i + 5, n - 1), min(i + 20, n - 1)
    res["r5"] = round((c[f5] / entry - 1) * 100, 1) if i + 5 < n else None
    res["r20"] = round((c[f20] / entry - 1) * 100, 1) if i + 20 < n else None
    res["max20"] = round((h[i + 1:f20 + 1].max() / entry - 1) * 100, 1)
    hit = [k for k in range(i + 1, f20 + 1) if l[k] < stop]
    res["stopped"] = bool(hit and hit[0] <= i + 5)
    # Qullamaggie management: LOD stop; sell half on day 4 close; breakeven stop; trail rest on a close below the 10 SMA
    pos, pnl, st = 1.0, 0.0, stop
    for k in range(i + 1, n):
        if l[k] < st:
            pnl += pos * (st / entry - 1); pos = 0; break
        if k == i + 4 and pos == 1.0:
            pnl += 0.5 * (c[k] / entry - 1); pos = 0.5; st = max(st, entry)
        if k > i + 4 and c[k] < s10[k]:
            pnl += pos * (c[k] / entry - 1); pos = 0; break
    res["open"] = pos > 0
    if pos > 0: pnl += pos * (c[-1] / entry - 1)
    res["qm"] = round(pnl * 100, 1)
    res["risk"] = round((entry - stop) / entry * 100, 1)
    return res

def scan(t, x):
    o, h, l, c, v = (x[k] for k in "ohlcv")
    adr = ((h / l - 1) * 100).rolling(20).mean()
    val = (c * v).rolling(20).median()
    v50 = v.rolling(50).mean()
    s10, s20 = c.rolling(10).mean(), c.rolling(20).mean()
    O, Hh, L, C, V = o.values, h.values, l.values, c.values, v.values
    A, VA, V50, S10, S20 = adr.values, val.values, v50.values, s10.values, s20.values
    n = len(C); start = max(70, n - 255)
    bo, ep, last_bo, last_ep = [], [], -99, -99
    for i in range(start, n):
        p = i - 1
        if not (np.isfinite(A[p]) and np.isfinite(V50[p]) and V50[p] > 0): continue
        # ---------- episodic pivot
        gap = O[i] / C[p] - 1
        if gap >= 0.10 and V[i] >= 3 * V50[p] and C[i] * V[i] >= 5e7 and C[i] >= 20 and i - last_ep > 5:
            prior = C[p] / C[max(0, p - 63)] - 1
            entry, stop = O[i], L[i]
            if stop < entry:
                ep.append({"s": t, "d": x.index[i].strftime("%Y-%m-%d"), "gap": round(gap * 100, 1), "volx": round(V[i] / V50[p], 1),
                           "prior3m": round(prior * 100, 1), "neglected": prior <= 0.30, "held": bool(C[i] >= (Hh[i] + L[i]) / 2),
                           "day": round((C[i] / C[p] - 1) * 100, 1), "entry": round(entry, 2), "stop": round(stop, 2), **outcome(x, i, entry, stop)})
                last_ep = i
        # ---------- flag breakout
        if A[p] < 4 or VA[p] < 2e7 or C[p] < 20 or i - last_bo <= 10: continue
        w0 = max(0, i - 45)
        pk = w0 + int(np.argmax(Hh[w0:i]))            # peak of the prior move
        if not (7 <= i - pk <= 45): continue
        lo = L[max(0, pk - 63):pk + 1].min()
        if Hh[pk] / lo - 1 < 0.30: continue          # needs a 30%+ move first
        if L[pk:i].min() < Hh[pk] * 0.75: continue    # pullback no deeper than 25%
        rng5 = (Hh[i - 5:i].max() / L[i - 5:i].min() - 1) * 100
        if rng5 > 2.0 * A[p]: continue                # tight last 5 days
        if L[i - 5:i].min() < L[i - 10:i - 5].min(): continue   # higher lows
        if not (C[p] > S20[p] and S10[p] > S20[p] and S20[p] > S20[p - 5]): continue  # surfing rising averages
        pivot = Hh[i - 5:i].max()
        if Hh[i] > pivot and C[i] > pivot and V[i] >= 1.5 * V50[p]:
            entry = max(pivot, O[i]); stop = L[i]
            if stop < entry:
                bo.append({"s": t, "d": x.index[i].strftime("%Y-%m-%d"), "move": round((Hh[pk] / lo - 1) * 100), "base": int(i - pk),
                           "adr": round(A[p], 1), "volx": round(V[i] / V50[p], 1), "day": round((C[i] / C[p] - 1) * 100, 1),
                           "entry": round(entry, 2), "stop": round(stop, 2), **outcome(x, i, entry, stop)})
                last_bo = i
    # setting up now (no breakout yet)
    ready = None
    i = n - 1
    if n > 80 and np.isfinite(A[i]) and A[i] >= 4 and VA[i] >= 2e7 and C[i] >= 20:
        w0 = i - 45; pk = w0 + int(np.argmax(Hh[w0:i + 1]))
        if 7 <= i - pk <= 45:
            lo = L[max(0, pk - 63):pk + 1].min()
            rng5 = (Hh[i - 4:i + 1].max() / L[i - 4:i + 1].min() - 1) * 100
            if (Hh[pk] / lo - 1 >= 0.30 and L[pk:i + 1].min() >= Hh[pk] * 0.75 and rng5 <= 2.0 * A[i]
                    and L[i - 4:i + 1].min() >= L[i - 9:i - 4].min() and C[i] > S20[i] and S10[i] > S20[i] and S20[i] > S20[i - 5]):
                piv = Hh[i - 4:i + 1].max()
                ready = {"s": t, "move": round((Hh[pk] / lo - 1) * 100), "base": int(i - pk), "adr": round(A[i], 1),
                         "close": round(C[i], 2), "pivot": round(piv, 2), "to_pivot": round((piv / C[i] - 1) * 100, 1),
                         "tight5": round(rng5, 1)}
    return bo, ep, ready, x.index[-1].strftime("%Y-%m-%d")

BO, EP, RD, lastd = [], [], [], {}
def job(item):
    t, sid = item
    x = candles(t, sid)
    if x is None or len(x) < 90: return None
    try: return scan(t, x)
    except Exception as e: print(t, e); return None
with ThreadPoolExecutor(4) as ex:
    for r in ex.map(job, ids.items()):
        if r:
            BO += r[0]; EP += r[1]
            if r[2]: RD.append(r[2])
            lastd[r[3]] = lastd.get(r[3], 0) + 1
print("last dates", sorted(lastd.items())[-3:], "BO", len(BO), "EP", len(EP), "READY", len(RD))
s = json.dumps({"bo": BO, "ep": EP, "ready": RD}, separators=(",", ":"))
print("LEN", len(s))
for i in range(0, len(s), 4000): print("R%05d %s" % (i // 4000, s[i:i + 4000]))

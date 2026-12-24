"""One-time study: 1-minute candles of 20% days and the day before. Saves results only, no raw candles."""
import json, os, random, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
M = 375                                              # minutes 9:15 to 15:29
OUT = Path("out")


def day_grid(x):
    """1-minute rows of one day -> 375-minute grid (o,h,l,c filled forward, v = 0 where no trade)."""
    k = (x.index.hour * 60 + x.index.minute - 555).values
    ok = (k >= 0) & (k < M)
    g = np.full((M, 5), np.nan)
    g[k[ok]] = x.values[ok]
    v = np.nan_to_num(g[:, 4])
    c = pd.Series(g[:, 3]).ffill().to_numpy(copy=True)
    first = np.where(~np.isnan(g[:, 3]))[0]
    if len(first) < 20:
        return None
    o0 = g[first[0], 0]
    c[:first[0]] = o0
    o, h, l = (np.where(np.isnan(g[:, j]), c, g[:, j]) for j in range(3))
    return dict(o=o, h=h, l=l, c=c, v=v, o0=o0, n=len(first))


def feats(g, pc, av, tag):
    """pc = close of the day before that day, av = average daily volume before it."""
    r = lambda p: round(float(p / pc - 1) * 100, 2)
    o, h, l, c, v = g["o"], g["h"], g["l"], g["c"], g["v"]
    tot = v.sum() or 1
    cv = np.cumsum(v)
    vw = np.cumsum((h + l + c) / 3 * v) / np.maximum(cv, 1)
    vw[cv == 0] = c[cv == 0]
    med = np.median(v[v > 0]) if (v > 0).any() else 1
    f = dict(open=r(g["o0"]), hi=r(h.max()), lo=r(l.min()), close=r(c[-1]), hit=int(h.argmax()), lot=int(l.argmin()), mins=g["n"],
             pos=round(float((c[-1] - l.min()) / max(h.max() - l.min(), 1e-9)), 2), vx=round(float(tot / av), 2) if av else None,
             vwap=round(float(c[-1] / vw[-1] - 1) * 100, 2), abv=round(float((c > vw).mean()), 2),
             spikes=int((v > 10 * med).sum()), m5=round(float((c[5:] / c[:-5] - 1).max() * 100), 2))
    for a, b, n in ((0, 5, "v5"), (0, 15, "v15"), (0, 30, "v30"), (0, 60, "v60"), (315, 375, "vL60"), (345, 375, "vL30")):
        f[n] = round(float(v[a:b].sum() / tot), 3)
        f[n + "a"] = round(float(v[a:b].sum() / av), 3) if av else None
    f["z60"] = round(float(c[-1] / c[314] - 1) * 100, 2)
    f["z30"] = round(float(c[-1] / c[344] - 1) * 100, 2)
    for m in (5, 15, 30, 60, 120):
        f[f"r{m}"] = r(c[m - 1])
        f[f"h{m}"] = r(h[:m].max())
        f[f"l{m}"] = r(l[:m].min())
    f["p"] = [r(c[k]) for k in range(14, M, 15)]
    f["pv"] = [round(float(v[k - 14:k + 1].sum() / tot), 3) for k in range(14, M, 15)]
    for th in (3, 5, 8, 10, 15, 19.5):
        w = np.where(h >= pc * (1 + th / 100))[0]
        f[f"t{th:g}"] = int(w[0]) if len(w) else None
    return {f"{tag}_{k}": x for k, x in f.items()}


def limit_feats(g, pc):
    """How the stock climbed to the 20% limit and whether it stayed."""
    h, l, c, o, v = g["h"], g["l"], g["c"], g["o"], g["v"]
    top = pc * 1.195
    w = np.where(h >= top)[0]
    if not len(w):
        return {}
    t = int(w[0])
    run = np.maximum.accumulate(h[:t + 1])
    dip = float((1 - l[:t + 1] / run).max() * 100)
    after = l[t + 1:]
    f = dict(L_t=t, L_dip=round(dip, 2), L_back=round(float((after.min() / (pc * 1.2) - 1) * 100), 2) if len(after) else 0,
             L_lock=round(float((c[t:] >= pc * 1.197).mean()), 2), L_vafter=round(float(v[t + 1:].sum() / max(v.sum(), 1)), 3))
    five = np.where(h >= pc * 1.05)[0]
    a = int(five[0])
    e = max(c[a], pc * 1.05)                          # buying right after it crosses +5%
    f["L_5to20"] = t - a
    f["L_mae"] = round(float((l[a + 1:t + 1].min() / e - 1) * 100), 2) if t > a else 0
    vw = np.cumsum((h + l + c) / 3 * v) / np.maximum(np.cumsum(v), 1)
    seg = slice(a, t + 1)
    f["L_vw"] = round(float((l[seg] / vw[seg] - 1).min() * 100), 2)
    return f


def trade_from5(g, pc):
    """Buy when it first crosses +5%: does it reach +19.5% before falling 4% from the buy price? (same minute = loss)"""
    h, l, c = g["h"], g["l"], g["c"]
    w = np.where(h >= pc * 1.05)[0]
    if not len(w):
        return {}
    a = int(w[0])
    e = max(pc * 1.05, g["o"][a])
    res = None
    for k in range(a + 1, M):
        if l[k] <= e * .96:
            res = (0, k); break
        if h[k] >= pc * 1.195:
            res = (1, k); break
    return dict(B_t=a, B_e=round(float(e / pc - 1) * 100, 2), B_res=res[0] if res else 2, B_end=res[1] if res else M - 1, B_close=round(float(c[-1] / e - 1) * 100, 2),
                B_v=round(float(g["v"][:a + 1].sum()), 0))


def main():
    import requests
    import dhan_prices as dp
    import update_perf as up
    cid = os.environ["DHAN_CLIENT_ID"].strip()
    time.sleep(32 - time.time() % 30)                 # start with a fresh login code
    tok = dp.get_token(cid)
    if not tok:
        sys.exit("No Dhan login")
    dp.TOKEN_FILE.write_text(tok)
    up.HIST_DAYS = 1990
    tick = dp.load_tickers()
    up.fetch_dhan(tick)
    day = {s: d for s, d in up.OHLC.items() if len(d) > 60}
    print("daily history:", len(day), flush=True)
    start = pd.Timestamp.today().normalize() - pd.Timedelta(days=1815)
    rnd = random.Random(7)
    E, Fp, N = [], [], []
    for s, d in day.items():
        c, pc = d.c.values, d.c.shift(1).values
        chg, hg = c / pc - 1, d.h.values / pc - 1
        tv = c * d.v.values / 1e7
        idx = [i for i in range(25, len(d)) if d.index[i] >= start]
        e = [i for i in idx if .195 <= chg[i] <= .201 and tv[i] >= 1]
        if not e:
            continue
        near = {j for i in e for j in range(i - 10, i + 11)}
        E += [(s, i) for i in e]
        for i in idx:
            if i in near or tv[i] < 1:
                continue
            capped = any(abs(hg[i] - b) < .0015 for b in (.05, .10, .15))
            if .05 <= hg[i] < .17 and not capped:
                Fp.append((s, i))
        q = [i for i in idx if i not in near and tv[i] >= .3 and abs(chg[i]) < .18]
        N += [(s, i) for i in rnd.sample(q, min(len(e), len(q)))]
    rnd.shuffle(Fp)
    F = Fp[:max(2500, len(E))]
    meta = dict(E=len(E), F_all=len(Fp), F=len(F), N=len(N), stocks=len({s for s, _ in E}))
    print(meta, flush=True)
    ids = dp.security_ids(sorted({s for s, _ in E}))
    H = {"access-token": tok, "client-id": cid, "Content-Type": "application/json", "Accept": "application/json"}
    lock, last, bad = threading.Lock(), [0.0], [0]
    t0 = time.time()
    fails = {}

    def turn():
        with lock:
            w = .215 - (time.time() - last[0])
            if w > 0:
                time.sleep(w)
            last[0] = time.time()

    def safe(job):
        try:
            return one(job)
        except Exception as e:                        # one odd day must not stop the study
            fails[type(e).__name__] = fails.get(type(e).__name__, 0) + 1
            if fails[type(e).__name__] <= 2:
                print("skipped", type(e).__name__, str(e)[:150], flush=True)
            return None

    def one(job):
        g0, (s, i) = job
        if s not in ids or bad[0] > 30 or time.time() - t0 > 75 * 60:
            return None
        d = day[s]
        days = d.index[max(0, i - 1):i + 2]
        body = {"securityId": str(ids[s]), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "1", "oi": False,
                "fromDate": f"{days[0]:%Y-%m-%d} 09:00:00", "toDate": f"{days[-1]:%Y-%m-%d} 15:45:00"}
        for k in range(4):
            turn()
            try:
                r = requests.post("https://api.dhan.co/v2/charts/intraday", headers=H, json=body, timeout=40)
            except Exception:
                continue
            if r.status_code == 429:
                time.sleep(1.5 + k); continue
            if r.status_code in (401, 403):
                bad[0] += 1
            if not r.ok:
                fails[r.status_code] = fails.get(r.status_code, 0) + 1
                if sum(fails.values()) <= 3:
                    print("refused", r.status_code, r.text[:200], flush=True)
                return None
            break
        else:
            return None
        j = r.json()
        ts = j.get("timestamp") or []
        if len(ts) < 40:
            fails["empty"] = fails.get("empty", 0) + 1
            return None
        x = pd.DataFrame({q: j[q] for q in ("open", "high", "low", "close", "volume")},
                         index=pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None), dtype=float)
        by = {k: day_grid(v) for k, v in x.groupby(x.index.normalize())}
        if i < 2 or by.get(d.index[i]) is None or by.get(d.index[i - 1]) is None:
            fails["day"] = fails.get("day", 0) + 1
            return None
        gd, gb = by[d.index[i]], by[d.index[i - 1]]
        ga = by.get(d.index[i + 1]) if i + 1 < len(d) else None
        c = d.c.values
        sc = gd["c"][-1] / c[i]                       # intraday may be unadjusted for later splits
        if abs(gb["c"][-1] / c[i - 1] / sc - 1) > .04:
            fails["scale"] = fails.get("scale", 0) + 1
            return None
        vol = d.v.values
        av, avb = np.nanmean(vol[max(0, i - 21):i - 1]) , np.nanmean(vol[max(0, i - 21):i - 1])
        av, avb = (z * (d.v.values[i] and gd["v"].sum() / d.v.values[i] or 1) for z in (av, avb))
        pc, ppc = c[i - 1] * sc, c[i - 2] * sc
        hh = d.h.values[max(0, i - 250):i].max()
        row = dict(g=g0, s=s, d=f"{d.index[i]:%Y-%m-%d}", tv=round(c[i] * vol[i] / 1e7, 2), tvb=round(float(np.nanmean(vol[max(0, i - 21):i - 1]) * c[i - 1] / 1e7), 2),
                   m3=round((c[i - 1] / c[i - 64] - 1) * 100, 1) if i >= 64 else None, m10=round((c[i - 1] / c[i - 11] - 1) * 100, 1),
                   dh=round((c[i - 1] / hh - 1) * 100, 1), e20=round((c[i - 1] / d.c.ewm(span=20, adjust=False).mean().values[i - 1] - 1) * 100, 1),
                   adr=round(float((d.h.values[i - 20:i] / d.l.values[i - 20:i] - 1).mean() * 100), 2))
        row.update(feats(gb, ppc, avb, "Y")); row.update(feats(gd, pc, av, "D")); row.update(limit_feats(gd, pc)); row.update(trade_from5(gd, pc))
        if ga is not None and abs(ga["o0"] / sc / c[i] - 1) < .25:
            q = c[i] * sc
            row.update({f"A_{k}": round(float(z / q - 1) * 100, 2) for k, z in dict(open=ga["o0"], r15=ga["c"][14], hi=ga["h"].max(), lo=ga["l"].min(), close=ga["c"][-1]).items()})
        return row

    jobs = [("E", x) for x in E] + [("F", x) for x in F] + [("N", x) for x in N]
    rnd.shuffle(jobs)
    rows = []
    with ThreadPoolExecutor(5) as pool:
        for n, r in enumerate(pool.map(safe, jobs), 1):
            if r:
                rows.append(r)
            if n % 500 == 0:
                print(n, "of", len(jobs), "ok", len(rows), fails, round(time.time() - t0), "s", flush=True)
    meta.update(jobs=len(jobs), ok=len(rows), fails={str(k): v for k, v in fails.items()})
    OUT.mkdir(exist_ok=True)
    (OUT / "results.json").write_text(json.dumps({"meta": meta, "rows": rows}, separators=(",", ":"), default=lambda z: None if z != z else float(z)))
    print(meta)


if __name__ == "__main__":
    main()

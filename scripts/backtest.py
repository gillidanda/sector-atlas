#!/usr/bin/env python3
"""Backtest the momentum-burst entry system on NSE stocks.

Strategies (signals exactly as on the Momentum setups page):
  W  = watchlist buy-stop: setup ready at yesterday's close (rules: 6+/8 points, or model score
       above its threshold) -> buy-stop at yesterday's high +0.1%; initial stop = yesterday's low,
       then raised to the entry day's low.
  T  = breakout bought at the close: today's bar is a trigger (rules or model) -> buy at close,
       stop = today's low.
Exits tested:
  MB   = sell half at the close of day 3 and move the stop to breakeven, trail the rest:
         exit at the close below the 10-day average (max 60 days).  [Stockbee/Qullamaggie style]
  H5 / H10 = hold 5 / 10 days, exit at close (stop still active).
Costs: 0.30% round trip.  Liquidity: 20-day median traded value >= Rs 2 crore at signal time.
Portfolio: 1% of equity risked per trade, max 10 open positions, max 20% of equity per position.

Writes bt/results.json, bt/trades.csv, bt/equity.csv
"""
import json, re, sys, math
from pathlib import Path
from multiprocessing import Pool
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "mb"))
from mb_features import feats  # noqa: E402

YEARS = "6y"
COST = 0.003
MIN_TV = 2e7          # Rs 2 crore
START_I = 60
OUT = ROOT / "bt"

try:
    import joblib
    M = joblib.load(ROOT / "scripts" / "mb" / "models.joblib")
except Exception as e:
    print("model not loaded:", e); M = None


def universe():
    txt = (ROOT / "perf.js").read_text(encoding="utf-8")
    d = json.loads(re.search(r"const PERF=(\{.*\});?\s*$", txt, re.S).group(1))["d"]
    return sorted(s for s, v in d.items() if v.get("l") == 1)


def fetch(symbols):
    import yfinance as yf
    df = yf.download([s + ".NS" for s in symbols], period=YEARS, interval="1d", auto_adjust=True,
                     group_by="ticker", threads=True, progress=False)
    out = {}
    for s in symbols:
        try:
            x = (df[s + ".NS"] if len(symbols) > 1 else df)[["Open", "High", "Low", "Close", "Volume"]]
        except KeyError:
            continue
        x = x.dropna(subset=["Open", "High", "Low", "Close"])
        x = x[(x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
        if len(x) >= 150:
            x.columns = ["o", "h", "l", "c", "v"]
            x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
            out[s] = x
    return out


def points(F):
    chk = [F["run60"] >= 0.30, F["dist_ma50"] > 0 and F["ma50_slope"] > 0, F["ma_stack"] == 1,
           F["tight5"] <= 3.0, F["nr_prev"] <= 0.75 or F["prev_ret"] <= 0, abs(F["dist_ma10"]) <= 0.04,
           F["vcp"] <= 0.9, F["dist_ma20"] <= 0.15]
    return int(sum(bool(c) if c == c else False for c in chk))


def featurize(args):
    s, x = args
    df = x.reset_index()
    df.columns = ["date", "o", "h", "l", "c", "v"]
    tv = (df.c * df.v).rolling(20).median()
    rows = []
    for i in range(START_I, len(df)):
        F = feats(df, i)
        F = {k: v for k, v in F.items() if not k.startswith("fwd")}
        F["pts"] = points(F)
        F["s"] = s; F["i"] = i; F["tv"] = tv.iloc[i - 1]
        rows.append(F)
    return s, pd.DataFrame(rows)


def simulate_trade(df, ma10, ei, entry, stop0, raise_to_entry_low, exit_rule, n):
    """Returns (exit_index, gross_return, R) for one trade. ei = entry bar index."""
    o, h, l, c = df.o.values, df.h.values, df.l.values, df.c.values
    risk = entry - stop0
    if risk <= 0: return None
    # entry day: if bought with a buy-stop, the stop (yesterday's low) can be hit the same day
    if raise_to_entry_low:
        if l[ei] <= stop0:
            # Both the stop and the entry traded on the entry day. Daily bars hide the order, so use
            # the usual OHLC path: if the open is nearer the low, the low came first (shakeout, then
            # breakout -> filled after the low, stop not hit); otherwise the high came first -> stopped.
            low_first = (o[ei] - l[ei]) <= (h[ei] - o[ei])
            if not low_first:
                return ei, stop0 / entry - 1, -1.0
            stop = l[ei]
        else:
            stop = max(stop0, l[ei])
    else:
        stop = stop0
    half_done, part = False, 0.0
    hold_max = {"MB": 60, "H5": 5, "H10": 10}[exit_rule]
    for j in range(ei + 1, min(n, ei + 1 + hold_max)):
        # stop first (gap below -> fill at open)
        if l[j] <= stop:
            px = min(o[j], stop)
            r = px / entry - 1
            if half_done: r = 0.5 * part + 0.5 * r
            return j, r, r * entry / risk
        k = j - ei
        if exit_rule == "MB":
            if not half_done and k == 3:
                part = c[j] / entry - 1; half_done = True
                stop = max(stop, entry)
            elif half_done and c[j] < ma10[j]:
                r = 0.5 * part + 0.5 * (c[j] / entry - 1)
                return j, r, r * entry / risk
        else:
            if k == hold_max:
                r = c[j] / entry - 1
                return j, r, r * entry / risk
    j = min(n, ei + 1 + hold_max) - 1
    if j <= ei: return None
    r = c[j] / entry - 1
    if exit_rule == "MB" and half_done: r = 0.5 * part + 0.5 * r
    return j, r, r * entry / risk


def build_trades(prices, F):
    trades = []
    for s, g in F.groupby("s"):
        df = prices[s].reset_index(drop=True)
        n = len(df); ma10 = df.c.rolling(10).mean().values
        dates = prices[s].index
        o, h, l, c = df.o.values, df.h.values, df.l.values, df.c.values
        g = g.set_index("i")
        busy = {}  # (strat, exit) -> bar index until which a trade in this stock is open
        for i, r in g.iterrows():
            if not (r.tv >= MIN_TV): continue
            # ---------- W: setup ready at close of i-1 -> buy-stop on day i
            w_rule = r.pts >= 6
            w_model = M is not None and r.ss >= M["thr_setup"]
            if (w_rule or w_model):
                P = h[i - 1] * 1.001
                if h[i] >= P and o[i] <= P * 1.03:          # skip if it gaps >3% above the stop price
                    entry = max(o[i], P)
                    for ex in ("MB", "H5", "H10"):
                        if busy.get(("W", ex), -1) >= i: continue
                        res = simulate_trade(df, ma10, i, entry, l[i - 1], True, ex, n)
                        if res:
                            busy[("W", ex)] = res[0]
                            trades.append(dict(strat="W", sig="rule" if w_rule else "model", rule=bool(w_rule), model=bool(w_model),
                                               exit=ex, s=s, ed=dates[i], xd=dates[res[0]], ret=res[1] - COST, R=res[2] - COST * entry / (entry - l[i - 1]),
                                               risk=(entry - l[i - 1]) / entry, score=float(r.ss) if r.ss == r.ss else None, pts=int(r.pts)))
            # ---------- T: trigger today -> buy at close
            t_rule = ((r.ret >= 0.03 or r.ret_atr >= 1.2) and r.clv >= 0.6 and r.bo5 > 0 and r.pts >= 5) or \
                     ((r.gap >= 0.07 or (r.gap >= 0.04 and r.ret >= 0.15)) and r.clv >= 0.5)
            t_model = M is not None and r.ts >= M["thr_trigger"]
            if (t_rule or t_model) and i + 1 < n:
                entry, stop0 = c[i], l[i]
                for ex in ("MB", "H5", "H10"):
                    if busy.get(("T", ex), -1) >= i: continue
                    res = simulate_trade(df, ma10, i, entry, stop0, False, ex, n)
                    if res:
                        busy[("T", ex)] = res[0]
                        trades.append(dict(strat="T", sig="rule" if t_rule else "model", rule=bool(t_rule), model=bool(t_model),
                                           exit=ex, s=s, ed=dates[i], xd=dates[res[0]], ret=res[1] - COST, R=res[2] - COST * entry / max(entry - stop0, 1e-9),
                                           risk=(entry - stop0) / entry, score=float(r.ts) if r.ts == r.ts else None, pts=int(r.pts)))
    return pd.DataFrame(trades)


def stats(t):
    if len(t) == 0: return {}
    w = t[t.ret > 0]; lo = t[t.ret <= 0]
    pf = w.ret.sum() / abs(lo.ret.sum()) if len(lo) and lo.ret.sum() != 0 else None
    hold = (pd.to_datetime(t.xd) - pd.to_datetime(t.ed)).dt.days
    return dict(n=int(len(t)), win=round(float((t.ret > 0).mean() * 100), 1), avg=round(float(t.ret.mean() * 100), 2),
                med=round(float(t.ret.median() * 100), 2), avgR=round(float(t.R.clip(-3, 30).mean()), 2),
                pf=None if pf is None else round(float(pf), 2), avgwin=round(float(w.ret.mean() * 100), 2) if len(w) else None,
                avgloss=round(float(lo.ret.mean() * 100), 2) if len(lo) else None, hold_days=round(float(hold.mean()), 1),
                best=round(float(t.ret.max() * 100), 1), worst=round(float(t.ret.min() * 100), 1))


def portfolio(t, start_equity=1_000_000, risk_pct=0.01, max_pos=10, max_w=0.20):
    """Realised-equity portfolio: trades taken in date order (best score first), sized by risk."""
    t = t.sort_values(["ed", "score"], ascending=[True, False]).reset_index(drop=True)
    eq = start_equity; open_pos = []; curve = {}; taken = 0
    days = sorted(set(pd.to_datetime(t.ed)) | set(pd.to_datetime(t.xd)))
    by_day = {d: g for d, g in t.groupby(pd.to_datetime(t.ed))}
    for d in days:
        still = []
        for p in open_pos:
            if p["xd"] <= d: eq += p["pnl"]
            else: still.append(p)
        open_pos = still
        for _, r in by_day.get(d, pd.DataFrame()).iterrows():
            if len(open_pos) >= max_pos: break
            if any(p["s"] == r.s for p in open_pos): continue
            size = min(eq * risk_pct / max(r.risk, 1e-4), eq * max_w)
            open_pos.append(dict(s=r.s, xd=pd.to_datetime(r.xd), pnl=size * r.ret)); taken += 1
        curve[d] = eq
    for p in open_pos: eq += p["pnl"]
    cs = pd.Series(curve).sort_index()
    if len(cs) < 2: return None, cs
    yrs = (cs.index[-1] - cs.index[0]).days / 365.25
    cagr = (cs.iloc[-1] / start_equity) ** (1 / yrs) - 1 if yrs > 0 else 0
    dd = float((cs / cs.cummax() - 1).min())
    yearly = cs.resample("YE").last()
    yr = (yearly / yearly.shift(1).fillna(start_equity) - 1)
    return dict(cagr=round(cagr * 100, 1), maxdd=round(dd * 100, 1), final=round(float(cs.iloc[-1])), trades=taken,
                years=round(yrs, 1), yearly={str(k.year): round(float(v * 100), 1) for k, v in yr.items()}), cs


def main():
    OUT.mkdir(exist_ok=True)
    syms = universe(); print("universe", len(syms))
    prices = {}
    for k in range(0, len(syms), 150):
        prices.update(fetch(syms[k:k + 150])); print("downloaded", len(prices))
    with Pool(2) as p:
        parts = p.map(featurize, list(prices.items()), chunksize=10)
    F = pd.concat([d for _, d in parts if len(d)], ignore_index=True)
    print("feature rows", len(F))
    if M is not None:
        F["ts"] = M["trigger"].predict_proba(F[M["T_cols"]].astype(float).values)[:, 1]
        F["ss"] = M["setup"].predict_proba(F[M["S_cols"]].astype(float).values)[:, 1]
    else:
        F["ts"] = np.nan; F["ss"] = np.nan
    T = build_trades(prices, F)
    T.to_csv(OUT / "trades.csv.gz", index=False)
    res = {"universe": len(prices), "from": str(min(p.index[0] for p in prices.values()).date()),
           "to": str(max(p.index[-1] for p in prices.values()).date()), "cost_round_trip_pct": COST * 100, "groups": {}}
    curves = {}
    for strat in ("W", "T"):
        for ex in ("MB", "H5", "H10"):
            for sig in ("rule", "model", "both", "any"):
                t = T[(T.strat == strat) & (T.exit == ex)]
                t = {"rule": t[t.rule], "model": t[t.model], "both": t[t.rule & t.model], "any": t}[sig]
                key = f"{strat}_{ex}_{sig}"
                g = stats(t)
                if len(t) >= 20:
                    pf, cs = portfolio(t)
                    g["portfolio"] = pf
                    if ex == "MB": curves[key] = cs
                g["by_year"] = {str(y): stats(tt) for y, tt in t.groupby(pd.to_datetime(t.ed).dt.year)} if len(t) else {}
                res["groups"][key] = g
                print(key, g.get("n"), g.get("win"), g.get("avg"), g.get("avgR"), (g.get("portfolio") or {}).get("cagr"))
    # benchmark
    try:
        import yfinance as yf
        nf = yf.download("^NSEI", period=YEARS, auto_adjust=True, progress=False)["Close"].squeeze().dropna()
        nf.index = pd.to_datetime(nf.index).tz_localize(None)
        yrs = (nf.index[-1] - nf.index[0]).days / 365.25
        res["nifty"] = dict(cagr=round(((nf.iloc[-1] / nf.iloc[0]) ** (1 / yrs) - 1) * 100, 1),
                            maxdd=round(float((nf / nf.cummax() - 1).min()) * 100, 1),
                            yearly={str(k.year): round(float(v * 100), 1) for k, v in nf.resample("YE").last().pct_change().dropna().items()})
        curves["NIFTY"] = nf / nf.iloc[0] * 1_000_000
    except Exception as e:
        print("nifty failed", e)
    pd.DataFrame(curves).sort_index().ffill().to_csv(OUT / "equity.csv")
    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=str))
    print("done")


if __name__ == "__main__":
    main()

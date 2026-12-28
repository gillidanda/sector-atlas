#!/usr/bin/env python3
"""Index performance table -> indices.js

Daily closes of the main NSE/BSE indices from Dhan (segment IDX_I), returns worked out
the same way as the stock table (update_perf.py): calendar windows, base = last close on
or before the cut-off date.

Indices Dhan does not carry (NSE's June 2026 sectoral indices, Chemicals, Cement, Housing
Finance, Smallcap 500) come from NSE's own daily index file, ind_close_all_DDMMYYYY.csv.
Their history is kept in data/nse_index_hist.json and grows by one day each run.

Run after dhan_prices.py / update_perf.py (reuses the saved Dhan token).
"""
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "indices.js"
sys.path.insert(0, str(Path(__file__).resolve().parent))

# (group, display name, Dhan security id)  -- ids from Dhan's scrip master, segment IDX_I
INDICES = [
    ("Broad market", "Nifty 50", 13), ("Broad market", "Sensex", 51), ("Broad market", "Nifty Next 50", 38),
    ("Broad market", "Nifty 100", 17), ("Broad market", "Nifty 200", 18), ("Broad market", "Nifty 500", 19),
    ("Broad market", "Nifty Total Market", 443), ("Broad market", "Nifty LargeMidcap 250", 6),
    ("Broad market", "Nifty Midcap Select", 442), ("Broad market", "Nifty Midcap 50", 20),
    ("Broad market", "Nifty Midcap 100", 37), ("Broad market", "Nifty Midcap 150", 1),
    ("Broad market", "Nifty MidSmallcap 400", 7), ("Broad market", "Nifty Smallcap 50", 22),
    ("Broad market", "Nifty Smallcap 100", 5), ("Broad market", "Nifty Smallcap 250", 3),
    ("Broad market", "Nifty Microcap 250", 444),
    ("Broad market", "India VIX", 21),
    ("Sectoral", "Nifty Bank", 25), ("Sectoral", "Nifty Private Bank", 15), ("Sectoral", "Nifty PSU Bank", 33),
    ("Sectoral", "Nifty Financial Services", 27), ("Sectoral", "Nifty Fin Services 25/50", 469),
    ("Sectoral", "Nifty Fin Services ex-Bank", 495), ("Sectoral", "Nifty MidSmall Fin Services", 819),
    ("Sectoral", "Nifty Capital Markets", 803), ("Sectoral", "Nifty IT", 29),
    ("Sectoral", "Nifty MidSmall IT & Telecom", 821), ("Sectoral", "Nifty Auto", 14), ("Sectoral", "Nifty Pharma", 32),
    ("Sectoral", "Nifty Healthcare", 447), ("Sectoral", "Nifty MidSmall Healthcare", 471), ("Sectoral", "Nifty FMCG", 28),
    ("Sectoral", "Nifty Consumer Durables", 466), ("Sectoral", "Nifty Metal", 31), ("Sectoral", "Nifty Oil & Gas", 470),
    ("Sectoral", "Nifty Realty", 34), ("Sectoral", "Nifty Media", 30),
    ("Thematic", "Nifty Energy", 42), ("Thematic", "Nifty Infrastructure", 43), ("Thematic", "Nifty India Defence", 493),
    ("Thematic", "Nifty India Manufacturing", 474), ("Thematic", "Nifty PSE", 41), ("Thematic", "Nifty CPSE", 45),
    ("Thematic", "Nifty Commodities", 39), ("Thematic", "Nifty India Consumption", 40), ("Thematic", "Nifty MNC", 44),
    ("Thematic", "Nifty Services Sector", 46), ("Thematic", "Nifty EV & New Age Auto", 491),
    ("Thematic", "Nifty Housing", 814), ("Thematic", "Nifty India Digital", 473), ("Thematic", "Nifty India Tourism", 815),
    ("Thematic", "Nifty Transport & Logistics", 830), ("Thematic", "Nifty Rural", 825), ("Thematic", "Nifty IPO", 816),
]
# (group, display name, name in NSE's daily file) -- not in Dhan
NSE_EXTRA = [
    ("Broad market", "Nifty Smallcap 500", "Nifty Smallcap 500"),
    ("Sectoral", "Nifty NBFC", "Nifty NBFC"), ("Sectoral", "Nifty Housing Finance", "Nifty Housing Finance"),
    ("Sectoral", "Nifty Insurance", "Nifty Insurance"), ("Sectoral", "Nifty Hospitals", "Nifty Hospitals"),
    ("Sectoral", "Nifty Chemicals", "Nifty Chemicals"), ("Sectoral", "Nifty Cement", "Nifty Cement"),
    ("Sectoral", "Nifty Power", "Nifty Power"), ("Sectoral", "Nifty Capital Goods", "Nifty Capital Goods"),
    ("Sectoral", "Nifty Construction", "Nifty Construction"), ("Sectoral", "Nifty Telecommunications", "Nifty Telecommunications"),
    ("Sectoral", "Nifty Consumer Services", "Nifty Consumer Services"), ("Sectoral", "Nifty Retail", "Nifty Retail"),
    ("Sectoral", "Nifty Commercial & Transport Services", "Nifty Commercial & Transport Services"),
]
NSE_HIST = ROOT / "data" / "nse_index_hist.json"
NSE_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{}.csv"
NSE_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
          "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
PERIODS = {"w": pd.DateOffset(weeks=1), "m": pd.DateOffset(months=1), "q": pd.DateOffset(months=3),
           "h": pd.DateOffset(months=6), "y": pd.DateOffset(years=1)}


def log(m):
    print(m, flush=True)


def stock_as_of():
    try:
        m = re.search(r'"asOf":"(\d{4}-\d{2}-\d{2})"', (ROOT / "perf.js").read_text(encoding="utf-8")[:500])
        return pd.Timestamp(m.group(1)) if m else None
    except OSError:
        return None


def token():
    import dhan_prices as dp
    cid = os.environ.get("DHAN_CLIENT_ID", "").strip()
    tok = None
    try:
        tok = dp.TOKEN_FILE.read_text().strip() or None
    except OSError:
        pass
    if cid and not tok:
        tok = dp.get_token(cid)
    return cid, tok


def history(h, sid):
    body = {"securityId": str(sid), "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0, "oi": False,
            "fromDate": (date.today() - timedelta(days=600)).isoformat(),
            "toDate": (date.today() + timedelta(days=1)).isoformat()}
    for a in range(4):
        time.sleep(0.25)
        try:
            r = requests.post("https://api.dhan.co/v2/charts/historical", json=body, headers=h, timeout=60)
        except Exception:
            time.sleep(2); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 + a); continue
        j = r.json() if r.ok else {}
        if not j.get("timestamp"):
            return None
        idx = (pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata")
               .normalize().tz_localize(None))
        x = pd.DataFrame({"o": j["open"], "h": j["high"], "l": j["low"], "c": j["close"]}, index=idx, dtype=float)
        x = x[~x.index.duplicated(keep="last")].sort_index()
        return x[x["c"] > 0]
    return None


def quotes_are_close_of(day, now):
    """True while Dhan's quotes still show the closing values of `day`: from 15:45 IST that day until
    8:45 on the next weekday (so runs after midnight and at the weekend work too)."""
    if day is None:
        return False
    nxt = day + pd.Timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += pd.Timedelta(days=1)
    return day + pd.Timedelta(hours=15, minutes=45) <= now < nxt + pd.Timedelta(hours=8, minutes=45)


def todays_quotes(h, ids):
    """Closing values of the latest session from Dhan's quote API."""
    try:
        r = requests.post("https://api.dhan.co/v2/marketfeed/ohlc", json={"IDX_I": ids}, headers=h, timeout=30)
        d = ((r.json() or {}).get("data") or {}).get("IDX_I") or {}
        return {int(k): v for k, v in d.items()}
    except Exception as e:
        log(f"Index quotes failed: {e}")
        return {}


NSE_DEADLINE = [0.0]


def nse_day(sess, d):
    """One NSE daily index file -> {lower-case name: [o, h, l, c]}, {} if none (holiday), None on error/out of time."""
    import io
    if time.time() > NSE_DEADLINE[0]:
        return None
    try:
        r = sess.get(NSE_URL.format(d.strftime("%d%m%Y")), timeout=(5, 10))
    except Exception:
        return None
    if r.status_code == 404 or (r.ok and not r.text.startswith("Index Name")):
        return {}
    if not r.ok:
        return None
    df = pd.read_csv(io.StringIO(r.text))
    out = {}
    num = lambda v: float(v) if str(v).strip() not in ("", "-", "nan") else None
    for _, x in df.iterrows():
        c = num(x["Closing Index Value"])
        if c:
            o, hh, l = num(x["Open Index Value"]), num(x["High Index Value"]), num(x["Low Index Value"])
            out[str(x["Index Name"]).strip().lower()] = [o or c, hh or c, l or c, c]
    return out


def nse_extra(as_of):
    """Daily history of NSE_EXTRA indices from NSE's files, cached in data/nse_index_hist.json."""
    from concurrent.futures import ThreadPoolExecutor
    try:
        cache = json.loads(NSE_HIST.read_text())
    except Exception:
        cache = {"seen": [], "d": {}}
    seen, hist = set(cache.get("seen", [])), cache.get("d", {})
    end = as_of or pd.Timestamp(date.today())
    days = [d for d in pd.bdate_range(end - pd.Timedelta(days=400), end) if d.strftime("%Y-%m-%d") not in seen]
    days = days[-320:][::-1]          # newest first: older history fills in over later runs
    NSE_DEADLINE[0] = time.time() + 240  # at most 4 minutes per run
    want = {n.lower() for _, _, n in NSE_EXTRA}
    sess = requests.Session(); sess.headers.update(NSE_UA)
    got = errors = 0
    with ThreadPoolExecutor(2) as ex:
        for d, day in zip(days, ex.map(lambda d: nse_day(sess, d), days)):
            if day is None:
                errors += 1
                continue
            key = d.strftime("%Y-%m-%d")
            if not day and d >= end - pd.Timedelta(days=4):
                continue   # recent day with no file yet: try again next run, don't mark it a holiday
            seen.add(key)
            for n in want:
                if n in day:
                    hist.setdefault(n, {})[key] = day[n]
            got += bool(day)
    log(f"NSE index files: {got} new days read, {errors} errors, {len(days)} tried")
    seen = sorted(k for k in seen if k >= (end - pd.Timedelta(days=430)).strftime("%Y-%m-%d"))
    for n in hist:
        hist[n] = {k: v for k, v in sorted(hist[n].items()) if k >= seen[0]} if seen else hist[n]
    NSE_HIST.parent.mkdir(exist_ok=True)
    NSE_HIST.write_text(json.dumps({"seen": seen, "d": hist}, separators=(",", ":")))
    out = {}
    for _, name, n in NSE_EXTRA:
        h = hist.get(n.lower())
        if h and len(h) >= 5:
            x = pd.DataFrame(list(h.values()), index=pd.to_datetime(list(h.keys())), columns=["o", "h", "l", "c"], dtype=float).sort_index()
            out[name] = x
    return out


def metrics(x):
    c = x["c"]
    last_d, last = c.index[-1], float(c.iloc[-1])
    def ret(cut):
        base = c[c.index <= cut]
        # the base close must be near the cut-off: a gap in the history must not give a wrong return
        if not len(base) or (cut - base.index[-1]).days > 7:
            return None
        return round((last / float(base.iloc[-1]) - 1) * 100, 2)
    monday = last_d - pd.Timedelta(days=last_d.weekday())
    out = {"tw": ret(monday - pd.Timedelta(days=1)), "tm": ret(last_d.replace(day=1) - pd.Timedelta(days=1)),
           "ytd": ret(pd.Timestamp(last_d.year - 1, 12, 31))}
    for k, off in PERIODS.items():
        out[k] = ret(last_d - off)
    out["d"] = round((last / float(c.iloc[-2]) - 1) * 100, 2) if len(c) > 1 else None
    yr = x[x.index > last_d - pd.DateOffset(years=1)]
    hi, lo = float(yr["h"].max()), float(yr["l"].min())
    e21 = float(c.ewm(span=21, adjust=False).mean().iloc[-1])
    s50 = float(c.rolling(50).mean().iloc[-1]) if len(c) >= 50 else None
    s200 = float(c.rolling(200).mean().iloc[-1]) if len(c) >= 200 else None
    out.update({"c": round(last, 2), "dt": last_d.strftime("%Y-%m-%d"), "hi": round(hi, 2), "lo": round(lo, 2),
                "fh": round((last / hi - 1) * 100, 2),
                "a21": int(last > e21), "a50": None if s50 is None else int(last > s50),
                "a200": None if s200 is None else int(last > s200)})
    return out


def backup():
    log("No index data from Dhan: using the saved history and NSE's daily files")
    try:
        import nse_backup
        return nse_backup.index_frames()
    except Exception as e:
        sys.exit(f"Index backup failed ({type(e).__name__}: {e}): keeping the old indices.js")


def main():
    cid, tok = token()
    spare = None
    if not (cid and tok):
        spare = backup()
    h = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
    as_of = stock_as_of()
    now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    data = {}
    for grp, name, sid in INDICES:
        x = spare.get(sid) if spare else history(h, sid)
        if x is None and not data and not spare and sid == INDICES[2][2]:   # Dhan answers nothing at all
            spare = backup()
            for _, _, i in INDICES[:2]:
                if spare.get(i) is not None:
                    data[i] = spare[i]
            x = spare.get(sid)
        if x is None or len(x) < 30:
            log(f"{name} ({sid}): no data")
            continue
        data[sid] = x
    # Dhan's daily history can stop a day short: add the latest close from the quote API
    today = as_of
    behind = [sid for sid, x in data.items() if as_of is not None and x.index[-1] < as_of]
    if behind and not spare and quotes_are_close_of(as_of, pd.Timestamp(now).tz_localize(None)):
        q = todays_quotes(h, behind)
        added = 0
        for sid in behind:
            v = q.get(sid) or {}
            lp, o = v.get("last_price"), v.get("ohlc") or {}
            if lp:
                x = data[sid]
                if abs(lp / float(x["c"].iloc[-1]) - 1) < 0.2 or sid == 21:   # VIX can jump
                    x.loc[today] = [o.get("open") or lp, max(o.get("high") or lp, lp), min(o.get("low") or lp, lp), lp]
                    added += 1
        log(f"Added the {today.date()} close from quotes for {added} of {len(behind)} indices")
    try:
        extra = nse_extra(as_of)
    except Exception as e:
        log(f"NSE index files failed: {e}")
        extra = {}
    groups = {}
    for grp, name, sid in INDICES:
        if sid not in data:
            continue
        m = metrics(data[sid])
        m["n"] = name
        if sid == 21:
            m["vix"] = 1
        groups.setdefault(grp, []).append(m)
    for grp, name, _ in NSE_EXTRA:
        x = extra.get(name)
        if x is None or len(x) < 5:
            log(f"{name}: no NSE data")
            continue
        m = metrics(x)
        m["n"], m["src"] = name, "NSE"
        m["since"] = x.index[0].strftime("%Y-%m-%d")
        groups.setdefault(grp, []).append(m)
    if not groups:
        sys.exit("No index data: keeping the old indices.js")
    try:   # member stocks of each index (scripts/update_members.py)
        mem = json.loads((ROOT / "data" / "index_members.json").read_text()).get("m", {})
        for g in groups.values():
            for r in g:
                if mem.get(r["n"]):
                    r["k"] = mem[r["n"]]
    except Exception as e:
        log(f"No member lists: {e}")
    dates = pd.Series([r["dt"] for g in groups.values() for r in g]).value_counts()
    payload = {"asOf": dates.index[0], "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "g": [{"n": k, "x": v} for k, v in groups.items()]}
    try:   # never replace a newer day with an older one
        old = re.search(r'"asOf":"([0-9-]{10})"', OUT.read_text(encoding="utf-8")[:300]).group(1)
    except (OSError, AttributeError):
        old = ""
    if old > payload["asOf"]:
        sys.exit(f"Index data only reaches {payload['asOf']}, saved file has {old}: keeping the newer one")
    OUT.write_text("const IDX=" + json.dumps(payload, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    n = sum(len(v) for v in groups.values())
    log(f"Wrote indices.js: {n} of {len(INDICES) + len(NSE_EXTRA)} indices, as of {payload['asOf']}; dates {dates.to_dict()}")


if __name__ == "__main__":
    main()

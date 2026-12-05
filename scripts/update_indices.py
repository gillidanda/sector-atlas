#!/usr/bin/env python3
"""Index performance table -> indices.js

Daily closes of the main NSE/BSE indices from Dhan (segment IDX_I), returns worked out
the same way as the stock table (update_perf.py): calendar windows, base = last close on
or before the cut-off date.

Only indices Dhan carries are listed. The 11 sectoral indices NSE launched in June 2026
(Power, Capital Goods, Hospitals, ...) and Nifty Chemicals are not in Dhan yet: add them
to INDICES with their Dhan security id once they appear in the scrip master.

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
    ("Broad market", "Nifty Smallcap 500", 865), ("Broad market", "Nifty Microcap 250", 444),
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


def todays_quotes(h, ids):
    """Closing values for today from Dhan's quote API, only used after 15:45 IST."""
    try:
        r = requests.post("https://api.dhan.co/v2/marketfeed/ohlc", json={"IDX_I": ids}, headers=h, timeout=30)
        d = ((r.json() or {}).get("data") or {}).get("IDX_I") or {}
        return {int(k): v for k, v in d.items()}
    except Exception as e:
        log(f"Index quotes failed: {e}")
        return {}


def metrics(x):
    c = x["c"]
    last_d, last = c.index[-1], float(c.iloc[-1])
    def ret(cut):
        base = c[c.index <= cut]
        return round((last / float(base.iloc[-1]) - 1) * 100, 2) if len(base) else None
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


def main():
    cid, tok = token()
    if not (cid and tok):
        sys.exit("No Dhan login: keeping the old indices.js")
    h = {"access-token": tok, "client-id": cid, "Content-Type": "application/json"}
    as_of = stock_as_of()
    now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    after_close = (now.hour, now.minute) >= (15, 45)
    data = {}
    for grp, name, sid in INDICES:
        x = history(h, sid)
        if x is None or len(x) < 30:
            log(f"{name} ({sid}): no data")
            continue
        data[sid] = x
    # Dhan's daily history can stop a day short: add today's close from the quote API
    today = pd.Timestamp(now.date())
    behind = [sid for sid, x in data.items() if x.index[-1] < today]
    if behind and after_close and now.weekday() < 5 and as_of is not None and as_of == today:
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
        log(f"Added today's close from quotes for {added} of {len(behind)} indices")
    groups = {}
    for grp, name, sid in INDICES:
        if sid not in data:
            continue
        m = metrics(data[sid])
        m["n"] = name
        if sid == 21:
            m["vix"] = 1
        groups.setdefault(grp, []).append(m)
    if not groups:
        sys.exit("No index data: keeping the old indices.js")
    dates = pd.Series([r["dt"] for g in groups.values() for r in g]).value_counts()
    payload = {"asOf": dates.index[0], "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "g": [{"n": k, "x": v} for k, v in groups.items()]}
    OUT.write_text("const IDX=" + json.dumps(payload, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    n = sum(len(v) for v in groups.values())
    log(f"Wrote indices.js: {n} of {len(INDICES)} indices, as of {payload['asOf']}; dates {dates.to_dict()}")


if __name__ == "__main__":
    main()

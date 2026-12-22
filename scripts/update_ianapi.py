#!/usr/bin/env python3
"""Yearly earnings, ROE and fund ownership from IndianAPI (stock.indianapi.in) -> data/ianapi.json.

Used by update_canslim.py for the A (annual earnings + ROE) and I (institutional sponsorship) letters.
The Hobby plan allows 5,000 requests a month at 1 request a second, so each evening run fetches
at most 400 stocks during the first load and 100 after that: first stocks never fetched, then stocks whose new quarterly results
appeared in fund.js since their last fetch, then the oldest (every stock is refreshed about monthly).

Needs the INDIANAPI_KEY secret. Without it the script does nothing.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "ianapi.json"
URL = "https://stock.indianapi.in/stock"
FIRST_LOAD = int(os.environ.get("IANAPI_FIRST", "400"))   # per run while some stocks were never fetched (about 5 evenings for all ~2,000)
MAX_PER_RUN = 100  # per run afterwards: ~26 runs a month = 2,600 requests, inside the 5,000 limit
REFRESH_DAYS = 30


def load_js(name):
    t = (ROOT / name).read_text(encoding="utf-8")
    return json.loads(t[t.index("{"):t.rstrip().rstrip(";").rindex("}") + 1])


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def extract(j):
    """Keep only what CAN SLIM needs."""
    out = {"name": j.get("companyName"), "ind": (j.get("industry") or "").strip() or None}
    fin = j.get("financials") or []
    ann, qtr = [], []
    for f in fin:
        inc = (f.get("stockFinancialMap") or {}).get("INC") or []
        vals = {r.get("key"): num(r.get("value")) for r in inc if isinstance(r, dict)}
        eps = vals.get("DilutedEPSExcludingExtraOrdItems")
        if eps is None:
            eps = vals.get("DilutedNormalizedEPS")
        rev = vals.get("TotalRevenue") or vals.get("Revenue")
        net = vals.get("NetIncome")
        if net is None:
            net = vals.get("NetIncomeAfterTaxes")
        row = [f.get("EndDate"), eps, rev, net, vals.get("OperatingIncome")]
        if f.get("Type") == "Annual":
            ann.append(row)
        elif f.get("Type") == "Interim":
            qtr.append(row)
    out["ann"] = sorted([r for r in ann if r[0]], reverse=True)[:6]
    out["qtr"] = sorted([r for r in qtr if r[0]], reverse=True)[:12]
    km = j.get("keyMetrics") or {}
    roe = {}
    for v in km.values():
        if isinstance(v, list):
            for x in v:
                k = (x.get("key") or "").rstrip(")")
                if k.startswith("returnOnAverageEquity"):
                    roe[k.replace("returnOnAverageEquity", "")] = num(x.get("value"))
    out["roe"] = roe.get("MostRecentFiscalYear")
    out["roe_ttm"] = roe.get("Trailing12Month")
    out["roe_5y"] = roe.get("5YearAverage")
    sh = {}
    for s in j.get("shareholding") or []:
        name = (s.get("categoryName") or s.get("displayName") or "").lower()
        key = "fii" if "fii" in name or "foreign" in name else "mf" if "mutual" in name or "insurance" in name \
            else "pro" if "promoter" in name else None
        if key:
            sh[key] = sorted([[c.get("holdingDate"), num(c.get("percentage"))] for c in s.get("categories") or []
                              if c.get("holdingDate")])[-6:]
    out["sh"] = sh
    return out


def main():
    key = os.environ.get("INDIANAPI_KEY", "").strip()
    if not key:
        sys.exit("INDIANAPI_KEY not set: skipping IndianAPI")
    perf = load_js("perf.js")["d"]
    try:
        fund = load_js("fund.js")["d"]
    except Exception:
        fund = {}
    db = json.loads(OUT.read_text()) if OUT.exists() else {}
    now = time.time()

    def latest_q(s):
        q = (fund.get(s) or {}).get("q") or []
        return max((r[0] for r in q), default="")

    # TradeLyf stocks (the 1,100 most traded, flag l=1) first, so their cards fill in soonest
    todo_new = sorted([s for s in perf if s not in db], key=lambda s: perf[s].get("l") != 1)
    todo_res = [s for s in perf if s in db and latest_q(s) > (db[s].get("lq") or "")
                and now - db[s].get("t", 0) > 86400 / 2]
    todo_old = sorted([s for s in perf if s in db and ("ind" not in db[s] and db[s].get("ann")
                       or now - db[s].get("t", 0) > REFRESH_DAYS * 86400)],
                      key=lambda s: db[s].get("t", 0))
    # stocks fetched before profit was recorded (first batch): fetch again on a manual full load
    todo_nonet = [s for s in perf if s in db and db[s].get("qtr")
                  and not any(len(r) > 3 and r[3] is not None for r in db[s]["qtr"])] \
        if os.environ.get("IANAPI_FIRST") else []
    # stocks fetched before the industry label was kept: refreshed first among the old ones (used to group new listings)
    todo_old.sort(key=lambda s: "ind" in db[s])
    order = []
    for s in todo_res + todo_new + todo_nonet + todo_old:   # fresh results first, then never fetched, then oldest
        if s not in order:
            order.append(s)
    order = order[:FIRST_LOAD if (todo_new or todo_nonet) else MAX_PER_RUN]
    print(f"IndianAPI: {len(todo_new)} never fetched, {len(todo_res)} with new results, "
          f"{len(todo_old)} older than {REFRESH_DAYS} days; fetching {len(order)}")
    ses = requests.Session()
    ses.headers.update({"x-api-key": key, "accept": "application/json"})
    ok = bad = 0
    for s in order:
        t0 = time.time()
        try:
            r = ses.get(URL, params={"name": s}, timeout=30)
            if r.status_code == 429:
                print("Rate limit or monthly credits used up: stopping for today")
                break
            if r.status_code in (401, 403):
                print(f"Key refused (HTTP {r.status_code}): stopping")
                break
            if r.ok:
                rec = extract(r.json())
                rec["t"] = int(now)
                rec["lq"] = latest_q(s)
                db[s] = rec
                ok += 1
            else:
                db.setdefault(s, {})["t"] = int(now)   # don't retry a missing stock every day
                bad += 1
        except Exception as e:
            print(f"{s}: {e}")
            bad += 1
        time.sleep(max(0.0, 1.1 - (time.time() - t0)))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(db, separators=(",", ":")), encoding="utf-8")
    have = sum(1 for v in db.values() if v.get("ann"))
    print(f"IndianAPI: fetched {ok}, failed {bad}; {have} stocks have yearly data "
          f"({datetime.now(timezone.utc):%Y-%m-%d})")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Add newly listed NSE stocks (IPOs) to the site's stock list in index.html.

Each evening, before the price update:
  1. Read Dhan's public instrument list (no login) and collect every NSE equity symbol in the EQ/BE series.
  2. Symbols not seen on any earlier day are new listings. (The first run only records what exists today.)
  3. Each new symbol is checked on IndianAPI (one request): real companies come back with a name and an
     industry; ETFs, bonds and the like don't, and are skipped.
  4. The company goes into the "New listings" sector, in a sub-sector named after its IndianAPI industry,
     as a Smallcap until its size is known. From then on every page treats it like any other stock.
Seen symbols: data/nse_seen.json. Added listings (symbol -> date, industry): data/new_listings.json.
"""
import csv
import io
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "index.html"
SEEN = ROOT / "data" / "nse_seen.json"
ADDED = ROOT / "data" / "new_listings.json"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
IA_URL = "https://stock.indianapi.in/stock"
SECTOR = "New listings"
MAX_NEW = 15            # IndianAPI requests per run at most
SKIP = re.compile(r"(ETF|BEES|IETF|NIFTY|SENSEX|LIQUID|GOLD|SILVER|^SGB|^NCD|^MAFANG|^MON100|INAV)", re.I)


def log(m):
    print(m, flush=True)


def nse_symbols():
    r = requests.get(SCRIP_MASTER, timeout=120)
    r.raise_for_status()
    rows = csv.DictReader(io.StringIO(r.text))
    cols = rows.fieldnames or []
    pick = lambda *n: next((c for c in n if c in cols), None)
    c_ex, c_seg = pick("SEM_EXM_EXCH_ID", "EXCH_ID"), pick("SEM_SEGMENT", "SEGMENT")
    c_sym = pick("SEM_TRADING_SYMBOL", "UNDERLYING_SYMBOL", "SYMBOL_NAME")
    c_ser = pick("SEM_SERIES", "SERIES")
    c_inst = pick("SEM_INSTRUMENT_NAME", "INSTRUMENT")
    out = set()
    for row in rows:
        if row.get(c_ex) != "NSE" or row.get(c_seg) != "E":
            continue
        if c_ser and row.get(c_ser) not in ("EQ", "BE"):
            continue
        if c_inst and row.get(c_inst) and row[c_inst].upper() not in ("EQUITY", "EQ"):
            continue
        sym = (row.get(c_sym) or "").strip()
        if sym and not SKIP.search(sym):
            out.add(sym)
    return out


def load_data(html):
    m = re.search(r"const DATA_ALL=(\[.*?\]);", html, re.S)
    return m, json.loads(m.group(1))


def main():
    try:
        today_syms = nse_symbols()
    except Exception as e:
        sys.exit(f"Could not read Dhan's instrument list ({e}): no new listings checked today")
    if len(today_syms) < 1000:
        sys.exit(f"Instrument list looks incomplete ({len(today_syms)} symbols): skipping")
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else None
    SEEN.parent.mkdir(exist_ok=True)
    if seen is None:
        SEEN.write_text(json.dumps(sorted(today_syms)))
        log(f"First run: recorded {len(today_syms)} NSE symbols; new listings are picked up from tomorrow")
        return
    html = HTML.read_text(encoding="utf-8")
    m, data = load_data(html)
    on_site = {t[0] for sec in data for sub in sec["s"] for t in sub["x"]}
    new = sorted(s for s in today_syms - seen if s not in on_site)
    log(f"{len(new)} symbols not seen before: {', '.join(new[:30])}")
    added = json.loads(ADDED.read_text()) if ADDED.exists() else {}
    key = os.environ.get("INDIANAPI_KEY", "").strip()
    done = set()
    for s in new[:MAX_NEW]:
        ind, name = None, None
        if key:
            try:
                r = requests.get(IA_URL, params={"name": s}, headers={"x-api-key": key}, timeout=30)
                if r.ok:
                    j = r.json()
                    name, ind = j.get("companyName"), (j.get("industry") or "").strip() or None
            except Exception as e:
                log(f"{s}: IndianAPI lookup failed ({e})")
            time.sleep(1.1)
            if not ind:
                log(f"{s}: no company/industry on IndianAPI (ETF, bond or not found): skipped")
                done.add(s)   # don't look it up again
                continue
        sec = next((x for x in data if x["n"] == SECTOR), None)
        if sec is None:
            sec = {"n": SECTOR, "s": []}
            data.append(sec)
        sub_name = ind or "Unclassified"
        sub = next((x for x in sec["s"] if x["n"] == sub_name), None)
        if sub is None:
            sub = {"n": sub_name, "x": []}
            sec["s"].append(sub)
        sub["x"].append([s, "S"])
        sub["x"].sort()
        added[s] = {"d": date.today().isoformat(), "ind": ind, "name": name}
        done.add(s)
        log(f"Added {s} ({name or '?'}) to {SECTOR} > {sub_name}")
    # symbols beyond MAX_NEW stay "unseen" and are tried on the next run
    SEEN.write_text(json.dumps(sorted((seen | (today_syms - set(new))) | done)))
    if any(v.get("d") == date.today().isoformat() for v in added.values()):
        new_js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        HTML.write_text(html[:m.start(1)] + new_js + html[m.end(1):], encoding="utf-8")
        ADDED.write_text(json.dumps(added, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

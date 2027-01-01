#!/usr/bin/env python3
"""Add newly listed NSE stocks (IPOs) to the site's stock list in index.html.

Each evening, before the price update:
  1. Read Dhan's public instrument list (no login) and collect every NSE equity symbol in the EQ/BE series.
  2. Symbols not seen on any earlier day are new listings. (The first run only records what exists today.)
  3. Only companies are added: the symbol must be in NSE's own list of listed companies (EQUITY_L.csv), which has no
     ETFs, bonds or rights. If that file can't be read, IndianAPI must know the symbol or it must trade as EQ/BE.
     IndianAPI (one request each) gives the industry. New symbols go first; what is left of the nightly limit goes to
     the stocks still waiting for an industry, longest-waiting first. Over the limit a new stock is added anyway.
  4. The company goes into the "New listings" sector as a Smallcap until its size is known. From then on every
     page treats it like any other stock.
  5. Grouping by similar stocks: the stocks already on the site that share its IndianAPI industry label
     (kept in data/ianapi.json) show which of the site's sector > group most of them sit in. Inside "New listings"
     the stock goes under that group's name (NSE -> "Exchanges & Market Infrastructure", like BSE and MCX).
     No clear match yet: it waits in "Industry pending" and is tried again every evening.
     A group set by hand ("fixed": true in data/new_listings.json) is never changed.
  6. One year after listing (full data: 52-week high, 200-day EMA) the stock leaves "New listings" and moves
     into that main sector and group.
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
PENDING = "Industry pending"   # sub-sector for stocks IndianAPI doesn't know yet
NSE_DIR = ROOT / "nse-data"
MAX_NEW = 15            # IndianAPI requests per run at most
IANAPI = ROOT / "data" / "ianapi.json"
GRADUATE_DAYS = 365     # days in New listings before moving into the main sector
MIN_PEERS = 2           # a group needs at least this many stocks with the same industry label
MIN_SHARE = 0.4         # ... and at least this share of them
SKIP = re.compile(r"(ETF|BEES|IETF|NIFTY|SENSEX|LIQUID|GOLD|SILVER|^SGB|^NCD|^MAFANG|^MON100|INAV|-RE\d*$)", re.I)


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


def bhav_eq():
    """EQ/BE symbols in the newest uploaded NSE bhavcopy (sec_bhavdata_full_DDMMYYYY.csv)."""
    files = []
    for f in NSE_DIR.glob("sec_bhavdata_full_*.csv"):
        d = re.search(r"(\d{2})(\d{2})(\d{4})", f.name)
        if d:
            files.append((d.group(3) + d.group(2) + d.group(1), f))
    if not files:
        return set()
    out = set()
    with open(max(files)[1], newline="", encoding="utf-8", errors="ignore") as fh:
        for row in csv.reader(fh):
            if len(row) > 1 and row[1].strip() in ("EQ", "BE"):
                out.add(row[0].strip())
    return out


def companies():
    """{symbol: company name} from NSE's list of listed companies, {} if it can't be read."""
    try:
        import update_indices as ui
        r = requests.get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv", headers=ui.NSE_UA, timeout=40)
        r.raise_for_status()
        rows = list(csv.reader(io.StringIO(r.text)))
        out = {x[0].strip(): x[1].strip() for x in rows[1:] if len(x) > 2}
        if rows[0][0].strip() == "SYMBOL" and len(out) > 1000:
            return out
        log("NSE company list looks incomplete")
    except Exception as e:
        log(f"NSE company list not available ({type(e).__name__})")
    return {}


def ia_lookup(s, key):
    """(name, industry) from IndianAPI, or (None, None)."""
    try:
        r = requests.get(IA_URL, params={"name": s}, headers={"x-api-key": key}, timeout=30)
        if r.ok:
            j = r.json()
            return j.get("companyName"), (j.get("industry") or "").strip() or None
    except Exception as e:
        log(f"{s}: IndianAPI lookup failed ({e})")
    finally:
        time.sleep(1.1)
    return None, None


def load_data(html):
    m = re.search(r"const DATA_ALL=(\[.*?\]);", html, re.S)
    return m, json.loads(m.group(1))


def peer_groups(data):
    """IndianAPI industry label -> Counter of (sector, group) among stocks already on the site."""
    from collections import Counter
    try:
        ia = json.loads(IANAPI.read_text())
    except Exception:
        return {}
    out = {}
    for sec in data:
        if sec["n"] == SECTOR:
            continue
        for sub in sec["s"]:
            if sub["n"].lower().startswith("others"):
                continue
            for t in sub["x"]:
                ind = (ia.get(t[0]) or {}).get("ind")
                if ind:
                    out.setdefault(ind, Counter())[(sec["n"], sub["n"])] += 1
    return out


def best_group(ind, peers):
    c = peers.get(ind) if ind else None
    if not c:
        return None
    (grp, n), tot = c.most_common(1)[0], sum(c.values())
    return grp if n >= MIN_PEERS and n / tot >= MIN_SHARE else None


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
    bhav = bhav_eq()
    log(f"Newest NSE file: {len(bhav)} EQ/BE symbols")
    done, changed, calls = set(), False, 0

    def get_sec():
        sec = next((x for x in data if x["n"] == SECTOR), None)
        if sec is None:
            sec = {"n": SECTOR, "s": []}
            data.append(sec)
        return sec

    def put(sym, sub_name):
        sec = get_sec()
        for sub in sec["s"]:
            sub["x"] = [t for t in sub["x"] if t[0] != sym]
        sec["s"] = [x for x in sec["s"] if x["x"] or x["n"] == sub_name]
        sub = next((x for x in sec["s"] if x["n"] == sub_name), None)
        if sub is None:
            sub = {"n": sub_name, "x": []}
            sec["s"].append(sub)
        sub["x"].append([sym, "S"])
        sub["x"].sort()

    # 1. new symbols
    firms = companies() if new else {}
    for s in new:
        if firms and s not in firms:
            log(f"{s}: not in NSE's list of companies (ETF, rights etc.): not added")
            continue                             # stays unseen: looked at again tomorrow, costs nothing
        name, ind = None, None
        if key and calls < MAX_NEW:
            name, ind = ia_lookup(s, key)
            calls += 1
        if not firms and (re.search(r"\b(ETF|Fund|Index)\b", name or "", re.I) or (not ind and s not in bhav)):
            log(f"{s}: not known as a company: skipped")
            continue
        name = name or re.sub(r"\s+(Limited|Ltd\.?)$", "", firms.get(s, ""), flags=re.I) or None
        put(s, PENDING)
        added[s] = {"d": date.today().isoformat(), "ind": ind, "name": name, "pending": not ind}
        done.add(s)
        changed = True
        log(f"Added {s} ({name or '?'}) to {SECTOR}")
    # 2. stocks added earlier with industry pending: ask IndianAPI again
    if key:
        for s, v in sorted(added.items(), key=lambda x: x[1].get("tried", "")):
            if not v.get("pending") or s in done or calls >= MAX_NEW:
                continue
            name, ind = ia_lookup(s, key)
            calls += 1
            v["tried"] = date.today().isoformat()
            changed = True
            if ind:
                v.update(ind=ind, name=name or v.get("name"), pending=False)
                log(f"{s}: industry found ({ind})")

    # 3. group each listing with similar stocks; after GRADUATE_DAYS move it into the main sector
    peers = peer_groups(data)
    where = {t[0]: (sec["n"], sub["n"], t) for sec in data for sub in sec["s"] for t in sub["x"]}
    today = date.today()
    for s, v in added.items():
        if v.get("moved") or s not in where:
            continue
        if not v.get("fixed"):
            g = best_group(v.get("ind"), peers)
            if g and [v.get("sec"), v.get("grp")] != list(g):
                v["sec"], v["grp"] = g
                changed = True
        grp = v.get("grp") or PENDING
        if where[s][0] == SECTOR and where[s][1] != grp:
            put(s, grp)
            changed = True
            log(f"{s}: grouped under {grp} ({v.get('sec') or '?'})")
        try:
            age = (today - date.fromisoformat(v["d"])).days
        except Exception:
            continue
        if age >= GRADUATE_DAYS and v.get("sec") and v.get("grp"):
            main_sec = next((x for x in data if x["n"] == v["sec"]), None)
            main_sub = next((x for x in main_sec["s"] if x["n"] == v["grp"]), None) if main_sec else None
            if main_sub is None:
                log(f"{s}: {v['sec']} > {v['grp']} not found on the site: stays in {SECTOR}")
                continue
            cap = where[s][2][1]
            sec = get_sec()
            for sub in sec["s"]:
                sub["x"] = [t for t in sub["x"] if t[0] != s]
            sec["s"] = [x for x in sec["s"] if x["x"]]
            main_sub["x"].append([s, cap])
            main_sub["x"].sort()
            v["moved"] = today.isoformat()
            changed = True
            log(f"{s}: one year listed, moved to {v['sec']} > {v['grp']}")
    if not get_sec()["s"]:
        data.remove(get_sec())
    # symbols beyond MAX_NEW stay "unseen" and are tried on the next run
    SEEN.write_text(json.dumps(sorted((seen | (today_syms - set(new))) | done)))
    if changed:
        new_js = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        HTML.write_text(html[:m.start(1)] + new_js + html[m.end(1):], encoding="utf-8")
        ADDED.write_text(json.dumps(added, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Average daily range (ADR, 20 trading days) per stock, in % of close, and its usual rupee volume.

Daily range = (High - Low) / Close * 100. ADR = average of the last 20 days.
Rupee volume ("tv") = shares traded x price, ₹ crore, on a middle (median) day of the last 20,
so one huge day does not make a quiet stock look busy.
Reads the daily Dhan and NSE files in nse-data/, keeps the last 20 days per
stock in data/adr.json. Runs once a day after the price update; skips a day it
already has. Safe to re-run.
"""
import csv, glob, json, os, re
from datetime import datetime
from statistics import median

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
NSE = os.path.join(ROOT, "nse-data")
OUT = os.path.join(ROOT, "data", "adr.json")
N = 20

def day_of(name):
    m = re.search(r"(\d{2})(\d{2})(\d{4})", name)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None

def read_day(path):
    rows = {}
    with open(path, newline="", encoding="utf-8", errors="ignore") as fh:
        rd = csv.DictReader(fh)
        for r in rd:
            sym = (r.get("SYMBOL") or "").strip()
            ser = (r.get("SERIES") or "").strip()
            if not sym or (ser and ser not in ("EQ", "BE")):
                continue
            try:
                hi = float(r.get("HIGH_PRICE") or r.get("HIGH") or 0)
                lo = float(r.get("LOW_PRICE") or r.get("LOW") or 0)
                cl = float(r.get("CLOSE_PRICE") or r.get("CLOSE") or 0)
            except ValueError:
                continue
            if cl > 0 and hi >= lo > 0:
                try:
                    lacs = r.get("TURNOVER_LACS")
                    cr = float(lacs) / 100 if lacs and lacs.strip() else cl * float(r.get("TTL_TRD_QNTY") or 0) / 1e7
                except ValueError:
                    cr = None
                rows[sym] = ((hi - lo) / cl * 100, cr)
    return rows

def main():
    store = {"days": [], "r": {}}
    if os.path.exists(OUT):
        store = json.load(open(OUT))
    # one file per date: prefer the Dhan file, else the NSE bhavcopy
    by_day = {}
    for f in glob.glob(os.path.join(NSE, "*_*.csv")):
        d = day_of(os.path.basename(f))
        if not d:
            continue
        kind = 0 if os.path.basename(f).startswith("dhan_") else 1
        if d not in by_day or kind < by_day[d][0]:
            by_day[d] = (kind, f)
    days = sorted(by_day)
    have = {d: read_day(by_day[d][1]) for d in days}
    # rebuild from the day files each time: simple and always consistent
    keep = days[-N:]
    per, val = {}, {}
    for d in keep:
        for sym, (rng, cr) in have[d].items():
            per.setdefault(sym, []).append(rng)
            if cr is not None:
                val.setdefault(sym, []).append(cr)
    adr = {s: round(sum(v) / len(v), 2) for s, v in per.items() if len(v) >= max(5, len(keep) // 2)}
    tv = {s: round(median(val[s]), 2) for s in adr if val.get(s)}
    json.dump({"asOf": keep[-1] if keep else None, "days": len(keep), "adr": adr, "tv": tv},
              open(OUT, "w"), separators=(",", ":"))
    print(f"ADR for {len(adr)} stocks over {len(keep)} days, as of {keep[-1] if keep else '-'}")

if __name__ == "__main__":
    main()

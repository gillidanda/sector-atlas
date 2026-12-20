"""EMA 10, 20, 50, 100 and 200 per stock, from the daily closes in hist/.

Writes data/emas.json: {asOf, e: {SYM: [close, ema10, ema20, ema50, ema100, ema200]}}.
Standard EMA: k = 2/(n+1), seeded with the simple average of the first n closes.
A stock with fewer closes than n gets null for that EMA.
"""
import glob, json, os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
HIST = os.path.join(ROOT, "hist")
OUT = os.path.join(ROOT, "data", "emas.json")
SPANS = [10, 20, 50, 100, 200]

def ema_last(closes, n):
    if len(closes) < n:
        return None
    e = sum(closes[:n]) / n
    k = 2 / (n + 1)
    for c in closes[n:]:
        e = c * k + e * (1 - k)
    return e

def main():
    series = {}   # sym -> list of (date, close)
    for f in sorted(glob.glob(os.path.join(HIST, "20*.json"))):
        d = json.load(open(f))
        dates = d["d"]
        for sym, closes in d["c"].items():
            lst = series.setdefault(sym, [])
            for dt, c in zip(dates, closes):
                if c is not None:
                    lst.append((dt, c))
    out, asof = {}, None
    for sym, lst in series.items():
        lst.sort()
        cl = [c for _, c in lst]
        if not cl:
            continue
        asof = max(asof or lst[-1][0], lst[-1][0])
        row = [round(cl[-1], 2)] + [None if (v := ema_last(cl, n)) is None else round(v, 2) for n in SPANS]
        out[sym] = row
    json.dump({"asOf": asof, "spans": SPANS, "e": out}, open(OUT, "w"), separators=(",", ":"))
    print(f"EMAs for {len(out)} stocks, as of {asof}")

if __name__ == "__main__":
    main()

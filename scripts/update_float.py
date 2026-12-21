"""Free float % per stock = 100 minus the latest promoter holding (from data/ianapi.json).

Writes data/float.json: {asOf, f: {SYM: float_pct}}. Stocks without a promoter figure are left out.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "ianapi.json"
OUT = ROOT / "data" / "float.json"


def main():
    j = json.loads(SRC.read_text(encoding="utf-8"))
    d = j.get("d", j)
    f, asof = {}, None
    for sym, v in d.items():
        pro = (v.get("sh") or {}).get("pro") or []
        pro = [p for p in pro if p and p[1] is not None]
        if not pro:
            continue
        date, pct = pro[-1]
        f[sym] = round(100 - float(pct), 1)
        asof = max(asof or date, date)
    OUT.write_text(json.dumps({"asOf": asof, "f": f}, separators=(",", ":")), encoding="utf-8")
    print(f"float for {len(f)} stocks, latest holding date {asof}")


if __name__ == "__main__":
    main()

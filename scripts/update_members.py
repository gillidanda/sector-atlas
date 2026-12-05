#!/usr/bin/env python3
"""Index member lists -> data/index_members.json (read by update_indices.py for the Indices page).

Nifty indices: NSE's official constituent files (niftyindices.com/IndexConstituent/...).
Sensex: BSE publishes no simple file, so its 30 members are kept here and updated at each
semi-annual review (next: Shriram Finance replaces Trent from 21 Dec 2026, applied automatically).

Lists change about twice a year, so they are fetched again only when more than 6 days old.
If a file cannot be fetched, the last good list is kept.
"""
import io
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "index_members.json"
BASE = "https://www.niftyindices.com/IndexConstituent/"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "*/*", "Referer": "https://www.niftyindices.com/"}
FILES = {
    "Nifty 50": "ind_nifty50list.csv",
    "Nifty Next 50": "ind_niftynext50list.csv",
    "Nifty 100": "ind_nifty100list.csv",
    "Nifty 200": "ind_nifty200list.csv",
    "Nifty 500": "ind_nifty500list.csv",
    "Nifty Total Market": "ind_niftytotalmarket_list.csv",
    "Nifty LargeMidcap 250": "ind_niftylargemidcap250list.csv",
    "Nifty Midcap Select": "ind_niftymidcapselect_list.csv",
    "Nifty Midcap 50": "ind_niftymidcap50list.csv",
    "Nifty Midcap 100": "ind_niftymidcap100list.csv",
    "Nifty Midcap 150": "ind_niftymidcap150list.csv",
    "Nifty MidSmallcap 400": "ind_niftymidsmallcap400list.csv",
    "Nifty Smallcap 50": "ind_niftysmallcap50list.csv",
    "Nifty Smallcap 100": "ind_niftysmallcap100list.csv",
    "Nifty Smallcap 250": "ind_niftysmallcap250list.csv",
    "Nifty Smallcap 500": "ind_niftysmallcap500_list.csv",
    "Nifty Microcap 250": "ind_niftymicrocap250_list.csv",
    "Nifty Bank": "ind_niftybanklist.csv",
    "Nifty Private Bank": "ind_nifty_privatebanklist.csv",
    "Nifty PSU Bank": "ind_niftypsubanklist.csv",
    "Nifty Financial Services": "ind_niftyfinancelist.csv",
    "Nifty Fin Services 25/50": "ind_niftyfinancialservices25-50list.csv",
    "Nifty Fin Services ex-Bank": "ind_niftyfinancialservicesexbank_list.csv",
    "Nifty MidSmall Fin Services": "ind_niftymidsmallfinancailservice_list.csv",
    "Nifty Capital Markets": "ind_niftyCapitalMarkets_list.csv",
    "Nifty IT": "ind_niftyitlist.csv",
    "Nifty MidSmall IT & Telecom": "ind_niftymidsmallitAndtelecom_list.csv",
    "Nifty Auto": "ind_niftyautolist.csv",
    "Nifty Pharma": "ind_niftypharmalist.csv",
    "Nifty Healthcare": "ind_niftyhealthcarelist.csv",
    "Nifty MidSmall Healthcare": "ind_niftymidsmallhealthcare_list.csv",
    "Nifty FMCG": "ind_niftyfmcglist.csv",
    "Nifty Consumer Durables": "ind_niftyconsumerdurableslist.csv",
    "Nifty Metal": "ind_niftymetallist.csv",
    "Nifty Oil & Gas": "ind_niftyoilgaslist.csv",
    "Nifty Realty": "ind_niftyrealtylist.csv",
    "Nifty Media": "ind_niftymedialist.csv",
    "Nifty Chemicals": "ind_niftychemicals_list.csv",
    "Nifty Cement": "ind_niftycement_list.csv",
    "Nifty NBFC": "ind_niftynbfc_list.csv",
    "Nifty Housing Finance": "ind_niftyhousingfinance_list.csv",
    "Nifty Insurance": "ind_niftyinsurance_list.csv",
    "Nifty Hospitals": "ind_niftyhospitals_list.csv",
    "Nifty Power": "ind_niftypower_list.csv",
    "Nifty Capital Goods": "ind_niftycapitalgoods_list.csv",
    "Nifty Construction": "ind_niftyconstruction_list.csv",
    "Nifty Telecommunications": "ind_niftytelecommunications_list.csv",
    "Nifty Consumer Services": "ind_niftyconsumerservices_list.csv",
    "Nifty Retail": "ind_niftyretail_list.csv",
    "Nifty Commercial & Transport Services": "ind_niftycommercialtransportservices_list.csv",
    "Nifty Energy": "ind_niftyenergylist.csv",
    "Nifty Infrastructure": "ind_niftyinfralist.csv",
    "Nifty India Defence": "ind_niftyindiadefence_list.csv",
    "Nifty India Manufacturing": "ind_niftyindiamanufacturing_list.csv",
    "Nifty PSE": "ind_niftypselist.csv",
    "Nifty CPSE": "ind_niftycpselist.csv",
    "Nifty Commodities": "ind_niftycommoditieslist.csv",
    "Nifty India Consumption": "ind_niftyconsumptionlist.csv",
    "Nifty MNC": "ind_niftymnclist.csv",
    "Nifty Services Sector": "ind_niftyservicelist.csv",
    "Nifty EV & New Age Auto": "ind_niftyEv_NewAgeAutomotive_list.csv",
    "Nifty Housing": "ind_niftyhousing_list.csv",
    "Nifty India Digital": "ind_niftyindiadigital_list.csv",
    "Nifty India Tourism": "ind_niftyindiatourism_list.csv",
    "Nifty Transport & Logistics": "ind_niftytransportationandlogistics_list.csv",
    "Nifty Rural": "ind_niftyrural_list.csv",
    "Nifty IPO": "ind_niftyipo_list.csv"
}
SENSEX = ["ADANIPORTS", "ASIANPAINT", "AXISBANK", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL", "ETERNAL", "HCLTECH",
          "HDFCBANK", "HINDUNILVR", "ICICIBANK", "INDIGO", "INFY", "ITC", "KOTAKBANK", "LT", "M&M", "MARUTI", "NTPC",
          "POWERGRID", "RELIANCE", "SBIN", "SUNPHARMA", "TCS", "TATASTEEL", "TECHM", "TITAN", "TRENT", "ULTRACEMCO"]
SENSEX_CHANGES = [("2026-12-21", "TRENT", "SHRIRAMFIN")]   # (effective date, out, in)


def log(m):
    print(m, flush=True)


def sensex():
    s = list(SENSEX)
    for d, out, inn in SENSEX_CHANGES:
        if date.today().isoformat() >= d and out in s:
            s[s.index(out)] = inn
    return sorted(s)


def main():
    try:
        old = json.loads(OUT.read_text())
    except Exception:
        old = {"fetched": None, "m": {}}
    m = dict(old.get("m", {}))
    m["Sensex"] = sensex()
    fresh = old.get("fetched") and (datetime.now(timezone.utc) - datetime.fromisoformat(old["fetched"])).days < 6
    if fresh and all(k in m for k in FILES):
        log("Index member lists are less than a week old: not fetched again")
    else:
        s = requests.Session(); s.headers.update(UA)
        ok = bad = 0
        for name, fn in FILES.items():
            try:
                r = s.get(BASE + fn, timeout=(5, 20))
                if r.ok and "Symbol" in r.text[:500]:
                    syms = [str(x).strip() for x in pd.read_csv(io.StringIO(r.text))["Symbol"].dropna()]
                    syms = [x for x in syms if not x.upper().startswith("DUMMY")]   # NSE placeholder rows
                    if syms:
                        m[name] = syms; ok += 1
                        continue
                bad += 1; log(f"{name}: HTTP {r.status_code}, kept the old list" if name in m else f"{name}: HTTP {r.status_code}")
            except Exception as e:
                bad += 1; log(f"{name}: {e}")
            time.sleep(0.3)
        log(f"Index member lists: {ok} fetched, {bad} failed")
        if ok:
            old["fetched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"fetched": old.get("fetched"), "m": m}, separators=(",", ":")))
    log(f"Saved members for {len(m)} indices")


if __name__ == "__main__":
    main()

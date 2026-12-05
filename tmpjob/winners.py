import requests, io, pandas as pd, time
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept": "*/*", "Referer": "https://www.niftyindices.com/"}
s = requests.Session(); s.headers.update(UA)
C = {
 "Nifty 50": ["nifty50"], "Nifty Next 50": ["niftynext50"], "Nifty 100": ["nifty100"], "Nifty 200": ["nifty200"], "Nifty 500": ["nifty500"],
 "Nifty Total Market": ["niftytotalmarket_", "niftytotalmarket"], "Nifty LargeMidcap 250": ["niftylargemidcap250"], "Nifty Midcap Select": ["niftymidcapselect_", "niftymidcapselect"],
 "Nifty Midcap 50": ["niftymidcap50"], "Nifty Midcap 100": ["niftymidcap100"], "Nifty Midcap 150": ["niftymidcap150"], "Nifty MidSmallcap 400": ["niftymidsmallcap400"],
 "Nifty Smallcap 50": ["niftysmallcap50"], "Nifty Smallcap 100": ["niftysmallcap100"], "Nifty Smallcap 250": ["niftysmallcap250"], "Nifty Smallcap 500": ["niftysmallcap500", "niftysmallcap500_"],
 "Nifty Microcap 250": ["niftymicrocap250_", "niftymicrocap250"],
 "Nifty Bank": ["niftybank"], "Nifty Private Bank": ["nifty_privatebank", "niftyprivatebank"], "Nifty PSU Bank": ["niftypsubank"], "Nifty Financial Services": ["niftyfinance"],
 "Nifty Fin Services 25/50": ["niftyfinancialservices25-50", "niftyfinancialservices25_50"], "Nifty Fin Services ex-Bank": ["niftyfinancialservicesexbank_", "niftyfinancialservicesexbank"],
 "Nifty MidSmall Fin Services": ["niftymidsmallfinancailservice_", "niftymidsmallfinancialservice_", "niftymidsmallfinancialservices_"], "Nifty Capital Markets": ["niftyCapitalMarkets_", "niftycapitalmarkets_"],
 "Nifty IT": ["niftyit"], "Nifty MidSmall IT & Telecom": ["niftymidsmallitAndtelecom_", "niftymidsmallitandtelecom_"], "Nifty Auto": ["niftyauto"], "Nifty Pharma": ["niftypharma"],
 "Nifty Healthcare": ["niftyhealthcare"], "Nifty MidSmall Healthcare": ["niftymidsmallhealthcare_"], "Nifty FMCG": ["niftyfmcg"], "Nifty Consumer Durables": ["niftyconsumerdurables"],
 "Nifty Metal": ["niftymetal"], "Nifty Oil & Gas": ["niftyoilgas"], "Nifty Realty": ["niftyrealty"], "Nifty Media": ["niftymedia"], "Nifty Chemicals": ["niftychemicals_", "niftychemicals"],
 "Nifty Cement": ["niftycement_", "niftycement"], "Nifty NBFC": ["niftynbfc_", "niftynbfc"], "Nifty Housing Finance": ["niftyhousingfinance_", "niftyhousingfinance"], "Nifty Insurance": ["niftyinsurance_", "niftyinsurance"],
 "Nifty Hospitals": ["niftyhospitals_", "niftyhospitals"], "Nifty Power": ["niftypower_", "niftypower"], "Nifty Capital Goods": ["niftycapitalgoods_", "niftycapitalgoods"], "Nifty Construction": ["niftyconstruction_", "niftyconstruction"],
 "Nifty Telecommunications": ["niftytelecommunications_", "niftytelecommunications", "niftytelecom_"], "Nifty Consumer Services": ["niftyconsumerservices_", "niftyconsumerservices"], "Nifty Retail": ["niftyretail_", "niftyretail"],
 "Nifty Commercial & Transport Services": ["niftycommercialandtransportservices_", "niftycommercialtransportservices_", "niftycommercial&transportservices_"],
 "Nifty Energy": ["niftyenergy"], "Nifty Infrastructure": ["niftyinfra"], "Nifty India Defence": ["niftyindiadefence_"], "Nifty India Manufacturing": ["niftyindiamanufacturing_"], "Nifty PSE": ["niftypse"],
 "Nifty CPSE": ["niftycpse"], "Nifty Commodities": ["niftycommodities"], "Nifty India Consumption": ["niftyconsumption"], "Nifty MNC": ["niftymnc"], "Nifty Services Sector": ["niftyservice"],
 "Nifty EV & New Age Auto": ["niftyEv_NewAgeAutomotive_", "niftyev_newageautomotive_"], "Nifty Housing": ["niftyhousing_"], "Nifty India Digital": ["niftyindiadigital_"], "Nifty India Tourism": ["niftyindiatourism_"],
 "Nifty Transport & Logistics": ["niftytransportationandlogistics_", "niftytransportationlogistics_"], "Nifty Rural": ["niftyrural_"], "Nifty IPO": ["niftyipo_"],
}
HOSTS = ["https://www.niftyindices.com/IndexConstituent/ind_{}list.csv", "https://nsearchives.nseindia.com/content/indices/ind_{}list.csv"]
found = {}
for name, cands in C.items():
    ok = None
    for c in cands:
        for h in HOSTS:
            url = h.format(c)
            try:
                r = s.get(url, timeout=(5, 15))
            except Exception as e:
                continue
            if r.ok and "Symbol" in r.text[:400]:
                df = pd.read_csv(io.StringIO(r.text)); ok = (url, len(df), list(df["Symbol"])[:3]); break
            time.sleep(0.2)
        if ok: break
    print("IDXM|%s|%s" % (name, ok), flush=True)

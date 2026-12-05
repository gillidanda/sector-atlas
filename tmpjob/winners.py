import requests, io, pandas as pd, time
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/"}
s = requests.Session(); s.headers.update(UA)
for url in ["https://nsearchives.nseindia.com/content/indices/ind_close_all_04122026.csv",
            "https://archives.nseindia.com/content/indices/ind_close_all_04122026.csv",
            "https://nsearchives.nseindia.com/content/indices/ind_close_all_15062025.csv"]:
    try:
        r = s.get(url, timeout=30); print("URL", url, r.status_code, len(r.content), r.text[:300].replace("\n", " / "))
    except Exception as e: print("URL", url, "ERR", e)
try:
    r = s.get("https://nsearchives.nseindia.com/content/indices/ind_close_all_04122026.csv", timeout=30)
    df = pd.read_csv(io.StringIO(r.text)); print("ROWS", len(df), list(df.columns))
    for n in df.iloc[:, 0]: print("NAME|" + str(n))
except Exception as e: print("parse", e)
# niftyindices historical API
try:
    s2 = requests.Session(); s2.headers.update({**UA, "Content-Type": "application/json; charset=UTF-8", "Referer": "https://www.niftyindices.com/reports/historical-data", "X-Requested-With": "XMLHttpRequest"})
    s2.get("https://www.niftyindices.com/reports/historical-data", timeout=30)
    body = {"cinfo": "{'name':'NIFTY POWER','startDate':'01-Oct-2026','endDate':'04-Dec-2026','indexName':'NIFTY POWER'}"}
    r = s2.post("https://www.niftyindices.com/Backpage.aspx/getHistoricaldatatabletoString", json=body, timeout=30)
    print("NIFTYIDX", r.status_code, r.text[:400])
except Exception as e: print("NIFTYIDX ERR", e)

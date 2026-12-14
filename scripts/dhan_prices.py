"""
Today's prices from the paid Dhan Data API, saved as a small file in nse-data/
so the normal update (update_perf.py) uses them like an NSE file.

- Runs outside market hours. Uses Dhan's market quote (last traded price and volume),
  dated by the day the shares last traded, so a late or weekend run still files them correctly.
- If you also upload NSE's official file for the same day, the NSE file wins
  (it is read after this one), because NSE's official close can differ by a few paise.
- Never prints or saves the access token.

Secrets (GitHub → Settings → Secrets and variables → Actions):
  DHAN_CLIENT_ID      your Dhan client ID                      (required)
  and either
  DHAN_ACCESS_TOKEN   a token from web.dhan.co (valid 24 hours)
  or, for fully automatic daily login:
  DHAN_PIN + DHAN_TOTP_SECRET   your Dhan PIN and the TOTP setup key

Run:  python scripts/dhan_prices.py
"""
import csv
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "nse-data"
IST = timezone(timedelta(hours=5, minutes=30))
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
QUOTE_URL = "https://api.dhan.co/v2/marketfeed/quote"
TOKEN_URL = "https://auth.dhan.co/app/generateAccessToken"
# Token handed to update_perf.py in the same run; kept outside the repo, never committed
TOKEN_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_token"
FAIL_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "dhan_login_failed"


def log(msg):
    print(msg, flush=True)


def load_tickers():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA(?:_ALL)?=(\[.*?\]);\s*(?:let DATA=DATA_ALL;\s*)?const CAPN", html, re.S)
    data = json.loads(m.group(1))
    return sorted({t[0] for sec in data for sub in sec["s"] for t in sub["x"]})


def get_token(client_id):
    token = os.environ.get("DHAN_ACCESS_TOKEN", "").strip()
    pin = os.environ.get("DHAN_PIN", "").strip()
    secret = os.environ.get("DHAN_TOTP_SECRET", "").strip().replace(" ", "")
    if pin and secret:
        if FAIL_FILE.exists():  # an earlier step of this run was refused: don't spend another login
            return token or None
        import pyotp
        r = requests.post(TOKEN_URL, params={"dhanClientId": client_id, "pin": pin,
                                             "totp": pyotp.TOTP(secret).now()}, timeout=30)
        try:
            j = r.json()
        except ValueError:
            j = {}
        if r.ok and j.get("accessToken"):
            log("Logged in to Dhan with PIN + TOTP.")
            return j["accessToken"]
        # Dhan's reason, without anything secret (e.g. the 5-active-tokens limit)
        why = {k: v for k, v in j.items() if k.lower() not in ("accesstoken", "token", "pin", "totp")} \
            if isinstance(j, dict) else {}
        log(f"Dhan PIN + TOTP login failed (HTTP {r.status_code}): {json.dumps(why)[:300]}")
        try:
            FAIL_FILE.write_text("1")
        except OSError:
            pass
    if token:
        return token
    return None


def security_ids(tickers):
    """NSE equity trading symbol -> Dhan security id, from Dhan's instrument list."""
    r = requests.get(SCRIP_MASTER, timeout=120)
    r.raise_for_status()
    rows = csv.DictReader(io.StringIO(r.text))
    cols = rows.fieldnames or []

    def pick(*names):
        for n in names:
            if n in cols:
                return n
        raise KeyError(f"Dhan instrument list has no column like {names}")

    c_ex = pick("SEM_EXM_EXCH_ID", "EXCH_ID")
    c_seg = pick("SEM_SEGMENT", "SEGMENT")
    c_id = pick("SEM_SMST_SECURITY_ID", "SECURITY_ID")
    c_sym = pick("SEM_TRADING_SYMBOL", "UNDERLYING_SYMBOL", "SYMBOL_NAME")
    c_ser = next((c for c in ("SEM_SERIES", "SERIES") if c in cols), None)
    want, out = set(tickers), {}
    for row in rows:
        if row[c_ex] != "NSE" or row[c_seg] != "E":
            continue
        sym = row[c_sym].strip()
        if sym in want and (sym not in out or (c_ser and row[c_ser] == "EQ")):
            out[sym] = int(float(row[c_id]))
    return out


def fetch_quotes(ids, client_id, token):
    """{security id: quote dict}. 1000 instruments per request, 1 request per second."""
    headers = {"access-token": token, "client-id": client_id, "Content-Type": "application/json",
               "Accept": "application/json"}
    allq, idlist = {}, list(ids)
    for i in range(0, len(idlist), 1000):
        chunk = idlist[i:i + 1000]
        for attempt in range(3):
            r = requests.post(QUOTE_URL, headers=headers, json={"NSE_EQ": chunk}, timeout=60)
            if r.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue
            break
        if r.status_code in (401, 403):
            raise PermissionError(f"Dhan refused the request (HTTP {r.status_code}): token expired, "
                                  "or the Data API subscription is not active.")
        r.raise_for_status()
        seg = (r.json().get("data") or {}).get("NSE_EQ") or {}
        for k, v in seg.items():
            allq[int(k)] = v
        time.sleep(1.1)
    return allq


def main():
    client_id = os.environ.get("DHAN_CLIENT_ID", "").strip()
    if not client_id:
        log("No DHAN_CLIENT_ID secret: skipping Dhan (Yahoo / NSE files still used).")
        return
    now = datetime.now(IST)
    if now.weekday() < 5 and 9 <= now.hour and (now.hour, now.minute) < (15, 45):
        log("Market is open: skipping Dhan (only closing prices are saved).")
        return
    token = get_token(client_id)
    if not token:
        log("No usable Dhan token: skipping Dhan.")
        return
    try:
        TOKEN_FILE.write_text(token)
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass

    tickers = load_tickers()
    ids = security_ids(tickers)
    log(f"Dhan instrument list: matched {len(ids)} of {len(tickers)} tickers.")
    quotes = fetch_quotes(ids.values(), client_id, token)

    by_id = {v: k for k, v in ids.items()}
    # Date the prices by the day they traded (handles late GitHub runs, weekends and holidays)
    days = {}
    for q in quotes.values():
        m = re.match(r"(\d{2})/(\d{2})/(\d{4})", str(q.get("last_trade_time") or ""))
        if m:
            k = (int(m.group(3)), int(m.group(2)), int(m.group(1)))
            days[k] = days.get(k, 0) + 1
    if days:
        y, mo, dd = max(days, key=days.get)
        trade_day = datetime(y, mo, dd)
    elif now.weekday() < 5 and now.hour >= 16:
        trade_day = now
    else:
        log("Dhan quotes carry no trade date and it is not a weekday evening: not saved.")
        return
    rows, today = [], trade_day.strftime("%d-%b-%Y")
    for sid, q in quotes.items():
        sym = by_id.get(sid)
        ltp = q.get("last_price")
        if not sym or not ltp:
            continue
        o = q.get("ohlc") or {}
        rows.append({"SYMBOL": sym, "SERIES": "EQ", "DATE1": today, "PREV_CLOSE": 0,
                     "CLOSE_PRICE": ltp, "TTL_TRD_QNTY": q.get("volume") or 0,
                     "OPEN_PRICE": o.get("open") or "", "HIGH_PRICE": o.get("high") or "",
                     "LOW_PRICE": o.get("low") or ""})
    if len(rows) < 0.7 * len(tickers):
        log(f"Only {len(rows)} Dhan quotes: not saved.")
        return

    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"dhan_{trade_day.strftime('%d%m%Y')}.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["SYMBOL", "SERIES", "DATE1", "PREV_CLOSE", "CLOSE_PRICE", "TTL_TRD_QNTY",
                                           "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE"])
        w.writeheader()
        w.writerows(rows)
    log(f"Saved {len(rows)} Dhan prices to {out.name}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never stop the price update because of Dhan
        log(f"Dhan step skipped: {e}")
        sys.exit(0)

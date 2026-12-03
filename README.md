# Sector Atlas

Static site (index.html) plus a daily price job.

## One-time setup
1. Create a GitHub repo and push this folder (keep the `.github` folder).
2. Settings > Pages > Deploy from branch > `main` / root.
3. Actions tab > "Update prices" > Run workflow (creates `perf.js` the first time).

After that it runs Mon-Fri at 17:00 IST, fetches EOD closes, rewrites `perf.js`, and commits only if it changed.
Add or move tickers by editing `DATA` in `index.html`; the job reads the list from there.

## System picks (Brooks + The Trader's Handbook)
`scripts/update_system.py` runs after the watchlist in the same job and writes `system.js` and
`system_charts.js`. It uses only bars up to the last completed session (no look-ahead), lists the
stocks whose setup passes every rule for a buy-stop the next day, and gives a rule-based read and
plan for every tradable stock on the **System picks** page. Each evening it also scores the
previous lists against what actually happened next (day-1 and 5-session checks).

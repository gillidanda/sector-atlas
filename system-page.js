/* System picks + chart reader (system.js, built daily by scripts/update_system.py).
   Rules: Al Brooks price action + The Trader's Handbook (Moglen et al.). Everything here is
   worked out from bars up to the last completed session only: no next-day data is ever used. */
const SY = typeof SYSTEM !== 'undefined' ? SYSTEM : null;
const SYS = { f: 'all', sym: null, q: '' };
const SYS_FK = SY ? Object.fromEntries(SY.fk.map((k, i) => [k, i])) : {};
const sysF = (sym, k) => { const a = SY && SY.all[sym]; return a ? a[SYS_FK[k]] : undefined };
const sysAcct = () => ({ cap: +store.get('sys.cap', 0) || 0, risk: +store.get('sys.risk', SY ? SY.risk : 0.5) || 0.5 });
const SYS_PHASE = {
  off: ['Cycle OFF', 'The Nifty closed twice below its 21 EMA, the second time under the prior day’s low. Mostly cash: beginners take no new longs. Watch which stocks hold up best — they lead the next upswing.'],
  start: ['New cycle, days 1–3', 'Best reward-to-risk of the cycle. Test with half size on the strongest set-up leaders; go to full size only after the first trades work.'],
  stress: ['Stress-test window, days 4–6', 'The first sharp down day usually comes now. Have stops at breakeven or in profit so your equity makes a higher low even if everything stops out.'],
  trend: ['Cycle ON, established', 'Trade normally. Size up while trades keep working (progressive exposure).'],
  late: ['Late cycle (45+ sessions)', 'Be stricter: smaller adds, skip laggards just breaking out, sell more into strength.']
};
const SYS_ST = { pb: 'Two-legged pullback to a moving average the stock respects (Brooks M2B / Moglen MA pullback).', pb1: 'One-legged pullback to a respected moving average.', cp: 'Short-term pivot on the right side of a base, with a higher low (Moglen consolidation pivot).', bo: 'Sitting just under the high of a 5+ week base.', lp: 'Short and medium averages converged (Moglen launch pad).', gp: 'High-volume gap-up still holding; buy the continuation through the gap-day close (Moglen HVC).', rc: 'Undercut a key level and closed back above it (Moglen key support reclaim / oops).' };
const SYS_FLAG = { 'weak bar': 'Today’s bar is not a bull bar closing in its upper half. Brooks: wait for a second entry above a bull bar.', 'bear run': 'Four of the last five bars were strong down bars. Brooks: skip the first entry, take the second.', 'barb': 'Barb Wire (overlapping bars with dojis near the 21 EMA). Brooks: never buy its breakout; wait for a failed breakout or a clear trend bar.', 'regime off': 'Market cycle is OFF: watch only.' };
const inrS = v => v == null ? '–' : '₹' + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });

function sysTrack() {
  const p = SY.prev, h = SY.hist || [], p5 = SY.prev5, h5 = SY.hist5 || [];
  if (!p && !h.length) return '<p class="lead">Forward check starts with the next session: every evening this page scores the previous day’s TAKE list using only the bars that came after it.</p>';
  let t = '';
  if (p) t += 'TAKE list of ' + ndDate(p.of) + ' on ' + ndDate(p.on) + ': <b>' + p.trig + '</b> of ' + p.n + ' triggered' + (p.skip ? ', ' + p.skip + ' skipped (opened >1.5% above the trigger)' : '') + ', ' + p.win + ' closed above entry, ' + p.stop + ' hit the stop' + (p.avg == null ? '' : ', average ' + pc(p.avg)) + '. ';
  if (h.length > 1) { const T = h.reduce((a, x) => a + x.trig, 0), W = h.reduce((a, x) => a + x.win, 0); t += 'Last ' + h.length + ' sessions: ' + T + ' triggers, ' + (T ? Math.round(W / T * 100) : 0) + '% green on day 1. ' }
  if (h5.length) { const T = h5.reduce((a, x) => a + x.trig, 0), S = h5.reduce((a, x) => a + x.stop, 0), H = h5.reduce((a, x) => a + x.hit5, 0), av = h5.filter(x => x.avg != null); t += '5-session check (' + h5.length + ' lists): ' + T + ' trades, ' + H + ' reached +5%, ' + S + ' stopped' + (av.length ? ', average ' + pc(av.reduce((a, x) => a + x.avg * x.trig, 0) / Math.max(1, T)) + ' per trade with the system’s exits' : '') + '.' }
  return '<p class="lead">' + t + '</p>';
}

function sysRegimeHTML() {
  const g = SY.regime, ph = SYS_PHASE[g.phase] || ['', ''];
  return '<section class="perf sysreg ' + (g.on ? 'on' : 'off') + '"><h2>Market regime · Nifty 50 <span class="sectag">· close of ' + esc(ndDate(g.asOf)) + '</span></h2>' +
    '<p><b>' + ph[0] + (g.on && g.days ? ' (day ' + g.days + ')' : '') + '.</b> Nifty ' + g.c.toLocaleString('en-IN') + ', ' + (g.d21 >= 0 ? '+' : '') + g.d21 + '% vs its 21 EMA (' + g.e21.toLocaleString('en-IN') + ')' +
    (g.s200 ? ', ' + (g.up200 ? 'above a rising 200-day' : 'not in a 200-day uptrend') : '') + (g.up10 ? ', short-term trend up' : ', short-term trend not up') + '.</p>' +
    '<p>' + ph[1] + ' Base position size today: <b>' + g.base + '%</b> of capital.</p></section>';
}

function sysAcctHTML() {
  const a = sysAcct();
  return '<div class="tools sysacct"><label>Capital ₹ <input id="sysCap" type="number" min="0" step="10000" value="' + (a.cap || '') + '" placeholder="e.g. 500000"></label>' +
    '<label>Risk per trade % <input id="sysRisk" type="number" min="0.1" max="2" step="0.05" value="' + a.risk + '"></label>' +
    '<span class="sectag">Used for the shares column. Saved in this browser only.</span></div>';
}

function sysSize(r) {
  const a = sysAcct(), pos = Math.min(r.cap || 10, a.risk / r.rk * 100);
  const sh = a.cap ? Math.floor(a.cap * pos / 100 / r.bs) : null;
  return { pos: Math.round(pos * 10) / 10, sh };
}

function systemHTML() {
  if (!SY) return '<h1>System picks</h1><p class="empty">No system data yet. Run the Update prices workflow once, then reload.</p>';
  const all = SY.rows.filter(r => !TK[r.s] || state.caps.has(TK[r.s].cap));
  const f = SYS.f;
  const pass = r => f === 'all' || (f === 'A' ? r.gr === 'A' : r.v === f);
  const rs = all.filter(pass);
  COPY.sys = rs.map(r => r.s);
  const cnt = k => all.filter(r => k === 'all' || (k === 'A' ? r.gr === 'A' : r.v === k)).length;
  const btn = (k, l) => '<button type="button" class="cap" data-sysf="' + k + '" aria-pressed="' + (f === k) + '">' + l + ' <span class="sectag">' + cnt(k) + '</span></button>';
  let h = '<h1>System picks</h1><p class="lead">All ' + SY.n.toLocaleString() + ' stocks run through the Brooks + Trader’s Handbook rules after the close of ' + esc(ndDate(SY.asOf)) + ', using no data from after that session. ' +
    SY.g.toLocaleString() + ' passed the tradability gate; ' + SY.rows.length + ' show a valid setup. <b>TAKE</b> = every gate passes, place the buy-stop tomorrow. <b>WAIT</b> = setup is there but a rule says not yet. Click a stock to read its chart.</p>' +
    sysTrack() + sysRegimeHTML() + sysAcctHTML() +
    '<div class="caps" style="margin-bottom:12px" role="group" aria-label="Filter">' + btn('all', 'All') + btn('TAKE', 'TAKE') + btn('WAIT', 'WAIT') + btn('A', 'Grade A') + '</div>' +
    '<div class="tools">' + copyBtn('sys') + '</div>';
  if (!rs.length) h += '<p class="empty">Nothing passes the rules today. In a weak or choppy market that is the system working: no trade is a fine trade.</p>';
  else {
    h += '<div class="tw"><table class="st"><thead><tr><th>#</th><th class="tl">Stock</th><th class="tl">Sector</th><th class="tl">Setup</th><th class="tl">Verdict</th><th class="tl">Score</th><th>Close</th><th>Day</th><th title="Buy-stop for tomorrow">Buy above</th><th>Stop</th><th>Risk</th><th title="Position size as % of capital, for your risk per trade, capped by the regime">Size</th><th>Shares</th><th title="Moglen edges found on the chart">Edges</th><th title="3-month return rank against all tradable stocks">RS</th></tr></thead><tbody>';
    rs.forEach((r, i) => {
      const m = TK[r.s], z = sysSize(r);
      const why = (SYS_ST[r.st] || '') + '\n' + r.note + (r.fl.length ? '\n\nWAIT because:\n- ' + r.fl.map(x => SYS_FLAG[x] || x).join('\n- ') : '') + '\n\nEdges: ' + (r.ed.join(', ') || 'none') + (r.g ? '\nGrowth YoY: sales ' + (r.g[0] == null ? 'n/a' : r.g[0] + '%') + ', EPS ' + (r.g[1] == null ? 'n/a' : r.g[1] + '%') : '\nGrowth: no data');
      h += '<tr class="sysrow' + (SYS.sym === r.s ? ' sel' : '') + '" data-sysread="' + esc(r.s) + '"><td>' + (i + 1) + '</td><td class="tl" style="white-space:nowrap">' + flagBtn(r.s) + '<a class="tk" href="https://www.screener.in/company/' + encodeURIComponent(r.s) + '/" target="_blank" rel="noopener">' + esc(r.s) + '</a>' + chartBtn(r.s) + '</td>' +
        '<td class="tl">' + (m ? esc(m.sub) + '<span class="sectag"> · ' + esc(m.sec) + '</span>' : '–') + '</td>' +
        '<td class="tl" title="' + esc(why) + '">' + esc(r.sn) + ' <span class="sectag">' + r.tier + '</span></td>' +
        '<td class="tl"><span class="sysv ' + r.v + '"' + (r.fl.length ? ' title="' + esc(r.fl.map(x => SYS_FLAG[x] || x).join(' ')) + '"' : '') + '>' + r.v + '</span></td>' +
        '<td class="tl"><span class="rbar"><i style="width:' + r.sc + '%"></i></span>' + r.sc + '<span class="grd ' + r.gr + '">' + r.gr + '</span></td>' +
        '<td>' + inrS(r.p) + '</td><td>' + pc(r.r) + '</td><td>' + inrS(r.bs) + '</td><td>' + inrS(r.sl) + '</td><td>' + r.rk.toFixed(1) + '%</td>' +
        '<td>' + z.pos + '%</td><td>' + (z.sh == null ? '<span class="sectag">set capital</span>' : z.sh.toLocaleString('en-IN')) + '</td>' +
        '<td title="' + esc(r.ed.join(', ')) + '">' + r.ed.length + '</td><td>' + r.rs + '</td></tr>';
    });
    h += '</tbody></table></div>';
  }
  h += sysReaderHTML() + sysRulesHTML();
  return h;
}

/* ---------- Chart reader: today's read + tomorrow's plan for any stock ---------- */
function sysReaderHTML() {
  const opts = Object.keys(SY.all).sort().map(s => '<option value="' + esc(s) + '">').join('');
  return '<section class="perf" id="sysReader"><h2>Chart reader</h2><p class="lead">Pick any stock: the rules read its last completed bar and lay out what they see and what tomorrow’s plan would be. Same rules as the list above, no next-day data.</p>' +
    '<div class="tools"><input id="sysQ" list="sysList" placeholder="Type a ticker, e.g. RELIANCE" value="' + esc(SYS.q || SYS.sym || '') + '" autocomplete="off"><datalist id="sysList">' + opts + '</datalist><button type="button" class="btn2" data-sysgo="1">Read chart</button></div>' +
    (SYS.sym ? sysReadHTML(SYS.sym) : '<p class="empty">Click a row in the table, or type a ticker.</p>') + '</section>';
}

function sysReadHTML(sym) {
  const a = SY.all[sym];
  if (!a) return '<p class="empty">' + esc(sym) + ' did not pass the tradability gate today (needs 130+ days of history, ₹5 crore average daily traded value, price ₹20+, ADR 3%+), so the system has no plan for it.</p>';
  const F = k => a[SYS_FK[k]];
  const row = SY.rows.find(r => r.s === sym);
  const see = [], plan = [];
  const stageTxt = { 2: 'Stage 2 uptrend: price above the 50-day, the 50-day above a rising 200-day.', 4: 'Stage 4 downtrend: price below the 50-day, the 50-day below a falling 200-day.', 3: 'Stage 3 / topping: below the 50-day but still above the 200-day.', 1: 'Stage 1 / basing: around a flat 200-day.', 0: 'Too little history for a 200-day average.' };
  see.push('<b>Trend.</b> ' + stageTxt[F('stage')] + ' Daily chart reads as ' + (F('trend') === 'up' ? 'an uptrend (price > 21 EMA > 50 SMA, 21 EMA rising)' : F('trend') === 'down' ? 'a downtrend (price < 21 EMA < 50 SMA, 21 EMA falling)' : 'a trading range — Brooks: fade the edges, don’t buy breakouts in the middle') + '.');
  const d = (k, n) => F(k) == null ? '' : n + ' ' + (F(k) >= 0 ? '+' : '') + F(k) + '%';
  see.push('<b>Averages.</b> Close ' + inrS(F('c')) + ': ' + [d('d21', '21 EMA'), d('d50', '50 SMA'), d('d200', '200 SMA')].filter(Boolean).join(', ') + '. ' + (F('ext') >= 3 ? 'Stretched ' + F('ext') + ' ADRs above the 21 EMA.' : F('ext') <= -1 ? 'Below the 21 EMA.' : 'Close to the 21 EMA.') + ' ' + F('dhi') + '% from the 52-week high.');
  const barTxt = F('bar') === 1 ? 'a bull bar' : F('bar') === -1 ? 'a bear bar' : 'a doji (one-bar trading range)';
  see.push('<b>Today’s bar.</b> ' + (F('r') >= 0 ? '+' : '') + F('r') + '%, ' + barTxt + ' closing at ' + F('dcr') + '% of its range — ' + (F('dcr') >= 70 ? 'buyers won the day' : F('dcr') <= 30 ? 'sellers won the day' : 'neither side won') + '.' + (F('ins') ? ' Inside day.' : '') + (F('nr7') ? ' Narrowest range in 7 days (NR7): volatility is contracting.' : '') + ' Volume ' + F('vd1') + '× its 50-day average.');
  see.push('<b>Base.</b> High of the last 60 sessions was ' + F('dh') + ' session(s) ago, after a ' + F('run') + '% run; deepest pullback since ' + F('dep') + '%. Last 5 days span ' + F('tg') + ' ADRs (' + (F('tg') <= 1.5 ? 'tight' : F('tg') <= 2.5 ? 'fairly tight' : 'loose') + '), 5-day volume ' + F('vd') + '× normal (' + (F('vd') <= 0.8 ? 'drying up' : F('vd') >= 1.3 ? 'heavy' : 'normal') + '). ' + (F('legs') ? 'Pullback so far: ' + F('legs') + ' leg' + (F('legs') > 1 ? 's' : '') + '.' : ''));
  see.push('<b>Strength.</b> 3-month RS rank ' + F('rs') + '/100' + (F('rsh') ? ', RS line vs Nifty at a 3-month high' : '') + '. ADR ' + F('adr') + '%. Edges: ' + (F('edges').length ? F('edges').join(', ') : 'none') + '.');
  const warn = [];
  if (F('barb')) warn.push('Barb Wire: overlapping bars with dojis near the 21 EMA — don’t trade its breakout.');
  if (F('bear4')) warn.push('Strong down run: 4 of the last 5 bars fell — any long needs a second entry.');
  if (F('clim')) warn.push('Climactic / extended: no tight, logical stop nearby — wait for a pullback or a new base.');
  if (warn.length) see.push('<b>Brooks warnings.</b> ' + warn.join(' '));
  if (!SY.regime.on) see.push('<b>Market.</b> Nifty cycle is OFF — the system only watches.');
  if (row) {
    const z = sysSize(row);
    plan.push('<b>' + esc(row.sn) + '</b> (tier ' + row.tier + '): ' + esc(row.note) + '. ' + (SYS_ST[row.st] || ''));
    if (row.v === 'TAKE') {
      plan.push('<b>Entry:</b> buy-stop at ' + inrS(row.bs) + ' (just above the pivot). Only valid tomorrow; cancel if it doesn’t trigger. Skip it if the stock opens more than 1.5% above the trigger (' + inrS(row.bs * 1.015) + ').');
    } else {
      plan.push('<b>Not yet (WAIT):</b> ' + row.fl.map(x => SYS_FLAG[x] || x).join(' ') + ' If tomorrow prints a bull bar closing in its upper half, the buy-stop goes 0.1% above that bar’s high; until then the levels below are for reference.');
    }
    plan.push('<b>Stop:</b> ' + inrS(row.sl) + ' (−' + row.rk.toFixed(1) + '%), below the logical level. Honour it, including on a gap down.');
    plan.push('<b>Size:</b> ' + z.pos + '% of capital' + (z.sh != null ? ' ≈ ' + z.sh.toLocaleString('en-IN') + ' shares' : '') + ' for ' + sysAcct().risk + '% risk, capped at ' + row.cap + '% by today’s regime.');
    plan.push('<b>Manage:</b> at +5% (' + inrS(row.bs * 1.05) + ') sell half and move the stop to cost. Trail the rest: exit after two closes below the 21 EMA (now ' + inrS(row.e21) + '). Sell more into strength if it gets 20–25% above the base or prints a key reversal (widest bar and highest volume since the breakout, closing near its low).');
  } else {
    const why = [];
    if (F('stage') !== 2) why.push('it is not in a Stage 2 uptrend (the system is long-only and buys leaders in uptrends)');
    if (F('rs') < 80) why.push('it is not a leader yet (RS rank ' + F('rs') + ', needs 80+)');
    if (!F('edges').length) why.push('it shows none of the volume/price edges');
    if (F('clim')) why.push('it is extended, so there is no tight logical stop');
    if (!why.length) why.push('no setup has formed: it is neither pulling back to a respected average, nor tight under a pivot, nor reclaiming a level');
    plan.push('<b>No trade tomorrow</b> — ' + joinAnd(why) + '.');
    const watch = [];
    if (F('stage') === 2 && F('ext') >= 2) watch.push('a pullback toward the 21 EMA (' + inrS(F('e21')) + ') on light volume, then a buy-stop above a bull bar');
    if (F('stage') === 2 && F('ext') < 2) watch.push('a tight 1–2 week pause with volume drying up, then a buy-stop above the pause’s high');
    if (F('stage') === 3 || F('stage') === 1) watch.push('a reclaim of the 50 SMA (' + inrS(F('s50')) + ') with a strong close');
    if (F('stage') === 4) watch.push('nothing on the long side until it rebuilds a base and turns the 200-day up' + (F('s200') ? ' (' + inrS(F('s200')) + ')' : ''));
    if (watch.length) plan.push('<b>What would change it:</b> ' + watch.join('; or ') + '.');
  }
  const chart = '<div id="sysChart" class="syschart" data-sym="' + esc(sym) + '"><div class="ld">Loading chart…</div></div>';
  return '<div class="sysread"><h3>' + esc(sym) + (TK[sym] ? ' <span class="sectag">· ' + esc(TK[sym].sub) + ' · ' + CAPN[TK[sym].cap] + '</span>' : '') + ' ' + chartBtn(sym) + '</h3>' + chart +
    '<div class="sysgrid"><div><h4>What the rules see today</h4><ul>' + see.map(x => '<li>' + x + '</li>').join('') + '</ul></div><div><h4>Plan for tomorrow</h4><ul>' + plan.map(x => '<li>' + x + '</li>').join('') + '</ul>' +
    '<p class="sectag">Theme and innovation (the T and I of TIGERS) can’t be read from prices — check them yourself. Rule-based read, not investment advice.</p></div></div></div>';
}

let SYS_LWC = null, SYS_CH = null;
function sysLoad(src, test) {
  return new Promise((ok, bad) => { if (test()) return ok(); const s = document.createElement('script'); s.src = src; s.onload = () => ok(); s.onerror = bad; document.head.appendChild(s) });
}
async function sysMount() {
  const el = document.getElementById('sysChart'); if (!el) return;
  const sym = el.dataset.sym;
  try {
    await sysLoad('system_charts.js?v=' + encodeURIComponent(SY.asOf), () => typeof SYSCHART !== 'undefined');
  } catch (e) { }
  const bars = typeof SYSCHART !== 'undefined' && SYSCHART[sym];
  if (!bars) {   // no stored bars (not on today's list): show the TradingCharts daily chart instead
    el.innerHTML = '<iframe title="' + esc(sym) + ' chart" src="https://tradingcharts.co/terminal?symbol=' + encodeURIComponent(sym) + '&interval=1D"></iframe>';
    return;
  }
  try {
    await sysLoad('https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js', () => typeof LightweightCharts !== 'undefined');
  } catch (e) { el.innerHTML = '<p class="empty">Chart library could not load.</p>'; return }
  if (!document.body.contains(el)) return;
  el.innerHTML = '';
  const dark = effTheme() === 'dark';
  const ch = LightweightCharts.createChart(el, { height: 380, layout: { background: { color: dark ? '#131722' : '#ffffff' }, textColor: dark ? '#d1d4dc' : '#333' }, grid: { vertLines: { color: dark ? '#1e222d' : '#f0f3fa' }, horzLines: { color: dark ? '#1e222d' : '#f0f3fa' } }, rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false } });
  const cs = ch.addCandlestickSeries({ upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
  cs.setData(bars.map(b => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
  const vs = ch.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' } });
  ch.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  vs.setData(bars.map(b => ({ time: b[0], value: b[5], color: b[4] >= b[1] ? 'rgba(38,166,154,.4)' : 'rgba(239,83,80,.4)' })));
  ch.addLineSeries({ color: '#f5a623', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: '21 EMA' }).setData(bars.map(b => ({ time: b[0], value: b[6] })));
  ch.addLineSeries({ color: '#2962ff', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: '50 SMA' }).setData(bars.filter(b => b[7] != null).map(b => ({ time: b[0], value: b[7] })));
  const row = SY.rows.find(r => r.s === sym);
  if (row) {
    cs.createPriceLine({ price: row.bs, color: '#26a69a', lineWidth: 1, lineStyle: 2, title: 'Buy above' });
    cs.createPriceLine({ price: row.sl, color: '#ef5350', lineWidth: 1, lineStyle: 2, title: 'Stop' });
    cs.createPriceLine({ price: Math.round(row.bs * 1.05 * 100) / 100, color: '#8e9cff', lineWidth: 1, lineStyle: 3, title: '+5% trim' });
  }
  ch.timeScale().fitContent();
  SYS_CH = ch;
}

function sysRulesHTML() {
  return '<section class="perf guide"><h2>The rules</h2>' +
    '<details class="rules" open><summary>Rule zero: no look-ahead</summary><p>Every evening the scan uses bars up to the last completed session only. The day’s plan is written before the next session exists, and yesterday’s list is scored afterwards using only the bars that came after it. Nothing on this page is fitted to what happened next.</p></details>' +
    '<details class="rules"><summary>1. Market regime (Nifty 50)</summary><ol><li>Cycle ON after a close above the 21 EMA; OFF after two closes below it, the second under the prior day’s low.</li><li>Days 1–3: test with half size. Days 4–6: expect a stress test, stops at breakeven. After 45 sessions: late cycle, stricter.</li><li>Base position size: 5% when OFF or just starting, 10% normal, 15% in an established cycle above a rising 200-day.</li><li>Cycle OFF: every setup becomes WAIT.</li></ol></details>' +
    '<details class="rules"><summary>2. Tradable and a leader (TIGERS)</summary><ol><li>130+ days of history, ₹5 crore average daily traded value, price ₹20+, average daily range 3%+, bar not frozen.</li><li><b>E</b> edges, at least one: highest volume in a year on an up day (HV1), rising average volume, tight on low volume, respects the 21 EMA, a 30%+ prior move, an early high-volume gap-up.</li><li><b>R</b> relative strength: 3-month return in the top 20% of tradable stocks.</li><li><b>G</b> growth: latest quarter’s sales or EPS up 25%+ year on year (adds to the score; unknown if there are no results).</li><li><b>S</b> setup: see below. <b>T</b>heme and <b>I</b>nnovation: check yourself.</li></ol></details>' +
    '<details class="rules"><summary>3. Setups</summary><ol><li><b>MA pullback</b> (A if two-legged, B if one): Stage 2, low within 1.5% of the 10 SMA / 21 EMA / 50 SMA it has respected, pulled back 2%+, last 3 days’ volume below average.</li><li><b>Consolidation pivot</b> (B): high made 5–60 sessions ago, pullback ≤30%, close within 3% under the last 10 days’ high, last 5 days ≤2.5 ADRs, higher low.</li><li><b>Base breakout-ready</b> (C): the same, with the pivot at the high of a 25+ session base.</li><li><b>Launch pad</b> (B): 10/21/50/65 averages within 3%, price at or above them and near the 200-day.</li><li><b>Gapper / HVC</b> (B): a 4%+ gap-up on 2× volume closing in its upper half in the last 5 sessions, one of the first two gaps, still above the gap-day low.</li><li><b>Support reclaim</b> (B): undercut the 50 SMA or the 20-day low in the last 3 days and closed back above it on an up bar.</li></ol></details>' +
    '<details class="rules"><summary>4. Trigger and Brooks filters</summary><ol><li>Buy-stop 0.1% above the pivot (usually today’s high). Skip if it opens more than 1.5% above.</li><li>Stop below the logical level; must be 5% or less (6% for stocks with ADR 5%+). No logical tight stop = no trade.</li><li>WAIT if today is not a bull bar closing in its upper half (wait for the second entry), after 4 of 5 strong down bars, in Barb Wire, or when the cycle is OFF.</li><li>Skipped: 7+ up closes in a row or 4+ ADRs above the 21 EMA (climactic, nothing to manage risk against).</li></ol></details>' +
    '<details class="rules"><summary>5. Size and exits</summary><ol><li>Position % = your risk per trade ÷ stop %, capped by the regime’s base size (+5% for grade A with 3+ edges), never above 20%.</li><li>At +5%: sell half, stop to cost. Rest: exit after two closes below the 21 EMA.</li><li>Sell more into strength 20–25% above the base or on a key reversal. Trim before results if the cushion is thin.</li></ol></details>' +
    '<details class="rules"><summary>Score and grade</summary><p>Setup tier (A 40, B 30, C 20) + 5 per edge (max 25) + up to 15 for RS above 80 + 10 for growth (−10 if growth is below 25%) + 10 for a good signal bar − 20 when the cycle is OFF. Grade A ≥75, B ≥60.</p></details>' +
    '<p>The odds behind each tier are a reading of the two books, not tested statistics; the forward check at the top is the honest test. Use the stop. Not investment advice.</p></section>';
}

function sysClick(e) {
  const f = e.target.closest('[data-sysf]'); if (f) { SYS.f = f.dataset.sysf; render(); return true }
  if (e.target.closest('[data-sysgo]')) { const v = (document.getElementById('sysQ').value || '').trim().toUpperCase(); if (v) { SYS.sym = v; SYS.q = v; render(); sysScroll() } return true }
  if (e.target.closest('a,button')) return false;
  const r = e.target.closest('[data-sysread]'); if (r) { SYS.sym = r.dataset.sysread; SYS.q = SYS.sym; render(); sysScroll(); return true }
  return false;
}
function sysScroll() { const el = document.getElementById('sysReader'); if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' }) }
function sysChange(e) {
  if (e.target.id === 'sysCap') { store.set('sys.cap', +e.target.value || 0); render(); return true }
  if (e.target.id === 'sysRisk') { store.set('sys.risk', Math.min(2, Math.max(0.1, +e.target.value || 0.5))); render(); return true }
  if (e.target.id === 'sysQ') { const v = e.target.value.trim().toUpperCase(); if (SY && SY.all[v]) { SYS.sym = v; SYS.q = v; render(); sysScroll() } return true }
  return false;
}

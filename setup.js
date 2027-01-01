/* Setup chart, used by index.html (Grid view) and past.html. Everything is worked out from daily prices:
   top     the stock against Nifty 50 with its 21-day average; Nifty itself; background = stage
   middle  candles (log scale), 10 / 20 / 50 EMA, tight days, earlier highs
   bottom  volume: highest in a year, pocket pivot, dried up
   Rules: stage = close against the 150-day average and whether that average is above where it was 20 days ago
          (above+rising 2, above+not rising 1, below+rising 3, below+falling 4; bright green = also 10 > 20 > 50 EMA)
          tight = the mean of the 2- and 3-day range sits in the lowest 7% of its own last 15 days
          pocket pivot = up day, above the 50 EMA, with more volume than any down day of the last 10 days
          dried up = under half of the 50-day average volume
   Data: data/bars/N.bin (N = place in data/past/symbols.json) to 2026-12-31, then data/past day files and month packs. */
(()=>{
const gz=async u=>{const r=await fetch(u);if(!r.ok)throw Error(u);return new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).json()};
const bust='?d='+new Date().toISOString().slice(0,13),js=u=>fetch(u+bust).then(r=>{if(!r.ok)throw Error(u);return r.json()});
let base=null,later=null;const mem=new Map();
const BASE='2026-12-31';
function meta(){return base=base||Promise.all([js('data/past/days.json'),js('data/past/symbols.json'),js('data/past/shares.json'),js('data/bars/packs.json').catch(()=>[])]).then(([days,syms,sh,packs])=>({days,pos:new Map(syms.map((s,i)=>[s,i])),splits:sh.splits||{},packs})).catch(e=>{base=null;throw e})}
/* all days after BASE: finished months come as one pack, the rest day by day */
function newer(M){return later=later||(async()=>{
  const D=M.days.filter(d=>d>BASE),P=M.packs,loose=D.filter(d=>!P.includes(d.slice(0,7)));
  const a=(await Promise.all(P.map(m=>gz('data/bars/'+m+'.bin')))).flatMap(p=>p.d.map((d,i)=>[d,p.f[i]]));
  const b=await Promise.all(loose.map(async d=>[d,await gz('data/past/'+d.slice(0,4)+'/'+d+'.bin')]));
  return a.concat(b).filter(x=>x[1].h).map(([d,f])=>{const at=new Map();let k=0;f.s.forEach((s,i)=>at.set(k+=s,i));return{d,f,at}}).sort((x,y)=>x.d<y.d?-1:1)})().catch(e=>{later=null;throw e})}
function unpack(j,days){const o={d:[],o:[],h:[],l:[],c:[],v:[]};let k=0,c=0;for(let i=0;i<j.i.length;i++){k+=j.i[i];c+=j.c[i];const op=c+j.o[i];o.d.push(days[k]);o.c.push(c/100);o.o.push(op/100);o.h.push((Math.max(op,c)+j.h[i])/100);o.l.push((Math.min(op,c)-j.l[i])/100);o.v.push(j.v[i])}return o}
function load(s){if(!mem.has(s)){if(mem.size>80)mem.delete(mem.keys().next().value);mem.set(s,(async()=>{
  const M=await meta(),p=M.pos.get(s);if(p==null)throw Error('none');
  const none=()=>({i:[],c:[],o:[],h:[],l:[],v:[]}),[a,n,L]=await Promise.all([gz('data/bars/'+p+'.bin').catch(none),gz('data/bars/nifty.bin'),newer(M)]);
  const D=unpack(a,M.days),N=unpack(n,M.days),nf=new Map(N.d.map((d,i)=>[d,N.c[i]])),K=M.splits[s]||[];
  for(const {d,f,at} of L){if(f.x)nf.set(d,f.x[3]);const i=at.get(p);if(i==null)continue;
    const c=f.p[i]+f.c[i],op=f.p[i]+f.o[i];D.d.push(d);D.c.push(c/100);D.o.push(op/100);D.h.push((Math.max(op,c)+f.h[i])/100);D.l.push((Math.min(op,c)-f.l[i])/100);D.v.push(f.n[i])}
  for(const [ex,k] of K)for(let i=0;i<D.d.length&&D.d[i]<ex;i++){D.o[i]/=k;D.h[i]/=k;D.l[i]/=k;D.c[i]/=k;D.v[i]*=k}
  let last=null;D.n=D.d.map(d=>last=nf.get(d)??last);const q=D.n.findIndex(x=>x!=null);if(q>0)for(const k in D)D[k]=D[k].slice(q);return D})().catch(e=>{mem.delete(s);throw e}))}return mem.get(s)}
function setupChart(D,W,H,N){
  const n=D.c.length,sma=(a,k)=>a.map((_,i)=>i<k-1?null:a.slice(i-k+1,i+1).reduce((x,y)=>x+y)/k),ema=(a,k)=>{let e=a[0];return a.map((v,i)=>e=i?e+(v-e)*2/(k+1):v)};
  const rs=D.c.map((c,i)=>c/D.n[i]),rm=sma(rs,21),e10=ema(D.c,10),e20=ema(D.c,20),e50=ema(D.c,50),s150=sma(D.c,150),v50=sma(D.v,50);
  const stage=D.c.map((c,i)=>{if(s150[i]==null||s150[i-20]==null)return 0;const up=s150[i]>s150[i-20];return c>s150[i]?(up?2:1):(up?3:4)}),strong=D.c.map((c,i)=>stage[i]===2&&e10[i]>e20[i]&&e20[i]>e50[i]);
  const rng=k=>D.c.map((c,i)=>i<k-1?null:(Math.max(...D.h.slice(i-k+1,i+1))-Math.min(...D.l.slice(i-k+1,i+1)))/c*100),r2=rng(2),r3=rng(3),w=r2.map((a,i)=>r3[i]==null?null:(a+r3[i])/2);
  const tight=w.map((a,i)=>{if(i<17)return false;const q=w.slice(i-14,i+1),lo=Math.min(...q),hi=Math.max(...q);return (a-lo)/(hi-lo)*100<7});
  const vol=D.v.map((v,i)=>{const up=i&&D.c[i]>D.c[i-1];if(i>=250&&v>=Math.max(...D.v.slice(i-250,i)))return'top';if(up&&i>10){let m=0;for(let j=i-10;j<i;j++)if(D.c[j]<D.c[j-1])m=Math.max(m,D.v[j]);if(v>m&&m>0&&D.c[i]>e50[i])return'pp'}if(v50[i]&&v<v50[i]*.5)return'dry';return up?'up':'dn'});
  const a=n-N,X=i=>8+(i-a+.5)*(W-74)/N,bw=Math.max(1.5,(W-74)/N*.66),h1=H*.25,y2=h1+6,h2=H*.56,y3=y2+h2+6,h3=H-y3-20;let o='';
  const C={up:'#3fb68b',dn:'#e2465a',g:'#67e07a',y:'#f0b45a',r:'#e5533d',mut:'#7f8c99'},line=(A,y,c,wd)=>'<polyline fill="none" stroke="'+c+'" stroke-width="'+wd+'" points="'+A.map((v,i)=>i<a||v==null?'':X(i).toFixed(1)+','+y(v).toFixed(1)).filter(Boolean).join(' ')+'"/>';
  const ext=(...L)=>{const q=L.flatMap(A=>A.slice(a).filter(v=>v!=null));return[Math.min(...q),Math.max(...q)]};
  // top: stage colours behind
  const bg={2:'#2c6b3a',3:'#7a5320',4:'#6b2330',1:'#3a4450',0:'#1c242d'};
  for(let i=a;i<n;){let j=i;while(j<n&&stage[j]===stage[i]&&strong[j]===strong[i])j++;const x0=X(i)-(W-74)/N/2;o+='<rect x="'+x0+'" y="0" width="'+((j-i)*(W-74)/N+.3)+'" height="'+h1+'" fill="'+bg[stage[i]]+'" opacity="'+(stage[i]===2&&!strong[i]?.6:1)+'"/>';i=j}
  let [l,h]=ext(rs,rm);const Y1=v=>h1-8-(v-l)/(h-l)*(h1*.5);let [nl,nh]=ext(D.n);const Yn=v=>10+(nh-v)/(nh-nl)*(h1*.42);
  for(let i=a+1;i<n;i++){if(rm[i-1]==null)continue;o+='<polygon points="'+[[X(i-1),Y1(rs[i-1])],[X(i),Y1(rs[i])],[X(i),Y1(rm[i])],[X(i-1),Y1(rm[i-1])]].map(p=>p[0].toFixed(1)+','+p[1].toFixed(1)).join(' ')+'" fill="'+(rs[i]>=rm[i]?'#5fe07a':'#ff6b5a')+'" opacity=".45"/>'}
  o+=line(rm,Y1,'#f2d16b',1.3)+line(rs,Y1,rs[n-1]>=rm[n-1]?'#8cf5a0':'#ff8a7a',1.5)+line(D.n,Yn,'#ff9a3c',1.6);
  // middle: candles on a log scale
  [l,h]=ext(D.l,D.h);l=Math.log(l*.975);h=Math.log(h*1.03);const Y=v=>y2+(h-Math.log(v))/(h-l)*h2;
  for(let k=0;k<5;k++){const v=Math.exp(l+(h-l)*(k+.5)/5);o+='<line x1="8" x2="'+(W-66)+'" y1="'+Y(v)+'" y2="'+Y(v)+'" stroke="#ffffff" opacity=".06"/><text x="'+(W-60)+'" y="'+(Y(v)+4)+'" fill="'+C.mut+'" font-size="12">'+(v<100?v.toFixed(1):Math.round(v).toLocaleString('en-IN'))+'</text>'}
  // earlier highs that stood for 15 days or more
  const lab=[];
  for(let i=Math.max(a,20);i<n-15;i++){if(D.h[i]<Math.max(...D.h.slice(i-20,i+16)))continue;let j=i+1;while(j<n&&D.c[j]<=D.h[i])j++;const dp=(1-Math.min(...D.l.slice(i,Math.min(j,n)))/D.h[i])*100;const e=Math.min(j,n-1);o+='<line x1="'+X(i)+'" x2="'+X(e)+'" y1="'+Y(D.h[i])+'" y2="'+Y(D.h[i])+'" stroke="#dfe6ee" stroke-dasharray="2 3" opacity=".75"/>';const xm=(X(i)+X(e))/2;if(X(e)-X(i)>60&&!lab.some(q=>Math.abs(q[0]-xm)<130&&Math.abs(q[1]-Y(D.h[i]))<14)&&lab.push([xm,Y(D.h[i])]))o+='<text x="'+(X(i)+X(e))/2+'" y="'+(Y(D.h[i])-5)+'" fill="#dfe6ee" font-size="11.5" text-anchor="middle">₹'+Math.round(D.h[i]).toLocaleString('en-IN')+' · '+(e-i)+' days · '+Math.round(dp)+'%</text>'}
  for(let i=a;i<n;i++){const c=D.c[i]>=D.o[i]?C.up:C.dn,x=X(i);o+='<line x1="'+x+'" x2="'+x+'" y1="'+Y(D.h[i])+'" y2="'+Y(D.l[i])+'" stroke="'+c+'"/><rect x="'+(x-bw/2)+'" y="'+Y(Math.max(D.o[i],D.c[i]))+'" width="'+bw+'" height="'+Math.max(1,Math.abs(Y(D.o[i])-Y(D.c[i])))+'" fill="'+c+'"/>';
    if(tight[i]){const y=Y(D.l[i])+9;o+='<path d="M'+x+' '+(y-3.6)+'l3.6 3.6l-3.6 3.6l-3.6 -3.6z" fill="#fff"/>'}}
  o+=line(e50,Y,C.r,1.7)+line(e20,Y,C.y,1.7)+line(e10,Y,C.g,1.7);
  // volume
  const vm=Math.max(...D.v.slice(a)),Yv=v=>y3+h3-v/vm*h3*.92,vc={top:'#f5b942',pp:'#6dff7f',dry:'#8b96a3',up:'#2f7f63',dn:'#a23545'};
  for(let i=a;i<n;i++)o+='<rect x="'+(X(i)-bw/2)+'" y="'+Yv(D.v[i])+'" width="'+bw+'" height="'+(y3+h3-Yv(D.v[i]))+'" fill="'+vc[vol[i]]+'"/>';
  o+=line(v50,Yv,'#b48cff',1.2);
  let pm='';for(let i=a;i<n;i++){const m=D.d[i].slice(0,7);if(m!==pm&&i>a+3){o+='<text x="'+X(i)+'" y="'+(H-5)+'" fill="'+C.mut+'" font-size="12">'+new Date(D.d[i]+'T00:00').toLocaleDateString('en-IN',{month:'short',year:m.endsWith('-01')?'2-digit':undefined})+'</text>'}pm=m}
  const i=n-1;return{X,a,n,pad:(W-74)/N,svg:'<svg viewBox="0 0 '+W+' '+H+'" width="100%" role="img" aria-label="Setup chart" style="display:block;background:#0e1318;border-radius:10px;font-family:IBM Plex Sans,system-ui,sans-serif">'+o+'</svg>',now:{stage:stage[i],strong:strong[i],rs:rm[i]==null?null:rs[i]>=rm[i],tight:tight[i],vol:vol[i],e10:D.c[i]>e10[i],e20:D.c[i]>e20[i],e50:D.c[i]>e50[i]}};
}
const ST={0:'Too new for a stage',1:'Stage 1',2:'Stage 2',3:'Stage 3',4:'Stage 4'},VT={top:'highest volume in a year',pp:'pocket pivot',dry:'volume dried up'};
/* draw the chart of stock s in el, ending on day `upto` (or the newest day) */
async function draw(el,s,upto){
  const run=el._run=(el._run||0)+1;if(!el.firstChild)el.innerHTML='<p style="padding:14px;margin:0;font-size:14px;opacity:.75">Loading chart…</p>';
  let D;try{D=await load(s)}catch(e){if(run===el._run)el.innerHTML='<p style="padding:14px;margin:0;font-size:14px">No saved prices for this chart.</p>';return}
  if(run!==el._run)return;let m=D.d.length;if(upto)while(m>0&&D.d[m-1]>upto)m--;
  if(m<25){el.innerHTML='<p style="padding:14px;margin:0;font-size:14px">Under 25 days of prices'+(upto?' by that date':'')+', too few for a chart.</p>';return}
  const T={};for(const k in D)T[k]=D[k].slice(Math.max(0,m-560),m);const w=el.clientWidth||700,wide=w>820,W=wide?1100:720,H=wide?600:520,N=Math.min(T.c.length,wide?170:110);
  const r=setupChart(T,W,H,N),z=r.now,e=m-1,f=v=>v.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const info=i=>new Date(T.d[i]+'T00:00:00').toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric'})+' &nbsp; O '+f(T.o[i])+' &nbsp; H '+f(T.h[i])+' &nbsp; L '+f(T.l[i])+' &nbsp; C '+f(T.c[i])+(i?' &nbsp; <b style="color:'+(T.c[i]>=T.c[i-1]?'#5fd49a':'#f28b82')+'">'+(T.c[i]>=T.c[i-1]?'+':'−')+Math.abs((T.c[i]/T.c[i-1]-1)*100).toFixed(2)+'%</b>':'');
  const ema=[['10',z.e10],['20',z.e20],['50',z.e50]],on=ema.filter(x=>x[1]).map(x=>x[0]);
  el.innerHTML='<div style="background:#0e1318;color:#e8edf2;border-radius:10px;padding:6px 0 4px;position:relative"><div class="sci" style="font-size:12.5px;padding:2px 12px 6px;min-height:20px;color:#c3ccd6">'+info(T.c.length-1)+'</div>'+r.svg+'<div style="font-size:12.5px;padding:6px 12px 4px;color:#c3ccd6">'+[ST[z.stage],z.rs==null?'':z.rs?'beating Nifty':'weaker than Nifty',on.length?'above '+on.join(', ')+' EMA':'below 10, 20, 50 EMA',z.tight?'tight':'',VT[z.vol]||''].filter(Boolean).join(' · ')+'</div></div>';
  const g=el.querySelector('svg'),b=el.querySelector('.sci');g.onmousemove=ev=>{const R=g.getBoundingClientRect(),x=(ev.clientX-R.left)/R.width*W,i=Math.round((x-8)/r.pad-.5)+r.a;if(i>=r.a&&i<r.n)b.innerHTML=info(i)};g.onmouseleave=()=>b.innerHTML=info(T.c.length-1);
}
const legend='<details class="sclg" style="font-size:13.5px;line-height:1.75"><summary style="cursor:pointer">How to read these charts</summary><b>Top:</b> orange line = Nifty 50. Green or red line = the stock against Nifty; above its yellow 21-day average it is beating the market. Background: green = stage 2 (rising), orange = stage 3 (topping), red = stage 4 (falling), grey = stage 1 (basing). Bright green also has 10 above 20 above 50 EMA.<br><b>Middle:</b> green, yellow and red lines = 10, 20 and 50 EMA. White ◆ = a very tight day. Dotted line = an earlier high, with how long it held and how deep the dip was.<br><b>Volume:</b> gold = highest in a year, bright green = pocket pivot (buyers stronger than any selling day of the last 10), grey = dried up, purple line = 50-day average. These are simple rules of this site, not exact copies of any paid tool.</details>';
window.SetupChart={draw,legend};
})();

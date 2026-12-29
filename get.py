import json,time,pandas as pd,yfinance as yf
S=json.load(open('symbols.json'));sp={};V=[];miss=[]
def grab(L):
    x=yf.download([s+'.NS' for s in L],start='2015-01-01',auto_adjust=False,actions=True,group_by='ticker',progress=False,threads=8)
    bad=[]
    for s in L:
        try:d=x[s+'.NS'].dropna(subset=['Close'])
        except KeyError:bad.append(s);continue
        if not len(d):bad.append(s);continue
        k=d['Stock Splits'];k=k[k>0]
        sp[s]=[[str(t.date()),float(v)] for t,v in k.items()]
        V.append(pd.DataFrame({'date':pd.DatetimeIndex(d.index).tz_localize(None).normalize(),'sym':s,'c':d.Close.astype('float32').values,'v':d.Volume.fillna(0).astype('int64').values}))
    return bad
for i in range(0,len(S),60):
    miss+=grab(S[i:i+60]);print(i,len(sp),len(miss),flush=True);time.sleep(2)
for r in range(2):
    m,miss=miss,[]
    for i in range(0,len(m),20):miss+=grab(m[i:i+20]);time.sleep(4)
json.dump({'splits':sp,'missing':miss},open('splits.json','w'))
pd.concat(V).to_parquet('yahoo.parquet',index=False,compression='zstd');print('done',len(sp),'missing',len(miss),miss[:40])

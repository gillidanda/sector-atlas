"""Feature definitions — identical to those measured on the 1,212 annotated charts."""
import numpy as np, pandas as pd

def feats(df, i):
    o, h, l, c = (df[k].values for k in 'ohlc')
    n = len(df)
    F = {}
    pc = c[i-1]
    F['ret'] = c[i]/pc - 1
    F['gap'] = o[i]/pc - 1
    F['gap_low'] = l[i]/h[i-1] - 1          # true gap (low above prior high)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1]); tr = np.r_[h[0]-l[0], tr]
    adr = (h - l) / c
    F['adr20'] = adr[max(0, i-20):i].mean()
    F['range_x'] = (h[i]-l[i])/c[i] / (F['adr20']+1e-9)
    F['clv'] = (c[i]-l[i])/(h[i]-l[i]+1e-9)
    F['ret_atr'] = (c[i]-pc)/ (tr[max(0,i-20):i].mean()+1e-9)
    for N in (5, 10, 20, 50):
        s = max(0, i-N)
        F[f'bo{N}'] = c[i]/h[s:i].max() - 1   # close vs prior N-day high
    # prior trend / move
    for N in (20, 60, 120):
        s = max(0, i-N)
        seg_l = l[s:i]; seg_h = h[s:i]
        j = s + np.argmin(seg_l)
        F[f'run{N}'] = h[j:i].max()/l[j] - 1 if j < i else 0  # max low->later-high gain
        F[f'chg{N}'] = c[i-1]/c[s] - 1
    # consolidation: bars since the high of last 60 bars (before i)
    s = max(0, i-60)
    jh = s + int(np.argmax(h[s:i]))
    F['bars_since_hi'] = i - jh
    F['pullback'] = 1 - l[jh:i].min()/h[jh] if jh < i else 0
    # tightness: range of last k bars relative to ADR
    for k in (3, 5, 10):
        s = max(0, i-k)
        F[f'tight{k}'] = (h[s:i].max()/l[s:i].min()-1) / (F['adr20']+1e-9)
    # narrow range days before: ranges of last 3 bars vs adr
    F['nr_prev'] = ((h[i-1]-l[i-1])/c[i-1]) / (F['adr20']+1e-9)
    F['prev_ret'] = c[i-1]/c[i-2]-1 if i >= 2 else 0
    F['prev2_up'] = int(i >= 3 and c[i-1] > c[i-2] > c[i-3])
    # MAs from extracted closes
    def sma(N, j):
        return c[max(0, j-N+1):j+1].mean() if j-N+1 >= 0 else np.nan
    for N in (10, 20, 50):
        F[f'dist_ma{N}'] = c[i-1]/sma(N, i-1) - 1 if i-1 >= N-1 else np.nan
        F[f'ma{N}_slope'] = (sma(N, i-1)/sma(N, i-6) - 1) if i-6 >= N-1 else np.nan
    F['ma_stack'] = int(i-1 >= 49 and sma(10,i-1) > sma(20,i-1) > sma(50,i-1))
    # low-volatility contraction: adr last 5 vs adr 20-60 ago
    F['vcp'] = adr[max(0,i-5):i].mean() / (adr[max(0,i-60):max(1,i-20)].mean()+1e-9)
    # position in 120-bar range
    s = max(0, i-120)
    F['pos120'] = (c[i-1]-l[s:i].min())/(h[s:i].max()-l[s:i].min()+1e-9)
    F['dd_from_hi120'] = c[i-1]/h[s:i].max()-1
    F['hist'] = i
    # outcome
    for N in (3, 5, 10, 20):
        e = min(n, i+1+N)
        F[f'fwd_max{N}'] = h[i+1:e].max()/c[i]-1 if i+1 < e else np.nan
        F[f'fwd_min{N}'] = l[i+1:e].min()/c[i]-1 if i+1 < e else np.nan
    F['fwd_bars'] = n-1-i
    F['fwd_maxall'] = h[i+1:].max()/c[i]-1 if i+1 < n else np.nan
    return F


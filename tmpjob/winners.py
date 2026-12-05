import pandas as pd
m = pd.read_csv("https://images.dhan.co/api-data/api-scrip-master.csv", dtype=str, low_memory=False)
ix = m[m.SEM_INSTRUMENT_NAME == "INDEX"]
print("COLS", list(m.columns))
for _, r in ix.iterrows():
    print("IDX|%s|%s|%s|%s|%s" % (r.SEM_EXM_EXCH_ID, r.SEM_SEGMENT, r.SEM_SMST_SECURITY_ID, r.SEM_TRADING_SYMBOL, r.SEM_CUSTOM_SYMBOL))

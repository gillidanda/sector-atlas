import sys, time
sys.path.insert(0, "tmpjob")
import update_indices as u
t = time.time()
x = u.nse_extra(None)
print("TOOK", round(time.time() - t), "s")
for k, v in x.items():
    print("EXTRA", k, len(v), v.index[0].date(), v.index[-1].date(), v["c"].iloc[-1])

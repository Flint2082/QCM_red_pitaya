import numpy as np
from common import *
z = np.load(D + "/cont.npz")
t, T, r, rate, pt = z["t"], z["T"], z["r"], z["rate"], z["pt"]
P = [q for q in points() if q["id"] >= 105]
tp = np.array([(q["time"] - run(1000)["t0"]) / 60 for q in P]) if False else None
d0 = np.load(D + "/run.npz")["timestamp_s"][0]
tp = np.array([(q["time"] - d0) / 60 for q in P])
offs = [-1, 0, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12, 15]
print("step   " + " ".join(f"{o:6g}" for o in offs))
steps = []
for k in range(1, len(P)):
    s = (t > tp[k - 1]) & (t <= tp[k])
    i0 = np.where(s & (np.abs(rate) > 0.5))[0][0]
    ts = t[i0]
    # settled: last time |T - T_point| > 0.1
    Tend = np.mean(T[(t > tp[k] - 1) & (t <= tp[k])])
    far = np.where(s & (np.abs(T - Tend) > 0.1))[0]
    tsettle = t[far[-1]] - ts
    vals = []
    for o in offs:
        m = np.abs(t - (ts + o)) < 0.1
        vals.append(np.mean(r[m]) if (ts + o) <= tp[k] + 0.05 else np.nan)
    print(f"{P[k-1]['temperature']:4.0f}->{P[k]['temperature']:4.0f} " + " ".join(f"{v:+6.2f}" for v in vals) + f"  | settle(0.1C) {tsettle:5.1f} min, point at {tp[k]-ts:5.1f} min, peak rate {rate[s][np.argmax(np.abs(rate[s]))]:+5.1f}")
    steps.append((ts, tp[k]))
print()
print("T at the same offsets")
for k in range(1, len(P)):
    s = (t > tp[k - 1]) & (t <= tp[k])
    i0 = np.where(s & (np.abs(rate) > 0.5))[0][0]
    ts = t[i0]
    vals = [np.mean(T[np.abs(t - (ts + o)) < 0.1]) for o in offs]
    print(f"{P[k-1]['temperature']:4.0f}->{P[k]['temperature']:4.0f} " + " ".join(f"{v:6.2f}" for v in vals))

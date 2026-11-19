import numpy as np
from common import *
p = profile()
d = run(10)
t = d["tmin"]
T, r = resid(p, d["fMc"], d["fTc"])
# smoothed rate over 30 s (central difference of a 30-s mean)
def smooth(x, n):
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), k, mode="valid")
Ts = smooth(T, 15)
rate = np.gradient(Ts, t)            # degC/min
np.savez(D + "/cont.npz", t=t, T=T, r=r, rate=rate, pt=d["pt100_c"], fMc=d["fMc"], fTc=d["fTc"],
         die=d["zynq_die_c"], ampT=d["amp_temp"], ampM=d["amp_mass"], comp_logged=d["comp_mass_freq_hz"],
         Tlog=d["temperature_c"])
print("max |rate|", np.nanmax(np.abs(rate)))
# segment into plateaus: |rate| < 0.05 degC/min for > 3 min
P = [q for q in points() if q["id"] >= 105]
tp = [(q["time"] - d["t0"]) / 60 for q in P]
# moves: between point k-1 and point k
prev_end = 0
for k, q in enumerate(P):
    s = (t > prev_end) & (t <= tp[k])
    tt, TT, rr, ra = t[s], T[s], r[s], rate[s]
    mv = np.abs(ra) > 0.05
    if mv.any():
        i_end = np.where(mv)[0][-1]
        i_beg = np.where(mv)[0][0]
    else:
        i_end = i_beg = 0
    plate = slice(i_end + 1, None)
    tpl = tt[plate]
    rp = rr[plate]
    # fit linear and exponential trend on plateau
    if len(tpl) > 30:
        a = np.polyfit(tpl - tpl[0], rp, 1)
        first2 = np.mean(rp[: 120]); last2 = np.mean(rp[-120:])
    else:
        a = [np.nan, np.nan]; first2 = last2 = np.nan
    print(f"pt {q['id']} -> {q['temperature']:5.1f}: move {tt[i_beg]:6.1f}-{tt[i_end]:6.1f} min peak rate {ra[np.argmax(np.abs(ra))]:+5.2f} C/min, r during move {np.min(rr[i_beg:i_end+1]) if i_end>i_beg else np.nan:+6.2f}..{np.max(rr[i_beg:i_end+1]) if i_end>i_beg else np.nan:+6.2f}; plateau {len(tpl)/60:5.1f} min: first2 {first2:+6.2f} last2 {last2:+6.2f} slope {a[0]*60 if len(tpl)>30 else np.nan:+6.2f} Hz/h")
    prev_end = tp[k]
s = t > tp[-1]
print("after last point:", t[s][0], t[s][-1], "T", T[s][0], T[s][-1], "r", r[s][:60].mean(), r[s][-60:].mean())

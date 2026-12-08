import numpy as np
from common import *
z = np.load(D + "/cont.npz")
t, T, r, rate = z["t"], z["T"], z["r"], z["rate"]
d0 = np.load(D + "/run.npz")["timestamp_s"][0]
P = [q for q in points() if q["id"] >= 105]
tp = np.array([(q["time"] - d0) / 60 for q in P])
legH = (t > tp[1]) & (t <= tp[6])      # 15 -> 65
legC = (t > tp[6]) & (t <= tp[11])     # 65 -> 20
ok = legH | legC
u = (T - 40) / 25
def design(mask_rate=True, lagged=None):
    cols = []
    for leg in (legH, legC):
        for k in range(4):
            cols.append(np.where(leg, u ** k, 0))
    if mask_rate:
        cols.append(rate if lagged is None else lagged)
    return np.array(cols).T
for name, use in [("branches only", False), ("branches + rate", True)]:
    X = design(use)[ok]
    c, *_ = np.linalg.lstsq(X, r[ok], rcond=None)
    e = r[ok] - X @ c
    print(f"{name}: rms {np.sqrt(np.mean(e**2)):.3f} Hz, max |e| {np.max(np.abs(e)):.2f}" + (f", rate coeff {c[-1]:+.3f} Hz per degC/min" if use else ""))
    if use: cR = c
# rate coefficient times dfM/dT? test r ~ b * pM'(T) * rate
p = profile()
dpM = np.polyval(np.polyder(cub(p, "fM")), T)
X = np.column_stack([design(False), dpM * rate])[ok]
c, *_ = np.linalg.lstsq(X, r[ok], rcond=None)
e = r[ok] - X @ c
print(f"branches + pM'(T)*rate: rms {np.sqrt(np.mean(e**2)):.3f}, coeff {c[-1]*60:+.2f} s (an fT lag of this many seconds)")
# plateau-only rms of the branches model (rate ~ 0)
X = design(True)
e_all = r - X @ cR
moving = np.abs(rate) > 0.3
print("rms with rate model: moving", np.sqrt(np.mean(e_all[ok & moving]**2)), "still", np.sqrt(np.mean(e_all[ok & ~moving]**2)))
print("branch gap H-C at T (Hz):")
for TT in [20, 25, 30, 35, 40, 45, 50, 55, 60, 65]:
    uu = (TT - 40) / 25
    h = sum(cR[k] * uu ** k for k in range(4)); cc = sum(cR[4 + k] * uu ** k for k in range(4))
    print(f"  {TT}: H {h:+6.2f} C {cc:+6.2f} gap {h-cc:+6.2f}")
print("fraction of time |rate|>0.3 in legs", np.mean(moving[ok]))
# typical rate during moves
print("median |rate| when moving", np.median(np.abs(rate[ok & moving])), "95%", np.percentile(np.abs(rate[ok & moving]), 95))

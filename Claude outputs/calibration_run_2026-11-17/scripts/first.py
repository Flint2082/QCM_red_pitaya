import numpy as np
from common import *
p = profile()
P = [q for q in points() if q["id"] >= 105]
T = np.array([q["temperature"] for q in P]); fM = np.array([q["fMc"] for q in P]); fT = np.array([q["fTc"] for q in P])
cM = np.polyfit(T, fM, 3); cT = np.polyfit(T, fT, 3)
print("refit fM", cM[::-1]); print("prof  fM", cub(p, "fM")[::-1])
print("refit fT", cT[::-1]); print("prof  fT", cub(p, "fT")[::-1])
Tx, r = resid(p, fM, fT)
order = [q["id"] for q in P]
dirs = ["start", "C", "H", "H", "H", "H", "H", "C", "C", "C", "C", "C", "H"]
for q, t, tx, rr, dd in zip(P, T, Tx, r, dirs):
    print(f"{q['id']} {dd:5s} PT100 {t:7.3f} crystal {tx:7.3f} (dT {tx-t:+.3f})  fM-fit(PT100) {q['fMc']-np.polyval(cM,t):+6.2f}  fT-fit {q['fTc']-np.polyval(cT,t):+7.2f}  comp resid {rr:+6.2f}")
print("fM rms vs PT100 cubic", np.sqrt(np.mean((fM - np.polyval(cM, T))**2)))
# LOO of comp residual
loo = []
for i in range(len(P)):
    k = np.arange(len(P)) != i
    pp = dict(p)
    a = np.polyfit(T[k], fM[k], 3); b = np.polyfit(T[k], fT[k], 3)
    for j, key in enumerate(["fM_3", "fM_2", "fM_1", "fM_0"]): pp[key] = a[j]
    for j, key in enumerate(["fT_3", "fT_2", "fT_1", "fT_0"]): pp[key] = b[j]
    loo.append(resid(pp, fM[i:i+1], fT[i:i+1])[1][0])
print("LOO comp resid", np.round(loo, 2), "rms", np.sqrt(np.mean(np.square(loo))))
print("comp resid rms", np.sqrt(np.mean(r**2)))

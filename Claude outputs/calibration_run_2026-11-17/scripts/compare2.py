"""Add SC_1 upper B-mode (13 Nov 173452) to the comparison, and a thermometer-free
point metric (fM against a cubic in the PT100) for all four runs."""
import json, os
import numpy as np
from common import *

# reuse the function definitions of compare.py without re-running it
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "compare.py"), encoding="utf-8").read()
exec(src.split("out = {}")[0])

C = np.load(os.path.join(D, "compare.npy"), allow_pickle=True).item()

# --- SC_1 upper mode, 13 Nov 17:34 ---
z = np.load(os.path.join(D, "run_1113_upper.npz"))
good = np.isfinite(z["freq_mass_hz"]) & np.isfinite(z["freq_temp_hz"])
ts, fM, fT, die, pt = thin(z["timestamp_s"][good], z["freq_mass_hz"][good], z["freq_temp_hz"][good],
                           z["zynq_die_c"][good], z["pt100_c"][good])
fMc, fTc = corr(ts, fM, fT, die)
P13u = pts_from(os.path.join(OLD, "bmode", "points_hb.json"), range(48, 61))
# these points carry no board_c: correct them with the same lagged die as the log
lagdie = lagged(ts, die)
for q in P13u:
    b = np.interp(q["time"], ts, lagdie)
    s = 1 + TEMPCO * (b - REF_C) * 1e-6
    q["fMc"], q["fTc"], q["board_c"] = q["fM"] / s, q["fT"] / s, b
print("13u points:", [(q["id"], round(q["temperature"], 1)) for q in P13u])
C["13u"] = analyse("13 Nov SC_1 upper mode", ts, fMc, fTc, prof_from(P13u), P13u, 1, 6, 11, 1.0)
np.save(os.path.join(D, "compare.npy"), C, allow_pickle=True)

# --- point metric, the same for all four runs ---
sets = {
    "13 Nov SC_1 lower": (os.path.join(OLD, "lowcal", "points.json"), range(62, 75), [64, 65, 66, 67], [70, 71, 72]),
    "13 Nov SC_1 upper": (None, None, [50, 51, 52, 53], [56, 57, 58]),
    "16 Nov SC_2 upper": (os.path.join(OLD, "drift", "points.json"), range(79, 89), [80, 81, 82, 83], [86, 87, 88]),
    "17 Nov SC_2 upper": (os.path.join(D, "points.json"), range(105, 118), [107, 108, 109, 110], [113, 114, 115]),
}
res = {}
for name, (path, ids, hid, cid) in sets.items():
    P = P13u if path is None else pts_from(path, ids)
    T = np.array([q["temperature"] for q in P])
    fm = np.array([q["fMc"] for q in P]); ft = np.array([q["fTc"] for q in P])
    rpt = fm - np.polyval(np.polyfit(T, fm, 3), T)          # fM vs PT100 only
    rcx = resid(prof_from(P), fm, ft)[1]                     # via the B-mode thermometer
    idx = {q["id"]: i for i, q in enumerate(P)}
    h = [idx[i] for i in hid]; c = [idx[i] for i in cid]
    gp = rpt[h].mean() - rpt[c].mean(); gc = rcx[h].mean() - rcx[c].mean()
    res[name] = dict(pt100=gp, crystal=gc, rms_pt=np.sqrt(np.mean(rpt ** 2)), rms_cx=np.sqrt(np.mean(rcx ** 2)), n=len(P))
    print(f"{name}: heating(25-55) minus cooling(30-50) points: fM vs PT100 {gp:+.1f} Hz, via B-mode thermometer {gc:+.1f} Hz; "
          f"point rms {np.sqrt(np.mean(rpt**2)):.2f} / {np.sqrt(np.mean(rcx**2)):.2f} Hz ({len(P)} pts)")
np.save(os.path.join(D, "pointmetric.npy"), res, allow_pickle=True)
for k in ("13", "13u", "16", "17"):
    Q = C[k]
    lg = Q["legH"] | Q["legC"]
    print(k, "gaps 30/40/50", {kk: round(v, 1) for kk, v in Q["gaps"].items()}, "rate", round(Q["c"][8], 3),
          "max rate", round(float(np.nanmax(np.abs(Q["rate"][lg]))), 1))

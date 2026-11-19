"""Plateaus (clock-corrected) of 17 Nov m1, this morning's two runs and the 13:46 calibration; fM against fT."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from look import raw, COLS, ROOT, HERE
import cal_summary as cs
COLS2 = COLS + ["tec_output_pct"]
runs = {"17Nov m1": os.path.join(ROOT, "2026-11-17_1514_m1_upper", "run.csv.gz"),
        "09:11": os.path.join(HERE, "dl", "qcm_run_2026-11-18_091149.csv.gz"),
        "11:32": os.path.join(HERE, "dl", "qcm_run_2026-11-18_113244.csv.gz"),
        "13:46 cal": os.path.join(ROOT, "2026-11-18_1346_m2_upper", "run.csv.gz")}
P = {}
for k, p in runs.items():
    a, ev = raw(p, COLS2)
    t = a["timestamp_s"]; ok = np.isfinite(t) & np.isfinite(a["freq_mass_hz"]) & np.isfinite(a["freq_temp_hz"])
    a = {c: v[ok] for c, v in a.items()}; t = a["timestamp_s"]
    board = cs.clock(t, a["zynq_die_c"], 0.25, 480.0)
    cc = cs.ClockCorrection(0.25, 480.0)
    sc = 1 + np.array([cc.ppm_at(b) if np.isfinite(b) else 0.0 for b in board]) * 1e-6
    fM, fT, T = a["freq_mass_hz"] / sc, a["freq_temp_hz"] / sc, a["pt100_c"]
    rows = []
    for sp in range(15, 66, 5):
        m = abs(T - sp) < 0.05
        idx = np.where(m)[0]
        if len(idx) < 2400: continue
        for sg in np.split(idx, np.where(np.diff(t[idx]) > 60)[0] + 1):
            if t[sg[-1]] - t[sg[0]] < 240: continue
            e = sg[t[sg] > t[sg[-1]] - 120]
            prev = T[max(sg[0] - 6000, 0)]   # where it came from (10 min earlier)
            rows.append((t[e].mean(), sp, fM[e].mean(), fT[e].mean(), np.nanmean(a["tec_output_pct"][e]), np.nanmean(a["amp_mass"][e]), "h" if prev < sp - 1 else ("c" if prev > sp + 1 else "?")))
    rows.sort()
    P[k] = np.array([r[:6] for r in rows]); dirs = [r[6] for r in rows]
    print(f"{k}: {len(rows)} plateaus")
    for r in rows:
        print(f"   {(r[0]-rows[0][0])/60:5.0f} min {r[1]:3d}C {r[6]}  fM {r[2]:11.2f}  fT {r[3]:10.1f}  drive {r[4]:5.1f} %  ampM {r[5]:4.0f}")
    P[k + "_d"] = dirs

# fT against PT100 slope and fM(fT) relation, reference = the 13:46 calibration
ref = P["13:46 cal"]
pT = np.polyfit(ref[:, 3] - 6.5636e6, ref[:, 2], 3)     # fM as a cubic of fT
pTT = np.polyfit(ref[:, 1], ref[:, 3], 3)               # fT(PT100)
print("\nresidual of fM against the 13:46 fM(fT) cubic, and fT minus the 13:46 fT(PT100)")
for k in runs:
    A = P[k]
    r = A[:, 2] - np.polyval(pT, A[:, 3] - 6.5636e6)
    rt = A[:, 3] - np.polyval(pTT, A[:, 1])
    print(f"{k:10s}", "  ".join(f"{int(s)}{d}:{x:+6.2f}/{y:+5.0f}" for s, d, x, y in zip(A[:, 1], P[k + '_d'], r, rt)))

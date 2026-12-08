"""Same branch + rate analysis on 13 Nov (old crystal), 16 Nov and 17 Nov (new crystal)."""
import csv, json, os
import numpy as np
from common import *

def lagged(ts, die, lag=480.0):
    out = np.empty_like(die); b = np.nan; last = None
    for i, (t, x) in enumerate(zip(ts, die)):
        if np.isfinite(x):
            if not np.isfinite(b): b = x
            else: b += (t - last) / (t - last + lag) * (x - b)
            last = t
        out[i] = b
    return out

def corr(ts, fM, fT, die):
    s = 1 + TEMPCO * (lagged(ts, die) - REF_C) * 1e-6
    return fM / s, fT / s

def smooth(x, n):
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), k, mode="valid")

def thin(ts, *cols, sec=1.0):
    # mean over bins of `sec`
    b = np.floor((ts - ts[0]) / sec).astype(int)
    n = b.max() + 1
    cnt = np.bincount(b, minlength=n)
    out = [np.bincount(b, weights=ts, minlength=n) / np.maximum(cnt, 1)]
    for c in cols:
        cc = np.where(np.isfinite(c), c, 0)
        out.append(np.bincount(b, weights=cc, minlength=n) / np.maximum(np.bincount(b, weights=np.isfinite(c).astype(float), minlength=n), 1))
    keep = cnt > 0
    return [o[keep] for o in out]

def pts_from(path, ids):
    P = json.load(open(path, encoding="utf-8-sig"))["points"]
    P = [q for q in P if q["id"] in ids]
    for q in P:
        s = 1 + TEMPCO * (q["board_c"] - REF_C) * 1e-6 if q.get("board_c") else 1
        q["fMc"], q["fTc"] = q["fM"] / s, q["fT"] / s
    return sorted(P, key=lambda q: q["time"])

def prof_from(P):
    T = np.array([q["temperature"] for q in P])
    a = np.polyfit(T, [q["fMc"] for q in P], 3); b = np.polyfit(T, [q["fTc"] for q in P], 3)
    p = {}
    for j, k in enumerate("3210"):
        p["fM_" + k] = a[j]; p["fT_" + k] = b[j]
    return p

def analyse(name, ts, fMc, fTc, p, P, iH0, iH1, iC1, dt_s):
    tmin = (ts - ts[0]) / 60
    T, r = resid(p, fMc, fTc)
    n = max(3, int(round(30 / dt_s)))
    rate = np.gradient(smooth(T, n), tmin)
    tp = np.array([(q["time"] - ts[0]) / 60 for q in P])
    legH = (tmin > tp[iH0]) & (tmin <= tp[iH1]); legC = (tmin > tp[iH1]) & (tmin <= tp[iC1])
    ok = (legH | legC) & np.isfinite(r) & np.isfinite(rate)
    u = (T - 40) / 25
    cols = [np.where(leg, u ** k, 0) for leg in (legH, legC) for k in range(4)]
    X0 = np.array(cols).T
    X = np.column_stack([X0, rate])
    c0, *_ = np.linalg.lstsq(X0[ok], r[ok], rcond=None)
    c, *_ = np.linalg.lstsq(X[ok], r[ok], rcond=None)
    e0 = r[ok] - X0[ok] @ c0; e = r[ok] - X[ok] @ c
    mv = ok & (np.abs(rate) > 0.3)
    gaps = {}
    for TT in (30, 40, 50):
        uu = (TT - 40) / 25
        gaps[TT] = sum(c[k] * uu ** k for k in range(4)) - sum(c[4 + k] * uu ** k for k in range(4))
    print(f"{name}: branches rms {np.sqrt(np.mean(e0**2)):.2f} -> +rate {np.sqrt(np.mean(e**2)):.2f} Hz; rate coeff {c[-1]:+.3f} Hz/(C/min); "
          f"gap H-C 30/40/50 C: {gaps[30]:+.1f} {gaps[40]:+.1f} {gaps[50]:+.1f} Hz; |rate| moving median {np.median(np.abs(rate[mv])):.2f}, p95 {np.percentile(np.abs(rate[mv]),95):.2f}, max {np.max(np.abs(rate[ok])):.2f} C/min")
    return dict(t=tmin, T=T, r=r, rate=rate, legH=legH, legC=legC, c=c, tp=tp, gaps=gaps)

out = {}
# 17 Nov
z = np.load(os.path.join(D, "run.npz"))
ts, fM, fT, die = thin(z["timestamp_s"], z["freq_mass_hz"], z["freq_temp_hz"], z["zynq_die_c"])
fMc, fTc = corr(ts, fM, fT, die)
P17 = [q for q in points() if q["id"] >= 105]
out["17"] = analyse("17 Nov new crystal", ts, fMc, fTc, profile(), P17, 1, 6, 11, 1.0)
# 16 Nov (5 s rows)
rows = list(csv.DictReader(open(os.path.join(OLD, "drift", "run_101927_5s.csv"), encoding="utf-8-sig").read().splitlines()[1:]))
def col(k): return np.array([float(r_[k]) if r_[k] not in ("", None) else np.nan for r_ in rows])
ts16 = col("timestamp_s"); good = np.isfinite(col("freq_mass_hz"))
fMc16, fTc16 = corr(ts16[good], col("freq_mass_hz")[good], col("freq_temp_hz")[good], col("zynq_die_c")[good])
P16 = pts_from(os.path.join(OLD, "drift", "points.json"), range(79, 89))
out["16"] = analyse("16 Nov new crystal", ts16[good], fMc16, fTc16, profile(), P16, 0, 5, 9, 5.0)
# 13 Nov old crystal lower mode
z = np.load(os.path.join(OLD, "lowcal", "run.npz"))
P13 = pts_from(os.path.join(OLD, "lowcal", "points.json"), range(62, 75))
t_end = P13[-1]["time"] + 600
k = z["timestamp_s"] < t_end
ts13, fM13, fT13, die13 = thin(z["timestamp_s"][k], z["freq_mass_hz"][k], z["freq_temp_hz"][k], z["zynq_die_c"][k])
fMc13, fTc13 = corr(ts13, fM13, fT13, die13)
out["13"] = analyse("13 Nov old crystal", ts13, fMc13, fTc13, prof_from(P13), P13, 1, 6, 11, 1.0)
np.save(os.path.join(D, "compare.npy"), {k: {kk: vv for kk, vv in v.items()} for k, v in out.items()}, allow_pickle=True)

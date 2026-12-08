import os, sys, json
import numpy as np
REPO = r"D:\Repos\QCM_red_pitaya"
sys.path.insert(0, os.path.join(REPO, "tools"))
import cal_summary as cs
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
HEAT, COOL, GREY, INK2 = "#eb6834", "#2a78d6", "#a3a29c", "#52514e"
ROOT = os.path.join(REPO, "calibrations", "infi2439_SC_2")
S = [("2026-11-17_1514_m1_upper", "Old mount (17 Nov)"), ("2026-11-18_1346_m2_upper", "Reduced contact pressure (18 Nov)")]
fig, axs = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
for ax, (s, title) in zip(axs, S):
    sd = os.path.join(ROOT, s)
    L = cs.load_log(os.path.join(sd, "run.csv.gz"))
    board = cs.clock(L["t"], L["zynq_die_c"], 0.25, 480.0)
    cc = cs.ClockCorrection(0.25, 480.0)
    sc = 1 + np.array([cc.ppm_at(b) if np.isfinite(b) else 0.0 for b in board]) * 1e-6
    fMc, fTc = L["freq_mass_hz"] / sc, L["freq_temp_hz"] / sc
    P = sorted(cs.corrected_points(json.load(open(os.path.join(sd, "points.json")))["points"], L, board, 0.25, 480.0), key=lambda q: q["time"])
    T = np.array([q["temperature"] for q in P]); pM = np.array([q["fMc"] for q in P]); pT = np.array([q["fTc"] for q in P])
    prof = cs.cubic_profile(T, pM, pT)
    Tx, r = cs.residual(prof, pM, pT, T)
    t = L["t"]; span = (t >= P[0]["time"] - 60) & (t <= P[-1]["time"])
    Tc, rc = cs.residual(prof, fMc, fTc, np.interp(t, [q["time"] for q in P], T))
    legH, legC = cs.legs(list(T)); tp = [q["time"] for q in P]
    mH = (t > tp[legH[0]]) & (t <= tp[legH[1]]); mC = (t > tp[legC[0]]) & (t <= tp[legC[1]])
    other = span & ~(mH | mC)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.plot(np.where(other, Tc, np.nan), np.where(other, rc, np.nan), color=GREY, lw=0.7)
    ax.plot(np.where(mH, Tc, np.nan), np.where(mH, rc, np.nan), color=HEAT, lw=1.0, label="heating")
    ax.plot(np.where(mC, Tc, np.nan), np.where(mC, rc, np.nan), color=COOL, lw=1.0, label="cooling")
    d, _ = cs.directions(list(T))
    for x, y, di in zip(Tx, r, d):
        ax.plot(x, y, "^" if di == 1 else ("v" if di == -1 else "o"), ms=7, color=HEAT if di == 1 else (COOL if di == -1 else GREY), mec="white")
    sm = json.load(open(os.path.join(sd, "summary.json")))
    ax.set_title(f"{title}\nloop at 40 °C {sm['hysteresis_gap_hz']['40']:.1f} Hz · point rms {sm['point_rms_hz']:.2f} Hz", fontsize=9, loc="left")
    ax.set_xlabel("Crystal temperature (°C)")
    ax.grid(color="#e5e4e0", lw=0.6)
    for sp in ("top", "right"): ax.spines[sp].set_visible(False)
axs[0].set_ylabel("fM minus own calibration (Hz)")
axs[0].legend(frameon=False, fontsize=8, loc="lower right")
fig.suptitle("infi2439_SC_2, upper B-mode, same 13-step sequence", fontsize=10, x=0.01, ha="left")
fig.tight_layout()
out = os.path.join(REPO, "Claude outputs", "remount_2026-11-18", "remount_loop.png")
fig.savefig(out, dpi=150); print(out)

"""Figures for the AT-cut note: python at_figs.py <work_dir> <out_dir> (work_dir holds at_series.pkl)."""
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "calibration_four_crystals_2026-11-19", "scripts"))
from common import GRID, INK, INK2, MUTED, NM_PER_HZ  # noqa: E402

work, out = sys.argv[1], sys.argv[2]
D = pickle.load(open(os.path.join(work, "at_series.pkl"), "rb"))
KEYS = ["AT_1", "SC_1", "SC_2", "SC_3", "SC_4"]
# AT gets slot 1; the SC crystals share a recessive grey, SC_4 (best SC) gets slot 2
COL = {"AT_1": "#2a78d6", "SC_4": "#eb6834", "SC_1": "#b8b6ae", "SC_2": "#b8b6ae", "SC_3": "#b8b6ae"}
MM = 1 / 25.4
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "axes.edgecolor": MUTED, "axes.linewidth": 0.6, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "xtick.color": INK2, "ytick.color": INK2,
    "xtick.major.width": 0.5, "ytick.major.width": 0.5, "xtick.major.size": 2.5, "ytick.major.size": 2.5,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.5, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 7, "savefig.dpi": 220,
    "lines.linewidth": 1.2,
})

# noise on plateaus: first differences of 1 s means, /sqrt(2)
for k in KEYS:
    S = D[k]
    m = S["_m"] & np.isfinite(S["_rate_x"]) & (np.abs(S["_rate_x"]) < 0.02)
    dt = np.diff(S["t"])
    ok = m[1:] & m[:-1] & (np.abs(dt - 1) < 0.2)
    n = lambda x: np.std(np.diff(x)[ok]) / np.sqrt(2)  # noqa: E731
    print(f"{k}: 1 s noise on plateaus  fM {n(S['fM']):.3f} Hz  fT {n(S['fT']):.3f} Hz  crystal T {n(S['_Tx'])*1e3:.2f} mK"
          f"  compensated {n(S['_comp']):.3f} Hz   (n={ok.sum()})")

# ---- fig 1: the run and the compensated output, AT vs SC_4
fig, A = plt.subplots(2, 1, figsize=(170 * MM, 105 * MM), sharex=True, gridspec_kw={"height_ratios": [1, 1.4]})
for k in ("SC_4", "AT_1"):
    S = D[k]
    m = S["_m"]
    tm = (S["t"] - S["ptime"][0]) / 60
    A[0].plot(tm[m], S["pt100"][m], color=COL[k], lw=1.0)
    A[1].plot(tm[m], S["_comp"][m] * NM_PER_HZ * 1e3, color=COL[k], lw=0.9)
A[0].set_ylabel("PT100 (°C)")
A[0].set_title("a  Temperature sequence (same 13-point sequence on both)")
A[1].set_ylabel("compensated thickness (pm)")
A[1].set_xlabel("minutes after the first point")
A[1].set_title("b  Compensated output with each crystal's own fit (reference at the first point)")
A[1].axhline(0, color=INK2, lw=0.6)
x_end = max(((D[k]["t"][D[k]["_m"]] - D[k]["ptime"][0]) / 60).max() for k in ("SC_4", "AT_1"))
for ax in A:
    ax.set_xlim(-2, x_end + 18)
for k, lab in (("AT_1", "AT_1"), ("SC_4", "SC_4")):
    S = D[k]
    m = S["_m"]
    tm = (S["t"] - S["ptime"][0]) / 60
    A[1].annotate(lab, (tm[m][-1], S["_comp"][m][-1] * NM_PER_HZ * 1e3), xytext=(0.6, 0),
                  textcoords="offset fontsize", va="center", color=INK, fontsize=7)
    A[0].annotate(lab, (tm[m][-1], S["pt100"][m][-1]), xytext=(0.6, 0), textcoords="offset fontsize",
                  va="center", color=INK, fontsize=7)
fig.savefig(os.path.join(out, "at_fig1_run.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)

# ---- fig 2: compensated error against the crystal's rate of temperature change
fig, ax = plt.subplots(figsize=(120 * MM, 80 * MM))
for k in ("SC_1", "SC_2", "SC_3", "SC_4", "AT_1"):
    S = D[k]
    m = S["_m"] & np.isfinite(S["_rate_x"])
    t, c, r = S["t"][m], S["_comp"][m], S["_rate_x"][m]
    # 10 s means
    b = ((t - t[0]) // 10).astype(int)
    nb = b.max() + 1
    cnt = np.bincount(b, minlength=nb)
    ok = cnt > 5
    cm = (np.bincount(b, c, nb)[ok] / cnt[ok])
    rm = (np.bincount(b, r, nb)[ok] / cnt[ok])
    cm = cm - np.median(cm)
    z = 3 if k == "AT_1" else (2 if k == "SC_4" else 1)
    ax.plot(rm, cm, ".", ms=2.0 if k == "AT_1" else 1.6, color=COL[k], alpha=0.6, zorder=z, rasterized=True)
    sl = np.polyfit(rm, cm, 1)[0]
    xx = np.array([-8, 8])
    if k in ("AT_1", "SC_4"):
        ax.plot(xx, sl * xx, color=COL[k], lw=1.0, zorder=z + 2)
        ax.annotate(f"{k}: {sl:+.2f} Hz per °C/min", (xx[1], sl * xx[1]), xytext=(0.5, 0),
                    textcoords="offset fontsize", va="center", fontsize=7, color=INK)
ax.annotate("SC_1–3", (-7.5, 3), fontsize=7, color=MUTED)
ax.set_xlim(-10, 13)
ax.set_xlabel("crystal dT/dt (°C/min, 60 s mean)")
ax.set_ylabel("compensated fM − median (Hz)")
ax.set_title("Compensation error against heating/cooling rate (10 s means)")
ax.axhline(0, color=INK2, lw=0.6)
ax.axvline(0, color=INK2, lw=0.6)
fig.savefig(os.path.join(out, "at_fig2_rate.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)
print("written to", out)

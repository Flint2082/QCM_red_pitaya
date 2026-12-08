import os, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from common import *

OUT = sys.argv[1]
HEAT, COOL, GREY, INK, INK2, GRID = "#eb6834", "#2a78d6", "#a3a29c", "#0b0b0b", "#52514e", "#e5e4e0"
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": "#c3c2b7", "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titlesize": 10, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "legend.frameon": False, "savefig.dpi": 200, "figure.facecolor": "white",
})
C = np.load(os.path.join(D, "compare.npy"), allow_pickle=True).item()
H = np.load(os.path.join(D, "hmodel.npy"), allow_pickle=True).item()
R = C["17"]
t, T, r, rate, legH, legC, tp = R["t"], R["T"], R["r"], R["rate"], R["legH"], R["legC"], R["tp"]
z = np.load(os.path.join(D, "cont.npz"))
P = [q for q in points() if q["id"] >= 105]
dirs = ["start", "C", "H", "H", "H", "H", "H", "C", "C", "C", "C", "C", "H"]
p = profile()
Tp, rp = resid(p, np.array([q["fMc"] for q in P]), np.array([q["fTc"] for q in P]))


def mark(ax, x, y, dirs):
    for xi, yi, d in zip(x, y, dirs):
        if d == "H":
            ax.plot(xi, yi, "^", ms=8, color=HEAT, mec="white", mew=1.2, zorder=5)
        elif d == "C":
            ax.plot(xi, yi, "v", ms=8, color=COOL, mec="white", mew=1.2, zorder=5)
        else:
            ax.plot(xi, yi, "o", ms=7, color=GREY, mec="white", mew=1.2, zorder=5)


def legs(ax, x, y, lw=1.3):
    other = ~(legH | legC)
    ax.plot(np.where(other, x, np.nan), np.where(other, y, np.nan), color=GREY, lw=lw)
    ax.plot(np.where(legH, x, np.nan), np.where(legH, y, np.nan), color=HEAT, lw=lw, label="heating leg (15 → 65 °C)")
    ax.plot(np.where(legC, x, np.nan), np.where(legC, y, np.nan), color=COOL, lw=lw, label="cooling leg (65 → 20 °C)")


# ---------- Fig 1: overview ----------
fig, (a1, a2) = plt.subplots(2, 1, figsize=(7.2, 5.0), sharex=True, gridspec_kw=dict(height_ratios=[1, 1.15]))
a1.plot(z["t"], z["pt"], color=GREY, lw=0.8, label="PT100")
legs(a1, t, T)
mark(a1, tp, Tp, dirs)
a1.set_ylabel("Temperature (°C)")
a1.set_title("Crystal temperature (from the modes, new profile) and the 13 points")
a1.legend(loc="upper left", fontsize=8, ncol=1)
a2.axhline(0, color=INK2, lw=0.8)
legs(a2, t, r)
mark(a2, tp, rp, dirs)
for q, x, y in zip(P, tp, rp):
    a2.annotate(str(q["id"]), (x, y), xytext=(0, 9 if y >= 0 else -14), textcoords="offset points",
                ha="center", fontsize=7, color=INK2)
a2.set_ylabel("Compensation residual (Hz)")
a2.set_xlabel("Minutes since run start (15:14:50 UTC)")
a2.set_title("fM minus the new profile, at the crystal's own temperature")
a2.set_ylim(-9, 8)
fig.tight_layout()
fig.savefig(os.path.join(OUT, "fig1_overview.png"))
plt.close(fig)

# ---------- Fig 2: the loop ----------
c = R["c"]
TT = np.linspace(15, 65, 200)
u = (TT - 40) / 25
bH = sum(c[k] * u ** k for k in range(4))
bC = sum(c[4 + k] * u ** k for k in range(4))
fig, ax = plt.subplots(figsize=(7.2, 4.6))
ax.axhline(0, color=INK2, lw=1.0, label="profile (cubic through all 13 points)")
other = ~(legH | legC)
ax.plot(np.where(other, T, np.nan), np.where(other, r, np.nan), color=GREY, lw=0.8, alpha=0.8)
ax.plot(np.where(legH, T, np.nan), np.where(legH, r, np.nan), color=HEAT, lw=0.9, alpha=0.55)
ax.plot(np.where(legC, T, np.nan), np.where(legC, r, np.nan), color=COOL, lw=0.9, alpha=0.55)
ax.plot(TT, bH, color=HEAT, lw=2.2, label="heating branch")
ax.plot(TT, bC, color=COOL, lw=2.2, label="cooling branch")
ax.plot(TT, (bH + bC) / 2, color=INK2, lw=1.2, ls="--", label="mid-line")
mark(ax, Tp, rp, dirs)
for q, x, y in zip(P, Tp, rp):
    ax.annotate(str(q["id"]), (x, y), xytext=(7, -3), textcoords="offset points", fontsize=7, color=INK2)
i40 = np.argmin(np.abs(TT - 40))
ax.annotate("", xy=(40, bC[i40]), xytext=(40, bH[i40]), arrowprops=dict(arrowstyle="<->", color=INK, lw=1))
gap = bH[i40] - bC[i40]
ax.text(40.6, 2.3, f"{gap:.1f} Hz\n≈ {gap * 0.01106:.2f} nm", fontsize=8, color=INK, va="center")
ax.set_xlabel("Crystal temperature (°C)")
ax.set_ylabel("Compensation residual (Hz)")
ax.set_title("The residual is a hysteresis loop: two branches that close at the turning points")
ax.legend(loc="lower right", fontsize=8)
ax.set_xlim(13, 67)
ax.set_ylim(-9, 8)
fig.tight_layout()
fig.savefig(os.path.join(OUT, "fig2_loop.png"))
plt.close(fig)

# ---------- Fig 3: rate test ----------
fig = plt.figure(figsize=(7.2, 4.4))
gs = fig.add_gridspec(2, 2, height_ratios=[1.4, 1], width_ratios=[1.25, 1], hspace=0.12, wspace=0.35)
a1 = fig.add_subplot(gs[0, 0])
a2 = fig.add_subplot(gs[1, 0], sharex=a1)
a3 = fig.add_subplot(gs[:, 1])
for k in range(1, len(P)):
    s = (t > tp[k - 1]) & (t <= tp[k])
    i0 = np.where(s & (np.abs(rate) > 0.5))[0][0]
    ss = s & (t >= t[i0] - 1)
    x = t[ss] - t[i0]
    r0 = np.mean(r[(t > tp[k - 1] - 1) & (t <= tp[k - 1])])
    col = HEAT if P[k]["temperature"] > P[k - 1]["temperature"] else COOL
    a1.plot(x, r[ss] - r0, color=col, lw=1.1, alpha=0.9)
    a2.plot(x, rate[ss], color=col, lw=1.0, alpha=0.9)
a1.axhline(0, color=INK2, lw=0.8)
a1.set_ylabel("Residual change\nsince last point (Hz)")
a1.set_title("Residual follows T, then stays put", fontsize=9)
plt.setp(a1.get_xticklabels(), visible=False)
a2.set_ylabel("dT/dt (°C/min)")
a2.set_xlabel("Minutes after the step starts")
a2.set_xlim(-1, 15)
a1.plot([], [], color=HEAT, label="heating step")
a1.plot([], [], color=COOL, label="cooling step")
a1.legend(fontsize=7.5, loc="upper right")
ok = (legH | legC) & np.isfinite(r)
u2 = (T - 40) / 25
br = np.where(legH, sum(c[k] * u2 ** k for k in range(4)), sum(c[4 + k] * u2 ** k for k in range(4)))
e = r - br
a3.plot(rate[ok], e[ok], ".", ms=1.2, color=INK2, alpha=0.25, rasterized=True)
xx = np.array([-10, 10])
a3.plot(xx, c[8] * xx, color=INK, lw=1.8, label=f"fit: {c[8]:+.2f} Hz per °C/min")
a3.axhline(gap / 2, color=HEAT, lw=1, ls=":")
a3.axhline(-gap / 2, color=COOL, lw=1, ls=":")
a3.text(-9.5, gap / 2 + 0.3, "± half the branch gap", fontsize=7, color=INK2)
a3.set_xlim(-10, 10)
a3.set_ylim(-7, 7)
a3.set_xlabel("dT/dt (°C/min)")
a3.set_ylabel("Residual minus its branch (Hz)")
a3.set_title("Effect of the ramp rate", fontsize=9)
a3.legend(fontsize=7.5, loc="lower right")
fig.savefig(os.path.join(OUT, "fig3_rate.png"), bbox_inches="tight")
plt.close(fig)

# ---------- Fig 4: four runs, both crystals, both B-modes ----------
fig, axs = plt.subplots(2, 2, figsize=(7.2, 5.4), sharey=True, sharex=True)
axs = axs.ravel()
names = [("13", "SC_1 · lower B-mode · 13 Nov 20:07"), ("13u", "SC_1 · upper B-mode · 13 Nov 17:34"),
         ("16", "SC_2 · upper B-mode · 16 Nov"), ("17", "SC_2 · upper B-mode · 17 Nov")]
for ax, (k, title) in zip(axs, names):
    Q = C[k]
    lg = Q["legH"] | Q["legC"]
    cc = Q["c"]
    rr = Q["r"] - (cc[0] + cc[4]) / 2   # centre on the mid-line at 40 degC
    ax.plot(np.where(Q["legH"], Q["T"], np.nan), np.where(Q["legH"], rr, np.nan), color=HEAT, lw=1)
    ax.plot(np.where(Q["legC"], Q["T"], np.nan), np.where(Q["legC"], rr, np.nan), color=COOL, lw=1)
    ax.set_title(title, fontsize=8.5)
    ax.text(0.03, 0.97, f"gap at 40 °C: {Q['gaps'][40]:.1f} Hz\nsteps up to {np.nanmax(np.abs(Q['rate'][lg])):.1f} °C/min",
            transform=ax.transAxes, fontsize=7.5, color=INK, va="top")
    ax.set_xlim(12, 68)
for ax in axs[2:]:
    ax.set_xlabel("Crystal T (°C)")
for ax in axs[::2]:
    ax.set_ylabel("Residual (Hz, centred)")
axs[0].set_ylim(-9, 9)
axs[0].plot([], [], color=HEAT, label="heating")
axs[0].plot([], [], color=COOL, label="cooling")
axs[0].legend(fontsize=7.5, loc="lower right")
fig.tight_layout()
fig.savefig(os.path.join(OUT, "fig4_four_runs.png"))
plt.close(fig)

# ---------- Fig 5: hysteresis-state model, held out on 16 Nov ----------
Q = C["16"]
ok = H["ok16"]
t16 = Q["t"][ok]
r16 = Q["r"][ok]
e16 = H["e16"]
late = t16 > 60
fig, (a1, a2) = plt.subplots(2, 1, figsize=(7.2, 3.9), sharex=True, gridspec_kw=dict(height_ratios=[0.8, 1.2]))
a1.plot(t16, Q["T"][ok], color=INK, lw=1)
a1.set_ylabel("Crystal T (°C)")
a1.set_title("16 Nov run, compensated with the 17 Nov profile", fontsize=9)
a2.axhline(0, color=INK2, lw=0.8)
a2.plot(t16, r16 - np.mean(r16[late]), color=GREY, lw=1.1,
        label=f"profile alone: {np.sqrt(np.mean((r16[late] - r16[late].mean()) ** 2)):.1f} Hz rms")
a2.plot(t16, e16, color=INK, lw=1.1,
        label=f"profile + hysteresis state fitted on 17 Nov: {np.sqrt(np.mean(e16[late] ** 2)):.1f} Hz rms")
a2.axvspan(t16[0], 60, color=GRID, alpha=0.6, lw=0)
a2.text(2, -11.2, "not scored (start-up: history unknown)", fontsize=7, color=INK2)
a2.set_ylabel("Residual (Hz)")
a2.set_xlabel("Minutes since the 16 Nov run start")
a2.set_ylim(-12, 9)
a2.legend(fontsize=7.5, loc="upper right")
fig.tight_layout()
fig.savefig(os.path.join(OUT, "fig5_state_model.png"))
plt.close(fig)
print("ok")

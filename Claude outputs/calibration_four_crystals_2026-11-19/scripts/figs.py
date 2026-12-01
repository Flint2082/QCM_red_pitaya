"""Figures of the four-crystal report. Usage: python figs.py <cache_dir> <out_dir>"""
import json
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LogNorm, LinearSegmentedColormap  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from common import (COLORS, FOUR, GRID, INK, INK2, MUTED, NM_PER_HZ, SURF, compensate, directions, fit, nc,  # noqa: E402
                    span_mask)

CACHE, OUT = sys.argv[1], sys.argv[2]
D = pickle.load(open(os.path.join(CACHE, "data.pkl"), "rb"))
R = json.load(open(os.path.join(CACHE, "results.json"), encoding="utf-8"))
F = {k: fit(D[k]["pT"], D[k]["pfM"], D[k]["pfT"]) for k in D}
MM = 1 / 25.4

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "axes.edgecolor": MUTED, "axes.linewidth": 0.6, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.facecolor": "white",
    "xtick.color": INK2, "ytick.color": INK2, "xtick.major.width": 0.5, "ytick.major.width": 0.5,
    "xtick.major.size": 2.5, "ytick.major.size": 2.5, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.5, "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False,
    "legend.fontsize": 7, "figure.facecolor": "white", "savefig.dpi": 220, "lines.linewidth": 1.4,
})
LBL = {"SC_1": "SC_1 (m2)", "SC_2": "SC_2 (m2)", "SC_3": "SC_3", "SC_4": "SC_4"}


def save(fig, name):
    fig.savefig(os.path.join(OUT, name), bbox_inches="tight", facecolor="white")
    plt.close(fig)


def end_label(ax, x, y, text, color=INK, dx=0.6, **kw):
    ax.annotate(text, (x, y), xytext=(dx, 0), textcoords="offset fontsize", va="center", ha="left",
                fontsize=7, color=color, **kw)


def mins(S, t):
    return (t - S["ptime"][0]) / 60


# ------------------------------------------------------------------ fig 1: the four runs
fig = plt.figure(figsize=(170 * MM, 150 * MM))
gs = fig.add_gridspec(5, 1, height_ratios=[1.5, 1, 1, 1, 1], hspace=0.28)
ax0 = fig.add_subplot(gs[0])
for k in FOUR:
    S = D[k]
    ax0.plot(mins(S, S["t"]), S["pt100"], color=COLORS[k], lw=1.1, label=LBL[k])
    ax0.plot(mins(S, S["ptime"]), S["pT"], "o", ms=3.2, color=COLORS[k], mec="white", mew=0.5)
ax0.set_ylabel("PT100 (°C)")
ax0.set_title("a  Temperature sequence (dots: calibration points)")
ax0.legend(ncol=2, loc="upper right", handlelength=1.6)
ax0.set_ylim(10, 70)
axs = []
for i, k in enumerate(FOUR):
    ax = fig.add_subplot(gs[i + 1], sharex=ax0)
    S = D[k]
    m = span_mask(S)
    c, _ = compensate(F[k], S)
    ax.axhline(0, color=MUTED, lw=0.6)
    ax.plot(mins(S, S["t"][m]), c[m] * NM_PER_HZ, color=COLORS[k], lw=0.9)
    ax.set_ylim(-0.045, 0.045)
    ax.set_yticks([-0.04, -0.02, 0, 0.02, 0.04])
    q = R["per"][k]
    ax.text(0.005, 0.93, f"{LBL[k]}   rms {q['comp_rms_nm'] * 1000:.1f} pm, p2p {q['comp_p2p_nm'] * 1000:.0f} pm, "
            f"suppression {q['suppression']:.0f}×", transform=ax.transAxes, va="top", fontsize=7, color=INK)
    if i == 0:
        ax.set_title("b  Compensated thickness with each crystal's own fit (reference at the first point)", pad=4)
    if i == 1:
        ax.set_ylabel("compensated thickness (nm)", y=0)
    axs.append(ax)
for ax in [ax0] + axs[:-1]:
    plt.setp(ax.get_xticklabels(), visible=False)
axs[-1].set_xlabel("minutes since the first calibration point")
ax0.set_xlim(-50, 118)
save(fig, "fig1_runs.png")

# ------------------------------------------------------------------ fig 2: how the crystals differ
Tg = np.linspace(15, 65, 201)
H4 = {m: np.mean([nc(F[k][m]) for k in FOUR], axis=0) for m in ("fM", "fT")}
ORDER = FOUR + ["SC_1 m1", "SC_2 m1"]
fig, A = plt.subplots(2, 2, figsize=(170 * MM, 120 * MM))
fig.subplots_adjust(hspace=0.42, wspace=0.32)


def style(k):
    return {"color": COLORS[k], "ls": "--" if "m1" in k else "-", "lw": 1.0 if "m1" in k else 1.5,
            "zorder": 2 if "m1" in k else 3}


ax = A[0, 0]
for k in ORDER:
    y = np.polyval(F[k]["fM"], Tg) - np.polyval(F[k]["fM"], 25)
    ax.plot(Tg, y, **style(k))
ax.set_title("a  Mass mode, f$_M$(T) − f$_M$(25 °C)")
ax.set_ylabel("Hz")
ax = A[0, 1]
for k in ORDER:
    d = np.polyval(nc(F[k]["fM"]), Tg) - np.polyval(H4["fM"], Tg)
    r = d - np.polyval(np.polyfit(Tg, d, 1), Tg)
    ax.plot(Tg, r, **style(k))
ax.set_title("b  Mass mode, shape: minus the mean of the four and a line")
ax.set_ylabel("Hz")
ax.set_ylim(-9.5, 6)
ax = A[1, 0]
for k in ORDER:
    ax.plot(Tg, np.polyval(np.polyder(F[k]["fT"]), Tg), **style(k))
ax.set_title("c  Temperature mode, slope df$_T$/dT")
ax.set_ylabel("Hz/°C")
ax.set_ylim(-205, -60)
ax = A[1, 1]
bins = np.arange(14.5, 66, 1.0)
for k in ORDER:
    S = D[k]
    x, y = [], []
    for lo in bins[:-1]:
        w = (S["pt100"] >= lo) & (S["pt100"] < lo + 1)
        if w.sum() > 30:
            x.append(lo + 0.5)
            y.append(np.nanmedian(S["ampT"][w]))
    ax.plot(x, y, **style(k))
ax.set_title("d  Temperature mode, lock amplitude")
ax.set_ylabel("amplitude (a.u.)")
ax.set_ylim(0, 1250)
for ax in A.flat:
    ax.set_xlabel("temperature (°C)")
    ax.set_xlim(14, 72)
# direct labels at the right end for the four current mounts
for k, TT, dy in (("SC_3", 24, 9), ("SC_1", 36, -14), ("SC_2", 58, 9), ("SC_4", 52, -12)):
    yy = np.polyval(np.polyder(F[k]["fT"]), TT)
    A[1, 0].annotate(k, (TT, yy), xytext=(TT, yy + dy), fontsize=7, color=INK, ha="center", va="center")
handles = [Line2D([], [], **{**style(k), "label": LBL[k]}) for k in FOUR] + \
          [Line2D([], [], color=MUTED, ls="--", lw=1.0, label="dashed: the crystal's earlier mount (m1)")]
fig.legend(handles=handles, ncol=5, loc="upper center", bbox_to_anchor=(0.5, 1.0), handlelength=1.8)
save(fig, "fig2_curves.png")

# ------------------------------------------------------------------ fig 3: residual loops
fig, A = plt.subplots(2, 2, figsize=(170 * MM, 110 * MM), sharex=True, sharey=True)
fig.subplots_adjust(hspace=0.3, wspace=0.08)
for ax, k in zip(A.flat, FOUR):
    S = D[k]
    m = span_mask(S)
    c, Tx = compensate(F[k], S)
    d, _ = directions(S["pT"])
    seg = np.searchsorted(S["ptime"], S["t"], side="left")      # point that ends the stretch
    segdir = np.array([d[min(i, len(d) - 1)] for i in seg])
    for sign, col, lab in ((-1, MUTED, "cooling"), (1, COLORS[k], "heating")):
        w = m & (segdir == sign)
        ax.plot(Tx[w], c[w], ".", ms=0.8, color=col, alpha=0.5, rasterized=True)
    cp, Tp = c[np.searchsorted(S["t"], S["ptime"]).clip(0, len(c) - 1)], S["pT"]
    for i in range(len(Tp)):
        w = (S["t"] > S["ptime"][i] - 60) & (S["t"] <= S["ptime"][i])
        yy, xx = np.mean(c[w]), np.mean(Tx[w])
        if d[i] == 1:
            ax.plot(xx, yy, "o", ms=4.5, color=COLORS[k], mec=INK, mew=0.6, zorder=5)
        elif d[i] == -1:
            ax.plot(xx, yy, "o", ms=4.5, mfc="white", mec=INK, mew=0.8, zorder=5)
        else:
            ax.plot(xx, yy, "s", ms=4.2, color=INK, zorder=5)
    ax.axhline(0, color=INK2, lw=0.6)
    q = R["per"][k]
    ax.set_title(LBL[k])
    ax.text(0.98, 0.95, f"point rms {q['point_rms']:.2f} Hz\nheating − cooling {q['hc_crystal']:+.2f} Hz",
            transform=ax.transAxes, ha="right", va="top", fontsize=6.8, color=INK2)
    ax.set_ylim(-4.2, 4.2)
for ax in A[1]:
    ax.set_xlabel("crystal temperature from the two modes (°C)")
for ax in A[:, 0]:
    ax.set_ylabel("compensated f$_M$ shift (Hz)")
handles = [Line2D([], [], marker="o", ls="", ms=4.5, color=INK2, mec=INK, label="heating point (crystal colour)"),
           Line2D([], [], marker="o", ls="", ms=4.5, mfc="white", mec=INK, label="cooling point"),
           Line2D([], [], marker="s", ls="", ms=4.2, color=INK, label="first point (reference)"),
           Line2D([], [], marker=".", ls="", ms=5, color=MUTED, label="1 s samples, cooling legs grey")]
fig.legend(handles=handles, ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.02))
save(fig, "fig3_loops.png")

# ------------------------------------------------------------------ fig 4: generality schemes
S_ORDER = ["own", "own5", "own4", "hq3", "hl2", "best_other", "house", "hMlin_ownT", "ownM_hTlin"]
SHORT = {"own": "Own calibration, 13 points", "own5": "Own cubic, 5 points (15, 25, 45, 55, 65 °C)",
         "own4": "Own cubic, 4 points (15, 25, 45, 65 °C)", "hq3": "House curve + quadratic, 3 points (15, 40, 65 °C)",
         "hl2": "House curve + linear, 2 points (15, 65 °C)", "best_other": "Best other crystal's calibration, as is",
         "house": "House curve, as is",
         "hMlin_ownT": "House f$_M$ + linear (2 points), own f$_T$",
         "ownM_hTlin": "Own f$_M$, house f$_T$ + linear (2 points)"}
fig, ax = plt.subplots(figsize=(170 * MM, 112 * MM))
h = 0.19
ypos = []
y = 0
for i, s in enumerate(S_ORDER):
    if s == "hMlin_ownT":
        y += 0.6
    ypos.append(y)
    y += 1
for i, s in enumerate(S_ORDER):
    for j, k in enumerate(FOUR):
        v = R["schemes"]["values"][k][s]["suppression"]
        ax.barh(ypos[i] + (j - 1.5) * (h + 0.012), v, height=h, color=COLORS[k], edgecolor="white", linewidth=0.4,
                label=LBL[k] if i == 0 else None)
ax.set_yticks(ypos)
ax.set_yticklabels([SHORT[s] for s in S_ORDER])
ax.invert_yaxis()
ax.set_xlabel("suppression: uncompensated p2p / compensated p2p over the run (higher is better)")
ax.grid(axis="y", visible=False)
ax.axhline((ypos[6] + ypos[7]) / 2, color=MUTED, lw=0.6, ls=":")
ax.text(63, (ypos[6] + ypos[7]) / 2 + 0.1, "which mode carries the error", ha="right", va="top", fontsize=6.8,
        color=INK2)
ax.set_xlim(0, 64)
ax.legend(ncol=4, loc="lower right", bbox_to_anchor=(1, 1.0))
save(fig, "fig4_generality.png")

# ------------------------------------------------------------------ fig 5: cross-application matrix
keys = FOUR + ["SC_1 m1", "SC_2 m1"]
M = np.array([[R["cross"][a][b]["rms"] for b in keys] for a in keys])
cmap = LinearSegmentedColormap.from_list("seq", ["#eef4fc", "#9cc0ee", "#2a78d6", "#123f78"])
fig, ax = plt.subplots(figsize=(118 * MM, 92 * MM))
im = ax.imshow(M, cmap=cmap, norm=LogNorm(0.3, 30))
for i in range(len(keys)):
    for j in range(len(keys)):
        v = M[i, j]
        ax.text(j, i, f"{v:.1f}" if v < 9.95 else f"{v:.0f}", ha="center", va="center", fontsize=7.2,
                color="white" if v > 3.5 else INK, fontweight="bold" if i == j else "normal")
ax.set_xticks(range(len(keys)))
ax.set_yticks(range(len(keys)))
ax.set_xticklabels([k.replace(" m1", "\nm1") for k in keys])
ax.set_yticklabels(keys)
ax.set_xlabel("run compensated (crystal and mount)")
ax.set_ylabel("calibration applied")
ax.grid(False)
for s in ax.spines.values():
    s.set_visible(False)
ax.set_xticks(np.arange(-0.5, len(keys)), minor=True)
ax.set_yticks(np.arange(-0.5, len(keys)), minor=True)
ax.grid(which="minor", color="white", lw=2)
ax.tick_params(which="minor", length=0)
cb = fig.colorbar(im, ax=ax, shrink=0.85, pad=0.03)
cb.set_label("compensated f$_M$ rms over the run (Hz)")
cb.outline.set_visible(False)
save(fig, "fig5_cross.png")

# ------------------------------------------------------------------ fig 6: temperature-mode transient on plateaus
fig, A = plt.subplots(1, 2, figsize=(170 * MM, 58 * MM), sharey=True)
fig.subplots_adjust(wspace=0.08)
tb = np.arange(-4.5, 0.01, 0.25)
for k in FOUR:
    S = D[k]
    d, _ = directions(S["pT"])
    rT = S["fT"] - np.polyval(F[k]["fT"], S["pt100"])
    for ax, sign in zip(A, (1, -1)):
        curves = []
        for i, (tp, TT) in enumerate(zip(S["ptime"], S["pT"])):
            if d[i] != sign:
                continue
            yy = []
            for b in tb:
                w = (S["t"] > tp + b * 60 - 7.5) & (S["t"] <= tp + b * 60 + 7.5) & (np.abs(S["pt100"] - TT) < 0.6)
                yy.append(np.mean(rT[w]) if w.sum() > 8 else np.nan)
            curves.append(yy)
        ax.plot(tb, np.nanmean(np.array(curves), axis=0), color=COLORS[k], label=LBL[k])
for ax, t in zip(A, ("a  Heating plateaus", "b  Cooling plateaus")):
    ax.axhline(0, color=INK2, lw=0.6)
    ax.set_title(t)
    ax.set_xlabel("minutes before the point is taken")
    ax.set_ylim(-130, 130)
A[0].set_ylabel("f$_T$ − fit at the PT100 (Hz)")
A[1].legend(loc="upper right")
save(fig, "fig6_tmode_transient.png")
print("figures written to", OUT)

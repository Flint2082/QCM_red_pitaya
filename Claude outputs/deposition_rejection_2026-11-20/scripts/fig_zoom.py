"""Zoom on the compensated SC-cut errors along the March profile, every curve labelled (20 Nov 2026).

    python fig_zoom.py <sim_out_dir (series.pkl, deposition_rejection.json)> <fig_out_dir>
"""
import json
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

src, out = sys.argv[1], sys.argv[2]
S = pickle.load(open(os.path.join(src, "series.pkl"), "rb"))
R = json.load(open(os.path.join(src, "deposition_rejection.json")))

# per-crystal hues as in the four-crystal report (categorical slots 1-4)
COL = {"SC_1": "#2a78d6", "SC_2": "#eb6834", "SC_3": "#1baf7a", "SC_4": "#eda100"}
INK, INK2, MUTED, GRID, SURF = "#0b0b0b", "#52514e", "#8a8984", "#e4e3dd", "#fcfcfb"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False, "figure.facecolor": "white",
                     "axes.facecolor": SURF, "axes.titlesize": 9.5, "axes.titlelocation": "left",
                     "legend.frameon": False, "legend.fontsize": 8})
tm = S["t_min"]
on, off = S["on"], S["off"]
t_peak = tm[np.argmax(S["T"])]
sc = S["scen"]
gap = R["constants"]["gap_sc"]

panels = [
    ("a  Calibrated in its own mount",
     [(f"{k} compensated, own mount", COL[k], "-", f"{k}  (gap {gap[k]:+.1f} Hz)") for k in COL]),
    ("b  After a remount, old profile, no trim",
     [("SC_1 m1 profile on SC_1, compensated, no trim", COL["SC_1"], "-", "SC_1, m1 profile on m2"),
      ("SC_1 profile on SC_1 m1, compensated, no trim", COL["SC_1"], "--", "SC_1, m2 profile on m1"),
      ("SC_2 m1 profile on SC_2, compensated, no trim", COL["SC_2"], "-", "SC_2, m1 profile on m2"),
      ("SC_2 profile on SC_2 m1, compensated, no trim", COL["SC_2"], "--", "SC_2, m2 profile on m1")]),
    ("c  After a remount, with the in-situ trim (+10 °C shutter-closed ramp)",
     [("SC_1 m1 profile on SC_1, compensated, trimmed", COL["SC_1"], "-", "SC_1, m1 profile on m2"),
      ("SC_1 profile on SC_1 m1, compensated, trimmed", COL["SC_1"], "--", "SC_1, m2 profile on m1"),
      ("SC_2 m1 profile on SC_2, compensated, trimmed", COL["SC_2"], "-", "SC_2, m1 profile on m2"),
      ("SC_2 profile on SC_2 m1, compensated, trimmed", COL["SC_2"], "--", "SC_2, m2 profile on m1")]),
]


def spread(y, gap_min):
    """Push label positions apart (sorted) so neighbours are at least gap_min apart."""
    order = np.argsort(y)
    ys = np.array(y, float)[order]
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + gap_min)
    shift = (ys.mean() - np.mean(np.array(y)[order]))   # recentre the block on the data
    ys -= shift
    outp = np.empty_like(ys)
    outp[order] = ys
    return outp


fig, axes = plt.subplots(3, 1, figsize=(7.6, 9.6), sharex=True)
for ax, (title, curves) in zip(axes, panels):
    ax.axvspan(tm[on], tm[off], color=GRID, alpha=0.55, lw=0, zorder=0)
    ax.axvline(t_peak, color=MUTED, lw=0.8, ls=":")
    ax.axhline(0, color=MUTED, lw=0.8)
    ends = []
    for name, col, ls, lab in curves:
        y = sc[name]
        ax.plot(tm, y, color=col, ls=ls, lw=1.6, label=lab.split("  (")[0])
        ends.append(y[-1])
    lo = min(min(sc[c[0]].min() for c in curves), -2)
    hi = max(max(sc[c[0]].max() for c in curves), 2)
    pad = 0.12 * (hi - lo)
    ax.set_ylim(lo - pad, hi + pad)
    ypos = spread(ends, 0.075 * (hi - lo + 2 * pad))
    for (name, col, ls, lab), ye, yl in zip(curves, ends, ypos):
        ax.annotate(f"{lab}: {ye:+.1f}", (tm[-1], ye), xytext=(51.6, yl), textcoords="data", color=INK2,
                    fontsize=8, va="center", annotation_clip=False,
                    arrowprops=dict(arrowstyle="-", color=col, lw=0.8, shrinkA=0, shrinkB=1))
    short = all(len(c[3].split("  (")[0]) < 8 for c in curves)
    ax.set_title(title, fontweight="bold", pad=22 if short else 36)
    ax.set_ylabel("Thickness error (pm of gold)")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=4 if short else 2, handlelength=2.2,
              columnspacing=1.2, borderaxespad=0.2)
axes[0].text(tm[on] + 0.3, axes[0].get_ylim()[1], "deposit", color=INK2, fontsize=8, va="top")
axes[0].text(t_peak + 0.3, axes[0].get_ylim()[1], "peak T", color=INK2, fontsize=8, va="top")
axes[-1].set_xlabel("Time (min)")
axes[-1].set_xlim(-1, 50.8)
fig.text(0.01, 0.006, "Right-hand labels: error at the end of the trace (24.0 °C). Gap = heating minus cooling at 30 °C "
         "from each calibration run;\nafter the peak the model slides the reading onto the cooling branch over "
         "3 °C of cooling.", fontsize=7.5, color=INK2)
fig.tight_layout(rect=(0, 0.03, 0.76, 1))
fig.savefig(os.path.join(out, "fig5_sc_zoom.png"), dpi=160)
print("written", os.path.join(out, "fig5_sc_zoom.png"))

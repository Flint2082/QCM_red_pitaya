"""Figures for the deposition-rejection simulation (20 Nov 2026).

    python figs.py <sim_out_dir (series.pkl, deposition_rejection.json)> <fig_out_dir>
"""
import json
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
S = pickle.load(open(os.path.join(src, "series.pkl"), "rb"))
R = json.load(open(os.path.join(src, "deposition_rejection.json")))

SC_C, AT_C = "#2a78d6", "#eb6834"          # categorical slots 1 and 2: ours (SC) and the existing sensor (AT)
INK, INK2, MUTED, GRID, SURF = "#0b0b0b", "#52514e", "#8a8984", "#e4e3dd", "#fcfcfb"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False, "figure.facecolor": "white",
                     "axes.facecolor": SURF, "lines.linewidth": 1.6, "axes.titlesize": 9.5,
                     "axes.titlelocation": "left", "legend.frameon": False, "legend.fontsize": 8.5})
tm = S["t_min"]
on, off = S["on"], S["off"]
t_on, t_off = tm[on], tm[off]
PM_SC = R["constants"]["pm_per_hz_sc"]
sc = S["scen"]
SCK = ["SC_1", "SC_2", "SC_3", "SC_4"]
PAIRS = ["SC_1 m1 profile on SC_1", "SC_1 profile on SC_1 m1", "SC_2 m1 profile on SC_2", "SC_2 profile on SC_2 m1"]


def shade(ax):
    ax.axvspan(t_on, t_off, color=GRID, alpha=0.55, lw=0, zorder=0)


def note(ax, text, xy, xytext, ha="left"):
    ax.annotate(text, xy, xytext=xytext, color=INK2, fontsize=8.5, ha=ha, va="center",
                arrowprops=dict(arrowstyle="-", color=MUTED, lw=0.7, shrinkA=2, shrinkB=2))


# ---------------------------------------------------------------- fig 1: the benchmark
fig, ax = plt.subplots(4, 1, figsize=(7.2, 7.4), sharex=True, gridspec_kw={"height_ratios": [1, 1.4, 1, 1.4]})
ax[0].plot(tm, S["I"], color=INK2)
ax[0].set_ylabel("Source current (A)")
ax[0].set_title("a  Resistive gold source, 12 Mar 2026", fontweight="bold")
ax[1].plot(tm, S["T"], color=SC_C)
ax[1].set_ylabel("Crystal T (°C)")
ax[1].set_title(f"b  Crystal temperature from its own thermometer: {R['trace']['T0']:.1f} → {R['trace']['Tmax']:.1f} → "
                f"{R['trace']['T_end']:.1f} °C", fontweight="bold")
ax[2].plot(tm, S["dTdt"], color=SC_C)
ax[2].axhline(0, color=MUTED, lw=0.8)
ax[2].set_ylabel("dT/dt (°C/min)")
ax[2].set_title(f"c  Heating rate (60 s mean): up to {R['trace']['max_heating_c_min']:+.1f} / "
                f"{R['trace']['max_cooling_c_min']:+.1f} °C/min", fontweight="bold")
ax[3].plot(tm, S["dep_nm"], color=SC_C)
ax[3].set_ylabel("Deposited gold (nm)")
ax[3].set_title(f"d  Deposit on our crystal: {R['trace']['deposit_nm']:.1f} nm of gold in {t_off - t_on:.1f} min "
                f"(reference sensor: {R['trace']['ref_end']:.2f})", fontweight="bold")
ax[3].set_xlabel("Time (min)")
for a in ax:
    shade(a)
ax[0].text((t_on + t_off) / 2, 60, "deposit", color=INK2, ha="center", fontsize=8.5)
fig.tight_layout()
fig.savefig(os.path.join(out, "fig1_benchmark.png"), dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- fig 2: simulated errors vs time
own = np.array([sc[f"{k} compensated, own mount"] for k in SCK])
notrim = np.array([sc[f"{p}, compensated, no trim"] for p in PAIRS])
fig, ax = plt.subplots(2, 1, figsize=(7.2, 6.8), sharex=True)
styles = [("AT_1, uncompensated", "-", "AT_1 (calibrated 20 Nov)"),
          ("AT (Aug, their crystal), uncompensated", "--", "their AT crystal (Aug)"),
          ("AT ideal cut, uncompensated", ":", "AT, ideal cut angle")]
for name, ls, lab in styles:
    ax[0].plot(tm, sc[name], ls=ls, color=AT_C, lw=1.8, label=lab + ", uncompensated")
ax[0].fill_between(tm, own.min(0), own.max(0), color=SC_C, alpha=0.45, lw=0)
ax[0].plot(tm, np.median(own, 0), color=SC_C, lw=1.4)
i = np.argmin(abs(tm - 33))
note(ax[0], "AT_1", (33, sc["AT_1, uncompensated"][i]), (27.5, 125), ha="right")
i = np.argmin(abs(tm - 36))
note(ax[0], "their AT", (36, sc["AT (Aug, their crystal), uncompensated"][i]), (32, -75), ha="right")
i = np.argmin(abs(tm - 29.8))
note(ax[0], "AT, ideal cut", (29.8, sc["AT ideal cut, uncompensated"][i]), (24, 55), ha="right")
note(ax[0], "SC compensated", (45.5, -6), (47, 40), ha="center")
ax[0].axhline(0, color=MUTED, lw=0.8)
ax[0].set_ylabel("Thickness error (pm of gold)")
ax[0].set_title("a  Uncompensated AT-cut (orange) against compensated SC-cut (blue), same scale", fontweight="bold")
h = [Line2D([], [], color=AT_C, ls=ls, lw=1.8) for _, ls, _ in styles] + [Patch(color=SC_C, alpha=0.45, lw=0)]
ax[0].legend(h, [s[2] + ", uncompensated" for s in styles] + ["SC compensated, own mount (4 crystals)"],
             loc="upper left")
ax[1].fill_between(tm, notrim.min(0), notrim.max(0), color=SC_C, alpha=0.15, lw=0)
ax[1].fill_between(tm, own.min(0), own.max(0), color=SC_C, alpha=0.5, lw=0)
for row in own:
    ax[1].plot(tm, row, color=SC_C, lw=0.9)
ax[1].axhline(0, color=MUTED, lw=0.8)
ax[1].set_ylim(-45, 45)
ax[1].set_ylabel("Thickness error (pm of gold)")
ax[1].set_xlabel("Time (min)")
ax[1].set_title("b  Zoom on the compensated SC-cut", fontweight="bold")
ax[1].legend([Patch(color=SC_C, alpha=0.5, lw=0), Patch(color=SC_C, alpha=0.15, lw=0)],
             ["own-mount calibration (4 crystals; lines = each crystal)",
              "after a remount, no trim (2 remounts, both ways)"], loc="upper left")
for a in ax:
    shade(a)
fig.tight_layout()
fig.savefig(os.path.join(out, "fig2_errors.png"), dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- fig 3: headline numbers (dot-range, log)
sens = R["sens"]["AT rate x3"]
rows = [("AT_1, uncompensated", ["AT_1, uncompensated"], AT_C),
        ("Their AT (Aug), uncompensated", ["AT (Aug, their crystal), uncompensated"], AT_C),
        ("AT ideal cut, uncompensated", ["AT ideal cut, uncompensated"], AT_C),
        ("SC uncompensated", [f"{k} uncompensated" for k in SCK], MUTED),
        ("SC comp., March heating slope*", ["SC compensated, March pre-deposit heating slope extrapolated"], SC_C),
        ("SC comp., remount, no trim", [f"{p}, compensated, no trim" for p in PAIRS], SC_C),
        ("SC comp., remount + trim", [f"{p}, compensated, trimmed" for p in PAIRS], SC_C),
        ("SC comp., own mount", [f"{k} compensated, own mount" for k in SCK], SC_C)]
fig, ax = plt.subplots(1, 2, figsize=(7.4, 3.9), sharey=True)
for j, (key, title) in enumerate((("peak_pm", "a  Largest error"),
                                  ("end_pm", "b  Error at the deposit end"))):
    a = ax[j]
    for i, (lab, names, col) in enumerate(rows):
        v = np.array([abs(R["scen"][n][key]) for n in names])
        v = np.maximum(v, 0.3)
        y = len(rows) - 1 - i
        hollow = "March" in lab
        if len(v) > 1:
            a.plot([v.min(), v.max()], [y, y], color=col, lw=2.2, solid_capstyle="round", alpha=0.8)
        a.plot(np.median(v), y, "s" if hollow else "o", color=col, ms=7.5, mec="white", mew=1.5, zorder=3)
        if names[0].startswith("AT"):
            a.plot(max(abs(sens[names[0]][key]), 0.3), y, "o", mfc="none", mec=col, ms=8, mew=1.4, zorder=3)
    a.set_xscale("log")
    a.set_xlim(0.3, 600)
    a.set_title(title, fontweight="bold")
    a.set_xlabel("|thickness error| (pm of gold)")
    a.axvline(82, color=MUTED, lw=0.8, ls="--")
    a.grid(axis="y", visible=False)
ax[0].set_yticks(range(len(rows)))
ax[0].set_yticklabels([r[0] for r in rows][::-1])
ax[0].text(76, 0.5, "1 % of the 8.2 nm deposit", color=INK2, fontsize=7.5, ha="right", va="center")
fig.text(0.01, 0.055, "Filled dot: median; bar: spread over crystals / remounts. Open circle: AT rate term ×3 "
         "(radiant heating, not yet measured).", fontsize=7.5, color=INK2)
fig.text(0.01, 0.018, "* Pessimistic: the March crystal's pre-deposit drift (+1.58 Hz per °C of heating) carried on "
         "through the deposit.", fontsize=7.5, color=INK2)
fig.tight_layout(rect=(0, 0.08, 1, 1))
fig.savefig(os.path.join(out, "fig3_summary.png"), dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- fig 4: measured in situ (March crystal)
fig, ax = plt.subplots(2, 2, figsize=(7.4, 5.0), sharex="col", sharey="row",
                       gridspec_kw={"height_ratios": [1, 1.5], "width_ratios": [t_on, tm[-1] - t_off]})
segs = [(tm <= t_on - 0.2), (tm >= t_off + 0.5)]
titles = ["a  Before the deposit: source warming", "b  After: cooling"]
for j, m in enumerate(segs):
    i0 = np.where(m)[0][0]
    ax[0, j].plot(tm[m], S["T"][m], color=INK2)
    ax[0, j].set_title(titles[j], fontweight="bold")
    unc = -(S["func"][m] - S["func"][i0]) * PM_SC
    cmp_ = -(S["fcomp"][m] - S["fcomp"][i0]) * PM_SC
    ax[1, j].plot(tm[m], unc, color=MUTED, lw=1.4, label="uncompensated")
    ax[1, j].plot(tm[m], cmp_, color=SC_C, lw=1.4, label="compensated")
    ax[1, j].axhline(0, color=MUTED, lw=0.8)
    ax[1, j].set_xlabel("Time (min)")
ax[1, 0].legend(loc="upper left")
pre = R["pre_deposit_drift"]
ax[1, 0].text(1, -45, f"compensated drifts {pre['running_max_T']['slope']:+.2f} Hz per °C of heating\n"
              f"steps at 15.8 and 45.9 min are in both readings", color=INK2, fontsize=8)
ax[1, 1].text(42.2, 30, "compensated:\n" + f"{pre['post_deposit_slope_vs_T']:+.2f} Hz per °C", color=INK2,
              fontsize=8)
ax[0, 0].set_ylabel("Crystal T (°C)")
ax[1, 0].set_ylabel("Reading change (pm of gold)")
fig.tight_layout()
fig.savefig(os.path.join(out, "fig4_insitu.png"), dpi=160)
plt.close(fig)
print("figures written to", out)

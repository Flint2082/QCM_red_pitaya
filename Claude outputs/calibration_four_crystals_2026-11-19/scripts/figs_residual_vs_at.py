"""Figure 8 of the report (added 20 Nov): what compensation leaves, against what an uncompensated
AT-cut does.

For every archived run: the compensated residual at its calibration points (cal_summary's point
residual: f_M minus the fitted f_M at the crystal's own temperature) and a cubic fitted to those
points, drawn relative to 25 degC. The calibration cubic went through the same points, so this
cubic is close to zero by construction; the scatter of the points around it is what remains.
Against it: the AT-cut's uncompensated mass mode f_M(T) - f_M(25 degC), and the same AT curve with
its cut-angle error removed (zero slope at its inflection; an angle change only changes the
linear term).

    python figs_residual_vs_at.py <out_dir> [<cache.pkl> ...]
Writes <out_dir>/fig8_residual_vs_at.png and residual_vs_at.json (read by build_pdf.py).
"""
import json
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import common as C  # noqa: E402
from common import COLORS, GRID, INK, INK2, MUTED, cs  # noqa: E402

RUNS = [  # key, session, label, current mount?
    ("SC_1", "infi2439_SC_1/2026-11-19_0905_m2_upper", "SC_1 m2", True),
    ("SC_2", "infi2439_SC_2/2026-11-18_1346_m2_upper", "SC_2 m2", True),
    ("SC_3", "infi2439_SC_3/2026-11-19_1117_m1_upper", "SC_3", True),
    ("SC_4", "infi2439_SC_4/2026-11-19_1331_m1_upper", "SC_4", True),
    ("SC_1 m1", "infi2439_SC_1/2026-11-13_1734_m1_upper", "SC_1 m1 (13 Nov)", False),
    ("SC_1 m1 low", "infi2439_SC_1/2026-11-13_2007_m1_lower", "SC_1 m1 lower (13 Nov)", False),
    ("SC_2 16", "infi2439_SC_2/2026-11-16_1019_m1_upper", "SC_2 m1 (16 Nov)", False),
    ("SC_2 m1", "infi2439_SC_2/2026-11-17_1514_m1_upper", "SC_2 m1 (17 Nov)", False),
    ("AT_1", "infi150307_AT_1/2026-11-20_0923_m1_upper", "AT_1 compensated", False),
]
GREY = "#b8b6ae"
OUT = sys.argv[1]
D = {}
for p in sys.argv[2:]:
    obj = pickle.load(open(p, "rb"))
    D.update(obj if "t" not in obj else {"AT_1": obj})
for k, sess, _, _ in RUNS:
    C.SESSIONS[k] = sess
    if k not in D:
        print("loading", k, flush=True)
        D[k] = C.load_session(k)

TG = np.linspace(15, 65, 501)
W0, W1 = 25.0, 35.0          # a deposition-like rise of 10 degC from 25 degC
w = (TG >= W0) & (TG <= W1)
res = {"runs": {}, "window_c": [W0, W1]}
cubics, pts = {}, {}
for k, sess, label, _ in RUNS:
    S = D[k]
    prof = cs.cubic_profile(S["pT"], S["pfM"], S["pfT"])
    Tx, r = cs.residual(prof, S["pfM"], S["pfT"], S["pT"])
    stored = json.load(open(os.path.join(C.CAL, sess, "summary.json"), encoding="utf-8"))["point_residual_hz"]
    assert np.allclose(r, stored, atol=1e-6), k
    c = np.polyfit(Tx, r, 3)
    c25 = np.polyval(c, 25.0)
    cubics[k] = np.polyval(c, TG) - c25
    pts[k] = (Tx, r - c25)
    res["runs"][k] = {"label": label, "point_rms_hz": float(np.sqrt(np.mean(r ** 2))),
                      "point_p2p_hz": float(np.ptp(r)), "cubic_p2p_hz": float(np.ptp(cubics[k])),
                      "cubic_max_25_35_hz": float(np.max(np.abs(cubics[k][w])))}
# the AT-cut's mass mode without compensation, and with its angle error removed
A = D["AT_1"]
pM = np.polyfit(A["pT"], A["pfM"], 3)
at = np.polyval(pM, TG) - np.polyval(pM, 25.0)
Ti = -pM[1] / (3 * pM[0])                                  # inflection
ideal = pM.copy()
ideal[2] -= np.polyval(np.polyder(pM), Ti)                # zero slope at the inflection
at_ideal = np.polyval(ideal, TG) - np.polyval(ideal, 25.0)
res["at_uncomp"] = {"p2p_hz": float(np.ptp(at)), "max_25_35_hz": float(np.max(np.abs(at[w]))),
                    "slope25_hz_per_c": float(np.polyval(np.polyder(pM), 25.0)),
                    "inflection_c": float(Ti), "slope_inflection_hz_per_c": float(np.polyval(np.polyder(pM), Ti))}
res["at_ideal"] = {"p2p_hz": float(np.ptp(at_ideal)), "max_25_35_hz": float(np.max(np.abs(at_ideal[w])))}
json.dump(res, open(os.path.join(OUT, "residual_vs_at.json"), "w"), indent=1)

MM = 1 / 25.4
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "axes.edgecolor": MUTED, "axes.linewidth": 0.6, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "xtick.color": INK2, "ytick.color": INK2,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.5, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 7, "savefig.dpi": 220,
    "lines.linewidth": 1.4,
})
fig, (a1, a2) = plt.subplots(1, 2, figsize=(175 * MM, 74 * MM))
fig.subplots_adjust(wspace=0.30)


def draw_compensated(ax, dots):
    for k, _, label, current in RUNS:          # earlier runs first, underneath
        if not current and k != "AT_1":
            ax.plot(TG, cubics[k], color=GREY, lw=1.0, zorder=2)
    for k, _, label, current in RUNS:
        if current:
            ax.plot(TG, cubics[k], color=COLORS[k], lw=1.5, zorder=4)
            if dots:
                ax.plot(*pts[k], "o", ms=3.0, color=COLORS[k], mec="white", mew=0.5, zorder=5)
    ax.plot(TG, cubics["AT_1"], color=INK, lw=1.1, ls=(0, (4, 2)), zorder=3)
    if dots:
        ax.plot(*pts["AT_1"], "o", ms=3.0, mfc="white", mec=INK, mew=0.7, zorder=5)


a1.plot(TG, at, color=INK, lw=1.8, zorder=6)
a1.plot(TG, at_ideal, color=INK, lw=1.2, ls=(0, (1, 1.5)), zorder=6)
draw_compensated(a1, True)
a1.annotate("AT_1 uncompensated", (43, -14), ha="left", va="center", fontsize=7, color=INK)
a1.annotate("same AT, angle error removed", (64, np.interp(64, TG, at_ideal)), xytext=(0, 0.9),
            textcoords="offset fontsize", ha="right", va="bottom", fontsize=7, color=INK)
a1.annotate("compensated", (17, 0), xytext=(0, 0.9), textcoords="offset fontsize", ha="left", va="bottom",
            fontsize=7, color=INK2)
a1.set_title("a  AT-cut uncompensated vs compensated runs")
a1.set_xlabel("temperature (°C)")
a1.set_ylabel("change since 25 °C (Hz; 1 Hz = 11 pm)")
a1.set_xlim(15, 65)

draw_compensated(a2, True)
a2.plot(TG, at_ideal, color=INK, lw=1.2, ls=(0, (1, 1.5)), zorder=6)
a2.axhline(0, color=INK2, lw=0.5)
a2.set_title("b  Enlarged")
a2.set_xlabel("temperature (°C)")
a2.set_ylabel("residual since 25 °C (Hz)")
a2.set_xlim(15, 65)
a2.set_ylim(-3.2, 3.2)
a2.annotate("AT, angle error" + chr(10) + "removed", (43.2, 2.6), ha="right", va="center", fontsize=6.8, color=INK)
h = [plt.Line2D([], [], color=INK, lw=1.8, label="AT_1 uncompensated"),
     plt.Line2D([], [], color=INK, lw=1.2, ls=(0, (1, 1.5)), label="AT_1, angle error removed"),
     plt.Line2D([], [], color=INK, lw=1.1, ls=(0, (4, 2)), marker="o", ms=3, mfc="white", label="AT_1 compensated")] + \
    [plt.Line2D([], [], color=COLORS[k], lw=1.5, marker="o", ms=3, mec="white", label=label)
     for k, _, label, cur in RUNS if cur] + \
    [plt.Line2D([], [], color=GREY, lw=1.0, label="earlier SC runs (cubic)")]
fig.legend(handles=h, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 1.13), handlelength=2.2, columnspacing=1.4)
fig.savefig(os.path.join(OUT, "fig8_residual_vs_at.png"), bbox_inches="tight", facecolor="white")

u, i = res["at_uncomp"], res["at_ideal"]
print(f"AT_1 uncompensated: p2p 15-65 {u['p2p_hz']:.1f} Hz, max 25-35 {u['max_25_35_hz']:.1f} Hz, slope at 25 "
      f"{u['slope25_hz_per_c']:+.2f} Hz/C, inflection {u['inflection_c']:.1f} C (slope there "
      f"{u['slope_inflection_hz_per_c']:+.2f})")
print(f"AT_1 angle error removed: p2p 15-65 {i['p2p_hz']:.1f} Hz, max 25-35 {i['max_25_35_hz']:.2f} Hz")
for k, v in res["runs"].items():
    print(f"{v['label']:24s} points rms {v['point_rms_hz']:.2f} p2p {v['point_p2p_hz']:.2f} | cubic p2p "
          f"{v['cubic_p2p_hz']:.2f}, max 25-35 {v['cubic_max_25_35_hz']:.2f} | AT uncomp 25-35 / point rms "
          f"{u['max_25_35_hz'] / v['point_rms_hz']:.0f}x, 15-65 p2p ratio {u['p2p_hz'] / v['point_p2p_hz']:.0f}x")

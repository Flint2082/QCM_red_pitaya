"""Figure 7 of the report (added 20 Nov): the settled residual of every archived run against the
crystal's temperature, with the cubic tools/cal_summary.py fits to it (residual_cubic). The
numbers are cal_summary's own: the same residual, mask and fit, checked against summary.json.

    python figs_residual.py <out_dir> [<cache.pkl> ...]
Pickles of common.load_session() dicts keyed like RUNS speed it up; sessions not in them are loaded
from calibrations/ (slow: about a minute each).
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
from common import GRID, INK, INK2, MUTED, cs  # noqa: E402

RUNS = [  # key, session, panel title
    ("SC_1 m1", "infi2439_SC_1/2026-11-13_1734_m1_upper", "SC_1 m1 · 13 Nov"),
    ("SC_1 m1 low", "infi2439_SC_1/2026-11-13_2007_m1_lower", "SC_1 m1 · 13 Nov · lower"),
    ("SC_1", "infi2439_SC_1/2026-11-19_0905_m2_upper", "SC_1 m2 · 19 Nov"),
    ("SC_2 16", "infi2439_SC_2/2026-11-16_1019_m1_upper", "SC_2 m1 · 16 Nov"),
    ("SC_2 m1", "infi2439_SC_2/2026-11-17_1514_m1_upper", "SC_2 m1 · 17 Nov"),
    ("SC_2", "infi2439_SC_2/2026-11-18_1346_m2_upper", "SC_2 m2 · 18 Nov"),
    ("SC_3", "infi2439_SC_3/2026-11-19_1117_m1_upper", "SC_3 · 19 Nov"),
    ("SC_4", "infi2439_SC_4/2026-11-19_1331_m1_upper", "SC_4 · 19 Nov"),
    ("AT_1", "infi150307_AT_1/2026-11-20_0923_m1_upper", "AT_1 (AT-cut) · 20 Nov"),
]
OUT = sys.argv[1]
D = {}
for p in sys.argv[2:]:
    obj = pickle.load(open(p, "rb"))
    D.update(obj if "t" not in obj else {"AT_1": obj})
for k, sess, _ in RUNS:
    C.SESSIONS[k] = sess
    if k not in D:
        print("loading", k, flush=True)
        D[k] = C.load_session(k)


def last_direction(rate, thr=0.5):
    d, cur = np.zeros_like(rate), 0.0
    for i, r in enumerate(rate):
        cur = 1.0 if r > thr else (-1.0 if r < -thr else cur)
        d[i] = cur
    return d


HEAT, COOL = "#2a78d6", "#eb6834"
MM = 1 / 25.4
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7, "axes.titlesize": 7.5, "axes.labelsize": 7,
    "axes.edgecolor": MUTED, "axes.linewidth": 0.6, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "xtick.color": INK2, "ytick.color": INK2,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.5, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 7, "savefig.dpi": 220,
})
fig, A = plt.subplots(3, 3, figsize=(175 * MM, 150 * MM), sharex=True)
fig.subplots_adjust(hspace=0.42, wspace=0.28)
for ax, (k, sess, title) in zip(A.flat, RUNS):
    S = D[k]
    t = S["t"]
    prof = cs.cubic_profile(S["pT"], S["pfM"], S["pfT"])
    guess = np.interp(t, S["ptime"], S["pT"])
    Tc, rc = cs.residual(prof, S["fM"], S["fT"], guess)
    span = (t >= S["ptime"][0] - cs.POINT_WINDOW_S) & (t <= S["ptime"][-1])
    rcub, settled, c = cs.residual_cubic(t, Tc, rc, span, S["pT"].min(), S["pT"].max(),
                                         prof["fT"][3] / prof["fM"][3])
    stored = json.load(open(os.path.join(C.CAL, sess, "summary.json"), encoding="utf-8")).get("residual_cubic")
    if stored:
        print(f"{k:12s} rms {rcub['rms_hz']:.3f}/{stored['rms_hz']:.3f}  cubic p2p {rcub['cubic_p2p_hz']:.3f}/"
              f"{stored['cubic_p2p_hz']:.3f}  (figure/summary.json)")
    with np.errstate(invalid="ignore"):
        rate = np.gradient(cs.smooth(Tc, cs.RESID_SMOOTH_S), t) * 60.0
    dirn = last_direction(np.nan_to_num(rate))
    y = rc - np.mean(rc[settled])
    th = (t - t[0]) / 10.0
    for d, col in ((1, HEAT), (-1, COOL)):
        sel = settled & (dirn == d)
        if sel.sum() < 10:
            continue
        b = th[sel].astype(int)
        u, inv = np.unique(b, return_inverse=True)
        n = np.bincount(inv)
        ok = n >= 5
        ax.plot((np.bincount(inv, Tc[sel]) / n)[ok], (np.bincount(inv, y[sel]) / n)[ok], ".", ms=1.6, color=col,
                alpha=0.55, rasterized=True)
    Tg = np.linspace(S["pT"].min(), S["pT"].max(), 201)
    ax.plot(Tg, np.polyval(c, Tg - 40.0), color=INK, lw=1.4)
    ax.axhline(0, color=INK2, lw=0.5)
    ax.set_title(title)
    ax.text(0.98, 0.04, f"rms {rcub['rms_hz']:.2f} → {rcub['rms_after_cubic_hz']:.2f} Hz\n"
                        f"cubic {rcub['cubic_p2p_hz']:.2f} Hz p2p", transform=ax.transAxes, ha="right", va="bottom",
            fontsize=6.3, color=INK2, bbox=dict(boxstyle="square,pad=0.15", fc="white", ec="none", alpha=0.8))
for ax in A[:, 0]:
    ax.set_ylabel("residual (Hz)")
for ax in A[-1, :]:
    ax.set_xlabel("crystal temperature (°C)")
h = [plt.Line2D([], [], ls="", marker="o", ms=4, color=HEAT, label="after heating"),
     plt.Line2D([], [], ls="", marker="o", ms=4, color=COOL, label="after cooling"),
     plt.Line2D([], [], color=INK, lw=1.4, label="cubic fitted to the residual")]
fig.legend(handles=h, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.995))
fig.savefig(os.path.join(OUT, "fig7_residual_cubics.png"), bbox_inches="tight", facecolor="white")
print("written")

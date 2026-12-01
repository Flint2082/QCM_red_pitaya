"""Figure: compensation error from using an old mount's profile, and after an in-situ trim.
python mount_fig.py <sc_cache_dir> <out_dir>"""
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "calibration_four_crystals_2026-11-19", "scripts"))
sys.argv = sys.argv[:3]
import common as C  # noqa: E402
from mount_effect import F, comp_error  # noqa: E402  (runs the tables too)

cache, out = sys.argv[1], sys.argv[2]
PM = 1e3 * C.NM_PER_HZ
MM = 1 / 25.4
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "axes.edgecolor": C.MUTED, "axes.linewidth": 0.6, "axes.labelcolor": C.INK2, "axes.titlecolor": C.INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "xtick.color": C.INK2, "ytick.color": C.INK2,
    "axes.grid": True, "grid.color": C.GRID, "grid.linewidth": 0.5, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 7, "savefig.dpi": 220,
    "lines.linewidth": 1.4,
})
fig, ax = plt.subplots(figsize=(130 * MM, 80 * MM))
dT = np.linspace(0, 20, 201)
for a, b, lab in (("SC_1 m1", "SC_1", "SC_1"), ("SC_2 m1", "SC_2", "SC_2")):
    A, B = F[a], F[b]
    col = C.COLORS[b]
    e, Tx, Ts = comp_error(A, B, 25.0, 25.0 + dT)
    ax.plot(dT, e * PM, color=col)
    ax.annotate(f"{lab}: old mount's profile", (20, e[-1] * PM), xytext=(0.5, 0), textcoords="offset fontsize",
                va="center", fontsize=7, color=C.INK)
    # in-situ trim: linear fit over a shutter-closed +10 degC change
    sel = dT <= 10
    k = np.polyfit(Tx[sel] - Ts, e[sel], 1)
    et = e - np.polyval(k, Tx - Ts)
    ax.plot(dT, et * PM, color=col, ls=(0, (4, 2)), lw=1.1)
    ax.annotate(f"{lab}: trimmed in situ", (20, et[-1] * PM), xytext=(0.5, 0), textcoords="offset fontsize",
                va="center", fontsize=7, color=C.INK2)
ax.axvspan(0, 10, color=C.GRID, alpha=0.5, lw=0)
ax.text(0.4, 0.04, "shutter-closed\ntrim range", transform=ax.get_xaxis_transform(), fontsize=6.5, color=C.INK2)
ax.axhline(0, color=C.INK2, lw=0.6)
ax.set_xlim(0, 20)
ax.set_xlabel("crystal temperature rise from the 25 °C reference (°C)")
ax.set_ylabel("compensated thickness error (pm)")
ax.set_title("Compensation error after a remount (static curves, T start exact)")
fig.savefig(os.path.join(out, "mount_fig1_error.png"), bbox_inches="tight", facecolor="white")
print("written")

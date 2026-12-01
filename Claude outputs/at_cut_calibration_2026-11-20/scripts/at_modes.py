"""AT-cut infi150307_AT_1: lower against upper temperature mode (20 Nov 2026).

Upper mode: calibrations/infi150307_AT_1/2026-11-20_0923_m1_upper (fT ~6568.1 kHz at 25 degC)
Lower mode: calibrations/infi150307_AT_1/2026-11-20_1256_m1_lower (fT ~6561.5 kHz)
Same crystal, same 13-point sequence, same mass mode. Compensation and loaders from the
four-crystal report's common.py; point fit quality and hysteresis from cal_summary's summary.json.

    python at_modes.py <upper_pickle> <work_dir> <out_dir>
<upper_pickle>: common.load_session() of the upper run (at_data.pkl); the lower run is loaded
and cached in <work_dir>.
"""
import json
import os
import pickle
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "calibration_four_crystals_2026-11-19", "scripts"))
import common as C  # noqa: E402

SESS = {"upper": "infi150307_AT_1/2026-11-20_0923_m1_upper", "lower": "infi150307_AT_1/2026-11-20_1256_m1_lower"}
up_pkl, work, out = sys.argv[1:4]
D = {"upper": pickle.load(open(up_pkl, "rb"))}
lp = os.path.join(work, "at_lower.pkl")
if os.path.exists(lp):
    D["lower"] = pickle.load(open(lp, "rb"))
else:
    C.SESSIONS["AT_lo"] = SESS["lower"]
    D["lower"] = C.load_session("AT_lo")
    pickle.dump(D["lower"], open(lp, "wb"))


def smooth(x, n):
    x = np.where(np.isfinite(x), x, np.nanmean(x))
    return np.convolve(x, np.ones(n) / n, mode="same")


def last_direction(rate, thr=0.5):
    d, cur = np.zeros_like(rate), 0.0
    for i, r in enumerate(rate):
        cur = 1.0 if r > thr else (-1.0 if r < -thr else cur)
        d[i] = cur
    return d


R = {}
for k, S in D.items():
    F = C.fit(S["pT"], S["pfM"], S["pfT"])
    pM, pT = np.poly1d(F["fM"]), np.poly1d(F["fT"])
    m = C.span_mask(S) & np.isfinite(S["fM"]) & np.isfinite(S["fT"]) & np.isfinite(S["pt100"])
    comp, Tx = C.compensate(F, S)
    unc = S["fM"] - S["pfM"][0]
    rate = np.gradient(smooth(S["pt100"], 60), S["t"]) * 60
    rate_x = np.gradient(smooth(Tx, 60), S["t"]) * 60
    still, moving = m & (np.abs(rate) < 0.05), m & (np.abs(rate) >= 0.5)
    th = (S["t"] - S["ptime"][0]) / 3600
    mm = m & np.isfinite(rate_x)
    A = np.column_stack([rate_x[mm], th[mm], np.ones(mm.sum())])
    cr, *_ = np.linalg.lstsq(A, comp[mm], rcond=None)
    rho = S["pfT"][0] / S["pfM"][0]
    g1 = lambda T: pT.deriv()(T) - rho * pM.deriv()(T)  # noqa: E731
    Tg = np.linspace(15, 65, 501)
    summ = json.load(open(os.path.join(C.CAL, SESS[k], "summary.json"), encoding="utf-8"))
    # unexplained 1 s fT steps (mode coupling): fT change minus slope * PT100 change
    dt, dP, dF = np.diff(S["t"]), np.diff(S["pt100"]), np.diff(S["fT"])
    jump = dF - pT.deriv()(S["pt100"][:-1]) * dP
    okj = m[1:] & (np.abs(dt - 1) < 0.2)
    q = m & (np.abs(rate) < 0.02)
    qq = q[1:] & q[:-1] & (np.abs(dt - 1) < 0.2)
    R[k] = {
        "fM25": float(pM(25)), "fT25": float(pT(25)), "ratio25": float(pT(25) / pM(25)),
        "dfM_dT25": float(pM.deriv()(25)), "dfT_dT25": float(pT.deriv()(25)),
        "dfT_dT25_ppm": float(pT.deriv()(25) / pT(25) * 1e6),
        "dfT_dT": {str(T): float(pT.deriv()(T)) for T in (15, 25, 35, 45, 55, 65)},
        "massfree": {str(T): float(g1(T)) for T in (15, 25, 45, 65)},
        "fT_swing": float(np.ptp(pT(Tg))), "fM_swing": float(np.ptp(pM(Tg))),
        "lever": float(np.max(np.abs(pM.deriv()(Tg) / g1(Tg)))),
        "point_rms": summ["point_rms_hz"], "loo": summ["loo_rms_hz"],
        "fT_point_rms": float(np.std(S["pfT"] - pT(S["pT"]))),
        "xtal_minus_pt100_max": float(np.max(np.abs(summ["crystal_minus_sensor_c"]))),
        "hc_crystal": summ["hysteresis_points_hz"]["crystal"], "hc_pt100": summ["hysteresis_points_hz"]["pt100_only"],
        "gaps": summ["hysteresis_gap_hz"],
        "comp_all": C.stats(comp[m]), "comp_still": C.stats(comp[still]), "comp_moving": C.stats(comp[moving]),
        "unc_p2p": float(np.ptp(unc[m])), "suppression": float(np.ptp(unc[m]) / np.ptp(comp[m])),
        "rate_coef": float(cr[0]), "drift_hz_h": float(cr[1]), "rms_after_rate": float(np.std(comp[mm] - A @ cr)),
        "noise_fT": float(np.std(dF[qq]) / np.sqrt(2)), "noise_fM": float(np.std(np.diff(S["fM"])[qq]) / np.sqrt(2)),
        "noise_T_mK": float(np.std(np.diff(Tx)[qq]) / np.sqrt(2) * 1e3),
        "ampT_pct": [float(x) for x in np.nanpercentile(S["ampT"][m], [5, 50, 95])],
        "ampM_med": float(np.nanmedian(S["ampM"][m])),
        "jumps_gt5": int((okj & (np.abs(jump) > 5)).sum()), "jump_max": float(np.max(np.abs(jump[okj]))),
        "jump_T": sorted({round(float(S["pt100"][i]), 0) for i in np.where(okj & (np.abs(jump) > 5))[0]}),
        "resid_cubic": summ.get("residual_cubic"), "run_minutes": float((S["ptime"][-1] - S["ptime"][0]) / 60),
    }
    D[k].update(_comp=comp, _Tx=Tx, _m=m, _rate=rate, _F=F, _dir=last_direction(rate))

json.dump(R, open(os.path.join(out, "at_modes.json"), "w"), indent=1)
for k in R:
    r = R[k]
    print(f"== {k}: fT25 {r['fT25']:.0f} Hz, fT/fM {r['ratio25']:.5f}; dfT/dT25 {r['dfT_dT25']:+.2f} Hz/C "
          f"({r['dfT_dT25_ppm']:+.2f} ppm); slope 15..65 " + " ".join(f"{v:+.1f}" for v in r["dfT_dT"].values()))
    print(f"   fM25 {r['fM25']:.1f}, dfM/dT25 {r['dfM_dT25']:+.2f}; mass-free {r['massfree']}; lever {r['lever']:.3f}")
    print(f"   point rms {r['point_rms']:.2f} LOO {r['loo']:.2f}; fT point rms {r['fT_point_rms']:.1f} Hz; "
          f"|crystal-PT100| max {r['xtal_minus_pt100_max']:.2f} C; H-C {r['hc_crystal']:+.2f} / PT100 {r['hc_pt100']:+.2f}; gaps {r['gaps']}")
    print(f"   comp all {r['comp_all']['rms']:.2f}/{r['comp_all']['p2p']:.1f}  still {r['comp_still']['rms']:.2f}/"
          f"{r['comp_still']['p2p']:.1f}  moving {r['comp_moving']['rms']:.2f}/{r['comp_moving']['p2p']:.1f} Hz; "
          f"supp {r['suppression']:.1f}x; rate {r['rate_coef']:+.2f} Hz per C/min, drift {r['drift_hz_h']:+.2f} Hz/h, "
          f"after {r['rms_after_rate']:.2f}")
    print(f"   noise 1 s: fT {r['noise_fT']:.3f} Hz, fM {r['noise_fM']:.4f} Hz, T {r['noise_T_mK']:.2f} mK; ampT "
          f"{[round(x) for x in r['ampT_pct']]}, ampM {r['ampM_med']:.0f}; jumps>5Hz {r['jumps_gt5']} "
          f"(max {r['jump_max']:.1f}) at T {r['jump_T']}; run {r['run_minutes']:.0f} min")

# ---------------------------------------------------------------- figure
COL = {"upper": "#2a78d6", "lower": "#eb6834"}
HEAT, COOL = "#2a78d6", "#eb6834"
MM = 1 / 25.4
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "axes.edgecolor": C.MUTED, "axes.linewidth": 0.6, "axes.labelcolor": C.INK2, "axes.titlecolor": C.INK,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "xtick.color": C.INK2, "ytick.color": C.INK2,
    "axes.grid": True, "grid.color": C.GRID, "grid.linewidth": 0.5, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 7, "savefig.dpi": 220,
    "lines.linewidth": 1.1,
})
fig, A = plt.subplots(2, 2, figsize=(175 * MM, 125 * MM))
fig.subplots_adjust(hspace=0.45, wspace=0.25)
for ax, k in zip(A[0], ("upper", "lower")):
    S = D[k]
    m = S["_m"]
    r = S["fT"] - np.polyval(S["_F"]["fT"], S["pt100"])
    for d, col, lab in ((1, HEAT, "after heating"), (-1, COOL, "after cooling")):
        sel = m & (S["_dir"] == d)
        ax.plot(S["pt100"][sel], r[sel], ".", ms=0.8, color=col, alpha=0.4, rasterized=True, label=lab)
    ax.plot(S["pT"], S["pfT"] - np.polyval(S["_F"]["fT"], S["pT"]), "o", ms=3.5, color=C.INK, mfc="white", mew=0.8,
            label="calibration points")
    ax.axhline(0, color=C.INK2, lw=0.5)
    ax.set_ylim(-110, 110)
    ax.set_xlabel("PT100 (°C)")
    ax.set_title(f"{'a' if k == 'upper' else 'b'}  {k.capitalize()} mode: f$_T$ − its cubic")
A[0, 0].set_ylabel("Hz")
A[0, 1].legend(loc="lower left", markerscale=6, fontsize=6.5)
ax = A[1, 0]
for k in ("upper", "lower"):
    S = D[k]
    m = S["_m"]
    ax.plot(S["pt100"][m], S["ampT"][m], ".", ms=0.8, color=COL[k], alpha=0.4, rasterized=True)
    ax.annotate(f"{k} mode", (63, np.nanmedian(S["ampT"][m & (S["pt100"] > 60)])), xytext=(0.5, 0),
                textcoords="offset fontsize", fontsize=7, color=C.INK, va="center")
ax.set_xlim(12, 75)
ax.set_xlabel("PT100 (°C)")
ax.set_ylabel("lock amplitude (a.u.)")
ax.set_title("c  Temperature-mode amplitude")
ax = A[1, 1]
for k in ("upper", "lower"):
    S = D[k]
    m = S["_m"]
    tm = (S["t"] - S["ptime"][0]) / 60
    ax.plot(tm[m], S["_comp"][m] * C.NM_PER_HZ * 1e3, color=COL[k], lw=0.8)
    ax.annotate(f"{k}", (tm[m][-1], S["_comp"][m][-1] * C.NM_PER_HZ * 1e3), xytext=(0.5, 0),
                textcoords="offset fontsize", fontsize=7, color=C.INK, va="center")
ax.axhline(0, color=C.INK2, lw=0.5)
ax.set_xlabel("minutes after the first point")
ax.set_ylabel("compensated thickness (pm)")
ax.set_title("d  Compensated output, own fit")
fig.savefig(os.path.join(out, "at_fig3_modes.png"), bbox_inches="tight", facecolor="white")
print("figure written")

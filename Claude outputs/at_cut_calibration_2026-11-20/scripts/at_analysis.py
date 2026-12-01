"""AT-cut calibration of 20 Nov 2026 (infi150307_AT_1, temperature mode at 6568 kHz) against the
four SC-cut crystals of 19 Nov. Reuses the loaders and compensation model of the four-crystal
report (common.py there).

    python at_analysis.py <sc_cache_dir> <out_dir>
<sc_cache_dir> holds data.pkl of the four-crystal report (the SC sessions, already loaded).
Writes <out_dir>/at_results.json and the at_*.png figures.
"""
import json
import os
import pickle
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUTROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(OUTROOT, "..", "calibration_four_crystals_2026-11-19", "scripts"))
import common as C  # noqa: E402

# the session is archived under <repo>/calibrations (common.CAL)
C.SESSIONS["AT_1"] = "infi150307_AT_1/2026-11-20_0923_m1_upper"
SC = ["SC_1", "SC_2", "SC_3", "SC_4"]

cache, out = sys.argv[1], sys.argv[2]
D = pickle.load(open(os.path.join(cache, "data.pkl"), "rb"))
D = {k: D[k] for k in SC}
at_pkl = os.path.join(out, "at_data.pkl")
if os.path.exists(at_pkl):
    D["AT_1"] = pickle.load(open(at_pkl, "rb"))
else:
    D["AT_1"] = C.load_session("AT_1")
    pickle.dump(D["AT_1"], open(at_pkl, "wb"))
KEYS = ["AT_1"] + SC


def smooth(x, n):
    return np.convolve(x, np.ones(n) / n, mode="same")


def rate_c_per_min(S, T, n=60):
    """dT/dt from a 60 s running mean, degC/min."""
    Ts = smooth(np.nan_to_num(T, nan=np.nanmean(T)), n)
    return np.gradient(Ts, S["t"]) * 60.0


R = {}
for k in KEYS:
    S = D[k]
    F = C.fit(S["pT"], S["pfM"], S["pfT"])
    m = C.span_mask(S) & np.isfinite(S["fM"]) & np.isfinite(S["fT"]) & np.isfinite(S["pt100"])
    comp, Tx = C.compensate(F, S)
    unc = S["fM"] - S["pfM"][0]
    rate = rate_c_per_min(S, S["pt100"])
    rate_x = rate_c_per_min(S, Tx)
    still = m & (np.abs(rate) < 0.05)
    moving = m & (np.abs(rate) >= 0.5)
    pM, pT = np.poly1d(F["fM"]), np.poly1d(F["fT"])
    T25 = 25.0
    rho = S["pfT"][0] / S["pfM"][0]
    g1 = lambda T: pT.deriv()(T) - rho * pM.deriv()(T)  # noqa: E731
    # regression of the compensated shift on the crystal's dT/dt (plus a drift term)
    mm = m & np.isfinite(rate_x)
    th = (S["t"][mm] - S["t"][mm][0]) / 3600
    A = np.column_stack([rate_x[mm], th, np.ones(mm.sum())])
    cr, *_ = np.linalg.lstsq(A, comp[mm], rcond=None)
    resid = comp[mm] - A @ cr
    r = {
        "n_points": int(len(S["pT"])),
        "T_range": [float(S["pT"].min()), float(S["pT"].max())],
        "fM25": float(pM(T25)), "fT25": float(pT(T25)), "ratio25": float(pT(T25) / pM(T25)),
        "dfM_dT25": float(pM.deriv()(T25)), "dfT_dT25": float(pT.deriv()(T25)),
        "dfT_dT25_ppm": float(pT.deriv()(T25) / pT(T25) * 1e6), "dfM_dT25_ppm": float(pM.deriv()(T25) / pM(T25) * 1e6),
        "massfree_slope25": float(g1(T25)), "massfree_slope60": float(g1(60.0)),
        # Hz of compensated fM per Hz of fT disturbance, worst case over 15-65 degC
        "fM_err_per_fT_hz": float(np.max(np.abs([pM.deriv()(T) / g1(T) for T in np.linspace(15, 65, 51)]))),
        "fM_swing_15_65": float(np.ptp(pM(np.linspace(15, 65, 501)))),
        "fT_swing_15_65": float(np.ptp(pT(np.linspace(15, 65, 501)))),
        "point_rms": float(np.std(S["pfM"] - pM(S["pT"]))),
        "fT_point_rms": float(np.std(S["pfT"] - pT(S["pT"]))),
        "comp_all": C.stats(comp[m]), "unc_all": C.stats(unc[m]),
        "comp_still": C.stats(comp[still]), "comp_moving": C.stats(comp[moving]),
        "still_frac": float(still.sum() / m.sum()), "moving_frac": float(moving.sum() / m.sum()),
        "suppression": float(np.ptp(unc[m]) / np.ptp(comp[m])),
        "rate_coef_hz_per_c_min": float(cr[0]), "drift_hz_h": float(cr[1]), "rms_after_rate": float(np.std(resid)),
        "max_rate": float(np.nanmax(np.abs(rate[m]))),
        "ampT": [float(np.nanpercentile(S["ampT"][m], 5)), float(np.nanpercentile(S["ampT"][m], 95))],
        "ampM": [float(np.nanpercentile(S["ampM"][m], 5)), float(np.nanpercentile(S["ampM"][m], 95))],
    }
    # noise: 10 s std of the crystal temperature and of fM on the quietest 10 min
    w = 300
    best = None
    tt = S["t"]
    idx = np.where(still)[0]
    for i0 in idx[::120]:
        sel = (tt >= tt[i0]) & (tt < tt[i0] + w) & still
        if sel.sum() < 250:
            continue
        x = Tx[sel] - np.polyval(np.polyfit(tt[sel] - tt[i0], Tx[sel], 1), tt[sel] - tt[i0])
        y = S["fM"][sel] - np.polyval(np.polyfit(tt[sel] - tt[i0], S["fM"][sel], 1), tt[sel] - tt[i0])
        z = S["fT"][sel] - np.polyval(np.polyfit(tt[sel] - tt[i0], S["fT"][sel], 1), tt[sel] - tt[i0])
        if best is None or np.std(x) < best[0]:
            best = (float(np.std(x)), float(np.std(y)), float(np.std(z)))
    best = best or (np.nan, np.nan, np.nan)
    r["noise_1s"] = {"Tx_mK": best[0] * 1e3, "fM_hz": best[1], "fT_hz": best[2]}
    # temperature-mode and mass-mode offset from the fit at the PT100, before each point
    d, _ = C.directions(S["pT"])
    rT = S["fT"] - pT(S["pt100"])
    rM = S["fM"] - pM(S["pt100"])
    tb = np.arange(-4.5, 0.01, 0.25)
    tr = {}
    for sign, name in ((1, "heating"), (-1, "cooling")):
        cT, cM, cC = [], [], []
        for i, (tp, TT) in enumerate(zip(S["ptime"], S["pT"])):
            if d[i] != sign:
                continue
            yT, yM = [], []
            for b in tb:
                ww = (tt > tp + b * 60 - 7.5) & (tt <= tp + b * 60 + 7.5) & (np.abs(S["pt100"] - TT) < 0.6)
                yT.append(np.mean(rT[ww]) if ww.sum() > 8 else np.nan)
                yM.append(np.mean(rM[ww]) if ww.sum() > 8 else np.nan)
            cT.append(yT); cM.append(yM); cC.append(pT.deriv()(TT))
        cT, cM = np.array(cT), np.array(cM)
        tr[name] = {"t_min": tb.tolist(), "fT_hz": np.nanmean(cT, 0).tolist(), "fM_hz": np.nanmean(cM, 0).tolist(),
                    "fT_mK": (np.nanmean(cT / np.array(cC)[:, None], 0) * 1e3).tolist()}
    r["transient"] = tr
    R[k] = r
    R[k]["_series"] = None
    D[k]["_comp"], D[k]["_Tx"], D[k]["_rate_x"], D[k]["_m"] = comp, Tx, rate_x, m
    D[k]["_F"] = F

json.dump({k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in R.items()},
          open(os.path.join(out, "at_results.json"), "w"), indent=1)
pickle.dump({k: {x: D[k][x] for x in ("t", "pt100", "fM", "fT", "ampT", "ampM", "pT", "pfM", "pfT", "ptime",
                                     "_comp", "_Tx", "_rate_x", "_m", "_F")} for k in KEYS},
            open(os.path.join(out, "at_series.pkl"), "wb"))

for k in KEYS:
    r = R[k]
    print(f"== {k}")
    print(f"  f25 {r['fM25']:.0f} / {r['fT25']:.0f}  ratio {r['ratio25']:.5f}")
    print(f"  dfM/dT25 {r['dfM_dT25']:+.2f} Hz/C ({r['dfM_dT25_ppm']:+.2f} ppm)  dfT/dT25 {r['dfT_dT25']:+.1f} Hz/C "
          f"({r['dfT_dT25_ppm']:+.1f} ppm)  mass-free slope {r['massfree_slope25']:+.1f} / {r['massfree_slope60']:+.1f}")
    print(f"  swing 15-65: fM {r['fM_swing_15_65']:.1f} Hz, fT {r['fT_swing_15_65']:.0f} Hz;  fM err per Hz of fT "
          f"{r['fM_err_per_fT_hz']:.3f}")
    print(f"  point rms fM {r['point_rms']:.2f} Hz, fT {r['fT_point_rms']:.2f} Hz")
    ca, cs_, cmv = r["comp_all"], r["comp_still"], r["comp_moving"]
    print(f"  comp all rms {ca['rms']:.2f} p2p {ca['p2p']:.1f} Hz | still rms {cs_['rms']:.2f} p2p {cs_['p2p']:.1f} "
          f"({r['still_frac']:.0%}) | moving rms {cmv['rms']:.2f} p2p {cmv['p2p']:.1f} ({r['moving_frac']:.0%})")
    print(f"  uncomp p2p {r['unc_all']['p2p']:.1f} Hz, suppression {r['suppression']:.1f}x; rate coef "
          f"{r['rate_coef_hz_per_c_min']:+.3f} Hz per C/min (max rate {r['max_rate']:.1f}), drift {r['drift_hz_h']:+.2f} "
          f"Hz/h, rms after {r['rms_after_rate']:.2f}")
    print(f"  noise 1s: Tx {r['noise_1s']['Tx_mK']:.2f} mK, fM {r['noise_1s']['fM_hz']:.3f}, fT {r['noise_1s']['fT_hz']:.3f} Hz;"
          f" ampT {r['ampT'][0]:.0f}-{r['ampT'][1]:.0f}, ampM {r['ampM'][0]:.0f}-{r['ampM'][1]:.0f}")
    for name in ("heating", "cooling"):
        t = r["transient"][name]
        i4, i1, i0 = 2, -5, -1
        print(f"  {name}: fT off fit at -4/-1/0 min: {t['fT_hz'][i4]:+.1f}/{t['fT_hz'][i1]:+.1f}/{t['fT_hz'][i0]:+.1f} Hz"
              f" = {t['fT_mK'][i4]:+.0f}/{t['fT_mK'][i1]:+.0f}/{t['fT_mK'][i0]:+.0f} mK;  fM {t['fM_hz'][i4]:+.2f}/"
              f"{t['fM_hz'][i1]:+.2f}/{t['fM_hz'][i0]:+.2f} Hz")

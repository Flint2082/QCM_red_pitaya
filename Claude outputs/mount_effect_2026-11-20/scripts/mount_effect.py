"""How much does a different mount spoil the compensation? (20 Nov 2026)

Static model built from the calibration fits, so run noise and the rig's transients stay out:
a crystal whose true curves are mount B's (fM_B(T), fT_B(T)) is compensated with the profile
fitted on mount A. The reference is taken at T0, the crystal then sits at T0 + dT, and the
compensated shift should be zero. Its value is the error.

The measured mount changes are the two remounts: SC_1 13 Nov (m1) -> 19 Nov (m2) and
SC_2 17 Nov (m1) -> 18 Nov (m2, reduced contact pressure). Each is used both ways.

T start: "exact" = the reference temperature is known (PT100, or typed in correctly);
"crystal" = taken from the crystal itself with profile A (absolute_temperature: fT - rho*fM,
rho = fT_0/fM_0), as a production unit without a PT100 would.

In-situ fix: a shutter-closed temperature change of the crystal in the chamber (no deposit,
so the true shift is zero). Fit a polynomial in the instrument's own temperature to the
compensated output over that excursion and subtract it.

    python mount_effect.py <sc_cache_dir> <out_dir>
"""
import json
import os
import pickle
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "calibration_four_crystals_2026-11-19", "scripts"))
import common as C  # noqa: E402

cache, out = sys.argv[1], sys.argv[2]
D = pickle.load(open(os.path.join(cache, "data.pkl"), "rb"))
F = {k: C.fit(D[k]["pT"], D[k]["pfM"], D[k]["pfT"]) for k in D}
PM = 1e3 * C.NM_PER_HZ  # pm per Hz

PAIRS = [("SC_1 m1", "SC_1"), ("SC_1", "SC_1 m1"), ("SC_2 m1", "SC_2"), ("SC_2", "SC_2 m1")]
NAME = {"SC_1 m1": "SC_1 m1", "SC_1": "SC_1 m2", "SC_2 m1": "SC_2 m1", "SC_2": "SC_2 m2"}


def absolute_T(P, fM, fT, near=25.0):
    rho = P["fT"][-1] / P["fM"][-1]
    g = np.poly1d(C.nc(P["fT"]) - rho * C.nc(P["fM"]))
    y = fT - rho * fM
    T = near
    for _ in range(60):
        T = T - (g(T) - y) / g.deriv()(T)
    return float(T)


def comp_error(A, B, T0, T, tstart="exact"):
    """Compensated shift (Hz) of a crystal with mount-B curves, compensated with profile A."""
    T = np.atleast_1d(np.asarray(T, float))
    fMB, fTB = np.polyval(B["fM"], T), np.polyval(B["fT"], T)
    fM_s, fT_s = np.polyval(B["fM"], T0), np.polyval(B["fT"], T0)
    Ts = T0 if tstart == "exact" else absolute_T(A, fM_s, fT_s)
    Tx = C.solve_T(A, fMB, fTB, fM_s, fT_s, Ts, T)
    pM = C.nc(A["fM"])
    return fMB - (np.polyval(pM, Tx) - np.polyval(pM, Ts)) - fM_s, Tx, Ts


def worst(A, B, T0, dTmax, tstart="exact"):
    T = np.linspace(T0, T0 + dTmax, 201)
    e, _, _ = comp_error(A, B, T0, T, tstart)
    return float(np.max(np.abs(e)))


R = {"pairs": {}, "excursions": [5, 10, 20], "T0s": [20, 25, 30, 40]}
print("Error (Hz, max over the excursion) when compensating mount B with mount A's profile")
for a, b in PAIRS:
    A, B = F[a], F[b]
    row = {}
    for T0 in R["T0s"]:
        for dT in R["excursions"]:
            if T0 + dT > 65:
                continue
            row[f"{T0}+{dT}"] = {
                "exact": worst(A, B, T0, dT, "exact"),
                "crystal": worst(A, B, T0, dT, "crystal"),
                "only_fM_changed": worst({"fM": A["fM"], "fT": B["fT"]}, B, T0, dT, "exact"),
                "only_fT_changed": worst({"fM": B["fM"], "fT": A["fT"]}, B, T0, dT, "exact"),
                "uncompensated": float(np.max(np.abs(np.polyval(B["fM"], np.linspace(T0, T0 + dT, 201))
                                                     - np.polyval(B["fM"], T0)))),
            }
    # T start error from the crystal thermometer at a few T0
    row["tstart_err_c"] = {str(T0): absolute_T(A, np.polyval(B["fM"], T0), np.polyval(B["fT"], T0)) - T0
                           for T0 in R["T0s"]}
    R["pairs"][f"{NAME[a]} -> {NAME[b]}"] = row
    print(f"\n== profile {NAME[a]} used on mount {NAME[b]}   (T start from crystal off by "
          + ", ".join(f"{v:+.2f}" for v in row["tstart_err_c"].values()) + " degC at T0 = 20/25/30/40)")
    print(f"   {'T0+dT':>7s} {'exact':>7s} {'crystal':>8s} {'fM only':>8s} {'fT only':>8s} {'uncomp':>7s}")
    for key, v in row.items():
        if key == "tstart_err_c":
            continue
        print(f"   {key:>7s} {v['exact']:7.2f} {v['crystal']:8.2f} {v['only_fM_changed']:8.2f} "
              f"{v['only_fT_changed']:8.2f} {v['uncompensated']:7.1f}")

# In-situ fix: a shutter-closed excursion T0 .. T0+dTcal; fit poly(deg) of the compensated
# output against the instrument's T; check inside and beyond the excursion.
print("\nShutter-closed in-situ correction (T0 = 25, T start exact): max |error| Hz after correction")
fix = {}
for a, b in PAIRS:
    A, B = F[a], F[b]
    fix[f"{NAME[a]} -> {NAME[b]}"] = {}
    for dTcal in (5, 10, 20):
        Tc = np.linspace(25, 25 + dTcal, 101)
        e, Tx, Ts = comp_error(A, B, 25, Tc)
        res = {}
        for deg in (1, 2):
            c = np.polyfit(Tx - Ts, e, deg)
            for span in (dTcal, 20, 40):
                Tt = np.linspace(25, 25 + span, 201)
                et, Txt, _ = comp_error(A, B, 25, Tt)
                res[f"deg{deg}_to+{span}"] = float(np.max(np.abs(et - np.polyval(c, Txt - Ts))))
        fix[f"{NAME[a]} -> {NAME[b]}"][f"cal+{dTcal}"] = res
        print(f"  {NAME[a]:>8s} -> {NAME[b]:8s} ramp +{dTcal:2d}: "
              + "  ".join(f"{k} {v:5.2f}" for k, v in res.items()))
R["insitu_fix"] = fix

# Reference: what the crystal's own calibration leaves (measured, whole 15-65 degC run)
own = json.load(open(os.path.join(cache, "results.json"), encoding="utf-8"))
R["own_fit_rms_hz"] = {k: own["per"][k]["comp_rms"] if "comp_rms" in own["per"][k] else None for k in own["per"]}
json.dump(R, open(os.path.join(out, "mount_effect.json"), "w"), indent=1)
print("\npm per Hz:", round(PM, 2))

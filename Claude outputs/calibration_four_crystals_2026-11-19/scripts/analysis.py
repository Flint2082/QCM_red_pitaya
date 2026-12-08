"""All numbers of the four-crystal report. Usage: python analysis.py <cache_dir>

Writes <cache_dir>/data.pkl (the six sessions, 1 s, clock-corrected) and
<cache_dir>/results.json (every number the PDF quotes)."""
import itertools
import json
import os
import pickle
import sys

import numpy as np

from common import (FOUR, NM_PER_HZ, SESSIONS, compensate, cs, directions, fit, load_session, nc, span_mask,
                    stats)

CACHE = sys.argv[1]
os.makedirs(CACHE, exist_ok=True)
D = {k: load_session(k) for k in SESSIONS}
pickle.dump(D, open(os.path.join(CACHE, "data.pkl"), "wb"))
F = {k: fit(D[k]["pT"], D[k]["pfM"], D[k]["pfT"]) for k in D}
R = {"sessions": {k: SESSIONS[k] for k in SESSIONS}}


def ev(prof, k):
    c, _ = compensate(prof, D[k])
    return stats(c[span_mask(D[k])])


def house(keys):
    return {m: np.mean([nc(F[k][m]) for k in keys], axis=0) for m in ("fM", "fT")}


def corrected(base, S, idx, deg):
    """base curves plus a polynomial of degree deg in T for each mode, through the chosen points."""
    out = {}
    for m in ("fM", "fT"):
        y = S["p" + m][idx] - np.polyval(base[m], S["pT"][idx])
        c = np.polyfit(S["pT"][idx], y, deg)
        out[m] = base[m] + np.r_[np.zeros(4 - len(c)), c]
    return out


def pick(S, temps):
    """First recorded point at each setpoint (the sequence visits 25 three times and the rest once)."""
    return np.array([np.flatnonzero(np.abs(S["pT"] - x) < 1)[0] for x in temps])


# ---------------------------------------------------------------- per crystal
per = {}
for k in D:
    S, p, sm = D[k], F[k], D[k]["summary"]
    m = span_mask(S)
    comp, Tx = compensate(p, S)
    unc = S["fM"] - S["pfM"][0]
    dM, dT = np.polyder(p["fM"]), np.polyder(p["fT"])
    turn = [float(x.real) for x in np.roots(dM) if abs(x.imag) < 1e-9 and 0 < x.real < 100]
    # time drift: fM = cubic(PT100) + k*t over the points
    th = (S["ptime"] - S["ptime"].mean()) / 3600
    X = np.column_stack([S["pT"] ** 3, S["pT"] ** 2, S["pT"], np.ones_like(th), th])
    cd, *_ = np.linalg.lstsq(X, S["pfM"], rcond=None)
    r_pt = S["pfM"] - np.polyval(np.polyfit(S["pT"], S["pfM"], 3), S["pT"])
    sq = os.path.join(S["dir"], "sequence.json")
    seq = json.load(open(sq, encoding="utf-8"))["config"] if os.path.exists(sq) else {"steps": []}
    soak = [s for s in seq["steps"] if s["kind"] == "soak"]
    amp = {}
    for TT in (15, 25, 45, 65):
        w = np.abs(S["pt100"] - TT) < 1
        amp[TT] = float(np.nanmedian(S["ampT"][w]))
    cs_ = stats(comp[m])
    us = stats(unc[m])
    per[k] = {
        "crystal": S["meta"]["crystal"], "mount": S["meta"]["mount"], "run": S["meta"]["run"],
        "start": S["meta"]["start_utc"], "first_point": float(S["ptime"][0]), "last_point": float(S["ptime"][-1]),
        "t0": float(S["t"][0]), "t1": float(S["t"][-1]),
        "soak": (f"{soak[0]['setpoint']:.0f} °C, {soak[0]['minutes']:.0f} min" if soak else "none"),
        "n": int(len(S["pT"])), "Tmin": float(S["pT"].min()), "Tmax": float(S["pT"].max()),
        "point_rms": sm["point_rms_hz"], "loo_rms": sm["loo_rms_hz"],
        "point_rms_pt100": float(np.std(r_pt)),
        "hc_crystal": sm["hysteresis_points_hz"]["crystal"], "hc_pt100": sm["hysteresis_points_hz"]["pt100_only"],
        "gaps": sm["hysteresis_gap_hz"], "rate_term": sm["rate_term_hz_per_c_per_min"],
        "ref25_spread": sm["ref25_spread_hz"],
        "drift_hz_h": float(cd[4]), "rms_with_drift": float(np.std(S["pfM"] - X @ cd)),
        "comp_rms_hz": cs_["rms"], "comp_p2p_hz": cs_["p2p"],
        "comp_rms_nm": cs_["rms"] * NM_PER_HZ, "comp_p2p_nm": cs_["p2p"] * NM_PER_HZ,
        "uncomp_p2p_hz": us["p2p"], "uncomp_p2p_nm": us["p2p"] * NM_PER_HZ,
        "suppression": us["p2p"] / cs_["p2p"],
        "fM25": float(np.polyval(p["fM"], 25)), "fT25": float(np.polyval(p["fT"], 25)),
        "ratio25": float(np.polyval(p["fT"], 25) / np.polyval(p["fM"], 25)),
        "dfM_dT": {T: float(np.polyval(dM, T)) for T in (15, 25, 40, 65)},
        "dfT_dT": {T: float(np.polyval(dT, T)) for T in (15, 25, 40, 65)},
        "turnover": turn[0] if turn else None, "ampT": amp,
        "die": [float(np.nanmin(S["die"])), float(np.nanmax(S["die"]))],
        "crystal_minus_pt100_max": float(np.max(np.abs(np.array(sm["crystal_minus_sensor_c"])))),
        "coefficients": sm["coefficients"],
    }
R["per"] = per

# ---------------------------------------------------------------- soak drift
R["soak_drift"] = {}
for k in FOUR:
    S = D[k]
    w60 = (np.abs(S["pt100"] - 60) < 0.3) & (S["t"] < S["ptime"][0])
    if w60.sum() < 600:
        continue
    tt, ff = S["t"][w60], S["fM"][w60]
    out = []
    for a in np.arange(tt[0], tt[-1] - 299, 300):
        w = (tt >= a) & (tt < a + 300)
        out.append(float(np.polyfit(tt[w], ff[w], 1)[0] * 60))
    R["soak_drift"][k] = out

# ---------------------------------------------------------------- cross application
keys = list(D)
R["cross"] = {a: {b: ev(F[a], b) for b in keys} for a in keys}

# ---------------------------------------------------------------- shapes against the house curve
H4 = house(FOUR)
Tg = np.linspace(15, 65, 101)
R["shape"] = {}
for k in keys:
    R["shape"][k] = {}
    for m in ("fM", "fT"):
        d = np.polyval(nc(F[k][m]), Tg) - np.polyval(H4[m], Tg)
        r1 = d - np.polyval(np.polyfit(Tg, d, 1), Tg)
        r2 = d - np.polyval(np.polyfit(Tg, d, 2), Tg)
        R["shape"][k][m] = {"lin_p2p": float(np.ptp(r1)), "lin_rms": float(np.std(r1)), "quad_p2p": float(np.ptp(r2))}

# ---------------------------------------------------------------- generality schemes (held-out house)
SCHEMES = [
    ("own", "Own calibration, 13 points"),
    ("own5", "Own cubic, 5 points (15, 25, 45, 55, 65 °C)"),
    ("own4", "Own cubic, 4 points (15, 25, 45, 65 °C)"),
    ("hq3", "House + quadratic from 3 points (15, 40, 65 °C)"),
    ("hl2", "House + linear from 2 points (15, 65 °C)"),
    ("house", "House curve as it is"),
    ("hMlin_ownT", "House fM + linear (15, 65 °C), own fT"),
    ("ownM_hTlin", "Own fM, house fT + linear (15, 65 °C)"),
    ("best_other", "Best other crystal's calibration"),
]
R["schemes"] = {"labels": dict(SCHEMES), "values": {}}
for k in FOUR:
    S = D[k]
    H = house([o for o in FOUR if o != k])
    i2, i3 = pick(S, [15, 65]), pick(S, [15, 40, 65])
    i4, i5 = pick(S, [25, 15, 45, 65]), pick(S, [25, 15, 45, 55, 65])
    Hl = corrected(H, S, i2, 1)
    profs = {
        "own": F[k],
        "own5": fit(S["pT"][i5], S["pfM"][i5], S["pfT"][i5]),
        "own4": fit(S["pT"][i4], S["pfM"][i4], S["pfT"][i4]),
        "hq3": corrected(H, S, i3, 2),
        "hl2": Hl,
        "house": H,
        "hMlin_ownT": {"fM": Hl["fM"], "fT": F[k]["fT"]},
        "ownM_hTlin": {"fM": F[k]["fM"], "fT": Hl["fT"]},
    }
    vals = {name: ev(p, k) for name, p in profs.items()}
    others = {o: R["cross"][o][k] for o in FOUR if o != k}
    bo = min(others, key=lambda o: others[o]["rms"])
    vals["best_other"] = dict(others[bo], which=bo)
    unc = per[k]["uncomp_p2p_hz"]
    for v in vals.values():
        v["suppression"] = unc / v["p2p"]
        v["rms_nm"] = v["rms"] * NM_PER_HZ
    R["schemes"]["values"][k] = vals

# ---------------------------------------------------------------- point subsets (own cubic) spanning both ends
R["subsets"] = {}
for k in FOUR:
    S = D[k]
    n = len(S["pT"])
    R["subsets"][k] = {}
    for size in (4, 5):
        v = []
        for sub in itertools.combinations(range(n), size):
            idx = np.array(sub)
            Ts = S["pT"][idx]
            if Ts.min() > 16 or Ts.max() < 64 or len(set(np.round(Ts / 5))) < size:
                continue
            v.append(ev(fit(Ts, S["pfM"][idx], S["pfT"][idx]), k)["rms"])
        v = np.array(v)
        R["subsets"][k][size] = {"n": int(len(v)), "min": float(v.min()), "median": float(np.median(v)),
                                 "p90": float(np.percentile(v, 90)), "max": float(v.max())}

# ---------------------------------------------------------------- lock aim with a house ratio
ratios = np.array([per[k]["ratio25"] for k in FOUR])
R["ratio"] = {"mean": float(ratios.mean()),
              "miss_hz": {k: float((per[k]["ratio25"] - ratios.mean()) * per[k]["fM25"]) for k in FOUR},
              "spread_hz": float(np.ptp(ratios) * np.mean([per[k]["fM25"] for k in FOUR]))}

json.dump(R, open(os.path.join(CACHE, "results.json"), "w", encoding="utf-8"), indent=1, default=float)

# ---------------------------------------------------------------- print
print("per crystal")
for k in keys:
    q = per[k]
    print(f"{k:8s} soak {q['soak']:14s} rms {q['point_rms']:.2f} loo {q['loo_rms']:.2f} H-C {q['hc_crystal']:+.2f}/"
          f"{q['hc_pt100']:+.2f} drift {q['drift_hz_h']:+.2f} Hz/h comp {q['comp_rms_hz']:.2f} Hz {q['comp_rms_nm']:.4f} nm "
          f"p2p {q['comp_p2p_nm']:.3f} nm uncomp {q['uncomp_p2p_nm']:.2f} nm supp {q['suppression']:.0f}x "
          f"dfM/dT25 {q['dfM_dT'][25]:.2f} turn {q['turnover']:.1f} dfT/dT {[round(q['dfT_dT'][T]) for T in (15, 25, 40, 65)]}"
          f" ampT {[round(q['ampT'][T]) for T in (15, 25, 45, 65)]}")
print("soak drift", {k: [round(x, 3) for x in v] for k, v in R["soak_drift"].items()})
print("schemes (rms Hz / p2p Hz / suppression)")
for name, lab in SCHEMES:
    print(f"{lab:48s}" + "".join(f"{R['schemes']['values'][k][name]['rms']:7.2f}/{R['schemes']['values'][k][name]['p2p']:5.1f}/{R['schemes']['values'][k][name]['suppression']:4.0f}x" for k in FOUR))
print("best other", {k: R["schemes"]["values"][k]["best_other"]["which"] for k in FOUR})
print("subsets", json.dumps(R["subsets"], indent=None))
print("ratio", R["ratio"])

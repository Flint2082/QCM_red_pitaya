"""Shared loading for the 17 Nov calibration-run analysis."""
import json, os
import numpy as np

SP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(SP, "cal17")
REF_C, TEMPCO = 45.0, 0.25

def profile(name="infi2439_SC_2_20261117_high_B_mode"):
    return json.load(open(os.path.join(D, name + ".json"), encoding="utf-8-sig"))

def cub(p, key):
    """numpy poly (highest first) for fM or fT, absolute."""
    return np.array([p[key + "_3"], p[key + "_2"], p[key + "_1"], p[key + "_0"]])

def points():
    P = json.load(open(os.path.join(D, "points.json"), encoding="utf-8-sig"))["points"]
    out = []
    for q in P:
        s = 1 + TEMPCO * (q["board_c"] - REF_C) * 1e-6
        q = dict(q, fMc=q["fM"] / s, fTc=q["fT"] / s)
        out.append(q)
    return out

def run(thin=10):
    z = np.load(os.path.join(D, "run.npz"))
    n = len(z["timestamp_s"]) // thin * thin
    def m(k):
        return np.nanmean(z[k][:n].reshape(-1, thin), axis=1)
    d = {k: m(k) for k in ["timestamp_s", "freq_mass_hz", "freq_temp_hz", "pt100_c", "zynq_die_c",
                            "clock_ppm", "amp_mass", "amp_temp", "temperature_c", "comp_mass_freq_hz"]}
    s = 1 + d["clock_ppm"] * 1e-6
    d["fMc"], d["fTc"] = d["freq_mass_hz"] / s, d["freq_temp_hz"] / s
    d["t0"] = z["timestamp_s"][0]
    d["tmin"] = (d["timestamp_s"] - d["t0"]) / 60
    return d

def crystal_T(p, fM, fT, near=25.0):
    """Mass-free absolute temperature as in TempCompAlgorithm.absolute_temperature, vectorised by Newton."""
    rho = p["fT_0"] / p["fM_0"]
    g = np.poly1d(cub(p, "fT")[:3].tolist() + [0]) - rho * np.poly1d(cub(p, "fM")[:3].tolist() + [0])
    y = np.asarray(fT) - rho * np.asarray(fM)
    T = np.full_like(y, near, dtype=float)
    dg = g.deriv()
    for _ in range(30):
        T = T - (g(T) - y) / dg(T)
    return T

def resid(p, fM, fT):
    T = crystal_T(p, fM, fT)
    return T, np.asarray(fM) - np.polyval(cub(p, "fM"), T)

OLD = os.path.normpath(os.path.join(SP, "..", "..", "de675d8b-cb23-4c12-955a-3507e26873e1", "scratchpad"))

"""Shared loaders and the compensation model for the four-crystal report (19 Nov 2026).

Reads the archive under <repo>/calibrations with the same functions as
tools/cal_summary.py (1 s means of locked samples, board-clock correction at
0.25 ppm/degC with an 8 min lag, recorded points clock-corrected from their
board_c), so every number here is on the same footing as summary.csv.

Run with the analysis venv (numpy, scipy, matplotlib, reportlab):
    python analysis.py <cache_dir>
    python figs.py <cache_dir> <out_dir>
    python build_pdf.py <cache_dir> <out_dir>
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "tools"))
import cal_summary as cs  # noqa: E402
from domain.clock_correction import ClockCorrection  # noqa: E402  (cal_summary put src/ on the path)

CAL = os.path.join(REPO, "calibrations")
TEMPCO, LAG = 0.25, 480.0
DENS = 12020.0                                   # kg/m^3, the runs' mat_dens
NM_PER_HZ = cs.HZ_TO_NM_PER_DENSITY / DENS       # 0.01107 nm per Hz

# The four crystals as they are mounted now, and two earlier mounts for the remount comparison.
SESSIONS = {
    "SC_1": "infi2439_SC_1/2026-11-19_0905_m2_upper",
    "SC_2": "infi2439_SC_2/2026-11-18_1346_m2_upper",
    "SC_3": "infi2439_SC_3/2026-11-19_1117_m1_upper",
    "SC_4": "infi2439_SC_4/2026-11-19_1331_m1_upper",
    "SC_1 m1": "infi2439_SC_1/2026-11-13_1734_m1_upper",
    "SC_2 m1": "infi2439_SC_2/2026-11-17_1514_m1_upper",
}
FOUR = ["SC_1", "SC_2", "SC_3", "SC_4"]
# Categorical slots 1-4 of the dataviz reference palette (light mode); an earlier
# mount of a crystal keeps that crystal's hue and is drawn dashed.
COLORS = {"SC_1": "#2a78d6", "SC_2": "#eb6834", "SC_3": "#1baf7a", "SC_4": "#eda100",
          "SC_1 m1": "#2a78d6", "SC_2 m1": "#eb6834"}
INK, INK2, MUTED, GRID, SURF = "#0b0b0b", "#52514e", "#8a8984", "#e4e3dd", "#fcfcfb"


def load_session(key):
    """Log (1 s, clock-corrected) and recorded points of one session."""
    sdir = os.path.join(CAL, SESSIONS[key])
    L = cs.load_log(os.path.join(sdir, "run.csv.gz"))
    board = cs.clock(L["t"], L["zynq_die_c"], TEMPCO, LAG)
    cc = ClockCorrection(TEMPCO, LAG)
    scale = 1.0 + np.array([cc.ppm_at(b) if np.isfinite(b) else 0.0 for b in board]) * 1e-6
    pts = json.load(open(os.path.join(sdir, "points.json"), encoding="utf-8"))["points"]
    P = sorted(cs.corrected_points(pts, L, board, TEMPCO, LAG), key=lambda q: q["time"])
    meta = json.load(open(os.path.join(sdir, "session.json"), encoding="utf-8"))
    summ = json.load(open(os.path.join(sdir, "summary.json"), encoding="utf-8"))
    return {
        "key": key, "dir": sdir, "meta": meta, "summary": summ,
        "t": L["t"], "pt100": L["pt100_c"], "die": L["zynq_die_c"], "board": board,
        "fM": L["freq_mass_hz"] / scale, "fT": L["freq_temp_hz"] / scale,
        "ampM": L["amp_mass"], "ampT": L["amp_temp"],
        "pT": np.array([q["temperature"] for q in P]), "pfM": np.array([q["fMc"] for q in P]),
        "pfT": np.array([q["fTc"] for q in P]), "ptime": np.array([q["time"] for q in P]),
        "pid": [q.get("id") for q in P],
    }


def fit(T, fM, fT, deg=3):
    """Cubic (or other degree) fits through the points: highest power first, as np.polyfit."""
    return {"fM": np.polyfit(T, fM, deg), "fT": np.polyfit(T, fT, deg)}


def nc(c):
    """Polynomial without its constant (the compensation never uses it)."""
    c = np.array(c, float).copy()
    c[-1] = 0.0
    return c


def solve_T(prof, fM, fT, fM_s, fT_s, T_s, guess):
    """The temperature TempCompAlgorithm.FreqToTemp solves: the mass-free combination
    fT - rho*fM, rho = fT_s/fM_s, relative to the reference, mapped through the
    profile's cubics without their constants. Newton from `guess` (the PT100),
    which lands on the root nearest the true temperature as the instrument's
    continuous tracking does."""
    pM, pT = nc(prof["fM"]), nc(prof["fT"])
    rho = fT_s / fM_s
    g = np.poly1d(pT - rho * pM)
    dg = g.deriv()
    y = g(T_s) + (np.asarray(fT, float) - rho * np.asarray(fM, float)) - (fT_s - rho * fM_s)
    T = np.where(np.isfinite(guess), guess, T_s).astype(float)
    for _ in range(50):
        T = T - (g(T) - y) / dg(T)
    return T


def compensate(prof, S, ref=0):
    """Compensated mass-frequency shift (Hz) over the whole log of session S with
    profile prof, the reference at recorded point `ref` with the PT100 there as
    T start (the archive's refit convention). Returns (shift, T_solved)."""
    fM_s, fT_s, T_s = S["pfM"][ref], S["pfT"][ref], S["pT"][ref]
    T = solve_T(prof, S["fM"], S["fT"], fM_s, fT_s, T_s, S["pt100"])
    pM = nc(prof["fM"])
    comp = S["fM"] - (np.polyval(pM, T) - np.polyval(pM, T_s)) - fM_s
    return comp, T


def compensate_points(prof, S, ref=0):
    fM_s, fT_s, T_s = S["pfM"][ref], S["pfT"][ref], S["pT"][ref]
    T = solve_T(prof, S["pfM"], S["pfT"], fM_s, fT_s, T_s, S["pT"])
    pM = nc(prof["fM"])
    return S["pfM"] - (np.polyval(pM, T) - np.polyval(pM, T_s)) - fM_s, T


def span_mask(S):
    return (S["t"] >= S["ptime"][0] - cs.POINT_WINDOW_S) & (S["t"] <= S["ptime"][-1])


def stats(x):
    x = x[np.isfinite(x)]
    return {"rms": float(np.std(x)), "p2p": float(np.ptp(x)), "maxabs": float(np.max(np.abs(x)))}


def directions(T):
    return cs.directions(list(T))

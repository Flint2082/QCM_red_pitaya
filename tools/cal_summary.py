#!/usr/bin/env python3
"""Summarise archived calibration sessions (see cal_archive.py), the same way
for every crystal, so the sessions can be compared.

    python tools/cal_summary.py                    # every session under calibrations/
    python tools/cal_summary.py calibrations/infi2439_SC_2/2026-11-17_1514_m1_upper --plot

For each session it writes <session>/summary.json (and loop.png with --plot),
then over all sessions found it writes calibrations/summary.csv (one row per
session) and calibrations/curves.csv (each mode's curve relative to 25 °C on a
5 °C grid). Rerun it whenever this file changes: every session is analysed by
the same code, and summary.json records which version.

What it does, per session:
- Reads run.csv.gz, keeps samples with both modes locked, averages to 1 s and
  takes the board clock out of both frequencies the way the instrument does
  (src/domain/clock_correction.py; --tempco, --lag).
- Points: the recorded ones (points.json), clock-corrected from their board_c
  or, if they have none, from the log's lagged die temperature. It also derives
  a point from the last 60 s of every TEC plateau in the log; those stand in
  when fewer than 4 points were recorded, and are compared with the recorded
  ones otherwise.
- Fits the profile's cubics fM(T), fT(T) through the points (T = the point's
  sensor temperature, as the CALIBRATE tab does) and works out the crystal's
  own temperature from the mass-free combination fT - rho*fM, as
  TempCompAlgorithm.absolute_temperature does.
- Residual = fM minus the fitted fM at that temperature: rms over the points,
  leave-one-out, and peak-to-peak over the continuous log.
- Hysteresis, two ways:
  * points: mean residual of the heating points minus the cooling points. Only
    points at least 10 °C inside the session's range and at least 10 °C past
    the last reversal count. Done with the crystal's own temperature and with
    the PT100 alone (fM as a cubic in the PT100), which involves no B-mode.
  * continuous: one cubic per leg (the longest heating and cooling runs of
    points, >= 20 °C each) plus a shared ramp-rate term, fitted to every 1 s
    sample of both legs; the branch gap at 30/40/50 °C and the rate term.
- Residual cubic: a cubic in the crystal's temperature fitted to the continuous
  residual on the settled stretches (|dT/dt| < 0.1 °C/min over 60 s), alone and
  with a linear drift term. A smooth shape that the points missed shows up as a
  large cubic and a large drop in rms. Hysteresis, drift and transients are what
  a cubic cannot take out. The coefficients are a ready correction: fM_i += c_i
  and fT_i += rho*c_i (i = 1..3), which leaves fT - rho*fM, and so the
  thermometer, unchanged.
- Curves: dfM(T) and dfT(T) relative to 25 °C on a 5 °C grid inside the points'
  range, for comparing crystals by curve rather than by coefficients.
- Checks: the stored profile against the refit, the B-mode against the
  amplitude trend (the upper mode fades with temperature, the lower grows).
- Recompensation: the run's compensated columns were logged with whatever
  profile was active, so they say little about this calibration. refit_log()
  reruns the instrument's TempCompAlgorithm and RateEstimator over every row of
  the log with this fit and writes <session>/run_refit.csv.gz (the log with the
  six derived columns redone). The summary's "refit" block rates how well
  temperature is cancelled over the points: uncompensated vs compensated
  thickness p2p and rms, and their ratio; refit.png with --plot. The reference
  is the first calibration point (settled), with the PT100 there as T start;
  --ref log takes it where the instrument did, --t-start crystal takes the
  crystal's own temperature (which leans on the fit being checked); --no-refit
  skips it.
"""

import argparse
import csv
import datetime as dt
import gzip
import json
import math
import os
import subprocess
import sys

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))
from domain.clock_correction import REF_C, ClockCorrection  # noqa: E402
from processing.TempCompAlgorithm import TempCompAlgorithm, absolute_temperature  # noqa: E402
from processing.deposition_rate import RateEstimator  # noqa: E402

DEFAULT_ROOT = os.path.join(REPO, "calibrations")
REFIT_FILE = "run_refit.csv.gz"
DERIVED_COLS = ("comp_mass_freq_hz", "thickness_comp_nm", "thickness_uncomp_nm", "rate_comp_nm_s",
                "rate_uncomp_nm_s", "temperature_c")
# TempCompAlgorithm's own defaults, for a session archived without its profile
PROFILE_DEFAULTS = {"mass_sensitivity": -13.3e-8, "sens_area": 5.25e-5, "freq_virgin": None, "tooling_ratio": 1.0}
HZ_TO_NM_PER_DENSITY = 1.33e-7 * 1e9        # nm per Hz times 1/(density in kg/m^3)
GRID_STEP = 5.0
GAP_TEMPS = (30.0, 40.0, 50.0)
POINT_WINDOW_S = 60
MIN_PLATEAU_S = 90           # 16 Nov took points 1.5-3 min after a move
MERGE_GAP_S = 300            # a plateau split by a brief blip is one plateau
MOVE_HZ_MIN = 60.0           # fT ramp that counts as a move (~0.3 degC/min)
MOVE_MIN_S = 20.0
END_MARGIN_S = 10.0          # stop this far before the next move shows in fT
MAX_DRIFT_HZ_MIN = 5.0       # a derived point's fT drift limit (the loosest recorder setting used)
QUIET_MIN_S = 45.0           # a quiet stretch shorter than this is an overshoot turning, not a plateau
EDGE_TOL_C = 1.0             # plateau temperatures sit up to ~0.7 degC off the setpoint
RESID_SETTLED_C_MIN = 0.1    # residual cubic: |dT/dt| below this counts as settled (0.05 and 0.2 agree)
RESID_SMOOTH_S = 60          # ... dT/dt from a running mean over this many 1 s samples
COLS = ("timestamp_s", "freq_mass_hz", "freq_temp_hz", "pt100_c", "zynq_die_c", "amp_mass", "amp_temp",
        "lock_mass", "lock_temp")


# ------------------------------------------------------------------ loading
def load_log(path):
    """1 s means of the locked samples. Returns dict of arrays."""
    raw = {c: [] for c in COLS}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("event_type"):
                continue
            vals = []
            for c in COLS:
                v = row.get(c)
                try:
                    vals.append(float(v) if v not in (None, "") else math.nan)
                except ValueError:
                    vals.append(math.nan)
            for c, v in zip(COLS, vals):
                raw[c].append(v)
    a = {c: np.asarray(v, dtype=float) for c, v in raw.items()}
    locked = np.ones(len(a["timestamp_s"]), bool)
    for c in ("lock_mass", "lock_temp"):
        if np.isfinite(a[c]).any():
            locked &= a[c] > 0.5
    ok = locked & np.isfinite(a["freq_mass_hz"]) & np.isfinite(a["freq_temp_hz"]) & np.isfinite(a["timestamp_s"])
    t0 = a["timestamp_s"][ok][0]
    b = np.floor(a["timestamp_s"] - t0).astype(np.int64)
    b[~ok] = -1
    keep = b >= 0
    n = int(b[keep].max()) + 1
    cnt = np.bincount(b[keep], minlength=n)
    out = {}
    for c in COLS[:7]:
        x = a[c][keep]
        fin = np.isfinite(x)
        s = np.bincount(b[keep][fin], weights=x[fin], minlength=n)
        k = np.bincount(b[keep][fin], minlength=n)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[c] = s / k
    sel = cnt > 0
    out = {c: v[sel] for c, v in out.items()}
    out["t"] = out.pop("timestamp_s")
    return out


def clock(t, die, tempco, lag):
    """Lagged die temperature and the scale (measured / corrected), as the instrument."""
    cc = ClockCorrection(tempco, lag)
    board = np.empty_like(t)
    for i, (ti, di) in enumerate(zip(t, die)):
        cc.update(float(ti), float(di) if np.isfinite(di) else None)
        board[i] = cc.board_c if cc.board_c is not None else np.nan
    return board


def smooth(x, n):
    if n <= 1:
        return x.copy()
    x = np.asarray(x, float)
    fin = np.isfinite(x)
    k = np.ones(n)
    s = np.convolve(np.where(fin, x, 0), k, mode="same")
    c = np.convolve(fin.astype(float), k, mode="same")
    with np.errstate(invalid="ignore", divide="ignore"):
        return s / c


# ------------------------------------------------------------------ the model
def cubic_profile(T, fM, fT):
    a, b = np.polyfit(T, fM, 3), np.polyfit(T, fT, 3)
    return {"fM": a, "fT": b}


def profile_from_json(p):
    return {"fM": np.array([p["fM_3"], p["fM_2"], p["fM_1"], p["fM_0"]], float),
            "fT": np.array([p["fT_3"], p["fT_2"], p["fT_1"], p["fT_0"]], float)}


def crystal_T(prof, fM, fT, guess=None):
    """Temperature from fT - rho*fM, rho = fT_0/fM_0 (absolute_temperature)."""
    rho = prof["fT"][3] / prof["fM"][3]
    g = np.poly1d(np.r_[prof["fT"][:3] - rho * prof["fM"][:3], 0.0])
    dg = g.deriv()
    y = np.asarray(fT, float) - rho * np.asarray(fM, float)
    T = np.full(y.shape, 25.0) if guess is None else np.where(np.isfinite(guess), guess, 25.0).astype(float)
    for _ in range(40):
        T = T - (g(T) - y) / dg(T)
    return T


def residual(prof, fM, fT, guess=None):
    T = crystal_T(prof, fM, fT, guess)
    return T, np.asarray(fM, float) - np.polyval(prof["fM"], T)


# ------------------------------------------------------------------ points
def derive_points(L, scale, board):
    """A point from the end of each TEC plateau, the way a sequence takes them.

    The crystal leads the PT100 by ~12 s, so moves are found on fT: a move is
    fT ramping faster than MOVE_HZ_MIN for MOVE_MIN_S or more. A plateau is the
    time between two moves (or the run's end). Within it, the quiet stretches
    are where the 60 s fT slope stays within MAX_DRIFT_HZ_MIN for QUIET_MIN_S or
    more; the point is the 60 s ending where the last one ends, stopping
    END_MARGIN_S short of the next move. On the run's final plateau the first
    quiet stretch gives a point too: the last setpoint before the TEC was
    switched off, after which a slow cooling is no move. Against the recorded
    points of 13-17 Nov these land 7-9 s later and agree to 0.06 Hz in fM."""
    t, pt, fTraw = L["t"], L["pt100_c"], L["freq_temp_hz"]
    if not np.isfinite(pt).any() or len(t) < 300:
        return []
    fT10 = smooth(fTraw, 10)
    frate = np.gradient(fT10, t) * 60.0                         # Hz/min
    moving = np.isfinite(frate) & (np.abs(frate) > MOVE_HZ_MIN)
    # moves: runs of `moving`, gaps under MOVE_MIN_S bridged, at least MOVE_MIN_S long
    idx = np.flatnonzero(moving)
    moves = []
    if len(idx):
        a = b = idx[0]
        for k in idx[1:]:
            if t[k] - t[b] <= MOVE_MIN_S:
                b = k
            else:
                moves.append((a, b))
                a = b = k
        moves.append((a, b))
    moves = [(a, b) for a, b in moves if t[b] - t[a] >= MOVE_MIN_S]
    bounds = [(0, moves[0][0])] if moves else [(0, len(t) - 1)]
    bounds += [(moves[i][1], moves[i + 1][0]) for i in range(len(moves) - 1)]
    if moves:
        bounds.append((moves[-1][1], len(t) - 1))
    slope60 = rolling_slope(t, fTraw, POINT_WINDOW_S) * 60.0     # Hz/min over the 60 s ending here
    quiet = np.isfinite(slope60) & (np.abs(slope60) <= MAX_DRIFT_HZ_MIN)
    out = []
    last = len(bounds) - 1
    for n_b, (a, b) in enumerate(bounds):
        if t[b] - t[a] < MIN_PLATEAU_S:
            continue
        stop = t[b] - (END_MARGIN_S if b < len(t) - 1 else 0)
        # quiet stretches: runs of window ends, inside the plateau, at least QUIET_MIN_S long
        ok = quiet.copy()
        ok[:a] = False
        ok[b + 1:] = False
        ok &= (t - POINT_WINDOW_S >= t[a]) & (t <= stop)
        idx = np.flatnonzero(ok)
        stretches = []
        if len(idx):
            s0 = s1 = idx[0]
            for k in idx[1:]:
                if t[k] - t[s1] <= 2.0:
                    s1 = k
                else:
                    stretches.append((s0, s1))
                    s0 = s1 = k
            stretches.append((s0, s1))
        stretches = [s for s in stretches if t[s[1]] - t[s[0]] >= QUIET_MIN_S]
        if not stretches:
            continue
        # the end of the last quiet stretch; on the run's final plateau also the first one,
        # which is the last setpoint before the TEC was switched off
        picks = [stretches[-1]]
        if n_b == last and len(stretches) > 1:
            picks.insert(0, stretches[0])
        for s0, s1 in picks:
            end = t[s1]
            w = (t > end - POINT_WINDOW_S) & (t <= end)
            q = {"time": float(end), "start": float(end - POINT_WINDOW_S), "temperature": float(np.nanmean(pt[w])),
                 "fMc": float(np.mean(L["freq_mass_hz"][w] / scale[w])), "fTc": float(np.mean(fTraw[w] / scale[w])),
                 "board_c": float(np.nanmean(board[w])), "fT_drift": float(slope60[s1]),
                 "plateau_from": float(t[a]), "plateau_min": float((end - t[a]) / 60), "derived": True}
            prev = out[-1] if out else None
            if prev and abs(prev["temperature"] - q["temperature"]) < 0.3 and \
                    q["plateau_from"] - prev["time"] < MERGE_GAP_S:
                q["plateau_from"] = prev["plateau_from"]
                q["plateau_min"] = (q["time"] - q["plateau_from"]) / 60
                out[-1] = q
            else:
                out.append(q)
    return out


def rolling_slope(t, y, span):
    """Least-squares slope of y over the `span` seconds ending at each sample (nan if too few)."""
    fin = np.isfinite(y)
    tt = np.where(fin, t - t[0], 0.0)
    yy = np.where(fin, y, 0.0)
    c = np.concatenate([[0], np.cumsum(fin.astype(float))])
    ct = np.concatenate([[0], np.cumsum(tt)])
    cy = np.concatenate([[0], np.cumsum(yy)])
    ctt = np.concatenate([[0], np.cumsum(tt * tt)])
    cty = np.concatenate([[0], np.cumsum(tt * yy)])
    lo = np.searchsorted(t, t - span, side="right")
    hi = np.arange(1, len(t) + 1)
    n = c[hi] - c[lo]
    st, sy, stt, sty = ct[hi] - ct[lo], cy[hi] - cy[lo], ctt[hi] - ctt[lo], cty[hi] - cty[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        den = n * stt - st * st
        out = (n * sty - st * sy) / den
    out[n < span / 2] = np.nan
    return out


def corrected_points(points, L, board, tempco, lag):
    cc = ClockCorrection(tempco, lag)
    fin = np.isfinite(board)
    out = []
    for q in points:
        b = q.get("board_c")
        if b is None:
            b = float(np.interp(q["time"], L["t"][fin], board[fin])) if fin.any() else None
            src = "log"
        else:
            src = "point"
        s = 1.0 + cc.ppm_at(b) * 1e-6
        out.append({**q, "fMc": q["fM"] / s, "fTc": q["fT"] / s, "board_c": b, "board_source": src})
    return out


def directions(T):
    """Per point: +1 heating, -1 cooling, 0 unknown; and the travel since the last reversal."""
    d, travel = [0] * len(T), [0.0] * len(T)
    cur, rev_T = 0, T[0] if len(T) else 0
    for i in range(1, len(T)):
        step = T[i] - T[i - 1]
        new = 1 if step > 2 else (-1 if step < -2 else cur)
        if new != cur and cur != 0:
            rev_T = T[i - 1]
        elif cur == 0 and new != 0:
            rev_T = T[i - 1]
        cur = new
        d[i] = cur
        travel[i] = abs(T[i] - rev_T)
    return d, travel


def legs(T):
    """Longest heating and cooling runs of points (indices), each >= 20 degC."""
    best = {1: None, -1: None}
    for sign in (1, -1):
        i = 0
        while i < len(T) - 1:
            j = i
            while j + 1 < len(T) and sign * (T[j + 1] - T[j]) > 2:
                j += 1
            if j > i:
                span = abs(T[j] - T[i])
                if span >= 20 and (best[sign] is None or span > best[sign][2]):
                    best[sign] = (i, j, span)
            i = max(j, i + 1)
    return best[1], best[-1]


# ------------------------------------------------------------------ analysis
def analyse(sdir, tempco, lag, points_mode, plot, refit_t_start="pt100", refit_ref="point"):
    """refit_t_start: T start of the refit log ("pt100", "crystal"), or None for no refit.
    refit_ref: its reference, "point" (the first calibration point) or "log" (log start and ZEROs)."""
    meta = json.load(open(os.path.join(sdir, "session.json"), encoding="utf-8"))
    L = load_log(os.path.join(sdir, "run.csv.gz"))
    board = clock(L["t"], L["zynq_die_c"], tempco, lag)
    cc = ClockCorrection(tempco, lag)
    scale = 1.0 + np.array([cc.ppm_at(b) if np.isfinite(b) else 0.0 for b in board]) * 1e-6
    fMc, fTc = L["freq_mass_hz"] / scale, L["freq_temp_hz"] / scale

    rec = []
    pj = os.path.join(sdir, "points.json")
    if os.path.exists(pj):
        rec = corrected_points(json.load(open(pj, encoding="utf-8"))["points"], L, board, tempco, lag)
    der = derive_points(L, scale, board)
    unmatched = [d for d in der if not any(abs(d["time"] - q["time"]) < 300 for q in rec)]
    if points_mode == "merged":
        P, used = rec + unmatched, "merged"
    elif points_mode == "recorded" or (points_mode == "auto" and len(rec) >= 4):
        P, used = rec, "recorded"
    else:
        P, used = der, "derived"
    notes = []
    if len(P) < 4:
        return {"session": os.path.basename(sdir), "crystal": meta.get("crystal"), "mode": meta.get("mode"),
                "error": f"only {len(P)} points ({used})"}, None
    P = sorted(P, key=lambda q: q["time"])
    T = np.array([q["temperature"] for q in P])
    pfM = np.array([q["fMc"] for q in P])
    pfT = np.array([q["fTc"] for q in P])

    # recorded vs derived
    match = []
    for q in rec:
        near = [d for d in der if abs(d["time"] - q["time"]) < 300]
        if near:
            d = min(near, key=lambda d: abs(d["time"] - q["time"]))
            match.append((q["fMc"] - d["fMc"], q["fTc"] - d["fTc"], q["temperature"] - d["temperature"]))
    unmatched_derived = [round(d["temperature"], 1) for d in unmatched] if rec else []

    prof = cubic_profile(T, pfM, pfT)
    Tx, r = residual(prof, pfM, pfT, T)
    loo = []
    for i in range(len(P)):
        k = np.arange(len(P)) != i
        pk = cubic_profile(T[k], pfM[k], pfT[k])
        loo.append(float(residual(pk, pfM[i:i + 1], pfT[i:i + 1], T[i:i + 1])[1][0]))
    rpt = pfM - np.polyval(np.polyfit(T, pfM, 3), T)            # PT100 only

    # hysteresis from the points
    d, travel = directions(list(T))
    lo, hi = T.min() + 10, T.max() - 10
    H = [i for i in range(len(P)) if d[i] == 1 and travel[i] >= 10 - EDGE_TOL_C and lo - EDGE_TOL_C <= T[i] <= hi + EDGE_TOL_C]
    C = [i for i in range(len(P)) if d[i] == -1 and travel[i] >= 10 - EDGE_TOL_C and lo - EDGE_TOL_C <= T[i] <= hi + EDGE_TOL_C]
    hc_cx = float(np.mean(r[H]) - np.mean(r[C])) if H and C else None
    hc_pt = float(np.mean(rpt[H]) - np.mean(rpt[C])) if H and C else None

    # continuous
    t = L["t"]
    span = (t >= P[0]["time"] - POINT_WINDOW_S) & (t <= P[-1]["time"])
    guess = np.interp(t, [q["time"] for q in P], T)
    Tc, rc = residual(prof, fMc, fTc, guess)
    rate = np.gradient(smooth(Tc, 30), t) * 60.0
    legH, legC = legs(list(T))
    cont = {"p2p_hz": float(np.nanmax(rc[span]) - np.nanmin(rc[span])),
            "rms_hz": float(np.sqrt(np.nanmean((rc[span] - np.nanmean(rc[span])) ** 2)))}
    gaps, rate_coef, branch_rms, max_rate = {}, None, None, None
    mH = mC = None
    if legH and legC:
        tp = [q["time"] for q in P]
        mH = (t > tp[legH[0]]) & (t <= tp[legH[1]])
        mC = (t > tp[legC[0]]) & (t <= tp[legC[1]])
        ok = (mH | mC) & np.isfinite(rc) & np.isfinite(rate)
        u = (Tc - 40) / 25
        X = np.column_stack([np.where(m, u ** k, 0) for m in (mH, mC) for k in range(4)] + [rate])
        c, *_ = np.linalg.lstsq(X[ok], rc[ok], rcond=None)
        branch_rms = float(np.sqrt(np.mean((rc[ok] - X[ok] @ c) ** 2)))
        rate_coef = float(c[8])
        max_rate = float(np.nanmax(np.abs(rate[ok])))
        lo_c = max(np.nanmin(Tc[mH]), np.nanmin(Tc[mC])) + 2
        hi_c = min(np.nanmax(Tc[mH]), np.nanmax(Tc[mC])) - 2
        for TT in GAP_TEMPS:
            if lo_c <= TT <= hi_c:
                uu = (TT - 40) / 25
                gaps[f"{TT:g}"] = float(sum(c[k] * uu ** k for k in range(4)) - sum(c[4 + k] * uu ** k for k in range(4)))
        cont["branch_coef"] = [float(x) for x in c]
    else:
        notes.append("no heating and cooling leg of >= 20 degC: no branch fit")

    rcub, _, _ = residual_cubic(t, Tc, rc, span, T.min(), T.max(), prof["fT"][3] / prof["fM"][3])
    if rcub is None:
        notes.append("fewer than 100 settled seconds: no residual cubic")

    # curves relative to 25 degC
    grid = np.arange(math.ceil(T.min() / GRID_STEP) * GRID_STEP, math.floor(T.max() / GRID_STEP) * GRID_STEP + 0.1,
                     GRID_STEP)
    curves = [{"T": float(g), "dfM_hz": float(np.polyval(prof["fM"], g) - np.polyval(prof["fM"], 25.0)),
               "dfT_hz": float(np.polyval(prof["fT"], g) - np.polyval(prof["fT"], 25.0))} for g in grid]

    # reference repeats
    ref = [i for i in range(len(P)) if abs(T[i] - 25) < 1]
    ref_spread = float(np.ptp(r[ref])) if len(ref) >= 2 else None

    # mode check from the amplitude trend
    ok = span & np.isfinite(L["amp_temp"]) & np.isfinite(L["pt100_c"])
    corr = float(np.corrcoef(L["pt100_c"][ok], L["amp_temp"][ok])[0, 1]) if ok.sum() > 100 else float("nan")
    mode_guess = "upper" if corr < -0.5 else ("lower" if corr > 0.5 else "unclear")
    if meta.get("mode") and mode_guess != "unclear" and mode_guess != meta["mode"]:
        notes.append(f"session says {meta['mode']} B-mode but the amplitude trend looks {mode_guess}")

    # stored profile
    prof_check = None
    pp = os.path.join(sdir, "profile.json")
    if os.path.exists(pp):
        sp = profile_from_json(json.load(open(pp, encoding="utf-8")))
        Tg = np.linspace(T.min(), T.max(), 101)
        # compensation each profile applies relative to 25 degC, at the same crystal state
        diff = (np.polyval(sp["fM"], Tg) - np.polyval(sp["fM"], 25)) - (np.polyval(prof["fM"], Tg) - np.polyval(prof["fM"], 25))
        _, rs = residual(sp, pfM, pfT, T)
        prof_check = {"name": meta.get("profile"), "max_comp_diff_hz": float(np.max(np.abs(diff))),
                      # offset removed: a profile fitted before the clock correction differs by a constant
                      "points_rms_offset_removed_hz": float(np.std(rs)),
                      "same_fit": bool(np.allclose(sp["fM"], prof["fM"], rtol=1e-6) and
                                       np.allclose(sp["fT"], prof["fT"], rtol=1e-6))}

    coeffs = {f"fM_{k}": float(prof["fM"][3 - k]) for k in range(4)} | \
             {f"fT_{k}": float(prof["fT"][3 - k]) for k in range(4)}

    # the run's compensation redone with this fit
    refit = None
    if refit_t_start:
        stored = json.load(open(pp, encoding="utf-8")) if os.path.exists(pp) else None
        if stored is None:
            notes.append("no profile.json: the refit uses TempCompAlgorithm's default sensitivity and area")
        # the reference at the first point: settled, so the PT100 there is the crystal's temperature
        q = P[0]
        first = {"time": q["time"], "fM": q["fMc"], "fT": q["fTc"], "T": q["temperature"],
                 "label": f"first point ({'id ' + str(q['id']) if q.get('id') is not None else 'derived'}, "
                          f"{q['temperature']:.2f} degC)"}
        keep, refs = refit_log(os.path.join(sdir, "run.csv.gz"), os.path.join(sdir, REFIT_FILE), coeffs, stored,
                               refit_t_start, tempco, lag, span=(P[0]["time"] - POINT_WINDOW_S, P[-1]["time"]),
                               note=f"fit of the {used} points of {os.path.basename(sdir)}",
                               ref=first if refit_ref == "point" else None)
        refit = refit_summary(keep, refs, refit_t_start)

    drift_fM = [abs(q["fM_drift"]) for q in P if q.get("fM_drift") is not None]
    drift_fT = [abs(q["fT_drift"]) for q in P if q.get("fT_drift") is not None]
    s = {
        "session": os.path.basename(sdir),
        "crystal": meta.get("crystal"), "mount": meta.get("mount"), "mode": meta.get("mode"),
        "run": meta.get("run"), "start_utc": meta.get("start_utc"), "complete": meta.get("complete"),
        "points_used": used, "n_points": len(P), "n_recorded": len(rec), "n_derived": len(der),
        "point_ids": [q.get("id") for q in P if q.get("id") is not None],
        "T_min": float(T.min()), "T_max": float(T.max()),
        "fM25_hz": float(np.polyval(prof["fM"], 25)), "fT25_hz": float(np.polyval(prof["fT"], 25)),
        "dfM_dT25_hz_per_c": float(np.polyval(np.polyder(prof["fM"]), 25)),
        "dfT_dT25_hz_per_c": float(np.polyval(np.polyder(prof["fT"]), 25)),
        "coefficients": coeffs,
        "point_rms_hz": float(np.sqrt(np.mean(r ** 2))), "loo_rms_hz": float(np.sqrt(np.mean(np.square(loo)))),
        "crystal_minus_sensor_c": [float(x) for x in (Tx - T)],
        "point_residual_hz": [float(x) for x in r], "point_loo_hz": loo,
        "point_direction": d, "point_travel_c": [float(x) for x in travel],
        "hysteresis_points_hz": {"crystal": hc_cx, "pt100_only": hc_pt, "heating_ids": [P[i].get("id", round(T[i], 1)) for i in H],
                                 "cooling_ids": [P[i].get("id", round(T[i], 1)) for i in C]},
        "hysteresis_gap_hz": gaps, "rate_term_hz_per_c_per_min": rate_coef, "max_rate_c_per_min": max_rate,
        "branch_rms_hz": branch_rms, "continuous": cont, "residual_cubic": rcub,
        "ref25_spread_hz": ref_spread, "max_fM_drift_hz_min": max(drift_fM) if drift_fM else None,
        "max_fT_drift_hz_min": max(drift_fT) if drift_fT else None,
        "recorded_vs_derived": ({"n": len(match), "max_dfM_hz": float(max(abs(m[0]) for m in match)),
                                 "max_dfT_hz": float(max(abs(m[1]) for m in match)),
                                 "max_dT_c": float(max(abs(m[2]) for m in match))} if match else None),
        "derived_without_recorded_T": unmatched_derived,
        "die_range_c": [float(np.nanmin(L["zynq_die_c"])), float(np.nanmax(L["zynq_die_c"]))],
        "amp_temp_range": [float(np.nanpercentile(L["amp_temp"][span], 1)), float(np.nanpercentile(L["amp_temp"][span], 99))],
        "mode_check": {"corr_amp_temp": corr, "looks": mode_guess},
        "profile_check": prof_check, "refit": refit, "curves": curves, "notes": notes,
        "settings": {"tempco_ppm_per_c": tempco, "lag_s": lag, "ref_c": REF_C},
        "tool": tool_version(), "made_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    with open(os.path.join(sdir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
        f.write("\n")
    if plot:
        draw(sdir, s, t, Tc, rc, mH, mC, P, Tx, r, d)
        if refit:
            draw_refit(sdir, s, keep)
    return s, None


def residual_cubic(t, Tc, rc, span, T_lo, T_hi, rho):
    """Cubic in the crystal's temperature Tc fitted to the continuous residual rc
    on the settled 1 s samples inside span. The residual's mean is removed first:
    a constant is only the reference. Also fitted with a linear drift term, since
    a run's time order follows its temperature order. The cubic is evaluated over
    the points' range (T_lo..T_hi) for its peak-to-peak.
    Returns (summary or None, settled mask, coefficients in powers of Tc - 40)."""
    ok = span & np.isfinite(Tc) & np.isfinite(rc)
    with np.errstate(invalid="ignore"):
        rate = np.gradient(smooth(Tc, RESID_SMOOTH_S), t) * 60.0
        settled = ok & np.isfinite(rate) & (np.abs(rate) < RESID_SETTLED_C_MIN)
    if settled.sum() < 100:
        return None, settled, None
    x = Tc[settled] - 40.0
    y = rc[settled] - np.mean(rc[settled])
    h = (t[settled] - t[settled][0]) / 3600.0
    V = np.column_stack([x ** 3, x ** 2, x, np.ones_like(x)])
    c, *_ = np.linalg.lstsq(V, y, rcond=None)
    cd, *_ = np.linalg.lstsq(np.column_stack([V, h]), y, rcond=None)
    Tg = np.linspace(T_lo, T_hi, 201)
    cub, cubd = np.polyval(c, Tg - 40.0), np.polyval(cd[:4], Tg - 40.0)
    plain = np.polyfit(Tg, cub, 3)          # the same cubic in powers of T
    out = {
        "settled_c_per_min": RESID_SETTLED_C_MIN, "settled_frac": float(settled.sum() / max(ok.sum(), 1)),
        "n_settled_s": int(settled.sum()),
        "rms_hz": float(np.std(y)), "rms_after_cubic_hz": float(np.std(y - V @ c)),
        "cubic_p2p_hz": float(np.ptp(cub)),
        "rms_after_cubic_drift_hz": float(np.std(y - np.column_stack([V, h]) @ cd)),
        "drift_hz_per_h": float(cd[4]), "cubic_with_drift_p2p_hz": float(np.ptp(cubd)),
        "cubic_in_T_minus_40": [float(v) for v in c],
        "correction": {f"fM_{k}": float(plain[3 - k]) for k in (1, 2, 3)} |
                      {f"fT_{k}": float(rho * plain[3 - k]) for k in (1, 2, 3)},
    }
    return out, settled, c


def draw(sdir, s, t, Tc, rc, mH, mC, P, Tx, r, d):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HEAT, COOL, GREY, INK2 = "#eb6834", "#2a78d6", "#a3a29c", "#52514e"
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    ax.axhline(0, color=INK2, lw=0.8)
    other = np.ones(len(t), bool) if mH is None else ~(mH | mC)
    ax.plot(np.where(other, Tc, np.nan), np.where(other, rc, np.nan), color=GREY, lw=0.7)
    if mH is not None:
        ax.plot(np.where(mH, Tc, np.nan), np.where(mH, rc, np.nan), color=HEAT, lw=0.9, label="heating leg")
        ax.plot(np.where(mC, Tc, np.nan), np.where(mC, rc, np.nan), color=COOL, lw=0.9, label="cooling leg")
    for x, y, di in zip(Tx, r, d):
        ax.plot(x, y, "^" if di == 1 else ("v" if di == -1 else "o"), ms=7,
                color=HEAT if di == 1 else (COOL if di == -1 else GREY), mec="white")
    g = s["hysteresis_gap_hz"].get("40")
    ax.set_title(f"{s['crystal']} · {s['mode']} B-mode · {s['session']}" + (f" · gap at 40 °C {g:.1f} Hz" if g else ""),
                 fontsize=9, loc="left")
    ax.set_xlabel("Crystal temperature (°C)")
    ax.set_ylabel("fM residual (Hz)")
    ax.grid(color="#e5e4e0", lw=0.6)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    if mH is not None:
        ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(sdir, "loop.png"), dpi=150)
    plt.close(fig)


# ------------------------------------------------------------------ refit
def _num(row, i):
    if i is None:
        return math.nan
    try:
        return float(row[i]) if row[i] != "" else math.nan
    except (ValueError, IndexError):
        return math.nan


def _detail(detail, key):
    """The value of key=value in an event's detail, or None."""
    for tok in (detail or "").split():
        if tok.startswith(key + "="):
            return tok[len(key) + 1:]
    return None


def _cell(v):
    return "" if v is None or (isinstance(v, float) and not math.isfinite(v)) else repr(float(v))


def refit_log(src, dst, coeffs, profile=None, t_start="pt100", tempco=0.25, lag=480.0, span=None, note=None,
              ref=None):
    """Rerun the instrument's compensation over a run log with other coefficients.

    Writes dst: the log row for row, event rows included, with comp_mass_freq_hz,
    thickness_comp_nm, thickness_uncomp_nm, rate_comp_nm_s, rate_uncomp_nm_s and
    temperature_c recomputed, and a REFIT event row first that says how. The rest
    is the instrument's code (TempCompAlgorithm, RateEstimator) with the
    instrument's rules:
    - frequencies over the row's clock_ppm; a log without that column gets it
      from its die temperature (tempco, lag), as the fit's points do;
    - the reference: with ref (a dict of time, clock-corrected fM and fT, and
      the PT100 T there; a calibration point) one reference for the whole log,
      so the thickness reads 0 at that point and ZEROs are ignored. Without it
      the instrument's own: the first locked row of the log and again after
      every ZERO, which on a run started mid-transient puts T start off;
    - T start: the PT100 at the reference (t_start "pt100"; the crystal's own
      temperature when there is no PT100 reading), the crystal's own
      temperature from the coefficients ("crystal") or a number;
    - the temperature is held while the row's temp-mode lock flag is down (with
      temp_hold on), and the columns are blank while the mass mode is unlocked;
    - the rate over the run's rate window, fitted to the logged rows (the
      instrument fits every sample, so it is a little quieter).
    profile: mass_sensitivity, sens_area, freq_virgin, tooling_ratio (the
    active profile's); mat_dens and z_ratio come from the log.
    Returns the compensated frequency and thickness over span (t0, t1), with
    the logged ones for comparison, and the references taken."""
    prof = {**PROFILE_DEFAULTS, **{k: v for k, v in (profile or {}).items() if k in PROFILE_DEFAULTS}}
    tmp = dst + ".tmp"
    refs, keep = [], {k: [] for k in ("t", "comp", "thk", "uthk", "T", "live_comp", "live_thk")}
    with gzip.open(src, "rt", encoding="utf-8", newline="") as fin, \
            gzip.open(tmp, "wt", encoding="utf-8", newline="") as fout:
        rd, wr = csv.reader(fin), csv.writer(fout)
        header = next(rd)
        ix = {c: i for i, c in enumerate(header)}
        g = ix.get
        if "event_type" not in ix or "freq_mass_hz" not in ix:
            raise ValueError(f"{src} is not a run log")
        wr.writerow(header)
        cc = ClockCorrection(tempco, lag)
        meas = {"mat_dens": 19320.0, "z_ratio": 1.0, "rate_window": 1.0}

        def reference(fM0, fT0, pt, when, after):
            """A TempCompAlgorithm and two rate estimators on this reference, or Nones."""
            if isinstance(t_start, (int, float)):
                T0, source = float(t_start), "given"
            elif t_start == "pt100" and math.isfinite(pt):
                T0, source = pt, "pt100"
            else:
                T0, source = absolute_temperature(coeffs, fM0, fT0, near=pt if math.isfinite(pt) else 25.0), "crystal"
            if T0 is None:
                return None, None, None
            refs.append({"time": when, "after": after, "T_start_c": T0, "source": source,
                         "fM_start_hz": fM0, "fT_start_hz": fT0})
            return (TempCompAlgorithm(coefficients=coeffs, T_start=T0, fT_start=fT0, fM_start=fM0,
                                      mat_dens=meas["mat_dens"], sens_area=prof["sens_area"],
                                      mass_sensitivity=prof["mass_sensitivity"], z_ratio=meas["z_ratio"],
                                      freq_virgin=prof["freq_virgin"], tooling_ratio=prof["tooling_ratio"]),
                    RateEstimator(meas["rate_window"]), RateEstimator(meas["rate_window"]))

        temp_hold = True
        tc = None
        pending = None          # the event row a reference is waiting for
        rate_c = rate_u = None
        first = True
        for row in rd:
            if row == header:
                continue        # the next part of a merged log
            ev = row[ix["event_type"]] if len(row) > ix["event_type"] else ""
            if first:
                info = {"tool": "tools/cal_summary.py", "coefficients": coeffs, "t_start": t_start,
                        "reference": "log start and ZEROs" if ref is None else ref.get("label", "point"),
                        "profile": prof, "note": note}
                mark = [""] * len(header)
                for c in ("timestamp_iso", "timestamp_s"):
                    if c in ix and ix[c] < len(row):
                        mark[ix[c]] = row[ix[c]]
                mark[ix["event_type"]] = "REFIT"
                if "event_detail" in ix:
                    mark[ix["event_detail"]] = json.dumps(info, separators=(",", ":"))
                wr.writerow(mark)
                first = False
            if ev:
                detail = row[g("event_detail")] if g("event_detail") is not None else ""
                if ev == "SETTINGS":
                    try:
                        st = json.loads(detail)
                        m = st.get("measurement", {})
                        meas.update({k: float(m[k]) for k in ("mat_dens", "z_ratio", "rate_window") if k in m})
                        temp_hold = bool(st.get("temp_hold", True))
                    except (ValueError, AttributeError):
                        pass
                elif ev in ("RUN_START", "ZERO"):
                    for k in ("mat_dens", "z_ratio"):
                        v = _detail(detail, k)
                        if v is not None:
                            meas[k] = float(v)
                    if ref is None:
                        pending = ev
                wr.writerow(row)
                continue
            t = _num(row, g("timestamp_s"))
            die = _num(row, g("zynq_die_c"))
            cc.update(t, die if math.isfinite(die) else None)
            ppm = _num(row, g("clock_ppm"))
            if not math.isfinite(ppm):
                ppm = cc.ppm
            scale = 1.0 + ppm * 1e-6
            fM, fT = _num(row, g("freq_mass_hz")) / scale, _num(row, g("freq_temp_hz")) / scale
            lm = _num(row, g("lock_mass"))
            lt = _num(row, g("lock_temp"))
            mass_ok = (lm >= 0.5 if math.isfinite(lm) else True) and math.isfinite(fM) and fM > 0
            temp_ok = (lt >= 0.5 if math.isfinite(lt) else True) and math.isfinite(fT) and fT > 0
            if ref is not None:
                if tc is None:      # the fixed reference, once the log's settings are known
                    tc, rate_c, rate_u = reference(ref["fM"], ref["fT"], ref.get("T", math.nan), ref["time"],
                                                   ref.get("label", "point"))
            else:
                if tc is None and pending is None:
                    pending = "LOG_START"
                if pending and mass_ok and temp_ok:
                    made = reference(fM, fT, _num(row, g("pt100_c")), t, pending)
                    if made[0] is not None:
                        tc, rate_c, rate_u = made
                        pending = None
            out = dict.fromkeys(DERIVED_COLS)
            hold = temp_hold and not temp_ok
            if tc is not None and math.isfinite(fM) and fM > 0 and (hold or math.isfinite(fT)):
                T, thk_u, thk_c, comp = tc.FreqToTemp(fT, fM, hold_temp=hold)
                if mass_ok and comp is not None:
                    out.update(comp_mass_freq_hz=comp, thickness_comp_nm=thk_c, thickness_uncomp_nm=thk_u,
                               temperature_c=T, rate_comp_nm_s=rate_c.update(t, thk_c),
                               rate_uncomp_nm_s=rate_u.update(t, thk_u))
                    if span and span[0] <= t <= span[1]:
                        keep["t"].append(t)
                        keep["comp"].append(comp)
                        keep["thk"].append(thk_c)
                        keep["uthk"].append(thk_u)
                        keep["T"].append(T)
                        keep["live_comp"].append(_num(row, g("comp_mass_freq_hz")))
                        keep["live_thk"].append(_num(row, g("thickness_comp_nm")))
            for c in DERIVED_COLS:
                if c in ix:
                    row[ix[c]] = _cell(out[c])
            wr.writerow(row)
    os.replace(tmp, dst)
    return {k: np.asarray(v, float) for k, v in keep.items()}, refs


def draw_refit(sdir, s, keep):
    """refit.png: the crystal's temperature, then the uncompensated and the
    compensated thickness over the points, then the compensated one alone."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    UNC, COMP, GREY, INK2 = "#eb6834", "#2a78d6", "#a3a29c", "#52514e"
    if len(keep["t"]) < 10:
        return
    m = (keep["t"] - keep["t"][0]) / 60.0
    rf = s["refit"]
    fig, ax = plt.subplots(3, 1, figsize=(7.6, 7.2), sharex=True, gridspec_kw={"height_ratios": [1, 1.4, 1.4]})
    ax[0].plot(m, keep["T"], color=INK2, lw=0.9)
    ax[0].set_ylabel("Crystal T (°C)")
    ax[1].plot(m, keep["uthk"], color=UNC, lw=0.9, label=f"uncompensated ({rf['thickness_uncomp_p2p_nm']:.3g} nm p2p)")
    if np.isfinite(keep["live_thk"]).any():
        ax[1].plot(m, keep["live_thk"], color=GREY, lw=0.8, ls="--",
                   label=f"compensated as logged, run's profile ({rf['live_thickness_comp_p2p_nm']:.3g} nm p2p)")
    ax[1].plot(m, keep["thk"], color=COMP, lw=1.1, label=f"compensated with this fit ({rf['thickness_comp_p2p_nm']:.3g} nm p2p)")
    ax[1].set_ylabel("Thickness (nm)")
    ax[1].legend(frameon=False, fontsize=7.5, loc="best")
    ax[2].axhline(0, color=INK2, lw=0.8)
    ax[2].plot(m, keep["thk"], color=COMP, lw=0.9)
    ax[2].set_ylabel("Compensated (nm)")
    ax[2].set_title(f"compensated with this fit: rms {rf['thickness_comp_rms_nm']:.2g} nm about its mean, "
                    f"{rf['thickness_comp_p2p_nm']:.2g} nm p2p", fontsize=8, loc="left")
    ax[2].set_xlabel("Minutes from the first point's window")
    for a in ax:
        a.grid(color="#e5e4e0", lw=0.6)
        for sp in ("top", "right"):
            a.spines[sp].set_visible(False)
    sup = rf.get("suppression")
    ax[0].set_title(f"{s['crystal']} · {s['mode']} B-mode · {s['session']}" + (f" · temperature suppressed {sup:.0f}×" if sup else ""),
                    fontsize=9, loc="left")
    fig.tight_layout()
    fig.savefig(os.path.join(sdir, "refit.png"), dpi=150)
    plt.close(fig)


def refit_summary(keep, refs, t_start):
    """What the refit says about the run: how far the compensated output moved
    over the points, against what the run logged with its active profile."""
    def spread(x):
        x = x[np.isfinite(x)]
        return (float(np.ptp(x)), float(np.std(x))) if len(x) > 10 else (None, None)
    out = {"file": REFIT_FILE, "t_start": t_start, "references": refs}
    for name, k in (("comp_freq", "comp"), ("live_comp_freq", "live_comp")):
        out[f"{name}_p2p_hz"], out[f"{name}_std_hz"] = spread(keep[k])
    # how well temperature is cancelled: the thickness should not move at all
    for name, k in (("thickness_uncomp", "uthk"), ("thickness_comp", "thk"), ("live_thickness_comp", "live_thk")):
        out[f"{name}_p2p_nm"], out[f"{name}_rms_nm"] = spread(keep[k])
    u, c = out["thickness_uncomp_p2p_nm"], out["thickness_comp_p2p_nm"]
    out["suppression"] = u / c if u and c else None
    return out


def tool_version():
    try:
        return subprocess.run(["git", "-C", REPO, "describe", "--always", "--dirty"], capture_output=True,
                              text=True, timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


# ------------------------------------------------------------------ tables
SUMMARY_COLS = [
    ("crystal", "crystal"), ("mount", "mount"), ("mode", "mode"), ("session", "session"), ("run", "run"),
    ("complete", "complete"), ("points_used", "points_used"), ("n_points", "n_points"),
    ("T_min", "T_min"), ("T_max", "T_max"), ("fM25_hz", "fM25_hz"), ("fT25_hz", "fT25_hz"),
    ("dfM_dT25", "dfM_dT25_hz_per_c"), ("dfT_dT25", "dfT_dT25_hz_per_c"),
    ("point_rms_hz", "point_rms_hz"), ("loo_rms_hz", "loo_rms_hz"),
    ("hc_crystal_hz", ("hysteresis_points_hz", "crystal")), ("hc_pt100_hz", ("hysteresis_points_hz", "pt100_only")),
    ("gap30_hz", ("hysteresis_gap_hz", "30")), ("gap40_hz", ("hysteresis_gap_hz", "40")),
    ("gap50_hz", ("hysteresis_gap_hz", "50")), ("rate_hz_per_c_min", "rate_term_hz_per_c_per_min"),
    ("max_rate_c_min", "max_rate_c_per_min"), ("branch_rms_hz", "branch_rms_hz"),
    ("cont_p2p_hz", ("continuous", "p2p_hz")), ("ref25_spread_hz", "ref25_spread_hz"),
    ("mode_looks", ("mode_check", "looks")), ("profile_max_diff_hz", ("profile_check", "max_comp_diff_hz")),
    ("rec_vs_derived_dfM_hz", ("recorded_vs_derived", "max_dfM_hz")),
    ("uncomp_p2p_nm", ("refit", "thickness_uncomp_p2p_nm")), ("comp_rms_nm", ("refit", "thickness_comp_rms_nm")),
    ("comp_p2p_nm", ("refit", "thickness_comp_p2p_nm")), ("suppression", ("refit", "suppression")),
    ("comp_p2p_hz", ("refit", "comp_freq_p2p_hz")), ("live_comp_rms_nm", ("refit", "live_thickness_comp_rms_nm")),
    ("resid_settled_rms_hz", ("residual_cubic", "rms_hz")),
    ("resid_after_cubic_hz", ("residual_cubic", "rms_after_cubic_hz")),
    ("resid_cubic_p2p_hz", ("residual_cubic", "cubic_p2p_hz")),
    ("resid_drift_hz_h", ("residual_cubic", "drift_hz_per_h")),
]


def pick(s, key):
    if isinstance(key, tuple):
        v = s.get(key[0])
        return v.get(key[1]) if isinstance(v, dict) else None
    return s.get(key)


def fmt(v):
    if isinstance(v, float):
        return f"{v:.3f}" if abs(v) >= 1e5 else f"{v:.4g}"
    return "" if v is None else str(v)


def write_tables(root, summaries):
    rows = sorted(summaries, key=lambda s: (s.get("crystal") or "", s.get("start_utc") or ""))
    with open(os.path.join(root, "summary.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([c for c, _ in SUMMARY_COLS])
        for s in rows:
            w.writerow([fmt(pick(s, k)) for _, k in SUMMARY_COLS])
    with open(os.path.join(root, "curves.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["crystal", "mode", "session", "T_c", "dfM_hz", "dfT_hz"])
        for s in rows:
            for c in s.get("curves", []):
                w.writerow([s["crystal"], s["mode"], s["session"], fmt(c["T"]), fmt(c["dfM_hz"]), fmt(c["dfT_hz"])])


def find_sessions(root):
    out = []
    for dirpath, _, files in os.walk(root):
        if "session.json" in files and "run.csv.gz" in files:
            out.append(dirpath)
    return sorted(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sessions", nargs="*", help="session folders (default: all under --root)")
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--tempco", type=float, default=0.25, help="board clock, ppm per degC of lagged die (default 0.25)")
    ap.add_argument("--lag", type=float, default=480.0, help="die lag, s (default 480)")
    ap.add_argument("--points", choices=("auto", "recorded", "derived", "merged"), default="auto",
                    help="which points to fit (auto: recorded if >= 4, else derived; merged: recorded plus "
                         "derived plateaus that have no recorded point)")
    ap.add_argument("--plot", action="store_true", help="also write loop.png per session")
    ap.add_argument("--t-start", choices=("pt100", "crystal"), default="pt100",
                    help=f"T start of the refit log {REFIT_FILE}: the PT100 at the reference (default) or the "
                         "crystal's own temperature from the fit")
    ap.add_argument("--ref", choices=("point", "log"), default="point",
                    help=f"reference of {REFIT_FILE}: the first calibration point, where the temperature has "
                         "settled (default), or the log's start and its ZEROs, as the instrument took them")
    ap.add_argument("--no-refit", action="store_true", help=f"do not write {REFIT_FILE}")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    todo = [os.path.abspath(p) for p in args.sessions] or find_sessions(root)
    if not todo:
        raise SystemExit(f"No sessions under {root}")
    for sdir in todo:
        print(f"{os.path.relpath(sdir, root)} ...", flush=True)
        s, _ = analyse(sdir, args.tempco, args.lag, args.points, args.plot, None if args.no_refit else args.t_start,
                       args.ref)
        if "error" in s:
            print(f"  skipped: {s['error']}")
            continue
        g = s["hysteresis_gap_hz"]
        hc = s["hysteresis_points_hz"]
        print(f"  {s['n_points']} {s['points_used']} points {s['T_min']:.0f}-{s['T_max']:.0f} degC; "
              f"rms {s['point_rms_hz']:.2f} Hz, LOO {s['loo_rms_hz']:.2f}; "
              f"gap 30/40/50 {' / '.join(fmt(g.get(k)) or '-' for k in ('30', '40', '50'))} Hz; "
              f"H-C {fmt(hc['crystal']) or '-'} (PT100 only {fmt(hc['pt100_only']) or '-'}) Hz; "
              f"rate {fmt(s['rate_term_hz_per_c_per_min']) or '-'} Hz per degC/min")
        rf = s.get("refit")
        if rf:
            print(f"  refit -> {REFIT_FILE}: thickness over the points uncompensated "
                  f"{fmt(rf['thickness_uncomp_p2p_nm']) or '-'} nm p2p, compensated with this fit "
                  f"{fmt(rf['thickness_comp_p2p_nm']) or '-'} nm p2p / {fmt(rf['thickness_comp_rms_nm']) or '-'} nm rms "
                  f"({fmt(rf['comp_freq_p2p_hz']) or '-'} Hz p2p; {fmt(rf['suppression']) or '-'}x); as logged "
                  f"{fmt(rf['live_thickness_comp_p2p_nm']) or '-'} nm p2p")
        rcub = s.get("residual_cubic")
        if rcub:
            print(f"  residual cubic over the settled {rcub['settled_frac']:.0%}: rms {rcub['rms_hz']:.2f} -> "
                  f"{rcub['rms_after_cubic_hz']:.2f} Hz, cubic {rcub['cubic_p2p_hz']:.2f} Hz p2p; with drift "
                  f"({rcub['drift_hz_per_h']:+.2f} Hz/h) {rcub['rms_after_cubic_drift_hz']:.2f} Hz")
        for n in s["notes"]:
            print(f"  note: {n}")
    summaries = []
    for sdir in find_sessions(root):
        p = os.path.join(sdir, "summary.json")
        if os.path.exists(p):
            summaries.append(json.load(open(p, encoding="utf-8")))
    if summaries:
        write_tables(root, summaries)
        print(f"Wrote {os.path.join(root, 'summary.csv')} and curves.csv ({len(summaries)} sessions)")


if __name__ == "__main__":
    main()

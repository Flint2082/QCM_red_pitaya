"""Replay the March 2026 evaporator temperature history through an uncompensated AT-cut and a
compensated SC-cut sensor model (20 Nov 2026).

Benchmark: data/QCM_opdamptest_12_3_2026.trace.txt (12 Mar 2026, gold, resistive source).
Its Temperature column is the SC crystal's own thermometer through the February calibration
(data/calibration_data.csv; the running coefficients were exactly its cubic fit - check_units.py),
and its thickness columns were written with mat_dens 1934 kg/m^3 instead of 19320, so 1 trace-nm
= 7.49 Hz. The deposit on that crystal was ~1190 Hz = ~8.2 nm of gold.

Sensor models (frequency error e(t) of the mass mode, Hz; thickness error = -e * pm_per_Hz):
  AT, uncompensated:  fM_AT(T) - fM_AT(T0)  +  k_AT * dT/dt  +  hysteresis
      fM_AT: infi150307_AT_1 fit (20 Nov); 'their crystal' = Aug 2026 AT crystal, +0.94 Hz/degC;
      'ideal cut' = AT_1's cubic term only, turnover at its inflection (best any AT-cut can do).
      k_AT = -2.96 Hz per degC/min (AT_1, TEC heating, crystal-thermometer rate).
  SC, compensated:   residual_cubic(T) - residual_cubic(T0) + k_SC * dT/dt + hysteresis
      per crystal SC_1..SC_4 (current mounts), from their archived summary.json / rate fits;
      'mount change' adds the curve error of compensating mount B with mount A's profile
      (the two measured remounts, both ways); 'trimmed' removes it with a linear in-situ trim
      fitted on a shutter-closed +10 degC ramp from T0.
  Hysteresis: play model, the reading moves from the heating to the cooling branch over
      W_HYST degC of cooling travel after the peak; gap = heating - cooling at 30 degC.

    python sim.py <trace.txt> <sc_cache_dir (data.pkl)> <at_data.pkl> <out_dir>
"""
import json
import os
import pickle
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "Claude outputs", "calibration_four_crystals_2026-11-19", "scripts"))
import common as C  # noqa: E402

trace, cache, at_pkl, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
os.makedirs(out, exist_ok=True)

RHO_AU = 19.32                                    # g/cm^3
C_SC = 13.3                                       # ng/(cm^2 Hz), supplier figure for the SC-cut
C_AT = 17.7 * (5.0 / 5.978) ** 2                  # ng/(cm^2 Hz), Sauerbrey AT-cut at 5.978 MHz
PM_SC = C_SC * 1e-9 / RHO_AU * 1e10               # pm of gold per Hz (ng/cm^2 / g/cm^3 -> cm -> pm)
PM_AT = C_AT * 1e-9 / RHO_AU * 1e10
W_HYST = 3.0
K_AT = -2.964
AUG_AT_SLOPE = 0.94                               # Hz/degC, Aug 2026 AT crystal, 27.7-40.3 degC

# ---------------------------------------------------------------- trace
d = np.genfromtxt(trace, skip_header=1)
t = (d[:, 0] - d[0, 0]) / 1000.0
tmin = t / 60.0
I_src, ref, comp_tn, unc_tn, T = d[:, 1], d[:, 4], d[:, 5], d[:, 6], d[:, 7]
cal = np.genfromtxt(os.path.join(REPO, "data", "calibration_data.csv"), delimiter=",", names=True)
pM_feb = np.polyfit(cal["Temp"], cal["Freq_M"], 3)
x = np.polyval(pM_feb, T) - np.polyval(pM_feb, T[0])
kk, *_ = np.linalg.lstsq(np.column_stack([x, np.ones_like(x)]), comp_tn - unc_tn, rcond=None)
HZ_PER_TN = -1.0 / kk[0]
fcomp = (comp_tn - comp_tn[0]) * HZ_PER_TN        # compensated mass-mode shift, Hz
func = (unc_tn - unc_tn[0]) * HZ_PER_TN           # raw mass-mode shift, Hz
dep_nm = -fcomp * PM_SC / 1000.0                  # deposited gold, nm


def smooth(y, n=60):
    yp = np.concatenate([np.full(n, y[0]), y, np.full(n, y[-1])])
    return np.convolve(yp, np.ones(n) / n, mode="same")[n:-n]


dTdt = np.gradient(smooth(T), t) * 60.0           # degC/min
dep_rate = np.gradient(smooth(dep_nm), t) * 60.0  # nm/min
on = np.where((tmin > 25) & (dep_rate > 0.05))[0][0]
off = np.where((tmin > tmin[on] + 2) & (dep_rate < 0.05))[0][0]
t_on, t_off = tmin[on], tmin[off]
T0 = T[0]
print(f"Hz per trace-nm {HZ_PER_TN:.3f}; deposit {dep_nm[off]:.2f} nm (end {dep_nm[-1]:.2f}); "
      f"window {t_on:.1f}-{t_off:.1f} min; T0 {T0:.2f}, Tmax {T.max():.2f} at {tmin[T.argmax()]:.1f} min, "
      f"T_off {T[off]:.2f}, T_end {T[-1]:.2f}; max dT/dt {dTdt.max():+.2f} / {dTdt.min():+.2f} degC/min; "
      f"mean rate {dep_nm[off] / (t_off - t_on):.2f} nm/min")

# ---------------------------------------------------------------- measured (in-situ) leg
segs = {"first source ramp, no deposit (4-19.5 min)": (4.0, 19.5),
        "pre-deposit heating (20 min - onset)": (20.0, t_on - 0.2),
        "post-deposit cooling, source ramping down and off (deposit end + 0.5 min - 50.5 min)": (t_off + 0.5, 50.6),
        "post-deposit cooling, source off (44-50.5 min)": (44.0, 50.6)}
meas = {}
for name, (a, b) in segs.items():
    m = (tmin >= a) & (tmin <= b)
    i0, i1 = np.where(m)[0][[0, -1]]
    meas[name] = {"t": [a, b], "dT_c": float(T[i1] - T[i0]), "T_range_c": float(np.ptp(T[m])),
                  "max_rate_c_min": float(np.max(np.abs(dTdt[m]))),
                  "unc_change_hz": float(func[i1] - func[i0]), "comp_change_hz": float(fcomp[i1] - fcomp[i0]),
                  "unc_p2p_hz": float(np.ptp(func[m])), "comp_p2p_hz": float(np.ptp(fcomp[m])),
                  "comp_change_pm": float(-(fcomp[i1] - fcomp[i0]) * PM_SC)}
    v = meas[name]
    print(f"  measured {name}: dT {v['dT_c']:+.2f} (range {v['T_range_c']:.2f}, max {v['max_rate_c_min']:.2f} C/min)"
          f" degC, uncomp {v['unc_change_hz']:+.2f} Hz (p2p {v['unc_p2p_hz']:.2f}), comp {v['comp_change_hz']:+.2f} Hz"
          f" (p2p {v['comp_p2p_hz']:.2f})")

# Pre-deposit drift of the compensated reading: does it follow T, the running maximum of T, or the
# source power? The 0.40 Hz step at 15.785 min is in both readings at once (not thermal): removed.
glitch = 15.785
cc = fcomp - np.where(tmin >= glitch, fcomp[np.argmin(abs(tmin - glitch)) + 1] - fcomp[np.argmin(abs(tmin - glitch))], 0)
mpre = tmin < t_on - 0.2
pre = {}
for name, xx in (("T", T - T0), ("running_max_T", np.maximum.accumulate(T) - T0), ("source_power_I2_1e4", I_src ** 2 / 1e4)):
    A = np.column_stack([xx[mpre], np.ones(mpre.sum())])
    kx, *_ = np.linalg.lstsq(A, cc[mpre], rcond=None)
    pre[name] = {"slope": float(kx[0]), "rms_hz": float(np.std(cc[mpre] - A @ kx))}
mpost = tmin >= t_off + 0.5
A = np.column_stack([(T - T0)[mpost], np.ones(mpost.sum())])
kx, *_ = np.linalg.lstsq(A, fcomp[mpost], rcond=None)
pre["post_deposit_slope_vs_T"] = float(kx[0])
pre["max_comp_pre_deposit_hz"] = float(np.max(np.abs(cc[mpre])))
K_HEAT = pre["running_max_T"]["slope"]
print("  pre-deposit comp drift fits:", {k: (round(v["slope"], 3), round(v["rms_hz"], 3)) if isinstance(v, dict)
                                          else round(v, 3) for k, v in pre.items()})

# ---------------------------------------------------------------- crystal data
D = pickle.load(open(os.path.join(cache, "data.pkl"), "rb"))
at = pickle.load(open(at_pkl, "rb"))
F = {k: C.fit(D[k]["pT"], D[k]["pfM"], D[k]["pfT"]) for k in D}
F_AT = C.fit(at["pT"], at["pfM"], at["pfT"])
SUMM = {k: json.load(open(os.path.join(C.CAL, C.SESSIONS[k], "summary.json"), encoding="utf-8")) for k in D}
RATE_SC = {"SC_1": -0.113, "SC_2": -0.072, "SC_3": -0.088, "SC_4": -0.019}   # at_results.json, same method as K_AT
GAP_AT = -3.72


def hyst(gap, Tpath, w=W_HYST):
    """Heating-branch reference; after the peak the reading slides to the cooling branch (-gap)."""
    run_max = np.maximum.accumulate(Tpath)
    return -gap * np.clip((run_max - Tpath) / w, 0.0, 1.0)


def resid_cubic(k, Tpath):
    c = SUMM[k]["residual_cubic"]["cubic_in_T_minus_40"]
    return np.polyval(c, Tpath - 40.0) - np.polyval(c, Tpath[0] - 40.0)


def comp_error(A, B, T0_, Tpath):
    """Mount-B crystal compensated with mount-A's profile (static, T start exact)."""
    fMB, fTB = np.polyval(B["fM"], Tpath), np.polyval(B["fT"], Tpath)
    fM_s, fT_s = np.polyval(B["fM"], T0_), np.polyval(B["fT"], T0_)
    Tx = C.solve_T(A, fMB, fTB, fM_s, fT_s, T0_, Tpath)
    pM = C.nc(A["fM"])
    return fMB - (np.polyval(pM, Tx) - np.polyval(pM, T0_)) - fM_s, Tx


def scenarios(Tpath, dTdt_, k_at_scale=1.0):
    S = {}
    pAT = F_AT["fM"]
    a3, a2 = pAT[0], pAT[1]
    Ti = -a2 / (3 * a3)
    dyn_at = k_at_scale * K_AT * dTdt_
    h_at = hyst(GAP_AT, Tpath)
    S["AT_1, uncompensated"] = ("AT", np.polyval(pAT, Tpath) - np.polyval(pAT, Tpath[0]) + dyn_at + h_at)
    S["AT (Aug, their crystal), uncompensated"] = ("AT", AUG_AT_SLOPE * (Tpath - Tpath[0]) + dyn_at + h_at)
    S["AT ideal cut, uncompensated"] = ("AT", a3 * ((Tpath - Ti) ** 3 - (Tpath[0] - Ti) ** 3) + dyn_at + h_at)
    S["AT_1 static curve only"] = ("AT", np.polyval(pAT, Tpath) - np.polyval(pAT, Tpath[0]))
    S["AT rate term only"] = ("AT", dyn_at)
    S["AT hysteresis only"] = ("AT", h_at)
    for k in ("SC_1", "SC_2", "SC_3", "SC_4"):
        gap = SUMM[k]["hysteresis_gap_hz"]["30"]
        S[f"{k} uncompensated"] = ("SC", np.polyval(F[k]["fM"], Tpath) - np.polyval(F[k]["fM"], Tpath[0])
                                   + RATE_SC[k] * dTdt_)
        S[f"{k} compensated, own mount"] = ("SC", resid_cubic(k, Tpath) + RATE_SC[k] * dTdt_ + hyst(gap, Tpath))
    # pessimistic: the March crystal's pre-deposit behaviour (frequency up by K_HEAT per degC of new
    # maximum temperature, nothing back on cooling) carried on through the deposit
    S["SC compensated, March pre-deposit heating slope extrapolated"] = (
        "SC", K_HEAT * (np.maximum.accumulate(Tpath) - Tpath[0]))
    for a, b in (("SC_1 m1", "SC_1"), ("SC_1", "SC_1 m1"), ("SC_2 m1", "SC_2"), ("SC_2", "SC_2 m1")):
        kb = b.split()[0]
        base = RATE_SC[kb] * dTdt_ + hyst(SUMM[kb]["hysteresis_gap_hz"]["30"], Tpath)
        e, Tx = comp_error(F[a], F[b], Tpath[0], Tpath)
        S[f"{a} profile on {b}, compensated, no trim"] = ("SC", e + base)
        Tc = np.linspace(Tpath[0], Tpath[0] + 10.0, 101)        # shutter-closed trim ramp
        ec, Txc = comp_error(F[a], F[b], Tpath[0], Tc)
        cfit = np.polyfit(Txc - Tpath[0], ec, 1)
        # the trim is one slope (fM_1 += k, fT_1 += rho*k); the zero is taken at T0, so no intercept
        S[f"{a} profile on {b}, compensated, trimmed"] = ("SC", e - cfit[0] * (Tx - Tpath[0]) + base)
    return S


def metrics(kind, e):
    pm = PM_AT if kind == "AT" else PM_SC
    th = -e * pm                                  # thickness error, pm of gold (+ = reads too thick)
    w = slice(0, off + 1)
    dw = slice(on, off + 1)
    r = np.gradient(smooth(th), t) * 60.0         # pm/min
    return {"peak_pm": float(np.max(np.abs(th[w]))), "end_pm": float(th[off]), "settled_pm": float(th[-1]),
            "rate_err_pm_min": float(np.max(np.abs(r[dw]))),
            "floor_1pct_nm": float(np.max(np.abs(th[w])) / 0.01 / 1000.0),
            "pct_of_deposit": float(np.max(np.abs(th[w])) / (dep_nm[off] * 1000) * 100)}


R = {"trace": {"hz_per_trace_nm": HZ_PER_TN, "density_used": HZ_PER_TN / (121000 * 32e-6 / 1000),
               "deposit_nm": float(dep_nm[off]), "t_on_min": float(t_on), "t_off_min": float(t_off),
               "T0": float(T0), "Tmax": float(T.max()), "T_off": float(T[off]), "T_end": float(T[-1]),
               "max_heating_c_min": float(dTdt.max()), "max_cooling_c_min": float(dTdt.min()),
               "mean_dep_rate_nm_min": float(dep_nm[off] / (t_off - t_on)),
               "ref_end": float(ref[off]), "ref_quantum": float(np.min(np.diff(np.unique(ref))))},
     "constants": {"pm_per_hz_sc": PM_SC, "pm_per_hz_at": PM_AT, "w_hyst_c": W_HYST, "k_at": K_AT,
                   "rate_sc": RATE_SC, "gap_at": GAP_AT,
                   "gap_sc": {k: SUMM[k]["hysteresis_gap_hz"]["30"] for k in RATE_SC}},
     "measured": meas, "pre_deposit_drift": pre, "scen": {}, "sens": {}}

S = scenarios(T, dTdt)
series = {"t_min": tmin, "T": T, "dTdt": dTdt, "dep_nm": dep_nm, "I": I_src, "ref": ref, "fcomp": fcomp,
          "func": func, "on": on, "off": off, "scen": {}}
print(f"\n{'scenario':58s} {'peak pm':>8s} {'end pm':>8s} {'settled':>8s} {'rate pm/min':>11s} {'1% floor nm':>11s}")
for name, (kind, e) in S.items():
    m = metrics(kind, e)
    R["scen"][name] = m
    series["scen"][name] = -e * (PM_AT if kind == "AT" else PM_SC)
    print(f"{name:58s} {m['peak_pm']:8.1f} {m['end_pm']:+8.1f} {m['settled_pm']:+8.1f} {m['rate_err_pm_min']:11.1f} "
          f"{m['floor_1pct_nm']:11.2f}")

# ---------------------------------------------------------------- sensitivity
print("\nSensitivity (pm): AT rate term x3 (radiant heating?), temperature swing scaled 0.8x / 1.2x")
for label, scale_T, k_scale in (("AT rate x3", 1.0, 3.0), ("T swing x0.8", 0.8, 1.0), ("T swing x1.2", 1.2, 1.0)):
    Tp = T0 + scale_T * (T - T0)
    dd = np.gradient(smooth(Tp), t) * 60.0
    S2 = scenarios(Tp, dd, k_scale)
    R["sens"][label] = {n: metrics(kd, e) for n, (kd, e) in S2.items()}
    for n in ("AT_1, uncompensated", "AT (Aug, their crystal), uncompensated", "AT ideal cut, uncompensated",
              "SC_2 compensated, own mount", "SC_1 m1 profile on SC_1, compensated, no trim"):
        print(f"  {label:13s} {n:52s} peak {R['sens'][label][n]['peak_pm']:7.1f}  end {R['sens'][label][n]['end_pm']:+7.1f}")

json.dump(R, open(os.path.join(out, "deposition_rejection.json"), "w"), indent=1)
pickle.dump(series, open(os.path.join(out, "series.pkl"), "wb"))

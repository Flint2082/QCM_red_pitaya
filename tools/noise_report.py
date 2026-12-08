#!/usr/bin/env python3
"""Noise figures for one or more noise_rec.py recordings, and a comparison between them.
Needs numpy, scipy and matplotlib.

  noise_report.py [--last=MINUTES] OUTDIR RUN_DIR [RUN_DIR ...]

--last=15 judges only the last 15 minutes of each run, so runs of different
length, or with a settling transient at the start, compare on equal footing.

Each RUN_DIR holds ws.jsonl.gz (+ before.json). Writes OUTDIR/metrics.json,
OUTDIR/metrics.csv and figures. The first run given is the reference in the
comparison columns.

Metrics, per run:
  noise   robust sd of the residual after removing slow drift (savgol 41/2, then a
          21-sample running median, as the spike work used); separately the rms
          of the residual without the median step, which includes the spikes.
  adev    overlapping Allan deviation of fM and fT (ppb) and of the compensated
          and uncompensated thickness (pm, gold equivalent) at 0.1 ... 300 s.
          "noclock" = the compensated thickness with the board-clock correction
          taken back out: the crystal and electronics alone. The correction
          steps once a second, so it adds a 1 Hz staircase while the board
          temperature moves (clock_steps_rms_pm).
  spikes  one-sided excursions beyond 5 robust sd, per minute, fM, fT and shared.
  rate    sd of the deposition rate about its 60 s mean (pm/s gold).
  ampM    mass-mode amplitude noise (ppm of its mean): supply ripple shows here.
  drift   linear slopes over the run (fM, fT Hz/min; die, TSic °C/h).
"""
import gzip, json, os, sys
import numpy as np
from scipy.signal import savgol_filter, medfilt, welch
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

GOLD = 19.32          # g/cm³
TAUS = [0.1, 0.3, 1, 3, 10, 30, 100, 300]


def load(run):
    meas, temp = [], []
    with gzip.open(os.path.join(run, "ws.jsonl.gz"), "rt") as f:
        try:
            for line in f:
                try:
                    m = json.loads(line)
                except ValueError:
                    break                   # truncated tail of a file still being written
                t = m.get("type")
                if t in ("MeasurementEvent", "TelemetryEvent"):
                    meas.append(m)
                elif t == "TemperatureEvent":
                    temp.append(m)
        except (EOFError, OSError):
            pass
    before = {}
    try:
        with open(os.path.join(run, "before.json")) as f:
            before = json.load(f)
    except OSError:
        pass
    keys = ["timestamp", "freq_mass_mode", "freq_temp_mode", "amp_mass", "amp_temp", "lock_mass", "lock_temp",
            "quality_mass", "quality_temp", "calculated_thickness", "uncompensated_thickness", "calculated_temp",
            "calculated_rate", "uncompensated_rate", "clock_ppm", "board_c", "crystal_temp"]
    M = {k: np.array([np.nan if m.get(k) is None else float(m.get(k)) for m in meas]) for k in keys}

    def sensor(m, key):
        for s in m.get("sensors") or []:
            if s.get("key") == key:
                return s.get("temperature")
        return None
    T = {"timestamp": np.array([m.get("timestamp", m["_rx"]) for m in temp], float),
         "die": np.array([np.nan if m.get("zynq_die_c") is None else m["zynq_die_c"] for m in temp], float),
         "pt100": np.array([np.nan if sensor(m, "pt100") is None else sensor(m, "pt100") for m in temp], float),
         "tsic": np.array([np.nan if sensor(m, "cold_junction") is None else sensor(m, "cold_junction") for m in temp], float)}
    return M, T, before


def oadev(x, tau0, taus):
    """Overlapping Allan deviation of frequency-type data x sampled every tau0."""
    out = []
    x = np.asarray(x, float)
    phase = np.concatenate([[0.0], np.cumsum(x)]) * tau0
    n = len(x)
    for tau in taus:
        m = int(round(tau / tau0))
        if m < 1 or n < 2 * m + 1 or n // m < 3:
            out.append(np.nan)
            continue
        d = phase[2 * m:] - 2 * phase[m:-m] + phase[:-2 * m]
        out.append(np.sqrt(np.mean(d ** 2) / (2 * (m * tau0) ** 2)))
    return np.array(out)


def robust_sd(r):
    r = r[np.isfinite(r)]
    return 1.4826 * np.median(np.abs(r - np.median(r)))


def residuals(x):
    slow = savgol_filter(x, 41, 2)
    r1 = x - slow
    r = r1 - medfilt(r1, 21)
    return r1, r


def analyse(run, last_min=None):
    M, T, before = load(run)
    s = before.get("/settings") or {}
    rho = ((s.get("measurement") or {}).get("mat_dens") or GOLD * 1000) / 1000   # g/cm³
    to_au_pm = 1000 * rho / GOLD                                              # nm (material) -> pm gold

    ok = (M["lock_mass"] == 1) & (M["lock_temp"] == 1)
    t = M["timestamp"]
    dt = np.diff(t)
    tau0 = float(np.median(dt))
    res = {"run": os.path.basename(os.path.normpath(run)), "samples": int(len(t)),
           "minutes": float((t[-1] - t[0]) / 60), "tau0_s": tau0,
           "gaps_over_0p3s": int(np.sum(dt > 0.3)), "unlocked_samples": int(np.sum(~ok)),
           "mat_dens_g_cm3": rho, "sample_rate_hz": None}
    # Work on the longest locked stretch without gaps
    good = np.concatenate([[True], dt < 0.3]) & ok
    idx = np.flatnonzero(good)
    if last_min:
        good &= M["timestamp"] >= M["timestamp"][-1] - 60 * last_min
    t, fM, fT = t[good], M["freq_mass_mode"][good], M["freq_temp_mode"][good]
    th = M["calculated_thickness"][good] * to_au_pm
    uth = M["uncompensated_thickness"][good] * to_au_pm
    rate = M["calculated_rate"][good] * to_au_pm
    # The instrument divides both frequencies by 1 + clock_ppm·1e-6 (lagged die
    # temperature, updated once a second) before working out the thickness. Over
    # a short run the thickness is exactly linear in the corrected frequencies, so
    # fitting that line and applying it to the raw frequencies gives the thickness
    # without the clock correction: the crystal and electronics alone.
    scale = 1 + np.nan_to_num(M["clock_ppm"][good]) * 1e-6
    A = np.vstack([fM / scale - np.mean(fM), fT / scale - np.mean(fT), np.ones_like(fM)]).T
    co_c, *_ = np.linalg.lstsq(A, th, rcond=None)
    co_u, *_ = np.linalg.lstsq(A, uth, rcond=None)
    A_raw = np.vstack([fM - np.mean(fM), fT - np.mean(fT), np.ones_like(fM)]).T
    th_raw, uth_raw = A_raw @ co_c, A_raw @ co_u
    res["comp_pm_per_Hz_fM"], res["comp_pm_per_Hz_fT"] = float(co_c[0]), float(co_c[1])
    res["uncomp_pm_per_Hz_fM"] = float(co_u[0])
    res["linear_fit_resid_pm"] = float(np.std(th - A @ co_c))
    clock_step = np.diff(th - th_raw)
    res["clock_steps_rms_pm"] = float(np.sqrt(np.mean(clock_step ** 2)))
    res["clock_ppm_change"] = float(M["clock_ppm"][good][-1] - M["clock_ppm"][good][0])
    f0M, f0T = np.nanmean(fM), np.nanmean(fT)
    mins = (t - t[0]) / 60
    res["minutes"] = float(mins[-1])
    res["window"] = f"last {last_min:g} min" if last_min else "all"

    def drift(y, x=mins):
        k = np.isfinite(y)
        return float(np.polyfit(x[k], y[k], 1)[0]) if k.sum() > 10 else np.nan
    res["drift_fM_Hz_per_min"] = drift(fM)
    res["drift_fT_Hz_per_min"] = drift(fT)
    res["drift_thick_comp_pm_per_min"] = drift(th)
    res["drift_thick_uncomp_pm_per_min"] = drift(uth)
    keep = T["timestamp"] >= t[0]           # the temperatures over the same window
    T = {k: v[keep] for k, v in T.items()}
    tm = (T["timestamp"] - t[0]) / 3600
    for k in ("die", "tsic", "pt100"):
        res[f"{k}_mean_C"] = float(np.nanmean(T[k])) if len(T[k]) else np.nan
        res[f"drift_{k}_C_per_h"] = drift(T[k], tm) if len(T[k]) > 10 else np.nan
    res["crystal_temp_mean_C"] = float(np.nanmean(M["crystal_temp"][good]))
    res["drift_crystal_temp_C_per_h"] = drift(M["crystal_temp"][good], mins / 60)
    res["amp_mass_mean"] = float(np.nanmean(M["amp_mass"][good]))
    res["amp_temp_mean"] = float(np.nanmean(M["amp_temp"][good]))
    res["quality_mass_mean_rad"] = float(np.nanmean(M["quality_mass"][good]))
    res["quality_temp_mean_rad"] = float(np.nanmean(M["quality_temp"][good]))

    ampM = M["amp_mass"][good]
    series = {"fM_mHz": fM * 1000, "fT_mHz": fT * 1000, "thick_comp_pm": th, "thick_uncomp_pm": uth,
              "thick_comp_noclock_pm": th_raw, "ampM_ppm": (ampM / np.nanmean(ampM) - 1) * 1e6}
    resid = {}
    for name, y in series.items():
        r1, r = residuals(y)
        resid[name] = (r1, r)
        res[f"noise_{name}"] = float(robust_sd(r))
        res[f"rms_{name}"] = float(np.sqrt(np.nanmean(r1 ** 2)))
    # spikes on fM and fT
    flags = {}
    for name in ("fM_mHz", "fT_mHz"):
        r = resid[name][1]
        sd = robust_sd(r)
        flags[name] = (r < -5 * sd, r > 5 * sd)
        res[f"dips_per_min_{name[:2]}"] = float(flags[name][0].sum() / res["minutes"])
        res[f"peaks_per_min_{name[:2]}"] = float(flags[name][1].sum() / res["minutes"])
    anyM = flags["fM_mHz"][0] | flags["fM_mHz"][1]
    anyT = flags["fT_mHz"][0] | flags["fT_mHz"][1]
    nearT = anyT | np.roll(anyT, 1) | np.roll(anyT, -1)
    res["shared_spikes_per_min"] = float(np.sum(anyM & nearT) / res["minutes"])
    # Allan deviations
    ad = {"fM_ppb": oadev(fM / f0M * 1e9, tau0, TAUS), "fT_ppb": oadev(fT / f0T * 1e9, tau0, TAUS),
          "thick_comp_pm": oadev(th, tau0, TAUS), "thick_uncomp_pm": oadev(uth, tau0, TAUS),
          "thick_comp_noclock_pm": oadev(th_raw, tau0, TAUS)}
    for name, v in ad.items():
        for tau, a in zip(TAUS, v):
            res[f"adev_{name}_{tau:g}s"] = float(a)
    # rate noise about its 60 s mean
    k = np.isfinite(rate)
    if k.sum() > 1200:
        rr = rate[k] - savgol_filter(rate[k], int(60 / tau0) | 1, 1)
        res["rate_sd_pm_per_s"] = float(np.std(rr))
    # PSD of the drift-free signals (linear detrend per segment)
    nper = min(4096, len(fM) // 2)
    psd = {}
    for name in ("fM_mHz", "fT_mHz", "thick_comp_pm", "thick_comp_noclock_pm"):
        y = series[name]
        f, p = welch(y - np.polyval(np.polyfit(np.arange(len(y)), y, 3), np.arange(len(y))),
                     fs=1 / tau0, nperseg=nper, detrend="linear")
        psd[name] = (f, np.sqrt(p))
        # The 1 Hz comb (the temperature worker's round, ~1000.5 ms): rms of the
        # lines at 1-4 Hz above the floor around them.
        df, comb = f[1] - f[0], 0.0
        for k in (1, 2, 3, 4):
            near = np.abs(f - k) < 0.02
            floor = np.median(p[(np.abs(f - k) > 0.03) & (np.abs(f - k) < 0.15)])
            comb += max(0.0, float(np.sum(p[near] - floor) * df))
        res[f"comb_1Hz_{name}"] = float(np.sqrt(comb))
    return res, dict(t=t, mins=mins, series=series, resid=resid, flags=flags, ad=ad, psd=psd, T=T, M=M, good=good)


def figures(outdir, runs):
    os.makedirs(outdir, exist_ok=True)
    colors = ["#1f5fa8", "#d1572b", "#2b9348", "#8e44ad", "#7f8c8d"]
    # 1. per run: time series overview
    for (res, d), c in zip(runs, colors):
        fig, ax = plt.subplots(5, 1, figsize=(11, 12), sharex=True)
        ax[0].plot(d["mins"], d["series"]["fM_mHz"] / 1000 - np.nanmean(d["series"]["fM_mHz"] / 1000), lw=0.6, label="fM")
        ax[0].plot(d["mins"], d["series"]["fT_mHz"] / 1000 - np.nanmean(d["series"]["fT_mHz"] / 1000), lw=0.6, label="fT")
        ax[0].set_ylabel("f − mean (Hz)"); ax[0].legend(loc="upper right")
        ax[1].plot(d["mins"], d["resid"]["fM_mHz"][0], lw=0.4, label="fM")
        ax[1].plot(d["mins"], d["resid"]["fT_mHz"][0], lw=0.4, alpha=0.7, label="fT")
        ax[1].set_ylabel("residual (mHz)"); ax[1].legend(loc="upper right")
        ax[2].plot(d["mins"], d["series"]["thick_comp_pm"] - np.nanmean(d["series"]["thick_comp_pm"]), lw=0.5, label="compensated")
        ax[2].plot(d["mins"], d["series"]["thick_uncomp_pm"] - np.nanmean(d["series"]["thick_uncomp_pm"]), lw=0.5, alpha=0.6, label="uncompensated")
        ax[2].set_ylabel("thickness − mean\n(pm gold)"); ax[2].legend(loc="upper right")
        tT = (d["T"]["timestamp"] - d["t"][0]) / 60
        ax[3].plot(tT, d["T"]["die"], lw=0.8, label="Zynq die")
        ax[3].plot(tT, d["T"]["tsic"], lw=0.8, label="TSic (board)")
        ax[3].set_ylabel("°C"); ax[3].legend(loc="upper right")
        ax[4].plot(d["mins"], d["M"]["crystal_temp"][d["good"]], lw=0.6, label="crystal (from fT, fM)")
        ax[4].plot(tT, d["T"]["pt100"], lw=0.6, label="PT100")
        ax[4].set_ylabel("°C"); ax[4].legend(loc="upper right"); ax[4].set_xlabel("minutes")
        fig.suptitle(res["run"]); fig.tight_layout()
        fig.savefig(os.path.join(outdir, f"timeseries_{res['run']}.png"), dpi=110); plt.close(fig)
    # 2. Allan deviations, all runs
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.6))
    for (res, d), c in zip(runs, colors):
        ax[0].loglog(TAUS, d["ad"]["fM_ppb"], "o-", color=c, label=f"{res['run']} fM")
        ax[0].loglog(TAUS, d["ad"]["fT_ppb"], "s--", color=c, alpha=0.6, label=f"{res['run']} fT")
        ax[1].loglog(TAUS, d["ad"]["thick_comp_pm"], "o-", color=c, label=f"{res['run']} as output")
        ax[1].loglog(TAUS, d["ad"]["thick_comp_noclock_pm"], "s--", color=c, alpha=0.6, label=f"{res['run']} no clock corr.")
        ax[2].loglog(TAUS, d["ad"]["thick_uncomp_pm"], "o-", color=c, label=res["run"])
    ax[0].set_title("Allan deviation, frequency"); ax[0].set_ylabel("ppb")
    ax[1].set_title("Allan deviation, compensated thickness"); ax[1].set_ylabel("pm (gold)")
    ax[2].set_title("Allan deviation, uncompensated thickness (as output)"); ax[2].set_ylabel("pm (gold)")
    for a in ax:
        a.set_xlabel("τ (s)"); a.grid(True, which="both", alpha=0.3); a.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "allan.png"), dpi=110); plt.close(fig)
    # 3. spectra
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.6))
    for (res, d), c in zip(runs, colors):
        for a, name, unit in zip(ax, ("fM_mHz", "fT_mHz", "thick_comp_pm"), ("mHz", "mHz", "pm")):
            f, s = d["psd"][name]
            a.loglog(f[1:], s[1:], color=c, lw=0.7, alpha=0.45 if a is ax[2] else 1,
                     label=res["run"] + (" as output" if a is ax[2] else ""))
            a.set_title(f"amplitude spectrum, {name.split('_')[0] if name != 'thick_comp_pm' else 'compensated thickness'}")
            a.set_ylabel(f"{unit}/√Hz")
        f, s = d["psd"]["thick_comp_noclock_pm"]
        ax[2].loglog(f[1:], s[1:], color=c, lw=0.8, ls="--", label=res["run"] + " no clock corr.")
    for a in ax:
        a.set_xlabel("Hz"); a.grid(True, which="both", alpha=0.3); a.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "spectra.png"), dpi=110); plt.close(fig)


def main():
    args = sys.argv[1:]
    last_min = None
    if args and args[0].startswith("--last="):
        last_min = float(args.pop(0).split("=", 1)[1])
    outdir, run_dirs = args[0], args[1:]
    runs = [analyse(r, last_min) for r in run_dirs]
    figures(outdir, runs)
    allres = [r for r, _ in runs]
    with open(os.path.join(outdir, "metrics.json"), "w") as f:
        json.dump(allres, f, indent=1)
    keys = list(allres[0].keys())
    with open(os.path.join(outdir, "metrics.csv"), "w") as f:
        f.write("metric," + ",".join(r["run"] for r in allres) + "\n")
        for k in keys:
            f.write(k + "," + ",".join(str(r.get(k)) for r in allres) + "\n")
    w = max(len(k) for k in keys)
    for k in keys:
        vals = [r.get(k) for r in allres]
        txt = "  ".join(f"{v:12.4g}" if isinstance(v, float) else f"{str(v):>12}" for v in vals)
        print(f"{k:<{w}}  {txt}")


if __name__ == "__main__":
    main()

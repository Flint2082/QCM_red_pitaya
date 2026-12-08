"""Per-segment noise breakdown (the NOTES.md localisation table).

  segments.py RUN_DIR a0-b0 a1-b1 ...     (seconds from the run's first locked sample)
"""
import os, sys
import numpy as np
from scipy.signal import welch

sys.path.insert(0, r"D:\Repos\QCM_red_pitaya\tools")
from noise_report import load, residuals, robust_sd

BANDS = [(0.05, 0.5), (0.5, 2), (2, 5)]


def band_asd(y, fs, bands, nper=1024):
    y = y - np.polyval(np.polyfit(np.arange(len(y)), y, 3), np.arange(len(y)))
    f, p = welch(y, fs=fs, nperseg=min(nper, len(y) // 2), detrend="linear")
    return [float(np.sqrt(np.mean(p[(f >= lo) & (f < hi)]))) for lo, hi in bands]


def main():
    run, segs = sys.argv[1], sys.argv[2:]
    M, T, _ = load(run)
    ok = (M["lock_mass"] == 1) & (M["lock_temp"] == 1)
    t = M["timestamp"]
    t0 = t[ok][0]
    fs = 1 / float(np.median(np.diff(t)))
    print(f"{os.path.basename(run)}  ({(t[-1] - t0) / 60:.1f} min)")
    print("segment      fM    fT    ampM   ampT   corr   fM ASD bands       ampM ASD bands     die   tsic")
    for s in segs:
        a, b = (float(v) for v in s.split("-"))
        k = ok & (t >= t0 + a) & (t < t0 + b)
        fM, fT = M["freq_mass_mode"][k] * 1000, M["freq_temp_mode"][k] * 1000
        aM = (M["amp_mass"][k] / np.nanmean(M["amp_mass"][k]) - 1) * 1e6
        aT = (M["amp_temp"][k] / np.nanmean(M["amp_temp"][k]) - 1) * 1e6
        r = {n: residuals(y) for n, y in (("fM", fM), ("fT", fT), ("aM", aM), ("aT", aT))}
        corr = np.corrcoef(r["fM"][0], r["fT"][0])[0, 1]
        kT = (T["timestamp"] >= t0 + a) & (T["timestamp"] < t0 + b)
        bM, bA = band_asd(fM, fs, BANDS), band_asd(aM, fs, BANDS)
        print(f"{a:5.0f}-{b:<5.0f} {robust_sd(r['fM'][1]):5.2f} {robust_sd(r['fT'][1]):5.2f} "
              f"{robust_sd(r['aM'][1]):6.0f} {robust_sd(r['aT'][1]):6.0f} {corr:+.2f}  "
              f"{bM[0]:5.1f} {bM[1]:4.1f} {bM[2]:4.1f}     {bA[0]:5.0f} {bA[1]:4.0f} {bA[2]:4.0f}    "
              f"{np.nanmean(T['die'][kT]):5.1f} {np.nanmean(T['tsic'][kT]):5.1f}")


if __name__ == "__main__":
    main()

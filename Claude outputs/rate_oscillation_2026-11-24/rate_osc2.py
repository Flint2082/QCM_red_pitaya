"""Is the rate wiggle just thickness noise seen through the 5 s slope fit?"""
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import signal, ndimage

out = sys.argv[1]
W = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
d = np.load(out + "/series.npz")
t, rc, hc, hu, fM, fT, cp = d["t"], d["rc"], d["hc"], d["hu"], d["fM"], d["fT"], d["cp"]
fs = 1 / np.median(np.diff(t))


def trailing_slope(t, h, W):
    r = np.full(len(t), np.nan)
    j = 0
    for i in range(len(t)):
        while t[j] <= t[i] - W:
            j += 1
        if t[i] - t[j] < W / 2:
            continue
        tt, hh = t[j:i + 1], h[j:i + 1]
        tt = tt - tt.mean()
        r[i] = np.sum(tt * (hh - hh.mean())) / np.sum(tt * tt)
    return r


r10 = trailing_slope(t, hc, W)
ok = np.isfinite(r10) & np.isfinite(rc)
print(f"rate from the 10 Hz thickness vs logged (100 Hz) rate: corr {np.corrcoef(r10[ok], rc[ok])[0,1]:.3f}, "
      f"sd {np.std(r10[ok]):.2e} vs {np.std(rc[ok]):.2e} nm/s")

# Phase-randomised surrogate: same spectrum, same trend, no structure.
rng = np.random.default_rng(1)
p = np.polyfit(t, hc, 1)
res = hc - np.polyval(p, t)
F = np.fft.rfft(res)
ph = np.exp(2j * np.pi * rng.random(len(F))); ph[0] = 1
sur = np.fft.irfft(F * ph, n=len(res)) + np.polyval(p, t)
rs = trailing_slope(t, sur, W)

# White noise of the same sd, same trend: what the fit makes of pure white noise
wn = rng.normal(0, np.std(np.diff(res)) / np.sqrt(2), len(t)) + np.polyval(p, t)
rw = trailing_slope(t, wn, W)

# Despiked: single-sample outliers replaced by the running median
med = ndimage.median_filter(hc, 7, mode="nearest")
dev = hc - med
mad = 1.4826 * np.median(np.abs(dev - np.median(dev)))
spk = np.abs(dev) > 4 * mad
hd = np.where(spk, med, hc)
rd = trailing_slope(t, hd, W)
print(f"spikes (>4 MAD from a 7-pt median): {spk.sum()} of {len(t)} samples, "
      f"{(dev[spk] < 0).sum()} downward; median size {np.median(np.abs(dev[spk]))*1e3:.2f} pm; MAD {mad*1e3:.3f} pm")
for name, r in (("real", r10), ("surrogate", rs), ("white", rw), ("despiked", rd)):
    k = np.isfinite(r)
    print(f"{name:10s} rate: mean {np.mean(r[k])*1e3:+.4f} pm/s  sd {np.std(r[k])*1e3:.4f} pm/s")
print(f"linear trend of thickness {p[0]*1e3:+.4f} pm/s")

# Clock-correction contribution to the trend: corrected fM = raw/(1+ppm), Pd k from data
# uncomp thickness sensitivity: regress hu on fM_corr
fMc = fM / (1 + cp * 1e-6)
k = np.polyfit(fMc - fMc[0], hu - hu[0], 1)[0]
print(f"uncomp thickness sensitivity {k*1e3:.2f} pm/Hz")
slope_raw = np.polyfit(t, fM, 1)[0]
slope_corr = np.polyfit(t, fMc, 1)[0]
print(f"fM raw slope {slope_raw*60:+.4f} Hz/min, corrected {slope_corr*60:+.4f} Hz/min; "
      f"rate from raw alone {k*slope_raw*1e3:+.4f} pm/s, from the correction {k*(slope_corr-slope_raw)*1e3:+.4f} pm/s")

# Frequency response of the trailing LS slope (W s at fs), in units of the ideal differentiator
n = int(round(W * fs))
tk = np.arange(n) / fs; tk -= tk.mean()
w = tk / np.sum(tk * tk)
f = np.linspace(0.001, fs / 2, 2000)
H = np.abs(np.array([np.sum(w * np.exp(-2j * np.pi * fi * np.arange(n) / fs)) for fi in f]))
fpk = f[np.argmax(H)]
print(f"slope filter |H| peaks at {fpk:.3f} Hz (period {1/fpk:.1f} s); first zero near {f[np.argmax(np.diff(np.sign(np.diff(H)))>0)+1]:.3f} Hz")

fig, ax = plt.subplots(3, 1, figsize=(11, 10))
ax[0].plot(t, rc * 1e3, lw=0.7, label="logged comp rate (100 Hz fit)")
ax[0].plot(t, rs * 1e3, lw=0.7, alpha=0.8, label="same noise spectrum, random phases")
ax[0].set_ylabel("pm/s"); ax[0].legend(loc="upper right"); ax[0].grid(alpha=.3)
ax[0].set_title(f"Rate, {W:.0f} s window: real vs a structureless surrogate")
ax[1].plot(t, rd * 1e3, lw=0.7, color="C2", label="despiked thickness")
ax[1].plot(t, rw * 1e3, lw=0.7, color="C3", alpha=0.8, label="white noise, same sd")
ax[1].set_ylabel("pm/s"); ax[1].legend(loc="upper right"); ax[1].grid(alpha=.3)
ax[2].plot(f, H, lw=1)
ax[2].set_xlabel("Hz"); ax[2].set_ylabel("|H| (1/s per unit thickness)"); ax[2].grid(alpha=.3)
ax[2].set_title("Gain of the 5 s slope fit: noise at ~0.1–0.3 Hz passes, the rest is suppressed")
ax[2].set_xlim(0, 2)
plt.tight_layout(); plt.savefig(out + "/surrogate.png", dpi=110)

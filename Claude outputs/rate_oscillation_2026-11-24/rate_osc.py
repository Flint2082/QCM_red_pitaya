"""Look at the rate oscillation in a noise_rec.py recording."""
import gzip, json, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import signal

run = sys.argv[1]
out = sys.argv[2]

ms, temps = [], []
with gzip.open(run + "/ws.jsonl.gz", "rt") as f:
    for line in f:
        try:
            m = json.loads(line)
        except ValueError:
            break
        if m.get("type") == "MeasurementEvent":
            ms.append(m)
        elif m.get("type") == "TemperatureEvent":
            temps.append(m)


def col(k, src=ms):
    return np.array([np.nan if m.get(k) is None else m[k] for m in src], float)


t = col("timestamp"); t0 = t[0]; t = t - t0
rc, ru = col("calculated_rate"), col("uncompensated_rate")
hc, hu = col("calculated_thickness"), col("uncompensated_thickness")
fM, fT = col("freq_mass_mode"), col("freq_temp_mode")
cp, bc = col("clock_ppm"), col("board_c")
T = col("calculated_temp"); Tx = col("crystal_temp")
print(f"{len(ms)} measurement events over {t[-1]:.1f} s, dt median {np.median(np.diff(t))*1e3:.1f} ms")
for name, v in (("comp rate", rc), ("uncomp rate", ru)):
    ok = np.isfinite(v)
    print(f"{name}: mean {np.mean(v[ok]):+.2e}  sd {np.std(v[ok]):.2e}  p2p {np.ptp(v[ok]):.2e} nm/s")
print(f"thickness comp: start {hc[0]:+.5f} end {hc[-1]:+.5f} nm; uncomp start {hu[0]:+.5f} end {hu[-1]:+.5f}")
print(f"clock_ppm: {cp[0]:.5f} -> {cp[-1]:.5f}; board_c {bc[0]:.3f} -> {bc[-1]:.3f}")
print(f"fM {fM[0]:.3f} -> {fM[-1]:.3f}; fT {fT[0]:.3f} -> {fT[-1]:.3f}; calc T {T[0]:.3f}->{T[-1]:.3f}; crystal T {Tx[0]:.3f}->{Tx[-1]:.3f}")

# Linear fits of thickness: what the 5 min slope is
for name, h in (("comp", hc), ("uncomp", hu)):
    p = np.polyfit(t, h, 1)
    print(f"{name} thickness 5-min slope {p[0]:+.2e} nm/s")

# Steps in clock_ppm
dcp = np.diff(cp)
nz = np.nonzero(dcp)[0]
if len(nz) > 1:
    print(f"clock_ppm changes: {len(nz)}, median interval {np.median(np.diff(t[nz+1])):.3f} s, median step {np.median(np.abs(dcp[nz])):.2e} ppm")

# Spectra
fs = 1 / np.median(np.diff(t))
def psd(v):
    ok = np.isfinite(v)
    v = signal.detrend(v[ok])
    return signal.welch(v, fs=fs, nperseg=min(1024, len(v)), detrend="linear")

fig, ax = plt.subplots(5, 1, figsize=(11, 14))
ax[0].plot(t, rc * 1e3, lw=0.6, label="comp rate")
ax[0].plot(t, ru * 1e3, lw=0.6, label="uncomp rate")
ax[0].set_ylabel("rate (pm/s)"); ax[0].legend(); ax[0].grid(alpha=.3)
ax[1].plot(t, (hc - hc[0]) * 1e3, lw=0.6, label="comp")
ax[1].plot(t, (hu - hu[0]) * 1e3, lw=0.6, label="uncomp")
ax[1].set_ylabel("thickness (pm)"); ax[1].legend(); ax[1].grid(alpha=.3)
ax[2].plot(t, fM - fM[0], lw=0.6, label="fM")
ax[2].plot(t, fT - fT[0], lw=0.6, label="fT")
ax[2].set_ylabel("Δf (Hz)"); ax[2].legend(); ax[2].grid(alpha=.3)
ax[3].plot(t, (cp - cp[0]) * 1e3, lw=0.8, label="clock_ppm (ppb)")
a3 = ax[3].twinx(); a3.plot(t, bc, color="C3", lw=0.8, label="board_c"); a3.set_ylabel("board °C")
ax[3].set_ylabel("clock corr Δ (ppb)"); ax[3].grid(alpha=.3)
for name, v in (("comp rate", rc), ("uncomp rate", ru), ("comp thk", hc), ("fT", fT), ("fM", fM)):
    f, p = psd(v)
    ax[4].semilogy(f, np.sqrt(p) / np.sqrt(p[1:].max()), lw=0.8, label=name)
ax[4].set_xlabel("Hz"); ax[4].set_ylabel("ASD (norm)"); ax[4].legend(); ax[4].grid(alpha=.3)
ax[4].set_xlabel("s / Hz")
plt.tight_layout(); plt.savefig(out + "/overview.png", dpi=110)

# zoom 60 s
fig, ax = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
s = (t > t[-1] / 2) & (t < t[-1] / 2 + 60)
ax[0].plot(t[s], rc[s] * 1e3, ".-", ms=2, lw=0.6, label="comp rate"); ax[0].plot(t[s], ru[s] * 1e3, ".-", ms=2, lw=0.6, label="uncomp rate"); ax[0].legend(); ax[0].set_ylabel("pm/s")
ax[1].plot(t[s], (hc[s] - hc[s][0]) * 1e3, ".-", ms=2, lw=0.6, label="comp"); ax[1].plot(t[s], (hu[s] - hu[s][0]) * 1e3, ".-", ms=2, lw=0.6, label="uncomp"); ax[1].legend(); ax[1].set_ylabel("pm")
ax[2].plot(t[s], fT[s] - fT[s][0], ".-", ms=2, lw=0.6, label="fT"); ax[2].plot(t[s], fM[s] - fM[s][0], ".-", ms=2, lw=0.6, label="fM"); ax[2].legend(); ax[2].set_ylabel("Hz")
for a in ax: a.grid(alpha=.3)
plt.tight_layout(); plt.savefig(out + "/zoom60.png", dpi=110)

# peaks in the rate spectrum
for name, v in (("comp rate", rc), ("uncomp rate", ru), ("fT", fT), ("fM", fM)):
    f, p = psd(v)
    idx = signal.find_peaks(p, prominence=p.max() * 0.05)[0]
    top = sorted(idx, key=lambda i: -p[i])[:6]
    print(name, "peaks:", ", ".join(f"{f[i]:.3f} Hz" for i in sorted(top)))
np.savez(out + "/series.npz", t=t, rc=rc, ru=ru, hc=hc, hu=hu, fM=fM, fT=fT, cp=cp, bc=bc, T=T, Tx=Tx)

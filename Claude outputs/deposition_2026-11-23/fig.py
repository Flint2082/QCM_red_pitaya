import sys, numpy as np, matplotlib
matplotlib.use('Agg'); import matplotlib.pyplot as plt
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2]); out = sys.argv[3]
t = c['timestamp_s']; m = (t - t[0]) / 60
fM, fT, ppm = c['freq_mass_hz'], c['freq_temp_hz'], c['clock_ppm']
def sm(x, n=50):
    y = np.convolve(x, np.ones(n)/n, mode="same"); y[:n//2] = np.nan; y[-n//2:] = np.nan; return y
fMc = fM / (1 + ppm*1e-6); fTc = fT / (1 + ppm*1e-6)
hz_pm = -1/(13.3e-8 / 12020 * 1e12)  # Hz per pm of Pd (−0.0904 Hz/pm)… printed below
print('Pd: pm per Hz =', 13.3e-8/12020*1e12)
fig, ax = plt.subplots(4, 1, figsize=(9, 10), sharex=True)
ax[0].plot(m, sm(fM - fM[0]), label='fM raw (as measured)', color='#1f5fa8')
ax[0].plot(m, sm(fT - fT[0]), label='fT raw (6175 kHz mode)', color='#c0562a')
ax[0].set_ylabel('Δf (Hz)'); ax[0].legend(loc='upper left', fontsize=8)
ax[1].plot(m, sm(fMc - fMc[0]), label='fM clock-corrected', color='#1f5fa8')
ax[1].plot(m, sm(fTc - fTc[0]), label='fT clock-corrected', color='#c0562a')
ax[1].set_ylabel('Δf (Hz)'); ax[1].legend(loc='lower left', fontsize=8)
ax[2].plot(m, c['thickness_uncomp_nm']*1000, label='logged uncompensated', color='#555')
ax[2].plot(m, c['thickness_comp_nm']*1000, label='logged compensated (AT_1 profile!)', color='#2a8a4a', alpha=.8)
ax[2].set_ylabel('thickness (pm Pd)'); ax[2].legend(loc='upper left', fontsize=8)
a3 = ax[3]; a3.plot(m, c['zynq_die_c'], color='#7a3fa0', label='Zynq die (°C)'); a3.set_ylabel('die (°C)')
b3 = a3.twinx(); b3.plot(m, ppm, color='#999', label='clock_ppm applied'); b3.set_ylabel('clock corr. (ppm)')
a3.legend(loc='upper left', fontsize=8); b3.legend(loc='lower right', fontsize=8)
for e in ev:
    if e[1] == 'ZERO':
        x = (float(e[0]) - t[0]) / 60
        for a in ax: a.axvline(x, color='k', lw=.6, ls=':')
for x in (421.5/60, 683.5/60):
    for a in ax: a.axvline(x, color='r', lw=.6, ls='--')
ax[-1].set_xlabel('minutes since RUN_START (file qcm_run_2026-11-20_083553.csv; Pitaya clock wrong)')
ax[0].set_title('Only post-20 Nov run on rp-f0ea58: 15.9 min, ends in power loss. Dotted = ZERO, dashed = step events')
fig.tight_layout(); fig.savefig(out, dpi=110)

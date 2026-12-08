import sys, numpy as np, matplotlib
matplotlib.use('Agg'); import matplotlib.pyplot as plt
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2]); out = sys.argv[3]
t = c['timestamp_s']; s = t - t[0]; mn = s/60
fM, fT, ppm = c['freq_mass_hz'], c['freq_temp_hz'], c['clock_ppm']
fM0, fT0 = fM[0], fT[0]; r = fT0/fM0
def sm(x, n=30):
    y = np.convolve(x, np.ones(n)/n, mode='same'); y[:n//2] = np.nan; y[-n//2:] = np.nan; return y
die = np.convolve(c['zynq_die_c'], np.ones(300)/300, mode='same'); die[:150] = die[150]; die[-150:] = die[-151]
def w(x, a, b): j = (mn >= a) & (mn < b); return np.nanmean(x[j])
best = -((fM - fM0) - 0.25*(die - die[0])*1e-6*fM0)*10.30
best -= w(best, 6.3, 6.8)
z2 = [float(e[0]) - t[0] for e in ev if e[1] == 'ZERO'][1]/60
disp = c['thickness_uncomp_nm']*1000
Th = (fT - fT0) - r*(fM - fM0)
OPEN, CLOSE = 422/60, 685/60
fig, ax = plt.subplots(3, 1, figsize=(9, 9.5), sharex=True, gridspec_kw=dict(height_ratios=[2.2, 1, 1]))
for a in ax:
    a.axvspan(OPEN, CLOSE, color='#f2c14e', alpha=.18, lw=0)
    for x in (152/60, 805/60): a.axvline(x, color='#888', lw=.7, ls='--')
    a.axvline(z2, color='k', lw=.6, ls=':')
ax[0].plot(mn, sm(disp), color='#c0562a', label='GUI / logged thickness (lagged clock corr., 11.2 pm/Hz)')
ax[0].plot(mn, sm(best), color='#1f5fa8', label='best estimate (die-based clock, Sauerbrey 10.3 pm/Hz)')
ax[0].axhline(25, color='#c0562a', lw=.6, ls=':'); ax[0].axhline(13.7, color='#1f5fa8', lw=.6, ls=':')
ax[0].annotate('shutter open\n(thermal shock −12 pm)', (OPEN, -11), (OPEN-3.2, -14), fontsize=8, arrowprops=dict(arrowstyle='->', lw=.6))
ax[0].annotate('shutter closed\n(shock reverses)', (CLOSE, 20), (CLOSE+0.6, 4), fontsize=8, arrowprops=dict(arrowstyle='->', lw=.6))
ax[0].text(12.2, 26.5, 'display ≈ 25 pm', color='#c0562a', fontsize=8); ax[0].text(12.2, 12.2, 'deposit ≈ 14 pm (fit, 11–16)', color='#1f5fa8', fontsize=8)
ax[0].set_ylabel('Pd thickness (pm)'); ax[0].legend(loc='upper left', fontsize=8)
ax[0].set_title('23 Nov Pd deposition (qcm_run_2026-11-20_083553.csv): target 25 pm, deposited ≈ 14 pm (11–16)')
ax[1].plot(mn, sm(Th, 50), color='#7a3fa0')
ax[1].set_ylabel('fT − r·fM (Hz)\nthermal only')
ax[1].text(0.2, 0.7, 'mass and clock cancel; back to the pre-open value after closing', fontsize=8, transform=ax[1].transAxes, va='top')
ax[2].plot(mn, ppm*fM0*1e-6 - ppm[0]*fM0*1e-6, color='#c0562a', label='clock correction applied (480 s lag)')
ax[2].plot(mn, 0.25*(die - die[0])*fM0*1e-6, color='#1f5fa8', label='die-based, no lag (0.25 ppm/°C)')
ax[2].set_ylabel('Δ clock corr. on fM (Hz)'); ax[2].legend(loc='upper left', fontsize=8)
ax[2].set_xlabel('minutes since RUN_START (dotted: 2nd ZERO; dashed: equal-fraction steps at 2.5 and 13.4 min; shaded: shutter open)')
fig.tight_layout(); fig.savefig(out, dpi=110)

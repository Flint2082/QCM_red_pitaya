import sys, numpy as np
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2])
t = c['timestamp_s']; s = t - t[0]; mn = s/60
fM, fT, ppm = c['freq_mass_hz'], c['freq_temp_hz'], c['clock_ppm']
fM0 = fM[0]
z2 = [float(e[0]) for e in ev if e[1] == 'ZERO'][1] - t[0]
j = s >= z2 + 1
fMc_log = fM / (1 + ppm*1e-6)
i0 = np.argmax(s >= z2)
# software pm/Hz from regression of logged uncomp thickness on corrected fM
x = fMc_log[j] - fMc_log[i0]; y = c['thickness_uncomp_nm'][j]*1000
k_sw = np.polyfit(x, y, 1)
print('software: thickness_uncomp pm = %.3f * dfM_corr + %.3f' % tuple(k_sw))
def w(x, a, b): jj = (mn >= a) & (mn < b); return np.mean(x[jj])
disp = c['thickness_uncomp_nm']*1000; dispc = c['thickness_comp_nm']*1000
print('display (uncomp/comp) at W0 6.3-6.8: %.1f/%.1f (before 2nd ZERO, zeroed at 6.85)' % (w(disp,6.3,6.8), w(dispc,6.3,6.8)))
print('display just before close 11.2-11.4: %.1f / %.1f' % (w(disp,11.2,11.4), w(dispc,11.2,11.4)))
print('display min after open: %.1f' % disp[(mn>7)&(mn<8)].min())
print('display W1 12.3-13.35: %.1f / %.1f' % (w(disp,12.3,13.35), w(dispc,12.3,13.35)))
print('display W3 15.3-15.95: %.1f / %.1f' % (w(disp,15.3,15.95), w(dispc,15.3,15.95)))
# reconciliation W(zero2: 6.85..6.87) -> W1
zz = (mn >= z2/60) & (mn < z2/60 + 0.05)
dfM_raw = w(fM, 12.3, 13.35) - fM[zz].mean()
dclk_log = w(ppm, 12.3, 13.35) - ppm[zz].mean()
die = np.convolve(c['zynq_die_c'], np.ones(300)/300, mode='same')
ddie = w(die, 12.3, 13.35) - die[zz].mean()
sau = 10.30; sw = k_sw[0]
print(f'\nZERO(6.85) -> W1: raw dfM {dfM_raw:+.3f} Hz; logged clock change {dclk_log:+.4f} ppm = {dclk_log*fM0*1e-6:+.3f} Hz; die change {ddie:+.3f} C -> {0.25*ddie:.4f} ppm = {0.25*ddie*fM0*1e-6:+.3f} Hz')
a = -(dfM_raw - dclk_log*fM0*1e-6)*(-sw)  # display convention
print(f'  display-style (lagged clock, {-sw:.2f} pm/Hz): {-(dfM_raw - dclk_log*fM0*1e-6)*(-sw):.1f} pm')
print(f'  die clock k=0.25, {-sw:.2f} pm/Hz:            {-(dfM_raw - 0.25*ddie*fM0*1e-6)*(-sw):.1f} pm')
print(f'  die clock k=0.25, Sauerbrey {sau} pm/Hz:     {-(dfM_raw - 0.25*ddie*fM0*1e-6)*sau:.1f} pm')
# rate during open from best-estimate mass curve, after shock ~ (7.5-11.3)
dies = die
mcurve = -((fM - fM0) - 0.25*(dies - dies[0])*1e-6*fM0)*sau
mcurve -= w(mcurve, 6.3, 6.8)
p = np.polyfit(mn[(mn>8)&(mn<11.3)], mcurve[(mn>8)&(mn<11.3)], 1)
print(f'\napparent slope during open 8-11.3 min (incl. thermal): {p[0]:.2f} pm/min')
print(f'open duration: {(685-422)/60:.2f} min -> average rate {15.1/((685-422)/60):.2f} pm/min = {15.1/(685-422):.3f} pm/s')
np.save(sys.argv[3], np.vstack([mn, mcurve, disp, dispc]))

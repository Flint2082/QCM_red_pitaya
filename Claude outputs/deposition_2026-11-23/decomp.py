import sys, numpy as np
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2])
t = c['timestamp_s']; s = t - t[0]; mn = s/60
fM, fT = c['freq_mass_hz'], c['freq_temp_hz']
fM0, fT0 = fM[0], fT[0]; r = fT0/fM0
print('r = fT0/fM0 =', r)
die = c['zynq_die_c']
k = 300  # 30 s running mean of die
dies = np.convolve(die, np.ones(k)/k, mode='same'); dies[:k//2] = dies[k//2]; dies[-k//2:] = dies[-k//2-1]
M = fM - fM0; T = fT - fT0
Th = T - r*M          # clock- and mass-free (thermal only)
def w(x, a, b): j = (mn >= a) & (mn < b); return np.mean(x[j])
wins = {'W0 pre-open 6.3-6.8': (6.3, 6.8), 'W1 post-close 12.3-13.3': (12.3, 13.35), 'W2 end 14.0-15.0': (14.0, 15.0), 'W3 end 15.3-15.9': (15.3, 15.95),
        'Wa start 0-0.5': (0, 0.5), 'Wo open 10.8-11.35': (10.8, 11.36)}
print(f"{'window':26s} {'fM raw':>8s} {'fT raw':>8s} {'Theta':>8s} {'die':>7s} {'clk_log':>8s}")
for n_, (a, b) in wins.items():
    print(f'{n_:26s} {w(M,a,b):8.3f} {w(T,a,b):8.3f} {w(Th,a,b):8.3f} {w(dies,a,b):7.3f} {w(c["clock_ppm"],a,b):8.4f}')
# mass+clock combination: fM projected along (1, r) after removing thermal along direction rho_h
# fM_massclock = (fT - rho*fM)/(r - rho) ... general: M = mc + h, T = r*mc + rho*h  => mc = (T - rho*M)/(r - rho)
pm_per_hz_sw = 13.3e-8/12020*1e12
f = fM0; sauer = 1/(2*f**2/np.sqrt(2648*2.947e10)) / 12020 * 1e12
print(f'pm Pd per Hz: software {pm_per_hz_sw:.2f}, Sauerbrey at {f/1e6:.4f} MHz {sauer:.2f}')
for kappa in (0.0, 0.20, 0.25, 0.30):
    clkHz = kappa*(dies - dies[0])*1e-6*fM0
    Mc = M - clkHz; Tc = T - kappa*(dies-dies[0])*1e-6*fT0
    for rho in (None, 0.65):
        if rho is None: mc = Mc; lab = 'fM only'
        else: mc = (Tc - rho*Mc)/(r - rho); lab = f'remove thermal dir {rho}'
        d1 = w(mc, 12.3, 13.35) - w(mc, 6.3, 6.8); d2 = w(mc, 15.3, 15.95) - w(mc, 6.3, 6.8)
        print(f'kappa {kappa:.2f} {lab:24s}: deposit to W1 {-d1*sauer:6.1f} pm, to W3 {-d2*sauer:6.1f} pm (Sauerbrey)')

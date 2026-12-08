import sys, numpy as np
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2])
t = c['timestamp_s']; s = t - t[0]
fM, fT = c['freq_mass_hz'], c['freq_temp_hz']; fM0, fT0 = fM[0], fT[0]; r = fT0/fM0
b = np.floor(s).astype(int); n = b.max()+1
bm = lambda x: np.bincount(b, weights=x, minlength=n)/np.bincount(b, minlength=n)
sec = np.arange(n); M = bm(fM-fM0); Th = bm((fT-fT0) - r*(fM-fM0)); die = bm(c['zynq_die_c'])
die = np.convolve(die, np.ones(31)/31, mode='same'); die[:15] = die[15]; die[-15:] = die[-16]
die -= die[0]
def fit(pre, post, use_step=True, kappa=None, label=''):
    sel = np.zeros(n, bool)
    for a, z in pre + post: sel |= (sec >= a) & (sec < z)
    after = (sec >= 690).astype(float); step13 = (sec >= 806).astype(float)
    cols = [np.ones(n), after, Th]; names = ['a', 'D', 'g']
    y = M.copy()
    if kappa is None: cols.append(die*1e-6*fM0); names.append('kappa')
    else: y = y - kappa*die*1e-6*fM0
    if use_step and any(z > 806 for _, z in post): cols.append(step13); names.append('step13')
    X = np.vstack(cols).T[sel]; p, res, *_ = np.linalg.lstsq(X, y[sel], rcond=None)
    rms = np.sqrt(np.mean((X@p - y[sel])**2))
    d = dict(zip(names, p))
    print(f"{label:48s} D {d['D']:+.3f} Hz -> {-d['D']*10.30:5.1f} pm | g {d['g']:+.2f} | kappa {d.get('kappa', kappa):.3f} | step13 {d.get('step13', np.nan):+.3f} | rms {rms:.3f} Hz")
pre = [(30, 405)]; post_a = [(735, 803)]; post_b = [(735, 803), (812, 954)]
fit(pre, post_a, label='pre 0.5-6.75 / post 12.25-13.38, free kappa')
fit(pre, post_b, label='pre / post 12.25-15.9 (13.4 step fitted), free k')
for k in (0.20, 0.25, 0.30):
    fit(pre, post_a, kappa=k, label=f'pre / post 12.25-13.38, kappa {k}')
    fit(pre, post_b, kappa=k, label=f'pre / post to 15.9, step fitted, kappa {k}')
fit([(200, 405)], [(750, 803)], kappa=0.25, label='short: pre 3.3-6.75 / post 12.5-13.38, k .25')
fit([(30, 405)], [(780, 803)], kappa=0.25, label='pre / post 13.0-13.38 only, k .25')

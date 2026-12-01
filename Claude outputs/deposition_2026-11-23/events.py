import sys, numpy as np
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2])
t = c['timestamp_s']; s = t - t[0]
fM, fT = c['freq_mass_hz'], c['freq_temp_hz']
# 1-s means
n = int(s[-1]) 
b = np.floor(s).astype(int)
def bm(x): return np.bincount(b, weights=x, minlength=n+1) / np.maximum(np.bincount(b, minlength=n+1), 1)
M, T, A, AT, D = bm(fM - fM[0]), bm(fT - fT[0]), bm(c['amp_mass']), bm(c['amp_temp']), bm(c['zynq_die_c'])
dM = np.diff(M); dT = np.diff(T)
# robust background of 1-s differences
mad = lambda x: 1.4826*np.median(np.abs(x - np.median(x)))
print('1-s diff noise: fM', mad(dM), 'fT', mad(dT))
thr = 6*mad(dM)
idx = np.where((np.abs(dM) > thr) | (np.abs(dT) > 6*mad(dT)))[0]
print('seconds with |d| > 6 sigma:')
for i in idx: print(f'  {i:4d}s ({i/60:5.2f} min)  dfM {dM[i]:+.3f}  dfT {dT[i]:+.3f}  ratio dT/dM {dT[i]/dM[i] if dM[i] else np.nan:+.2f}  ampM {A[i]:.0f} ampT {AT[i]:.0f}')
# step sizes: 10 s before vs 3-13 s after onset for clustered events
def step(i0, pre=8, gap=2, post=8):
    a = slice(i0-pre, i0); z = slice(i0+gap, i0+gap+post)
    return M[z].mean()-M[a].mean(), T[z].mean()-T[a].mean()
for name, i0 in [('2.6 min', 155), ('open? 7.0', 421), ('close? 11.4', 683), ('13.4', 803)]:
    # refine onset as the first big diff near i0
    w = np.arange(i0-10, i0+10); w = w[(w>=0)&(w<len(dM))]
    k = w[np.argmax(np.abs(dM[w]))]
    sm_, st_ = step(k)
    print(f'{name}: onset ~{k}s ({k/60:.2f} min)  step fM {sm_:+.3f} fT {st_:+.3f}  ratio {st_/sm_:+.2f}')

"""Which coefficients and which density produced the March trace?"""
import numpy as np, sys
trace, cal = sys.argv[1], sys.argv[2]
d = np.genfromtxt(trace, skip_header=1)
t = (d[:, 0] - d[0, 0]) / 1000; comp = d[:, 5]; unc = d[:, 6]; T = d[:, 7]
c = np.genfromtxt(cal, delimiter=",", names=True)
pM = np.polyfit(c["Temp"], c["Freq_M"], 3); pT = np.polyfit(c["Temp"], c["Freq_T"], 3)
print("cubic fit of calibration_data.csv (fM_3..fM_0):", pM)
print("                              (fT_3..fT_0):", pT)
git = dict(fM_1=9.159340464734298, fM_2=-0.10904938259265566, fM_3=0.00037590534093399105,
           fT_1=-231.43245120384452, fT_2=1.2282423071087347, fT_3=-0.0025499455088113026)
pMg = np.array([git["fM_3"], git["fM_2"], git["fM_1"], 0.0])
pTg = np.array([git["fT_3"], git["fT_2"], git["fT_1"], 0.0])
for name, p in (("fM", pMg), ("fT", pTg)):
    print(name, "slope at 25 C (git file):", np.polyval(np.polyder(p), 25.0))
# c - u = -(pM(T) - pM(Ts)) / HzPerNm  ->  regress
Ts = T[0]
x = np.polyval(pMg, T) - np.polyval(pMg, Ts)
y = comp - unc
A = np.column_stack([x, np.ones_like(x)])
k, *_ = np.linalg.lstsq(A, y, rcond=None)
r = y - A @ k
print(f"c-u = {k[0]:.5f} * [pM_git(T)-pM_git(Ts)] + {k[1]:.4f}; resid rms {r.std():.4f} trace-nm, max {abs(r).max():.4f}")
hz_per_nm = -1 / k[0]
print(f"=> {hz_per_nm:.3f} Hz per trace-nm; density = {hz_per_nm / (121000 * 32e-6 / 1000):.0f} kg/m^3 (A = 32e-6, fM_0 = 121000)")
# same test with a linear pM (to show the curvature is also matched)
x1 = T - Ts
k1, *_ = np.linalg.lstsq(np.column_stack([x1, np.ones_like(x1)]), y, rcond=None)
print(f"linear-in-T alternative resid rms {(y - np.column_stack([x1, np.ones_like(x1)]) @ k1).std():.4f}")
print(f"total deposit {unc[-1]-unc[0]:.2f} trace-nm = {(unc[-1]-unc[0])*hz_per_nm:.0f} Hz = {(comp[-1]-comp[0])*hz_per_nm/144.5:.2f} nm gold (comp, 144.5 Hz/nm)")

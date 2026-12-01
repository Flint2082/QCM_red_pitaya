import numpy as np, sys
p = sys.argv[1]
d = np.genfromtxt(p, skip_header=1)
t = (d[:,0]-d[0,0])/1000; I=d[:,1]; Vs=d[:,2]; V=d[:,3]; ref=d[:,4]; comp=d[:,5]; unc=d[:,6]; T=d[:,7]
print("n", len(t), "dt med", np.median(np.diff(t)), "dur min", t[-1]/60)
for m in range(0, int(t[-1]/60)+1, 1):
    i = np.argmin(abs(t-m*60))
    print(f"{m:3d} min I={I[i]:6.1f} V={V[i]:5.2f} ref={ref[i]:7.3f} unc={unc[i]:8.3f} comp={comp[i]:8.3f} c-u={comp[i]-unc[i]:7.3f} T={T[i]:6.2f}")

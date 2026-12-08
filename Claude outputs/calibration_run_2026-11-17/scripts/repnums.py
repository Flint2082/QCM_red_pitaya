import os, numpy as np
from common import *
C = np.load(os.path.join(D, "compare.npy"), allow_pickle=True).item()
R = C["17"]; c = R["c"]
def br(TT, off):
    u = (TT - 40) / 25; return sum(c[off + k] * u ** k for k in range(4))
print("T   H    C    mid  gap")
for TT in range(15, 70, 5):
    print(TT, round(br(TT, 0), 2), round(br(TT, 4), 2), round((br(TT, 0) + br(TT, 4)) / 2, 2), round(br(TT, 0) - br(TT, 4), 2))
c16 = C["16"]["c"]
print("16 Nov gap", [round(sum(c16[k] * ((TT-40)/25) ** k for k in range(4)) - sum(c16[4+k] * ((TT-40)/25) ** k for k in range(4)), 1) for TT in range(20, 70, 5)])
c13 = C["13"]["c"]
print("13 Nov gap", [round(sum(c13[k] * ((TT-40)/25) ** k for k in range(4)) - sum(c13[4+k] * ((TT-40)/25) ** k for k in range(4)), 1) for TT in range(20, 70, 5)])
# old vs new profile: compensation difference on today's data
pn, po = profile(), profile("infi2439_SC_2_20261113_high_B_mode")
z = np.load(os.path.join(D, "cont.npz"))
Tn, rn = resid(pn, z["fMc"], z["fTc"]); To, ro = resid(po, z["fMc"], z["fTc"])
i25 = np.argmin(np.abs(Tn - 25))
dd = (ro - rn) - (ro - rn)[i25]
print("old-new profile comp difference (rel 25C): range", dd.min(), dd.max())
for TT in [15, 25, 35, 45, 55, 65]:
    k = np.abs(Tn - TT) < 0.3
    print("  ", TT, np.median(dd[k]))
print("old-new crystal T diff:", np.percentile(To - Tn, [0, 50, 100]))
print("residual p2p new profile:", np.ptp(rn), "old:", np.ptp(ro))
cl = z["comp_logged"]; print("logged comp freq p2p", np.nanmax(cl) - np.nanmin(cl), "first", cl[0], "min", np.nanmin(cl), "max", np.nanmax(cl))
print("die range", np.nanmin(z["die"]), np.nanmax(z["die"]))
print("ampT range", np.nanmin(z["ampT"]), np.nanmax(z["ampT"]), "ampM", np.nanmin(z["ampM"]), np.nanmax(z["ampM"]))
# conversions
ms = 1.33e-7; rho = 12020
print("1 Hz =", ms / rho * 1e9, "nm at 12.02 g/cm3")

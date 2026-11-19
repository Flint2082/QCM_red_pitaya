"""Duhem-type hysteresis state driven by the crystal's own temperature:
   ds = (sign(dT) - s) |dT| / theta ;  r = m(T) + A s (+ b rate)."""
import os
import numpy as np
from common import *
C = np.load(os.path.join(D, "compare.npy"), allow_pickle=True).item()

def smooth(x, n):
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), k, mode="valid")

def state(T, theta, n=30):
    Ts = smooth(T, n)
    dT = np.diff(Ts, prepend=Ts[0])
    s = np.zeros_like(T); dec = np.ones_like(T)
    si, di = 0.0, 1.0
    for i, x in enumerate(dT):
        f = min(abs(x) / theta, 1.0)
        si += (np.sign(x) - si) * f
        di *= (1 - f)
        s[i], dec[i] = si, di
    return s, dec

def design(T, s, dec, rate, use_rate=True):
    u = (T - 40) / 25
    cols = [u ** k for k in range(4)] + [s, dec]
    if use_rate: cols.append(rate)
    return np.array(cols).T

def fit(run, theta, n, use_rate=True, mask=None):
    T, r, rate = run["T"], run["r"], run["rate"]
    s, dec = state(T, theta, n)
    X = design(T, s, dec, rate, use_rate)
    ok = np.isfinite(r) & np.isfinite(rate) if mask is None else mask
    c, *_ = np.linalg.lstsq(X[ok], r[ok], rcond=None)
    e = r - X @ c
    return c, e, s

R = C["17"]
best = None
for theta in [6, 10, 15, 20, 25, 30, 40, 60, 100]:
    c, e, s = fit(R, theta, 30)
    rms = np.sqrt(np.nanmean(e ** 2))
    print(f"theta {theta:4.1f} C: rms {rms:.3f} Hz, A {c[4]:+.2f} Hz, rate {c[6]:+.3f}")
    if best is None or rms < best[0]: best = (rms, theta, c)
rms, theta, c = best
print("best theta", theta, "A", c[4], "coeffs", c)
# without the model: profile residual as-is
r = R["r"]; print("17 Nov: profile alone rms", np.sqrt(np.nanmean((r - np.nanmean(r)) ** 2)), "p2p", np.nanmax(r) - np.nanmin(r))
# validate on 16 Nov: keep m(T) shape, A, theta, rate from 17 Nov; refit only an offset and the start-state term
R16 = C["16"]
n16 = 6
s16, dec16 = state(R16["T"], theta, n16)
X16 = design(R16["T"], s16, dec16, R16["rate"])
pred = X16[:, :4] @ c[:4] + c[4] * s16 + c[6] * R16["rate"]
ok = np.isfinite(R16["r"]) & np.isfinite(pred)
Xo = np.column_stack([np.ones(ok.sum()), dec16[ok]])
k, *_ = np.linalg.lstsq(Xo, R16["r"][ok] - pred[ok], rcond=None)
e16 = R16["r"][ok] - pred[ok] - Xo @ k
r16 = R16["r"][ok]
# skip the first 60 min (50 C soak + first move) where the start state matters
late = (R16["t"][ok] > 60)
print("16 Nov held-out: profile alone rms", np.sqrt(np.mean((r16[late] - r16[late].mean()) ** 2)), "p2p", np.ptp(r16[late]),
      " | with 17-Nov hysteresis model rms", np.sqrt(np.mean(e16[late] ** 2)), "p2p", np.ptp(e16[late]))
np.save(os.path.join(D, "hmodel.npy"), dict(theta=theta, c=c, s17=fit(R, theta, 30)[2], e17=fit(R, theta, 30)[1], s16=s16, e16=e16, ok16=ok, k16=k), allow_pickle=True)
# excursion table from the model: start after a long cooling leg (s=-1), go up dT and back
print("excursion error (model): start on cooling branch s=-1, heat by dT, cool back")
for dT in [1, 2, 5, 10, 20, 30]:
    s = -1.0
    f = min(dT / theta, 1)
    s = s + (1 - s) * (1 - np.exp(-dT / theta))
    s_up = s
    s = s + (-1 - s) * (1 - np.exp(-dT / theta))
    print(f"  dT {dT:3d} C: state after heating {s_up:+.2f} (r shift {c[4]*(s_up+1):+.2f} Hz), after return {s:+.2f} -> residual change {c[4]*(s+1):+.2f} Hz")

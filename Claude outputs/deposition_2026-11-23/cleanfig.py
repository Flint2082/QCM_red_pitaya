"""Deposition with the board-temperature (clock) term removed; deposit, shutter time and rate marked.

python cleanfig.py <dir with load.py> <csv> <out.png> [kappa]
"""
import sys, numpy as np, matplotlib
matplotlib.use('Agg'); import matplotlib.pyplot as plt
sys.path.insert(0, sys.argv[1]); from load import load
c, ev = load(sys.argv[2]); out = sys.argv[3]
KAPPA = float(sys.argv[4]) if len(sys.argv) > 4 else 0.25   # ppm/°C, clock vs Zynq die temperature
SAU = 10.30                                                  # pm Pd per Hz (Sauerbrey, 5.97 MHz)
OPEN_S, CLOSE_S = 422, 685                                   # shutter, s since RUN_START
STEP_S = (152, 805)                                          # equal-fraction steps of unknown cause

t = c['timestamp_s']; s = t - t[0]
fM, fT = c['freq_mass_hz'], c['freq_temp_hz']; fM0, fT0 = fM[0], fT[0]; r = fT0/fM0
b = np.floor(s).astype(int); n = b.max() + 1
bm = lambda x: np.bincount(b, weights=x, minlength=n)/np.bincount(b, minlength=n)
sec = np.arange(n); mn = (sec + 0.5)/60
M = bm(fM - fM0); Th = bm((fT - fT0) - r*(fM - fM0)); die = bm(c['zynq_die_c'])
die = np.convolve(die, np.ones(31)/31, mode='same'); die[:15] = die[15]; die[-15:] = die[-16]
die -= die[0]

board = KAPPA*die*1e-6*fM0                     # Hz on fM from the board clock
pre = (sec >= 378) & (sec < 408)               # just before opening (2nd ZERO at 411 s)
post = (sec >= 780) & (sec < 803)              # thermal-only signal back at its pre-open value
raw = -M*SAU; raw -= raw[pre].mean()
clean = -(M - board)*SAU; clean -= clean[pre].mean()
boardpm = -board*SAU; boardpm -= boardpm[pre].mean()
dep = clean[post].mean()
dur = CLOSE_S - OPEN_S
rate = dep/(dur/60)
print(f'kappa {KAPPA}: deposit {dep:.1f} pm, open {dur} s, rate {rate:.2f} pm/min ({dep/dur:.3f} pm/s)')
print(f'theta pre {Th[pre].mean():+.3f} post {Th[post].mean():+.3f} Hz')

def sm(x, k=5):
    y = np.convolve(x, np.ones(k)/k, mode='same'); y[:k//2] = np.nan; y[-(k//2):] = np.nan; return y

INK, MUTED, BLUE, GREY, AMBER, ORANGE = '#1d1d1f', '#6b6b70', '#2a78d6', '#b9b9bf', '#f2c14e', '#d95926'
plt.rcParams.update({'font.size': 10, 'axes.edgecolor': '#c8c8cc', 'axes.labelcolor': INK,
                     'xtick.color': MUTED, 'ytick.color': MUTED, 'axes.spines.top': False, 'axes.spines.right': False})
fig, (ax, bx) = plt.subplots(2, 1, figsize=(10.5, 7.6), sharex=True,
                             gridspec_kw=dict(height_ratios=[3.2, 1], hspace=0.08))
o, cl = OPEN_S/60, CLOSE_S/60
last = STEP_S[1]
for a in (ax, bx):
    a.axvspan(o, cl, color=AMBER, alpha=.22, lw=0, zorder=0)
    a.grid(axis='y', color='#ececef', lw=.8); a.set_axisbelow(True)
    for x in STEP_S: a.axvline(x/60, color=GREY, lw=.8, ls=(0, (3, 3)), zorder=1)

ok = sec < last
ax.plot(mn, sm(raw), color=GREY, lw=1.3, label='without the board-temperature correction')
ax.plot(mn[ok], sm(clean)[ok], color=BLUE, lw=2, label='board-temperature (clock) term removed')
ax.plot(mn[~ok], sm(clean)[~ok], color=BLUE, lw=2, alpha=.3)

ax.axhline(0, color=INK, lw=.8, ls=(0, (1, 2)))
ax.axhline(dep, color=INK, lw=.8, ls=(0, (1, 2)))
ax.plot([o, cl], [0, dep], color=ORANGE, lw=1.8, ls=(0, (6, 3)), zorder=4)

XR = 18.7                                       # right margin holds the deposit bracket
xb = 16.3
ax.annotate('', (xb, dep), (xb, 0), arrowprops=dict(arrowstyle='<->', color=INK, lw=1.4, shrinkA=0, shrinkB=0))
ax.text(xb + 0.15, dep/2 + 1.2, f'≈ {dep:.0f} pm Pd\ndeposited', ha='left', va='bottom', fontsize=13, fontweight='bold', color=INK)
ax.text(xb + 0.15, dep/2 + 0.4, 'range 11–16 pm\n(clock tempco 0.20–0.30)\n≈ 0.06 monolayer', ha='left', va='top', fontsize=8.5, color=MUTED)

ax.text((o + cl)/2, 31.5, f'shutter open  {dur//60} min {dur % 60} s', ha='center', va='center', fontsize=12, fontweight='bold', color=INK)
ax.text((o + cl)/2, 29.2, f'{o:.2f} → {cl:.2f} min', ha='center', va='center', fontsize=9, color=MUTED)
ax.text(o + 0.2, 9.6, f'average rate\n{rate:.1f} pm/min', ha='left', va='bottom', fontsize=10.5, fontweight='bold', color=ORANGE)
ax.text(o + 0.2, 9.3, f'= {dep/dur:.3f} pm/s', ha='left', va='top', fontsize=9, color=ORANGE)

ax.annotate('thermal shock of the\nopen shutter (reverses\non closing)', (o + 0.35, -11.5), (o + 1.05, -14.5),
            fontsize=8.5, color=MUTED, va='center', arrowprops=dict(arrowstyle='-', color=MUTED, lw=.7))
ax.text(last/60 + 0.08, -2.0, 'after a step of\nunknown cause\n(not used)', fontsize=8, color=MUTED, va='top')
ax.text(0.3, -1.2, 'level just before opening = 0', fontsize=8.5, color=MUTED, va='top')

ax.set_ylim(-17, 34); ax.set_ylabel('Pd thickness (pm)')
ax.legend(loc='lower left', frameon=False, fontsize=9)
ax.set_title('23 Nov Pd deposition (target 25 pm), board-temperature term removed', loc='left', fontsize=12, color=INK)

bx.plot(mn, sm(boardpm), color=MUTED, lw=1.6)
bx.set_ylabel('subtracted (pm)')
bx.text(5.6, 5.5, f'board-temperature term: the Zynq die warms {die[-1]:.2f} °C during the run (boot warm-up),\n'
        f'clock {KAPPA} ppm/°C, no lag; grey − this = blue', fontsize=8.5, color=MUTED, va='center')
bx.set_xlabel('minutes since RUN_START')
bx.set_xlim(0, XR); bx.set_xticks(range(0, 17, 2))
fig.text(0.01, 0.035,f'qcm_run_2026-11-20_083553.csv · Sauerbrey {SAU} pm/Hz · zero = mean over 6.3–6.8 min · deposit read at 13.0–13.4 min, '
         'where fT − r·fM is back at its pre-open value\ndashed grey lines: equal-fraction steps of unknown cause at 2.5 and 13.4 min',
         fontsize=7.5, color=MUTED, va='top')
fig.savefig(out, dpi=150, bbox_inches='tight')

"""AUTO-CONFIG: find the crystal's two modes, null the reference arm, lock.

What an operator otherwise does by hand on a new crystal or cable:

0. A rough null of the reference (ref_gain) over the mass-mode search range, so
   that a badly compensated cable does not hide the modes (see
   prenull_reference); skipped on a bitstream without ref_gain.
1. Mass mode. Oscillator 1 sweeps upward from `start` (5 MHz) in `step`
   (1 kHz) steps until a point stands out of the background. That spot is swept
   finely and, if a resonance is there, the PLL is asked to lock on it. The first
   mode it can lock is the mass mode: a thickness-shear fundamental is the lowest
   mode of the crystal, its anharmonics lie above it, so sweeping upward meets it
   first.
2. Temperature mode. First ref_gain is set to take as much of the background
   as it can out of the window about to be swept (a rough null over 13 points
   spread across it), so that a badly compensated cable does not bury a weak
   mode. Oscillator 2 then sweeps `span` (50 kHz) around fM times `ratio`, the
   fT/fM of the active crystal, and the strongest few modes there are each
   swept finely. Of the two strongest, the higher one is taken (`pick` =
   "upper"; "lower" takes the lower one).
3. Reference null. ref_gain is set so that the background left in the error
   signal at the temperature mode has no component in the direction the lock
   reads. That mode is the one nulled because it is the weak one: the mass mode
   is strong enough not to care. Skipped on a bitstream without ref_gain.
4. Lock. The worker releases both PLLs on the two frequencies found.

Modes are found as departures from a fitted smooth background, never from the
raw amplitude or phase. Before the null the background can be as large as a
weak mode, which then shows as a dip or a lopsided wiggle rather than a peak,
and whose phase may not cross the lock point at all. With the background taken
out what is left is the crystal's own response, and its size is the mode's
strength — the diameter of its admittance circle, in demodulated amplitude
units, so the two modes are ranked on what they are rather than on how they
happen to add to the background.

The hardware is reached only through the `io` object the worker passes in (see
QCMWorker._run_autoset), so the search can be exercised against a simulated
crystal.
"""

import math
import time
from collections import deque
from dataclasses import dataclass, field, asdict

import numpy as np


# A point stands out of the background when the crystal's share of it is this
# many noise sigmas, and at least MIN_STRENGTH in demodulated amplitude units:
# without the floor a sweep with almost no noise would flag the background's own
# curvature.
DETECT_SIGMA = 8.0
MIN_STRENGTH = 5.0
# |complex Gaussian noise| has its median at 1.1774 per-component sigmas.
RAYLEIGH_MEDIAN = 1.1774

# Mass-mode search.
MASS_WINDOW = 15          # points the background line is fitted through
MASS_WARMUP = 8           # residuals collected before anything is flagged
MASS_FINE_HALF = 1500.0   # Hz either side of a flagged point, swept finely
MASS_FINE_STEP = 20.0     # Hz
MAX_MODE_WIDTH = 800.0    # Hz; a broader bump is the background, not a resonance
MASS_LOCK_TOL = 300.0     # Hz the lock may land from the peak and still be this mode

# Temperature-mode search.
TEMP_MIN_SEP = 400.0      # Hz; peaks closer than this are one mode
TEMP_MAX_REFINE = 4       # strongest peaks swept finely
TEMP_FINE_HALF = 300.0    # Hz either side
TEMP_FINE_STEP = 10.0     # Hz
CAPTURE_HALF = 2048.0     # Hz; a PLL started on a frequency finds a mode this far from it

# Reference null. A rough one over the temperature-mode window before it is
# searched (PRENULL_POINTS spread over it, no mode known yet), the exact one at
# fT afterwards (NULL_POINTS kept clear of the modes found).
PRENULL_POINTS = 13
NULL_POINTS = 24          # background points measured at two weights
NULL_CLEAR = 1500.0       # Hz they keep from every mode found
NULL_DELTA = 0.05         # relative change of ref_gain used to measure its effect
NULL_MODE_FRACTION = 0.25 # NULL REFERENCE: modes this fraction of the strongest near fT count


class AutoSetAborted(Exception):
    pass


class AutoSetFailed(Exception):
    pass


@dataclass
class AutoSetConfig:
    start: float = 5.0e6      # Hz, mass-mode search from here upward
    stop: float = 6.0e6       # Hz
    step: float = 1000.0      # Hz
    ratio: float = 1.0987     # fT/fM the temperature-mode search is centred on
    span: float = 50e3        # Hz, full width of the temperature-mode search
    b_step: float = 100.0     # Hz
    settle: float = 0.02      # s per point
    pick: str = "upper"       # of the two strongest temperature-area modes
    pick_min_ratio: float = 0.0  # the second-strongest competes from this fraction of the strongest
    null: bool = True         # set ref_gain


@dataclass
class Mode:
    freq: float       # Hz
    strength: float   # crystal's share of the response at the peak (amplitude units)


@dataclass
class AutoSetResult:
    ok: bool
    message: str
    kind: str = "autoset"   # "autoset" (run) or "null" (run_null)
    freq_mass: float | None = None
    freq_temp: float | None = None
    strength_mass: float | None = None
    strength_temp: float | None = None
    modes: list = field(default_factory=list)   # temperature-area modes, by frequency
    ref_gain: float | None = None               # weight set by the null, None = not set
    ref_gain_limited: bool = False              # the null wanted more than the register holds
    # Background left at the temperature mode after the null, as a fraction of its
    # strength: the part the lock reads, and all of it.
    leftover_lock: float | None = None
    leftover_total: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------
# Background fitting
# --------------------------------------------------

class _Background:
    """A polynomial through complex sweep data, refitted without the points that
    stand out of it until those stop changing: the crystal's modes are excluded
    by their own size, and what is left fits the smooth background."""

    def __init__(self, f, z, deg: int, iters: int = 8, clip: float = 4.0):
        f = np.asarray(f, float)
        z = np.asarray(z, complex)
        self._c = float(f.mean())
        self._w = float(np.ptp(f)) or 1.0
        x = self._x(f)
        keep = np.ones(len(f), bool)
        for _ in range(iters):
            if keep.sum() <= deg + 2:
                break
            self._re = np.polyfit(x[keep], z.real[keep], deg)
            self._im = np.polyfit(x[keep], z.imag[keep], deg)
            r = z - self(f)
            self.sigma = float(np.median(np.abs(r[keep]))) / RAYLEIGH_MEDIAN
            new = np.abs(r) <= clip * max(self.sigma, 1e-12)
            if new.sum() < max(deg + 3, len(f) // 2) or np.array_equal(new, keep):
                break
            keep = new
        self.resid = z - self(f)

    def _x(self, f):
        return (np.asarray(f, float) - self._c) / self._w

    def __call__(self, f):
        x = self._x(f)
        return np.polyval(self._re, x) + 1j * np.polyval(self._im, x)


def _vertex(f, m, i):
    """Peak frequency and height from a parabola through the top three points."""
    if 0 < i < len(m) - 1:
        a, b, c = m[i - 1], m[i], m[i + 1]
        den = a - 2 * b + c
        if den < 0:
            d = 0.5 * (a - c) / den
            return f[i] + d * (f[1] - f[0]), b - 0.25 * (a - c) * d
    return f[i], m[i]


def _width(f, m, i):
    """Full width at half the peak height, from the points either side of it."""
    half = m[i] / 2
    lo = i
    while lo > 0 and m[lo - 1] > half:
        lo -= 1
    hi = i
    while hi < len(m) - 1 and m[hi + 1] > half:
        hi += 1
    return (hi - lo + 1) * (f[1] - f[0])


def _peaks(f, m, threshold, min_sep):
    """Local maxima above threshold, strongest first, none within min_sep of a
    stronger one."""
    idx = [i for i in range(len(m)) if m[i] > threshold
           and (i == 0 or m[i] >= m[i - 1]) and (i == len(m) - 1 or m[i] >= m[i + 1])]
    idx.sort(key=lambda i: -m[i])
    chosen = []
    for i in idx:
        if all(abs(f[i] - f[j]) >= min_sep for j in chosen):
            chosen.append(i)
    return chosen


# --------------------------------------------------
# Progress
# --------------------------------------------------
# What a run is going to do, stage by stage, so the GUI can say how far along it
# is: the probes of each stage (one settle and read each, nearly the same time
# every one) and its lock attempts. The searches stop early when they find
# their mode, or go round again when a close look finds nothing, so this is a
# plan rather than a promise: Progress follows the stages as they come, measures
# what a probe and a lock really take, and keeps the fraction from going back.

@dataclass
class Stage:
    name: str        # the name io.stage announces it by
    probes: int      # points it takes
    locks: int = 0   # lock attempts it makes


def _count(half: float, step: float) -> int:
    """Points of np.arange(c - half, c + half + 1e-6, step), the grids below."""
    return len(np.arange(-half, half + 1e-6, step))


def plan(cfg: AutoSetConfig, nulls: bool = True) -> list:
    """The stages of run(); nulls: the bitstream has the ref_gain register. Ends
    with the lock the worker makes on what was found."""
    n_mass = int(math.floor((cfg.stop - cfg.start) / cfg.step)) + 1
    half = math.floor(cfg.span / 2 / cfg.b_step) * cfg.b_step
    null = cfg.null and nulls
    stages = [Stage("prenull", 2 * PRENULL_POINTS)] if null else []
    stages += [Stage("mass", n_mass), Stage("mass_fine", _count(MASS_FINE_HALF, MASS_FINE_STEP)),
               Stage("mass_lock", 0, 1)]
    if null:
        stages.append(Stage("prenull", 2 * PRENULL_POINTS))
    stages += [Stage("temp", _count(half, cfg.b_step)),
               Stage("temp_fine", TEMP_MAX_REFINE * _count(TEMP_FINE_HALF, TEMP_FINE_STEP))]
    if null:
        stages.append(Stage("null", 3 * NULL_POINTS))
    return stages + [Stage("lock", 0, 1)]


def plan_null(span: float, b_step: float) -> list:
    """The stages of run_null(), and the lock the worker makes after it."""
    half = math.floor(span / 2 / b_step) * b_step
    return [Stage("prenull", 2 * PRENULL_POINTS), Stage("null_scan", _count(half, b_step)),
            Stage("null_fine", _count(TEMP_FINE_HALF, TEMP_FINE_STEP)),
            Stage("null", 3 * NULL_POINTS), Stage("lock", 0, 1)]


class Progress:
    """How far a run is through its plan, as a fraction of the time it takes."""

    def __init__(self, stages: list, probe_time: float, lock_time: float, clock=time.monotonic):
        self.stages = stages
        self.t_probe = probe_time   # s per probe, refined as they are taken
        self.t_lock = lock_time     # s per lock attempt, likewise
        self.clock = clock
        self.started = clock()
        self.i = -1                 # current stage
        self.left = 0               # probes left in it
        self.locks_left = 0
        self.best = 0.0

    def enter(self, name: str, points: int = 0):
        """A stage starts; points: how many it announced. The next stage of that
        name from here on, else the first (a search that goes round again). A
        stage entered again straight after itself (one more close look) goes on
        with what its plan has left."""
        n = len(self.stages)
        j = next((k for k in range(max(self.i, 0), n) if self.stages[k].name == name), None)
        if j is None:
            j = next((k for k in range(n) if self.stages[k].name == name), None)
        if j is None or j == self.i:
            return
        self.i = j
        self.left = points if points > 0 else self.stages[j].probes
        self.locks_left = self.stages[j].locks

    def probe_done(self, seconds: float):
        self.left = max(0, self.left - 1)
        self.t_probe += 0.05 * (seconds - self.t_probe)

    def lock_done(self, seconds: float):
        self.locks_left = max(0, self.locks_left - 1)
        self.t_lock = seconds

    def remaining(self) -> float:
        """Seconds the plan still needs, from the current stage to the end."""
        later = self.stages[self.i + 1:] if self.i >= 0 else self.stages
        probes = self.left + sum(s.probes for s in later)
        locks = self.locks_left + sum(s.locks for s in later)
        return probes * self.t_probe + locks * self.t_lock

    def fraction(self) -> float:
        """Share of the run done, never less than it was; short of 1 until the end."""
        done = self.clock() - self.started
        total = done + self.remaining()
        if total > 0:
            self.best = max(self.best, min(0.99, done / total))
        return self.best

    def step(self) -> tuple:
        """(stage number from 1, number of stages)."""
        return self.i + 1, len(self.stages)


def _plan(io, stages):
    if hasattr(io, "plan"):
        io.plan(stages)


# --------------------------------------------------
# The search
# --------------------------------------------------

def _sweep(io, osc, freqs, show=True):
    return np.array([io.probe(osc, float(fr), show) for fr in freqs])


def _inspect_mass(io, cfg, f_c):
    """Sweep finely around a flagged point; lock on it if a resonance is there.
    Returns the Mode locked, or None."""
    f = np.arange(f_c - MASS_FINE_HALF, f_c + MASS_FINE_HALF + 1e-6, MASS_FINE_STEP)
    io.stage("mass_fine", f"Closer look at {f_c / 1e6:.4f} MHz", osc=1, new_trace=True, points=len(f))
    bg = _Background(f, _sweep(io, 1, f), deg=2)
    m = np.abs(bg.resid)
    i = int(np.argmax(m))
    f_pk, strength = _vertex(f, m, i)
    floor = max(DETECT_SIGMA * bg.sigma, MIN_STRENGTH)
    if strength < floor:
        io.note(f"{f_c:.0f} Hz: nothing there on a closer look ({strength:.1f} < {floor:.1f})")
        return None
    width = _width(f, m, i)
    if width > MAX_MODE_WIDTH:
        io.note(f"{f_pk:.0f} Hz: {width:.0f} Hz wide, too broad for a resonance")
        return None
    io.stage("mass_lock", f"Locking on {f_pk / 1e6:.6f} MHz", osc=1, new_trace=False)
    held = io.try_lock(f_pk)
    if held is None:
        io.note(f"{f_pk:.0f} Hz (strength {strength:.1f}): the PLL did not lock")
        return None
    if abs(held - f_pk) > MASS_LOCK_TOL:
        io.note(f"{f_pk:.0f} Hz: the PLL locked at {held:.0f} Hz instead, another mode")
        return None
    io.note(f"mass mode {held:.1f} Hz, strength {strength:.1f}, width {width:.0f} Hz")
    return Mode(held, strength)


def find_mass_mode(io, cfg: AutoSetConfig) -> Mode:
    """Step upward through [start, stop] until a point stands out of the
    background, and keep going until one of those locks. Each point is judged
    against a straight line fitted through the MASS_WINDOW points before it,
    the one just before it left out (a mode between two points lifts them
    both). The fit drops points that stand out of it, so a spur inside the
    window does not bend the line, and the window moves on with the sweep, so
    the line follows the background wherever it drifts."""
    n = int(math.floor((cfg.stop - cfg.start) / cfg.step)) + 1
    io.stage("mass", f"Searching for the mass mode from {cfg.start / 1e6:.3f} MHz",
             osc=1, new_trace=True, points=n)
    f = np.empty(0)
    z = np.empty(0, complex)
    noise = deque(maxlen=40)
    skip_below = -math.inf
    pending = None   # (index, residual) of a flagged point, held until the next one is smaller
    for k in range(n):
        fk = cfg.start + k * cfg.step
        f = np.append(f, fk)
        z = np.append(z, io.probe(1, fk, True))
        j = len(z) - 1
        if j < MASS_WINDOW + 1:
            continue
        idx = np.arange(j - 1 - MASS_WINDOW, j - 1)
        r = abs(z[j] - _Background(idx, z[idx], deg=1)(np.array([j]))[0])
        if len(noise) < MASS_WARMUP:
            noise.append(r)
            continue
        sigma = float(np.median(noise)) / RAYLEIGH_MEDIAN
        flagged = r > max(DETECT_SIGMA * sigma, MIN_STRENGTH)
        if not flagged:
            noise.append(r)
        flagged = flagged and f[j] >= skip_below
        # A strong mode lifts several points on its way up: wait for the
        # biggest, so the close look is centred on the mode and not its flank.
        if flagged and (pending is None or r > pending[1]):
            pending = (j, r)
            continue
        if pending is None:
            continue
        mode = _inspect_mass(io, cfg, float(f[pending[0]]))
        if mode is not None:
            return mode
        skip_below = f[pending[0]] + MASS_FINE_HALF
        pending = None
        io.stage("mass", f"Searching on from {fk / 1e6:.4f} MHz", osc=1, new_trace=True,
                 points=n - k - 1)
    if pending is not None:
        mode = _inspect_mass(io, cfg, float(f[pending[0]]))
        if mode is not None:
            return mode
    raise AutoSetFailed(f"no lockable mode between {cfg.start / 1e6:.3f} and {cfg.stop / 1e6:.3f} MHz")


def find_temp_modes(io, cfg: AutoSetConfig, f_mass: float):
    """Sweep the area fT is expected in and size up the modes there. Returns
    (modes by frequency, the wide sweep's frequencies, its background)."""
    centre = f_mass * cfg.ratio
    half = math.floor(cfg.span / 2 / cfg.b_step) * cfg.b_step
    f = np.arange(centre - half, centre + half + 1e-6, cfg.b_step)
    io.stage("temp", f"Searching for the temperature mode around {centre / 1e6:.4f} MHz",
             osc=2, new_trace=True, points=len(f))
    bg = _Background(f, _sweep(io, 2, f), deg=2)
    m = np.abs(bg.resid)
    floor = max(DETECT_SIGMA * bg.sigma, MIN_STRENGTH)
    peaks = _peaks(f, m, floor, TEMP_MIN_SEP)[:TEMP_MAX_REFINE]
    if not peaks:
        raise AutoSetFailed(f"no mode within ±{half / 1e3:.0f} kHz of {centre / 1e6:.4f} MHz "
                            f"(fM × {cfg.ratio:.5f}); check the crystal's fT/fM")
    modes = []
    for i in peaks:
        ff = np.arange(f[i] - TEMP_FINE_HALF, f[i] + TEMP_FINE_HALF + 1e-6, TEMP_FINE_STEP)
        io.stage("temp_fine", f"Closer look at {f[i] / 1e6:.4f} MHz", osc=2, new_trace=True,
                 points=len(ff))
        mm = np.abs(_sweep(io, 2, ff) - bg(ff))
        k = int(np.argmax(mm))
        fk, sk = _vertex(ff, mm, k)
        if not any(abs(fk - md.freq) < TEMP_MIN_SEP / 4 for md in modes):
            modes.append(Mode(float(fk), float(sk)))
    modes.sort(key=lambda md: md.freq)
    io.note("temperature-area modes: " + ", ".join(f"{md.freq:.1f} Hz ({md.strength:.1f})" for md in modes))
    return modes, f, bg


def pick_temp_mode(modes, pick: str, min_ratio: float = 0.0) -> Mode:
    """Of the two strongest, the higher ("upper") or lower one. With min_ratio
    the second-strongest only competes when it is at least that fraction of the
    strongest: a strong spur with a much weaker mode beside it then keeps the
    spur. 0 is the plain rule."""
    ranked = sorted(modes, key=lambda md: -md.strength)
    strongest = [md for md in ranked[:2] if md.strength >= min_ratio * ranked[0].strength]
    return (max if pick != "lower" else min)(strongest, key=lambda md: md.freq)


def _reference_share(io, pts, g0, osc=2):
    """The background at pts with ref_gain at g0, and how much of it one unit of
    ref_gain takes away (B), from a second pass a little away from g0. The
    crystal's own response is the same in both passes, so B is exact even at a
    point that lands on a mode. ref_gain is left at the second value."""
    z0 = _sweep(io, osc, pts, show=False)
    dg = NULL_DELTA * max(1.0, abs(g0))
    g1 = io.set_ref_gain(g0 + dg)
    if g1 is None or abs(g1 - g0) < 1e-9:
        g1 = io.set_ref_gain(g0 - dg)
    if g1 is None or abs(g1 - g0) < 1e-9:
        io.set_ref_gain(g0)
        raise AutoSetFailed("ref_gain cannot be moved from {:g}".format(g0))
    z1 = _sweep(io, osc, pts, show=False)
    return z0, (z0 - z1) / (g1 - g0)


def prenull_reference(io, centre: float, span: float, osc: int = 2):
    """Before a search: take as much of the background out of the window about
    to be swept as the reference arm can, so that a mode is not lost in it — a
    large one hides a weak mode in its noise, and pushes even a strong mode's
    circle off the lock point. No mode is known yet, so the points are spread
    over the whole window and the fits drop any that happen to land on one. This
    minimises the whole background at the centre — what a sweep needs; the
    null at fT at the end aims at the lock direction. Returns the gain set, or
    None without the register."""
    g0 = io.ref_gain()
    if g0 is None:
        return None
    io.stage("prenull", f"Reducing the background around {centre / 1e6:.4f} MHz", osc=osc, new_trace=False)
    pts = np.linspace(centre - span / 2, centre + span / 2, PRENULL_POINTS)
    z0, share = _reference_share(io, pts, g0, osc)
    B = _Background(pts, share, deg=2)(np.array([centre]))[0]
    b0 = _Background(pts, z0, deg=2)(np.array([centre]))[0]
    if abs(B) < 1e-12:
        io.set_ref_gain(g0)
        raise AutoSetFailed("ref_gain has no effect on the error signal")
    g = io.set_ref_gain(g0 + (b0 * np.conj(B)).real / abs(B) ** 2)
    io.note(f"pre-null: ref_gain {g0:.6f} -> {g:.6f}, background at {centre:.0f} Hz "
            f"{abs(b0):.1f} -> {abs(b0 - (g - g0) * B):.1f}")
    return g


def null_reference(io, f_grid, modes, f_t: float, strength_t: float):
    """Set ref_gain so the background at f_t has nothing in the direction the
    lock reads. Returns (gain set, leftover in that direction, leftover in all,
    both as fractions of the mode's strength), or None without the register.

    The error signal is IN1 - g * IN2, so at any frequency the background is a
    straight line in g: b(g) = b0 - (g - g0) * B. Two passes over the same
    background points, at g0 and a little away from it, give B — exactly, the
    crystal's own response being the same in both — and b0 at the mode comes
    from a smooth fit through the first pass. The lock reads the component of
    DELTA across the lock-point direction, Im(b * exp(-1j * target)); setting
    that to zero gives g."""
    g0 = io.ref_gain()
    if g0 is None:
        return None
    io.stage("null", f"Nulling the reference at {f_t / 1e6:.6f} MHz", osc=2, new_trace=False)
    clear = [fr for fr in f_grid if all(abs(fr - md.freq) > NULL_CLEAR for md in modes)]
    if len(clear) < 8:
        raise AutoSetFailed("too few background points clear of the modes to null the reference")
    pts = np.array(clear)[np.linspace(0, len(clear) - 1, min(NULL_POINTS, len(clear))).round().astype(int)]
    rot = np.exp(-1j * io.lock_target(2))

    z0, share = _reference_share(io, pts, g0)
    B = _Background(pts, share, deg=2)(np.array([f_t]))[0]
    b0 = _Background(pts, z0, deg=2)(np.array([f_t]))[0]
    den = (B * rot).imag
    if abs(den) < 1e-3 * abs(B):
        io.set_ref_gain(g0)
        raise AutoSetFailed("the reference arm cannot cancel the background in the lock direction")
    wanted = g0 + (b0 * rot).imag / den
    g = io.set_ref_gain(wanted)
    lo, hi = io.ref_gain_range()
    limited = not (lo <= wanted <= hi)
    if limited:
        io.note(f"ref_gain wanted {wanted:.6f} but the register stops at {g:g}: the reference "
                f"capacitor is too far from the cable's, or the register's range too small")

    z2 = _sweep(io, 2, pts, show=False)
    b2 = _Background(pts, z2, deg=2)(np.array([f_t]))[0]
    s = max(strength_t, 1e-12)
    lock_part, total = abs((b2 * rot).imag) / s, abs(b2) / s
    io.note(f"ref_gain {g0:.6f} -> {g:.6f}; leftover at fT {100 * lock_part:.2f} % of the mode "
            f"in the lock direction, {100 * total:.1f} % in all")
    return g, lock_part, total, limited


def run_null(io, f_mass: float, f_temp: float, span: float = 50e3, b_step: float = 100.0) -> AutoSetResult:
    """NULL REFERENCE: AUTO-CONFIG's nulls on their own, at the temperature mode
    the instrument already locks to. For a changed cable or holder, where the
    modes have not moved and a whole search would only take longer; nothing
    about the crystal changes, only ref_gain.

    A rough null over `span` around f_temp, a sweep of that window to find the
    modes the null has to keep clear of, a close look at the mode nearest
    f_temp (within the PLL's capture range) for where it is and how strong, then
    the exact null there. The worker re-locks on f_mass and f_temp afterwards."""
    _plan(io, plan_null(span, b_step))
    try:
        if io.ref_gain() is None:
            raise AutoSetFailed("this bitstream has no ref_gain register")
        prenull_reference(io, f_temp, span)
        half = math.floor(span / 2 / b_step) * b_step
        f = np.arange(f_temp - half, f_temp + half + 1e-6, b_step)
        io.stage("null_scan", f"Locating the modes around {f_temp / 1e6:.4f} MHz",
                 osc=2, new_trace=True, points=len(f))
        bg = _Background(f, _sweep(io, 2, f), deg=2)
        m = np.abs(bg.resid)
        floor = max(DETECT_SIGMA * bg.sigma, MIN_STRENGTH)
        modes = [Mode(float(f[i]), float(m[i])) for i in _peaks(f, m, floor, TEMP_MIN_SEP)]
        near = [md for md in modes if abs(md.freq - f_temp) <= CAPTURE_HALF]
        if not near:
            raise AutoSetFailed(f"no mode within {CAPTURE_HALF / 1e3:.1f} kHz of the temperature start "
                                f"frequency {f_temp / 1e6:.6f} MHz; AUTO-CONFIG finds the modes")
        # The nearest of the modes that count: a strong mode's flanks are not
        # what the background fit follows, so they leave small humps beside it
        # that are no modes at all (they still keep the null's points away).
        strongest = max(md.strength for md in near)
        real = [md for md in near if md.strength >= NULL_MODE_FRACTION * strongest]
        centre = min(real, key=lambda md: abs(md.freq - f_temp)).freq
        ff = np.arange(centre - TEMP_FINE_HALF, centre + TEMP_FINE_HALF + 1e-6, TEMP_FINE_STEP)
        io.stage("null_fine", f"Closer look at {centre / 1e6:.4f} MHz", osc=2, new_trace=True, points=len(ff))
        mm = np.abs(_sweep(io, 2, ff) - bg(ff))
        k = int(np.argmax(mm))
        f_pk, strength = _vertex(ff, mm, k)
        g0 = io.ref_gain()
        g, lock_part, total, limited = null_reference(io, f, modes, float(f_pk), float(strength))
        message = (f"ref_gain {g0:.5f} -> {g:.5f} at {f_pk / 1e6:.6f} MHz: {100 * lock_part:.2f} % of the "
                   f"mode left in the lock direction, {100 * total:.1f} % in all")
        if limited:
            message += " — at the register's limit: the temperature mode may not lock"
        return AutoSetResult(
            ok=True, kind="null", message=message, freq_mass=f_mass, freq_temp=f_temp,
            strength_temp=round(float(strength), 2),
            modes=[{"freq": round(md.freq, 1), "strength": round(md.strength, 2)} for md in modes],
            ref_gain=round(g, 6), ref_gain_limited=limited,
            leftover_lock=round(lock_part, 4), leftover_total=round(total, 4))
    except AutoSetFailed as e:
        return AutoSetResult(ok=False, kind="null", message=str(e))


def run(io, cfg: AutoSetConfig) -> AutoSetResult:
    """The whole search. Raises AutoSetAborted when the operator stops it;
    anything that finds no answer comes back as a failed result."""
    _plan(io, plan(cfg, nulls=io.ref_gain() is not None))
    try:
        if cfg.null:
            # The reference arm's share is a capacitance ratio, nearly the same
            # at every frequency, so one null at the middle holds across the range.
            prenull_reference(io, (cfg.start + cfg.stop) / 2, cfg.stop - cfg.start, osc=1)
        mass = find_mass_mode(io, cfg)
        if cfg.null:
            prenull_reference(io, mass.freq * cfg.ratio, cfg.span)
        modes, f_grid, _ = find_temp_modes(io, cfg, mass.freq)
        temp = pick_temp_mode(modes, cfg.pick, cfg.pick_min_ratio)
        result = AutoSetResult(
            ok=True, message="", freq_mass=round(mass.freq, 1), freq_temp=round(temp.freq, 1),
            strength_mass=round(mass.strength, 2), strength_temp=round(temp.strength, 2),
            modes=[{"freq": round(md.freq, 1), "strength": round(md.strength, 2)} for md in modes])
        nulled = null_reference(io, f_grid, modes, temp.freq, temp.strength) if cfg.null else None
        if nulled is not None:
            result.ref_gain, result.leftover_lock, result.leftover_total = (
                round(nulled[0], 6), round(nulled[1], 4), round(nulled[2], 4))
            result.ref_gain_limited = nulled[3]
        result.message = (f"fM {mass.freq / 1e6:.6f} MHz, fT {temp.freq / 1e6:.6f} MHz "
                          f"(strength {mass.strength:.0f} / {temp.strength:.0f})"
                          + (f", ref_gain {result.ref_gain:.5f}" if result.ref_gain is not None
                             else ", reference not nulled (no ref_gain register)" if cfg.null else ""))
        if result.ref_gain_limited:
            result.message += (f" — at the register's limit, {100 * result.leftover_total:.0f} % of the "
                               f"mode left: the temperature mode may not lock")
        return result
    except AutoSetFailed as e:
        return AutoSetResult(ok=False, message=str(e))

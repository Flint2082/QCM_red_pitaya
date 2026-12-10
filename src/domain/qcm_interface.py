### Class to interface with the QCM Red Pitaya firmware, and to run measurements and calibrations.

import itertools
import math
import os
import time
import processing.TempCompAlgorithm as tca
import calendar
from collections import deque
import numpy as np

from domain.measurement import MeasurementData, TelemetryData
from domain.status_leds import StatusLEDs


# Frequency capture window (Hz). Must match the FPGA's scan window so the PLL
# start point (target - WINDOW_SIZE/2) lines up with the hardware sweep. Kept at
# module level so other layers (e.g. the REST API) can report the resulting
# capture range without needing a QCMInterface instance.
WINDOW_SIZE = 2**12


def is_parked(freq) -> bool:
    """Whether a lock start frequency parks its oscillator rather than naming a
    resonance. 0 Hz is the way to ask for it; anything else below the capture
    window cannot be a resonance either, and would put the window start below
    0 Hz, which the frequency register cannot hold."""
    try:
        freq = float(freq)
    except (TypeError, ValueError):
        return True
    return not math.isfinite(freq) or freq < WINDOW_SIZE


class PhaseWindow:
    """Rolling window of phase-error samples whose mean and standard deviation
    are kept as running sums, so judging a lock costs the same over 120 samples
    as over 12. np.mean and np.std on the deque cost ~0.3 ms each on the
    Pitaya's A9, and the lock test took three of them per channel per sample.
    The sums are recomputed exactly each time the window has turned over, which
    bounds the rounding they collect. std() is the population deviation, as
    np.std gives by default."""

    def __init__(self, maxlen: int):
        self._buf = deque(maxlen=maxlen)
        self._sum = self._sumsq = 0.0
        self._appends = 0  # since the sums were last recomputed
        # Samples carried over a resize that were enough to judge by at the old
        # size; see QCMInterface.setSampleRate.
        self.carried = False

    def __len__(self):
        return len(self._buf)

    def __getitem__(self, i):
        return self._buf[i]

    def append(self, x: float):
        buf = self._buf
        if len(buf) == buf.maxlen:
            old = buf[0]
            self._sum -= old
            self._sumsq -= old * old
        buf.append(x)
        self._sum += x
        self._sumsq += x * x
        self._appends += 1
        if self._appends >= buf.maxlen:
            self._recompute()

    def _recompute(self):
        self._sum = math.fsum(self._buf)
        self._sumsq = math.fsum(x * x for x in self._buf)
        self._appends = 0

    def clear(self):
        self._buf.clear()
        self._recompute()
        self.carried = False

    def resize(self, maxlen: int):
        """Keep the newest samples that fit."""
        self._buf = deque(self._buf, maxlen=maxlen)
        self._recompute()

    def mean(self) -> float:
        return self._sum / len(self._buf)

    def std(self) -> float:
        n = len(self._buf)
        m = self._sum / n
        return math.sqrt(max(0.0, self._sumsq / n - m * m))

    def newest(self, k: int):
        """The newest k samples, newest first."""
        return itertools.islice(reversed(self._buf), k)

# Drive gain, written to output_gain_1/2 in Fixed 32.32: the FPGA multiplies the
# excitation sinewave by it. 1.0 is the undivided drive — what the hardware put
# out before the register existed, and so the drive every amplitude measured
# before it was taken at — but nothing can ask for that now; see the ceiling
# below, and DEFAULT_SETTINGS in the REST layer for the drive a box boots at.
#
# 32.32 is all fraction, so the gain only ever attenuates: a gain above unity is
# not a setting this format can express, and the amplifier ahead of the crystal
# sets the absolute drive.
#
# The ceiling is half scale. 0x7FFFFFFF, the word 0.5 rounds down onto, is the
# largest one that stays positive whichever way the bitstream reads the register:
# a sign convention decided in the FPGA cannot then turn a large gain into a
# negative one, which would invert the excitation rather than merely being too
# loud. Rounding down costs one LSB — 2.3e-10 of full scale, orders below
# anything the output resolves — so the safety is free, and writing the ceiling
# as the round 0.5 keeps a request for it from being a range error.
OUTPUT_GAIN_FRAC_BITS = 32
OUTPUT_GAIN_MAX = 0.5                  # half scale — see above
OUTPUT_GAIN_RAW_MAX = 2 ** 31 - 1      # largest word that is positive read either way

# Weight of the reference arm in the error signal: the FPGA forms
# DELTA = IN1 - ref_gain * IN2 before both PLLs. It replaces turning the trim
# capacitor: scaling the reference copy is what the capacitor did, set from
# software and to a far finer step (domain/autoset.py finds the value). Its
# width, binary point and sign are read from the .fpg (FPGAInterface.
# register_format) rather than assumed here. A bitstream without the register
# subtracts IN2 at unity, as before.
REF_GAIN_REGISTER = "ref_gain"

# The PLL frequency word (loop_filter AddSub4, which also drives the NCO) is
# UFix 42.16 from the 2026-12-08 bitstreams on: 1/65536 Hz. Before that it was
# 36.10 (1/1024 Hz). It reaches software as frequency_out_lsb_N (bits 0-31) and
# frequency_out_msb_N (bits 32 up): 10 bits from the 17:38 build, so the whole
# word. The 17:04 build sliced only bits 32-35, which made the reading wrap every
# 2**(32 + 4 - 16) Hz = 1.048576 MHz. getFreq puts any such wrap back using the
# start frequency last written for the oscillator (the loop never sits half a
# wrap away from it), with the msb width read from the .fpg; with the whole word
# the span is 67 MHz and the correction does nothing.
FREQ_OUT_BIN_PT = 16
FREQ_OUT_MSB_BITS_DEFAULT = 4          # used when the .fpg does not describe the register


class QCMInterface:
    def __init__(self, fpga):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        directory = os.path.join(base_dir, "..", "..", "model_composer", "qcm_rp", "outputs")
        newest_file = max(
            (os.path.join(directory, f) for f in os.listdir(directory)),
            key=os.path.getmtime
        )
        
        # constants
        self.WINDOW_SIZE = WINDOW_SIZE  # see the module-level constant
        self.MASS_MODE = 1
        self.TEMP_MODE = 2
        
        self.INT_GAIN_PRE_LOCK = 0.0001
        self.INT_GAIN_POST_LOCK = 0.00001
        self.LPF_FREQ = 200.0  # Hz — default demodulator LPF cutoff frequency

        # Lock-detect conditions (configurable via settings). A channel counts as
        # locked when the phase error is both *centred* on the loop's lock point
        # and *quiet* — mean and standard deviation over a rolling window.
        #
        # The scatter test replaces the amplitude threshold this used to carry.
        # Phase noise scales with 1/SNR, so a weak signal widens the scatter by
        # itself: the same guard, but self-normalising. An absolute amplitude
        # level could not do the job here — the b-mode amplitude halves over
        # ~20 K, so any level was either too low to mean anything or high enough
        # to flag a perfectly good hot lock as lost.
        self.LOCK_PHASE_TOLERANCE = 0.05  # rad — max |mean phase error|
        self.LOCK_PHASE_STD = 0.05        # rad — max phase-error std ("lock quality")
        # The window and the counts below are in samples, but they are set from
        # these times and the acquisition loop's sample rate (setSampleRate), so
        # a lock is judged on the same stretch of time at 10 Hz as at 100 Hz.
        # The counts here are the ones for 10 Hz.
        self.LOCK_WINDOW_S = 1.2          # s of samples in the rolling estimate
        self.LOCK_MIN_S = 0.4             # s; less than this says nothing either way
        self.LOCK_LOSS_S = 0.2            # s of out-of-limit samples that drop the flag
        self.LOCK_WINDOW = 12             # samples in the rolling estimate
        self.LOCK_MIN_SAMPLES = 4         # fewer than this says nothing either way
        # Single-sample limit, as a multiple of the phase-noise limit (never
        # tighter than the mean tolerance). The window above judges a lock well
        # but late: a loop slipping off resonance takes several samples to move
        # a 12-sample mean or std past its limit, and every one of those samples
        # carries an fT that is already off. One sample's phase error is an
        # immediate measure of that — near resonance the phase moves ~0.04 rad
        # per Hz on a ~50 Hz-wide mode, so 0.3 rad is ~7 Hz of fT, ~0.03 K — so
        # it is what the temperature hold acts on (isPhaseTrusted), and
        # LOCK_LOSS_SAMPLES of them in a row (LOCK_LOSS_S) drop the lock flag
        # straight away.
        self.LOCK_SAMPLE_SIGMAS = 3.0
        self.LOCK_LOSS_SAMPLES = 2
        # Phase (radians) the loop settles at once locked, for the default
        # inverted feedback. The phase detector locks in quadrature at -pi/2;
        # non-inverted feedback flips the sign — see getPhaseLockTarget.
        self.PHASE_LOCK_TARGET = -np.pi / 2
        
        # variables
        # Calibration coefficients, pushed in from the active crystal profile via
        # setCoefficients. fM_0/fT_0 are recomputed by the temp-comp algorithm
        # from the start frequencies, so the 0-order terms here are unused.
        self.coefficients = {
            'fM_0': 0.0, 'fM_1': 0.0, 'fM_2': 0.0, 'fM_3': 0.0,
            'fT_0': 0.0, 'fT_1': 0.0, 'fT_2': 0.0, 'fT_3': 0.0,
        }

        # Sensor parameters, pushed in from the active crystal profile via
        # setSensorParams. Defaults match TempCompAlgorithm's.
        self.mass_sensitivity = -13.3e-8  # kg/(m²·Hz) — negative: added mass lowers the frequency
        self.sens_area = 5.25e-5         # m²
        self.freq_virgin = 0.0           # Hz — pristine crystal frequency for Z-match; 0 = use run start
        self.tooling_ratio = 1.0         # proportional scaling of reported thickness; 1.0 = no scaling

        self.T_start = 0
        self.fT_start = 0
        self.fM_start = 0
        # Reference-clock error in ppm and the lagged board temperature it was
        # worked out from (domain/clock_correction.py), set by the worker every
        # cycle. Both frequencies are divided by 1 + clock_ppm·1e-6 before any
        # thickness is worked out, the reference included.
        self.clock_ppm = 0.0
        self.board_c = None
        # False for a run taken on the mass mode alone (see setMeasurementReference).
        self.compensated = True
        # True while the analog output is OFF (setOutputMode): the mock NCO is
        # held at 0 Hz, so getMeasurement must not write a frequency into it.
        self.output_off = False
        # Oscillators the last lock attempt parked (0 Hz, integrator off) instead
        # of locking: a 0 Hz start frequency, or the temp mode of an
        # uncompensated run. A parked channel never reads as locked, and its
        # integrator is not written, which would set the NCO walking from 0 Hz.
        self._parked = set()
        # True between beginLock and finishLock. The integrators then run at the
        # acquisition gain, which a settings push must not replace mid-attempt.
        self._acquiring = False
        # Cached per-oscillator loop settings, updated via setOscConfig and reused
        # by startupPLL so a lock honors the configured settings rather than fixed
        # defaults. Defaults match startupPLL's historical hard-coded values.
        self._inv = {1: True, 2: True}                                          # inverted feedback
        self._int_gain = {1: self.INT_GAIN_POST_LOCK, 2: self.INT_GAIN_POST_LOCK}  # post-lock integrator gain
        self._lpf_freq = {1: self.LPF_FREQ, 2: self.LPF_FREQ}                   # LPF cutoff frequency (Hz)

        # Automatic gain control on the drive. The FPGA scales each oscillator's
        # excitation sinewave by output_gain_N; the AGC trims that so the
        # amplitude coming back off the crystal sits at the configured target.
        # Holding the demodulated amplitude constant holds the loop's SNR — and
        # with it the phase noise the lock detect measures — steady while the
        # crystal's own response falls off with temperature and film loading,
        # which is exactly the drift that made an absolute amplitude threshold
        # unusable as a lock test (see LOCK_PHASE_STD above).
        #
        # It only servos a *locked* channel. Off resonance the returned amplitude
        # says nothing about the drive a resonance would need, so servoing on it
        # would wind the gain to a rail while the loop is still trying to
        # acquire; unlocked, the channel gets the manual value instead — which is
        # also what a sweep and a capacitor adjustment want, a fixed known drive.
        self._agc_enabled = {1: False, 2: False}     # False = manual override
        self._manual_gain = {1: 0.25, 2: 0.25}       # drive whenever the AGC is not adjusting
        self._target_amp  = {1: 1024.0, 2: 1024.0}   # demodulated amplitude the AGC aims for
        self._output_gain_raw = {1: None, 2: None}   # last value written (None = never written)
        self._agc_railed  = {1: False, 2: False}     # out of gain range and still off target
        # Whether the servo — rather than the manual value — is what last drove
        # the gain register. Not the same question as "is the AGC enabled and the
        # channel locked": a sweep and a capacitor adjustment park the loops
        # open-loop and set the drive themselves, yet the rolling phase window
        # can still read as locked there. Recording what actually happened is the
        # only answer that stays true in those states, so it is what setAGC tests
        # before deciding whether an edit may touch the register.
        self._agc_active  = {1: False, 2: False}
        # Servo tuning. Amplitude is roughly proportional to drive, so
        # gain *= target/amp would be the one-step solution; AGC_LOOP_GAIN takes
        # a fraction of that correction and AGC_MAX_STEP caps a single move.
        # Deliberately slow: drive level pulls the quartz resonance slightly, so
        # a gain that chases every amplitude wobble writes that wobble straight
        # into the frequency being measured. At 10 steps a second (the worker
        # steps it at that rate whatever the sample rate) these let the drive cover
        # a factor of ten in a few seconds, far faster than a deposition changes
        # the crystal and far slower than the measurement it must not disturb.
        #
        # There is no deadband. One used to hold the servo still inside a few
        # percent of target, on the reasoning that it stopped the drive being
        # rewritten on amplitude noise alone; what it actually did was leave the
        # amplitude parked anywhere inside that band — a standing offset from
        # target that stepped as a drifting crystal crossed an edge — because a
        # servo cannot correct what it has been told to ignore. Correcting every
        # cycle instead, however small the error, settles the amplitude on target
        # exactly.
        #
        # The price is that the drive now follows the amplitude noise rather than
        # ignoring the small stuff. This is an integrator, so noise arrives at
        # g/sqrt(1-(1-g)**2) of its input size for g = AGC_LOOP_GAIN — a third at
        # 0.2, i.e. a channel whose amplitude is 3% rms noisy leaves the drive
        # dithering by ~1% rms, and the register is rewritten most cycles. Both
        # are cheap at ~10 Hz, but drive does pull the resonance a little: if
        # that dither ever shows up in the measured frequency, AGC_LOOP_GAIN is
        # the knob, and lowering it slows acquisition in the same proportion.
        self.AGC_LOOP_GAIN = 0.2     # fraction of the ideal correction per cycle
        self.AGC_MAX_STEP = 1.1      # largest gain ratio in one cycle
        self.AGC_MIN_GAIN = 2 ** -8  # floor — a multiplicative servo cannot climb out of 0

        # Rolling phase-error history per oscillator, fed one sample per
        # acquisition cycle by sampleLock. Lock state and lock quality are both
        # read back out of these, so every consumer judges lock the same way.
        self._phase_err = {1: PhaseWindow(self.LOCK_WINDOW),
                           2: PhaseWindow(self.LOCK_WINDOW)}

        self.fpga = fpga

        print(f"[System] DEBUG: Newest bitstream file {newest_file}")

        try:
            self.fpga.load_register_map(newest_file)
        except Exception as e:
            print(f"Failed to upload FPGA program: {e}")
            raise

        # The gain registers are newer than some bitstreams still in use, and the
        # software is deployed separately from the .fpg. Decide once whether the
        # feature exists rather than raising on every write: without the
        # registers the drive is whatever the FPGA hard-codes, so everything else
        # still works — but that is the undivided drive, several times the
        # default gain, so an amplitude read on such a bitstream does not carry
        # over to one that has the registers.
        self._has_output_gain = all(self.fpga.has_register(f'output_gain_{i}') for i in (1, 2))
        if self._has_output_gain:
            for i in (1, 2):
                self.applyManualGain(i)
        else:
            print("[QCM] Bitstream has no output_gain registers — drive gain "
                  "control and AGC are inactive (fixed hardware drive)")

        # Frequency readout wrap (see FREQ_OUT_BIN_PT): the span the lsb + msb
        # registers can hold, and the start frequency last written per oscillator.
        fmt = getattr(self.fpga, "register_format", lambda name: None)("frequency_out_msb_1")
        msb_bits = fmt["bits"] if fmt else FREQ_OUT_MSB_BITS_DEFAULT
        self._freq_span = float(2 ** (32 + msb_bits - FREQ_OUT_BIN_PT))
        self._freq_cmd = {1: None, 2: None}
        print(f"[QCM] DEBUG: Frequency readout: 1/{2 ** FREQ_OUT_BIN_PT} Hz, {32 + msb_bits} bits read back, "
              f"wraps every {self._freq_span:.0f} Hz (unwrapped against the start frequency)")

        # Reference-arm weight (see REF_GAIN_REGISTER). None when this bitstream
        # has no such register, or the .fpg does not say how to write it.
        self._ref_gain_fmt = None
        if self.fpga.has_register(REF_GAIN_REGISTER):
            fmt = getattr(self.fpga, "register_format", lambda name: None)(REF_GAIN_REGISTER)
            if fmt is None:
                print(f"[QCM] {REF_GAIN_REGISTER} is in the register map but the .fpg gives "
                      f"no format for it — reference weighting left as the bitstream set it")
            else:
                self._ref_gain_fmt = fmt
                # The register powers up at its init_val, 0 in the 2026-11-27
                # build: no reference subtracted at all. Unity is what every
                # bitstream before the register did, so that is where it starts;
                # the server then writes this box's own null over it, if it has
                # one (settings "ref_gain").
                if self.getRefGain() == 0:
                    self.setRefGain(1.0)
                lo, hi = self.refGainRange()
                print(f"[QCM] DEBUG: {REF_GAIN_REGISTER}: {'signed' if fmt['signed'] else 'unsigned'} "
                      f"{fmt['bits']}.{fmt['bin_pt']}, {lo:g} to {hi:g}; now {self.getRefGain():.6f}")
        else:
            print(f"[QCM] Bitstream has no {REF_GAIN_REGISTER} register — the reference arm "
                  f"is subtracted at unity; null it with the trim capacitor")

        # Front-panel LEDs; LED 1 comes on here, the bitstream being loaded.
        self.leds = StatusLEDs(self.fpga)

    def to_signed(self, value, bits):
        """Interpret unsigned integer as signed."""
        mask = (1 << bits) - 1
        value &= mask  # ensure it fits within the given bit width
        sign_bit = 1 << (bits - 1)
        return (value ^ sign_bit) - sign_bit

    # ===========================
    # setter methods
    # ===========================

    def setFreq(self, osc_index, freq):
        # Clamped at 0: the register is unsigned, and a negative word does not
        # wrap, it raises — which used to leave GET LOCK on a parked (0 Hz) mode
        # stuck in LOCKING until the service was restarted.
        self.fpga.write_register(register_name='freq_'+str(osc_index),value=int(max(0.0, freq)*2**6)) # multiplication to account for fixed-point (32F6) representation in FPGA
        self._freq_cmd[osc_index] = max(0.0, float(freq))   # getFreq unwraps against it

    def setInt(self, osc_index, gain):
        self.fpga.write_register(register_name='integral_'+str(osc_index),value=int(gain*2**32)) # multiplication to account for fixed-point (32F32) representation in FPGA

    def setLPFFreq(self, osc_index, freq):
        gain = ( 2 * np.pi * freq ) / ( self.fpga.sample_rate + ( 2 * np.pi * freq ) )
        self.fpga.write_register(register_name='lpf_gain_'+str(osc_index),value=int(gain*2**32)) # multiplication to account for fixed-point (32F32) representation in FPGA

    def setOutputGain(self, osc_index, gain):
        """Write one oscillator's drive gain (Fixed 32.32) and return the value
        actually applied — None when this bitstream has no gain register.

        A repeat of the value already in the register is skipped: the gain is
        re-asserted every acquisition cycle, and write_register reads back and
        compares on every call, so the no-change case is worth not paying for."""
        if not self._has_output_gain:
            return None
        gain = min(max(float(gain), 0.0), OUTPUT_GAIN_MAX)
        raw = min(int(round(gain * 2 ** OUTPUT_GAIN_FRAC_BITS)), OUTPUT_GAIN_RAW_MAX)
        if raw != self._output_gain_raw[osc_index]:
            self.fpga.write_register(register_name='output_gain_' + str(osc_index), value=raw)
            self._output_gain_raw[osc_index] = raw
        return raw / 2 ** OUTPUT_GAIN_FRAC_BITS

    def hasRefGain(self) -> bool:
        return self._ref_gain_fmt is not None

    def refGainRange(self) -> tuple[float, float]:
        """Smallest and largest weight the register can hold."""
        fmt = self._ref_gain_fmt
        if fmt is None:
            return (1.0, 1.0)
        bits, scale = fmt["bits"], 2 ** fmt["bin_pt"]
        if fmt["signed"]:
            return (-(2 ** (bits - 1)) / scale, (2 ** (bits - 1) - 1) / scale)
        return (0.0, (2 ** bits - 1) / scale)

    def setRefGain(self, gain: float):
        """Write the reference-arm weight, clamped to what the register holds and
        rounded to its step. Returns the value now in force, or None without
        the register."""
        fmt = self._ref_gain_fmt
        if fmt is None:
            return None
        lo, hi = self.refGainRange()
        gain = min(max(float(gain), lo), hi)
        raw = int(round(gain * 2 ** fmt["bin_pt"]))
        word = raw & ((1 << fmt["bits"]) - 1)   # two's complement when signed
        self.fpga.write_register(register_name=REF_GAIN_REGISTER, value=word)
        return raw / 2 ** fmt["bin_pt"]

    def getRefGain(self):
        """The weight in the register, read back from it; None without one."""
        fmt = self._ref_gain_fmt
        if fmt is None:
            return None
        raw = self.fpga.read_register(REF_GAIN_REGISTER) & ((1 << fmt["bits"]) - 1)
        if fmt["signed"]:
            raw = self.to_signed(raw, fmt["bits"])
        return raw / 2 ** fmt["bin_pt"]

    def setAGC(self, osc_index, enabled=None, manual_gain=None, target_amp=None):
        """Configure automatic gain control for one oscillator; only the fields
        given are changed. `enabled` False is the manual override — the drive
        stays at `manual_gain` whatever the loop is doing."""
        if enabled is not None:
            self._agc_enabled[osc_index] = bool(enabled)
        if manual_gain is not None:
            self._manual_gain[osc_index] = min(max(float(manual_gain), 0.0), OUTPUT_GAIN_MAX)
        if target_amp is not None:
            self._target_amp[osc_index] = abs(float(target_amp))
        # Apply now rather than on the next acquisition cycle whenever the manual
        # value is the one in force, so editing it is visible immediately. A
        # channel the servo is actively driving keeps the gain it has arrived at
        # — dropping that back to the manual value would restart the servo
        # mid-measurement for what may have been an edit to the target.
        if not self._agc_active[osc_index]:
            self.applyManualGain(osc_index)

    def setLockDetect(self, phase_tolerance, phase_std):
        self.LOCK_PHASE_TOLERANCE = phase_tolerance
        self.LOCK_PHASE_STD = phase_std

    def setSensorParams(self, mass_sensitivity, sens_area, freq_virgin=0.0, tooling_ratio=1.0):
        self.mass_sensitivity = mass_sensitivity
        self.sens_area = sens_area
        self.freq_virgin = freq_virgin
        self.tooling_ratio = tooling_ratio
        # Hot-patch the running TempCompAlgorithm if one is active. Mirrors the
        # derivations in TempCompAlgorithm.__init__: fM_0 = 1/(ms*A) and
        # fT_0 = (fT_start/fM_start)/(ms*A), both in Hz/kg.
        tc = getattr(self, 'temp_comp', None)
        if tc is not None:
            tc.mass_sensitivity = mass_sensitivity
            tc.sens_area = sens_area
            tc.f_virgin = freq_virgin or tc.fM_start
            tc.tooling_ratio = tooling_ratio
            tc.fM_0 = 1 / (mass_sensitivity * sens_area)
            tc.fT_0 = (tc.fT_start / tc.fM_start) / (mass_sensitivity * sens_area)
            tc.a = tc.fM_3 * tc.fT_0 - tc.fT_3 * tc.fM_0
            tc.b = tc.fM_2 * tc.fT_0 - tc.fT_2 * tc.fM_0
            tc.c = tc.fM_1 * tc.fT_0 - tc.fT_1 * tc.fM_0
        print(f"[QCM] DEBUG: Sensor params updated: mass_sensitivity={mass_sensitivity}, sens_area={sens_area}, freq_virgin={freq_virgin}, tooling_ratio={tooling_ratio}")

    def setMockSigFreq(self, freq):
        self.fpga.write_register(register_name='mock_sig_freq', value=int(freq*2**6)) # multiplication to account for fixed-point (32F6) representation in FPGA

    def setInv(self, osc_index, inv: bool):
        self.fpga.write_register(register_name='inv_fb_'+str(osc_index), value=inv)
        self._inv[osc_index] = bool(inv)

    def setOscConfig(self, osc_index, int_gain=None, lpf_freq=None, inverted=None):
        """Apply and remember the configured per-oscillator loop settings. The
        cached values are reused by startupPLL so a lock uses the persisted
        settings. Low-level setters (setInt/setLPFFreq) stay uncached for the
        transient writes done during locking, sweeps and standby.

        The integrator gain is only cached for a parked channel or during a lock
        attempt; finishLock writes it when the attempt ends."""
        if int_gain is not None:
            self._int_gain[osc_index] = int_gain
            if not (self._acquiring or osc_index in self._parked):
                self.setInt(osc_index, int_gain)
        if lpf_freq is not None:
            self._lpf_freq[osc_index] = lpf_freq
            self.setLPFFreq(osc_index, lpf_freq)
        if inverted is not None:
            self.setInv(osc_index, inverted)

    def setOutputMode(self, mode = -1):
        if mode == -1:
            print("Output mode not set. These are the available modes:")
            print("0: The delta of the two inputs")
            print("1: Mock sinewave at the software-defined frequency (mock_sig_freq)")
            print("2: The mass mode frequency (fine)")
            print("3: The mass mode frequency (coarse)")
            print("4: The mass mode multiplier output")
            print("5: The mass mode LPF magnitude")
            print("6: The mass mode LPF phase")
            print("7: The temp mode frequency (fine)")
            print("8: The temp mode frequency (coarse)")
            print("9: The temp mode multiplier output")
            print("10: The temp mode LPF magnitude")
            print("11: The temp mode LPF phase")
            print("12: Off (mock sine held at 0 Hz)")
        elif mode == 12:
            # Off. The FPGA mux has no zero input, so select the mock sine and
            # stop its NCO: at 0 Hz the phase accumulator stands still and the
            # output is a constant level. The NCO has no reset, so that level is
            # wherever the sine was when it stopped, not 0 V.
            self.output_off = True
            self.setMockSigFreq(0)
            self.fpga.write_register(register_name='output_select', value=1)
        else:
            self.output_off = False
            self.fpga.write_register(register_name='output_select', value=mode)
        
    # ===========================
    # getter methods
    # ===========================

    def reset(self):
        self.fpga.write_register(register_name='reset', value=1)
        self.fpga.write_register(register_name='reset', value=0)
        self.resetLockStats()  # the loop just moved; old phase errors say nothing about the new state
        
    def getFreq(self, osc_index):
        lsb = self.fpga.read_register(f'frequency_out_lsb_{osc_index}') & 0xFFFFFFFF
        msb = self.fpga.read_register(f'frequency_out_msb_{osc_index}') & 0xFFFFFFFF

        raw = (msb << 32) | lsb      # reconstruct the fixed-point integer
        freq = raw / (1 << FREQ_OUT_BIN_PT)
        # Put back the bits the msb register does not carry (FREQ_OUT_BIN_PT).
        ref = self._freq_cmd.get(osc_index)
        if ref is not None:
            freq += self._freq_span * round((ref - freq) / self._freq_span)
        return freq

    def getMag(self, osc_index):
        magnitude = self.to_signed(self.fpga.read_register(f'mag_out_{osc_index}'),30)
        return magnitude/2**12       # FIX_30_12
        
    def getPhase(self, osc_index):
        phase = self.to_signed(self.fpga.read_register(f'phase_out_{osc_index}'),30)
        return phase/2**12           # FIX_30_12

    def getOutputGain(self, osc_index):
        """The drive gain currently in the register, or None if this bitstream
        has no gain register (the drive is then fixed in hardware)."""
        raw = self._output_gain_raw[osc_index]
        return None if raw is None else raw / 2 ** OUTPUT_GAIN_FRAC_BITS

    def getAGCRailed(self, osc_index):
        """True when the AGC has run out of gain range and the amplitude is still
        off target — the drive cannot reach the requested amplitude, so the
        target is set beyond what this crystal returns (or the channel is not
        being driven into anything)."""
        return self._agc_railed[osc_index]

    def getPhaseLockTarget(self, osc_index):
        """Phase (radians) this channel settles at once locked. The loop locks in
        quadrature, and inverting the feedback flips which of the two quadrature
        points (-pi/2 / +pi/2) is the stable one."""
        target = self.PHASE_LOCK_TARGET
        if not self._inv.get(osc_index, True):
            target = -target
        return target

    def _phaseError(self, osc_index, phase):
        """Shortest angular distance from this channel's lock point, wrap-safe."""
        target = self.getPhaseLockTarget(osc_index)
        return (phase - target + np.pi) % (2 * np.pi) - np.pi

    def sampleLock(self, osc_index, phase=None):
        """Feed one phase-error sample into the rolling window and return
        (locked, quality). Call once per acquisition cycle per channel: lock is
        judged from the window, never from a single reading."""
        if phase is None:
            phase = self.getPhase(osc_index)
        self._phase_err[osc_index].append(self._phaseError(osc_index, phase))
        return self.getLockDetect(osc_index), self.getLockQuality(osc_index)

    def resetLockStats(self, osc_index=None):
        """Drop the phase-error history for one or both channels. Called from
        reset(), so any deliberate disturbance of the loop starts the window
        fresh instead of judging the new state through the old samples."""
        for i in ((osc_index,) if osc_index is not None else (1, 2)):
            self._phase_err[i].clear()

    def getLockQuality(self, osc_index):
        """Standard deviation of the phase error (rad) over the rolling window —
        the "lock quality" figure, smaller is better. None until the window holds
        LOCK_MIN_SAMPLES, which is the honest answer rather than a flattering 0.

        This is what the amplitude threshold used to be for: it answers "is the
        phase reading trustworthy?" directly. Phase noise scales with 1/SNR, so a
        weak signal shows up here without anyone having to know what amplitude to
        expect at this temperature, on this crystal, under this much film."""
        buf = self._phase_err[osc_index]
        if osc_index in self._parked or not self._judgeable(buf):
            return None
        return buf.std()

    def _judgeable(self, buf: PhaseWindow) -> bool:
        """Enough samples to judge a lock by: LOCK_MIN_SAMPLES of them, or, just
        after a higher sample rate grew the window, as many as were enough
        before it did."""
        if len(buf) >= self.LOCK_MIN_SAMPLES:
            buf.carried = False
            return True
        return buf.carried

    def getSampleLimit(self):
        """Largest phase error (rad) a single sample may have and still be
        trusted — see LOCK_SAMPLE_SIGMAS."""
        return max(self.LOCK_PHASE_TOLERANCE, self.LOCK_SAMPLE_SIGMAS * self.LOCK_PHASE_STD)

    def isPhaseTrusted(self, osc_index):
        """Whether the newest sample alone says this channel is on resonance.
        Judged on that one sample, so it reacts the cycle a loop starts to slip,
        where getLockDetect needs the window to notice."""
        buf = self._phase_err[osc_index]
        return (osc_index not in self._parked and len(buf) > 0
                and abs(buf[-1]) <= self.getSampleLimit())

    def isLockWindowFull(self, osc_index):
        return len(self._phase_err[osc_index]) >= self.LOCK_WINDOW

    def isParked(self, osc_index):
        return osc_index in self._parked

    def getLockDetect(self, osc_index):
        """True when the phase error is both centred on the lock point and quiet.

        The response is deliberately asymmetric: LOCK_LOSS_SAMPLES consecutive
        samples outside the single-sample limit drop the flag at once, however
        good the rest of the window looks, while clearing it needs the mean and
        std of the whole window back inside their limits. Fast to distrust, slow
        to trust. A parked channel is never locked."""
        buf = self._phase_err[osc_index]
        if osc_index in self._parked or not self._judgeable(buf):
            return False
        limit = self.getSampleLimit()
        if all(abs(e) > limit for e in buf.newest(self.LOCK_LOSS_SAMPLES)):
            return False
        return (abs(buf.mean()) < self.LOCK_PHASE_TOLERANCE
                and buf.std() < self.LOCK_PHASE_STD)

    def setSampleRate(self, rate: float):
        """Size the lock windows for an acquisition loop sampling at `rate` Hz,
        from LOCK_WINDOW_S, LOCK_MIN_S and LOCK_LOSS_S. The samples already taken
        are kept, the newest first. A window that grows goes on being judged on
        them until it holds LOCK_MIN_SAMPLES of the new ones, if they were
        enough before: otherwise a lock that was up reads as lost for the
        LOCK_MIN_S it takes to collect them, popping a lock-lost notice."""
        old_min = self.LOCK_MIN_SAMPLES
        self.LOCK_WINDOW = max(4, round(self.LOCK_WINDOW_S * rate))
        self.LOCK_MIN_SAMPLES = min(self.LOCK_WINDOW, max(2, round(self.LOCK_MIN_S * rate)))
        self.LOCK_LOSS_SAMPLES = max(2, round(self.LOCK_LOSS_S * rate))
        for buf in self._phase_err.values():
            enough = len(buf) >= old_min
            buf.resize(self.LOCK_WINDOW)
            buf.carried = enough and len(buf) < self.LOCK_MIN_SAMPLES

    def _fillLockWindows(self, osc_indices=(1, 2), interval=0.02):
        """Take a fresh burst of phase samples and report {osc: locked}. Used
        where no acquisition loop is feeding sampleLock — i.e. by the blocking
        startupPLL of the dev shell.

        Channels are interleaved rather than filled one after the other, so the
        burst costs one settling period instead of one per channel. The burst may
        be faster than the acquisition loop, but the demodulator LPF
        (LPF_FREQ, 200 Hz by default) settles in far less than `interval`, so
        samples are independent either way and the two paths produce comparable
        standard deviations."""
        for i in osc_indices:
            self.resetLockStats(i)
        for _ in range(self.LOCK_WINDOW):
            for i in osc_indices:
                self.sampleLock(i)
            time.sleep(interval)
        return {i: self.getLockDetect(i) for i in osc_indices}


    # ===========================
    # Control methods
    # ===========================
    
    def updateAGC(self, osc_index, amplitude, locked):
        """Advance one oscillator's gain servo by a single acquisition cycle and
        return the gain now in force (None without the gain registers).

        Call once per cycle per channel with that cycle's demodulated amplitude —
        the same figure the telemetry already carries, so this costs no extra
        register reads.

        `locked` is the caller's judgement rather than getLockDetect's on
        purpose. Only the worker knows whether the loops are actually closed: a
        sweep and a capacitor adjustment park the oscillators open-loop, where a
        quiet phase can pass the lock test at a frequency that is not a resonance
        at all — and servoing the drive against *that* amplitude would leave the
        gain somewhere arbitrary for the lock that follows.
        """
        if not self._has_output_gain:
            return None

        if not (self._agc_enabled[osc_index] and locked):
            # Manual override, or no lock worth servoing on: hold the manual
            # drive. Re-asserted every cycle so the channel comes out of a sweep,
            # a capacitor adjustment or a lost lock at a known drive level.
            return self.applyManualGain(osc_index)

        target = self._target_amp[osc_index]
        gain = self.getOutputGain(osc_index)
        if gain is None:
            gain = self._manual_gain[osc_index]
        if target <= 0:
            return gain  # no target set — nothing to servo towards

        amp = abs(float(amplitude))
        if amp <= 0:
            correction = self.AGC_MAX_STEP  # nothing coming back at all: climb
        else:
            correction = (target / amp) ** self.AGC_LOOP_GAIN
        correction = min(max(correction, 1 / self.AGC_MAX_STEP), self.AGC_MAX_STEP)

        wanted = gain * correction
        applied = self.setOutputGain(osc_index, min(max(wanted, self.AGC_MIN_GAIN), OUTPUT_GAIN_MAX))
        self._agc_railed[osc_index] = not (self.AGC_MIN_GAIN <= wanted <= OUTPUT_GAIN_MAX)
        self._agc_active[osc_index] = True   # the servo owns the gain from here
        return applied

    def applyManualGain(self, osc_index):
        """Put the drive back to the manual value and hand control of it back to
        that value. Called wherever the loop is deliberately open — standby, a
        sweep, a capacitor adjustment, a lock attempt — and by the servo itself
        when there is no lock to work against, so that every path out of those
        states leaves the channel at a known drive with the AGC not in charge."""
        self._agc_active[osc_index] = False
        self._agc_railed[osc_index] = False
        return self.setOutputGain(osc_index, self._manual_gain[osc_index])

    def standby(self, osc_index: int):
        self.setFreq(osc_index,0)
        self.setInt(osc_index,0)
        self.reset()
        # Open loop from here: the AGC has no resonance to servo against, and a
        # sweep wants the same known drive at every point of it. Written after
        # the reset, not before, so it stands whatever the reset does to the
        # gain register — a sweep resets once per point, and a drive silently
        # zeroed by the first of those would take the whole sweep with it.
        self.applyManualGain(osc_index)

    def startCapAdjust(self, freq_mass, freq_temp):
        """Emit two static (open-loop) tones for nulling the trim capacitor:
        osc 1 at (Fm+Ft)/2 (between the modes) and osc 2 at Fm*0.9 (below the
        mass mode) — both off-resonance, so the demodulator amplitude there is
        dominated by the crystal's static capacitance C0. The integrators are
        held at 0 so the NCOs stay parked; the user minimises both amplitudes by
        tuning the PCB capacitor. Returns the two emitted frequencies."""
        f1 = (freq_mass + freq_temp) / 2.0
        f2 = freq_mass * 0.9
        self.reset()
        self.setInt(1, 0.0)
        self.setInt(2, 0.0)
        self.setLPFFreq(1, self._lpf_freq[1])
        self.setLPFFreq(2, self._lpf_freq[2])
        # Fixed drive throughout: the operator is nulling C0 by watching these
        # amplitudes fall, and a gain moving underneath them would be
        # indistinguishable from turning the capacitor.
        self.applyManualGain(1)
        self.applyManualGain(2)
        self.setFreq(1, f1)
        self.setFreq(2, f2)
        print(f"[QCM] Capacitor-adjust tones: osc1={f1:.0f} Hz, osc2={f2:.0f} Hz")
        return f1, f2

    def capacitorAdjustment(self):
        self.standby(2)
        self.setFreq(1, 6000000)
        self.setInt(1, 0.00)
        self.setLPFFreq(1, self.LPF_FREQ)

        while True:
            try:
                amplitude = self.getMag(1)
                print(f"Amplitude: {amplitude}")
                time.sleep(0.1)
            except KeyboardInterrupt:
                print("\nMeasurement stopped by user")
                self.startup()
                break
            
            
    
    def probe(self, osc_index: int, freq: float, settle: float):
        """One open-loop point: park this oscillator's tone at `freq`, give the
        demodulator `settle` s, and return (amplitude, phase). The caller sets
        the loops up for it (standby, the integrator at 0), as a sweep does."""
        self.setFreq(osc_index, freq)
        self.reset()  # restart the demodulator on the new tone
        time.sleep(settle)
        return self.getMag(osc_index), self.getPhase(osc_index)

    def sweep(self, osc_index: int, start: float, stop: float, step: float, timestep: float):
        self.standby(1)
        self.standby(2)
        
        frequencies = []
        phases = []
        amplitudes = []
        
        for f in range(start, stop, step):
            self.setFreq(osc_index, f)
            self.reset()
            time.sleep(timestep)
            amplitude = self.getMag(osc_index)
            phase = self.getPhase(osc_index)
            frequencies.append(f)
            phases.append(phase)
            amplitudes.append(amplitude)
            print(f"Freq: {f}\t Phase: {phase}\t Amplitude: {amplitude}")      
             
    def beginLock(self, start_freq_mass: float, start_freq_temp: float, osc_indices=(1, 2)):
        """Start one lock attempt and return the oscillators it is locking.

        Returns at once: the caller keeps sampling (sampleLock) while the loops
        pull in, judges the lock from those samples, and ends the attempt with
        finishLock. That is what keeps the data flowing through a GET LOCK — the
        attempt used to sleep through up to ten retries, ~12 s of nothing.

        Only the channels in `osc_indices` are locked, and of those only the ones
        whose start frequency is a resonance; every other channel is parked at
        0 Hz with its integrator off (see is_parked). There is one reset register
        for both loops, so the reset that starts the attempt disturbs a parked
        channel too — harmless, it has nothing to lose."""
        starts = {1: start_freq_mass, 2: start_freq_temp}
        active = tuple(i for i in (1, 2) if i in osc_indices and not is_parked(starts[i]))
        self._parked = {i for i in (1, 2) if i not in active}
        self._acquiring = True

        names = {1: "mass", 2: "temp"}
        print("[Lock] Locking: " + ", ".join(
            f"{names[i]} " + (f"around {starts[i]:.0f} Hz" if i in active else "parked")
            for i in (1, 2)))

        for i in (1, 2):
            # The configured inversion and LPF cutoff, and the manual drive: the
            # AGC only takes over once there is a lock for it to servo against,
            # so every attempt starts from the same known drive level rather
            # than wherever the last one ended up.
            self.setInv(i, self._inv[i])
            self.setLPFFreq(i, self._lpf_freq[i])
            self.applyManualGain(i)
            if i in active:
                self.setFreq(i, starts[i] - self.WINDOW_SIZE / 2)
                self.setInt(i, self.INT_GAIN_PRE_LOCK)
            else:
                self.setFreq(i, 0)
                self.setInt(i, 0)
        self.reset()  # start the loops from a known state (also clears the lock windows)
        return active

    def finishLock(self, active, locked: bool, report: bool = True):
        """End the attempt beginLock started: report how it went, then hand the
        locked channels their configured (post-lock) integrator gain."""
        # Cleared first: should a write below fail, a flag left set would stop
        # every later integrator-gain setting from reaching the hardware.
        self._acquiring = False
        if report:
            self.reportLock(active, locked)
        for i in active:
            self.setInt(i, self._int_gain[i])
        # A successful lock keeps its window: those samples are the ones that
        # just passed the lock test, from the same ~10 Hz loop that carries on
        # filling it. Clearing it, as the blocking lock did (its burst sampled at
        # a different rate), dropped the flag to "unlocked" for the four samples
        # the window needs — now that lock status streams during the attempt,
        # that reads as a lock lost straight after it was gained. A failed
        # attempt starts the window afresh.
        if not locked:
            self.resetLockStats()

    def lockDiagnosis(self, osc_index) -> dict:
        """How one channel stood against the two lock conditions, for a client to
        say why an attempt failed: the mean phase error says whether the loop
        pulled in on a resonance at all, the spread how noisy the lock is. Read
        before finishLock, which clears the window of a failed attempt."""
        buf = self._phase_err[osc_index]
        d = {"samples": len(buf), "tolerance": float(self.LOCK_PHASE_TOLERANCE),
             "std_limit": float(self.LOCK_PHASE_STD), "mean_err": None, "sigma": None,
             "freq": None, "amp": None}
        if len(buf):
            d["mean_err"] = float(abs(buf.mean()))
            d["sigma"] = float(buf.std())
        try:
            d["freq"] = float(self.getFreq(osc_index))
            d["amp"] = float(self.getMag(osc_index))
        except Exception:
            pass
        return d

    def reportLock(self, active, locked: bool):
        if locked:
            names = {1: "mass", 2: "temp"}
            print("[Lock] Locked: " + ", ".join(f"{names.get(i, i)} {self.getFreq(i):.1f} Hz" for i in active))
            print("[Lock] DEBUG: Per oscillator:")
            for i in active:
                q = self.getLockQuality(i)
                print(f"  Oscillator {i}: {self.getFreq(i)} Hz    Phase: {self.getPhase(i)}    "
                      f"Amplitude: {self.getMag(i)}    Quality: {'—' if q is None else f'{q:.4f} rad'}")
            return
        if not active:
            print("[Lock] WARNING: Nothing to lock: both modes are parked (0 Hz).")
            return
        print("[Lock] DEBUG: PLLs did not lock; per mode against the limits:")
        # Lock rests on two conditions per channel, so "did not lock" on its own
        # narrows nothing down. Report both against their limits.
        for i in active:
            buf = self._phase_err[i]
            if not buf:
                print(f"  Oscillator {i}: no phase samples taken")
                continue
            mean, std = abs(buf.mean()), buf.std()
            print(f"  Oscillator {i}: "
                  f"|mean err| {mean:.4f} / {self.LOCK_PHASE_TOLERANCE} "
                  f"{'ok' if mean < self.LOCK_PHASE_TOLERANCE else 'FAIL'}   "
                  f"sigma {std:.4f} / {self.LOCK_PHASE_STD} "
                  f"{'ok' if std < self.LOCK_PHASE_STD else 'FAIL'}   "
                  f"(phase {self.getPhase(i):+.4f}, target "
                  f"{self.getPhaseLockTarget(i):+.4f}, amp {self.getMag(i):.0f})")

    def startupPLL(self, start_freq_mass: float, start_freq_temp: float, osc_indices=(1, 2),
                   settle: float = 1.0):
        """One blocking lock attempt, for the dev shell. The instrument itself
        locks through the worker, which runs the same attempt without blocking."""
        active = self.beginLock(start_freq_mass, start_freq_temp, osc_indices)
        locked = False
        if active:
            time.sleep(settle)  # let the loops pull in
            # Every window is filled before any is judged — evaluating them with
            # `and` would short-circuit and leave the rest empty.
            result = self._fillLockWindows(active)
            locked = all(result.values())
        self.finishLock(active, locked)
        return locked
        
    def getSettingsSnapshot(self) -> dict:
        """Loop/lock configuration as plain data, for recording alongside a run so
        a CSV can be interpreted later without guessing how it was acquired."""
        return {
            "oscillators": {
                str(i): {
                    "int_gain":          self._int_gain.get(i),
                    "lpf_freq":          self._lpf_freq.get(i),
                    "inverted":          self._inv.get(i),
                    "phase_lock_target": self.getPhaseLockTarget(i),
                    # Drive gain: what the AGC was allowed to do, and the gain it
                    # happened to be holding when the run opened. A run taken at a
                    # servoed drive is not directly comparable with one taken at a
                    # fixed drive, so the mode belongs in the record.
                    "agc_enabled":       self._agc_enabled.get(i),
                    "manual_gain":       self._manual_gain.get(i),
                    "target_amp":        self._target_amp.get(i),
                    "output_gain":       self.getOutputGain(i),
                }
                for i in (1, 2)
            },
            "lock_detect": {
                "phase_tolerance": self.LOCK_PHASE_TOLERANCE,
                "phase_std":       self.LOCK_PHASE_STD,
                "window":          self.LOCK_WINDOW,
                "min_samples":     self.LOCK_MIN_SAMPLES,
                "sample_limit":    self.getSampleLimit(),
                "loss_samples":    self.LOCK_LOSS_SAMPLES,
            },
            "parked": sorted(self._parked),
            "window_size": self.WINDOW_SIZE,
            # Weight of the reference arm in DELTA; None on a bitstream without it.
            "ref_gain": self.getRefGain(),
            "agc": {
                "available":  self._has_output_gain,
                "loop_gain":  self.AGC_LOOP_GAIN,
                "max_step":   self.AGC_MAX_STEP,
                "min_gain":   self.AGC_MIN_GAIN,
            },
        }

    def getCoefficients(self) -> dict:
        return dict(self.coefficients)

    def setCoefficients(self, fM_0, fM_1, fM_2, fM_3, fT_0, fT_1, fT_2, fT_3):
        self.coefficients = {
            'fM_0': fM_0, 'fM_1': fM_1, 'fM_2': fM_2, 'fM_3': fM_3,
            'fT_0': fT_0, 'fT_1': fT_1, 'fT_2': fT_2, 'fT_3': fT_3,
        }
        # Hot-patch the running TempCompAlgorithm if one is active
        tc = getattr(self, 'temp_comp', None)
        if tc is not None:
            tc.fM_1, tc.fM_2, tc.fM_3 = fM_1, fM_2, fM_3
            tc.fT_1, tc.fT_2, tc.fT_3 = fT_1, fT_2, fT_3
            tc.a = tc.fM_3 * tc.fT_0 - tc.fT_3 * tc.fM_0
            tc.b = tc.fM_2 * tc.fT_0 - tc.fT_2 * tc.fM_0
            tc.c = tc.fM_1 * tc.fT_0 - tc.fT_1 * tc.fM_0
        print(f"[QCM] Coefficients updated")

    def setMeasurementReference(self, T = 23, mat_dens=19320, z_ratio=1.0, compensated=True):
        """Take the thickness reference: the thickness reads 0 from here.
        `compensated` False is a reference on the mass mode alone: no temperature
        is solved, and the thickness is the uncompensated one (see getMeasurement)."""
        fM = self.getFreq(1)
        if not fM > 0:
            # Every thickness is a ratio against this, so a run cannot start from
            # it — say why here rather than divide by zero further down.
            raise ValueError("mass-mode frequency reads 0 Hz — lock the mass mode before taking a reference")
        self.compensated = bool(compensated)
        scale = self.clockScale()
        self.fM_start = fM / scale
        self.fT_start = self.getFreq(2) / scale if self.compensated else 0.0
        self.T_start = T # would be nice to measure this with a thermometer
        self.temp_comp = tca.TempCompAlgorithm(
            coefficients = self.coefficients,
            T_start=T,
            mat_dens=mat_dens,
            sens_area=self.sens_area,
            mass_sensitivity=self.mass_sensitivity,
            z_ratio=z_ratio,
            freq_virgin=self.freq_virgin,
            tooling_ratio=self.tooling_ratio,
            fM_start= self.fM_start,  # Hz
            fT_start= self.fT_start # Hz
        )

        if self.compensated:
            print(f"[QCM] DEBUG: Reference set: fM={self.fM_start}, fT={self.fT_start}, T={self.T_start}")
        else:
            print(f"[QCM] DEBUG: Reference set (uncompensated, mass mode only): fM={self.fM_start}")

    def measuredTemperature(self) -> float | None:
        """The temperature the compensation solves from the frequencies now,
        under the current reference: what a ZERO carries into the next one (see
        QCMWorker._take_reference). A look only: the running solve is left where
        it was. None without a compensated reference or a solution."""
        tc = getattr(self, 'temp_comp', None)
        if tc is None or not self.compensated:
            return None
        scale = self.clockScale()
        last = tc._last_T
        try:
            T = tc.FreqToTemp(self.getFreq(2) / scale, self.getFreq(1) / scale)[0]
        finally:
            tc._last_T = last
        return float(T) if T is not None and math.isfinite(T) else None

    def getTelemetry(self) -> TelemetryData:
        """One sample of everything the hardware reports directly. Needs no
        measurement reference and no calibration, so it is available in every
        state — which is what keeps the monitor charts live outside a run.

        Lock state and quality are read from the rolling window rather than
        sampled here; the acquisition loop owns the sampling (see sampleLock) so
        the window advances exactly once per cycle."""
        return TelemetryData(
            timestamp=time.time(),
            freq_mass_mode=self.getFreq(1),
            freq_temp_mode=self.getFreq(2),
            amp_mass=self.getMag(1),
            phase_mass=self.getPhase(1),
            amp_temp=self.getMag(2),
            phase_temp=self.getPhase(2),
            lock_mass=self.getLockDetect(1),
            lock_temp=self.getLockDetect(2),
            quality_mass=self.getLockQuality(1),
            quality_temp=self.getLockQuality(2),
        )

    def getMeasurement(self, hold_temp: bool = False, compensated: bool = True) -> MeasurementData:
        """One compensated sample. hold_temp carries the last solved temperature
        forward instead of solving it from fT — see TempCompAlgorithm.FreqToTemp.
        The caller decides when to use it (the worker does, on a lost temp-mode
        lock), so the policy lives with the automation rather than in here.

        A reference taken without the temp mode (see setMeasurementReference),
        or compensated=False, gives no temperature: calculated_thickness is then
        the uncompensated thickness, so the target, the PLC and the charts all
        carry on reading the one figure there is, and `compensated` False on the
        sample says which it is."""
        t = self.getTelemetry()
        # The clock correction applies to both thicknesses: it is the
        # instrument's error, not the crystal's temperature.
        scale = self.clockScale()
        fM, fT = t.freq_mass_mode / scale, t.freq_temp_mode / scale
        clock = dict(clock_ppm=self.clock_ppm, board_c=self.board_c)
        if not (self.compensated and compensated):
            thickness = self.temp_comp.FreqToThickness(fM)
            if np.isfinite(fM) and not self.output_off:
                self.setMockSigFreq(fM)
            return MeasurementData(
                **vars(t),
                uncompensated_thickness=thickness,
                calculated_thickness=thickness,
                calculated_temp=None,
                compensated_freq=fM,
                temp_held=False,
                compensated=False,
                **clock,
            )
        T_calc, uncompensated_thickness_nm, compensated_thickness_nm, compensated_m_freq = \
            self.temp_comp.FreqToTemp(fT, fM, hold_temp=hold_temp)
        # None when the solve failed (FreqToTemp reports that itself).
        if compensated_m_freq is not None and np.isfinite(compensated_m_freq) and not self.output_off:
            self.setMockSigFreq(compensated_m_freq)
        return MeasurementData(
            **vars(t),
            uncompensated_thickness=uncompensated_thickness_nm,
            calculated_thickness=compensated_thickness_nm,
            calculated_temp=T_calc,
            compensated_freq=compensated_m_freq,
            temp_held=bool(hold_temp),
            **clock,
        )

    def setClock(self, ppm: float, board_c: float | None):
        """The reference-clock error (ppm) to take out of both frequencies from
        the next sample on, and the lagged board temperature it came from."""
        self.clock_ppm = float(ppm) if ppm is not None and math.isfinite(ppm) else 0.0
        self.board_c = board_c

    def clockScale(self) -> float:
        """Measured over corrected frequency (see domain/clock_correction.py)."""
        return 1.0 + self.clock_ppm * 1e-6
    
    def moveWindow(self, fM=None, fT=None):
        """Re-centre each PLL's capture window on the frequency it is holding.
        None leaves that channel's window where it is, which is what an unlocked
        channel wants: its frequency readout is not a resonance, and following it
        walks the window away from where the resonance actually is — exactly the
        wrong place for a re-lock to have to start from."""
        if fM is not None:
            self.setFreq(1, fM - (self.WINDOW_SIZE/2))
        if fT is not None:
            self.setFreq(2, fT - (self.WINDOW_SIZE/2))


    def startCalibration(self, cal_file_name):
        # confirm overwrite
        if(input(f"This will overwrite {cal_file_name}. Continue? (y/n): ") != 'y'):
            print("Calibration aborted.")
            return
        
        with open(cal_file_name, mode='w') as cal_file:
                cal_file.write(f"Temp,Freq_T,Freq_M\n")
        
        # Calibration routine
        self.startupPLL()
        while(True):
            temp = input("Current Temperature (C): ")
            if temp == '0':
                break
            freqM = self.getFreq(1)
            freqT = self.getFreq(2)
            print(f"Freq M: {freqM}, Freq T: {freqT} at Temp: {temp}")
            with open(cal_file_name, mode='a') as cal_file:
                cal_file.write(f"{temp},{freqT},{freqM}\n")


        
        
            


 
 
 








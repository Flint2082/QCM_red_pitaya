# Responsible for:

# executing commands
# owning hardware access
# running sweeps
# acquisition loops

# async 
# Listens for commands from application, executes them
# Sends events back to application (e.g. measurement complete, sweep step done, etc.)

import cmath
import json
import math
import time
import threading
import queue
from dataclasses import asdict, dataclass, replace

from domain import autoset
from domain.qcm_interface import QCMInterface
from domain.run_logger import RunLogger, TEMPERATURE_MAX_AGE
from domain.sweep_logger import SweepLogger
from messaging.defines import WorkerState
from messaging.worker_event import *
from messaging.worker_command import *
from domain.acquisition import (DEFAULT_LOG_RATE, DEFAULT_PUBLISH_RATE, DEFAULT_SAMPLE_RATE,
                                Decimator)
from processing.TempCompAlgorithm import absolute_temperature
from processing.deposition_rate import RateEstimator
from domain.clock_correction import ClockCorrection
from domain.materials import log_token
from domain import system_clock
from messaging.log_text import fmt_thickness


def start_temperature(source: str, typed: float, reading, now: float,
                      crystal: tuple[float | None, str] | None = None) -> tuple[float, str]:
    """A run's T start and where it came from.

    source is "manual", "crystal" or an LTC2986 sensor key; reading is the newest
    TemperatureEvent, or None. For "crystal", crystal is the crystal's own
    absolute temperature as the run starts and, when there is none, why (see
    QCMWorker._crystal_temperature). A sensor's reading is used when it is
    current and has a temperature (a hard fault leaves none). Otherwise it is the
    typed-in ambient temperature, with the reason in the description, rather
    than no run: an OPC-triggered deposition must not be held up by a thermometer."""
    if source == "manual":
        return typed, "manual"
    if source == "crystal":
        T, problem = crystal if crystal is not None else (None, "not solved")
        if T is not None:
            return round(float(T), 4), source
    elif (reading is None or not reading.available or reading.timestamp is None
            or now - reading.timestamp > TEMPERATURE_MAX_AGE):
        problem = "no current reading"
    else:
        sensor = next((s for s in reading.sensors if s["key"] == source), None)
        if sensor is None:
            problem = "no such sensor"
        elif sensor["temperature"] is None:
            problem = ", ".join(sensor["faults"]) or "no temperature"
        else:
            return round(float(sensor["temperature"]), 4), source
    return typed, f"manual ({source}: {problem})"


class _AutoSetIO:
    """The hardware as domain/autoset.py sees it, for one AUTO-CONFIG run on the
    worker thread. Every point goes to the sweep log and, unless it is one of
    the null's background points, to the GUI as a sweep point."""

    # Commands that make no sense once the AUTO-CONFIG has finished (it ends in a
    # lock of its own) and are dropped rather than held: a GET LOCK pressed
    # during it would re-lock on the frequencies it is replacing.
    _DROP = (StartSweepCommand, StartAutoSetCommand, StartRefNullCommand, StartCapAdjustCommand,
             StopCapAdjustCommand, StartupPLLCommand)

    # Between stages the GUI hears how far along the run is this often (s).
    TICK = 0.25

    def __init__(self, worker: "QCMWorker", settle: float):
        self.w = worker
        self.qcm = worker.qcm
        self.settle = settle
        self.progress: autoset.Progress | None = None
        self._stage = ("", 1)   # (name, oscillator) of the stage under way
        self._last_tick = 0.0

    def plan(self, stages):
        """The run's stages, for its progress (autoset.Progress). A probe is
        guessed at its settle time plus a little, a lock attempt at what one
        takes on the Pitaya; both are measured as the run goes."""
        self.progress = autoset.Progress(stages, probe_time=self.settle + 0.01,
                                         lock_time=self.w.LOCK_SETTLE + 1.0)

    def _progress_fields(self) -> dict:
        p = self.progress
        if p is None:
            return {}
        step, steps = p.step()
        return {"step": step, "steps": steps, "progress": round(p.fraction(), 3),
                "eta": round(p.remaining(), 1)}

    def _tick(self):
        now = time.monotonic()
        if self.progress is None or now - self._last_tick < self.TICK:
            return
        self._last_tick = now
        name, osc = self._stage
        self.w.event_queue.put(AutoSetProgressEvent(stage=name, message="", oscillator_idx=osc,
                                                    tick=True, **self._progress_fields()))

    def _poll(self):
        """Take what arrived since the last point: ABORT stops the run, the rest
        waits for it to end (QCMWorker._replay_deferred)."""
        while True:
            try:
                cmd = self.w.command_queue.get_nowait()
            except queue.Empty:
                return
            if cmd is None or isinstance(cmd, AbortSweepCommand):
                if cmd is None:
                    self.w.command_queue.put(None)  # the stop sentinel, for the run loop
                raise autoset.AutoSetAborted()
            if isinstance(cmd, self._DROP):
                print(f"[AutoConfig] {type(cmd).__name__} ignored: AUTO-CONFIG is running")
                continue
            self.w._deferred.append(cmd)

    def probe(self, osc, freq, show=True):
        self._poll()
        t0 = time.monotonic()
        mag, phase = self.qcm.probe(osc, freq, self.settle)
        if self.progress is not None:
            self.progress.probe_done(time.monotonic() - t0)
        if show:
            self.w.sweep_logger.write_point(freq, mag, phase, time.time())
            self.w.event_queue.put(SweepPointEvent(frequency=freq, amplitude=mag, phase=phase))
        self._tick()
        return mag * cmath.exp(1j * phase)

    def stage(self, name, message, osc, new_trace, points=0):
        print(f"[AutoConfig] {message}")
        self.w.sweep_logger.write_event("AUTOSET_STAGE", f"{name}: {message}")
        if self.progress is not None:
            self.progress.enter(name, points)
        self._stage = (name, osc)
        self._last_tick = time.monotonic()
        self.w.event_queue.put(AutoSetProgressEvent(stage=name, message=message, oscillator_idx=osc,
                                                    new_trace=new_trace, points=points,
                                                    **self._progress_fields()))

    def note(self, text):
        print(f"[AutoConfig] {text}")
        self.w.sweep_logger.write_event("AUTOSET_NOTE", text)

    def try_lock(self, freq):
        """A real lock attempt on the mass mode alone; the frequency the loop
        holds if it locked, else None. Both loops are left open afterwards."""
        self._poll()
        t0 = time.monotonic()
        try:
            locked = self.qcm.startupPLL(freq, 0.0, osc_indices=(1,), settle=self.w.LOCK_SETTLE)
            return self.qcm.getFreq(1) if locked else None
        finally:
            self.qcm.standby(1)
            self.qcm.standby(2)
            if self.progress is not None:
                self.progress.lock_done(time.monotonic() - t0)
            self._tick()

    def lock_target(self, osc):
        return self.qcm.getPhaseLockTarget(osc)

    def ref_gain(self):
        return self.qcm.getRefGain()

    def ref_gain_range(self):
        return self.qcm.refGainRange()

    def set_ref_gain(self, gain):
        return self.qcm.setRefGain(gain)


@dataclass
class _LockAttempt:
    """A GET LOCK (or automatic re-lock) in progress — see QCMWorker._start_lock."""
    active: tuple          # oscillators being locked (the rest are parked)
    started: float         # time.time() when the loops were released
    resume: bool           # the run log was open: RELOCK rows go into it
    settled: bool = False  # past LOCK_SETTLE: the lock windows now hold judging samples
    auto: bool = False     # the automatic re-lock, not GET LOCK: a failure is not popped up


class QCMWorker(threading.Thread):
    # Commands that need IDLE. While a lock blocked the worker they simply waited
    # in the queue until it was done; a lock that runs alongside the acquisition
    # holds them back until it ends instead, so none is dropped for arriving
    # mid-lock (an OPC GetLock followed straight by StartMeasurement, say).
    _DEFER_WHILE_LOCKING = (StartMeasurementCommand, ZeroCommand, StartSweepCommand, StartCapAdjustCommand,
                            StartAutoSetCommand, StartRefNullCommand)

    def __init__(self, qcm: QCMInterface, command_queue: queue.Queue, event_queue: queue.Queue,
                 version=None, temperatures=None, tec=None):
        super().__init__()
        self.qcm = qcm
        self.version = version  # domain.version.VersionInfo, recorded with each run
        self.command_queue = command_queue
        self.event_queue = event_queue
        self.running = True
        self.state = WorkerState.IDLE
        # Durable server-side CSV log of each run, independent of the WebSocket.
        # Logging problems are pushed to the UI: the live plots keep working when
        # the log is dead, so nothing else would give the operator a clue.
        # temperatures() supplies the LTC2986 readings written beside each
        # sample, tec() the TEC loop's on/off, setpoint and drive.
        self.logger = RunLogger(
            temperatures=temperatures,
            tec=tec,
            on_start=lambda name: self.event_queue.put(RunLogStartedEvent(name=name)),
            on_error=lambda reason: self.event_queue.put(RunLogFailedEvent(reason=reason)),
            on_reclaim=lambda summary, free: self.event_queue.put(
                StorageReclaimedEvent(summary=summary, free_bytes=free)),
        )
        # Durable server-side CSV of each sweep. Unlike the run log a failure here
        # is only printed: the sweep still streams to the UI, and a sweep is cheap
        # to repeat, so it does not warrant its own alarm in the GUI.
        self.sweep_logger = SweepLogger()
        self._run_command = None  # last StartMeasurementCommand, for RetryRunLogCommand
        # Always measuring. Once a lock has aimed the loops and a thickness
        # reference has been taken, every sample is measured (MEASURING) and sent
        # out, logged or not; without a mass-mode lock its thickness is blank.
        # START/STOP only open and close the run log (recording). The reference
        # is taken automatically after a lock until the operator presses ZERO
        # (or the PLC starts a run, which zeroes too), and from then on only by
        # ZERO: a re-lock keeps the deposition baseline.
        self.recording = False
        self._ref_set = False          # a reference exists: thickness can be measured
        self._ref_auto = True          # taken by the worker, not by ZERO: the next lock retakes it
        self._ref_compensated = False  # taken with the temp mode locked
        self._ref_params = None        # the ReferenceParams it was taken with, T start resolved
        # The measurement settings, for automatic references (sent by the server).
        self._ref_defaults = SetReferenceParamsCommand(ambient_temp=23.0)
        # The newest TemperatureEvent, for a run's T start from a thermometer.
        self._temperatures = temperatures
        # Reference-clock correction from the Zynq die temperature, fed from the
        # same events every cycle (domain/clock_correction.py). Off (0 ppm/°C)
        # until the server sends this instrument's coefficient.
        self.clock = ClockCorrection()
        self._t_start_from = "manual"  # where the current run's T start came from
        # The temperature the compensation solves is one track from the
        # reference that first set it: a ZERO re-bases the thickness and carries
        # the temperature measured at that moment into the new reference, so the
        # temperature does not jump to whatever the T start source reads then
        # (a PT100 lagging a TEC step by a degree, the typed-in ambient). The
        # track starts again from the source after anything that may have broken
        # it: a GET LOCK by the operator (a new crystal, a sweep, a mode hop) or
        # new coefficients. It also starts again when the operator has changed
        # the T start source, or typed a new ambient temperature with the
        # typed-in source: that is asking for a new start. See _take_reference.
        self._temp_carry = False       # the next compensated reference carries the temperature
        self._t_anchor = "manual"      # the source the carried temperature first came from
        self._anchor_key = None        # _t_start_key() of the params that started it
        # Target thickness (nm of compensated thickness; 0 = no target). Checked
        # against every measurement; crossing it raises a flag for the operator,
        # the REST API and the PLC, but never stops the run on its own.
        self.target_thickness = 0.0
        self._target_reached = False
        self._last_thickness = 0.0  # most recent compensated thickness, for target changes
        # The film measured since the current reference, for the crystal's
        # material log (DepositEvent). Every reference is followed, but one is
        # only sent once a run log has been open on it: the automatic references
        # after each lock, and a ZERO nothing was logged under, leave no entry.
        # Sent when the log opens, every DEPOSIT_INTERVAL while it is open (so a
        # power cut loses a minute, not the entry), and when the reference ends.
        self._deposit: dict | None = None
        self.DEPOSIT_INTERVAL = 60.0  # s
        self._deposit_sent = 0.0
        # Deposition rate of each thickness, fitted over the last rate window of
        # the run (processing/deposition_rate.py); emptied at every run start.
        self._rate_comp = RateEstimator()
        self._rate_uncomp = RateEstimator()
        # Lock-status emission throttle: send on change, plus a periodic
        # heartbeat so new WS clients converge. Unthrottled this produced
        # ~10 events/sec of WS traffic even when idle.
        self.LOCK_STATUS_HEARTBEAT = 1.0  # seconds
        self._last_lock_status: tuple | None = None
        self._last_lock_emit = 0.0
        # Automatic re-lock: if the lock stays lost this long during a
        # measurement, re-acquire around the last lock frequencies. A temp-only
        # loss that the temperature hold covers does not count — see update().
        self.AUTO_RELOCK_AFTER = 1.0  # seconds
        # After an automatic attempt has failed, the next waits this long: with
        # no crystal, or one that will not lock, a retry every few seconds would
        # do nothing but hammer the loops (and the log).
        self.AUTO_RELOCK_RETRY = 30.0  # seconds
        self._relock_failures = 0
        self.auto_relock = True  # configurable; when off a lost lock is left alone
        self._lock_freqs: tuple | None = None  # (mass, temp) from the last GET LOCK
        self._lock_lost_since: float | None = None
        # Lock attempts. A single attempt — one release of the loops, judged once
        # they have had LOCK_SETTLE to pull in: success as soon as every lock
        # window has filled and passes, failure if that has not happened by
        # LOCK_TIMEOUT. The worker keeps acquiring all the while (see update).
        self.LOCK_SETTLE = 1.0   # s before the lock windows start counting
        self.LOCK_TIMEOUT = 5.0  # s from release to giving up
        self._lock: _LockAttempt | None = None
        self._lock_active: tuple = (1, 2)  # oscillators the last attempt locked
        self._deferred: list = []          # _DEFER_WHILE_LOCKING commands held back
        # Measurement mode. Compensated locks both modes and solves the
        # temperature from fT; uncompensated locks the mass mode alone and parks
        # the temp oscillator. The output is compensated only while the mode is
        # compensated and the reference was taken with the temp mode locked.
        self.compensated = True
        self._comp_ok = True  # last sample produced a thickness (LED 1 flashes if not)
        # Temperature hold: while the temp-mode lock is lost, carry the last
        # solved temperature into the compensation instead of solving it from an
        # fT that is no longer a resonance. The mass mode is still measured, so
        # only the thermal correction freezes — see TempCompAlgorithm.FreqToTemp.
        self.temp_hold = True
        self._temp_held = False  # currently holding, for one-shot logging
        # Lock-frequency tracking: while both modes are locked, periodically
        # re-point the re-lock start frequencies at what the PLLs are actually
        # holding. Over a long deposition the resonances walk away from the
        # crystal profile's stored frequencies (film loading, temperature), and a
        # re-lock aimed at the stored values can end up outside the capture
        # window; aimed at the last known good frequencies it lands in it.
        self.freq_tracking = True
        self.freq_track_interval = 10.0  # seconds between updates
        self._last_freq_track = 0.0
        # Whether a lock attempt has aimed the loops at the start frequencies,
        # with nothing taking them off since. Not at power-up, where the NCOs
        # start from 0 Hz with no resonance anywhere near, nor after a sweep or a
        # capacitor adjustment, which leave them open-loop: the lock detect then
        # judges a phase that no resonance is holding, and a quiet one passes it.
        # Nothing read in that state may move the start frequencies — that is
        # how a fresh start used to overwrite them with 0 Hz.
        self._loops_aimed = False
        # Automatic gain control. The QCM owns the servo itself; the worker owns
        # when it is allowed to run (see _update_agc) and reports a channel that
        # has run out of drive range.
        self._agc_railed = {1: False, 2: False}
        # The servo is tuned per step at 10 steps a second (see
        # QCMInterface.AGC_LOOP_GAIN), so it steps at that rate whatever the
        # sample rate.
        self.AGC_INTERVAL = 0.1  # s
        self._agc_steps = Decimator(1.0 / self.AGC_INTERVAL)
        # Acquisition timing (domain/acquisition.py). update() takes one sample
        # every 1/sample_rate s; the GUI and the PLC, and the run log, each take
        # a subset of them. A new sample rate waits for a run in progress to end,
        # so a run is one rate throughout and its lock windows never change size
        # under it.
        self.sample_rate = DEFAULT_SAMPLE_RATE
        self._pending_sample_rate: float | None = None
        self._publish = Decimator(DEFAULT_PUBLISH_RATE)
        self._log = Decimator(DEFAULT_LOG_RATE)
        self.qcm.setSampleRate(self.sample_rate)
        # Samples actually taken: counted over a second, reported on the lock
        # status heartbeat, and said once when a run falls behind the set rate.
        self._samples = 0
        self._samples_since = time.monotonic()
        self.achieved_rate: float | None = None
        self._rate_low = False

    def stop(self):
        self.running = False
        self.command_queue.put(None) # unblock queue.get()

    def run(self):
        print("QCM worker started")

        next_sample = time.monotonic()
        while self.running:
            try:
                # Samples are taken on a fixed schedule, commands in between as
                # they arrive. (A command used to bring the next sample forward:
                # the loop was a 100 ms wait for one, and the rate came out at
                # 100 ms plus however long a cycle took.)
                wait = next_sample - time.monotonic()
                if wait > 0:
                    try:
                        command = self.command_queue.get(timeout=wait)
                    except queue.Empty:
                        pass
                    else:
                        if command is not None:
                            self.handle_command(command)
                        continue
                # More than a period late (a sweep, a slow cycle): start the
                # schedule again from now rather than take the missed samples
                # back to back.
                period = 1.0 / self.sample_rate
                now = time.monotonic()
                next_sample = next_sample + period if now - next_sample < period else now + period
                self.update()

            except Exception as e:
                self.event_queue.put(
                    ErrorEvent(str(e))
                )

        self.logger.stop()  # flush & close any open run log on shutdown
        self.qcm.leds.off()
        print("QCM worker stopped")

    def _set_state(self, new_state: WorkerState):
        self.state = new_state
        self.event_queue.put(StateEvent(state=new_state, recording=self.recording))

    def _in_run(self) -> bool:
        """A run is in progress: the run log is open (re-locks included)."""
        return self.recording

    def _settled_state(self) -> WorkerState:
        """Where the worker rests outside a lock attempt, sweep or capacitor
        adjustment: measuring once there is a reference to measure against."""
        return WorkerState.MEASURING if self._ref_set and self._loops_aimed else WorkerState.IDLE

    # ============================
    # Locking
    # ============================

    def _start_lock(self, mass: float, temp: float, auto: bool = False):
        """Release the loops around (mass, temp) for a single lock attempt and
        return at once; update() carries it to the end (_advance_lock). A
        reference set by ZERO is left alone, so the deposition baseline carries
        through a re-lock; an automatic one is retaken. Used by GET LOCK and by
        the automatic re-lock (auto); a GET LOCK during an attempt starts it
        over. Caches the frequencies for the auto re-lock to reuse.

        In uncompensated mode only the mass mode is locked, and either mode is
        parked rather than locked when its start frequency is 0 Hz."""
        self._lock_freqs = (mass, temp)
        if not auto:
            self._temp_carry = False   # the next reference starts the temperature from its source
        resume = self._in_run()
        oscs = (1, 2) if self.compensated else (1,)
        self._lock = None
        self._loops_aimed = False  # until beginLock has set them up
        try:
            active = self.qcm.beginLock(mass, temp, oscs)
        except Exception as e:
            self._abort_lock(e, resume)
            return
        self._lock_active = active
        self._loops_aimed = bool(active)
        if not active:
            self.qcm.finishLock(active, False)  # says why
            self.event_queue.put(LockFailedEvent(reason="parked", freq_mass=mass, freq_temp=temp))
            self._lock_lost_since = None
            self._set_state(self._settled_state())
            return
        self._lock = _LockAttempt(active=active, started=time.time(), resume=resume, auto=auto)
        if resume:
            self.logger.write_event("RELOCK_START", "re-acquiring osc " + ", ".join(map(str, active)))
        self._set_state(WorkerState.LOCKING)

    def _advance_lock(self, now: float):
        """One acquisition cycle of the lock attempt in flight."""
        a = self._lock
        if a is None:
            # LOCKING with nothing in flight would never end — and LOCKING
            # refuses START, sweeps and the capacitor adjust.
            self._set_state(WorkerState.IDLE)
            return
        try:
            if not a.settled:
                if now - a.started >= self.LOCK_SETTLE:
                    # Judge only on samples taken once the loops have pulled in.
                    self.qcm.resetLockStats()
                    a.settled = True
                return
            if all(self.qcm.isLockWindowFull(i) and self.qcm.getLockDetect(i) for i in a.active):
                self._finish_lock(True)
            elif now - a.started >= self.LOCK_TIMEOUT:
                # The mass mode alone is still a measurement: uncompensated, or
                # compensated by the temperature already held.
                mass = 1 in a.active and self.qcm.isLockWindowFull(1) and self.qcm.getLockDetect(1)
                self._finish_lock(mass, partial=mass)
        except Exception as e:
            self._abort_lock(e, a.resume)

    def _finish_lock(self, locked: bool, partial: bool = False):
        a, self._lock = self._lock, None
        # Read before finishLock, which clears the lock windows of a failed attempt.
        diag = ({i: self.qcm.lockDiagnosis(i) for i in a.active}
                if not locked and not a.auto else {})
        self.qcm.finishLock(a.active, locked)
        if partial:
            print("[Lock] WARNING: The temp mode did not lock: measuring on the mass mode "
                  + ("with the temperature held" if self._ref_compensated and not self._ref_auto
                     else "without temperature compensation"))
        if not locked:
            self._relock_failures = self._relock_failures + 1 if a.auto else 0
            if not a.auto:
                mass, temp = self._lock_freqs or (None, None)
                self.event_queue.put(LockFailedEvent(
                    reason="timeout", freq_mass=mass, freq_temp=temp,
                    mass=diag.get(1), temp=diag.get(2)))
            elif self._relock_failures == 1:
                print(f"[QCM] Automatic re-lock failed; retrying every {self.AUTO_RELOCK_RETRY:g} s")
        else:
            self._relock_failures = 0
        if a.resume:
            self.logger.write_event("RELOCK", ("lock re-established" + (", temp mode not locked" if partial else ""))
                                    if locked else "re-lock failed")
        self._lock_lost_since = None  # reset the loss timer after any attempt
        # Before any ZERO the reference follows the lock, so the readout starts
        # from 0 at every GET LOCK; never in the middle of a log.
        if locked and (not self._ref_set or (self._ref_auto and not self.recording)):
            self._take_reference(self._ref_defaults, auto=True)
        self._set_state(self._settled_state())
        self._replay_deferred()

    def _abort_lock(self, error, resume: bool):
        """End a lock attempt that raised. Whatever went wrong, the worker must not
        stay in LOCKING: that is how a parked (0 Hz) mode used to hang GET LOCK
        until the service was restarted."""
        print(f"[QCM] Lock attempt aborted: {error}")
        # Raised in beginLock, there is no attempt yet; the channels it meant to
        # lock are the ones it did not park.
        active = (self._lock.active if self._lock is not None
                  else tuple(i for i in (1, 2) if not self.qcm.isParked(i)))
        self._lock = None
        try:
            self.qcm.finishLock(active, False, report=False)
        except Exception as e:
            print(f"[QCM] Could not restore the loop settings after the failed lock: {e}")
        self.event_queue.put(ErrorEvent(f"lock attempt aborted: {error}"))
        mass, temp = self._lock_freqs or (None, None)
        self.event_queue.put(LockFailedEvent(reason="error", freq_mass=mass, freq_temp=temp,
                                             message=str(error)))
        if resume:
            self.logger.write_event("RELOCK", f"re-lock aborted: {error}")
        self._lock_lost_since = None
        self._set_state(self._settled_state())
        self._replay_deferred()

    def _replay_deferred(self):
        pending, self._deferred = self._deferred, []
        for command in pending:
            try:
                self.handle_command(command)
            except Exception as e:
                self.event_queue.put(ErrorEvent(str(e)))

    def _held_lock_freqs(self) -> tuple:
        """(mass, temp) being held, rounded to 100 Hz, for the start frequencies.
        A channel the last lock did not lock keeps the start frequency it had:
        what a parked oscillator reads is not a resonance."""
        prev = self._lock_freqs or (0.0, 0.0)
        return tuple(round(self.qcm.getFreq(i) / 100) * 100 if i in self._lock_active else prev[i - 1]
                     for i in (1, 2))

    def _set_target_reached(self, reached: bool, thickness: float = 0.0):
        """Raise or clear the target-thickness flag and tell everyone once.
        Clearing is emitted too, so the UI, the REST API and the PLC never have
        to guess when a new run invalidates the previous run's flag."""
        if reached == self._target_reached:
            return
        self._target_reached = reached
        self.event_queue.put(TargetReachedEvent(
            reached=reached, thickness=thickness, target=self.target_thickness))

    def _settings_snapshot(self, command) -> dict:
        """Everything that affects how a run is acquired: the loop/lock config the
        QCM owns, plus the worker's own automation flags, the reference's
        material parameters and the firmware version. Recorded once at run
        start. command: the ReferenceParams the reference was taken with."""
        snapshot = self.qcm.getSettingsSnapshot()
        snapshot["auto_relock"] = self.auto_relock
        snapshot["temp_hold"] = self.temp_hold
        snapshot["storage_reclaim"] = {
            "prune_old_runs":   self.logger.prune_old_runs,
            "trim_current_run": self.logger.trim_current_run,
        }
        snapshot["freq_tracking"] = {
            "enabled":  self.freq_tracking,
            "interval": self.freq_track_interval,
        }
        snapshot["acquisition"] = self._acquisition_settings()
        snapshot["clock_correction"] = {
            "tempco_ppm_per_c": self.clock.tempco_ppm,
            "lag_s":            self.clock.lag_s,
        }
        snapshot["measurement"] = {
            "mode":             "compensated" if self._output_compensated() else "uncompensated",
            "reference":        "automatic" if self._ref_auto else "zero",
            "ambient_temp":     command.ambient_temp,
            "t_start_source":   self._t_start_from,
            "mat_dens":         command.mat_dens,
            "z_ratio":          command.z_ratio,
            "material":         command.material,
            "target_thickness": self.target_thickness,
            "rate_window":      self._rate_comp.window,
        }
        # Which software and bitstream took the run.
        if self.version is not None:
            snapshot["version"] = self.version.as_dict()
        return snapshot

    def _acquisition_settings(self) -> dict:
        return {
            "sample_rate":  self.sample_rate,
            "publish_rate": self._publish.rate,
            "log_rate":     self._log.rate,  # 0 = every sample
        }

    def _set_sample_rate(self, rate: float):
        self._pending_sample_rate = None
        if rate == self.sample_rate:
            return
        self.sample_rate = rate
        self.qcm.setSampleRate(rate)
        self._samples, self._samples_since = 0, time.monotonic()
        self.achieved_rate, self._rate_low = None, False
        print(f"[QCM] Sampling at {rate:g} Hz")

    def _start_run_log(self, command) -> bool:
        """Open the run log and write its opening rows. Returns whether recording
        is live — RunLogger reports the failure itself, so callers just carry on."""
        if not self.logger.start():
            return False
        self.logger.write_settings(self._settings_snapshot(command))
        mode = "compensated" if self._output_compensated() else "uncompensated"
        self.logger.write_event("RUN_START", f"T={command.ambient_temp} mat_dens={command.mat_dens} z_ratio={command.z_ratio} mode={mode} "
                                             f"T_source={self._t_start_from} material={log_token(command.material)}")
        return True

    # ---- Material log ----

    def _new_deposit(self, params, compensated: bool, now: float):
        """Start following the film from the reference just taken."""
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now)) + f".{int(now * 1000) % 1000:03d}Z"
        f0 = float(self.qcm.fM_start)
        self._deposit = {
            "id": stamp, "material": params.material or "", "mat_dens": float(params.mat_dens),
            "z_ratio": float(params.z_ratio), "start": now, "end": now, "thickness_nm": 0.0,
            "f_start": f0, "f_end": f0, "compensated": bool(compensated), "logged": False,
        }

    def _deposit_sample(self, data):
        """Carry the latest thickness into the deposit while it is logged.
        Between STOP LOG and the next START LOG on the same reference it stays as
        it was sent at the stop: what happens to the crystal meanwhile (drift,
        a new profile, a remount) is not film. Samples without a thickness (the
        mass mode off resonance) leave the last good value."""
        d = self._deposit
        t, f = data.calculated_thickness, data.compensated_freq
        if (d is None or not self.recording or t is None or f is None
                or not (math.isfinite(t) and math.isfinite(f))):
            return
        tooling = self.qcm.tooling_ratio
        d["thickness_nm"] = t / tooling if tooling and tooling > 0 else t
        d["f_end"] = float(f)
        d["end"] = data.timestamp
        d["compensated"] = bool(data.compensated)

    def _send_deposit(self, still_open: bool):
        """Send the current deposit, if it has been logged."""
        d = self._deposit
        if d is None or not d["logged"]:
            return
        self._deposit_sent = time.monotonic()
        self.event_queue.put(DepositEvent(
            id=d["id"], material=d["material"], mat_dens=d["mat_dens"], z_ratio=d["z_ratio"],
            start=d["start"], end=d["end"], thickness_nm=d["thickness_nm"],
            f_start=d["f_start"], f_end=d["f_end"], compensated=d["compensated"],
            open=still_open))

    def _crystal_temperature(self) -> tuple[float | None, str]:
        """The crystal's absolute temperature from its two modes right now, for
        T start from the crystal (see absolute_temperature), or None and why not.

        Both modes have to be on resonance, and judged on the newest sample as
        well as the lock window: the window can still say locked while a loop
        is pulling in, and a temp mode a few hundred Hz off resonance solves to a
        plausible but wrong temperature."""
        if not self.compensated:
            return None, "uncompensated mode"
        if not all(self.qcm.getLockDetect(i) and self.qcm.isPhaseTrusted(i) for i in (1, 2)):
            return None, "modes not on resonance"
        coefficients = self.qcm.getCoefficients()
        if not (coefficients.get("fM_0", 0) > 0 and coefficients.get("fT_0", 0) > 0):
            return None, "no fM_0/fT_0 in the crystal profile"
        T = absolute_temperature(coefficients, self.qcm.getFreq(1), self.qcm.getFreq(2))
        if T is None:
            return None, "frequencies outside the calibration"
        return T, ""

    def _output_compensated(self) -> bool:
        """Whether the thickness is temperature-compensated: the mode is
        compensated and the reference was taken with the temp mode locked."""
        return self.compensated and self._ref_compensated

    @staticmethod
    def _t_start_key(params):
        """The T start setting a temperature track was started with: the
        source, and the typed-in temperature when that is the source (with a
        sensor it is only the fallback). A ZERO with a different one starts the
        track again from it."""
        source = params.t_start_source
        return (source, round(float(params.ambient_temp), 4) if source == "manual" else None)

    def _take_reference(self, params, auto: bool) -> bool:
        """Zero the thickness here: the mass-mode frequency now becomes the
        reference. Compensated when the mode is compensated and the temp mode
        is locked and on resonance now; otherwise the thickness is the
        uncompensated one until the next reference. auto: taken by the worker
        after a lock, not by ZERO, so the next lock retakes it. Returns whether
        it was taken.

        T start is the temperature measured under the current reference when
        both are compensated, nothing has broken the temperature's track since
        (see _temp_carry) and the T start setting is the one that started it:
        re-basing the thickness leaves the temperature where it is. Otherwise
        it comes from params' T start source."""
        compensated = bool(self.compensated and not self.qcm.isParked(2)
                           and self.qcm.getLockDetect(2) and self.qcm.isPhaseTrusted(2))
        key = self._t_start_key(params)
        carried = None
        if (compensated and self._temp_carry and self._ref_set and self._ref_compensated
                and key == self._anchor_key):
            carried = self.qcm.measuredTemperature()
        if carried is not None:
            T, source = round(carried, 4), f"carried from {self._t_anchor}"
        else:
            T, source = start_temperature(
                params.t_start_source, params.ambient_temp,
                self._temperatures() if self._temperatures else None, time.time(),
                self._crystal_temperature() if params.t_start_source == "crystal" else None)
        try:
            self.qcm.setMeasurementReference(T=T, mat_dens=params.mat_dens,
                                             z_ratio=params.z_ratio, compensated=compensated)
        except Exception as e:
            print(f"[QCM] No reference taken: {e}")
            return False
        # The film under the old reference ends here, if it was being logged
        # (STOP LOG already closed it otherwise); the new one starts at 0.
        if self.recording:
            self._send_deposit(still_open=False)
        self._new_deposit(params, compensated, time.time())
        if self.recording:
            self._deposit["logged"] = True
        self._ref_set, self._ref_auto, self._ref_compensated = True, auto, compensated
        self._ref_params = replace(params, ambient_temp=T)
        self._t_start_from = source
        if carried is None:
            self._t_anchor, self._anchor_key = source, key
        self._temp_carry = compensated
        self._set_target_reached(False)  # the thickness starts again from 0
        self._temp_held = False
        self._comp_ok = True
        self._rate_comp.reset()
        self._rate_uncomp.reset()
        mode = "compensated" if compensated else (
            "uncompensated, temp mode not locked" if self.compensated else "uncompensated")
        print(f"[QCM] {'Automatic reference' if auto else 'ZERO'}: T start {T:g} °C "
              f"{source if carried is not None else 'from ' + source}, {mode}")
        if self.recording:
            self.logger.write_event("ZERO", f"T={T} T_source={source} mat_dens={params.mat_dens} "
                                            f"z_ratio={params.z_ratio} mode={mode} auto={auto} "
                                            f"material={log_token(params.material)}")
        self.event_queue.put(ZeroEvent(auto=auto, compensated=compensated, t_start=T, t_source=source))
        self._send_deposit(still_open=True)   # logged from the start: opens its entry
        return True

    def _start_logging(self, command: StartMeasurementCommand):
        """Open the run log. With command.zero the thickness is zeroed first,
        if the mass mode is locked (as ZERO needs): off resonance the reference
        would be no frequency of the crystal's."""
        if command.zero:
            if not (self._loops_aimed and self.qcm.getLockDetect(1)):
                print("[QCM] Not zeroed: the mass mode is not locked; logging on the reference there is")
            elif not self._take_reference(command, auto=False):
                print("[QCM] Logging without a new reference")
        if not self._ref_set:
            self.event_queue.put(ErrorEvent("nothing is being measured yet: GET LOCK first"))
            return
        if self._pending_sample_rate is not None:  # set since the last sample
            self._set_sample_rate(self._pending_sample_rate)
        self.recording = True
        self._run_command = command
        self._start_run_log(self._ref_params)
        if self._deposit is not None:
            # The film since this reference goes into the crystal's material
            # log, what was measured before the log opened included: a ZERO,
            # then START LOG, is still one deposit.
            self._deposit["logged"] = True
            self._send_deposit(still_open=True)
        self._set_state(self.state)   # tells everyone the log is open

    def _stop_logging(self):
        # Auto-update start frequencies to current locked frequencies (rounded
        # to 100 Hz) — if a lock attempt aimed the loops; see _loops_aimed.
        if (self.state == WorkerState.MEASURING and self._loops_aimed
                and all(self.qcm.getLockDetect(i) for i in self._lock_active)):
            freq_mass, freq_temp = self._held_lock_freqs()
            self.event_queue.put(StartFreqAutoUpdatedEvent(
                freq_mass=freq_mass, freq_temp=freq_temp, source="run_stop"))
        self.logger.write_event("RUN_STOP")
        self.logger.stop()
        self.recording = False
        self._send_deposit(still_open=False)
        if self._lock is not None:
            self._lock.resume = False   # the attempt carries on, out of the log
        self._set_state(self.state)

    def handle_command(self, command: WorkerCommand):

        if self.state == WorkerState.LOCKING and isinstance(command, self._DEFER_WHILE_LOCKING):
            self._deferred.append(command)
            return

        # ============================
        # Control commands
        # ============================

        if isinstance(command, StartupPLLCommand):
            self._start_lock(command.start_freq_mass, command.start_freq_temp)

        # Capacitor adjustment (open-loop tones for nulling the trim cap). It
        # opens the loops, so measuring stops until the next lock.
        elif (isinstance(command, StartCapAdjustCommand) and not self.recording
              and self.state in (WorkerState.IDLE, WorkerState.MEASURING)):
            self._loops_aimed = False  # open-loop tones, and standby after them
            self.qcm.startCapAdjust(command.freq_mass, command.freq_temp)
            self._set_state(WorkerState.CAP_ADJUST)
        elif isinstance(command, StopCapAdjustCommand) and self.state == WorkerState.CAP_ADJUST:
            self.qcm.standby(1)
            self.qcm.standby(2)
            self._set_state(WorkerState.IDLE)

        # Start logging: the measurement runs anyway; this opens the run log.
        elif isinstance(command, StartMeasurementCommand):
            if not self.recording:
                self._start_logging(command)

        # Zero the thickness: a new reference, kept until the next ZERO.
        elif isinstance(command, ZeroCommand):
            if not (self._loops_aimed and self.qcm.getLockDetect(1)):
                self.event_queue.put(ErrorEvent("ZERO needs the mass mode locked"))
            elif self._take_reference(command, auto=False) and self.state == WorkerState.IDLE:
                self._set_state(self._settled_state())

        # The measurement settings, for automatic references.
        elif isinstance(command, SetReferenceParamsCommand):
            self._ref_defaults = command

        # Recording was disabled (usually a full disk) and the operator has since
        # freed space — pick the log back up for the rest of the run.
        elif isinstance(command, RetryRunLogCommand):
            if self.recording and self._run_command and not self.logger.active:
                if self._start_run_log(self._ref_params):
                    self.logger.write_event("RECORDING_RESUMED", "log re-opened mid-run; earlier points are lost")

        # Stop logging; the measurement carries on.
        elif isinstance(command, StopMeasurementCommand) and self.recording:
            self._stop_logging()

        # Sweep. It opens the loops, so measuring stops until the next lock.
        elif (isinstance(command, StartSweepCommand) and not self.recording
              and self.state in (WorkerState.IDLE, WorkerState.MEASURING)):
            self._loops_aimed = False  # the sweep leaves both oscillators open-loop
            self._set_state(WorkerState.SWEEPING)
            self._refresh_leds(False, False, time.time())  # loops open for the whole sweep
            self._run_sweep(command)
            self._set_state(WorkerState.IDLE)

        # AUTO-CONFIG: find both modes, null the reference arm, lock. Like a sweep
        # it opens the loops, and it ends in a lock attempt of its own.
        elif isinstance(command, StartAutoSetCommand):
            if self.recording:
                self.event_queue.put(ErrorEvent("AUTO-CONFIG needs the run log stopped first"))
            elif self.state not in (WorkerState.IDLE, WorkerState.MEASURING):
                self.event_queue.put(ErrorEvent(
                    f"AUTO-CONFIG refused: the measurement is {self.state.name.lower().replace('_', ' ')}"))
            else:
                self._run_autoset(command)

        # NULL REFERENCE: ref_gain at the temperature mode, then the same lock.
        elif isinstance(command, StartRefNullCommand):
            if self.recording:
                self.event_queue.put(ErrorEvent("NULL REFERENCE needs the run log stopped first"))
            elif self.state not in (WorkerState.IDLE, WorkerState.MEASURING):
                self.event_queue.put(ErrorEvent(
                    f"NULL REFERENCE refused: the measurement is {self.state.name.lower().replace('_', ' ')}"))
            else:
                self._run_ref_null(command)

        # ============================
        # Setting commands
        # ============================

        elif isinstance(command, SetRefGainCommand):
            if self.qcm.setRefGain(command.gain) is None:
                print("[QCM] ref_gain not set: this bitstream has no such register")
        elif isinstance(command, SetFrequencyCommand):
            self.qcm.setFreq(command.oscillator_idx, command.frequency)
        elif isinstance(command, SetIntegratorGainCommand):
            self.qcm.setOscConfig(command.oscillator_idx, int_gain=command.gain)
        elif isinstance(command, SetLPFFreqCommand):
            self.qcm.setOscConfig(command.oscillator_idx, lpf_freq=command.freq)
        elif isinstance(command, SetAGCCommand):
            self.qcm.setAGC(command.oscillator_idx, enabled=command.enabled,
                            manual_gain=command.manual_gain, target_amp=command.target_amp)
        elif isinstance(command, SetInvertedCommand):
            self.qcm.setOscConfig(command.oscillator_idx, inverted=command.inverted)
        elif isinstance(command, SetOutputModeCommand):
            self.qcm.setOutputMode(command.mode.value)
        elif isinstance(command, SetLockDetectCommand):
            self.qcm.setLockDetect(command.phase_tolerance, command.phase_std)
        elif isinstance(command, SetAutoRelockCommand):
            self.auto_relock = bool(command.enabled)
            self._lock_lost_since = None  # drop any in-flight timer so toggling can't fire a stale re-lock
        elif isinstance(command, SetTempHoldCommand):
            self.temp_hold = bool(command.enabled)
        elif isinstance(command, SetMeasurementModeCommand):
            changed = bool(command.compensated) != self.compensated
            self.compensated = bool(command.compensated)
            if changed and self.compensated and self._ref_set and not self._ref_compensated:
                print("[QCM] Measurement mode compensated: GET LOCK to lock the temp mode, "
                      "then ZERO for a compensated reference")
        elif isinstance(command, SetFreqTrackingCommand):
            self.freq_tracking = bool(command.enabled)
            # A sub-second interval would poll the frequency registers as fast as
            # the acquisition loop itself for no benefit: the resonances move over
            # minutes, not milliseconds.
            self.freq_track_interval = max(1.0, float(command.interval))
        elif isinstance(command, SetClockCorrectionCommand):
            try:
                self.clock.configure(command.tempco_ppm, command.lag_s)
            except ValueError as e:
                print(f"[QCM] Clock correction not changed: {e}")
            else:
                self._update_clock()
                if self.recording:
                    self.logger.write_event(
                        "CLOCK_CORRECTION",
                        f"tempco={self.clock.tempco_ppm:g} ppm/C lag={self.clock.lag_s:g} s "
                        f"(compensated output steps by the change; ZERO to rebase)")
        elif isinstance(command, SetAcquisitionCommand):
            rates = (self._publish.rate, self._log.rate)
            self._publish.rate = float(command.publish_rate)
            self._log.rate = float(command.log_rate)
            if self._in_run() and command.sample_rate != self.sample_rate:
                self._pending_sample_rate = float(command.sample_rate)
                print(f"[QCM] Sample rate {command.sample_rate:g} Hz applies when this run ends")
            else:
                self._set_sample_rate(float(command.sample_rate))
            if self._in_run() and (self._publish.rate, self._log.rate) != rates:
                self.logger.write_event("ACQUISITION", json.dumps(self._acquisition_settings(),
                                                                  sort_keys=True, separators=(",", ":")))
        elif isinstance(command, SetRateWindowCommand):
            # Mid-run too: a longer window fills from the samples to come, a
            # shorter one drops the oldest at the next sample.
            self._rate_comp.window = command.window
            self._rate_uncomp.window = command.window
        elif isinstance(command, SetTargetThicknessCommand):
            self.target_thickness = max(0.0, float(command.target))
            # Raising the target mid-run means the film is below it again, so the
            # flag has to drop; the next crossing then reports honestly.
            if self._target_reached and (self.target_thickness == 0.0 or
                                         self.target_thickness > self._last_thickness):
                self._set_target_reached(False, self._last_thickness)
        elif isinstance(command, SetStorageReclaimCommand):
            self.logger.set_reclaim(command.prune_old_runs, command.trim_current_run)
        elif isinstance(command, SetSensorParamsCommand):
            self.qcm.setSensorParams(command.mass_sensitivity, command.sens_area, command.freq_virgin, command.tooling_ratio)
        elif isinstance(command, SetCoefficientsCommand):
            self._temp_carry = False  # possibly another crystal: the next reference starts afresh
            self.qcm.setCoefficients(
                command.fM_0, command.fM_1, command.fM_2, command.fM_3,
                command.fT_0, command.fT_1, command.fT_2, command.fT_3,
            )
        elif isinstance(command, StepClockCommand):
            self._step_clock(command)
        else:
            raise ValueError(f"Unknown command type: {type(command)}")

    def _step_clock(self, command: StepClockCommand):
        """Step the wall clock forward to a client's time (domain/system_clock.py).
        Done here, between two samples, so that no sample straddles the step,
        and only while measuring or idle: a lock attempt, sweep or capacitor
        adjustment times itself in wall time, and a run log would get a jump of
        days in its time column. What runs on through it moves with it: the
        deposition-rate windows, the board-clock lag and the worker's timers."""
        result = command.result
        try:
            if result.get("cancelled"):
                return
            if self.recording:
                result["refused"] = "a run log is open"
                return
            if self.state not in (WorkerState.IDLE, WorkerState.MEASURING):
                result["refused"] = f"the measurement is {self.state.name.lower().replace('_', ' ')}"
                return
            target = command.target + (time.monotonic() - command.requested_mono)
            step = target - time.time()
            if step < system_clock.MIN_STEP_S:
                result["step_s"] = 0.0
                return
            system_clock.set_system_time(target)
            self._rate_comp.shift(step)
            self._rate_uncomp.shift(step)
            self.clock.shift(step)
            self._last_lock_emit += step
            self._last_freq_track += step
            if self._lock_lost_since is not None:
                self._lock_lost_since += step
            result["step_s"] = step
        except Exception as e:
            result["error"] = f"{type(e).__name__}: {e}"
        finally:
            command.done.set()

    def _run_sweep(self, command: StartSweepCommand):
        self.qcm.standby(1)
        self.qcm.standby(2)
        # make sure the LPF cutoff is set to the default for sweeps to keep things consistent
        self.qcm.setLPFFreq(command.oscillator_idx, self.qcm.LPF_FREQ)
        n_points = int(math.floor((command.stop_freq - command.start_freq) / command.step_size)) + 1
        # Record the sweep to disk as it is taken, so it survives a WS drop and
        # can be downloaded or re-plotted later. An abort still yields the file
        # written so far — a partial sweep is worth keeping.
        self.sweep_logger.start({
            "oscillator_idx": command.oscillator_idx,
            "start_freq":     command.start_freq,
            "stop_freq":      command.stop_freq,
            "center_freq":    (command.start_freq + command.stop_freq) / 2,
            "span":           command.stop_freq - command.start_freq,
            "step_size":      command.step_size,
            "settle_time":    command.settle_time,
            "n_points":       n_points,
            "lpf_freq":       self.qcm.LPF_FREQ,
        })
        for i in range(n_points):
            # Check for abort between points
            try:
                cmd = self.command_queue.get_nowait()
                if isinstance(cmd, AbortSweepCommand):
                    self.sweep_logger.write_event("SWEEP_ABORTED", f"stopped after {i} of {n_points} points")
                    self.event_queue.put(SweepCompleteEvent(name=self.sweep_logger.stop()))
                    return
            except queue.Empty:
                pass

            freq = command.start_freq + i * command.step_size
            self.qcm.setFreq(command.oscillator_idx, freq)
            self.qcm.reset() # resets the PLL integratos, making sure the frequency is the desired one.
            time.sleep(command.settle_time)
            amplitude = self.qcm.getMag(command.oscillator_idx)
            phase = self.qcm.getPhase(command.oscillator_idx)
            self.sweep_logger.write_point(freq, amplitude, phase, time.time())
            self.event_queue.put(SweepPointEvent(frequency=freq, amplitude=amplitude, phase=phase))
        self.event_queue.put(SweepCompleteEvent(name=self.sweep_logger.stop()))

    def _run_autoset(self, command: StartAutoSetCommand):
        """Find both modes, null the reference arm, then lock on what was found
        (domain/autoset.py). Runs on this thread like a sweep, so nothing else
        is sampled meanwhile; ABORT stops it between points, and any other
        command waits for it to end. The points are recorded as one sweep log,
        stages and findings included, so a run that went wrong can be read back."""
        cfg = autoset.AutoSetConfig(
            start=command.start_freq, stop=command.stop_freq, step=command.step_size,
            ratio=command.ratio, span=command.span, b_step=command.b_step,
            settle=command.settle_time, pick=command.pick,
            pick_min_ratio=command.pick_min_ratio, null=command.null)
        result = self._run_search("autoset", {"autoset": asdict(cfg)}, cfg.settle,
                                  lambda io: autoset.run(io, cfg))
        if result.ok:
            # The start frequencies everything else locks from (GET LOCK, the
            # PLC, the automatic re-lock); the server saves them into the
            # active crystal.
            self.event_queue.put(StartFreqAutoUpdatedEvent(
                freq_mass=result.freq_mass, freq_temp=result.freq_temp, source="autoset"))
            self._start_lock(result.freq_mass, result.freq_temp)
        self._replay_deferred()

    def _run_ref_null(self, command: StartRefNullCommand):
        """NULL REFERENCE: set ref_gain at the temperature mode, without the
        search (domain/autoset.run_null), then re-lock on the same start
        frequencies — failed or not, the loops go back to where they were aimed."""
        params = {"freq_mass": command.freq_mass, "freq_temp": command.freq_temp,
                  "span": command.span, "b_step": command.b_step, "settle": command.settle_time}
        self._run_search("null", {"null": params}, command.settle_time,
                         lambda io: autoset.run_null(io, command.freq_mass, command.freq_temp,
                                                     command.span, command.b_step))
        self._start_lock(command.freq_mass, command.freq_temp)
        self._replay_deferred()

    def _run_search(self, kind: str, params: dict, settle: float, body):
        """Run one AUTO-CONFIG or NULL REFERENCE on this thread, as a sweep: the
        loops parked open, one known demodulator, every point recorded to one
        sweep log with its stages and findings, ABORT between points. Reports
        the result and returns it, leaving the state SWEEPING on success (the
        caller locks next) and IDLE otherwise."""
        self._loops_aimed = False   # open loop from here until the lock at the end
        self._set_state(WorkerState.SWEEPING)
        self._refresh_leds(False, False, time.time())
        self.qcm.standby(1)
        self.qcm.standby(2)
        for i in (1, 2):
            self.qcm.setLPFFreq(i, self.qcm.LPF_FREQ)   # as a sweep: one known demodulator
        gain_before = self.qcm.getRefGain()
        self.sweep_logger.start({**params, "lpf_freq": self.qcm.LPF_FREQ, "ref_gain": gain_before})
        try:
            result = body(_AutoSetIO(self, settle))
        except autoset.AutoSetAborted:
            result = autoset.AutoSetResult(ok=False, kind=kind, message="aborted")
        except Exception as e:
            result = autoset.AutoSetResult(ok=False, kind=kind, message=f"stopped by an error: {e}")
        finally:
            try:
                self.qcm.standby(1)
                self.qcm.standby(2)
                # A null stopped half way would leave ref_gain at its trial value.
                if not result.ok and gain_before is not None:
                    self.qcm.setRefGain(gain_before)
            except Exception as e:
                print(f"[AutoConfig] Could not park the loops: {e}")
        self.sweep_logger.write_event("AUTOSET_RESULT", json.dumps(result.as_dict(), separators=(",", ":")))
        self.event_queue.put(SweepCompleteEvent(name=self.sweep_logger.stop()))
        what = "NULL REFERENCE" if kind == "null" else "AUTO-CONFIG"
        print(f"[AutoConfig] {what} {'done' if result.ok else 'failed'}: {result.message}")
        self.event_queue.put(AutoSetResultEvent(**result.as_dict()))
        if not result.ok:
            self._set_state(WorkerState.IDLE)
        return result

    def _track_lock_freqs(self, lock_mass: bool, lock_temp: bool, now: float):
        """While both modes are locked, keep the re-lock start frequencies on the
        frequencies actually being held.

        The stored crystal frequencies are where the resonances were when the
        profile was written. Film loading pulls the mass mode down by kHz over a
        deposition and temperature moves both, so by the middle of a long run the
        stored values can sit outside the PLL capture window (+/- WINDOW_SIZE/2)
        of where the resonance now is — and a re-lock aimed there fails however
        healthy the crystal is. Following the lock while it is good means a lost
        lock is re-acquired from the last place it was known to be.

        Only sampled while locked, and only once a lock attempt has aimed the
        loops (see _loops_aimed): from power-up until the first lock the NCOs
        run from 0 Hz, and during and after a sweep or a capacitor adjustment
        they sit open-loop. The phase readout there can be quiet enough to pass
        the lock test at a frequency that is not a resonance at all.

        This does not touch the crystal profile on disk. The profile's start
        frequencies describe the crystal as calibrated; the operator saves a new
        set deliberately (the run-stop update prompts for exactly that).

        Only the modes the last lock locked are followed; a parked one keeps its
        start frequency.
        """
        if not (self.freq_tracking and self._loops_aimed):
            return
        if self.state not in (WorkerState.MEASURING, WorkerState.IDLE):
            return
        locks = {1: lock_mass, 2: lock_temp}
        if not (self._lock_active and all(locks[i] for i in self._lock_active)):
            return
        if now - self._last_freq_track < self.freq_track_interval:
            return
        self._last_freq_track = now
        # Rounded to 100 Hz: the capture window is thousands of Hz wide, so this
        # is far finer than a re-lock needs, and it keeps the value readable in
        # the settings field it lands in.
        freqs = self._held_lock_freqs()
        if freqs == self._lock_freqs:
            return  # nothing moved — no event, no UI churn
        self._lock_freqs = freqs
        self.event_queue.put(StartFreqAutoUpdatedEvent(
            freq_mass=freqs[0], freq_temp=freqs[1], source="tracking"))

    def _update_agc(self, data, lock_mass: bool, lock_temp: bool):
        """Advance the drive-gain servo by one cycle per channel, using the
        amplitudes this cycle's telemetry has already read.

        Gated on the worker state for the same reason _track_lock_freqs is:
        during a sweep or a capacitor adjustment the oscillators are parked
        open-loop, where the phase can sit quiet enough to pass the lock test at
        a frequency that is not a resonance at all. Those states want a fixed,
        known drive and set it themselves — the servo must not walk it.

        It steps every AGC_INTERVAL rather than every sample: the servo's gain
        is per step, so stepping at the sample rate would make it ten times
        faster at 100 Hz, and the drive dither that comes with it ten times
        larger in the measured frequency.
        """
        if self.state not in (WorkerState.MEASURING, WorkerState.IDLE):
            return
        if not self._agc_steps.due(time.monotonic(), 1.0 / self.sample_rate):
            return
        for osc, amp, locked in ((1, data.amp_mass, lock_mass),
                                 (2, data.amp_temp, lock_temp)):
            self.qcm.updateAGC(osc, amp, locked)
            self._note_agc_rail(osc)

    def _note_agc_rail(self, osc: int):
        """Report the edges of a railed AGC, once each.

        A channel sitting at the end of its gain range with the amplitude still
        off target is not a fault worth stopping a run for — the loop is locked
        and the frequency is good — but the drive has stopped holding the
        amplitude anywhere near where it was asked to, which is the one thing the
        AGC was there to do. Said once at each edge, it cannot pass silently and
        cannot flood the log either."""
        railed = self.qcm.getAGCRailed(osc)
        if railed == self._agc_railed[osc]:
            return
        self._agc_railed[osc] = railed
        gain = self.qcm.getOutputGain(osc)
        where = "?" if gain is None else f"{gain:.4f}"
        if railed:
            print(f"[QCM] AGC osc {osc} out of range at gain {where} — "
                  f"the target amplitude cannot be reached")
            self.logger.write_event(
                "AGC_RAIL", f"osc {osc} at drive gain limit {where}; target amplitude unreachable")
        else:
            self.logger.write_event("AGC_RAIL_END", f"osc {osc} back in range at drive gain {where}")

    def _note_temp_hold(self, holding: bool, data):
        """Record the edges of a temperature hold in the run log, once each.

        Every measurement row already carries lock_temp, so the interval is
        recoverable from the data either way; these rows are here so that reading
        the log top to bottom says plainly where the temperature stopped being a
        measurement and started being a carried-over value."""
        if holding == self._temp_held:
            return
        self._temp_held = holding
        # calculated_temp is None when the compensation itself failed, which is a
        # separate fault with its own message — don't format it as a number.
        T = data.calculated_temp
        held = f"{T:.4f}" if isinstance(T, (int, float)) and math.isfinite(T) else "?"
        if holding:
            print(f"[Lock] WARNING: Temp-mode lock lost — holding T = {held} °C; "
                  f"thickness output continues from the mass mode")
            self.logger.write_event(
                "TEMP_HOLD",
                f"temp-mode lock lost; holding T={held} C, compensated thickness "
                f"still tracking the mass mode; no re-lock attempted")
        else:
            self.logger.write_event("TEMP_HOLD_END", "temp-mode lock back; solving T from fT again")

    def _check_target(self, data):
        """Raise the target-thickness flag the first time the compensated
        thickness reaches the target. The run is left running on purpose — the
        operator (or the PLC reading the flag) decides what happens next, and an
        unattended stop on a mis-set threshold would end the deposition early.

        Only the upward crossing counts: thickness dips back below the target
        (noise, a re-lock) must not retract a flag the PLC has already acted on.
        """
        thickness = data.calculated_thickness
        if thickness is None or not math.isfinite(thickness):
            return
        self._last_thickness = thickness
        if self.target_thickness <= 0 or self._target_reached:
            return
        if thickness >= self.target_thickness:
            print(f"[QCM] Target thickness reached: {fmt_thickness(thickness)} of {fmt_thickness(self.target_thickness)}")
            self.logger.write_event("TARGET_REACHED", f"{thickness:.4f} nm >= target {self.target_thickness:.4f} nm")
            self._set_target_reached(True, thickness)

    def _count_sample(self, mono: float):
        """Count this sample towards the achieved rate, and say once when a run
        falls more than 10 % behind the set rate, and again when it recovers."""
        self._samples += 1
        elapsed = mono - self._samples_since
        if elapsed < 1.0:
            return
        self.achieved_rate = self._samples / elapsed
        self._samples, self._samples_since = 0, mono
        low = self.recording and self.achieved_rate < 0.9 * self.sample_rate
        if low == self._rate_low:
            return
        self._rate_low = low
        if low:
            msg = (f"sampling at {self.achieved_rate:.1f} Hz of the {self.sample_rate:g} Hz set; "
                   f"a cycle takes longer than the sample period")
            print(f"[QCM] {msg}")
            self.logger.write_event("SAMPLE_RATE_LOW", msg)
        else:
            self.logger.write_event("SAMPLE_RATE_OK", f"sampling at {self.achieved_rate:.1f} Hz again")

    def update(self):
        mono = time.monotonic()
        if self._pending_sample_rate is not None and not self._in_run():
            self._set_sample_rate(self._pending_sample_rate)
        self._count_sample(mono)
        self._update_clock()
        # Whether this sample goes out to the GUI and the PLC.
        publish = self._publish.due(mono, 1.0 / self.sample_rate)

        # Advance the phase-error window by exactly one sample per channel per
        # cycle. This is the only place that samples it during normal running, so
        # the window, sized from the sample rate, spans a fixed time.
        lock_mass, quality_mass = self.qcm.sampleLock(1)
        lock_temp, quality_temp = self.qcm.sampleLock(2)

        # Emit lock status on change (immediate UI feedback) or as a periodic
        # heartbeat — not every loop iteration, which floods the WS clients.
        now = time.time()
        parked_mass, parked_temp = self.qcm.isParked(1), self.qcm.isParked(2)
        status = (lock_mass, lock_temp, parked_mass, parked_temp)
        if status != self._last_lock_status or now - self._last_lock_emit >= self.LOCK_STATUS_HEARTBEAT:
            self.event_queue.put(LockStatusEvent(
                lock_mass=lock_mass, lock_temp=lock_temp,
                quality_mass=quality_mass, quality_temp=quality_temp,
                parked_mass=parked_mass, parked_temp=parked_temp,
                sample_rate=self.achieved_rate))
            self._last_lock_status = status
            self._last_lock_emit = now

        # Keep the re-lock start frequencies on the frequencies being held, so a
        # lost lock is re-acquired from where the resonances are now.
        self._track_lock_freqs(lock_mass, lock_temp, now)

        # A lock attempt runs alongside the acquisition rather than instead of
        # it: it advances here, once per cycle, and the readings below keep
        # streaming while the loops pull in. It may end this cycle, in MEASURING
        # (or IDLE when there is still no reference).
        if self.state == WorkerState.LOCKING:
            self._advance_lock(now)

        if self.state == WorkerState.CAP_ADJUST:
            # Live amplitude feedback while adjusting the trim capacitor. The
            # drive gain goes with it: the amplitude is proportional to it, so a
            # bare reading cannot be judged against any fixed scale once the
            # drive is a setting rather than a constant.
            if publish:
                self.event_queue.put(CapAdjustEvent(
                    amp_mass=self.qcm.getMag(1), amp_temp=self.qcm.getMag(2),
                    gain_mass=self.qcm.getOutputGain(1), gain_temp=self.qcm.getOutputGain(2)))
        elif self.state == WorkerState.MEASURING:
            self._measure(lock_mass, lock_temp, now, mono, publish)
        else:
            # Not measuring — no lock yet, or locking: push the raw readings anyway.
            # Frequencies, amplitudes, phases and lock quality need neither a
            # measurement reference nor a calibration, so there is no reason for
            # the monitor to sit blank while the operator is locking up or
            # judging a lock before starting a run.
            #
            # A re-lock in the middle of a run lands here too. Its loops are
            # being walked across the capture window, so no thickness from them
            # means anything: the run log gets RELOCK_START / RELOCK rows around
            # the gap instead, and the target cannot be tripped by the walk.
            telemetry = self.qcm.getTelemetry()
            # The AGC runs while idle too. A run is started on a lock that is
            # already up, so the drive has to have settled *before* the operator
            # presses start — otherwise every run would open with the servo
            # still hunting.
            self._update_agc(telemetry, lock_mass, lock_temp)
            if publish:
                self.event_queue.put(TelemetryEvent(data=telemetry))

        self._refresh_leds(lock_mass, lock_temp, now)

    def _update_clock(self):
        """Give the clock correction the newest die reading (a new one arrives
        once a second; the rest of the cycles it holds) and the QCM the error it
        now stands at."""
        reading = self._temperatures() if self._temperatures else None
        if reading is not None:
            self.clock.update(reading.timestamp, reading.zynq_die_c)
        self.qcm.setClock(self.clock.ppm, self.clock.board_c)

    def _measure(self, lock_mass: bool, lock_temp: bool, now: float, mono: float, publish: bool):
        """One measurement cycle, logged or not. Every sample goes into the
        deposition rate, the target check and the lock automation; the run log
        (while it is open) and the GUI/PLC take theirs on their own schedules."""
        # Before any ZERO the reference follows the lock: one taken while the
        # temp mode was not locked is retaken once it is, compensated this time.
        if (self._ref_auto and not self._ref_compensated and self.compensated and not self.recording
                and lock_mass and lock_temp and self.qcm.isPhaseTrusted(2) and self.qcm.isPhaseTrusted(1)):
            self._take_reference(self._ref_defaults, auto=True)
        compensated = self._output_compensated()
        # A lost temp-mode lock leaves fT pointing at nothing in particular.
        # With the hold on, the last solved temperature is carried forward so
        # that only the thermal correction freezes and the compensated thickness
        # keeps following the film. With the hold off the operator has asked for
        # the live solve instead, and that is what they get: the temperature
        # comes out of whatever fT currently reads, with the lock flag and the
        # lock quality beside it to say how far to trust it. Either way a sample
        # is produced every cycle.
        #
        # The hold engages on the newest sample as well as on the lock flag. The
        # flag is judged over a window and drops a few samples into a loss, and
        # the temperatures solved in between — from an fT already sliding off
        # resonance — were what the hold then carried forward. One sample's
        # phase error says straight away that fT has left the resonance, so the
        # temperature held is the last one solved on it.
        hold_temp = compensated and self.temp_hold and not (lock_temp and self.qcm.isPhaseTrusted(2))
        data = self.qcm.getMeasurement(hold_temp=hold_temp, compensated=compensated)
        if not lock_mass:
            # Off resonance the mass-mode readout is no film: no thickness, rate
            # or temperature is shown, sent or logged until the lock is back.
            data.calculated_thickness = data.uncompensated_thickness = None
            data.calculated_temp = data.compensated_freq = None
            data.calculated_rate = data.uncompensated_rate = None
        else:
            data.calculated_rate = self._rate_comp.update(data.timestamp, data.calculated_thickness)
            data.uncompensated_rate = self._rate_uncomp.update(data.timestamp, data.uncompensated_thickness)
            self._deposit_sample(data)
        if self.recording and mono - self._deposit_sent >= self.DEPOSIT_INTERVAL:
            self._send_deposit(still_open=True)
        thickness = data.calculated_thickness
        self._comp_ok = thickness is not None and math.isfinite(thickness)
        if self.recording and self._log.due(mono, 1.0 / self.sample_rate):
            self.logger.write_measurement(data)  # durable on-disk record (WS-independent)
        if compensated and lock_mass:
            self._note_temp_hold(hold_temp, data)
        self._update_agc(data, lock_mass, lock_temp)
        self._check_target(data)
        if publish:
            self.event_queue.put(MeasurementEvent(data=data))
        # Keep each PLL capture window centred on its current frequency — but
        # only for a channel that is locked. An unlocked loop's readout is not a
        # resonance, and following it walks the window away from where the
        # resonance actually is, which is precisely what the next re-lock
        # attempt has to start from. An unlocked channel holds its last good
        # centre instead. (A parked channel is never locked.)
        self.qcm.moveWindow(
            data.freq_mass_mode if lock_mass else None,
            data.freq_temp_mode if lock_temp else None,
        )

        # Automatic re-lock, and only for a lost *mass* mode. That is the mode
        # the thickness is measured from, and nothing in software can retrieve
        # it once it is off resonance.
        #
        # A temp-only loss is left alone whichever way the hold is set. There is
        # one global reset register, so a lock attempt re-parks *both* NCOs at
        # pre-lock gain: it drags the mass loop through a re-acquisition it did
        # not need and interrupts the thickness output while it runs, and when
        # lock detection is marginal rather than the lock genuinely being gone,
        # it does that over and over while breaking the very loops it is trying
        # to rescue. The temp loop left alone keeps running with its capture
        # window where the lock was last good (see moveWindow), which is the
        # best place for it to come back from on its own. GET LOCK re-acquires
        # both on demand.
        if lock_mass or 1 not in self._lock_active:
            self._lock_lost_since = None
        elif self.auto_relock and self._lock_freqs is not None:
            wait = self.AUTO_RELOCK_RETRY if self._relock_failures else self.AUTO_RELOCK_AFTER
            if self._lock_lost_since is None:
                self._lock_lost_since = now
            elif now - self._lock_lost_since >= wait:
                if not self._relock_failures:
                    print(f"[Lock] WARNING: Mass-mode lock lost for {wait:g} s — trying an automatic re-lock")
                self._start_lock(*self._lock_freqs, auto=True)

    def _refresh_leds(self, lock_mass: bool, lock_temp: bool, now: float):
        """Front-panel LEDs (see domain/status_leds.py).

        LEDs 2 and 3 show each mode's lock while the loops are closed, but not
        through a sweep or a capacitor adjustment, which park them open-loop:
        a quiet phase there can pass the lock test at a frequency that is no
        resonance at all. LED 1 flashes while a run has a problem worth walking
        over to the instrument for."""
        closed = self.state in (WorkerState.IDLE, WorkerState.MEASURING, WorkerState.LOCKING)
        problem = self._in_run() and (
            self.state == WorkerState.LOCKING                 # re-locking mid-run
            or not lock_mass                                 # thickness off resonance
            or (self._output_compensated() and not lock_temp)  # temperature held / unreliable
            or not self.logger.active                        # run is not being recorded
            or not self._comp_ok)                            # no thickness came out
        self.qcm.leds.update(lock_mass=closed and lock_mass, lock_temp=closed and lock_temp,
                             problem=problem, now=now)

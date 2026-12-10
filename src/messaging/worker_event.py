from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional

from domain.measurement import MeasurementData, TelemetryData
from messaging.defines import WorkerState

@dataclass(kw_only=True)
class Event:
    # timestamp: float = field(default_factory=time.time)
    pass

@dataclass
class ErrorEvent(Event):
    message: str

@dataclass
class StateEvent(Event):
    state: WorkerState
    recording: bool = False   # the run log is open (START/STOP)

@dataclass
class SweepPointEvent(Event):
    frequency: float
    amplitude: float
    phase: float

@dataclass
class SweepCompleteEvent(Event):
    name: str | None = None  # CSV the sweep was recorded to, None = not recorded

@dataclass
class AutoSetProgressEvent(Event):
    """An AUTO-CONFIG stage starting. new_trace: the points after this are a new
    sweep (the client clears its sweep plot); points: how many it will have.
    With tick set, only how far the run is has changed (sent a few times a
    second between stages). step/steps: stage number from 1 and how many the
    plan has; progress: share of the run done (0–1); eta: seconds the plan
    still needs (domain/autoset.Progress). None/0 when there is no plan."""
    stage: str
    message: str
    oscillator_idx: int
    new_trace: bool = False
    points: int = 0
    tick: bool = False
    step: int = 0
    steps: int = 0
    progress: float | None = None
    eta: float | None = None

@dataclass
class AutoSetResultEvent(Event):
    """How an AUTO-CONFIG or a NULL REFERENCE ended (domain/autoset.AutoSetResult)."""
    ok: bool
    message: str
    kind: str = "autoset"   # "autoset" or "null"
    freq_mass: float | None = None
    freq_temp: float | None = None
    strength_mass: float | None = None
    strength_temp: float | None = None
    modes: list = field(default_factory=list)
    ref_gain: float | None = None
    ref_gain_limited: bool = False
    leftover_lock: float | None = None
    leftover_total: float | None = None

@dataclass
class MeasurementEvent(Event):
    data: MeasurementData

@dataclass
class TelemetryEvent(Event):
    """Raw hardware readings, emitted while a run is *not* in progress so the
    monitor stays live without a measurement reference. During a run the same
    fields ride along on MeasurementEvent instead — emitting both would double
    every point on the raw charts."""
    data: TelemetryData

@dataclass
class LockFailedEvent(Event):
    # "timeout": the mass mode had not passed the lock test by LOCK_TIMEOUT;
    # "parked": both start frequencies are 0 Hz, nothing to lock; "error": the
    # attempt raised (message says what).
    reason: str = "timeout"
    freq_mass: float | None = None   # start frequencies the attempt used (Hz)
    freq_temp: float | None = None
    message: str = ""
    # QCMInterface.lockDiagnosis of each channel the attempt locked, at the end.
    mass: dict | None = None
    temp: dict | None = None

@dataclass
class LockStatusEvent(Event):
    lock_mass: bool
    lock_temp: bool
    quality_mass: float | None  # phase-error std (rad); None = window not full yet
    quality_temp: float | None
    # Oscillator parked at 0 Hz by the last lock attempt (a 0 Hz start
    # frequency, or the temp mode of an uncompensated lock): never locked, and
    # not expected to be.
    parked_mass: bool = False
    parked_temp: bool = False
    # Samples a second the acquisition loop actually took over the last second,
    # None until it has run for one.
    sample_rate: float | None = None

@dataclass
class CapAdjustEvent(Event):
    amp_mass: float
    amp_temp: float
    # Drive gain each tone is being emitted at. The amplitude scales with it, so
    # without it the readout means nothing on its own: the same capacitor
    # setting reads differently at different drives, and neither reading is
    # comparable with one taken before the gain register existed. None when the
    # bitstream has no gain register (the drive is then fixed in hardware).
    gain_mass: float | None = None
    gain_temp: float | None = None

@dataclass
class StartFreqAutoUpdatedEvent(Event):
    freq_mass: float
    freq_temp: float
    # Where the update came from. "run_stop" is the one-off at the end of a run,
    # which the operator is expected to notice and save into the crystal profile;
    # "tracking" is the periodic follow, which happens all through a run and must
    # therefore stay quiet.
    source: str = "run_stop"

@dataclass
class RunLogStartedEvent(Event):
    name: str  # CSV this run is being recorded to, on the Pitaya

@dataclass
class StorageReclaimedEvent(Event):
    """Run CSVs were deleted to keep recording. Permanent, so it is surfaced —
    the operator has to be able to see that data went away and what is left."""
    summary: str
    free_bytes: int | None

@dataclass
class RunLogFailedEvent(Event):
    reason: str  # why the run is not being recorded (disk full, write error, ...)

@dataclass
class ZeroEvent(Event):
    """A new thickness reference: the thickness reads 0 from here. auto: taken
    by the worker after a lock, before any ZERO; compensated: the temp mode was
    locked, so the thickness is temperature-compensated from this reference."""
    auto: bool
    compensated: bool
    t_start: float
    t_source: str

@dataclass
class DepositEvent(Event):
    """The film measured since one thickness reference, for the crystal's
    material log: sent when a log opens on the reference, once a minute while
    it is logged, and when the log stops or a ZERO takes a new reference
    during it. A reference nothing was logged on is never sent. While no log
    is open the entry does not change; a new log on the same reference brings
    it up to the whole film since the reference. Times are Unix
    seconds; thickness_nm is the film on the crystal (tooling ratio taken out);
    f_start/f_end are the temperature-clean mass-mode frequency at the
    reference and at the last sample with the mass mode locked."""
    id: str
    material: str
    mat_dens: float
    z_ratio: float
    start: float
    end: float
    thickness_nm: float
    f_start: float
    f_end: float
    compensated: bool
    open: bool

@dataclass
class TargetReachedEvent(Event):
    """Target-thickness flag. Emitted when the target is crossed (reached=True)
    and again when it is cleared at the start of a run or on a target change
    (reached=False), so consumers never have to infer the flag from state."""
    reached: bool
    thickness: float  # compensated thickness at the moment of the transition
    target: float     # target that was in force (0 = target disabled)

@dataclass
class SystemStatusEvent(Event):
    integrator_gain_mass_mode: float
    integrator_gain_temp_mode: float
    inv_mass_mode: bool
    inv_temp_mode: bool
    lock_status_mass_mode: bool
    lock_status_temp_mode: bool
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional

from domain.measurement import MeasurementData, TelemetryData

@dataclass(kw_only=True)
class ApiEvent:
    # timestamp: float = field(default_factory=time.time)
    pass

@dataclass
class ErrorEvent(ApiEvent):
    message: str

@dataclass
class StateEvent(ApiEvent):
    # IDLE / RUNNING / LOCKING / SWEEPING / CAP_ADJUST, as the PLC reads it:
    # RUNNING means the run log is open, IDLE that it is not.
    state: str
    measuring: bool = False   # thickness is being measured (a lock and a reference), logged or not

@dataclass
class SweepPointEvent(ApiEvent):
    frequency: float
    amplitude: float
    phase: float

@dataclass
class SweepCompleteEvent(ApiEvent):
    name: str | None = None  # CSV the sweep was recorded to, None = not recorded

@dataclass
class AutoSetProgressEvent(ApiEvent):
    """An AUTO-CONFIG stage starting, or (tick) how far it is; see the worker-side event."""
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
class AutoSetResultEvent(ApiEvent):
    """How an AUTO-CONFIG or a NULL REFERENCE ended; see the worker-side event."""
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
class MeasurementEvent(ApiEvent):
    data: MeasurementData

@dataclass
class TelemetryEvent(ApiEvent):
    """Raw hardware readings, pushed while no run is in progress — see the
    worker-side event of the same name."""
    data: TelemetryData

@dataclass
class LockFailedEvent(ApiEvent):
    # See the worker-side event of the same name.
    reason: str = "timeout"
    freq_mass: float | None = None
    freq_temp: float | None = None
    message: str = ""
    mass: dict | None = None
    temp: dict | None = None

@dataclass
class LogEvent(ApiEvent):
    level:     str    # DEBUG / INFO / WARNING / ERROR
    message:   str
    timestamp: float
    source:    str = "SYSTEM"   # LOCK, MEASURE, RUN, TEC, ... (api/log_lines.py)

@dataclass
class LockStatusEvent(ApiEvent):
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
class CapAdjustEvent(ApiEvent):
    amp_mass: float
    amp_temp: float
    # Drive gain each tone is emitted at, so the client can refer the amplitude
    # to a common drive instead of colouring a number that moves with the gain.
    # None when the bitstream has no gain register.
    gain_mass: float | None = None
    gain_temp: float | None = None

@dataclass
class StartFreqAutoUpdatedEvent(ApiEvent):
    freq_mass: float
    freq_temp: float
    # Where the update came from. "run_stop" is the one-off at the end of a run,
    # which the operator is expected to notice and save into the crystal profile;
    # "tracking" is the periodic follow, which happens all through a run and must
    # therefore stay quiet.
    source: str = "run_stop"

@dataclass
class RunLogStartedEvent(ApiEvent):
    name: str  # CSV this run is being recorded to, on the Pitaya

@dataclass
class StorageReclaimedEvent(ApiEvent):
    """Run CSVs were deleted to keep recording. Permanent, so it is surfaced —
    the operator has to be able to see that data went away and what is left."""
    summary: str
    free_bytes: int | None

@dataclass
class RunLogFailedEvent(ApiEvent):
    reason: str  # why the run is not being recorded (disk full, write error, ...)

@dataclass
class ZeroEvent(ApiEvent):
    """A new thickness reference: the thickness reads 0 from here. auto: taken
    by the worker after a lock, before any ZERO; compensated: the temp mode was
    locked, so the thickness is temperature-compensated from this reference."""
    auto: bool
    compensated: bool
    t_start: float
    t_source: str

@dataclass
class DepositEvent(ApiEvent):
    """The film measured since one logged thickness reference; see the
    worker-side event. The server writes it into the active crystal's
    material log, then passes it on to the browsers."""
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
class TargetReachedEvent(ApiEvent):
    """Target-thickness flag: True when the target is crossed, False when it is
    cleared (run start / target change). Drives the UI popup, the REST flag and
    the OPC TargetReached node."""
    reached: bool
    thickness: float
    target: float

@dataclass
class SystemStatusEvent(ApiEvent):
    integrator_gain_mass_mode: float
    integrator_gain_temp_mode: float
    inv_mass_mode: bool
    inv_temp_mode: bool
    lock_status_mass_mode: bool
    lock_status_temp_mode: bool

@dataclass
class TemperatureEvent(ApiEvent):
    """One round of readings from the LTC2986 temperature sensors, from
    workers/temperature_worker.py. `sensors` holds one dict per sensor (key,
    name, channel, temperature in °C or None, faults); it is empty while the
    chip is unavailable, and `error` then says why. `available` is about the
    LTC2986 only: `zynq_die_c` is the Zynq's die temperature (°C, None when
    unreadable), reported either way."""
    available: bool
    sensors: list[dict] = field(default_factory=list)
    error: str | None = None
    zynq_die_c: float | None = None
    timestamp: float | None = None

@dataclass
class CalibrationStatusEvent(ApiEvent):
    """Once a second: whether the crystal has settled for a calibration point,
    and why not. See domain/calibration_recorder.py for the fields."""
    status: dict

@dataclass
class TecStatusEvent(ApiEvent):
    """Every step of the TEC temperature loop, and once a second while it is
    off. See workers/tec_worker.py for the fields."""
    status: dict

@dataclass
class CalibrationPointsEvent(ApiEvent):
    """The calibration points and settings, after any change. `added` is the
    point just taken, when that is what changed them."""
    points: list[dict]
    settings: dict
    added: dict | None = None
    # The clock correction the points' fM_corr/fT_corr were worked out with:
    # tempco_ppm, lag_s, ref_c (see api/server.py, _clock_corrected).
    clock: dict | None = None

@dataclass
class OpcStatusEvent(ApiEvent):
    connected: bool
    enabled: bool = True  # False = bridge switched off (opc_enabled), not a lost link
    ambient_temp:    float | None = None
    start_freq_mass: float | None = None
    start_freq_temp: float | None = None
    density:         float | None = None
    z_ratio:         float | None = None
import threading
from dataclasses import dataclass, field
from messaging.defines import OutputMode

@dataclass
class ApiCommand:
    pass

# =========================================== 
# Control commands
# ===========================================

@dataclass
class StartupPLLCommand(ApiCommand):
    start_freq_mass: float
    start_freq_temp: float

@dataclass
class SetCoefficientsCommand(ApiCommand):
    fM_0: float
    fM_1: float
    fM_2: float
    fM_3: float
    fT_0: float
    fT_1: float
    fT_2: float
    fT_3: float

@dataclass
class StartMeasurementCommand(ApiCommand):
    """Start logging; zero takes a new reference first with these parameters."""
    ambient_temp: float
    mat_dens: float = 19320.0  # kg/m^3 — deposited film density
    z_ratio: float = 1.0       # Lu-Lewis z for this crystal's cut; 1.0 = no Z-match (period formula)
    t_start_source: str = "manual"  # T start from ambient_temp, "crystal", or an LTC2986 sensor key
    zero: bool = False
    material: str = ""         # library name the film values came from, "" = set by hand

@dataclass
class ZeroCommand(ApiCommand):
    """Zero the thickness: take a new reference with these parameters."""
    ambient_temp: float
    mat_dens: float = 19320.0
    z_ratio: float = 1.0
    t_start_source: str = "manual"
    material: str = ""

@dataclass
class SetReferenceParamsCommand(ApiCommand):
    """The parameters automatic references are taken with."""
    ambient_temp: float
    mat_dens: float = 19320.0
    z_ratio: float = 1.0
    t_start_source: str = "manual"
    material: str = ""

@dataclass
class StopMeasurementCommand(ApiCommand):
    pass

@dataclass
class RetryRunLogCommand(ApiCommand):
    """Re-open the run log for a measurement that is running unrecorded, after
    the operator has freed disk space."""
    pass

@dataclass
class StartSweepCommand(ApiCommand):
    oscillator_idx: int
    start_freq: float
    stop_freq: float
    step_size: float
    settle_time: float

@dataclass
class AbortSweepCommand(ApiCommand):
    pass  # also stops an AUTO-CONFIG, which runs as a sweep

@dataclass
class StartAutoSetCommand(ApiCommand):
    """Find both modes, null the reference arm and lock — see the worker command."""
    start_freq: float
    stop_freq: float
    step_size: float
    ratio: float
    span: float
    b_step: float
    settle_time: float
    pick: str = "upper"
    pick_min_ratio: float = 0.0
    null: bool = True

@dataclass
class StartRefNullCommand(ApiCommand):
    """NULL REFERENCE — see the worker command."""
    freq_mass: float
    freq_temp: float
    span: float
    b_step: float
    settle_time: float

@dataclass
class SetRefGainCommand(ApiCommand):
    gain: float  # weight of the reference arm in DELTA = IN1 - gain * IN2

# ===========================================
# Setting commands
# ===========================================

@dataclass
class SetFrequencyCommand(ApiCommand):
    oscillator_idx: int
    frequency: float

@dataclass
class SetIntegratorGainCommand(ApiCommand):
    oscillator_idx: int
    gain: float

@dataclass
class SetInvertedCommand(ApiCommand):
    oscillator_idx: int
    inverted: bool

@dataclass
class SetLPFFreqCommand(ApiCommand):
    oscillator_idx: int
    freq: float  # LPF cutoff frequency in Hz

@dataclass
class SetAGCCommand(ApiCommand):
    """Drive gain for one oscillator. With `enabled` the gain is servoed to hold
    the demodulated amplitude at `target_amp` while that channel is locked;
    without it — the manual override — the drive stays at `manual_gain`, which is
    also what an unlocked channel gets either way."""
    oscillator_idx: int
    enabled: bool
    manual_gain: float  # output_gain_N while not servoing; 0..0.5 (1.0 = undivided drive)
    target_amp: float   # demodulated amplitude the AGC holds

@dataclass
class SetOutputModeCommand(ApiCommand):
    # One analog output, one selector: the mode itself names the oscillator
    # (MODE_1_* / MODE_2_*), so there is no separate oscillator index.
    mode: OutputMode

@dataclass
class SetLockDetectCommand(ApiCommand):
    phase_tolerance: float  # rad — max |mean phase error|
    phase_std: float        # rad — max phase-error std ("lock quality")

@dataclass
class SetAutoRelockCommand(ApiCommand):
    enabled: bool  # re-acquire automatically when lock is lost mid-measurement

@dataclass
class SetMeasurementModeCommand(ApiCommand):
    """Compensated (both modes locked, temperature solved from fT) or
    uncompensated (mass mode only; the temp oscillator is parked). Read at GET
    LOCK and at run start, so a run keeps the mode it was started in."""
    compensated: bool

@dataclass
class SetTempHoldCommand(ApiCommand):
    """Hold the last calculated temperature while the temp-mode lock is lost,
    instead of solving the compensation from an untrustworthy fT."""
    enabled: bool

@dataclass
class SetFreqTrackingCommand(ApiCommand):
    """Periodically re-point the lock start frequencies at the frequencies the
    PLLs are actually holding, so a re-lock starts from where the resonances
    are now rather than where they were when the crystal was activated."""
    enabled: bool
    interval: float  # seconds between updates

@dataclass
class SetClockCorrectionCommand(ApiCommand):
    """Correct both frequencies for the reference clock's drift with board
    temperature (domain/clock_correction.py)."""
    tempco_ppm: float  # ppm per °C of lagged Zynq die temperature; 0 = off
    lag_s: float       # time constant of the lag on the die temperature

@dataclass
class SetStorageReclaimCommand(ApiCommand):
    """What the run logger may delete when the data partition runs low. Both are
    permanent — a run CSV is the only copy of that run."""
    prune_old_runs: bool     # delete finished runs, oldest first
    trim_current_run: bool   # drop the oldest parts of the run in progress

@dataclass
class SetSensorParamsCommand(ApiCommand):
    mass_sensitivity: float
    sens_area: float
    freq_virgin: float = 0.0  # Hz — pristine crystal frequency, 0 = unset
    tooling_ratio: float = 1.0  # proportional scaling of reported thickness

@dataclass
class SetAcquisitionCommand(ApiCommand):
    """Acquisition timing: sample, publish and log rates in Hz (log 0 = every sample)."""
    sample_rate: float
    publish_rate: float
    log_rate: float

@dataclass
class SetRateWindowCommand(ApiCommand):
    """Seconds of thickness the deposition rate is fitted over."""
    window: float

@dataclass
class SetTargetThicknessCommand(ApiCommand):
    target: float  # nm of compensated thickness; 0 disables the target

@dataclass
class StartCapAdjustCommand(ApiCommand):
    freq_mass: float
    freq_temp: float

@dataclass
class StopCapAdjustCommand(ApiCommand):
    pass

@dataclass
class StepClockCommand(ApiCommand):
    """Step the wall clock forward to a client's time (server.clock_sync). The
    worker sets `done` when it has, or has refused; `result` then says which."""
    target: float          # the client's time, Unix seconds, when it was received
    requested_mono: float  # time.monotonic() at that moment
    done: threading.Event = field(default_factory=threading.Event)
    result: dict = field(default_factory=dict)

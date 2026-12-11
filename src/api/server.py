# Responsible for:
#
# Exposing REST endpoints for control commands
# Streaming measurement events to clients over WebSocket
# Translating HTTP/WS messages into app-layer commands/events
# No business logic — pure transport

import asyncio
import collections
import hashlib
import json
import logging
import math
import mimetypes
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone

import app
import uvicorn
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from domain.calibration_recorder import CalibrationRecorder
from domain.calibration_sequence import CalibrationSequence
from domain import clock_correction as clk
from domain import system_clock
from domain import atomic_file
from domain.crystal import (CrystalManager, CrystalProfile, areal_mass_ng_cm2, deposit_summary,
                            profile_from_dict, sanitize_name)
from domain import materials as mat
from domain.qcm_interface import OUTPUT_GAIN_MAX, WINDOW_SIZE, is_parked
from domain.run_logger import MIN_FREE_BYTES, RUNS_DIR, part_number, run_base
from domain.sweep_logger import SWEEPS_DIR
from domain.temperature_sensors import SENSORS
from domain.updater import MAX_BUNDLE_BYTES, UpdateError, Updater
from plc.opc_worker import _READ_KEYS as OPC_READ_KEYS, _CTRL_KEYS as OPC_CTRL_KEYS
from messaging.api_command import *
from messaging.api_event import CalibrationPointsEvent, CalibrationStatusEvent, LogEvent
from messaging.defines import OutputMode
from messaging.log_text import fmt_duration, fmt_thickness
from api import log_lines
from processing.TempCompAlgorithm import absolute_temperature, aim_ratio
from processing.deposition_rate import (DEFAULT_WINDOW as RATE_WINDOW, MAX_WINDOW as RATE_WINDOW_MAX,
                                        MIN_WINDOW as RATE_WINDOW_MIN)
from domain import acquisition as acq


# ==================================================
# Listening ports
# ==================================================

# 8000 is the instrument's address in every script, bookmark and note. Port 80
# lets the plain address (http://rp-f0ea58.local/) open the same interface; it
# is free once the Red Pitaya OS web server (redpitaya_nginx) is disabled.
API_PORT = 8000
PLAIN_HTTP_PORT = 80


def listen_sockets(host: str = "0.0.0.0", port: int = API_PORT,
                   extra_ports: tuple = (PLAIN_HTTP_PORT,)) -> list:
    """Bound sockets for uvicorn: `port` always (a failure there is fatal, as
    before), plus each of `extra_ports` that is free. A taken extra port, e.g.
    80 on a box where nginx still runs, is reported and skipped."""
    sockets = []
    for p in (port, *extra_ports):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, p))
        except OSError as e:
            s.close()
            if p == port:
                for other in sockets:
                    other.close()
                raise
            print(f"[API] Port {p} not available ({e}); the interface is on port {port} only")
            continue
        sockets.append(s)
    return sockets


# ==================================================
# Log capture — forwards print() and logging to WS clients
# ==================================================

_ANSI_RE = re.compile(r"\x1b(?:\[[0-9;]*[A-Za-z]|\][^\x07]*\x07|[^[])")

def _clean(text: str) -> str:
    """Strip ANSI escape codes and stray carriage returns."""
    return _ANSI_RE.sub("", text).replace("\r", "")


class _StdoutForwarder:
    """Wraps sys.stdout so that print() lines are also pushed as LogEvents,
    each with the level and source log_lines reads from it."""

    STREAM = "stdout"

    def __init__(self, original, event_queue: queue.Queue):
        self._original = original
        self._queue = event_queue
        self._buf = ""
        self._prev = None   # (level, source) of the last line, for an indented one after it

    def write(self, text: str):
        if not text:
            return
        self._original.write(text)
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                try:
                    level, source, message = log_lines.classify(_clean(line), self.STREAM, self._prev)
                    self._prev = (level, source)
                    self._queue.put_nowait(
                        LogEvent(level=level, message=message, timestamp=time.time(), source=source))
                except Exception:
                    pass

    def flush(self):
        self._original.flush()

    def fileno(self):
        try:
            return self._original.fileno()
        except Exception:
            return -1

    def isatty(self):
        return getattr(self._original, "isatty", lambda: False)()


class _StderrForwarder(_StdoutForwarder):
    """Like _StdoutForwarder for stderr: thread tracebacks and other error
    output come out as ERROR, Python's warnings as WARNING (log_lines)."""

    STREAM = "stderr"


class _LoggingForwarder(logging.Handler):
    """Forwards Python logging records to the event queue as LogEvents."""

    def __init__(self, event_queue: queue.Queue):
        super().__init__()
        self._queue = event_queue

    def emit(self, record: logging.LogRecord):
        try:
            level, source, message = log_lines.from_record(
                record.name, record.levelname, _clean(record.getMessage()))
            self._queue.put_nowait(
                LogEvent(level=level, message=message, timestamp=record.created, source=source))
        except Exception:
            pass


# ==================================================
# Persistent settings
# ==================================================

# Every key _save_settings writes. Anything else found in settings.json comes
# from an older version of this server: it is reported and dropped on load, so
# the file never accumulates keys that no longer mean anything (which otherwise
# makes it impossible to tell, while debugging, whether a value is in use).
_SETTING_KEYS = frozenset({
    "osc_settings", "output_mode", "lock_phase_tolerance", "lock_phase_std",
    "auto_relock", "temp_hold", "freq_tracking", "freq_track_interval", "measurement_mode",
    "prune_old_runs", "trim_current_run",
    "active_crystal", "ambient_temp", "t_start_source", "mat_dens", "z_ratio",
    "material", "zmatch",
    "target_thickness", "rate_window", "sample_rate", "publish_rate", "log_rate",
    "lock_aim", "lock_aim_temp", "clock_tempco", "clock_lag_s", "ref_gain",
    "opc_enabled", "opc_url", "opc_user", "opc_password", "opc_base_node",
})

# AUTO-CONFIG defaults (domain/autoset.py). The mass mode is searched for upward
# from AUTOSET_START: the fundamental is a crystal's lowest mode, so the first
# lockable one met is it. The temperature mode is looked for over AUTOSET_SPAN
# around fM times the active crystal's fT/fM, or AUTOSET_RATIO (an SC-cut's
# B/C mode ratio) when there is none.
AUTOSET_START, AUTOSET_STOP, AUTOSET_STEP = 5.0e6, 6.0e6, 1000.0   # Hz
AUTOSET_SPAN, AUTOSET_B_STEP = 50e3, 100.0                          # Hz
AUTOSET_SETTLE = 0.02                                               # s per point
AUTOSET_RATIO = 1.0987

# The LOGS tab: the lines a page is sent when it connects, and how long a lock
# status must hold before the log tells of it (s).
LOG_HISTORY = 1500
LOCK_LOG_HOLD = 2.0

# How the temperature mode's lock start frequency is chosen. "ratio": the mass
# mode's start frequency times the active calibration's fT/fM at the aim
# temperature (processing/TempCompAlgorithm.aim_ratio), so it follows film
# loading and can only point at the mode the profile was calibrated on.
# "fixed": the profile's (or tracked) temperature start frequency, as typed.
LOCK_AIMS = ("ratio", "fixed")
LOCK_AIM_TEMP_RANGE = (-20.0, 120.0)  # °C

# Measurement modes. "compensated" locks both modes and solves the temperature
# from fT; "uncompensated" locks the mass mode alone and parks the temp
# oscillator, for a crystal with no usable temp mode or no calibration.
MEASUREMENT_MODES = ("compensated", "uncompensated")

# Where a run's start temperature (T start) comes from: the typed-in ambient
# temperature, the crystal's own absolute temperature from its two modes, or an
# LTC2986 sensor's reading, each taken at the moment the run starts. The QCM
# worker falls back to the typed-in value when the source has none.
T_START_SOURCES = ("manual", "crystal", *(s.key for s in SENSORS))

# OPC keys, kept together because they are carried through verbatim when the
# bridge is disabled (see _save_settings).
_OPC_SETTING_KEYS = ("opc_enabled", "opc_url", "opc_user", "opc_password", "opc_base_node")

# The settings every instrument starts from and that RESTORE DEFAULTS returns
# to. They ship with the software rather than being captured per box, so every
# QCM behaves the same out of the box and a restore is reproducible: if these
# values need to change, they change here, in review, for everyone.
#
# This is also the single definition of each default — __init__ initialises the
# server state from it, so there is no second copy to drift.
#
# Four persisted settings are deliberately absent, which is what keeps these
# universal: the OPC connection is site wiring (resetting the PLC address would
# cut the link to the coater), the active crystal is the consumable this
# particular box has fitted — no repo-wide default can name the right one, and
# clearing it would take the calibration with it — the clock correction
# (clock_tempco, clock_lag_s) is measured on this Red Pitaya's own oscillator,
# and ref_gain is the null for this box's crystal cable. All four survive a
# restore.
DEFAULT_SETTINGS = {
    # Post-lock loop settings, matching QCMInterface's own defaults.
    #
    # The AGC ships off, at a manual drive gain of 0.25 — a quarter of the
    # undivided sinewave, which is what the hardware put out before output_gain_N
    # existed. That difference is worth knowing about: an instrument coming from
    # an older build is driven more gently than it was, so the amplitudes on the
    # Monitor tab drop with it, and any figure chosen against the old drive —
    # the target amplitude below above all — wants re-reading at the new one.
    #
    # It also sits halfway up the range, the gain register being capped at 0.5
    # (see OUTPUT_GAIN_MAX): the AGC starts every unlocked channel here and can
    # only double the drive from it before it rails. That is enough for the ~2x
    # the b-mode loses over 20 K and not much more, so a crystal that also needs
    # the drive raised for film loading wants a lower manual gain to start from.
    #
    # Switching the AGC on needs a target amplitude: 1024 is a typical
    # demodulated amplitude at a healthy lock, so it puts the servo in the right
    # decade to start from, but the figure that belongs here is whatever *this*
    # crystal returns — read one off a good lock rather than trusting the
    # default, or the gain can simply run to a rail on the first lock.
    "osc_settings": {
        "1": {"int_gain": 1e-7, "lpf_freq": 200.0, "inverted": True,
              "agc_enabled": False, "manual_gain": 0.25, "target_amp": 1024.0},
        "2": {"int_gain": 1e-7, "lpf_freq": 200.0, "inverted": True,
              "agc_enabled": False, "manual_gain": 0.25, "target_amp": 1024.0},
    },
    "output_mode": 0,               # OutputMode.DELTA — the error signal
    "lock_phase_tolerance": 0.1,    # rad, max |mean phase error|
    "lock_phase_std": 0.1,          # rad, max phase-error sigma ("lock quality")
    "auto_relock": True,            # re-acquire automatically on a lost lock
    "temp_hold": True,              # hold the last temperature while temp lock is lost
    "measurement_mode": "compensated",  # both modes; "uncompensated" = mass mode only
    "freq_tracking": True,          # follow the locked frequencies for re-lock
    "freq_track_interval": 10.0,    # s between lock-frequency updates
    "lock_aim": "ratio",            # temp-mode start from the mass mode's (LOCK_AIMS)
    "lock_aim_temp": 25.0,          # degC the temp-mode aim is worked out at
    "prune_old_runs": True,         # delete finished runs when the disk runs low
    "trim_current_run": True,       # drop the oldest parts of the run in progress
    "ambient_temp": 23.0,           # degC, room temperature
    "t_start_source": "manual",     # T start from ambient_temp, "crystal", or a sensor key (T_START_SOURCES)
    # The film: a material from the library (domain/materials.py) gives the
    # density and the Z-ratio, scaled to the active crystal's quartz. mat_dens
    # and z_ratio are what is in force, worked out from the material; they are
    # used as they stand only with no material (film values set by hand).
    "material": mat.DEFAULT_MATERIAL,
    "zmatch": "table",              # "table": the material's Z-ratio; "off": z = 1 (period formula)
    "mat_dens": 19320.0,            # kg/m3, gold
    "z_ratio": 1.0,                 # Lu-Lewis z in force; 1.0 = no Z-match (period formula)
    "target_thickness": 0.0,        # nm, 0 = no target
    "rate_window": RATE_WINDOW,     # s of thickness the deposition rate is fitted over
    # Acquisition timing (domain/acquisition.py): the worker samples at
    # sample_rate, the GUI and the PLC get publish_rate of those samples a
    # second, and the run log log_rate (0 = every sample).
    "sample_rate": acq.DEFAULT_SAMPLE_RATE,    # Hz
    "publish_rate": acq.DEFAULT_PUBLISH_RATE,  # Hz
    "log_rate": acq.DEFAULT_LOG_RATE,          # Hz, 0 = every sample
}


def _clamp(value, lo, hi) -> float:
    return min(max(float(value), lo), hi)


# ==================================================
# Run files on disk
# ==================================================

# Block size for streaming a multi-part run back out. 1 MB keeps the copy loop
# out of the way of the worker's own writes without holding much.
_DOWNLOAD_BLOCK = 1024 ** 2


def _run_files(base: str) -> list[str]:
    """The parts of one run that are still on disk, in order. A run is normally
    a single CSV; a long one is several, and the reclaim may have taken the
    earliest of them, so this is the authority on what a run currently consists
    of rather than the base name existing as a file."""
    try:
        names = [f for f in os.listdir(RUNS_DIR)
                 if f.endswith(".csv") and run_base(f) == base]
    except OSError:
        return []
    return sorted(names, key=part_number)


def _grouped_runs() -> list[dict]:
    """Runs on disk, newest first, with the parts of each folded into one entry:
    `size` totals them and `parts` counts them."""
    groups: dict[str, dict] = {}
    try:
        for f in os.listdir(RUNS_DIR):
            if not f.endswith(".csv"):
                continue
            try:
                st = os.stat(os.path.join(RUNS_DIR, f))
            except OSError:
                continue  # vanished under us (the reclaim runs concurrently)
            base = run_base(f)
            g = groups.setdefault(base, {"name": base, "size": 0,
                                         "modified": 0.0, "parts": 0})
            g["size"] += st.st_size
            g["modified"] = max(g["modified"], st.st_mtime)
            g["parts"] += 1
    except FileNotFoundError:
        pass
    return sorted(groups.values(), key=lambda r: r["modified"], reverse=True)


# ==================================================
# WebSocket connection manager
# ==================================================

class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        try:
            self.active.remove(ws)
        except ValueError:
            pass  # already removed by a concurrent disconnect path

    async def broadcast(self, message: dict):
        for ws in list(self.active):
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(ws)


# ==================================================
# Server class
# ==================================================

class RestServer:
    def __init__(self, api_command_queue: queue.Queue, api_event_queue: queue.Queue,
                 wago_client=None, opc_worker=None, version=None, tec=None):
        self.command_queue = api_command_queue
        self.event_queue = api_event_queue
        self._wago_client = wago_client  # optional reference for live reconfiguration
        self._opc_worker = opc_worker    # switched on and off by the opc_enabled setting
        # Whether the OPC-UA bridge runs. Off unless this box's settings.json
        # says otherwise: an instrument without a PLC should not sit retrying a
        # connection to a coater that is not there. Kept with the connection
        # settings, outside DEFAULT_SETTINGS, so RESTORE DEFAULTS cannot cut the
        # link to a coater that does rely on it.
        self._opc_enabled: bool = False
        self._version = version  # domain.version.VersionInfo, served by GET /version
        # TEC temperature loop (workers/tec_worker.py), or None. It keeps its own
        # settings in data/tec.json, outside DEFAULT_SETTINGS: its gains are
        # tuned to this rig, so RESTORE DEFAULTS leaves them alone.
        self._tec = tec
        self.manager = ConnectionManager()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: uvicorn.Server | None = None
        self._broadcaster_started = False  # guards against starting two broadcasters
        self._settings_save_lock = threading.Lock()   # _save_settings, one at a time
        # The LOGS tab: every log line gets a number, so a page that is sent the
        # recent ones on connecting can drop those it is also sent live.
        self._log_seq = 0
        self._log_history = collections.deque(maxlen=LOG_HISTORY)
        self._lock_seen: dict = {}     # mode -> (locked, since): the lock status as it stands
        self._lock_logged: dict = {}   # mode -> locked: as the log last said it
        self._last_state: str = "IDLE"
        self._last_measuring: bool = False   # thickness being measured, logged or not
        self._last_opc_status: dict | None = None
        self._last_temperatures: dict | None = None  # latest TemperatureEvent, as sent
        # Calibration points and the settle detector that decides when to take
        # them. Fed by the broadcaster, which sees every reading go past, and
        # evaluated by it once a second; see domain/calibration_recorder.py.
        self._calibration = CalibrationRecorder()
        self._last_cal_tick = 0.0
        # When the time was last saved for the next boot (monotonic); see clock_sync.
        self._last_clock_save = time.monotonic()
        # Automatic calibration: TEC setpoints worked through one by one,
        # ticked right after the recorder; see domain/calibration_sequence.py.
        self._sequence = CalibrationSequence()
        # Installing a release the browser brings along; see domain/updater.py.
        self._updater = Updater(port=API_PORT)
        # Run log the worker is currently writing (None = not recording). Tracked
        # so the UI downloads the run it just took rather than whichever file in
        # data/runs/ happens to have the newest mtime.
        self._current_run: str | None = None
        # Whether that run is being written *right now*. _current_run keeps
        # naming the last run of the session (the download button wants it), so
        # it cannot on its own answer "is this file open" — which is what decides
        # whether a delete has to be refused.
        self._recording: bool = False
        self._run_log_error: str | None = None
        # Lock frequencies used by the GET LOCK command. These are NOT persisted:
        # the active crystal profile is the source of truth (applied on boot).
        # The values here are only a fallback until a crystal is applied.
        self._lock_freq_mass: float = 5983000.0
        self._lock_freq_temp: float = 6570000.0
        # Reference-clock correction of this Red Pitaya (domain/clock_correction.py):
        # ppm per °C of lagged Zynq die temperature, 0 = off, and the lag. Not in
        # DEFAULT_SETTINGS — measured per board, so a restore leaves it alone.
        self._clock_tempco: float = 0.0
        self._clock_lag_s: float = clk.DEFAULT_LAG_S
        # Weight of the reference arm in DELTA = IN1 - ref_gain * IN2: the
        # software null for this box's cable, set by AUTO-CONFIG or by hand. None
        # until it has been set once, and QCMInterface then runs it at unity,
        # the reference subtracted whole as before the register existed. Not
        # in DEFAULT_SETTINGS, like the clock correction.
        self._ref_gain: float | None = None
        # Film materials (domain/materials.py): the built-ins and this box's own.
        # The selected one sets mat_dens and z_ratio (see _resolve_material).
        self._materials = mat.MaterialLibrary()
        # Which crystal each deposit id is being logged into, and the ids a
        # calibration sequence started (not film; never logged). See _record_deposit.
        self._deposit_crystal: dict[str, str] = {}
        self._deposit_skip: set[str] = set()
        # Oscillator settings, output mode, lock-detect conditions, auto re-lock
        # and the per-run measurement parameters all start at DEFAULT_SETTINGS;
        # _load_settings then overrides whatever this box has saved. The
        # measurement parameters double as the values OPC-triggered starts use,
        # so OPC needs no settings of its own.
        self._apply_settings(DEFAULT_SETTINGS)
        # Target-thickness flag. The worker owns the comparison; these mirror it
        # so REST clients and the PLC can read the flag at any time rather than
        # having to catch the event.
        self._target_reached: bool = False
        self._target_reached_at: float | None = None
        self._target_thickness_at: float | None = None  # thickness when it tripped
        # Sweep the worker last recorded, for "download the sweep I just took".
        self._current_sweep: str | None = None
        # Coefficient cache — reflects the active crystal (no standalone CSV)
        self._coefficients: dict | None = None
        # Crystal profiles
        self._crystals = CrystalManager()
        self._active_crystal: str | None = None
        # Stats tracking (updated in event broadcaster)
        self._measurement_start_time: float | None = None
        self._session_thickness: float = 0.0
        # Persistent settings file
        self._settings_file = os.path.join(os.path.dirname(__file__), "..", "..", "data", "settings.json")
        # OPC parameters as read from the file. Only used when the bridge is
        # disabled (--no-opcua), where there is no client to read them back off.
        self._opc_settings: dict = {}
        self._load_settings()   # override the defaults with this box's saved values
        if self._opc_worker:
            self._opc_worker.set_enabled(self._opc_enabled)
        self._enqueue_settings("boot")  # push settings to the hardware on startup
        # Then lock up on the start frequencies the active crystal has just set,
        # exactly as GET LOCK does. Queued behind the settings, so the lock runs
        # with this box's saved loop settings and measurement mode: uncompensated
        # locks the mass mode alone, and a 0 Hz start frequency parks its
        # oscillator. Without it the NCOs sit at 0 Hz until someone presses GET
        # LOCK, reporting locks that are not there.
        mass, temp = self._lock_starts()
        self.command_queue.put(StartupPLLCommand(mass, temp))
        print(f"[Settings] DEBUG: Queued lock at mass {mass:.0f} Hz, temp {temp:.0f} Hz (boot)")
        self.app = self._build_app()
        


    # --------------------------------------------------
    # Persistent settings
    # --------------------------------------------------

    def _instrument_settings(self) -> dict:
        """How this instrument is configured, as plain data. Inner dicts are
        copied so a caller holding the result (the defaults, in particular) does
        not alias live state and quietly change with it."""
        return {
            "osc_settings":   {str(k): dict(v) for k, v in self._osc_settings.items()},
            "output_mode":    self._output_mode,
            "lock_phase_tolerance": self._lock_phase_tolerance,
            "lock_phase_std":       self._lock_phase_std,
            "auto_relock":    self._auto_relock,
            "temp_hold":      self._temp_hold,
            "measurement_mode": self._measurement_mode,
            "freq_tracking":  self._freq_tracking,
            "freq_track_interval": self._freq_track_interval,
            "lock_aim":       self._lock_aim,
            "lock_aim_temp":  self._lock_aim_temp,
            "clock_tempco":   self._clock_tempco,
            "clock_lag_s":    self._clock_lag_s,
            "ref_gain":       self._ref_gain,
            "prune_old_runs":   self._prune_old_runs,
            "trim_current_run": self._trim_current_run,
            "active_crystal": self._active_crystal,
            "ambient_temp":   self._ambient_temp,
            "t_start_source": self._t_start_source,
            "mat_dens":       self._mat_dens,
            "z_ratio":        self._z_ratio,
            "material":       self._material,
            "zmatch":         self._zmatch,
            "target_thickness": self._target_thickness,
            "rate_window":    self._rate_window,
            "sample_rate":    self._sample_rate,
            "publish_rate":   self._publish_rate,
            "log_rate":       self._log_rate,
        }

    def _apply_settings(self, d: dict):
        """Copy instrument settings out of a plain dict into live state. Shared by
        the boot load and by restore-defaults, so both honour exactly the same
        keys. Only the hardware push (_enqueue_settings) is left to the caller.

        "lock_amp_threshold" / "auto_amp_threshold" may still be present in an old
        settings.json from before lock detect went amplitude-free; unknown keys
        are ignored here and dropped on the next save."""
        if "osc_settings" in d:
            # Merged over the defaults rather than replacing them: a settings.json
            # written by an older build has no entry for a setting added since
            # (the AGC keys, most recently), and taking the file verbatim would
            # leave those oscillators with no value at all — the hardware push
            # would skip them and the settings panel would show blanks. Anything
            # the file does carry still wins.
            defaults = DEFAULT_SETTINGS["osc_settings"]
            self._osc_settings = {}
            for k, v in d["osc_settings"].items():
                merged = dict(defaults.get(str(k), {}))
                merged.update(v)
                self._osc_settings[int(k)] = merged
        if "output_mode" in d:
            self._output_mode = int(d["output_mode"])
        if "lock_phase_tolerance" in d:
            self._lock_phase_tolerance = float(d["lock_phase_tolerance"])
        if "lock_phase_std" in d:
            self._lock_phase_std = float(d["lock_phase_std"])
        if "auto_relock" in d:
            self._auto_relock = bool(d["auto_relock"])
        if "temp_hold" in d:
            self._temp_hold = bool(d["temp_hold"])
        if d.get("measurement_mode") in MEASUREMENT_MODES:
            self._measurement_mode = d["measurement_mode"]
        if "freq_tracking" in d:
            self._freq_tracking = bool(d["freq_tracking"])
        if "freq_track_interval" in d:
            self._freq_track_interval = max(1.0, float(d["freq_track_interval"]))
        if d.get("lock_aim") in LOCK_AIMS:
            self._lock_aim = d["lock_aim"]
        if "lock_aim_temp" in d:
            self._lock_aim_temp = _clamp(d["lock_aim_temp"], *LOCK_AIM_TEMP_RANGE)
        if "clock_tempco" in d:
            self._clock_tempco = _clamp(d["clock_tempco"], *clk.TEMPCO_RANGE)
        if "clock_lag_s" in d:
            self._clock_lag_s = _clamp(d["clock_lag_s"], *clk.LAG_RANGE)
        if d.get("ref_gain") is not None:
            self._ref_gain = float(d["ref_gain"])
        if "prune_old_runs" in d:
            self._prune_old_runs = bool(d["prune_old_runs"])
        if "trim_current_run" in d:
            self._trim_current_run = bool(d["trim_current_run"])
        if "active_crystal" in d:
            self._active_crystal = d["active_crystal"]
        if "ambient_temp" in d:
            self._ambient_temp = float(d["ambient_temp"])
        if d.get("t_start_source") in T_START_SOURCES:
            self._t_start_source = d["t_start_source"]
        if "mat_dens" in d:
            self._mat_dens = float(d["mat_dens"])
        if "z_ratio" in d:
            self._z_ratio = float(d["z_ratio"])
        if "material" in d:
            self._material = str(d["material"] or "")
        if d.get("zmatch") in mat.ZMATCH_MODES:
            self._zmatch = d["zmatch"]
        if "target_thickness" in d:
            self._target_thickness = float(d["target_thickness"])
        if "rate_window" in d:
            self._rate_window = _clamp(d["rate_window"], RATE_WINDOW_MIN, RATE_WINDOW_MAX)
        if "sample_rate" in d:
            self._sample_rate = _clamp(d["sample_rate"], acq.MIN_SAMPLE_RATE, acq.MAX_SAMPLE_RATE)
        if "publish_rate" in d:
            self._publish_rate = _clamp(d["publish_rate"], acq.MIN_PUBLISH_RATE, acq.MAX_PUBLISH_RATE)
        if "log_rate" in d:
            self._log_rate = _clamp(d["log_rate"], 0.0, acq.MAX_LOG_RATE)

    def _load_settings(self):
        try:
            with open(self._settings_file) as f:
                d = json.load(f)
        except FileNotFoundError:
            return  # first run — keep defaults
        except Exception as e:
            print(f"[Settings] Load failed: {e}")
            return

        self._apply_settings(d)
        if "material" not in d:
            # Saved before the material library: the film values stand as they
            # were set, rather than turning into the default material's.
            self._material = ""
            print(f"[Settings] No film material saved: keeping {self._mat_dens:g} kg/m3, "
                  f"z {self._z_ratio:g} as set; choose one under Settings -> Material")

        # Restore the OPC connection parameters. WagoClient is constructed — and
        # has usually already auto-connected using its compiled-in defaults —
        # before this runs, so assigning the attributes is not enough: the client
        # would keep talking to the default server while reporting the persisted
        # URL. set_connection drops the connection instead, and the OPC worker's
        # reconnect loop brings it straight back up with the saved settings.
        self._opc_settings = {k: d[k] for k in _OPC_SETTING_KEYS if k in d}
        self._opc_enabled = bool(d.get("opc_enabled", False))
        c = self._wago_client
        if c and "opc_url" in d:
            if d.get("opc_base_node"):
                c.set_base_node_path(d["opc_base_node"])
            url, user, pwd = d["opc_url"], d.get("opc_user", ""), d.get("opc_password", "")
            if (c.url, c.user, c.password) != (url, user, pwd):
                c.set_connection(url, user, pwd)
                print(f"[Settings] Applied persisted OPC connection {url}")

        stale = set(d) - _SETTING_KEYS
        if stale:
            print(f"[Settings] Dropping obsolete keys: {', '.join(sorted(stale))}")
            self._save_settings()

    @staticmethod
    def _write_json(path: str, data: dict, label: str) -> bool:
        """Write JSON through a temp file of its own, renamed into place
        (atomic_file): a full SD card (which this box has hit before) or a
        power cut mid-write must not leave a half-written file, which fails to
        parse on the next boot and silently resets the instrument to defaults."""
        try:
            atomic_file.write_json(path, data)
            return True
        except Exception as e:
            print(f"[{label}] Save failed: {e}")
            return False

    def _save_settings(self):
        # The GUI's APPLY sends its settings at once, each request on a thread
        # of its own, and each saves them all. One at a time, from taking the
        # values to the file being in place, or an older snapshot could land
        # after a newer one and undo a change on disk.
        with self._settings_save_lock:
            self._save_settings_now()

    def _save_settings_now(self):
        data = self._instrument_settings()
        # The live client owns these while the bridge is enabled. With --no-opcua
        # there is no client, so whatever was loaded from the file is written back
        # unchanged — otherwise one run without the bridge would erase the PLC
        # connection settings the moment any unrelated setting was saved.
        if self._wago_client:
            data["opc_enabled"]   = self._opc_enabled
            data["opc_url"]       = self._wago_client.url
            data["opc_user"]      = self._wago_client.user
            data["opc_password"]  = self._wago_client.password
            data["opc_base_node"] = self._wago_client.base_node_path
        else:
            data.update(self._opc_settings)
        self._write_json(self._settings_file, data, "Settings")

    # --------------------------------------------------
    # Defaults
    # --------------------------------------------------

    def _restore_defaults(self) -> dict:
        """Put DEFAULT_SETTINGS back into force — state, hardware and settings
        file. Takes effect immediately, exactly as if each value had been set by
        hand; the material parameters, as always, apply to the next run.

        The active crystal is left alone: it is what this box has fitted, and a
        restore that dropped it would take the calibration with it."""
        self._apply_settings(DEFAULT_SETTINGS)
        self._enqueue_settings("restore defaults")
        self._save_settings()
        return dict(DEFAULT_SETTINGS)

    # --------------------------------------------------
    # Control parameters (consumed by the OPC bridge for triggered actions)
    # --------------------------------------------------

    def get_control_params(self) -> dict:
        """Current REST-owned parameters used when OPC triggers an action."""
        return {
            "ambient_temp":   self._ambient_temp,
            "t_start_source": self._t_start_source,
            "mat_dens":       self._mat_dens,
            "z_ratio":        self._z_ratio,
            "material":       self._material,
            # Aimed here, like GET LOCK, so a PLC lock lands on the same mode.
            # Quietly: the PLC's start reads these too, and locks nothing.
            **dict(zip(("lock_freq_mass", "lock_freq_temp"), self._lock_starts(announce=False))),
        }

    def _reference_defaults(self) -> dict:
        """The stored measurement parameters a reference is taken with."""
        return {"ambient_temp": self._ambient_temp, "mat_dens": self._mat_dens,
                "z_ratio": self._z_ratio, "t_start_source": self._t_start_source,
                "material": self._material}

    # --------------------------------------------------
    # Film material
    # --------------------------------------------------

    def _crystal_quartz(self, profile: CrystalProfile | None = None) -> dict:
        """The quartz impedance of a crystal (the active one by default), from
        its profile's Sauerbrey constant: Z_q = 2 |mass_sensitivity| f^2, at the
        virgin frequency (the lock frequency, or 6 MHz, when that is 0). scale
        is Z_q over AT-cut quartz's, what a table Z-ratio is multiplied by; None
        when the profile gives nothing plausible, and the table value is then
        used as it stands."""
        if profile is None:
            profile = self._crystals.load(self._active_crystal) if self._active_crystal else None
        if profile is None:
            profile = CrystalProfile(name="")
        f_ref = next((f for f in (profile.freq_virgin, profile.freq_mass) if f and f > 0), 6.0e6)
        scale = mat.quartz_scale(profile.mass_sensitivity, f_ref)
        if scale is not None and not 0.5 <= scale <= 2.0:
            scale = None   # a mass sensitivity no quartz cut has
        return {"crystal": profile.name or None, "scale": scale,
                "zq": scale * mat.ZQ_AT if scale else None, "zq_at": mat.ZQ_AT,
                "mass_sensitivity": profile.mass_sensitivity, "f_ref": f_ref}

    def _resolve_material(self):
        """Set mat_dens and z_ratio from the selected material, Z-match mode and
        active crystal. With no material (film values set by hand) they stand."""
        if not self._material:
            return
        m = self._materials.get(self._material)
        if m is None:
            print(f"[Material] '{self._material}' is not in the library; keeping "
                  f"{self._mat_dens:g} kg/m3, z {self._z_ratio:g} as film values set by hand")
            self._material = ""
            return
        self._material = m.name   # the library's spelling
        self._mat_dens = m.density
        self._z_ratio = mat.effective_z(m.z_ratio, self._crystal_quartz()["scale"], self._zmatch)

    def _push_reference_params(self):
        """Re-derive the film values and send them for the next reference.
        The reference in force keeps the values it was taken with: ZERO."""
        self._resolve_material()
        self.command_queue.put(SetReferenceParamsCommand(**self._reference_defaults()))

    def _material_state(self) -> dict:
        quartz = self._crystal_quartz()
        selected = self._materials.get(self._material)
        return {
            "materials": self._materials.as_dicts(),
            "selected": self._material,
            "zmatch": self._zmatch,
            "zmatch_modes": list(mat.ZMATCH_MODES),
            "z_table": selected.z_ratio if selected else None,
            "in_force": {"mat_dens": self._mat_dens, "z_ratio": self._z_ratio},
            "quartz": quartz,
            "limits": {"density": list(mat.DENSITY_RANGE), "z_ratio": list(mat.Z_RANGE),
                       "name_max": mat.NAME_MAX},
        }

    def _set_film(self, material: str | None, mat_dens: float | None = None,
                  z_ratio: float | None = None, zmatch: str | None = None):
        """Change the film parameters (None leaves each as it is). A material
        sets density and z; mat_dens or z_ratio given as well, and different from
        what the material gives, make them film values set by hand. Raises
        HTTPException for an unknown material or mode."""
        if zmatch is not None:
            if zmatch not in mat.ZMATCH_MODES:
                raise HTTPException(400, f"zmatch must be one of {', '.join(mat.ZMATCH_MODES)}")
            self._zmatch = zmatch
        if material is not None:
            if material and self._materials.get(material) is None:
                raise HTTPException(400, f"no material called '{material}' in the library")
            self._material = material
        self._resolve_material()
        manual = {}
        if mat_dens is not None and not math.isclose(mat_dens, self._mat_dens, rel_tol=1e-9):
            manual["mat_dens"] = mat_dens
        if z_ratio is not None and not math.isclose(z_ratio, self._z_ratio, rel_tol=1e-9):
            manual["z_ratio"] = z_ratio
        if manual:
            self._material = ""
            self._mat_dens = manual.get("mat_dens", self._mat_dens)
            self._z_ratio = manual.get("z_ratio", self._z_ratio)

    # --------------------------------------------------
    # Material log (deposits on each crystal)
    # --------------------------------------------------

    @staticmethod
    def _iso(ts) -> str | None:
        try:
            return datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")
        except (TypeError, ValueError, OverflowError, OSError):
            return None

    def _record_deposit(self, msg: dict):
        """Write a DepositEvent into a crystal's material log: the crystal that
        was active when the deposit was first reported, so a profile switched
        mid-run does not split it. A deposit first reported while a calibration
        sequence runs is temperature steps, not film, and is never logged."""
        dep_id = msg.get("id")
        if not dep_id or dep_id in self._deposit_skip:
            return
        crystal = self._deposit_crystal.get(dep_id)
        if crystal is None:
            if self._sequence.state == "running":
                self._deposit_skip.add(dep_id)
                print(f"[Material log] Not logging the calibration sequence's reference {dep_id}")
                return
            crystal = self._active_crystal
            if not crystal:
                return
            self._deposit_crystal[dep_id] = crystal
        entry = {
            "id": dep_id, "source": "run", "material": msg.get("material") or "",
            "density": msg.get("mat_dens"), "z_ratio": msg.get("z_ratio"),
            "start": self._iso(msg.get("start")), "end": self._iso(msg.get("end")),
            "thickness_nm": msg.get("thickness_nm"),
            "areal_mass_ng_cm2": areal_mass_ng_cm2(msg.get("thickness_nm"), msg.get("mat_dens")),
            "f_start": msg.get("f_start"), "f_end": msg.get("f_end"),
            "compensated": bool(msg.get("compensated")), "open": bool(msg.get("open")),
            "runs": [run_base(self._current_run)] if self._recording and self._current_run else [],
            "note": "",
        }
        try:
            if self._crystals.record_deposit(crystal, entry) is None:
                print(f"[Material log] Crystal '{crystal}' is gone; deposit {dep_id} not logged")
        except Exception as e:
            print(f"[Material log] Could not write deposit {dep_id} to '{crystal}': {e}")
        if not msg.get("open"):
            self._deposit_crystal.pop(dep_id, None)

    def _set_target_thickness(self, value: float):
        """Push a new target to the worker (which owns the comparison) and cache
        it here for GET /settings. Negative values mean "no target", same as 0."""
        self._target_thickness = max(0.0, float(value))
        self.command_queue.put(SetTargetThicknessCommand(self._target_thickness))

    def _set_t_start_source(self, source: str | None):
        """Where the next run's T start comes from; None leaves it as it is."""
        if source is None:
            return
        if source not in T_START_SOURCES:
            raise HTTPException(400, f"t_start_source must be one of {', '.join(T_START_SOURCES)}")
        self._t_start_source = source

    def _apply_crystal(self, profile: CrystalProfile):
        """Push a crystal's settings into server state and the command queue.
        The active crystal is the source of truth for lock frequencies and
        calibration coefficients."""
        self._lock_freq_mass = profile.freq_mass
        self._lock_freq_temp = profile.freq_temp
        self._coefficients = {
            "fM_0": profile.fM_0, "fM_1": profile.fM_1,
            "fM_2": profile.fM_2, "fM_3": profile.fM_3,
            "fT_0": profile.fT_0, "fT_1": profile.fT_1,
            "fT_2": profile.fT_2, "fT_3": profile.fT_3,
        }
        self.command_queue.put(SetCoefficientsCommand(
            profile.fM_0, profile.fM_1, profile.fM_2, profile.fM_3,
            profile.fT_0, profile.fT_1, profile.fT_2, profile.fT_3,
        ))
        self.command_queue.put(SetSensorParamsCommand(profile.mass_sensitivity, profile.sens_area, profile.freq_virgin, profile.tooling_ratio))

    def _aim(self) -> dict:
        """How the temperature-mode lock is aimed right now: the mode, the aim
        temperature, the ratio from the active calibration (None when it has
        none usable) and the start frequency that gives with the mass start."""
        ratio = aim_ratio(self._coefficients or {}, self._lock_aim_temp)
        temp = None
        if ratio is not None and not is_parked(self._lock_freq_mass):
            temp = round(ratio * self._lock_freq_mass, 1)
        return {"mode": self._lock_aim, "temperature": self._lock_aim_temp,
                "ratio": ratio, "temp": temp}

    def _lock_starts(self, announce: bool = True) -> tuple[float, float]:
        """The start frequencies a lock is released at (GET LOCK, the boot lock,
        the PLC's lock, the capacitor adjustment).

        With the "ratio" aim the temperature mode starts at the mass mode's start
        frequency times the calibration's fT/fM at the aim temperature, which is
        then also what the start frequency reads. A temperature start of 0 Hz
        still parks that mode, and without a usable calibration the start stays
        as it is. The automatic re-lock does not come through here: it reuses
        the frequencies the lock was last good at, which is where the modes are
        in the middle of a run, whatever the crystal's temperature."""
        mass, temp = self._lock_freq_mass, self._lock_freq_temp
        if self._lock_aim != "ratio" or is_parked(temp):
            return mass, temp
        aimed = self._aim()["temp"]
        if aimed is None:
            if announce:
                print("[Lock] No temperature-mode aim from the active calibration; "
                      f"starting it at {temp:.0f} Hz as set")
            return mass, temp
        if announce and abs(aimed - temp) >= 1.0:
            print(f"[Lock] Temperature mode aimed at {aimed:.0f} Hz: the calibration's fT/fM "
                  f"at {self._lock_aim_temp:g} °C times the mass start {mass:.0f} Hz "
                  f"(was {temp:.0f} Hz)")
        self._lock_freq_temp = aimed
        return mass, aimed

    def _autoset_ratio(self) -> float:
        """The fT/fM an AUTO-CONFIG centres its temperature-mode search on: the
        active crystal's start frequencies, else its calibration at the aim
        temperature, else an SC-cut's."""
        mass, temp = self._lock_freq_mass, self._lock_freq_temp
        if not (is_parked(mass) or is_parked(temp)):
            return temp / mass
        ratio = aim_ratio(self._coefficients or {}, self._lock_aim_temp)
        return ratio if ratio else AUTOSET_RATIO

    def _autoset_result(self, msg: dict):
        """A successful AUTO-CONFIG or NULL REFERENCE. ref_gain is kept as this
        box's null either way; AUTO-CONFIG's frequencies also become the start
        frequencies and are saved into the active crystal (a NULL REFERENCE
        works on the start frequencies it was given and changes none)."""
        if msg.get("ref_gain") is not None:
            self._ref_gain = float(msg["ref_gain"])
            self._save_settings()
        if msg.get("kind", "autoset") != "autoset":
            return
        self._lock_freq_mass = msg["freq_mass"]
        self._lock_freq_temp = msg["freq_temp"]
        if self._active_crystal:
            with self._crystals.lock:
                profile = self._crystals.load(self._active_crystal)
                if profile:
                    profile.freq_mass, profile.freq_temp = msg["freq_mass"], msg["freq_temp"]
                    self._crystals.save(profile)
            if profile:
                print(f"[AutoConfig] Saved fM {msg['freq_mass']:.1f} Hz, fT {msg['freq_temp']:.1f} Hz "
                      f"into crystal '{self._active_crystal}'")

    def _clock_corrected(self, points: list[dict]) -> list[dict]:
        """Calibration points with clock-corrected copies of their frequencies
        (fM_corr, fT_corr, clock_ppm), from each point's board temperature and the
        coefficient set now — what the CALIBRATE tab fits, so a profile describes
        the crystal and not this board's clock. A point without a board
        temperature (taken before it was recorded) is used as measured."""
        clock = clk.ClockCorrection(self._clock_tempco, self._clock_lag_s)
        out = []
        for p in points:
            p = dict(p)
            ppm = clock.ppm_at(p.get("board_c"))
            scale = 1.0 + ppm * 1e-6
            p["clock_ppm"] = ppm
            p["fM_corr"] = p["fM"] / scale
            p["fT_corr"] = p["fT"] / scale
            out.append(p)
        return out

    def _calibration_contents(self) -> dict:
        contents = self._calibration.contents()
        contents["points"] = self._clock_corrected(contents["points"])
        contents["clock"] = {"tempco_ppm": self._clock_tempco, "lag_s": self._clock_lag_s,
                             "ref_c": clk.REF_C}
        return contents

    def _enqueue_settings(self, reason: str = "boot"):
        """Push the current settings to the hardware so stored values take effect
        without a manual 'apply' click. At startup these commands buffer on the
        queue until the worker thread starts and drains them.

        Coefficients and lock frequencies come from the active crystal profile
        (the only persisted crystal state is which one is active), so the active
        crystal is applied here too.
        """
        for osc, s in self._osc_settings.items():
            if "int_gain" in s:
                self.command_queue.put(SetIntegratorGainCommand(osc, s["int_gain"]))
            if "lpf_freq" in s:
                self.command_queue.put(SetLPFFreqCommand(osc, s["lpf_freq"]))
            if "inverted" in s:
                self.command_queue.put(SetInvertedCommand(osc, bool(s["inverted"])))
            # One command, because the three AGC values only mean anything
            # together: a mode with no manual gain to fall back on, or a target
            # with no mode, would be half a configuration.
            if {"agc_enabled", "manual_gain", "target_amp"} <= s.keys():
                # A gain saved by a build whose register was Fixed 32.24 can be
                # anything up to 128; 32.32 stops at 0.5. Clamp the stored value,
                # not just the word written to hardware, so /settings and the UI
                # report the drive actually in force rather than one the next POST
                # would be rejected for.
                gain = min(max(float(s["manual_gain"]), 0.0), OUTPUT_GAIN_MAX)
                if gain != s["manual_gain"]:
                    print(f"[Settings] osc {osc} manual_gain {s['manual_gain']} is out of "
                          f"range for the 32.32 gain register — clamped to {gain:g} ({reason})")
                    s["manual_gain"] = gain
                self.command_queue.put(SetAGCCommand(
                    osc, bool(s["agc_enabled"]), gain, float(s["target_amp"])))

        try:
            self.command_queue.put(SetOutputModeCommand(OutputMode(self._output_mode)))
        except ValueError:
            print(f"[Settings] Skipping invalid output_mode={self._output_mode} ({reason})")

        self.command_queue.put(SetLockDetectCommand(self._lock_phase_tolerance, self._lock_phase_std))
        self.command_queue.put(SetAutoRelockCommand(self._auto_relock))
        self.command_queue.put(SetTempHoldCommand(self._temp_hold))
        self.command_queue.put(SetMeasurementModeCommand(self._measurement_mode == "compensated"))
        self.command_queue.put(SetFreqTrackingCommand(self._freq_tracking, self._freq_track_interval))
        self.command_queue.put(SetClockCorrectionCommand(self._clock_tempco, self._clock_lag_s))
        if self._ref_gain is not None:
            self.command_queue.put(SetRefGainCommand(self._ref_gain))
        self.command_queue.put(SetStorageReclaimCommand(self._prune_old_runs, self._trim_current_run))
        self.command_queue.put(SetTargetThicknessCommand(self._target_thickness))
        self.command_queue.put(SetRateWindowCommand(self._rate_window))
        self.command_queue.put(SetAcquisitionCommand(self._sample_rate, self._publish_rate, self._log_rate))
        self._push_reference_params()   # film values from the material, for the active crystal

        # Apply the active crystal's coefficients + lock frequencies, if any.
        if self._active_crystal:
            profile = self._crystals.load(self._active_crystal)
            if profile:
                self._apply_crystal(profile)
                print(f"[Settings] Applied active crystal '{self._active_crystal}' ({reason})")
            else:
                print(f"[Settings] Active crystal '{self._active_crystal}' not found; skipping")

        print(f"[Settings] DEBUG: Queued settings to apply ({reason})")

    # --------------------------------------------------
    # System control
    # --------------------------------------------------

    @staticmethod
    def _do_reboot():
        """Reboot the box, off the request thread so the HTTP response is
        delivered first — otherwise the UI sees a dropped connection instead of
        an acknowledgement and cannot tell a reboot from a crash."""
        time.sleep(0.5)
        # systemctl is the clean path (it stops the units first); the plain
        # reboot binary is the fallback when systemd is not the init. Each is
        # run to completion so a non-zero exit falls through to the next one —
        # Popen alone would "succeed" for a command that then refuses. Requires
        # root, which the service already runs as.
        for cmd in (["systemctl", "reboot"], ["/sbin/reboot"], ["reboot"]):
            if shutil.which(cmd[0]) is None and not os.path.exists(cmd[0]):
                continue
            try:
                # A reboot request returns promptly and the machine goes down
                # afterwards, so a short timeout is a hang, not normal operation.
                result = subprocess.run(cmd, timeout=30, capture_output=True, text=True)
                if result.returncode == 0:
                    return
                print(f"[API] {' '.join(cmd)} exited {result.returncode}: {result.stderr.strip()}")
            except Exception as e:
                print(f"[API] {' '.join(cmd)} failed: {e}")
        print("[API] Reboot failed — no working reboot command (are we running as root?)")

    # --------------------------------------------------
    # Lifecycle
    # --------------------------------------------------

    def start(self):
        self._setup_log_capture()
        self._thread = threading.Thread(target=self._run, daemon=True, name="api-server")
        self._thread.start()

    def _setup_log_capture(self):
        """Forward print() and Python logging (including stderr) to WebSocket clients."""
        sys.stdout = _StdoutForwarder(sys.stdout, self.event_queue)
        # Capture stderr so thread crashes / tracebacks appear in the GUI log tab
        sys.stderr = _StderrForwarder(sys.stderr, self.event_queue)

        handler = _LoggingForwarder(self.event_queue)
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("%(name)s — %(message)s"))
        logging.getLogger().addHandler(handler)

    def stop(self):
        # Ask uvicorn to shut down gracefully so serve() returns and
        # run_until_complete() finishes cleanly. Stopping the loop directly
        # made run_until_complete raise "Event loop stopped before Future
        # completed" and crashed the api-server thread on shutdown.
        if self._server is not None:
            self._server.should_exit = True
        self._save_clock()

    def _save_clock(self):
        """Save the time for the next boot (domain/system_clock.py)."""
        try:
            system_clock.save_for_boot()
        except OSError as e:
            print(f"[CLOCK] Could not save the time for the next boot: {e}")

    def _clock_step_blocker(self) -> str | None:
        """Why the clock may not be stepped now, or None. These time themselves
        in wall time and run outside the measurement worker, which refuses for
        its own (a run log, a lock attempt, a sweep)."""
        if self._tec is not None and self._tec.mode in ("pid", "autotune"):
            return "the TEC loop is on"
        if self._sequence.state == "running":
            return "a calibration sequence is running"
        return None

    def _update_blocker(self) -> str | None:
        """Why an update may not be received or installed now, or None. An
        install restarts the service, and taking in a bundle keeps the CPU busy
        for tens of seconds, which warms the board and shifts its clock (reads
        as thickness): neither belongs in the middle of anything."""
        if self._last_state == "RUNNING":
            return "a run is being logged; stop it first"
        if self._last_state != "IDLE":
            return f"the instrument is busy ({self._last_state.lower().replace('_', ' ')})"
        if self._sequence.state == "running":
            return "a calibration sequence is running"
        if self._tec is not None and self._tec.mode == "autotune":
            return "the TEC autotune is running"
        return None

    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        # Background task: drain the event queue and broadcast to WS clients
        self._loop.create_task(self._event_broadcaster())

        config = uvicorn.Config(
            app=self.app,
            host="0.0.0.0",
            port=API_PORT,          # for the log line; the sockets below are what listen
            loop="asyncio",
            ws="websockets", # explicitly tell uvicorn which WS library to use
            # Keepalive: ping every 20 s (keeps NAT/firewall mappings alive and
            # detects dead peers) but tolerate up to 120 s without a pong before
            # dropping, so a brief event-loop stall or network blip doesn't kill
            # an otherwise-healthy connection. Default ws_ping_timeout is only 20 s.
            ws_ping_interval=20.0,
            ws_ping_timeout=120.0,
            log_level="info",
        )
        self._server = uvicorn.Server(config)
        # Bound here rather than by uvicorn so that one server answers on both
        # ports. config.host, not a literal: the PC test harness patches it.
        self._loop.run_until_complete(self._server.serve(sockets=listen_sockets(config.host, config.port)))

    # --------------------------------------------------
    # Event broadcaster (event_queue → WebSocket clients)
    # --------------------------------------------------

    async def _event_broadcaster(self):
        # This is scheduled from both _run() and the FastAPI lifespan; guard so
        # only one instance ever runs. Two broadcasters would race on the same
        # queue (each get_nowait() steals events from the other).
        if self._broadcaster_started:
            return
        self._broadcaster_started = True
        while True:
            now = time.time()
            if now - self._last_cal_tick >= 1.0:
                self._last_cal_tick = now
                self._calibration_tick()
            mono = time.monotonic()
            if mono - self._last_clock_save >= system_clock.SAVE_INTERVAL_S:
                self._last_clock_save = mono
                asyncio.get_running_loop().run_in_executor(None, self._save_clock)
            try:
                event = self.event_queue.get_nowait()
                msg = self._serialise_event(event)
                if msg.get("type") == "LogEvent":
                    self._log_seq += 1
                    msg["seq"] = self._log_seq
                    self._log_history.append(msg)
                if msg.get("type") in ("TelemetryEvent", "MeasurementEvent"):
                    msg["crystal_temp"] = self._crystal_temp(msg)
                    if self._tec:
                        self._tec.feed_crystal(msg.get("timestamp"), msg["crystal_temp"])
                self._calibration_feed(msg)

                if msg.get("type") == "StateEvent":
                    new_state = msg.get("state", "IDLE")
                    if new_state != self._last_state:
                        self._log_line("DEBUG", "SYSTEM", f"State {self._last_state} → {new_state}")
                        if self._last_state == "LOCKING":   # the attempt has said how it went
                            self._lock_logged.clear()
                            self._lock_seen.clear()
                    self._last_state = new_state
                    self._last_measuring = bool(msg.get("measuring"))
                    # A run spans its re-locks, which go RUNNING -> LOCKING ->
                    # RUNNING. Keyed on the bare RUNNING edges, every re-lock used
                    # to close the run's stats and open new ones — adding the
                    # thickness so far to the crystal's total twice, and marking
                    # the run as no longer recording, so it could be deleted.
                    in_run = self._measurement_start_time is not None
                    # Start tracking when measurement begins
                    if new_state == "RUNNING" and not in_run:
                        self._measurement_start_time = time.time()
                        self._session_thickness = 0.0
                    # Flush stats when measurement ends
                    elif in_run and new_state not in ("RUNNING", "LOCKING"):
                        self._recording = False  # the worker closes the log when a run ends
                        self._log_line("INFO", "RUN", (
                            f"Logging stopped after {fmt_duration(time.time() - self._measurement_start_time)}, "
                            f"{fmt_thickness(self._session_thickness)} deposited"
                            + (f" ({run_base(self._current_run).replace('.csv', '')})" if self._current_run else "")))
                        if self._measurement_start_time is not None and self._active_crystal:
                            elapsed_h = (time.time() - self._measurement_start_time) / 3600
                            with self._crystals.lock:
                                profile = self._crystals.load(self._active_crystal)
                                if profile:
                                    profile.hours_active    += elapsed_h
                                    profile.total_deposited += self._session_thickness
                                    self._crystals.save(profile)
                        self._measurement_start_time = None

                elif msg.get("type") == "MeasurementEvent":
                    thickness = msg.get("calculated_thickness")
                    if thickness is not None:
                        self._session_thickness = max(self._session_thickness, float(thickness or 0))

                elif msg.get("type") == "DepositEvent":
                    self._record_deposit(msg)

                elif msg.get("type") == "TargetReachedEvent":
                    self._target_reached = bool(msg.get("reached"))
                    self._target_reached_at = time.time() if self._target_reached else None
                    self._target_thickness_at = msg.get("thickness") if self._target_reached else None

                elif msg.get("type") == "StartFreqAutoUpdatedEvent":
                    # Whether it came from the periodic tracking or the end of a
                    # run, this is now the best guess at where the resonances are.
                    # GET LOCK and the OPC-triggered lock both read these, so
                    # they get the tracked values rather than the ones the crystal
                    # profile was written with. The profile on disk is untouched.
                    self._lock_freq_mass = msg.get("freq_mass", self._lock_freq_mass)
                    self._lock_freq_temp = msg.get("freq_temp", self._lock_freq_temp)

                elif msg.get("type") == "AutoSetResultEvent" and msg.get("ok"):
                    self._autoset_result(msg)

                elif msg.get("type") == "LockStatusEvent":
                    self._log_lock_changes(msg)

                elif msg.get("type") == "SweepCompleteEvent":
                    self._log_line("INFO", "SWEEP", "Sweep finished" + (
                        f": {msg.get('name')}" if msg.get("name") else " (not recorded)"))
                    # None when the sweep could not be recorded — keep it None so
                    # the UI greys the download rather than offering a stale file.
                    self._current_sweep = msg.get("name")

                elif msg.get("type") == "RunLogStartedEvent":
                    # Also fires when a long run rolls over into its next part;
                    # the name is then that part, and run_base() maps it back to
                    # the run it belongs to.
                    self._current_run = msg.get("name")
                    self._recording = True
                    self._run_log_error = None

                elif msg.get("type") == "RunLogFailedEvent":
                    self._current_run = None
                    self._recording = False
                    self._run_log_error = msg.get("reason")

                elif msg.get("type") == "OpcStatusEvent":
                    self._last_opc_status = msg

                elif msg.get("type") == "TemperatureEvent":
                    self._last_temperatures = msg

                await self.manager.broadcast(msg)
            except queue.Empty:
                await asyncio.sleep(0.01)

    def _log_line(self, level: str, source: str, message: str, timestamp: float | None = None):
        """A line of the server's own, to the journal and the LOGS tab, at the
        time the thing happened (a lock change is told once it has held)."""
        text = f"[{source}] {'' if level == 'INFO' else level + ': '}{message}"
        out = getattr(sys.stdout, "_original", sys.stdout)
        try:
            out.write(text + "\n")
            out.flush()
        except Exception:
            pass
        self.event_queue.put_nowait(LogEvent(level=level, message=message,
                                             timestamp=timestamp or time.time(), source=source))

    def _log_lock_changes(self, msg: dict):
        """A LOCK line when a mode loses its lock, or finds it again without a
        lock attempt, once the new state has held for LOCK_LOG_HOLD: a flicker
        is not news. A lock attempt reports its own outcome (Locked: ..., or
        the lock-failed line), so the state after one is taken in silently,
        and so is a parked mode (0 Hz). A loss during a sweep or AUTO-CONFIG is
        theirs. The temp mode's loss with the temperature held is logged by the
        worker, with the temperature it holds."""
        now = time.time()
        for mode, key, parked in (("Mass", "lock_mass", "parked_mass"),
                                  ("Temperature", "lock_temp", "parked_temp")):
            if msg.get(parked):
                self._lock_seen.pop(mode, None)
                continue
            locked = bool(msg.get(key))
            seen = self._lock_seen.get(mode)
            if seen is None or seen[0] != locked:
                self._lock_seen[mode] = (locked, now)
                continue
            if now - seen[1] < LOCK_LOG_HOLD or self._lock_logged.get(mode) == locked:
                continue
            told = mode in self._lock_logged
            self._lock_logged[mode] = locked
            if locked:
                if told:
                    self._log_line("INFO", "LOCK", f"{mode} mode locked again", seen[1])
            elif told and self._last_state in ("IDLE", "RUNNING") and (mode == "Mass" or not self._temp_hold):
                self._log_line("WARNING", "LOCK", f"{mode} mode lost its lock", seen[1])

    def _crystal_temp(self, msg: dict):
        """The crystal's absolute temperature (degC) from this sample's two
        modes with the active crystal's calibration, the reading T start from
        the crystal would take now. None unless both modes are locked. See
        absolute_temperature."""
        if not (msg.get("lock_mass") and msg.get("lock_temp") and self._coefficients):
            return None
        try:
            return absolute_temperature(self._coefficients, msg.get("freq_mass_mode"), msg.get("freq_temp_mode"))
        except Exception:
            return None

    # ---- Calibration points: driven from the broadcaster ----
    # A failure in here is printed and dropped: it must never take the
    # broadcaster, and with it every live reading in the GUI, down.

    def _calibration_feed(self, msg: dict):
        """Pass the readings the settle detector needs on to it."""
        try:
            kind = msg.get("type")
            if kind in ("MeasurementEvent", "TelemetryEvent") and msg.get("timestamp"):
                self._calibration.add_frequencies(
                    msg["timestamp"], msg.get("freq_mass_mode"), msg.get("freq_temp_mode"),
                    bool(msg.get("lock_mass")) and bool(msg.get("lock_temp")),
                    board_c=msg.get("board_c"))
            elif kind == "TemperatureEvent" and msg.get("timestamp"):
                self._calibration.add_temperatures(
                    msg["timestamp"], bool(msg.get("available")), msg.get("sensors") or [])
        except Exception as e:
            print(f"[CAL] Reading not taken in: {e}")

    def _calibration_tick(self):
        """Evaluate the settle detector and queue its status, and the point it
        took if it took one, for the clients."""
        try:
            status, added = self._calibration.tick(run=self._recording_run())
            running = self._sequence.state == "running"
            try:
                self._sequence.tick(time.time(), status, added, self._tec, self._calibration,
                                    self._sequence_capture)
            except Exception as e:
                print(f"[SEQ] Step check failed: {e}")
            status["sequence"] = self._sequence.status()
            self.event_queue.put(CalibrationStatusEvent(status=status))
            if added or (running and self._sequence.state != "running"):
                # A sequence that ended may have put AUTO back: send the settings too.
                self._queue_calibration_points(added)
        except Exception as e:
            print(f"[CAL] Settle check failed: {e}")

    def _sequence_capture(self) -> dict:
        """A point now, for a sequence step that timed out with on_timeout = take."""
        point = self._calibration.capture(None, run=self._recording_run())
        self._queue_calibration_points(point)
        return point

    def _queue_calibration_points(self, added: dict | None = None):
        contents = self._calibration_contents()
        self.event_queue.put(CalibrationPointsEvent(
            points=contents["points"], settings=contents["settings"], added=added,
            clock=contents["clock"]))

    def _recording_run(self) -> str | None:
        """The run being recorded right now, by its base name, or None."""
        return run_base(self._current_run) if self._recording and self._current_run else None

    @staticmethod
    def _serialise_event(event) -> dict:
        """Convert an event object to a JSON-serialisable dict, flattening nested dataclasses."""
        result = {"type": type(event).__name__}
        for k, v in vars(event).items():
            if hasattr(v, "__dataclass_fields__"):
                result.update(vars(v))
            else:
                result[k] = v
        return result

    # --------------------------------------------------
    # FastAPI app
    # --------------------------------------------------

    def _build_app(self) -> FastAPI:

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            asyncio.get_event_loop().create_task(self._event_broadcaster())
            yield

        app_version = self._version.software.name() if self._version else "unknown"
        app = FastAPI(title="QCM API", version=app_version, lifespan=lifespan)
        
        # ---- WebSocket ----

        @app.websocket("/ws")
        async def websocket_endpoint(ws: WebSocket):
            await self.manager.connect(ws)
            opened = time.time()
            client = f"{ws.client.host}:{ws.client.port}" if ws.client else "?"
            await ws.send_json({"type": "StateEvent", "state": self._last_state,
                                "measuring": self._last_measuring})
            if self._last_opc_status:
                await ws.send_json(self._last_opc_status)
            if self._last_temperatures:
                await ws.send_json(self._last_temperatures)
            await ws.send_json({"type": "CalibrationPointsEvent", **self._calibration_contents(),
                                "added": None})
            await ws.send_json({"type": "CalibrationStatusEvent", "status": self._calibration.status()})
            await ws.send_json({"type": "LogHistoryEvent", "lines": list(self._log_history)})
            try:
                while True:
                    await ws.receive_text()   # keep connection alive; we only push, not receive
            except WebSocketDisconnect as e:
                # Diagnostics for frequent drops: 1000=clean, 1001=going away,
                # 1006=abnormal (no close frame), 1011=server error.
                print(f"[WS] DEBUG: {client} disconnected code={e.code} up={time.time()-opened:.1f}s")
                self.manager.disconnect(ws)
            except Exception as e:
                print(f"[WS] DEBUG: {client} closed on {type(e).__name__}: {e} up={time.time()-opened:.1f}s")
                self.manager.disconnect(ws)

        # ---- Measurement control ----

        def _reference_params(ambient_temp, mat_dens, z_ratio, t_start_source, material=None,
                              zmatch=None) -> dict:
            """The parameters a reference is taken with: those given, the stored
            ones otherwise. Given ones are remembered (OPC-triggered starts and
            automatic references reuse them) and persisted. A material sets the
            density and z; mat_dens or z_ratio that differ from it make them
            film values set by hand (see _set_film)."""
            self._set_t_start_source(t_start_source)
            if ambient_temp is not None:
                self._ambient_temp = ambient_temp
            self._set_film(material, mat_dens, z_ratio, zmatch)
            self._save_settings()
            self.command_queue.put(SetReferenceParamsCommand(**self._reference_defaults()))
            return self._reference_defaults()

        @app.post("/measurement/start")
        def start_measurement(ambient_temp: float | None = None, mat_dens: float | None = None,
                              z_ratio: float | None = None, t_start_source: str | None = None,
                              zero: bool = False, material: str | None = None,
                              zmatch: str | None = None):
            """Start logging. The sensor measures whenever the mass mode is
            locked; this opens the run log. zero=true zeroes the thickness first
            (what the PLC's start does), with the parameters given or stored.
            `material` is a library name (GET /materials), `zmatch` "table" or
            "off"."""
            params = _reference_params(ambient_temp, mat_dens, z_ratio, t_start_source, material, zmatch)
            self.command_queue.put(StartMeasurementCommand(**params, zero=zero))
            return {"status": "ok"}

        @app.post("/measurement/zero")
        def zero_measurement(ambient_temp: float | None = None, mat_dens: float | None = None,
                             z_ratio: float | None = None, t_start_source: str | None = None,
                             material: str | None = None, zmatch: str | None = None):
            """Zero the thickness: take a new reference here, with these (or the
            stored) film parameters. Needs the mass mode locked; compensated if
            the temp mode is locked too. The temperature carries on as measured;
            T start comes from the T start source only when there is none to
            carry (the first compensated reference, or after a GET LOCK or new
            coefficients), or when the T start source (or, for "manual", the
            ambient temperature) differs from the one the temperature started
            from."""
            params = _reference_params(ambient_temp, mat_dens, z_ratio, t_start_source, material, zmatch)
            self.command_queue.put(ZeroCommand(**params))
            return {"status": "ok"}

        @app.post("/cap_adjust/start")
        def cap_adjust_start():
            mass, temp = self._lock_starts()
            self.command_queue.put(StartCapAdjustCommand(freq_mass=mass, freq_temp=temp))
            return {"status": "ok"}

        @app.post("/cap_adjust/stop")
        def cap_adjust_stop():
            self.command_queue.put(StopCapAdjustCommand())
            return {"status": "ok"}
        
        @app.post("/measurement/get_lock")
        def get_lock():
            mass, temp = self._lock_starts()
            self.command_queue.put(StartupPLLCommand(mass, temp))
            return {"status": "ok", "mass": mass, "temp": temp}

        @app.post("/measurement/stop")
        def stop_measurement():
            self.command_queue.put(StopMeasurementCommand())
            return {"status": "ok"}

        # ---- Clock ----

        @app.post("/clock/sync")
        def clock_sync(body: dict = Body(...)):
            """Set the Pitaya's clock forward to the client's: body {"time": Unix
            seconds}, sent by the GUI when it connects (domain/system_clock.py).
            Left alone within MIN_STEP_S, when the Pitaya is ahead (it is never
            set back), and while something that times itself in wall time is
            running; the answer says which: {stepped, offset_s, step_s, reason}."""
            received_mono = time.monotonic()
            try:
                client = float(body["time"])
            except (KeyError, TypeError, ValueError):
                raise HTTPException(status_code=422, detail='body must be {"time": Unix seconds}')
            offset = client - time.time()
            out = {"stepped": False, "offset_s": round(offset, 3)}
            if abs(offset) < system_clock.MIN_STEP_S:
                return out
            if offset < 0:
                out["reason"] = "the Pitaya's clock is ahead, and it is only ever set forward"
                return out
            reason = self._clock_step_blocker()
            if reason:
                out["reason"] = reason
                return out
            command = StepClockCommand(client, received_mono)
            self.command_queue.put(command)
            if not command.done.wait(5.0):
                command.result["cancelled"] = True  # busy (a sweep): not later either
                out["reason"] = "the measurement worker did not answer"
                return out
            result = command.result
            if "refused" in result or "error" in result:
                out["reason"] = result.get("refused") or result["error"]
                return out
            step = result.get("step_s", 0.0)
            if step <= 0:
                return out
            if self._target_reached_at is not None:
                self._target_reached_at += step
            self._save_clock()
            print(f"[CLOCK] Set forward by {step / 3600:.2f} h to the GUI's time")
            out.update(stepped=True, step_s=round(step, 3))
            return out

        # ---- Settings ----

        @app.post("/settings/frequency")
        def set_frequency(oscillator_idx: int, frequency: float):
            self.command_queue.put(SetFrequencyCommand(oscillator_idx, frequency))
            return {"status": "ok"}

        @app.post("/settings/integrator_gain")
        def set_integrator_gain(oscillator_idx: int, gain: float):
            self._osc_settings.setdefault(oscillator_idx, {})["int_gain"] = gain
            self.command_queue.put(SetIntegratorGainCommand(oscillator_idx, gain))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/lpf_freq")
        def set_lpf_freq(oscillator_idx: int, freq: float):
            self._osc_settings.setdefault(oscillator_idx, {})["lpf_freq"] = freq
            self.command_queue.put(SetLPFFreqCommand(oscillator_idx, freq))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/inverted")
        def set_inverted(oscillator_idx: int, inverted: bool):
            self._osc_settings.setdefault(oscillator_idx, {})["inverted"] = inverted
            self.command_queue.put(SetInvertedCommand(oscillator_idx, inverted))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/agc")
        def set_agc(oscillator_idx: int, enabled: bool, manual_gain: float = 0.25,
                    target_amp: float = 1024.0):
            """Drive gain for one oscillator (FPGA register output_gain_N).

            With `enabled`, the gain is servoed while that channel is locked so
            the demodulated amplitude holds at `target_amp` — which keeps the
            loop's SNR, and the phase noise the lock detect judges on, steady as
            the crystal's response falls off with temperature and film loading.
            Unlocked, and in the manual override (`enabled` false), the drive is
            `manual_gain` instead: off resonance the returned amplitude says
            nothing about the drive a resonance needs, so there is nothing there
            worth servoing on.

            `manual_gain` runs from 0 to 0.5. The register is all fraction
            (Fixed 32.32) and capped at half scale, so the drive tops out at half
            of the 1.0 the hardware put out before the register existed; the
            default, 0.25, is halfway up that range — worth knowing when the AGC
            is on, since it can only double the drive before it rails.
            `target_amp` is in the same units as the amplitude
            on the Monitor tab — read one off a good lock rather than guessing,
            or the gain simply runs to its limit."""
            if not 0.0 <= manual_gain <= OUTPUT_GAIN_MAX:
                raise HTTPException(400, f"manual_gain must be between 0 and {OUTPUT_GAIN_MAX:g}")
            if target_amp <= 0:
                raise HTTPException(400, "target_amp must be greater than 0")
            s = self._osc_settings.setdefault(oscillator_idx, {})
            s["agc_enabled"], s["manual_gain"], s["target_amp"] = enabled, manual_gain, target_amp
            self.command_queue.put(SetAGCCommand(oscillator_idx, enabled, manual_gain, target_amp))
            self._save_settings()
            return {"status": "ok"}

        @app.get("/settings/lock_frequencies")
        def get_lock_frequencies():
            return {"mass": self._lock_freq_mass, "temp": self._lock_freq_temp}

        @app.post("/settings/lock_frequencies")
        def set_lock_frequencies(mass: float, temp: float):
            # Transient: feeds the GET LOCK command from the crystal form. Not
            # persisted — the active crystal profile owns the lock frequencies.
            self._lock_freq_mass = mass
            self._lock_freq_temp = temp
            return {"status": "ok"}

        @app.get("/settings/coefficients")
        def get_coefficients():
            # Coefficients come from the active crystal profile.
            if self._coefficients is None and self._active_crystal:
                profile = self._crystals.load(self._active_crystal)
                if profile:
                    self._apply_crystal(profile)
            return self._coefficients or {}

        @app.post("/settings/coefficients")
        def set_coefficients(
            fM_0: float, fM_1: float, fM_2: float, fM_3: float,
            fT_0: float, fT_1: float, fT_2: float, fT_3: float,
        ):
            self._coefficients = dict(fM_0=fM_0, fM_1=fM_1, fM_2=fM_2, fM_3=fM_3,
                                      fT_0=fT_0, fT_1=fT_1, fT_2=fT_2, fT_3=fT_3)
            self.command_queue.put(SetCoefficientsCommand(fM_0, fM_1, fM_2, fM_3, fT_0, fT_1, fT_2, fT_3))
            return {"status": "ok"}

        @app.post("/settings/output_mode")
        def set_output_mode(mode: int):
            # Validate before storing: an unknown mode used to be written to
            # _output_mode and only then raise, leaving the server reporting a
            # mode the hardware never received.
            try:
                parsed = OutputMode(mode)
            except ValueError:
                raise HTTPException(400, f"Unknown output mode {mode}")
            self._output_mode = mode
            self.command_queue.put(SetOutputModeCommand(parsed))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/lock_detect")
        def set_lock_detect(phase_tolerance: float, phase_std: float):
            self._lock_phase_tolerance = phase_tolerance
            self._lock_phase_std = phase_std
            self.command_queue.put(SetLockDetectCommand(phase_tolerance, phase_std))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/auto_relock")
        def set_auto_relock(enabled: bool):
            self._auto_relock = enabled
            self.command_queue.put(SetAutoRelockCommand(enabled))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/temp_hold")
        def set_temp_hold(enabled: bool):
            """Hold the last calculated temperature while the temp-mode lock is
            lost, instead of solving the compensation from an fT that is no
            longer sitting on a resonance. The mass mode keeps being measured, so
            only the thermal correction freezes."""
            self._temp_hold = enabled
            self.command_queue.put(SetTempHoldCommand(enabled))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/measurement_mode")
        def set_measurement_mode(mode: str):
            """"compensated" (both modes locked, temperature solved from fT) or
            "uncompensated" (mass mode only: GET LOCK locks just the mass mode,
            parks the temp oscillator, and the run reports the uncompensated
            thickness with no temperature). GET LOCK picks it up straight away; a
            run in progress keeps the mode it started in."""
            if mode not in MEASUREMENT_MODES:
                raise HTTPException(400, f"mode must be one of {', '.join(MEASUREMENT_MODES)}")
            self._measurement_mode = mode
            self.command_queue.put(SetMeasurementModeCommand(mode == "compensated"))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/freq_tracking")
        def set_freq_tracking(enabled: bool, interval: float = 10.0):
            """Follow the locked frequencies: while both modes are locked, the
            re-lock start frequencies are re-pointed at what the PLLs are
            actually holding every `interval` seconds, so a lost lock is
            re-acquired from where the resonances are now."""
            if interval < 1.0:
                raise HTTPException(400, "interval must be at least 1 s")
            self._freq_tracking = enabled
            self._freq_track_interval = interval
            self.command_queue.put(SetFreqTrackingCommand(enabled, interval))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/lock_aim")
        def set_lock_aim(mode: str, temperature: float | None = None):
            """How GET LOCK (and the boot and PLC locks) choose the temperature
            mode's start frequency. "ratio": the mass mode's start frequency times
            the active calibration's fT/fM at `temperature` °C — it follows film
            loading, needs no thermometer and can only aim at the mode the profile
            was calibrated on, but is good to about ±10 °C around that temperature.
            "fixed": the temperature start frequency as set."""
            if mode not in LOCK_AIMS:
                raise HTTPException(400, f"mode must be one of {', '.join(LOCK_AIMS)}")
            if temperature is not None:
                lo, hi = LOCK_AIM_TEMP_RANGE
                if not (math.isfinite(temperature) and lo <= temperature <= hi):
                    raise HTTPException(400, f"temperature must be {lo:g} to {hi:g} °C")
                self._lock_aim_temp = float(temperature)
            self._lock_aim = mode
            self._save_settings()
            return {"status": "ok", "lock_aim": self._aim()}

        @app.post("/settings/clock_correction")
        def set_clock_correction(tempco_ppm: float, lag_s: float = clk.DEFAULT_LAG_S):
            """This Red Pitaya's reference-clock correction: `tempco_ppm` ppm per
            °C of the Zynq die temperature, lagged by `lag_s` (0 ppm/°C switches
            it off). Both frequencies are divided by 1 + tempco·(T_lagged −
            REF_C)·1e-6 before the thickness is worked out, and the CALIBRATE tab
            fits clock-corrected points. Takes effect at once: the compensated
            output steps by the change, so ZERO after setting it mid-run."""
            try:
                clk.ClockCorrection(tempco_ppm, lag_s)   # validates
            except ValueError as e:
                raise HTTPException(400, str(e))
            self._clock_tempco, self._clock_lag_s = float(tempco_ppm), float(lag_s)
            self.command_queue.put(SetClockCorrectionCommand(self._clock_tempco, self._clock_lag_s))
            self._save_settings()
            self._queue_calibration_points()   # the points' corrected copies change with it
            return {"status": "ok", "clock_correction": {
                "tempco_ppm": self._clock_tempco, "lag_s": self._clock_lag_s, "ref_c": clk.REF_C}}

        @app.post("/settings/storage_reclaim")
        def set_storage_reclaim(prune_old_runs: bool, trim_current_run: bool):
            """What the run logger may delete when the data partition runs low.
            `prune_old_runs` gives up finished runs, oldest first;
            `trim_current_run` drops the oldest parts of the run in progress,
            which always keeps the part it is writing. Both are permanent — a run
            CSV is the only copy of that run — and with both off a full disk stops
            the recording instead, as it always did."""
            self._prune_old_runs = prune_old_runs
            self._trim_current_run = trim_current_run
            self.command_queue.put(SetStorageReclaimCommand(prune_old_runs, trim_current_run))
            self._save_settings()
            return {"status": "ok"}

        @app.post("/settings/measurement_params")
        def set_measurement_params(ambient_temp: float, mat_dens: float | None = None,
                                   z_ratio: float | None = None,
                                   target_thickness: float | None = None,
                                   t_start_source: str | None = None,
                                   material: str | None = None, zmatch: str | None = None):
            # Film/run parameters shown in the settings panel. /measurement/start
            # also captures these from the live form; persisting them on APPLY too
            # means an edit survives a restart even with no measurement in between.
            # Film values left out keep the stored ones (see _set_film).
            self._set_t_start_source(t_start_source)
            self._ambient_temp = ambient_temp
            self._set_film(material, mat_dens, z_ratio, zmatch)
            if target_thickness is not None:
                self._set_target_thickness(target_thickness)
            self._save_settings()
            # Automatic references (before any ZERO) take these from now on.
            self.command_queue.put(SetReferenceParamsCommand(**self._reference_defaults()))
            return {"status": "ok"}

        # ---- Film materials ----

        @app.get("/materials")
        def get_materials():
            """The material list (data/materials.json), the material
            and Z-match mode selected, the film values in force for the next
            reference, and the active crystal's quartz impedance the table
            Z-ratios are scaled with (domain/materials.py)."""
            return self._material_state()

        @app.post("/settings/material")
        def set_material(name: str, zmatch: str | None = None):
            """Select the film material (a library name) and, optionally, the
            Z-match mode: "table" (the material's Z-ratio, scaled to the active
            crystal's cut) or "off" (z = 1, the period formula). Applies to the
            next reference: ZERO, or a start that zeroes."""
            self._set_film(name, zmatch=zmatch)
            self._save_settings()
            self.command_queue.put(SetReferenceParamsCommand(**self._reference_defaults()))
            return self._material_state()

        @app.post("/materials")
        def save_material(name: str, density: float, z_ratio: float):
            """Add a material to the list, or change the one with this name (any
            case): density in kg/m3 and the Z-ratio as tables give it (against
            AT-cut quartz). The selected material takes new values at once, for
            the next reference."""
            try:
                m = self._materials.save(name, density, z_ratio)
            except ValueError as e:
                raise HTTPException(400, str(e))
            except OSError as e:
                raise HTTPException(500, f"could not save the material list: {e}")
            if self._material and m.name.lower() == self._material.lower():
                self._push_reference_params()
                self._save_settings()
            return self._material_state()

        @app.delete("/materials/{name}")
        def delete_material(name: str):
            """Remove a material from the list, a standard one included. The
            selected one cannot go: select another first. Entries already in
            crystal logs keep their values."""
            if self._material and name.lower() == self._material.lower():
                raise HTTPException(409, f"{name} is the selected material: select another first")
            try:
                if not self._materials.delete(name):
                    raise HTTPException(404, f"no material called '{name}'")
            except OSError as e:
                raise HTTPException(500, f"could not save the material list: {e}")
            return self._material_state()

        @app.post("/settings/target_thickness")
        def set_target_thickness(value: float):
            """Compensated thickness in nm at which the target flag is raised.
            0 disables the target. Takes effect immediately, mid-run included."""
            self._set_target_thickness(value)
            self._save_settings()
            return {"status": "ok", "target_thickness": self._target_thickness}

        @app.post("/settings/rate_window")
        def set_rate_window(seconds: float):
            """Seconds of thickness the deposition rate is fitted over: a longer
            window gives a quieter rate that follows a change more slowly. Takes
            effect immediately, mid-run included."""
            if not RATE_WINDOW_MIN <= seconds <= RATE_WINDOW_MAX:
                raise HTTPException(400, f"rate window must be {RATE_WINDOW_MIN:g} to {RATE_WINDOW_MAX:g} s")
            self._rate_window = seconds
            self.command_queue.put(SetRateWindowCommand(seconds))
            self._save_settings()
            return {"status": "ok", "rate_window": self._rate_window}

        @app.post("/settings/acquisition")
        def set_acquisition(sample_rate: float, publish_rate: float,
                            log_rate: float = acq.DEFAULT_LOG_RATE):
            """How often the worker samples (Hz), how often the GUI and the PLC
            are sent a sample (Hz), and how often the run log takes one (Hz,
            0 = every sample). The deposition rate is fitted to every sample.
            A new sample rate waits for a run in progress to end; the other two
            take effect at once."""
            limits = (("sample_rate", sample_rate, acq.MIN_SAMPLE_RATE, acq.MAX_SAMPLE_RATE),
                      ("publish_rate", publish_rate, acq.MIN_PUBLISH_RATE, acq.MAX_PUBLISH_RATE),
                      ("log_rate", log_rate, 0.0, acq.MAX_LOG_RATE))
            for name, value, lo, hi in limits:
                if not lo <= value <= hi:
                    raise HTTPException(400, f"{name} must be {lo:g} to {hi:g} Hz")
            self._sample_rate, self._publish_rate, self._log_rate = sample_rate, publish_rate, log_rate
            self.command_queue.put(SetAcquisitionCommand(sample_rate, publish_rate, log_rate))
            self._save_settings()
            return {"status": "ok", "acquisition": {
                "sample_rate": sample_rate, "publish_rate": publish_rate, "log_rate": log_rate}}

        @app.get("/measurement/target")
        def get_target():
            """The target-thickness flag, for clients that poll instead of
            listening for TargetReachedEvent on the WebSocket."""
            return {
                "target_thickness": self._target_thickness,
                "enabled":          self._target_thickness > 0,
                "reached":          self._target_reached,
                "reached_at":       self._target_reached_at,
                "thickness_at_target": self._target_thickness_at,
            }

        # ---- Defaults ----

        @app.get("/settings/defaults")
        def get_defaults():
            """The settings RESTORE DEFAULTS returns to. They ship with the
            software and are the same on every instrument — there is no endpoint
            to change them, only a commit."""
            return {"settings": DEFAULT_SETTINGS}

        @app.post("/settings/restore_defaults")
        def restore_defaults():
            """Put the default settings back into force immediately. Covers
            everything in the settings panel except the OPC connection and the
            active crystal, both of which describe this particular box."""
            settings = self._restore_defaults()
            return {"status": "ok", "settings": settings}

        def _finite(v):
            return v if isinstance(v, float) and math.isfinite(v) else (None if isinstance(v, float) else v)

        @app.get("/settings")
        def get_settings():
            return {
                "oscillators":      self._osc_settings,
                "output_mode":      self._output_mode,
                "measurement": {
                    "mode":             self._measurement_mode,
                    "ambient_temp":     self._ambient_temp,
                    "t_start_source":   self._t_start_source,
                    "mat_dens":         self._mat_dens,
                    "z_ratio":          self._z_ratio,
                    "material":         self._material,
                    "zmatch":           self._zmatch,
                    "target_thickness": self._target_thickness,
                    "rate_window":      self._rate_window,
                },
                "acquisition": {
                    "sample_rate":  self._sample_rate,
                    "publish_rate": self._publish_rate,
                    "log_rate":     self._log_rate,
                    "limits": {
                        "sample_rate":  [acq.MIN_SAMPLE_RATE, acq.MAX_SAMPLE_RATE],
                        "publish_rate": [acq.MIN_PUBLISH_RATE, acq.MAX_PUBLISH_RATE],
                        "log_rate":     [0.0, acq.MAX_LOG_RATE],
                    },
                },
                # Derived from the PLL capture window so the UI never hard-codes it.
                "pll": {
                    "window_size":   WINDOW_SIZE,
                    "capture_range": WINDOW_SIZE / 2,
                },
                "lock_detect": {
                    "phase_tolerance": self._lock_phase_tolerance,
                    "phase_std":       self._lock_phase_std,
                },
                "auto_relock": self._auto_relock,
                "temp_hold":   self._temp_hold,
                "freq_tracking": {
                    "enabled":  self._freq_tracking,
                    "interval": self._freq_track_interval,
                },
                "storage_reclaim": {
                    "prune_old_runs":   self._prune_old_runs,
                    "trim_current_run": self._trim_current_run,
                },
                "lock_frequencies": {
                    "mass": _finite(self._lock_freq_mass),
                    "temp": _finite(self._lock_freq_temp),
                },
                "lock_aim": self._aim(),
                "clock_correction": {
                    "tempco_ppm": self._clock_tempco,
                    "lag_s":      self._clock_lag_s,
                    "ref_c":      clk.REF_C,
                },
                "ref_gain": self._ref_gain,
                "coefficients": {k: _finite(v) for k, v in (self._coefficients or {}).items()},
            }

        # ---- Crystal profiles ----

        @app.get("/crystals")
        def list_crystals():
            return {"crystals": self._crystals.list_names(), "active": self._active_crystal}

        @app.post("/crystals/upload")
        async def upload_crystal(file: UploadFile = File(...)):
            name = sanitize_name(file.filename.removesuffix(".json"))
            if not name:
                raise HTTPException(400, "Invalid filename")
            raw = await file.read()
            try:
                data = json.loads(raw)
            except Exception:
                raise HTTPException(400, "Invalid JSON")
            if not isinstance(data, dict):
                raise HTTPException(400, "Invalid crystal profile")
            data["name"] = name
            try:
                profile = profile_from_dict(data)
            except TypeError as e:
                raise HTTPException(400, f"Invalid crystal profile: {e}")
            self._crystals.save(profile)
            if name == self._active_crystal:
                self._push_reference_params()   # its quartz may have changed
            return {"status": "ok", "name": name}

        @app.get("/crystals/{name}")
        def get_crystal(name: str):
            profile = self._crystals.load(name)
            if not profile:
                raise HTTPException(404, "Crystal not found")
            return asdict(profile)

        # ---- Material log: what has been deposited on each crystal ----

        @app.get("/crystals/{name}/deposits")
        def get_deposits(name: str):
            """A crystal's material log, oldest first, with totals per material
            and per layer (consecutive deposits of one material), the frequency
            shift the logged deposits account for, and the crystal's quartz
            scale (what a table Z-ratio is multiplied by on it)."""
            profile = self._crystals.load(name)
            if not profile:
                raise HTTPException(404, "Crystal not found")
            deposits = sorted(profile.deposits, key=lambda d: d.get("start") or "")
            return {"crystal": name, "active": name == self._active_crystal,
                    "deposits": deposits, "summary": deposit_summary(deposits),
                    "freq_mass": profile.freq_mass, "freq_virgin": profile.freq_virgin,
                    "quartz": self._crystal_quartz(profile)}

        @app.post("/crystals/{name}/deposits")
        def add_deposit(name: str, material: str, thickness_nm: float,
                        date: str | None = None, note: str = ""):
            """Add a deposit by hand, e.g. one made before the log existed:
            `material` from the library, `thickness_nm` of film on the crystal,
            `date` as ISO 8601 (default now). Its density and Z-ratio are the
            material's, the Z-ratio scaled to this crystal and the Z-match mode."""
            profile = self._crystals.load(name)
            if not profile:
                raise HTTPException(404, "Crystal not found")
            m = self._materials.get(material)
            if m is None:
                raise HTTPException(400, f"no material called '{material}' in the library")
            if not math.isfinite(thickness_nm) or abs(thickness_nm) > 1e6:
                raise HTTPException(400, "thickness_nm must be a number of nm")
            when = datetime.now(timezone.utc)
            if date:
                try:
                    when = datetime.fromisoformat(date.strip().replace("Z", "+00:00"))
                except ValueError:
                    raise HTTPException(400, "date must be ISO 8601, e.g. 2026-03-14 or 2026-03-14T10:30")
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
            stamp = when.isoformat(timespec="seconds")
            entry = {
                "id": "m" + str(int(time.time() * 1000)), "source": "manual", "material": m.name,
                "density": m.density,
                "z_ratio": mat.effective_z(m.z_ratio, self._crystal_quartz(profile)["scale"], self._zmatch),
                "start": stamp, "end": stamp, "thickness_nm": float(thickness_nm),
                "areal_mass_ng_cm2": areal_mass_ng_cm2(thickness_nm, m.density),
                "f_start": None, "f_end": None, "compensated": None, "open": False,
                "runs": [], "note": str(note)[:200],
            }
            self._crystals.record_deposit(name, entry)
            return get_deposits(name)

        @app.delete("/crystals/{name}/deposits/{deposit_id}")
        def delete_deposit(name: str, deposit_id: str):
            """Remove one entry from a crystal's material log."""
            done = self._crystals.delete_deposit(name, deposit_id)
            if done is None:
                raise HTTPException(404, "Crystal not found")
            if not done:
                raise HTTPException(404, "No such entry in this crystal's log")
            self._deposit_crystal.pop(deposit_id, None)
            return get_deposits(name)

        @app.delete("/crystals/{name}/deposits")
        def clear_deposits(name: str):
            """Empty a crystal's material log (e.g. after cleaning the crystal)."""
            if self._crystals.clear_deposits(name) is None:
                raise HTTPException(404, "Crystal not found")
            for k in [k for k, v in self._deposit_crystal.items() if v == name]:
                del self._deposit_crystal[k]
            return get_deposits(name)

        @app.post("/crystals")
        def create_crystal(name: str):
            name = sanitize_name(name)
            if not name:
                raise HTTPException(400, "Invalid name")
            profile = CrystalProfile(
                name=name,
                freq_mass=self._lock_freq_mass,
                freq_temp=self._lock_freq_temp,
                fM_0=self._coefficients.get("fM_0", 0) if self._coefficients else 0,
                fM_1=self._coefficients.get("fM_1", 0) if self._coefficients else 0,
                fM_2=self._coefficients.get("fM_2", 0) if self._coefficients else 0,
                fM_3=self._coefficients.get("fM_3", 0) if self._coefficients else 0,
                fT_0=self._coefficients.get("fT_0", 0) if self._coefficients else 0,
                fT_1=self._coefficients.get("fT_1", 0) if self._coefficients else 0,
                fT_2=self._coefficients.get("fT_2", 0) if self._coefficients else 0,
                fT_3=self._coefficients.get("fT_3", 0) if self._coefficients else 0,
            )
            self._crystals.save(profile)
            return {"status": "ok", "name": name}

        @app.post("/crystals/{name}/apply")
        def apply_crystal_form(
            name: str,
            freq_mass: float, freq_temp: float,
            fM_0: float, fM_1: float, fM_2: float, fM_3: float,
            fT_0: float, fT_1: float, fT_2: float, fT_3: float,
            mass_sensitivity: float = -13.3e-8, sens_area: float = 5.25e-5,
            freq_virgin: float = 6000000.0, tooling_ratio: float = 1.0,
        ):
            """Save explicit crystal data from the settings form and apply it immediately."""
            profile = self._crystals.load(name) or CrystalProfile(name=name)
            profile.freq_mass = freq_mass
            profile.freq_temp = freq_temp
            profile.freq_virgin = freq_virgin
            profile.fM_0, profile.fM_1, profile.fM_2, profile.fM_3 = fM_0, fM_1, fM_2, fM_3
            profile.fT_0, profile.fT_1, profile.fT_2, profile.fT_3 = fT_0, fT_1, fT_2, fT_3
            profile.mass_sensitivity = mass_sensitivity
            profile.sens_area = sens_area
            profile.tooling_ratio = tooling_ratio
            with self._crystals.lock:   # a deposit landing meanwhile is kept
                stored = self._crystals.load(name)
                if stored:
                    profile.deposits = stored.deposits
                self._crystals.save(profile)
            self._apply_crystal(profile)
            self._active_crystal = name
            self._push_reference_params()   # the Z-ratio follows the crystal's cut
            self._save_settings()
            return {"status": "ok"}

        @app.post("/crystals/{name}/activate")
        def activate_crystal(name: str):
            profile = self._crystals.load(name)
            if not profile:
                raise HTTPException(404, "Crystal not found")
            self._apply_crystal(profile)
            self._active_crystal = name
            self._push_reference_params()   # the Z-ratio follows the crystal's cut
            self._save_settings()
            return {"status": "ok"}

        @app.post("/crystals/{name}/save_current")
        def save_current_to_crystal(name: str):
            with self._crystals.lock:   # not between a deposit's load and save
                profile = self._crystals.load(name)
                if not profile:
                    raise HTTPException(404, "Crystal not found")
                profile.freq_mass = self._lock_freq_mass
                profile.freq_temp = self._lock_freq_temp
                if self._coefficients:
                    for k in ("fM_0","fM_1","fM_2","fM_3","fT_0","fT_1","fT_2","fT_3"):
                        setattr(profile, k, self._coefficients.get(k, 0))
                self._crystals.save(profile)
            return {"status": "ok"}

        @app.delete("/crystals/{name}")
        def delete_crystal(name: str):
            if not self._crystals.delete(name):
                raise HTTPException(404, "Crystal not found")
            if self._active_crystal == name:
                self._active_crystal = None
                self._push_reference_params()
                self._save_settings()
            return {"status": "ok"}

        @app.get("/crystals/{name}/download")
        def download_crystal(name: str):
            path = self._crystals._path(name)
            if not os.path.exists(path):
                raise HTTPException(404, "Crystal not found")
            return FileResponse(path, filename=f"{name}.json", media_type="application/json")

        # ---- Server-side run logs (written to disk by the worker) ----

        @app.get("/runs")
        def list_runs():
            """Runs saved on the Pitaya, newest first.

            `current` is the run being recorded right now (or the last one this
            session) — the UI downloads that in preference to "newest by mtime";
            `recording` says which of the two it is. `free_bytes` drives the
            disk-full warning.

            A run long enough to have rolled over is several CSVs on disk (see
            run_logger.run_base) but one run here: `size` is the total across its
            parts and `parts` says how many there are. Nothing above this layer
            needs to know about parts — download and delete both take the run
            name and act on all of them.
            """
            out = _grouped_runs()
            try:
                usage = shutil.disk_usage(RUNS_DIR)
                free, total = usage.free, usage.total
            except OSError:
                free = total = None
            return {
                "runs": out,
                "current": run_base(self._current_run) if self._current_run else None,
                "recording": self._recording,
                "log_error": self._run_log_error,
                "free_bytes": free,
                "total_bytes": total,
                "min_free_bytes": MIN_FREE_BYTES,
            }

        @app.delete("/runs/{name}")
        def delete_run(name: str):
            """Delete a run and every part of it. Operator-driven: this is the
            confirmed "delete the oldest run" button in the UI. The logger also
            deletes on its own when the partition runs low, but through its own
            reclaim (see run_logger) rather than through here.

            Refused for the run being recorded right now. `current` keeps naming
            the last run of the session after it ends, so the refusal is keyed on
            whether the log is actually open — deleting the run you just finished
            is allowed."""
            base = run_base(os.path.basename(name))
            parts = _run_files(base)
            if not parts:
                raise HTTPException(404, "Run not found")
            if self._recording and self._current_run and run_base(self._current_run) == base:
                raise HTTPException(409, "That run is being recorded right now")
            freed, deleted, failed = 0, [], []
            for part in parts:
                path = os.path.join(RUNS_DIR, part)
                try:
                    size = os.path.getsize(path)
                    os.remove(path)
                except OSError as e:
                    # Keep going: the point of this button is free space, and the
                    # parts that did go are progress. The reply says what stuck.
                    print(f"[Run] Could not delete {part}: {e}")
                    failed.append(part)
                    continue
                freed += size
                deleted.append(part)
            print(f"[Run] Deleted run {base} ({len(deleted)} file(s), "
                  f"{freed / 1024 ** 2:.0f} MB) to free space")
            try:
                free = shutil.disk_usage(RUNS_DIR).free
            except OSError:
                free = None
            return {"status": "ok", "deleted": base, "parts": deleted, "failed": failed,
                    "freed_bytes": freed, "free_bytes": free}

        @app.post("/runs/retry-log")
        def retry_run_log():
            """Re-open the log for a measurement that is running unrecorded (after
            freeing space). Records the rest of the run; the lost part stays lost."""
            self.command_queue.put(RetryRunLogCommand())
            return {"status": "ok"}

        @app.get("/runs/{name}/download")
        def download_run(name: str):
            # run_base() strips any path components as well as the part suffix,
            # so there is no traversal and any part of a run resolves to the run.
            base = run_base(os.path.basename(name))
            parts = _run_files(base)
            if not parts:
                raise HTTPException(404, "Run not found")
            if len(parts) == 1:
                return FileResponse(os.path.join(RUNS_DIR, parts[0]),
                                    filename=base, media_type="text/csv")
            # A run that outgrew one file is still one run: serve the parts as a
            # single CSV, header once. Streamed rather than joined in memory —
            # the parts are tens of MB each and the box has 512 MB of RAM. If the
            # reclaim has since eaten the earliest parts, what is left downloads
            # as the run it now is; the remaining rows are untouched and each
            # part still carries the run's SETTINGS row.
            def stitched():
                header_sent = False
                for part in parts:
                    try:
                        fh = open(os.path.join(RUNS_DIR, part), "rb")
                    except OSError:
                        # Reclaimed between listing the parts and reading them:
                        # serve the rest rather than breaking the download over a
                        # file that no longer exists.
                        print(f"[Run] WARNING: {part} vanished mid-download (reclaimed?)")
                        continue
                    with fh:
                        # Keep the header from whichever part is served first —
                        # keyed on what has actually been sent, not on the part's
                        # position, or a first part that vanished just above would
                        # take the only header with it.
                        if header_sent:
                            fh.readline()  # drop the header this part repeats
                        header_sent = True
                        while True:
                            block = fh.read(_DOWNLOAD_BLOCK)
                            if not block:
                                break
                            yield block
            return StreamingResponse(stitched(), media_type="text/csv", headers={
                "Content-Disposition": f'attachment; filename="{base}"'})

        # ---- Sweep ----

        @app.post("/sweep/start")
        def start_sweep(oscillator_idx: int, step_size: float, settle_time: float,
                        center_freq: float | None = None, span: float | None = None,
                        start_freq: float | None = None, stop_freq: float | None = None):
            """Sweep one oscillator open-loop. Give the range as `center_freq` +
            `span` (what the web UI sends) or as `start_freq` + `stop_freq`.

            A centred sweep is laid out symmetrically on the step grid around the
            centre, so the centre is always one of the points: a span that is not
            a whole number of steps loses the remainder at both ends equally,
            rather than all of it at the top."""
            if step_size <= 0:
                raise HTTPException(400, "step_size must be greater than 0")
            if center_freq is not None and span is not None:
                if span < 0:
                    raise HTTPException(400, "span must not be negative")
                half = math.floor(span / 2 / step_size) * step_size
                start_freq, stop_freq = center_freq - half, center_freq + half
            elif start_freq is None or stop_freq is None:
                raise HTTPException(400, "give center_freq and span, or start_freq and stop_freq")
            if start_freq < 0 or stop_freq < start_freq:
                raise HTTPException(400, "the sweep must run upwards from 0 Hz or more")
            self.command_queue.put(StartSweepCommand(oscillator_idx, start_freq, stop_freq, step_size, settle_time))
            return {"status": "ok", "start_freq": start_freq, "stop_freq": stop_freq,
                    "n_points": int(math.floor((stop_freq - start_freq) / step_size)) + 1}

        @app.post("/sweep/abort")
        def abort_sweep():
            """Stop a sweep, or an AUTO-CONFIG (which runs as one)."""
            self.command_queue.put(AbortSweepCommand())
            return {"status": "ok"}

        # ---- AUTO-CONFIG ----

        @app.post("/autoset/start")
        def start_autoset(start_freq: float = AUTOSET_START, stop_freq: float = AUTOSET_STOP,
                          step_size: float = AUTOSET_STEP, ratio: float | None = None,
                          span: float = AUTOSET_SPAN, b_step: float = AUTOSET_B_STEP,
                          settle_time: float = AUTOSET_SETTLE, pick: str = "upper",
                          pick_min_ratio: float = 0.0, null: bool = True):
            """Find the mass mode (upward from start_freq), then the temperature
            mode (over `span` around fM × `ratio`), null the reference arm at the
            temperature mode and lock on both (domain/autoset.py). `ratio`
            defaults to the active crystal's fT/fM. `pick`: "upper" or "lower"
            of the two strongest temperature-area modes; with `pick_min_ratio`
            the second only counts when at least that fraction of the strongest.
            The frequencies found are saved into the active crystal. Abort with
            /sweep/abort."""
            if not (0 < start_freq < stop_freq) or step_size <= 0 or span <= 0 or b_step <= 0:
                raise HTTPException(400, "give 0 < start_freq < stop_freq and positive steps and span")
            if not (0 <= settle_time <= 1):
                raise HTTPException(400, "settle_time must be 0 to 1 s")
            if pick not in ("upper", "lower"):
                raise HTTPException(400, 'pick must be "upper" or "lower"')
            if ratio is None:
                ratio = self._autoset_ratio()
            if not (0.5 < ratio < 4):
                raise HTTPException(400, "ratio must be fT/fM, between 0.5 and 4")
            self.command_queue.put(StartAutoSetCommand(
                start_freq, stop_freq, step_size, ratio, span, b_step, settle_time,
                pick, max(0.0, min(1.0, pick_min_ratio)), null))
            return {"status": "ok", "ratio": ratio}

        @app.post("/autoset/null")
        def start_ref_null(span: float = AUTOSET_SPAN, b_step: float = AUTOSET_B_STEP,
                           settle_time: float = AUTOSET_SETTLE):
            """NULL REFERENCE: set ref_gain at the temperature mode the instrument
            locks to (the GET LOCK start frequencies), without searching for the
            modes, then re-lock on the same frequencies (domain/autoset.run_null).
            For a changed cable or holder: about 15 s, and nothing about the
            crystal changes. Abort with /sweep/abort."""
            if span <= 0 or b_step <= 0 or not (0 <= settle_time <= 1):
                raise HTTPException(400, "give a positive span and step, and settle_time 0 to 1 s")
            mass, temp = self._lock_starts()
            if is_parked(temp):
                raise HTTPException(400, "the temperature start frequency is 0 Hz: there is no mode to null for")
            self.command_queue.put(StartRefNullCommand(mass, temp, span, b_step, settle_time))
            return {"status": "ok", "freq_mass": mass, "freq_temp": temp}

        @app.post("/settings/ref_gain")
        def set_ref_gain(gain: float):
            """Weight of the reference arm in DELTA = IN1 - gain * IN2, by hand
            (AUTO-CONFIG sets it itself). Remembered for this box; the register
            clamps it to its own range."""
            if not math.isfinite(gain):
                raise HTTPException(400, "gain must be a number")
            self._ref_gain = float(gain)
            self.command_queue.put(SetRefGainCommand(self._ref_gain))
            self._save_settings()
            return {"status": "ok", "ref_gain": self._ref_gain}

        # ---- Server-side sweep logs (written to disk by the worker) ----

        @app.get("/sweeps")
        def list_sweeps():
            """Sweep CSVs saved on the Pitaya, newest first. `current` is the
            sweep this session recorded last — the UI downloads that rather than
            whichever file happens to have the newest mtime."""
            out = []
            try:
                for f in os.listdir(SWEEPS_DIR):
                    if not f.endswith(".csv"):
                        continue
                    try:
                        st = os.stat(os.path.join(SWEEPS_DIR, f))
                        out.append({"name": f, "size": st.st_size, "modified": st.st_mtime})
                    except OSError:
                        pass
            except FileNotFoundError:
                pass
            out.sort(key=lambda r: r["modified"], reverse=True)
            return {"sweeps": out, "current": self._current_sweep}

        @app.get("/sweeps/{name}/download")
        def download_sweep(name: str):
            safe = os.path.basename(name)  # strip any path components (no traversal)
            path = os.path.join(SWEEPS_DIR, safe)
            if not safe.endswith(".csv") or not os.path.exists(path):
                raise HTTPException(404, "Sweep not found")
            return FileResponse(path, filename=safe, media_type="text/csv")

        @app.delete("/sweeps/{name}")
        def delete_sweep(name: str):
            """Delete one sweep CSV. Only ever called after the operator confirms
            the specific file in the UI."""
            safe = os.path.basename(name)
            path = os.path.join(SWEEPS_DIR, safe)
            if not safe.endswith(".csv") or not os.path.exists(path):
                raise HTTPException(404, "Sweep not found")
            size = os.path.getsize(path)
            os.remove(path)
            if safe == self._current_sweep:
                self._current_sweep = None
            print(f"[Sweep] Deleted sweep {safe} ({size / 1024:.0f} kB)")
            return {"status": "ok", "deleted": safe, "freed_bytes": size}

        @app.get("/state")
        def get_state():
            """RUNNING while a run is logged, IDLE when none is; measuring says
            whether the sensor is producing a thickness meanwhile."""
            return {"state": self._last_state, "measuring": self._last_measuring}

        @app.get("/temperatures")
        def get_temperatures():
            """The latest read of the LTC2986 temperature sensors (°C), or why
            there is none. See domain/temperature_sensors.py for the channels."""
            if self._last_temperatures is None:
                return {"available": False, "sensors": [], "error": "no reading yet",
                        "timestamp": None}
            return {k: v for k, v in self._last_temperatures.items() if k != "type"}

        # ---- Calibration points (CALIBRATE tab) ----
        # Kept on the Pitaya, with the settle detector that takes them; see
        # domain/calibration_recorder.py. Every change is also pushed to all
        # clients as a CalibrationPointsEvent.

        @app.get("/calibration")
        def get_calibration():
            return {**self._calibration_contents(), "status": self._calibration.status()}

        @app.post("/calibration/settings")
        def set_calibration_settings(source: str | None = None, window_s: float | None = None,
                                     max_ft_drift: float | None = None,
                                     max_temp_drift: float | None = None,
                                     hold_s: float | None = None, auto_capture: bool | None = None):
            """Change any of the settings; the ones not given stay as they are."""
            try:
                settings = self._calibration.update_settings(
                    source=source, window_s=window_s, max_ft_drift=max_ft_drift,
                    max_temp_drift=max_temp_drift, hold_s=hold_s, auto_capture=auto_capture)
            except ValueError as e:
                raise HTTPException(400, str(e))
            self._queue_calibration_points()
            return settings

        @app.post("/calibration/points")
        def add_calibration_point(temperature: float | None = None):
            """Take a point now from the last window, settled or not. The
            temperature is needed with the manual source and ignored otherwise."""
            try:
                point = self._calibration.capture(temperature, run=self._recording_run())
            except ValueError as e:
                raise HTTPException(409, str(e))
            self._queue_calibration_points(point)
            return point

        @app.delete("/calibration/points/{point_id}")
        def delete_calibration_point(point_id: int):
            if not self._calibration.delete(point_id):
                raise HTTPException(404, "No such point")
            self._queue_calibration_points()
            return {"status": "ok"}

        @app.delete("/calibration/points")
        def clear_calibration_points():
            self._calibration.clear()
            self._queue_calibration_points()
            return {"status": "ok"}

        # ---- Calibration sequence (Settings -> Calibration Sequence) ----
        # Its progress also goes out once a second inside the
        # CalibrationStatusEvent, as status.sequence.

        @app.get("/calibration/sequence")
        def get_calibration_sequence():
            return self._sequence.contents()

        @app.post("/calibration/sequence")
        def set_calibration_sequence(config: dict = Body(...)):
            """Replace the sequence: steps [{kind: point|soak, setpoint, minutes,
            max_fm_drift}], timeout_min, on_timeout, tolerance, at_end, reference,
            clear_points (START clears the calibration points first; default true)."""
            try:
                return self._sequence.update_config(config)
            except ValueError as e:
                raise HTTPException(400, str(e))
            except RuntimeError as e:
                raise HTTPException(409, str(e))

        @app.post("/calibration/sequence/start")
        def start_calibration_sequence():
            """Switch the TEC on and work through the steps. Switches AUTO on.
            Clears the calibration points first if the sequence says so, then
            zeroes the thickness and opens a run log, as the PLC's start does
            (with a log already open it only zeroes). Needs something being
            measured, so the log can open."""
            if not self._last_measuring:
                raise HTTPException(409, "nothing is being measured yet: GET LOCK first "
                                         "(the sequence zeroes and starts a log as it starts)")
            try:
                self._sequence.start(self._tec, self._calibration)
            except RuntimeError as e:
                raise HTTPException(409, str(e))
            params = self._reference_defaults()
            if self._recording:
                self.command_queue.put(ZeroCommand(**params))
            else:
                self.command_queue.put(StartMeasurementCommand(**params, zero=True))
            self._queue_calibration_points()   # cleared, and AUTO may have changed
            return self._sequence.status()

        @app.post("/calibration/sequence/stop")
        def stop_calibration_sequence():
            """End the sequence; the TEC goes on holding its setpoint."""
            self._sequence.stop(self._calibration)
            self._queue_calibration_points()   # AUTO may have changed
            return self._sequence.status()

        @app.post("/calibration/sequence/skip")
        def skip_calibration_step():
            """Give up on the step in progress and go to the next."""
            self._sequence.skip(self._tec, self._calibration)
            return self._sequence.status()

        # ---- TEC temperature control (Settings -> TEC, CALIBRATE tab) ----
        # The loop runs in workers/tec_worker.py; every step is also pushed to
        # all clients as a TecStatusEvent.

        def _tec():
            if self._tec is None:
                raise HTTPException(503, "TEC control not available")
            return self._tec

        @app.get("/tec")
        def get_tec():
            """Settings, live status, and the sources, tuning rules and limits
            the settings can take."""
            return _tec().contents()

        @app.post("/tec/settings")
        def set_tec_settings(pwm_freq: float | None = None, kp: float | None = None,
                             ki: float | None = None, kd: float | None = None,
                             source: str | None = None, max_output: float | None = None,
                             heat_dir: int | None = None, setpoint: float | None = None,
                             t_min: float | None = None, t_max: float | None = None,
                             at_amplitude: float | None = None, at_hysteresis: float | None = None,
                             at_rule: str | None = None, i_band: float | None = None):
            """Change any of the settings; the ones not given stay as they are.
            Takes effect from the loop's next step and is saved at once.
            source is "pt100", "pt100_crystal_d" (P and I on the PT100, D
            on the crystal whenever it has a reading) or "crystal" (P, I and D
            on the crystal, the setpoint on its scale; the PT100 plus their
            offset while it has no reading)."""
            try:
                return _tec().update_settings(
                    pwm_freq=pwm_freq, kp=kp, ki=ki, kd=kd, source=source, max_output=max_output,
                    heat_dir=heat_dir, setpoint=setpoint, t_min=t_min, t_max=t_max,
                    at_amplitude=at_amplitude, at_hysteresis=at_hysteresis, at_rule=at_rule,
                    i_band=i_band)
            except ValueError as e:
                raise HTTPException(400, str(e))

        @app.post("/tec/enabled")
        def set_tec_enabled(enabled: bool):
            """Switch the loop on (it then holds the setpoint) or off (bridge
            open). Not remembered: after a restart the TEC is always off."""
            try:
                _tec().set_enabled(enabled)
            except RuntimeError as e:
                raise HTTPException(409, str(e))
            return _tec().status()

        @app.post("/tec/autotune/start")
        def start_tec_autotune():
            """Relay-test the loop at the current setpoint and take the gains it
            gives. Switches the loop on."""
            try:
                _tec().start_autotune()
            except RuntimeError as e:
                raise HTTPException(409, str(e))
            return _tec().status()

        @app.post("/tec/autotune/abort")
        def abort_tec_autotune():
            """Stop an autotune and go on holding the setpoint on the old gains."""
            _tec().abort_autotune()
            return _tec().status()

        # ---- OPC-UA connection management ----

        @app.get("/opc/settings")
        def get_opc_settings():
            c = self._wago_client
            return {
                # `available` is false only when the server was started with
                # --no-opcua; `enabled` is the on/off setting.
                "available": self._opc_worker is not None,
                "enabled":   self._opc_enabled,
                "url":       c.url       if c else "",
                "user":      c.user      if c else "",
                "base_node": c.base_node_path if c else "",
                "connected": c.is_connected if c else False,
                # The password itself is never handed back out; the UI only needs
                # to know whether one is stored so it can say so in the field.
                "has_password": bool(c.password) if c else False,
            }

        @app.post("/opc/enabled")
        def set_opc_enabled(enabled: bool):
            """Switch the OPC-UA bridge on or off, immediately and persistently.
            Off (the default) it holds no connection, so the PLC can neither read
            the QCM nor trigger GET LOCK / START / STOP. The connection settings
            are kept either way."""
            if not self._opc_worker:
                raise HTTPException(503, "OPC-UA bridge not available (server started with --no-opcua)")
            self._opc_enabled = enabled
            self._opc_worker.set_enabled(enabled)
            self._save_settings()
            return {"status": "ok", "enabled": enabled}

        @app.post("/opc/connect")
        def opc_connect(url: str, user: str = "", password: str | None = None,
                        base_node: str | None = None):
            """Set the connection and reconnect with it. With the bridge switched
            off the settings are saved and used once it is switched on."""
            if not self._wago_client:
                raise HTTPException(503, "OPC-UA bridge not available (server started with --no-opcua)")
            if base_node is not None:
                self._wago_client.set_base_node_path(base_node)
            # An omitted password means "keep the stored one". The UI never
            # receives the saved password back, so its field is empty after every
            # page load — sending that blank verbatim used to wipe the stored
            # password whenever only the URL or username was edited.
            pwd = self._wago_client.password if password is None else password
            self._wago_client.set_connection(url, user, pwd)
            self._save_settings()
            return {"status": "ok", "url": url, "enabled": self._opc_enabled}

        @app.get("/opc/nodes")
        def opc_nodes():
            """The OPC-UA node tree this system uses, so it can be replicated on
            the PLC's OPC server. node_id is the string identifier (the 's=' part)."""
            base = self._wago_client.base_node_path if self._wago_client else ""
            def entries(keys, direction):
                return [{"key": k, "direction": direction, "node_id": base + k} for k in keys]
            return {
                "base_node_path": base,
                # READ = published by the QCM (PLC reads). CTRL = PLC writes a
                # rising edge to trigger the action (params come from REST).
                "read": entries(OPC_READ_KEYS, "QCM → PLC"),
                "ctrl": entries(OPC_CTRL_KEYS, "PLC → QCM"),
            }

        # ---- System ----

        @app.post("/system/reboot")
        def reboot(force: bool = False):
            """Reboot the Red Pitaya. Everything restarts: the FPGA bitstream is
            reloaded, the PLLs come up unlocked and the OPC link reconnects, so
            it is the way out of a wedged FPGA or a hung network stack.

            A reboot during a measurement ends that run where it stands, so it
            takes an explicit force — the UI asks a second time before sending it.
            """
            if self._last_state == "RUNNING" and not force:
                raise HTTPException(409, "A measurement is running — stop it first, or pass force=true")
            print("[System] Reboot requested — going down now")
            threading.Thread(target=self._do_reboot, daemon=True, name="reboot").start()
            return {"status": "rebooting"}

        @app.get("/version")
        def version():
            """What this box is running: the software commit the server started
            from (named by git describe, with restart_needed when the checkout
            has moved on since) and the bitstream it loaded. See domain/version.py."""
            if self._version is None:
                raise HTTPException(503, "Version information is not available")
            return self._version.as_dict()

        # ---- Software update (domain/updater.py) ----
        # The Pitaya has no internet: the page reads the update channel itself
        # and posts the bundle here. Each step says in words why it cannot go
        # ahead (409: not now, 400: not this file).

        @app.get("/update/status")
        def update_status():
            """Whether this box can update itself, where the update channel is,
            what was installed last and whether it can be gone back from; busy
            says why an update would be refused right now."""
            out = self._updater.status()
            out["busy"] = self._update_blocker()
            tec_on = self._tec is not None and self._tec.mode == "pid"
            out["tec_setpoint"] = self._tec.settings.setpoint if tec_on else None
            return out

        @app.post("/update/check")
        def update_check(manifest: dict = Body(...)):
            """What the update channel's latest.json means for this box: whether
            it is up to date, and if not which bundle to fetch."""
            return self._updater.check(manifest)

        @app.post("/update/upload")
        async def update_upload(request: Request, sha256: str = "", tag: str = "", commit: str = ""):
            """Receive a bundle (the request body, application/octet-stream) and
            check it; installs nothing. sha256, tag and commit are what the
            update channel promised, sent by the one-click path; a file the
            operator picked comes without them. Answers what install would do."""
            blocker = self._update_blocker()
            if blocker:
                raise HTTPException(409, f"Not now: {blocker}")
            if not self._updater.lock.acquire(blocking=False):
                raise HTTPException(409, "Another update is in progress")
            path = None
            try:
                try:
                    size = int(request.headers.get("content-length") or 0)
                    path = self._updater.incoming_path(size)
                except (UpdateError, ValueError) as e:
                    raise HTTPException(400, str(e))
                h, n = hashlib.sha256(), 0
                with open(path, "wb") as f:
                    async for chunk in request.stream():
                        n += len(chunk)
                        if n > MAX_BUNDLE_BYTES:
                            raise HTTPException(400, "The file is too large for an update bundle")
                        h.update(chunk)
                        f.write(chunk)
                if n == 0:
                    raise HTTPException(400, "No file arrived")
                try:
                    # git verifies and fetches the bundle: tens of seconds on
                    # this CPU, off the event loop so the live data keeps going.
                    result = await asyncio.to_thread(self._updater.stage, path, h.hexdigest(),
                                                     sha256, tag, commit)
                except UpdateError as e:
                    self._log_line("WARNING", "SYSTEM", f"Update file refused: {e}")
                    raise HTTPException(400, str(e))
                except Exception as e:
                    self._log_line("ERROR", "SYSTEM", f"Update file: {type(e).__name__}: {e}")
                    raise HTTPException(500, f"Unexpected error on the Pitaya: {type(e).__name__}: {e}")
            finally:
                if path and os.path.exists(path):   # an upload cut short; stage removes its own
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                self._updater.lock.release()
            size_text = f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} kB"
            self._log_line("INFO", "SYSTEM", f"Update: received {result['tag']} ({result['commit'][:7]}, {size_text})")
            return result

        @app.post("/update/install")
        def update_install(body: dict = Body(...)):
            """Install the release last received, body {"commit": sha}, and
            restart onto it. status "restarting": the service goes down in a
            second and comes back on the new code, or on the old one if the new
            does not start; "manual": installed, restart the service by hand."""
            commit = str(body.get("commit") or "")
            blocker = self._update_blocker()
            if blocker:
                raise HTTPException(409, f"Not now: {blocker}")
            if not self._updater.lock.acquire(blocking=False):
                raise HTTPException(409, "Another update is in progress")
            try:
                state = self._updater.install(commit)
            except UpdateError as e:
                self._log_line("WARNING", "SYSTEM", f"Update not installed: {e}")
                raise HTTPException(400, str(e))
            except Exception as e:
                self._log_line("ERROR", "SYSTEM", f"Update not installed: {type(e).__name__}: {e}")
                raise HTTPException(500, f"Unexpected error on the Pitaya: {type(e).__name__}: {e}")
            finally:
                self._updater.lock.release()
            how = self._updater.restart(state["head"], rollback_to=state["from_commit"])
            self._log_line("INFO", "SYSTEM", f"Update: installed {state['tag']} over {state['from_version']}"
                           + ("; restarting" if how == "restarting" else "; restart the service to run it"))
            return {"status": how, **state}

        @app.post("/update/rollback")
        def update_rollback():
            """Go back to what the last install replaced, and restart onto it."""
            blocker = self._update_blocker()
            if blocker:
                raise HTTPException(409, f"Not now: {blocker}")
            if not self._updater.lock.acquire(blocking=False):
                raise HTTPException(409, "Another update is in progress")
            try:
                state = self._updater.rollback()
            except UpdateError as e:
                raise HTTPException(400, str(e))
            except Exception as e:
                self._log_line("ERROR", "SYSTEM", f"Rollback: {type(e).__name__}: {e}")
                raise HTTPException(500, f"Unexpected error on the Pitaya: {type(e).__name__}: {e}")
            finally:
                self._updater.lock.release()
            how = self._updater.restart(state["head"])
            self._log_line("INFO", "SYSTEM", f"Update: went back from {state['from_version']} to {state['to_version']}"
                           + ("; restarting" if how == "restarting" else "; restart the service to run it"))
            return {"status": how, **state}

        # ---- Health ----

        @app.get("/health")
        def health():
            return {"status": "ok"}

        # ---- Static files (for frontend) ----
                
        # StaticFiles types a response from `mimetypes`, which is seeded from the
        # host: on Linux from /etc/mime.types, on Windows from the registry —
        # where .js can come back as text/plain and .woff2 as nothing at all
        # (starlette then sends text/plain). Browsers tolerate that today only
        # because these responses carry no nosniff header. Nail the types the
        # vendored offline assets depend on, so the UI does not rest on the MIME
        # database of whichever box happens to be serving it. SVG is never
        # sniffed: served as anything else, the tab icon silently goes blank.
        mimetypes.add_type("text/javascript", ".js")
        mimetypes.add_type("font/woff2", ".woff2")
        mimetypes.add_type("image/svg+xml", ".svg")

        static_dir = os.path.join(os.path.dirname(__file__), "..", "static")
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")


        return app
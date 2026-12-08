# Responsible for:
#
# running the calibration Peltier's temperature loop (domain/tec_controller.py)
# reading the feedback temperature: the PT100 from the temperature worker, and
#   the crystal's own temperature fed in by the server: on "PT100 + crystal
#   for D" for the derivative, on "Crystal" for P, I and D, whenever there is
#   a current one (domain/tec_controller.CrystalCheck). Without one the
#   PT100 stands in: for D at a quarter of Kd, and on "Crystal" plus the
#   crystal's offset from it, at gains for its lag (STAND_IN_SHARES). The
#   PT100 guards t_min/t_max on every source
# writing the FPGA's PWM registers
# switching the TEC off on a limit, a lost reading, an error or a shutdown
# reporting every step as a TecStatusEvent
#
# A thread of its own so the loop keeps its pace whatever the QCM worker and the
# server are doing. Changed from the REST handlers, so every public method takes
# the one lock.
#
# The FPGA keeps driving whatever was last written if this process dies without
# switching it off, and the bitstream has no watchdog of its own: the bimetal
# thermostat on the holder is what stops a runaway then.

import threading
import time
import traceback
from dataclasses import asdict, replace

from domain.tec_controller import (GAINS, LIMITS, PID, REGISTERS, RULES, SETTINGS_FILE, SOURCES, CrystalCheck,
                                   RelayAutotune, Settings, load_settings, pwm_words, save_settings,
                                   validated)
from messaging.api_event import TecStatusEvent


class TECWorker(threading.Thread):
    TICK_S = 0.1            # s between looks for a new reading
    MIN_STEP_S = 0.5        # s, least time between two control steps (the crystal reads at ~10 Hz)
    CRYSTAL_D = "pt100_crystal_d"   # the source with the derivative on the crystal
    CRYSTAL = "crystal"             # the source with P, I and D on the crystal
    MAX_DT = 5.0            # s, longest step the integral takes in one go
    SENSOR_MAX_AGE = 3.0    # s, an LTC2986 round older than this is not current
    CRYSTAL_MAX_AGE = 2.0   # s, likewise for the crystal temperature
    # °C: on "Crystal", a reading further than this from the PT100 is set aside
    # (a mode hop, or the profile of another crystal). The PT100's lag behind
    # the crystal reaches ~2 °C in full-drive ramps on the holder model, and a
    # poor profile adds ~1 °C (half_cal: -0.4 to +1.1 °C over 15-65 °C).
    CRYSTAL_MAX_DIFF_C = 5.0
    # (Kp, Ki, Kd) shares while the PT100 stands in for the crystal on
    # "Crystal". The relay autotune finds Ku 120-136 %/°C and Tu 54-56 s on the
    # crystal, 88 and 92 s on the PT100 (holder model, and the 13 Nov
    # autotune); Tyreus-Luyben then gives the PT100 0.65 times the Kp, 0.4
    # times the Ki and about the same Kd. Simulated, a 10 °C step finished on
    # the PT100 overshoots 4-50 mK with 45.3/0.5/1000 (1.3-1.4 °C at full
    # gains), 0.3-0.5 °C with 54.5/0.462/464 (1.8-2.0 °C), and settles in
    # 9-16 min.
    STAND_IN_SHARES = (0.65, 0.4, 1.0)
    STALE_S = 5.0           # s without a reading: drive to zero and hold the integral
    STALE_FAULT_S = 60.0    # s without a reading: switch off
    IDLE_PUBLISH_S = 1.0    # s between status events while nothing is stepping

    def __init__(self, fpga, event_queue, temperatures, settings_path: str = SETTINGS_FILE):
        super().__init__(daemon=True, name="tec")
        self.fpga = fpga
        self.event_queue = event_queue
        self._temperatures = temperatures   # () -> newest TemperatureEvent or None
        self._settings_path = settings_path
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

        missing = [r for r in REGISTERS if not fpga.has_register(r)]
        self.available = not missing
        self.reason = None if self.available else f"the bitstream has no {', '.join(missing)} register"
        self._clock = fpga.sample_rate      # Hz, the PWM counter's clock

        self.settings: Settings = load_settings(settings_path)
        self.save_error: str | None = None
        self.mode = "off"                   # off | pid | autotune | fault
        self.fault: str | None = None       # why it switched itself off
        self.message: str | None = None     # the last thing worth telling the operator
        self.output = 0.0                   # %, signed, positive heats
        self._pid = PID()
        self._tune: RelayAutotune | None = None
        self.last_tune: dict | None = None
        self._crystal: tuple[float | None, float | None] = (None, None)   # (timestamp, °C)
        self._check = CrystalCheck()
        self._on_crystal = False                 # the crystal was in use at the last reading
        self._last_ts: float | None = None       # timestamp of the reading last stepped on
        self._last_good: float = time.time()     # when a usable reading last came in
        # (timestamp, PT100 °C, feedback °C, problem); the feedback is what P
        # and I act on: the PT100, the crystal, or the PT100 plus its offset
        self._reading = (None, None, None, "no reading yet")
        self._d_pv: float | None = None          # what the derivative acts on: the crystal, or the PT100
        self._last_publish = 0.0
        self._written: dict[str, int] = {}
        if self.available:
            # A restart must never resume an old drive.
            self._off(force=True)
        else:
            print(f"[TEC] Temperature control unavailable: {self.reason}")

    # ==================================================
    # Thread
    # ==================================================

    def stop(self):
        self._stop_event.set()

    def run(self):
        print("TEC worker started")
        while not self._stop_event.is_set():
            try:
                with self._lock:
                    self._tick(time.time())
            except Exception:
                print(f"[TEC] Controller error:\n{traceback.format_exc()}")
                with self._lock:
                    self._trip("controller error, see the log")
            self._stop_event.wait(self.TICK_S)
        with self._lock:
            self._off()
            self.mode = "off"
        print("TEC worker stopped")

    def _tick(self, now: float):
        ts, p, pv, self._d_pv, problem = self._read(now)
        self._reading = (ts, p, pv, problem)
        self._watch_crystal()
        fresh =(pv is not None and ts != self._last_ts
                 and (self._last_ts is None or ts - self._last_ts >= self.MIN_STEP_S))
        if fresh:
            self._last_good = now
        if self.mode in ("pid", "autotune"):
            if fresh:
                self._step(ts, p, pv, now)
                self._publish(now)
                return
            if now - self._last_good > self.STALE_FAULT_S:
                self._trip(f"no reading for {self.STALE_FAULT_S:g} s ({problem or 'stale'})")
            elif now - self._last_good > self.STALE_S and self.output != 0:
                self._drive(0.0)
                self.message = f"no reading ({problem or 'stale'}): drive held at zero"
        elif fresh:
            self._last_ts = ts
        if now - self._last_publish >= self.IDLE_PUBLISH_S:
            self._publish(now)

    def _uses_crystal(self) -> bool:
        return self.settings.source in (self.CRYSTAL_D, self.CRYSTAL)

    def _watch_crystal(self):
        """React to the loop moving between the crystal and the PT100, and to
        a jump in the crystal's reading."""
        on_crystal = self._uses_crystal() and self._check.in_use
        whole = self.settings.source == self.CRYSTAL
        jumped, self._check.jumped = self._check.jumped, None
        if on_crystal == self._on_crystal:
            if on_crystal and jumped is not None:
                # A mode hop or a false lock: no rate of the temperature.
                self._pid.forget_measurement()
                print(f"[TEC] Crystal reading jumped {jumped:+.2f} °C: derivative restarted")
                if self.mode in ("pid", "autotune"):
                    self.message = (f"crystal reading jumped {jumped:+.2f} °C (mode hop or false lock?): "
                                    f"derivative restarted")
            return
        self._on_crystal = on_crystal
        # The derivative's reading switches between the crystal and the PT100:
        # start it afresh rather than take the switch for a step. P and I carry
        # straight on: on the PT100 either way, or on "Crystal" between the
        # crystal and the PT100 plus their offset, which agree.
        self._pid.forget_measurement()
        if on_crystal or not self._uses_crystal():
            if on_crystal:
                print("[TEC] On the crystal" if whole else "[TEC] Derivative on the crystal")
            if self.message and self.message.startswith("no crystal reading"):
                self.message = None
            return
        why = self._check.dropped
        if whole:
            off = self._check.offset
            instead = (f"the PT100 {off:+.2f} °C" if off is not None
                       else "the PT100 (no offset measured yet)")
            print(f"[TEC] No crystal reading ({why}): on {instead}")
        else:
            instead = None
            print(f"[TEC] No crystal reading ({why}): derivative on the PT100")
        if self.mode == "autotune" and self._tune and not self._tune.approaching and whole:
            # The relay measures the loop on the crystal; the PT100's lag
            # would change the oscillation under it.
            self._tune.error = f"the crystal lost its reading ({why})"
            self._tune_failed()
            return
        if self.mode in ("pid", "autotune"):
            # the status says where the derivative is
            self.message = f"no crystal reading: {why}" + (f"; on {instead}" if instead else "")

    def _step(self, ts: float, p: float, pv: float, now: float):
        """One control step: p is the PT100, pv the feedback P and I act on."""
        dt = min(ts - self._last_ts, self.MAX_DT) if self._last_ts is not None else 0.0
        self._last_ts = ts
        s = self.settings
        # While the crystal has no reading the PT100 stands in: on "PT100 +
        # crystal for D" the derivative acts on it at a share of Kd (see
        # CrystalCheck), on "Crystal" all three at gains for its lag.
        kd = s.kd
        if self._uses_crystal() and not self._on_crystal:
            if s.source == self.CRYSTAL:
                kp_share, ki_share, kd_share = self.STAND_IN_SHARES
                kd = s.kd * kd_share
                s = replace(s, kp=s.kp * kp_share, ki=s.ki * ki_share)
            else:
                kd = s.kd * CrystalCheck.PT100_KD_SHARE
        over = self._over_limit(p)
        if over:
            self._trip(over)
            return
        if self.mode == "autotune" and self._tune.approaching:
            # On the way to the setpoint: the PID drives, and its integral on
            # arrival is the bias the relay swings around.
            out = self._pid.step(s, pv, dt, self._d_pv, kd)
            if abs(s.setpoint - pv) <= self._tune.band:
                self._tune.begin(self._pid.i, ts)
                print(f"[TEC] Autotune: at the setpoint, relay ±{self._tune.d:g} % around {self._tune.bias:+.1f} %")
            else:
                self._tune.check_time(ts)
                if self._tune.error:
                    self._tune_failed()
        elif self.mode == "autotune":
            out = self._tune.step(pv, ts)
            if self._tune.result:
                self._tune_done(self._tune.result)
            elif self._tune.error:
                self._tune_failed()
        else:
            out = self._pid.step(s, pv, dt, self._d_pv, kd)
        if self.message and self.message.startswith("no reading"):
            self.message = None
        self._drive(out)

    def _over_limit(self, p: float) -> str | None:
        """Why the PT100 reading p trips the loop, or None. The PT100 guards the
        limits on every source; the crystal's reading never does: it need not
        be calibrated (on "Crystal" it only has to lie within
        CRYSTAL_MAX_DIFF_C of the PT100 to be used)."""
        s = self.settings
        if not s.t_min <= p <= s.t_max:
            return f"PT100 read {p:.2f} °C, outside the limits {s.t_min:g} to {s.t_max:g} °C"
        return None

    def _tune_failed(self):
        self.message = f"autotune stopped: {self._tune.error}; back on the previous gains"
        print(f"[TEC] {self.message}")
        if not self._tune.approaching:
            self._pid.reset(integral=self._tune.bias)
        self._tune = None
        self.mode = "pid"

    def _tune_done(self, r: dict):
        s = self.settings
        # Three significant figures: the measurement is not good to more, and
        # the settings form stays readable.
        gains = {k: float(f"{min(max(r[k], LIMITS[k][0]), LIMITS[k][1]):.3g}") for k in GAINS}
        # The relay runs on the feedback. On the PT100 it measures what P and
        # I on the PT100 can take, and a derivative on the PT100: with D on
        # the crystal Kd stays, as the crystal leads the PT100 and takes about
        # four times the derivative (see CrystalCheck), which the relay cannot
        # tell. On "Crystal" the relay runs on the crystal and all three count.
        keep_kd = s.source == self.CRYSTAL_D
        taken = {k: v for k, v in gains.items() if not (keep_kd and k == "kd")}
        self.settings = Settings(**{**asdict(s), **taken})
        self.save_error = save_settings(self.settings, self._settings_path)
        self.last_tune = {**r, **gains, "source": s.source, "kd_kept": keep_kd, "finished": time.time()}
        self._pid.reset(integral=r["bias"])
        self._tune = None
        self.mode = "pid"
        self.message = (f"autotune done: Ku {r['ku']:.3g} %/°C, Tu {r['tu']:.0f} s -> "
                        f"Kp {gains['kp']:.3g}, Ki {gains['ki']:.3g}, "
                        + (f"Kd kept at {s.kd:.3g} (on the crystal; the PT100 alone would take "
                           f"{gains['kd']:.3g})" if keep_kd else f"Kd {gains['kd']:.3g}"))
        print(f"[TEC] {self.message}")

    # ==================================================
    # Feedback temperature
    # ==================================================

    def _read(self, now: float) -> tuple[float | None, float | None, float | None, float | None, str | None]:
        """(timestamp, PT100 °C, feedback °C for P and I, °C for the
        derivative, None), or (None, None, None, None, why not). The PT100 is
        required on every source: it guards the limits. With a current crystal
        reading, on "PT100 + crystal for D" it goes to the derivative and on
        "Crystal" to all three, and its timestamp paces the steps (the crystal
        reads ten times a second, the PT100 once). Without one, or on "PT100",
        the PT100 serves; on "Crystal" plus the crystal's offset from it."""
        p_ts, p, problem = self._sensor("pt100", now)
        if p is None:
            return None, None, None, None, f"PT100: {problem}"
        if not self._uses_crystal():
            return p_ts, p, p, p, None
        whole = self.settings.source == self.CRYSTAL
        c_ts, c = self._crystal
        c_problem = None
        if c is None or c_ts is None:
            c_problem = "crystal temperature not solved (both modes locked?)"
        elif now - c_ts > self.CRYSTAL_MAX_AGE:
            c_problem = "no current crystal temperature"
        elif whole and abs(c - p) > self.CRYSTAL_MAX_DIFF_C:
            c_problem = (f"the crystal reads {c:.2f} °C, {c - p:+.1f} °C from the PT100 "
                         f"(mode hop, or a profile of another crystal?)")
        if c_problem:
            c_ts = c = None
        if self._check.update(p, c_ts, c, c_problem):
            return c_ts, p, (c if whole else p), c, None
        if whole:
            return p_ts, p, p + (self._check.offset or 0.0), p, None
        return p_ts, p, p, p, None

    def _sensor(self, key: str, now: float):
        reading = self._temperatures()
        if (reading is None or not reading.available or reading.timestamp is None
                or now - reading.timestamp > self.SENSOR_MAX_AGE):
            return None, None, "no current sensor reading"
        sensor = next((x for x in reading.sensors if x["key"] == key), None)
        if sensor is None:
            return None, None, f"no sensor {key}"
        if sensor["temperature"] is None or sensor["faults"]:
            return None, None, ", ".join(sensor["faults"]) or "no temperature"
        return reading.timestamp, float(sensor["temperature"]), None

    def feed_crystal(self, timestamp: float | None, temperature: float | None):
        """The crystal's absolute temperature, from the server's event loop; None
        while the modes are not both locked. No lock needed: one tuple, replaced whole."""
        self._crystal = (timestamp, temperature)

    # ==================================================
    # Registers
    # ==================================================

    def _drive(self, out: float):
        s = self.settings
        step, thresh, direction = pwm_words(self._clock, s.pwm_freq, out, s.heat_dir)
        self._write("PWM_freq", step)
        self._write("PWM_dir", direction)
        self._write("PWM_thresh", thresh)
        self._write("PWM_en", 1)
        self.output = out

    def _off(self, force: bool = False):
        """Bridge off: everything open. Enable first, so nothing is driven while
        the rest changes."""
        self.output = 0.0
        if not self.available:
            return
        try:
            self._write("PWM_en", 0, force)
            self._write("PWM_thresh", 0, force)
        except Exception as e:
            print(f"[TEC] Could not switch the bridge off: {e}")

    def _write(self, name: str, value: int, force: bool = False):
        if force or self._written.get(name) != value:
            self.fpga.write_register(name, int(value))
            self._written[name] = value

    def _trip(self, reason: str):
        self._off()
        self._tune = None
        self.mode = "fault"
        self.fault = reason
        self.message = None
        print(f"[TEC] Switched off: {reason}")
        self._publish(time.time())

    # ==================================================
    # Status
    # ==================================================

    def _status(self, now: float) -> dict:
        ts, p, pv, problem = self._reading
        s = self.settings
        if s.source != self.CRYSTAL:
            on = "pt100"
        else:
            on = "crystal" if self._on_crystal else "pt100_offset"
        return {
            "available": self.available, "reason": self.reason,
            "enabled": self.mode in ("pid", "autotune"), "mode": self.mode,
            "fault": self.fault, "message": self.message, "save_error": self.save_error,
            "source": s.source, "source_name": SOURCES[s.source],
            # the PT100, and what P and I act on (the setpoint's scale)
            "temperature": p, "feedback": pv, "reading_problem": problem,
            "setpoint": s.setpoint, "output": self.output,
            "p": self._pid.p, "i": self._pid.i, "d": self._pid.d,
            # With the crystal in the loop: whether it is in use (and why not),
            # its newest reading, how it moves against the PT100, its offset.
            "crystal": self._check.status() if self._uses_crystal() else None,
            "on": on,   # P and I: pt100 | crystal | pt100_offset (the PT100 standing in on "Crystal")
            "d_on": "crystal" if self._on_crystal else "pt100",
            "registers": dict(self._written),
            "autotune": self._tune.progress(now) if self._tune else None,
            "last_tune": self.last_tune,
            "timestamp": now,
        }

    def _publish(self, now: float):
        self._last_publish = now
        self.event_queue.put(TecStatusEvent(status=self._status(now)))

    def status(self) -> dict:
        with self._lock:
            return self._status(time.time())

    def log_values(self) -> tuple[bool, float, float] | None:
        """(loop on, setpoint °C, drive %) for the run log, or None without
        the PWM registers. Read without the lock: the QCM worker asks at the
        log rate and must never wait on the TEC loop, and each value is one
        attribute replaced whole, so a row is at worst one step behind."""
        if not self.available:
            return None
        return self.mode in ("pid", "autotune"), self.settings.setpoint, self.output

    def contents(self) -> dict:
        """Settings, status and what the settings may be, for GET /tec."""
        with self._lock:
            return {"settings": asdict(self.settings), "status": self._status(time.time()),
                    "sources": SOURCES, "rules": {k: v[0] for k, v in RULES.items()},
                    "limits": LIMITS}

    # ==================================================
    # Commands (REST handlers)
    # ==================================================

    def update_settings(self, **changes) -> dict:
        """Change any of the settings; None leaves one as it is. Raises
        ValueError, changing nothing, if a value is out of range. Takes effect
        from the next step, without resetting the loop."""
        with self._lock:
            updated = validated(asdict(self.settings), changes)
            if updated["source"] != self.settings.source:
                self._pid.forget_measurement()   # the new reading is not a step in the old one
                self._check.reset()              # the crystal's ratio is measured afresh when chosen again
            self.settings = Settings(**updated)
            self.save_error = save_settings(self.settings, self._settings_path)
            if self.mode in ("pid", "autotune") and self.output != 0:
                self._drive(self.output)   # a new frequency or heating direction at once
            self._publish(time.time())
            return asdict(self.settings)

    def set_enabled(self, enabled: bool):
        with self._lock:
            if enabled:
                if not self.available:
                    raise RuntimeError(self.reason)
                if self.mode not in ("pid", "autotune"):
                    self._pid.reset()
                    self._last_ts = None
                    self._last_good = time.time()
                    self.mode = "pid"
                    self.fault = None
                    self.message = None
                    print(f"[TEC] On: holding {self.settings.setpoint:g} °C on {SOURCES[self.settings.source]}")
            else:
                if self.mode != "off":
                    print("[TEC] Off")
                self._off()
                self._tune = None
                self.mode = "off"
                self.fault = None
                self.message = None
            self._publish(time.time())

    def start_autotune(self):
        with self._lock:
            if not self.available:
                raise RuntimeError(self.reason)
            ts, _, pv, _, problem = self._read(time.time())
            if pv is None:
                raise RuntimeError(f"no feedback temperature: {problem}")
            if self.mode == "autotune":
                return
            if self.settings.source == self.CRYSTAL and not self._check.in_use:
                raise RuntimeError(f"no crystal reading ({self._check.dropped}): the autotune on "
                                   f"\"Crystal\" runs on the crystal and needs both modes locked")
            if self.mode != "pid":
                self._pid.reset()
                self._last_ts = None
            self._last_good = time.time()
            s = self.settings
            far = abs(s.setpoint - pv) > max(5 * s.at_hysteresis, 0.3)
            self._tune = RelayAutotune(s, self._pid.i, ts, approach=far)
            self.mode = "autotune"
            self.fault = None
            self.message = None
            if far:
                print(f"[TEC] Autotune started: first to {s.setpoint:g} °C on the PID")
            else:
                print(f"[TEC] Autotune started at {s.setpoint:g} °C, relay ±{self._tune.d:g} % "
                      f"around {self._tune.bias:+.1f} %")
            self._publish(time.time())

    def abort_autotune(self):
        with self._lock:
            if self.mode != "autotune":
                return
            if not self._tune.approaching:
                self._pid.reset(integral=self._tune.bias)
            self._tune = None
            self.mode = "pid"
            self.message = "autotune aborted; back on the previous gains"
            print(f"[TEC] {self.message}")
            self._publish(time.time())

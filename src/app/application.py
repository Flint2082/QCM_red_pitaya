# Responsible for:
#
# Orchestration
# State updates
# Interpreting worker events and forwarding them up to the API layer
# Receiving commands from the API layer and forwarding them down to the worker
# Job tracking and coordination logic

import queue
import threading
import time

import messaging.api_command as ac
import messaging.api_event as ae
import messaging.worker_command as wc
import messaging.worker_event as we
from messaging.defines import WorkerState

_STATE_MAP = {
    WorkerState.IDLE:        "IDLE",
    WorkerState.LOCKING:     "LOCKING",
    WorkerState.MEASURING:   "IDLE",      # RUNNING while the run log is open, see _api_state
    WorkerState.SWEEPING:    "SWEEPING",
    WorkerState.CALIBRATING: "IDLE",
    WorkerState.CAP_ADJUST:  "CAP_ADJUST",
}


def _api_state(event) -> str:
    """The state as the REST API, the GUI and the PLC have always read it:
    RUNNING means a run is being logged and IDLE that none is, whether or not
    the sensor is measuring meanwhile (StateEvent.measuring says that)."""
    if event.recording and event.state == WorkerState.MEASURING:
        return "RUNNING"
    return _STATE_MAP.get(event.state, "IDLE")


class Application(threading.Thread):
    def __init__(
        self,
        # Queues facing the worker (below)
        worker_command_queue: queue.Queue,
        worker_event_queue: queue.Queue,
        # Queues facing the REST API layer (above)
        api_command_queue: queue.Queue,
        api_event_queue: queue.Queue,
        # Queues facing the OPC-UA bridge (optional)
        opc_command_queue: queue.Queue | None = None,
        opc_event_queue:   queue.Queue | None = None,
        opc_status_queue:  queue.Queue | None = None,
        # Readings from the temperature worker (optional)
        temperature_queue: queue.Queue | None = None,
        # Status of the TEC temperature loop (optional)
        tec_queue: queue.Queue | None = None,

        system_state=None,
    ):
        super().__init__(daemon=True, name="application")

        self.worker_command_queue = worker_command_queue
        self.worker_event_queue = worker_event_queue
        self._command_queues: list[queue.Queue] = [q for q in (api_command_queue, opc_command_queue) if q]
        self._event_queues:   list[queue.Queue] = [q for q in (api_event_queue,   opc_event_queue)   if q]
        self._opc_status_queue: queue.Queue | None = opc_status_queue
        self._temperature_queue: queue.Queue | None = temperature_queue
        self._tec_queue: queue.Queue | None = tec_queue
        self.system_state = system_state
        self.running = True

    def stop(self):
        self.running = False

    def _emit(self, event):
        for q in self._event_queues:
            q.put(event)

    # --------------------------------------------------
    # Main loop
    # --------------------------------------------------

    def run(self):
        import traceback
        print("Application started")

        while self.running:
            try:
                did_work = self._process_api_commands()
                did_work |= self._process_worker_events()
                did_work |= self._process_opc_status()
                did_work |= self._process_temperatures()
                # Sleep briefly when idle — without this the loop busy-spins at
                # 100% CPU, starving the worker and the uvicorn event loop (GIL
                # contention), which makes the UI laggy and drops WebSockets.
                if not did_work:
                    time.sleep(0.005)
            except Exception:
                print(f"[Application] Unhandled exception:\n{traceback.format_exc()}")

        print("Application stopped")

    # --------------------------------------------------
    # Inbound: OPC status events → forward to REST/WS clients
    # --------------------------------------------------

    def _process_opc_status(self) -> bool:
        if self._opc_status_queue is None:
            return False
        did_work = False
        try:
            while True:
                self._emit(self._opc_status_queue.get_nowait())
                did_work = True
        except queue.Empty:
            pass
        return did_work

    # --------------------------------------------------
    # Inbound: temperature readings and TEC status → forward to REST/WS clients
    # --------------------------------------------------

    def _process_temperatures(self) -> bool:
        did_work = False
        for q in (self._temperature_queue, self._tec_queue):
            if q is None:
                continue
            try:
                while True:
                    self._emit(q.get_nowait())
                    did_work = True
            except queue.Empty:
                pass
        return did_work

    # --------------------------------------------------
    # Inbound: commands from API → forward to worker
    # --------------------------------------------------

    def _process_api_commands(self) -> bool:
        did_work = False
        for q in self._command_queues:
            try:
                while True:
                    self._handle_api_command(q.get_nowait())
                    did_work = True
            except queue.Empty:
                pass
        return did_work

    def _handle_api_command(self, command):
        """
        Translate API-layer commands into worker commands.
        Add any orchestration logic here before forwarding.
        """
        if isinstance(command, ac.StartMeasurementCommand):
            self.worker_command_queue.put(wc.StartMeasurementCommand(
                ambient_temp=command.ambient_temp, mat_dens=command.mat_dens, z_ratio=command.z_ratio,
                t_start_source=command.t_start_source, zero=command.zero, material=command.material))
        elif isinstance(command, ac.ZeroCommand):
            self.worker_command_queue.put(wc.ZeroCommand(
                ambient_temp=command.ambient_temp, mat_dens=command.mat_dens, z_ratio=command.z_ratio,
                t_start_source=command.t_start_source, material=command.material))
        elif isinstance(command, ac.SetReferenceParamsCommand):
            self.worker_command_queue.put(wc.SetReferenceParamsCommand(
                ambient_temp=command.ambient_temp, mat_dens=command.mat_dens, z_ratio=command.z_ratio,
                t_start_source=command.t_start_source, material=command.material))
        elif isinstance(command, ac.StopMeasurementCommand):
            self.worker_command_queue.put(wc.StopMeasurementCommand())
        elif isinstance(command, ac.RetryRunLogCommand):
            self.worker_command_queue.put(wc.RetryRunLogCommand())
        elif isinstance(command, ac.StartupPLLCommand):
            self.worker_command_queue.put(wc.StartupPLLCommand(command.start_freq_mass, command.start_freq_temp))
        elif isinstance(command, ac.StartSweepCommand):
            self.worker_command_queue.put(wc.StartSweepCommand(command.oscillator_idx, command.start_freq, command.stop_freq, command.step_size, command.settle_time))
        elif isinstance(command, ac.AbortSweepCommand):
            self.worker_command_queue.put(wc.AbortSweepCommand())
        elif isinstance(command, ac.StartAutoSetCommand):
            self.worker_command_queue.put(wc.StartAutoSetCommand(
                command.start_freq, command.stop_freq, command.step_size, command.ratio,
                command.span, command.b_step, command.settle_time, command.pick,
                command.pick_min_ratio, command.null))
        elif isinstance(command, ac.StartRefNullCommand):
            self.worker_command_queue.put(wc.StartRefNullCommand(
                command.freq_mass, command.freq_temp, command.span, command.b_step, command.settle_time))
        elif isinstance(command, ac.SetRefGainCommand):
            self.worker_command_queue.put(wc.SetRefGainCommand(command.gain))
        elif isinstance(command, ac.SetFrequencyCommand):
            self.worker_command_queue.put(wc.SetFrequencyCommand(command.oscillator_idx, command.frequency))
        elif isinstance(command, ac.SetIntegratorGainCommand):
            self.worker_command_queue.put(wc.SetIntegratorGainCommand(command.oscillator_idx, command.gain))
        elif isinstance(command, ac.SetInvertedCommand):
            self.worker_command_queue.put(wc.SetInvertedCommand(command.oscillator_idx, command.inverted))
        elif isinstance(command, ac.SetLPFFreqCommand):
            self.worker_command_queue.put(wc.SetLPFFreqCommand(command.oscillator_idx, command.freq))
        elif isinstance(command, ac.SetAGCCommand):
            self.worker_command_queue.put(wc.SetAGCCommand(
                command.oscillator_idx, command.enabled, command.manual_gain, command.target_amp))
        elif isinstance(command, ac.SetOutputModeCommand):
            self.worker_command_queue.put(wc.SetOutputModeCommand(command.mode))
        elif isinstance(command, ac.SetLockDetectCommand):
            self.worker_command_queue.put(wc.SetLockDetectCommand(command.phase_tolerance, command.phase_std))
        elif isinstance(command, ac.SetAutoRelockCommand):
            self.worker_command_queue.put(wc.SetAutoRelockCommand(command.enabled))
        elif isinstance(command, ac.SetTempHoldCommand):
            self.worker_command_queue.put(wc.SetTempHoldCommand(command.enabled))
        elif isinstance(command, ac.SetMeasurementModeCommand):
            self.worker_command_queue.put(wc.SetMeasurementModeCommand(command.compensated))
        elif isinstance(command, ac.SetFreqTrackingCommand):
            self.worker_command_queue.put(wc.SetFreqTrackingCommand(command.enabled, command.interval))
        elif isinstance(command, ac.SetClockCorrectionCommand):
            self.worker_command_queue.put(wc.SetClockCorrectionCommand(command.tempco_ppm, command.lag_s))
        elif isinstance(command, ac.SetTargetThicknessCommand):
            self.worker_command_queue.put(wc.SetTargetThicknessCommand(command.target))
        elif isinstance(command, ac.SetRateWindowCommand):
            self.worker_command_queue.put(wc.SetRateWindowCommand(command.window))
        elif isinstance(command, ac.SetAcquisitionCommand):
            self.worker_command_queue.put(wc.SetAcquisitionCommand(
                command.sample_rate, command.publish_rate, command.log_rate))
        elif isinstance(command, ac.SetStorageReclaimCommand):
            self.worker_command_queue.put(wc.SetStorageReclaimCommand(
                command.prune_old_runs, command.trim_current_run))
        elif isinstance(command, ac.SetSensorParamsCommand):
            self.worker_command_queue.put(wc.SetSensorParamsCommand(command.mass_sensitivity, command.sens_area, command.freq_virgin, command.tooling_ratio))
        elif isinstance(command, ac.StartCapAdjustCommand):
            self.worker_command_queue.put(wc.StartCapAdjustCommand(command.freq_mass, command.freq_temp))
        elif isinstance(command, ac.StopCapAdjustCommand):
            self.worker_command_queue.put(wc.StopCapAdjustCommand())
        elif isinstance(command, ac.StepClockCommand):
            # The same Event and dict: the server waits on them for the worker's answer.
            self.worker_command_queue.put(wc.StepClockCommand(
                command.target, command.requested_mono, command.done, command.result))
        elif isinstance(command, ac.SetCoefficientsCommand):
            self.worker_command_queue.put(wc.SetCoefficientsCommand(
                command.fM_0, command.fM_1, command.fM_2, command.fM_3,
                command.fT_0, command.fT_1, command.fT_2, command.fT_3,
            ))

        else:
            print(f"[Application] Unknown command type: {type(command)}")

    # --------------------------------------------------
    # Inbound: events from worker → forward to API layer
    # --------------------------------------------------

    def _process_worker_events(self) -> bool:
        did_work = False
        try:
            while True:
                event = self.worker_event_queue.get_nowait()
                self._handle_worker_event(event)
                did_work = True
        except queue.Empty:
            pass
        return did_work

    def _handle_worker_event(self, event):
        """
        React to worker events, update system state, then forward up to the API layer.
        Add any business logic here before forwarding.
        """
        if isinstance(event, we.StateEvent):
            self._emit(ae.StateEvent(state=_api_state(event),
                                     measuring=event.state == WorkerState.MEASURING))

        elif isinstance(event, we.ZeroEvent):
            self._emit(ae.ZeroEvent(auto=event.auto, compensated=event.compensated,
                                    t_start=event.t_start, t_source=event.t_source))

        elif isinstance(event, we.DepositEvent):
            self._emit(ae.DepositEvent(
                id=event.id, material=event.material, mat_dens=event.mat_dens,
                z_ratio=event.z_ratio, start=event.start, end=event.end,
                thickness_nm=event.thickness_nm, f_start=event.f_start, f_end=event.f_end,
                compensated=event.compensated, open=event.open))

        elif isinstance(event, we.SweepPointEvent):
            self._emit(ae.SweepPointEvent(
                frequency=event.frequency, amplitude=event.amplitude, phase=event.phase))

        elif isinstance(event, we.SweepCompleteEvent):
            self._emit(ae.SweepCompleteEvent(name=event.name))

        elif isinstance(event, we.AutoSetProgressEvent):
            self._emit(ae.AutoSetProgressEvent(
                stage=event.stage, message=event.message, oscillator_idx=event.oscillator_idx,
                new_trace=event.new_trace, points=event.points, tick=event.tick,
                step=event.step, steps=event.steps, progress=event.progress, eta=event.eta))

        elif isinstance(event, we.AutoSetResultEvent):
            what = "NULL REFERENCE" if event.kind == "null" else "AUTO-CONFIG"
            print(f"[Application] {what} {'done' if event.ok else 'failed'}: {event.message}")
            self._emit(ae.AutoSetResultEvent(
                ok=event.ok, message=event.message, kind=event.kind,
                freq_mass=event.freq_mass, freq_temp=event.freq_temp,
                strength_mass=event.strength_mass, strength_temp=event.strength_temp,
                modes=list(event.modes), ref_gain=event.ref_gain,
                ref_gain_limited=event.ref_gain_limited,
                leftover_lock=event.leftover_lock, leftover_total=event.leftover_total))

        elif isinstance(event, we.MeasurementEvent):
            if self.system_state:
                self.system_state.update(event)
            self._emit(ae.MeasurementEvent(data=event.data))

        elif isinstance(event, we.TelemetryEvent):
            self._emit(ae.TelemetryEvent(data=event.data))

        elif isinstance(event, we.LockFailedEvent):
            print("[Application] PLL lock failed")
            self._emit(ae.LockFailedEvent(
                reason=event.reason, freq_mass=event.freq_mass, freq_temp=event.freq_temp,
                message=event.message, mass=event.mass, temp=event.temp))

        elif isinstance(event, we.LockStatusEvent):
            self._emit(ae.LockStatusEvent(
                lock_mass=event.lock_mass, lock_temp=event.lock_temp,
                quality_mass=event.quality_mass, quality_temp=event.quality_temp,
                parked_mass=event.parked_mass, parked_temp=event.parked_temp,
                sample_rate=event.sample_rate))

        elif isinstance(event, we.CapAdjustEvent):
            self._emit(ae.CapAdjustEvent(
                amp_mass=event.amp_mass, amp_temp=event.amp_temp,
                gain_mass=event.gain_mass, gain_temp=event.gain_temp))

        elif isinstance(event, we.StartFreqAutoUpdatedEvent):
            print(f"[Application] Auto-updated start freqs ({event.source}): "
                  f"mass={event.freq_mass:.0f} Hz, temp={event.freq_temp:.0f} Hz")
            self._emit(ae.StartFreqAutoUpdatedEvent(
                freq_mass=event.freq_mass, freq_temp=event.freq_temp, source=event.source))

        elif isinstance(event, we.RunLogStartedEvent):
            self._emit(ae.RunLogStartedEvent(name=event.name))

        elif isinstance(event, we.TargetReachedEvent):
            if event.reached:
                print(f"[Application] Target thickness reached: {event.thickness:.3f} / {event.target:.3f} nm")
            self._emit(ae.TargetReachedEvent(
                reached=event.reached, thickness=event.thickness, target=event.target))

        elif isinstance(event, we.StorageReclaimedEvent):
            print(f"[Application] Storage reclaim: {event.summary}")
            self._emit(ae.StorageReclaimedEvent(
                summary=event.summary, free_bytes=event.free_bytes))

        elif isinstance(event, we.RunLogFailedEvent):
            print(f"[Application] Run log unavailable: {event.reason}")
            self._emit(ae.RunLogFailedEvent(reason=event.reason))

        elif isinstance(event, we.ErrorEvent):
            print(f"[Application] Worker error: {event.message}")
            self._emit(ae.ErrorEvent(event.message))


# Changelog

Notable changes to the instrument software, the FPGA design and the PC tools.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [semantic versioning](https://semver.org/) as described in
[src/README.md](src/README.md#versions). The circuit boards have their own
versions and change log in [Hardware/README.md](Hardware/README.md).

## [Unreleased]

### Changed

- The CALIBRATE tab is laid out like MAIN: the two live frequencies above each
  other on one time axis, the two cubics side by side below them, and all the
  controls in a panel on the right.
- The plots on MONITOR share one time axis, and so do the live ones on
  CALIBRATE, with the scroll-back, zoom, time bar and crosshair of MAIN. Their
  window is set in time instead of in points.

## [1.2.0] - 2026-12-22

### Added

- **Update from the web UI.** The Pitaya has no internet, so the browser
  carries the update: the page finds a new release on GitHub, shows **UPDATE**
  in the header, and on **INSTALL** downloads it through the PC and hands it to
  the Pitaya, which checks it, merges it and restarts onto it. A release that
  does not start is rolled back automatically; **ROLL BACK** goes back by hand.
  **INSTALL FROM FILE** takes a `.bundle` on a PC without internet.
- `tools/make_update_bundles.py` and the release workflow that publishes the
  bundles on GitHub Pages and attaches them to each release.
- Scroll-back on the MAIN plots: wheel through time, zoom, a time bar, and a
  crosshair that shows the values at that time. **LIVE** returns to the present.
- The AUTO-CONFIG and NULL REFERENCE buttons show the step and the percentage
  done, and abort the run when clicked.
- When a lock fails, the dialog says why (never pulled in, or too noisy) and
  suggests what to do.

### Changed

- The software version is named from release tags only (`vX.Y.Z`), and a commit
  that leaves the firmware as the release had it keeps the release's name.
- The MAIN tab is redesigned: one to three stacked plots on one time axis, each
  with its own choice of signal, and the controls in a panel on the right.
- ZERO leaves a mark in the plots instead of clearing them.
- Thickness shows in pm below 1 nm. The run CSV and the target field stay in nm.
- The LOGS tab has levels, sources, filters and search, and shows the last 1500
  lines on connecting. It now also reports locks lost and found again, and why a
  lock failed.
- Tab order: CALIBRATE and TEMP SENSORS after ANALYSIS, SETTINGS and LOGS on
  the right.

### Fixed

- The front-panel LEDs light in the documented order: the V2 board swaps LED 1
  with 2 and LED 3 with 4, which the software now corrects.
- APPLY no longer fails with "Save failed: No such file or directory" when
  several settings are saved at once, which could also have damaged the settings
  file.

## [1.1.0] - 2026-12-10

### Added

- **AUTO-SET** finds the mass and temperature modes, nulls the reference gain
  and locks, from one button next to GET LOCK.
- Software null of the cable capacitance, with a gain on the reference input
  (`ref_gain`).
- Peltier (TEC) temperature control through the FPGA PWM, with a relay
  autotuner and a PID loop on the PT100 that can take its D term from the
  crystal.
- Automatic calibration sequence on the TEC, including a hot soak for break-in,
  settle detection with drift limits, and recording of the points.
- T start can be taken from a thermometer or from the crystal itself.
- Board clock correction: both frequencies are corrected for the Pitaya's
  oscillator drift, using the lagged Zynq die temperature (off by default).
- The temperature mode can be aimed by its ratio to the mass mode.
- LTC2986 temperature sensors of the V2 board, and the Zynq die temperature, on
  a TEMP SENSORS tab and in the run log.
- Deposition rate on the MAIN tab, in the run log and in `csv_plotter`, shown in
  pm/s or nm/s.
- Material library with Z-match per crystal cut, and a material log per
  crystal.
- Settable sample rate, 100 Hz by default, apart from the display and log rates.
- Status LEDs on the front panel.
- An Off output mode that holds the analog output at 0 Hz.
- The GUI sets the Pitaya's clock, which has no RTC and no NTP on an isolated
  network.
- The web UI also answers on port 80.
- `GET /version` and the UI header report the running software commit and the
  bitstream.
- PC tools: calibration archive and per-session summary (`cal_archive.py`,
  `cal_summary.py`), a TEC simulator on a measured thermal model of the holder,
  noise recording and reports (`noise_rec.py`, `noise_report.py`), and Simulink
  models of the TEC holder and loop.
- `git diff` shows Altium schematic and PCB changes as text
  (`tools/altium_text.py`).

### Changed

- The sensor measures whenever the mass mode is locked. START and STOP now only
  start and stop the log, and ZERO sets the reference on its own. For scripts:
  `start_measurement()` still zeroes first by default, but `stop_measurement()`
  only closes the log and the measurement carries on.
- `start_measurement()` without `mat_dens` and `z_ratio` uses the material
  selected on the instrument, instead of assuming gold with z = 1.
- New run CSV columns: deposition rates after `thickness_uncomp_nm`, and the
  temperature sensors, `clock_ppm` and the TEC state before `event_type`. No
  column was removed or renamed, but scripts that read columns by position
  rather than by header name need updating.
- ZERO keeps the current temperature instead of reading T start again.
- The settings page puts the everyday settings on one page behind an ADVANCED
  switch. Crystal, material and target thickness are on MAIN.
- On start-up the service locks on the stored start frequencies, without
  blocking.
- The OPC-UA bridge to the PLC is off by default.
- FPGA: the NCO frequency word carries 16 fractional bits instead of 10, and
  the software reads the wider frequency registers.

### Fixed

- The web UI loads on Chromium and Edge older than version 80.
- Tab switches and long chart windows are fast again.
- Drag-to-zoom stays on its own chart and can follow live data.
- The Pitaya's hardware watchdog is raised from 5 s to 60 s, so a slow
  `systemctl` call no longer resets the board.
- Reading the Zynq die temperature no longer puts 1 Hz dips in the frequencies.
- LTC2986: the sense resistor is 1 kΩ, the device is `/dev/spidev2.0`, and the
  cold junction is no longer flagged as under range at room temperature.
- No automatic calibration point is taken while the crystal is leaving a
  plateau.

## [1.0.0] - 2026-10-19

The instrument as it was in use before the software reported its own version:
dual-mode PLL on the FPGA, temperature-compensated thickness from the cubic
crystal model, run logging, web UI, Python client and OPC-UA bridge to the PLC.

[Unreleased]: https://github.com/Flint2082/QCM_red_pitaya/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/Flint2082/QCM_red_pitaya/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Flint2082/QCM_red_pitaya/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Flint2082/QCM_red_pitaya/releases/tag/v1.0.0

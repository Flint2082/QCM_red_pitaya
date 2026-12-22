# Red Pitaya QCM Control Software

## Setup

Connect to the Red Pitaya over SSH. The default username and password are both
`root`.

```bash
ssh root@<red_pitaya_ip_address>
```

Make sure the Red Pitaya is connected to the internet (see the
[Red Pitaya networking docs][RP_internet]). The board needs internet for this
install only, to fetch its Python dependencies. After that, neither the board
nor the PCs controlling it need internet again; see
[Without internet](#without-internet).

[RP_internet]: https://redpitaya.readthedocs.io/en/latest/networking/ethernet.html

Clone this repository on the Red Pitaya:

```bash
git clone https://github.com/Flint2082/QCM_red_pitaya.git
```

Create a venv and install the dependencies. numpy has no wheel for this
platform, so rather than building it from source the venv uses the one from the
system package manager:

```bash
cd QCM_red_pitaya
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

## Run on boot (systemd)

To have the control software start automatically on every boot, install the
provided systemd unit ([`deploy/qcm.service`](../deploy/qcm.service)):

```bash
cp /root/QCM_red_pitaya/deploy/qcm.service /etc/systemd/system/qcm.service
systemctl daemon-reload
systemctl enable --now qcm.service     # start now AND on every boot
```

Useful commands:

```bash
systemctl status qcm        # is it running?
journalctl -u qcm -f        # live logs
systemctl restart qcm       # restart after a code update
systemctl stop qcm          # stop (e.g. to run manually / in --dev)
systemctl disable qcm       # stop launching on boot
```

The unit assumes the repo is at `/root/QCM_red_pitaya` with the venv at
`.venv`. If your paths differ, edit `WorkingDirectory` and `ExecStart` in the
unit accordingly. It runs as `root` (required for `/dev/mem` and the FPGA
bitstream load), waits for the network, and restarts automatically if the
process exits.

### Open the interface at the plain address

The server listens on port 8000 and, when it is free, on port 80, so
`http://rp-f0ea58.local/` opens the interface too. On a stock Red Pitaya OS,
port 80 belongs to its own web interface (`redpitaya_nginx`), and the server
then logs `Port 80 not available` and stays on 8000 alone. That web interface
is worth switching off on an instrument anyway: starting one of its apps loads
that app's bitstream and stops the measurement.

On rp-f0ea58 (24 Nov 2026) these were disabled, together with other Red Pitaya
OS extras the QCM does not use:

- the RP web interface (`redpitaya_nginx`, `sockproc`)
- `jupyter`, `shellinabox`, `ntp`
- WiFi (`wpa_supplicant`, `hostapd@wlan0`, `wireless-mode-*`)
- the apt, motd, fstrim, dpkg-db-backup and e2scrub timers

To do the same on another box:

1. Delete the units' links under `/etc/systemd/system/*.wants/`. For
   shellinabox, which is a SysV script, rename `S01shellinabox` to
   `K01shellinabox` in `/etc/rc[2-5].d`.
2. Stop the units with `systemctl stop`, or reboot.

Avoid `systemctl list-unit-files`, `disable` and `daemon-reload` while
measuring: they keep PID 1 busy for seconds, and with the stock 5 s hardware
watchdog that reset the Pitaya (see below). The device keeps a restore script
at `/root/restore_services_2026-11-24.sh`.

### Hardware watchdog

Red Pitaya OS sets systemd's hardware watchdog to 5 s (`RuntimeWatchdogSec=5s`
in `/etc/systemd/system.conf`). That is too short for this board: answering
`systemctl list-unit-files` costs PID 1 about 5 s of CPU on the Zynq, and it
cannot pet the watchdog meanwhile. On 24 Nov 2026 this reset rp-f0ea58 three
times. Install the drop-in that raises the timeout to 60 s, then reboot while
nothing is measuring:

```bash
mkdir -p /etc/systemd/system.conf.d
cp /root/QCM_red_pitaya/deploy/90-qcm-watchdog.conf /etc/systemd/system.conf.d/
systemctl reboot
journalctl -b | grep 'hardware watchdog'   # after the boot: "Set hardware watchdog to 1min."
```

The trade-off is that a box that really hangs now takes up to 60 s, instead of
5 s, to reboot itself. rp-f0ea58 has had the drop-in since 24 Nov 2026.

### What a start does

On every start the service writes the saved settings to the FPGA, applies the
active crystal profile, and then locks the PLLs on that profile's start
frequencies, exactly as GET LOCK does. In uncompensated mode only the mass mode
is locked, and a mode whose start frequency is 0 Hz stays parked. Once the mass
mode is locked the instrument measures straight away (see below). If the lock
fails, it waits in IDLE for a GET LOCK.

### Where the temperature mode is aimed

infi2439-type crystals have two temperature modes 3.3–6 kHz apart in the B
region. The PLL locks to a resonance inside its 4096 Hz capture window around
the start frequency, and when both modes are inside it usually takes the higher
one. A stale temperature start frequency therefore catches the wrong mode: on
13 Nov 2026 a profile's 6568.3 kHz, applied with the crystal at 31 °C, put a
whole calibration run on the upper mode.

So by default (**Settings → Crystal → Temp Lock Aim → Ratio to mass**, or
`POST /settings/lock_aim?mode=ratio&temperature=25`) GET LOCK, the boot lock,
the PLC's lock and the capacitor adjustment start the temperature mode at the
**mass mode's start frequency times the active calibration's fT/fM at the Aim
Temperature** (`aim_ratio` in `processing/TempCompAlgorithm.py`), and that
becomes the temperature start frequency:

- film lowers both modes by the same fraction, so the aim follows a deposition
  and only the mass start frequency has to be right;
- it needs no thermometer, which the production units will not have;
- it comes from the calibration, so it can only point at the mode the profile
  was calibrated on.

Temperature does change the ratio: the lower mode moves 8 kHz from 12 to 65 °C
while the mass mode moves 0.2 kHz. Worked out from the 13 Nov and 2 Nov
calibration curves, with the higher mode winning whenever both are in the
window, a lower-mode profile aimed at 25 °C catches the lower mode from 2 to
34 °C, aimed at 30 °C from 12 to 40 °C, aimed at 40 °C from 27 to 51 °C. The
band reaches much further below the aim temperature than above it (a warmer
crystal brings the upper mode into the window), so set the aim temperature a
few degrees above where the crystal usually is at lock time. The automatic re-lock
is not aimed: it goes back to where the lock was last good, which is right in
the middle of a run whatever the crystal's temperature. **Fixed** starts at the
temperature start frequency as typed, as before; 0 Hz parks the mode either way.
Without usable calibration constants (`fM_0`, `fT_0`) the aim falls back to the
typed frequency and says so in the log.

The start frequencies follow the lock (frequency tracking, and the update at
the end of a run) only once a lock attempt has aimed the loops. From power-up
until then, the NCOs run from 0 Hz and their phase can pass the lock test, and
a fresh start used to overwrite the start frequencies with 0 Hz that way. A
sweep or a capacitor adjustment also leaves the loops open, so tracking stops
after either one until the next lock.

## Measuring, logging and ZERO

The sensor measures all the time: from the moment the mass mode is locked, every
sample's thickness, rate and temperature are worked out and shown, whether or
not anything is being logged. **START LOG** and **STOP LOG** only open and close
the run log. Everything that used to run only during a run now runs whenever
the instrument measures:

- **The capture windows follow the locked frequencies.** They used to stay put
  outside a run, so a calibration walked the B-mode (about −106 Hz/°C, −221 at
  64 °C) out of its ±2 kHz window and lost the lock.
- **Automatic re-lock** when the mass mode is lost. A failed automatic attempt
  raises no LOCK FAILED dialog and is retried every 30 s.
- **The drive-gain servo and frequency tracking**, as before.

What is shown depends on the locks:

- mass mode not locked: no thickness, rate or temperature, on the page, to the
  PLC or in the log, until it is back;
- both locked: the compensated thickness;
- the temp mode lost after the reference was taken: the temperature is held as
  before (**Hold Temperature On Lock Loss**), so the thickness stays compensated;
- the reference taken without the temp mode (or uncompensated mode): the
  uncompensated thickness, with no temperature, until the next ZERO.

**ZERO** sets the thickness back to 0: the mass-mode frequency now becomes the
reference, and the film parameters are those in Settings. It is compensated
when the temp mode is locked at that moment. The temperature is left as it is
(see [T start](#t-start) below). Logging never moves the reference, so a log can start or stop mid-
deposition; a ZERO during a log is written to it as a `ZERO` row. Before the
first ZERO the reference is taken automatically after every successful lock
(and retaken, compensated, once the temp mode locks), so the readout starts
from 0 at every GET LOCK; after a ZERO, re-locks keep the deposition baseline
and only ZERO moves it. Every new reference is announced as a `ZeroEvent` on
`/ws`. The target flag clears at a ZERO.

The PLC's StartMeasurement is the start of a deposition: it zeroes and opens
the log; StopMeasurement closes it. For the PLC and `GET /state` the state
keeps its old meaning, RUNNING while a log is open and IDLE while none is;
`measuring` says whether the sensor is producing a thickness meanwhile. The
page shows MEASURING and LOGGING. Over REST, `POST /measurement/start` opens the
log (`zero=true` zeroes first), `POST /measurement/zero` zeroes, and
`POST /measurement/stop` closes the log. `tools/qcm_client.py`'s
`start_measurement()` still zeroes by default, as a start always did.

A sweep or a capacitor adjustment can be run while the sensor measures, as long
as nothing is being logged; both open the loops, so measuring resumes at the
next GET LOCK. A new sample rate waits for a log in progress to end.

## The settings page and the MAIN tab

- **Settings → Measurement** holds what a deposition usually needs: crystal,
  material and Z-match, target, T start, rate window and measurement mode.
  The crystal and the film are also on their own pages, and a change on either
  page shows on both.
- **ADVANCED** (switch in the settings toolbar, remembered per browser) shows
  the settings that are rarely changed:
  - sampling, PLL loops, lock detection and recovery, board clock, output and
    capacitor adjust (System);
  - PWM and PID (TEC Control), and the autotune's relay settings;
  - temp-lock aim, virgin frequency, sensor parameters and calibration
    coefficients (Crystal).

  Hidden, they still apply. The toolbar says how many of them are not at
  their defaults; clicking that shows them.

  The calibration tools sit at the end and are greyed while ADVANCED is off:
  the CALIBRATE and TEMP SENSORS tabs at the right of the tab bar, and the
  CALIBRATION pages (TEC Control, Calibration Sequence) at the bottom of the
  settings list. Greyed, they do not open (hovering says how to switch
  ADVANCED on), and switching ADVANCED off leaves any of them that is open.
  What they control keeps running: the TEC, a calibration sequence and the
  sensors carry on, and the TEC and sequence are also reachable over the REST
  API.
- **An orange dot** before a setting means it differs from what RESTORE
  DEFAULTS would put back (`GET /settings/defaults`); hovering it says the
  default, and clicking it puts the default back in that field alone. That
  is an edit like any other: APPLY sends it, UNDO takes it back. The crystal,
  the TEC gains, the board clock and the OPC link belong to the instrument and
  have no default.
- **A triangle** marks what acts at once (ACTIVATE, SAVE, CAP ADJUST, NULL
  REFERENCE, AUTOTUNE, the TEC and OPC switches, …); everything else waits
  for APPLY. The legend is under the page list.
- **The MAIN tab** has the crystal, material and target of the next deposition
  under its toolbar. They act at once, without APPLY: a crystal is activated
  (after a confirmation), the material applies from the next ZERO, and the
  target is set. Settings follows.

## Film material and Z-match

**Settings → Material** sets the film the thickness is worked out for
([`domain/materials.py`](domain/materials.py)); the material and Z-match are
also on **Settings → Measurement**, with the other settings a deposition
usually needs. Like the other film parameters it applies at the next
reference (ZERO, or a start that zeroes).

- **Material**: picked from one list in `data/materials.json`. A box starts
  with ten elements (Ag, Al, Au, Cr, Cu, Ni, Pd, Pt, Ti, W; bulk densities,
  Z-ratios from Inficon's table). SAVE adds a material or changes the one with
  that name, and × removes one, the starting ten included; both act at once.
  The material in use cannot be removed.
- **Z-Match**: **Table** runs the Lu-Lewis equation with the material's
  Z-ratio. **Off** runs it with z = 1, the period formula
  (thickness ∝ 1/f − 1/f_virgin), which is not linear Sauerbrey: it agrees
  with Sauerbrey for small loads and stays exact for a film whose acoustic
  impedance equals the quartz's.
- **The cut matters.** Published Z-ratios are against AT-cut quartz. The
  quartz impedance of the crystal in use comes from its profile's Mass
  Sensitivity, the Sauerbrey constant Z_q/(2f²) at the virgin frequency, and
  the table value is scaled by Z_q/Z_q,AT. That is ×1.08 for an SC-cut profile
  (−13.3e-8 kg/m²/Hz), so gold runs at 0.413 there, and ×1.00 for an AT-cut
  one (−12.3e-8). Activating another crystal re-scales it.
- **When it matters** is set by the crystal's total load, not one deposit.
  For gold, Off is 0.1 % out at a 1.9 % frequency shift (about 0.7 µm on a
  6 MHz crystal) and 1 % out at 6 %. A table value 10 % wrong for the film
  costs 0.1 % only at a 10 % shift. Soft films (z ≈ 3) need Z-match from
  about 2 %.

`mat_dens` and `z_ratio` in the settings, the run log's `RUN_START`/`ZERO`
rows and the API are the values in force, worked out from the material;
the rows also say `material=`. Given explicitly over REST (`mat_dens`,
`z_ratio` on `/measurement/start`, `/zero` or `/settings/measurement_params`)
and different from what the material gives, they become film values set by
hand, and `z_ratio` is then used as it stands. A `settings.json` from before
the library keeps its density and Z-ratio as set by hand until a material is
chosen. RESTORE DEFAULTS selects gold with Z-match from the table. The same is
`GET /materials`, `POST /settings/material?name=…&zmatch=…`,
`POST /materials?name=…&density=…&z_ratio=…` and `DELETE /materials/{name}`.

### Material log

Each crystal profile carries a log of what has been deposited on it
(`deposits` in its JSON). It is under **Settings → Crystal → MATERIAL LOG**,
folded away by default, for the profile selected there.

- **What makes an entry:** a thickness reference becomes an entry once a run
  log has been open on it (START LOG, or the PLC's start). The automatic
  references after a lock, and a ZERO nothing was logged under, leave none.
- **What it holds:** the film from the reference to the next ZERO or STOP LOG,
  with the material, density and z it was taken with.
  - The thickness is the film on the crystal itself, with the tooling ratio
    taken out.
  - `f_start`/`f_end` are the temperature-clean mass-mode frequency at the
    reference and at the last sample.
- **While no log is open** the entry does not change. A new START LOG on the
  same reference brings it up to the whole film since the reference, and
  lists both runs.
- **When it is written:** the worker sends it (`DepositEvent`) when the log
  opens, once a minute while it is open, and when it ends. A power cut costs
  at most a minute of it.
- **Calibration sequences** are left out: a reference first reported while a
  sequence runs is temperature steps, not film.
- **By hand:** ADD records a deposit made before the log existed. The totals
  per material and per layer, and the logged frequency shift (with the
  Z-ratio's effect at that load), are worked out from the entries.

Over REST: `GET /crystals/{name}/deposits`, `POST
/crystals/{name}/deposits?material=…&thickness_nm=…&date=…&note=…`,
`DELETE /crystals/{name}/deposits/{id}`, and `DELETE /crystals/{name}/deposits`
to empty it (a cleaned crystal).

## Front-panel LEDs

The bitstream wires the 4-bit `led_control` register to the LED pins, and
the control software drives it ([`domain/status_leds.py`](domain/status_leds.py)):

| LED | meaning |
|---|---|
| 1 | on while the software runs on a loaded bitstream; **flashes** while a run has a problem: a lost lock (the temp mode only counts in a compensated run), a re-lock in progress, recording failed, or no thickness coming out |
| 2 | mass-mode PLL locked |
| 3 | temp-mode PLL locked (dark while parked) |
| 4 | yellow, not assigned yet |

The V2 board swaps the LED pins in pairs (1 with 2, 3 with 4); `LED_BITS` in
that file puts them back in order.

The lock LEDs stay dark through a sweep and a capacitor adjustment, which open
the loops. All four go dark when the service stops.

## Temperature sensors (LTC2986)

The V2 board carries an LTC2986 on the SPI pins of the E2 connector
(`/dev/spidev2.0`), wired for a 4-wire PT100 and a thermocouple whose cold
junction is a TSic 501F on the board. A background thread
([`workers/temperature_worker.py`](workers/temperature_worker.py)) reads all
three once a second; the readings, with any fault the chip flags, show in the
**TEMP SENSORS** tab and at `GET /temperatures`. A box without the board just
shows them as unavailable, with the reason.

The channel map, and the values the schematic does not give (the sense resistor
R22, the thermocouple type), are at the top of
[`domain/temperature_sensors.py`](domain/temperature_sensors.py). The PT100
reads in proportion to the sense resistor, so set it to the fitted value.

The same thread reads the Zynq's own die temperature from its XADC
([`domain/zynq_temperature.py`](domain/zynq_temperature.py)), board or no
board. It stands in for the Pitaya's 125 MHz reference oscillator: a drift in
that clock shifts both modes by the same fraction, which the compensation
cannot tell from mass. It takes one conversion a second and reports the mean
of the last minute; a burst of conversions dips both mode frequencies for as
long as it lasts.

### Board clock correction

Both modes are counted against the Pitaya's 125 MHz oscillator, which runs fast
as the board warms. The dual-mode compensation passes that straight into the
compensated mass frequency: on rp-f0ea58 about +0.25–0.3 ppm, or 1.7 Hz of
the mass mode, per °C of Zynq die temperature (13 Nov 2026 calibration run,
where the box warmed 1.4 °C in the 15 minutes after the TEC came on and the
first point read 1 Hz low for it). **Settings → System → Board Clock**
(`POST /settings/clock_correction?tempco_ppm=…&lag_s=…`) corrects for it
([`domain/clock_correction.py`](domain/clock_correction.py)):

- **Clock Tempco** in ppm per °C of die temperature; 0 (the default) is off.
- **Clock Lag**: the die heats itself and follows processor load within a
  minute, the oscillator follows the board over several, so the die reading is
  lagged first. 8 min fitted best on 13 Nov (0.42 Hz rms left, against 0.54
  unlagged and 0.68 uncorrected).

Both frequencies are divided by 1 + tempco·(T_die,lagged − 45 °C)·1e-6 before the
thickness and the compensated frequency are worked out, the reference included.
The run log keeps `freq_mass_hz` and `freq_temp_hz` as measured and records the
correction in `clock_ppm`. The coefficient belongs to the Red Pitaya, not to the
crystal, so it is kept per instrument and RESTORE DEFAULTS leaves it alone; a
crystal calibrated on corrected frequencies stays valid on another instrument
with that one's coefficient. Changing it steps the compensated output by the
change (a `CLOCK_CORRECTION` row in the run log), so ZERO afterwards.

Every run log also carries the newest readings beside each sample, in
`pt100_c`, `thermocouple_c`, `cold_junction_c` and `zynq_die_c` (°C), with any
LTC2986 fault named in `temp_sensor_faults`. They are blank while there is no
current reading. `temperature_c` is something else: the crystal temperature the
compensation solves from the two modes.

The calibration Peltier's loop is logged beside each sample too:
- `tec_on`: 1 while the loop drives (holding or autotuning), 0 while it is off
  or has tripped;
- `tec_setpoint_c`: its setpoint, blank while it is off;
- `tec_output_pct`: the drive written to the PWM at the loop's last step, in %
  of full, positive heating; 0 while off.

All three are blank on a bitstream without the PWM registers.

### T start

The compensation solves the crystal's temperature from the two modes as a
change since the reference, so it needs the temperature at the reference:
T start. A ZERO keeps the temperature where it is: it carries the temperature
measured at that moment into the new reference (the PLC's start, which zeroes,
does the same). Before 18 Nov 2026 every ZERO read T start afresh from the
T Start Source, so the temperature jumped to whatever that read then. With the
PT100 behind a TEC step that was a degree or more (+1.45 °C at a ZERO on
18 Nov, while the PT100 still lagged the cooling from 51 °C).

T start comes from the **T Start Source** only where there is no temperature
to carry:
- the automatic reference after a lock, before any ZERO;
- the first compensated reference after an uncompensated one, or one taken
  while the temp mode was not locked;
- the next reference after a **GET LOCK** by the operator (an automatic re-lock
  does not count). A new crystal, a sweep or a mode hop may have broken the
  temperature's track, so GET LOCK then ZERO starts it again from the source;
- the next reference after new coefficients (a crystal profile applied or
  activated, or RESTORE DEFAULTS);
- a ZERO with a different T Start Source from the one the temperature started
  from, or, with the typed-in source, a different ambient temperature. Changing
  the setting is asking for a new start, so setting the source to `crystal`
  and pressing ZERO starts the temperature from the crystal. (With a sensor
  source the ambient temperature is only its fallback, and editing it carries
  on.)

A carried temperature is only as good as the one it started from. The ZERO row
and the toast say `carried from pt100` (or whichever source started it).

The source is set in **Settings → Measurement → T Start Source**, or with
`t_start_source` on `POST /measurement/zero` and `/settings/measurement_params`.
It can be the typed-in ambient temperature or one of these sensors. The QCM
worker reads the sensor the moment the reference is taken. Without a current,
fault-free reading it starts from the ambient temperature rather than not at
all. Either way the run log records the value and its origin, in the SETTINGS
row and as `T_source=` in `RUN_START` (and in `ZERO` rows).

T start can also come from the crystal itself (`crystal`), which makes the
temperature absolute from the start. The calibration fit
gives both modes' whole curves, constants `fM_0`/`fT_0` included, so the two
frequencies say the temperature without a thermometer and without its lag.
`absolute_temperature` in `processing/TempCompAlgorithm.py` solves it from
fT − ρ·fM with ρ = fT_0/fM_0: deposited film and reference-clock errors
cancel in that combination. A shift of one mode alone does not (1 Hz on fM is
about 0.01 °C). The worker takes it only with both modes locked and on
resonance in the newest sample, and falls back like a thermometer otherwise.
It needs a profile whose constants come from a calibration of this crystal;
TRANSFER TO CRYSTAL in the CALIBRATE tab copies them along with the slopes.
Every telemetry and measurement message on `/ws` carries the current reading as
`crystal_temp` (null unless both modes are locked), and the Settings row shows
it next to the PT100.

## Deposition rate

The MAIN tab shows the deposition rate of both thicknesses beside the
thicknesses themselves, in pm/s below 1 nm/s and in nm/s above, with three
significant digits. A tile picks its unit and digits from the largest rate of
the last 10 s, and a chart's axis from the range it shows; the backend, the run
log and the PLC keep nm/s. A difference between successive samples is mostly
noise, so the worker fits a straight line through the last **Rate Window**
seconds of each thickness and takes its slope
([`processing/deposition_rate.py`](processing/deposition_rate.py)). The window
is set under **Settings → Measurement → Rate Window** (default 1 s, or
`POST /settings/rate_window`). A longer window gives a quieter rate that lags a
change by about half the window. The rate stays blank until half a window has
been taken since the last reference (ZERO), and again for half the new window when the window is
lengthened mid-run.

Every run log carries it in `rate_comp_nm_s` and `rate_uncomp_nm_s`, beside the
thickness columns, and records the window in its SETTINGS row.
`tools/csv_plotter.py` works the rate out from the thickness for a log written
before these columns existed, by the same rule.

## Sampling

The FPGA updates its frequency registers far faster than the software reads
them, so how often the instrument samples is a software setting:
**Settings → System → Sample Rate**, 1–100 Hz (default 100). Every sample
goes into the deposition rate, the target check and the lock automation. Two
slower streams take a subset of them, each on its own schedule
([`domain/acquisition.py`](domain/acquisition.py)):

- **Display / PLC Rate** (1–25 Hz, default 10): the samples sent to the
  browsers over `/ws` and written to the PLC. Each is the newest sample, its
  rate fitted to every sample before it.
- **Log Rate** (0–100 Hz, default 10; 0 = every sample): the samples written
  to the run log, each with the rate fitted to every sample. A row is about 300
  bytes: about 250 MB a day at 10 Hz, 2.6 GB if every sample at 100 Hz is
  logged.

The same is `POST /settings/acquisition`. A new sample rate waits for a run in
progress to end, so a run log has one rate throughout; the other two take
effect at once, and a change during a run is written to the log as an
`ACQUISITION` row. Every run's SETTINGS row records all three.

What a higher rate buys is a short Rate Window that still holds enough samples:
a 0.2 s window needs about 25 Hz. It does little for the noise at a given
window. A 30 kHz capture of the frequency registers (rp-f0ea58, idle and
locked, 10 Nov 2026) shows the noise is mostly slow wander below 5 Hz, and the
rate noise for gold came out at 1.6e-4, 8e-5, 4.3e-5 and 7e-6 nm/s for 0.2, 0.5,
1 and 5 s windows, the same at 25, 50 and 100 Hz.

On the Pitaya's own CPU (10 Nov 2026, against a fake FPGA, logging every sample,
one browser at 10 Hz) the service held 10, 50 and 100 Hz exactly, using 18 %,
34 % and 52 % of one core; at 100 Hz the samples came 10.0 ms apart, 12.7 ms at
the 99th percentile.

That extra load warms the board, and the reference clock with it: the minute of
that test warmed the Zynq die by 0.5 degC and moved both modes of a live run up
by ~35 ppb, a ~2 pm dip in its compensated thickness. A steady rate is a steady
load and does no harm, but change the sample rate a few minutes before a run
rather than just before it.

Lock detection and the drive-gain servo keep their timing at any rate: the lock
window spans 1.2 s and a loss is called after 0.2 s of out-of-limit samples
(`LOCK_WINDOW_S`, `LOCK_LOSS_S` in `domain/qcm_interface.py`), and the AGC steps
10 times a second. The footer of the page shows the rate actually achieved. A
run that falls more than 10 % behind the set rate says so in its log
(`SAMPLE_RATE_LOW`, then `SAMPLE_RATE_OK`).

## Calibration points

The **CALIBRATE** tab's points are taken and kept on the Pitaya
([`domain/calibration_recorder.py`](domain/calibration_recorder.py)), in
`data/calibration/points.json`, so they survive a page reload and a restart.
A settle detector watches the readings and shows on the tab's SETTLE row whether
the crystal is ready for a point. Over the last WINDOW, both modes must stay
locked, fT must drift less than the limit in Hz/min (over the whole window and
over its last third), and, with a sensor as the
TEMP source, that sensor must report no fault and drift less than its limit in
°C/min. All of that has to hold for HOLD. The limits default to 10 Hz/min and
0.06 °C/min, the same rate on temp modes of 145-170 Hz/°C. The 2 Hz/min of
before stalled points on the crystal's own few-mK wander under the TEC.
Replayed on the four TEC calibrations of 13–17 Nov 2026:

| fT limit | Point taken sooner than at 2 Hz/min (17 Nov) | fM at the point's fT | PT100 against the crystal, heating / cooling steps (17 Nov) |
|---|---|---|---|
| 5 Hz/min | 2.3 min | 0.07–0.12 Hz rms | −12 / +3 mK |
| 10 Hz/min | 4.0 min | ~0.1 Hz rms | −30 / +19 mK |
| 20 Hz/min | 5.9 min | 0.13–0.17 Hz rms | −44 / +41 mK |
| 40 Hz/min | 7.1 min | 0.18–0.2 Hz rms | −43 / +46 mK (150–190 mK rms on 13–16 Nov) |

The compensation, which works from fM against fT, hardly notices. The PT100
still lags the crystal when a point is taken early (by about a minute in
effect), so the crystal's absolute temperature calibration splits into heating
and cooling branches. Limits set on the tab are kept in `points.json` and
override the defaults. Raise the PT100 limit along with the fT limit (about
0.006 °C/min per Hz/min), or it decides instead.

Each point is the average of fM, fT and the temperature over the window. With a
sensor as the source and AUTO on, the point is taken by itself once the crystal
has settled, and the page signals that it is time to set the next temperature.
The next one waits until fT has left that temperature (100 Hz, about 0.7 °C,
for 10 s in a row) and then for a whole window recorded after that, so it is
never averaged partly on the old plateau. With the
Manual source, the page signals when the crystal has settled, and you enter the
temperature and press ADD POINT. ADD POINT before the crystal has settled asks
first. The same is available at `GET /calibration`,
`POST /calibration/settings`, `POST /calibration/points` and
`DELETE /calibration/points[/{id}]`.

Each point also records the lagged board temperature over its window
(`board_c`). The points are stored as measured; whenever they are sent out the
server adds clock-corrected copies (`fM_corr`, `fT_corr`, `clock_ppm`) with the
board-clock coefficient set at that moment, and the tab fits those. The
**BOARD CLOCK** line under the fit charts estimates the coefficient
from the points themselves: the mass-mode cubic is fitted together with a term in
each point's board temperature (fM only, as fT carries the PT100's lag along the
curve), giving the value ± its standard error. It needs six points with a board
temperature spread over at least 0.3 °C; on 13 Nov the 1.3 °C spread gave
0.25 ± 0.09 ppm/°C. **USE** sets it as this instrument's coefficient when the
error is below 0.2 ppm/°C. Points taken before this was recorded have no board
temperature and are fitted as measured.

## TEC temperature control

The calibration Peltier can be driven by the Pitaya itself, through an H-bridge
(an X-NUCLEO-IHM04A1) on E1 pins that the FPGA switches with a PWM. A PID loop
on the Pitaya ([`workers/tec_worker.py`](workers/tec_worker.py), logic in
[`domain/tec_controller.py`](domain/tec_controller.py)) holds a setpoint on the
PT100 or on the crystal's own temperature. The setpoint and an ON box are on
the **CALIBRATE** tab; everything else is under **Settings → TEC Control**.

The software sets four registers:

| register | meaning |
|---|---|
| `PWM_en` | 1 = drive the bridge, 0 = everything off |
| `PWM_freq` | 27 bits: step of a 27-bit phase accumulator at 125 MHz, so f = `PWM_freq` · 125 MHz / 2^27, 0.93 Hz per unit (1 kHz = 1074) |
| `PWM_thresh` | 27 bits: duty × 2^27; the output is high while the accumulator is below it |
| `PWM_dir` | which way the current runs; **Heating Direction** says which value heats |

`pwm_words()` in `domain/tec_controller.py` is the one place that turns a
frequency and a duty cycle into those words. Full drive is written as
2^27 − 1: the register is 27 bits wide, so 2^27 would wrap to 0 and full drive
would come out as none. A bitstream without the registers shows the TEC as
unavailable and refuses to switch it on.

**Safety.** The loop is off after every start of the service, whatever it was
doing before. It switches itself off, and shows FAULT with the reason, when the
PT100 leaves the safety limits (default 5–75 °C), after a minute without a
usable reading, or on an error in the loop; ON clears it. Without a reading for 5 s the drive goes to
zero until one comes back. Stopping the service switches the bridge off.
**The bitstream has no watchdog**: if the process dies without switching off,
the FPGA keeps the last drive, and the bimetal thermostat on the holder is then
what stops a runaway. A watchdog in the FPGA that drops `PWM_en` when the
registers have not been written for a few seconds would close that gap.

**Feedback source.** What P, I and D act on. The PT100 (an LTC2986 sensor,
read once a second) stays the reference for every calibration point and
guards the safety limits on every source.
- **PT100**: all three on the PT100.
- **PT100 + crystal for D** (`CrystalCheck` in `domain/tec_controller.py`):
  P and I on the PT100, the derivative on the crystal's own absolute
  temperature from its two locked modes (T start from the crystal, above).
  - **Why:** the crystal reads ten times a second with next to no noise and
    runs ahead of the PT100 (it sits closer to the Peltier). So it damps the
    loop where the PT100's lag and ~13 mK of noise allow little derivative.
    The loop then steps every 0.5 s, on fresh crystal readings.
  - **Only the crystal's rate of change counts**, never its reading. An offset
    from the PT100, even of degrees, does nothing: the crystal needs no
    calibration, and nothing creeps after a step.
  - **Its slope counts, as a factor on Kd.** A profile from another crystal
    reads changes g times too large and makes the derivative g times
    stronger. The GUI shows g ("moves 1.04× the PT100"). Keep Kd × g below
    about 4500; above that the loop rings.

Simulated on the holder model (`tools/tec_simulator.py`) with Kp 39.9 and
Ki 0.196, 10 °C steps up and down, settling to 20 mK:

| Derivative | Settles | Overshoot | Holding (PT100 noise only) |
|---|---|---|---|
| PT100, Kd 585 | 12 min | 140–260 mK | 3.6 mK rms |
| crystal, Kd 2000 | 12–13 min | none | 1.5 mK rms |
| crystal, Kd 2000, g = 0.6 | 12–13 min | 26–87 mK | |
| crystal, Kd 2000, g = 1.5 | 9–10 min | 3–4 mK | |
| crystal, Kd 2000, g = 1.9 | 16 min | 44 mK | |

The crystal carries the derivative whenever it has a current reading, from
the first one on:
- **No reading** (either mode unlocked, or the reading not current): a
  quarter of Kd acts on the PT100 until the next reading. The full Kd on the
  lagging, noisy PT100 would ring (Kd 2500 took 54 min to settle a step in the
  simulation); a quarter of 2000 is close to what an autotune on the PT100
  gives (585). A switch between the crystal and the PT100 restarts the
  derivative, so it is not taken for a step.
- **A jump** of more than 0.5 °C between two samples (a mode hop or a false
  lock) restarts the derivative too, and the crystal stays in use. Taken as a
  rate it would kick the drive by Kd × jump / 5 s, hundreds of % at Kd 2000.
- **Nothing checks that it moves with the PT100** (since 18 Nov 2026; before,
  a crystal moving backwards or 0.25–2× off was set aside, and it only joined
  once a 1 °C move had shown it moved right). A profile that reads the crystal
  backwards turns the derivative round: simulated at 35 °C with Kd 2000, the
  drive slams between full heating and full cooling and the crystal swings
  29–40 °C at a 4 min period, from within 2 min of starting. Only t_min/t_max
  stops it, if the swing reaches them. One over ~2× too steep rings at
  Kd 2000. The ratio is still measured, from where the PT100 and the crystal
  last held still together for 2 minutes to a move of 1 °C or more, and the
  GUI shows it, in orange when it is backwards; a backwards crystal that
  oscillates from the start never holds still long enough to be measured.

- **What it does not do:** the slow wander only the crystal feels (13 Nov: 8–17 mK
  rms at 2–6 min periods at 45–65 °C, heat lost to the air) stays. The
  Crystal source below holds the crystal itself and so takes that out too.

**Crystal** (added 19 Nov 2026): P, I and D all act on the crystal's
temperature, so the loop holds the crystal itself, without the PT100's lag
(12–24 s) and noise.
- **Simulated** on the holder model with the paste's heating map (×1.2) over
  the standard 15–65 °C sequence, 10 °C steps settling to 20 mK:

  | Source, gains | Settles | Overshoot |
  |---|---|---|
  | PT100 + crystal for D, 45.3 / 0.5 / 1000 | 7–9 min | 0.4–0.5 °C |
  | Crystal, 45.3 / 0.5 / 1000 | 6–8 min | 40 mK median, 120 mK worst |
  | Crystal, its own autotune (54.5 / 0.462 / 464) | 6–7.5 min | none |

  The model has no crystal noise and none of the crystal's own wander, so it
  says nothing about holding.
- **The setpoint is on the crystal's scale.** On a profile that reads 0.3 °C
  high, the holder and the PT100 sit 0.3 °C low. The GUI shows the offset
  ("reads +0.30 °C from the PT100"). The calibration sequence still judges its
  tolerance on the PT100, so a profile off by more than the tolerance (0.5 °C)
  makes every point time out. The slope only matters as a factor on the gains,
  as with D on the crystal; nothing creeps.
- **The offset** (crystal − PT100) is measured whenever both have held still
  for 2 minutes, and only then: during a ramp the PT100's lag puts up to ~2 °C
  into it.
- **No reading** (either mode unlocked, the reading not current, or more than
  5 °C from the PT100: a mode hop, or a profile of another crystal): the PT100
  plus the offset stands in, so the drive does not jump, at 0.65 × Kp,
  0.4 × Ki and the full Kd.
  - **Why those shares:** they are the gains its slower response takes, by
    the two relay autotunes (crystal: Ku 120–136, Tu 54–56 s; PT100: Ku 88,
    Tu 92 s) and Tyreus–Luyben.
  - **Simulated:** a crystal lost on a plateau moves the holder up to 18 mK. One
    lost through a 10 °C step ends at the right temperature. It overshoots
    4–50 mK with 45.3 / 0.5 / 1000 and 0.3–0.5 °C with the autotune's gains,
    against 1.3–2.0 °C at full gains, and settles in 9–16 min.
  - **Before the first offset** the PT100 stands in as it reads.
  - **When the crystal returns** the loop goes back to it, and the derivative
    restarts.
- **A jump** of more than 0.5 °C restarts the derivative, as above, and P
  and I follow the new reading. A hop between the two temperature modes
  (4 kHz apart) moves the reading by about 44 °C and is set aside: simulated,
  60 s of it moved the holder 18 mK. A false reading within 5 °C of the PT100
  is followed: simulated, +3 °C for 60 s pulled the holder 2.7–2.9 °C down.
- **Autotune** runs the relay on the crystal and sets all three gains. It
  refuses to start without a crystal reading, and stops if the crystal loses
  its reading mid-relay.

**Settings from earlier versions:** a saved "PT100 + crystal" (fused) source
becomes PT100 + crystal for D, with the PT100's Kp, Ki and Kd; the fused
gains, tuned for P and I on the crystal, are dropped. Another LTC2986 sensor
becomes the PT100. A "Crystal" saved before 17 Nov 2026 is the Crystal source
again.

**PID.** Gains are in % of drive: Kp per °C, Ki per °C·s, Kd per °C/s.
- The derivative acts on the temperature rather than the error, so a new
  setpoint does not kick the drive, and it is smoothed over 5 s.
- The integral stops growing while the drive is at its cap.
- The integral only moves within the **Integral Band** of the setpoint
  (default 1 °C; 0 = everywhere), or outside it when the temperature has
  stalled short of the setpoint. Stalled means it would not get there within
  one integral time Kp/Ki at its current pace. On the way to a new setpoint the
  integral holds the drive that held the last one, instead of piling up the
  error of the whole approach and overshooting by it. The stall rule matters
  from a cold start: Kp alone can settle further from the setpoint than the
  band.

**Autotune** (relay method, Åström–Hägglund). The drive switches between
bias ± the relay amplitude each time the temperature crosses the setpoint by
more than the hysteresis, so the loop oscillates at its natural period Tu; the
swing gives the ultimate gain Ku, and the chosen rule (Tyreus–Luyben by
default) turns those into gains, which replace the old ones. The relay runs on
the feedback. On the PT100 sources it runs on the PT100, and on PT100 + crystal
for D it sets Kp and Ki and leaves Kd, since the crystal takes about four times
the derivative the PT100 does. On Crystal it runs on the crystal and sets all
three. Started away from
the setpoint it first gets there on the PID and takes the PID's integral as the
bias; the bias is also nudged when one side of the relay cannot reach the
setpoint, and evened out after every cycle so heating and cooling take equally
long. It needs four or more agreeing cycles, so 20–60 min on a real holder, and
gives up after 12 cycles, 3 h, or an hour without the relay switching. Run it
at a setpoint mid-range.

The settings are kept in `data/tec.json`, apart from DEFAULT_SETTINGS: the
gains belong to this rig, so RESTORE DEFAULTS leaves them alone. The same is
available at `GET /tec`, `POST /tec/settings`, `POST /tec/enabled`,
`POST /tec/autotune/start` and `/abort`; every step of the loop is pushed to
the browsers as a `TecStatusEvent`.

## Calibration sequence

With the TEC under its control, the Pitaya can take a whole calibration by
itself ([`domain/calibration_sequence.py`](domain/calibration_sequence.py)).
The steps are set up under **Settings → Calibration Sequence** and saved with
SAVE SEQUENCE (not APPLY), in `data/calibration/sequence.json`; START and STOP
are on the **CALIBRATE** tab's SEQUENCE section, which shows the step in progress.

Each step goes to a setpoint and is one of:

- **point**: wait for the settle detector to take a point there, as AUTO
  would (same WINDOW, drift limits and HOLD), then go on;
- **soak**: hold the setpoint for its minutes and, with a drift limit, until
  the mass mode drifts less than that (Hz/min over the settle window). No
  point: a break-in, or an anneal.

The generator fills the list from a range, a step and a pattern:
**interleaved** (every other temperature going up, the ones in between coming
down, so neighbours are approached from opposite sides and a drift shows up
instead of tilting the curve), **both ways**, or **up only**. Before the
points it can put one hot soak that is both break-in and anneal: held a little
above the highest point for a minimum time and until the mass mode drifts less
than a limit. Heat speeds up a fresh crystal's break-in, and an irreversible
shift then happens before the points rather than among them. Reference points
can follow it and close the run. The defaults (10–50 °C in 5 °C steps, the
soak at 52 °C for at least 60 min and ≤ 0.02 Hz/min, reference 25 °C) give 12
steps with 11 points. The list can be edited by hand afterwards.

While a soak runs, and in a point step until the TEMP sensor is within the
point tolerance of the setpoint, the settle detector's automatic points are
held back, so it takes nothing during a break-in or on the way to a setpoint.
Each point step re-arms the detector, so a temperature can be taken again
after a soak with nothing in between. A step that times out is skipped, taken
as it stands (marked not settled), or ends the sequence. At the end the TEC
switches off, goes to the reference temperature, or holds the last setpoint.

START needs something being measured (GET LOCK first) and a sensor as the
TEMP source. It switches AUTO on (and off again when the sequence ends, if it
was off before) and the TEC on, and refuses setpoints outside the TEC's safety
limits. As it starts it also:
- clears the CALIBRATE tab's points, so the sequence's points are its own.
  **Clear Points At Start** (on by default, `clear_points` in the sequence)
  turns that off, to add to the points there are, say to retake a few that
  timed out. The cleared points are first copied, settings and all, to
  `data/calibration/points_cleared_<date>_<time>.json`; if that copy cannot be
  written, START refuses. Point ids keep counting up, so ids stay unique
  across the copies;
- zeroes the thickness and opens a run log, as the PLC's start does. With a
  log already open it only zeroes, with a `ZERO` row in that log. The log is
  left open when the sequence ends; STOP closes it.

A start that zeroes (this one, the PLC's, `zero=true` on
`/measurement/start`) zeroes only with the mass mode locked, as ZERO does, and
otherwise logs on the reference there is. The TEC switching off, by
hand or on a fault, ends the sequence, and so does a restart of the service
(the TEC comes up off); the points taken so far stay. The same is available at
`GET`/`POST /calibration/sequence` and `POST /calibration/sequence/start`,
`/stop` and `/skip`; progress goes out once a second as `status.sequence` in
the `CalibrationStatusEvent`.

## OPC-UA

The bridge to the WAGO PLC is **off by default**: switch it on under Settings →
OPC-UA (or `POST /opc/enabled?enabled=true`). The setting is remembered across
restarts, and RESTORE DEFAULTS leaves it alone. `--no-opcua` on the command line
leaves the bridge out entirely.

## Versions

The web UI shows what the box is running in the header badge, with details
under Settings → System → VERSION. The same is served by `GET /version`
(`qcm.version()` from Python) and recorded in the `SETTINGS` row of every run,
so a run says which software and bitstream took it.

### Software

The software version is the git commit the server started from, as
`git describe` names it from the release tags (`vX.Y.Z`; the board tags
`hw-…` and `holder-…` do not count):

| the Pitaya is running | shown as |
|---|---|
| a commit, before any release is tagged | `c29cb07` |
| a tagged release | `v1.0.0` |
| 3 commits past that tag | `v1.0.0-3-g1a2b3c4` |
| commits past that tag that leave the firmware as it was | `v1.0.0` |
| any of these with uncommitted changes | `…-dirty` |

The fourth row is for the Pitaya's own clone: it has commits of its own
(crystal profiles), so installing a release merges it, and that merge runs the
release rather than something past it. The commit itself is always shown
beside the name.

Day to day nothing changes: commit on the PC, push, and pull on the Pitaya. The
UI then shows the same hash `git log` shows on the PC. When a commit has proved
itself on the Pitaya, tag it as a release on the PC and push the tag:

```bash
git tag -a v1.1.0 -m "short description of the release"
git push --follow-tags
gh release create v1.1.0 --notes-from-tag   # or publish it on GitHub's Releases page
```

Publishing the release on GitHub makes it installable from the web UI (see
[From the web UI](#from-the-web-ui) below). The next `git pull` on the Pitaya
also brings the tag along, and the running commit is named by it straight
away, without a restart. The numbers follow the commit
messages: a `fix:` bumps the last digit, a `feat:` the middle one, and the first
goes up for a change that breaks existing scripts or files (the REST API the
Python client uses, the run CSV columns, the crystal profile format).

`-dirty` only looks at the files that make up the firmware (`src/`,
`bitstream/`, the `.fpg` and `deploy/`). The server writes into `data/` during
normal operation, and two of the crystal profiles there are tracked, so a check
over the whole tree would call every box dirty after its first run.

### Updating the Pitaya

The code and the bitstream are both loaded when the service starts, so a pull
changes nothing until it restarts:

```bash
cd /root/QCM_red_pitaya && git pull && systemctl restart qcm
```

The UI shows **RESTART NEEDED** when the checkout on disk has moved on from what
is running.

#### From the web UI

The Pitaya has no internet, but the PC showing its web UI usually does, so the
page carries the update. When a newer release is out, the header shows
**UPDATE vX.Y.Z**; Settings → System → UPDATE shows its notes and installs it:

1. The page reads the update channel,
   `https://flint2082.github.io/QCM_red_pitaya/updates/latest.json`, and asks
   the Pitaya which of the bundles listed there fits it. A bundle is the
   release's commits from an earlier release on; the Pitaya takes the newest
   one it already has.
2. **INSTALL** downloads that bundle through the PC and posts it to the Pitaya.
   git checks every object in it, and the server checks its SHA-256 and that its
   tag is the commit the channel names.
3. The release is merged into the Pitaya's checkout, as a `git pull` would, and
   the service restarts onto it. If the new code has not come up within
   2½ minutes, the Pitaya goes back to the previous commit by itself and
   restarts again. **ROLL BACK** goes back by hand, as long as nothing else was
   deployed since.

The page reloads once the new software runs. The restart takes about a minute
without measurements; the PLLs lock again and the TEC, as after any restart, is
off. The channel is checked when the page connects, every 6 hours, and on
**CHECK NOW**.

Nothing is installed while a run is logged or a lock attempt, sweep,
calibration sequence or TEC autotune is running. It is refused, with the
reason, over uncommitted changes to the software on the Pitaya, local edits the
release would overwrite, untracked files in its way, a conflict with the
Pitaya's own commits, or a release that adds a Python package the Pitaya does
not have (it cannot fetch one; see [Without internet](#without-internet)). A
release that changes `deploy/` installs, with a reminder to copy the systemd
files into place by hand.

**INSTALL FROM FILE** takes a `.bundle` for a PC without internet: those
attached to each release on GitHub, or one made with
`python tools/make_update_bundles.py vX.Y.Z` (add `--full` for a box that has
none of the earlier releases; it holds the whole history, over 200 MB).

Publishing: `.github/workflows/update-bundles.yml` runs when a release is
published on GitHub. It builds the bundles with `tools/make_update_bundles.py`
(from each of the three releases before it), attaches them to the release and
puts them and `latest.json` on GitHub Pages. GitHub Pages is used because a web
page may read it from another site (CORS); GitHub's own release downloads do not
allow that. The repository needs Settings → Pages → Source: **GitHub Actions**,
once. Only `master` may deploy to Pages, so the run a release starts hands the
work to a run of the same workflow on `master`. To publish an existing release
again, run the workflow by hand (Actions → Update bundles → Run workflow).

### Bitstream

The bitstream is identified by the `.fpg` the register map was read from (its
name and build date) and a SHA-256 of `bitstream/top.bit.bin`, both taken when
the service loads them. It has no number of its own: it is committed in the same
repository, so a software tag pins a bitstream too.

A bitstream can also report its build time from the FPGA itself, which is the
one source that cannot disagree with what is actually loaded. Add a software
register named `build_time` (To Processor, 32 bits unsigned) to the Simulink
model, fed by a constant holding the build time in Unix seconds (UTC); setting
that constant in the model's InitFcn, e.g.
`qcm_build_time = floor(posixtime(datetime('now','TimeZone','UTC')));`, stamps
every compile. The server reads the register when the bitstream has one; older
bitstreams show "not in this bitstream".

## Without internet

Once installed, the board runs on an isolated network with nothing further to
do, apart from two things below.

### Reinstalling without internet

Setting up a new or wiped board offline is the one job this repo cannot make
painless. The board is `linux_armv7l`, and several of its dependencies have no
wheel for that platform on PyPI, so `pip download` on a PC cannot produce them,
whatever flags it is given. Do one of these:

- **Best:** while the board still has a route to the internet, build its own
  wheelhouse on the board and keep it: run
  `python3 tools/fetch_wheels.py --set server` on the Pitaya. That directory
  then reinstalls the board offline from then on.
- **Or:** clone the SD card of a working box.
- **Or:** give the board internet for the length of the install, once.

Copying the repo itself needs no internet: `scp -r` it from the PC, or carry it
on a USB stick.

### Set the clock

The Pitaya has no battery-backed clock and the isolated network no time server,
and **the run CSV, which is the only copy of a run, is timestamped from its
clock.** At boot fake-hwclock restores the time last saved in
`/etc/fake-hwclock.data`; its hourly save is a cron job and the board has no
cron, so every boot used to come up at the same saved time (on 24 Nov 2026 that
was 20 Nov 08:19:45 UTC, four days behind).

The service now keeps the clock right itself (`domain/system_clock.py`):

- **The GUI sets it.** Whenever the GUI connects, and every 10 min while it
  stays connected, it sends its PC's time (`POST /clock/sync`). If the Pitaya is
  more than a minute behind, the measurement worker steps the clock forward to
  it, between two samples. It is never set back, and it is not stepped while a
  run log is open, the TEC loop is on, a calibration sequence is running, or a
  lock attempt, sweep or capacitor adjustment is in progress: those time
  themselves on the wall clock. The Log tab then says why
  (`[CLOCK] ... not set: ...`), and a later try goes through once they are done.
  After a reboot the TEC is off and nothing is logging, so the clock is normally
  right within seconds of the GUI reconnecting.
- **It is saved every 10 min** and when the service stops, so a reboot with no
  GUI open loses only the time the board was off, instead of going back to the
  same old day.

So the PC running the GUI must have the right time: a PC clock that is ahead
carries the Pitaya forward with it, and nothing sets it back. To check it, or
to set it by hand:

```bash
ssh root@<pitaya-ip> date
```

If it is wrong, set it (the service runs as root, so no sudo):

```bash
ssh root@<pitaya-ip> "date -s '2026-09-03 14:15:00'"
```

A wrong clock damages the dating, not the data. The plotters work in time
relative to the first sample of a run, and the sample interval comes from the
same clock throughout, so the run still plots and analyses correctly. What goes
wrong is the filename, the `timestamp_iso` column, and telling two runs apart a
month later. Two smaller consequences:

- Runs are named from the clock (`qcm_run_<date>_<time>.csv`). A clock stuck at
  the same value across reboots would name two runs identically; the logger
  notices and appends `-2`, so nothing is overwritten, but the names stop being
  informative.
- When the SD card fills, the logger deletes the **oldest** runs first, judged
  by file modification time. If the clock jumps backwards, a newer run can look
  older and be deleted first. If the card is near full and the clock is
  unreliable, turn *Delete Old Runs When Full* off in Settings → System →
  STORAGE and manage the space by hand.

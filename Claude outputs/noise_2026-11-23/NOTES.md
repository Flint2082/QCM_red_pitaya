# Noise tests, 23 Nov 2026: fan speed and power supply

Plan (the user's): baseline → lower fan speed → linear PSU → both together.
Every run is recorded with `tools/noise_rec.py` (passive /ws listener on the
Pitaya, 20 min) and analysed with `tools/noise_report.py`. Compare runs on
their last 10 min (`--last=10`), the reference run first:

```
python tools/noise_report.py --last=10 compare "Claude outputs/noise_2026-11-23/runs/1_baseline" "Claude outputs/noise_2026-11-23/runs/2_fan_low" ...
```

## Conditions common to all runs

- rp-f0ea58, software 2ebeb96, FPGA qcm_rp_2026-11-16_1439.
- Crystal infi150307_AT_1 (AT-cut): fM ≈ 5 978 085 Hz, fT ≈ 6 561 480 Hz (lock
  frequencies 5978100 / 6561500); amplitudes ≈ 3100 / 237; drive gain 0.25 both,
  AGC off.
- Sample 100 Hz (96.5 achieved), publish 10 Hz, log 10 Hz, no run log open
  (IDLE, measuring). TEC off. Crystal 23.4 °C, PT100 23.24 °C.
- Clock correction on: 0.25 ppm/°C, lag 480 s, ref 45 °C (die).
- One browser GUI connected (169.254.88.246).
- Thickness reported as gold equivalent (instrument mat_dens 12020).
  Compensated thickness = −7.79 pm/Hz × fM + 0.78 pm/Hz × fT, so fM noise
  dominates it (≈96 % of the variance).

## 1. Baseline: 12:37–12:57 CET (Pitaya clock says 20 Nov 10:21 UTC)

Pitaya clock is ~3 days behind (no NTP); the run dir on the Pitaya is
`/root/noise_runs/20261120_102134_baseline`, renamed `runs/1_baseline` here.

The board was cooling when it started: TSic 28.1 → 24.2 °C, die 43.8 → 41.2 °C,
most of it in the first 6 min (something changed around 12:30; the die had been
≥49 °C). Raw fM/fT fell 0.63/0.76 ppm, tracking the unlagged die at
≈0.23 ppm/°C, and were flat after ~10 min. The clock correction (8 min lag)
trailed it: −1.8 pm/min thickness drift in the last 10 min while raw fM was
flat. Use the last 10 min.

Last 10 min (settled):

| metric | value |
|---|---|
| fM noise (robust sd of residual) | 5.7 mHz (0.95 ppb) |
| fT noise (robust / rms) | 11.9 / 16.1 mHz |
| 1 Hz comb (1–4 Hz lines), fM / fT | 0.43 / 7.7 mHz |
| fM Allan dev 0.1 / 1 / 10 / 100 s | 0.81 / 0.68 / 1.29 / 6.2 ppb |
| fT Allan dev 0.1 / 1 / 10 / 100 s | 2.07 / 1.20 / 1.59 / 6.9 ppb |
| compensated thickness noise, per sample | 0.045 pm |
| compensated thickness Allan 0.1 / 1 / 10 / 100 s, as output | 0.040 / 0.038 / 0.24 / 2.2 pm |
| same without clock correction | 0.039 / 0.030 / 0.055 / 0.26 pm |
| rate noise (5 s window) | 0.016 pm/s |
| mass amplitude noise | 127 ppm |
| spikes | none in fM; one single-sample +0.87 Hz fT glitch at 15.2 min (whole run) |

The fan-pulse dips of 6 Nov (shared fM+fT dips, 11.28 s pattern) are absent.

## 2. Fan lowered: 13:38–13:53 CET, 15 min (user had 20 min)

The Pitaya rebooted at ~13:32 when the fan was changed, so this run is minutes
5–20 after a cold boot, not settled (die +0.9 °C/h, TSic +1.3 °C/h over the last
10 min). Compared on the last 10 min (`compare_1v2/`):

| metric | baseline | fan low |
|---|---|---|
| fM noise (robust) | 5.7 mHz | 6.6 mHz (6.7 without the event below) |
| fT noise (robust / rms) | 11.9 / 16.1 mHz | 11.8 / 12.7 mHz |
| 1 Hz comb fT | 7.7 mHz | 6.9 mHz |
| fM Allan 0.1 / 1 s (event excluded) | 0.81 / 0.68 ppb | 1.05 / 0.85 ppb |
| mass amplitude noise | 127 ppm | 158–160 ppm |
| comp. thickness noise per sample | 0.045 pm | 0.050 pm |
| comp. thickness Allan 1 s, no clock corr. | 0.030 pm | 0.046 pm |
| spikes | none | one ~1 s common-mode event at 620 s (fM −110/+57 mHz, fT −100/+61 mHz), otherwise none |

So far the lower fan speed made the mass mode ~20 % noisier and the mass
amplitude ~25 % noisier; fT unchanged. Confounded by the reboot/warm-up; worth
repeating settled.

The fan was slowed with a **series resistor**, which should lower and smooth its
current on the supply, not raise it. Where the extra noise sits (robust sd,
residual after drift removal; ASD in mHz/√Hz or ppm/√Hz):

| segment | fM | fT | ampM | ampT | corr fM–fT | fM ASD 0.05–0.5 / 0.5–2 / 2–5 Hz | ampM ASD, same bands | die |
|---|---|---|---|---|---|---|---|---|
| baseline 600–1200 s | 5.67 | 11.95 | 127 | 3910 | +0.11 | 7.9 / 3.1 / 2.1 | 140 / 83 / 55 | 41.2 |
| fan low 0–300 s | 6.24 | 11.87 | 158 | 3821 | +0.15 | 9.1 / 3.6 / 2.7 | 231 / 138 / 87 | 42.1 |
| fan low 300–615 s | 6.74 | 11.83 | 160 | 3672 | +0.18 | 9.8 / 4.0 / 2.8 | 250 / 141 / 90 | 42.3 |
| fan low 630–900 s | 6.40 | 11.79 | 156 | 3781 | +0.16 | 11.3 / 3.9 / 2.7 | 253 / 148 / 93 | 42.4 |

- Constant through the run: not the warm-up after the reboot.
- Broadband, and mass mode only: fM +20–30 % in every band, mass amplitude
  +60–80 %; fT and the temp-mode amplitude unchanged. fM–fT correlation only
  slightly up, so not mainly the clock.
- Same signature as 6 Nov, when the fan path (fan, its regulator or wiring)
  caused fM-only dips (suspected pickup near the 5.98 MHz mass mode). A fan
  driver running at reduced voltage may switch differently. The other candidate
  is something the reboot reset.
- Discriminating test: remove the resistor (fan at full) without rebooting the
  Pitaya and record 15 min. Back to ~5.7 mHz → the fan; still ~6.7 → the reboot.
  **Superseded by run 3:** with the fan unchanged the excess was gone the next
  day, so it was not the fan.

## 3. Fan still low, next day: 24 Nov 10:13–10:53 CET, 40 min

Fan unchanged since run 2 (series resistor). Differences from runs 1–2:

- The Pitaya had rebooted 8.6 min before the start (uptime 519 s; cause not
  known), so the first ~20 min are a warm-up like run 2.
- Temperature mode locked on the **upper** mode (6568.1 kHz) with the upper-mode
  calibration `infi150307_AT_1/2026-11-20_0923_m1_upper`; runs 1–2 used the lower
  mode (6561.5 kHz, `2026-11-20_1256_m1_lower`). Same mass mode, so fM and the
  mass amplitude compare directly; fT and the temp-mode amplitude do not. The
  upper mode is weaker (amplitude 168 vs 237), and fT noise scales with it
  (17.6 vs 11.9 mHz ≈ 237/168). Through the 0.77 pm/Hz fT weight that adds <3 %
  to the compensated thickness noise.
- Room ~1 °C cooler (PT100 22.3 vs 23.2 °C), T start source manual.

**Three disturbances at 1795–1965 s (10:43–10:46 PC time)**
(`compare_1v2v3_clean/events_3_fan_low_day2.png`):

- Each lasted 2–10 s, with nothing in the logs, no TEC change and no unlock.
- During each, fT was pulled down by 20–24 Hz, the temp-mode amplitude fell 44 %
  (169 → 95), and fM dipped 0.1–0.3 Hz (mass amplitude −1.2 %). Both returned
  exactly afterwards.
- From 1882 s fM also sat +0.27 Hz high for ~2 min, then decayed.
- This looks like handling of the head, cable or holder, not electronics. The
  plain `--last=10` comparison (`compare_1v2v3/`) is dominated by these events,
  so use the clean windows below (`compare_1v2v3_clean/`, made with
  `scripts/window_report.py`).

| metric | 1 baseline 600–1200 s | 2 fan low 300–900 s | 3 fan low, day 2, 1180–1780 s (boot +29–39 min) | 3, 0–600 s (boot +9–19 min) |
|---|---|---|---|---|
| fM noise (robust) | 5.67 mHz | 6.64 | **5.44** | 5.82 |
| fM Allan 0.1 / 1 / 10 s | 0.81 / 0.68 / 1.28 ppb | 1.08 / 1.08 / 3.35 | 0.73 / 0.73 / 1.72 | 0.76 / 0.72 / 1.89 |
| mass amplitude noise | 127 ppm | 158 | **89** | 88 |
| fT noise (robust), other mode in run 3 | 11.95 mHz | 11.81 | 17.6 | 17.6 |
| comp. thickness noise per sample | 0.045 pm | 0.050 | **0.043** | 0.044 |
| comp. thickness Allan 1 s, as output / no clock corr. | 0.038 / 0.030 pm | 0.047 / 0.046 | 0.033 / 0.033 | 0.038 / 0.032 |
| comp. thickness Allan 10 s, no clock corr. | 0.055 pm | 0.141 | 0.071 | 0.081 |
| rate noise (5 s window) | 0.016 pm/s | 0.032 | 0.018 | 0.020 |
| spikes (fM, fT, shared, per min) | 0 / 0.1 / 0 | 1.2 / 0.7 / 0.7 | 0.1 / 0 / 0 | 0.2 / 0 / 0 |
| die, TSic | 41.2, 24.3 °C | 42.3, 24.7 | 42.1, 24.3 | 42.0, 23.9 |

5-min segments of run 3 before the events (`scripts/segments.py`):

| segment (s) | fM (mHz) | ampM (ppm) | fM ASD 0.05–0.5 / 0.5–2 / 2–5 Hz (mHz/√Hz) | ampM ASD, same bands (ppm/√Hz) |
|---|---|---|---|---|
| 0–300 | 5.48 | 88 | 8.6 / 3.3 / 1.9 | 103 / 47 / 35 |
| 300–600 | 6.18 | 89 | 6.8 / 3.5 / 2.0 | 109 / 55 / 41 |
| 600–900 | 5.19 | 95 | 6.8 / 3.2 / 1.9 | 101 / 51 / 37 |
| 900–1200 | 5.43 | 88 | 8.5 / 3.3 / 1.8 | 112 / 52 / 35 |
| 1200–1500 | 5.69 | 92 | 9.5 / 3.4 / 1.9 | 119 / 53 / 33 |
| 1500–1800 | 5.47 | 87 | 8.6 / 3.1 / 1.7 | 143 / 75 / 63 |
| 2100–2400 (after the events) | 5.42 | 84 | 9.5 / 3.0 / 1.8 | 98 / 46 / 34 |
| baseline 600–1200, for reference | 5.67 | 127 | 7.9 / 3.1 / 2.1 | 140 / 83 / 56 |

**Conclusions**

- With the fan still low, the noise is back at the baseline level: fM 5.4 vs
  5.7 mHz, compensated thickness 0.043 vs 0.045 pm per sample.
- Run 2's 20 % excess did not come back, even though run 3 also started right
  after a reboot. It was not the fan; what it was (that boot, something else
  that afternoon) is unknown.
- Lowering the fan with the series resistor neither helps nor hurts the
  short-term noise; the fan does not set the noise floor.
- Run-to-run scatter between 5-min segments is about ±10 % (5.2–6.2 mHz), so
  differences smaller than that need longer windows.
- Mass-amplitude noise is the lowest so far (89 vs 127 ppm). It may be linked to
  the change of temp mode (a smaller temp-mode signal on the same line), but
  that is a guess.

## 4. Linear PSU, fan still low: 24 Nov 13:07–13:47 CET, 40 min

- The Pitaya rebooted at 12:58, right after the user said to test the PSU next.
  That reboot is taken to be the swap to the linear PSU.
- Recording started 8.6 min after boot, as for run 3, so the two runs line up by
  time since boot. It was started by a PC-side watcher (`scripts/psu_watch.sh`:
  wait for boot + 520 s, record, start over after any reboot).
- Settings were identical to run 3: upper temp mode, same coefficients, rates and
  drive, TEC off.
- The swap was brief, so the board stayed warm: TSic was flat at 25.1 °C from the
  start (run 3 rose 23.7 → 24.6), die 42.8 °C.
- The room was 1.2 °C warmer than in the morning (PT100 23.5 vs 22.3 °C; crystal
  24.3 vs 23.3 °C).
- No disturbances, no excursions beyond 10 sd, no unlocks.

Matched windows (`compare_psu/`) and the longest clean stretch of each run
(`compare_psu_long/`, run 3 stops before its 10:43 events):

| metric | 1 baseline 600–1200 s | 3 fan low 1180–1780 s | 4 linear PSU 1180–1780 s | 4 last 10 min | 3, 0–1780 s (30 min) | 4, 0–1780 s (30 min) |
|---|---|---|---|---|---|---|
| fM noise (robust) | 5.67 mHz | 5.44 | 5.75 | 5.57 | **5.56** | **5.84** |
| fM Allan 0.1 / 1 / 10 s (ppb) | 0.81 / 0.68 / 1.28 | 0.73 / 0.73 / 1.72 | 0.81 / 0.74 / 2.18 | 0.75 / 0.79 / 1.84 | 0.74 / 0.71 / 1.66 | 0.80 / 0.72 / 1.86 |
| mass amplitude noise | 127 ppm | 89 | 82 | 81 | 90 | 83 |
| fT noise (robust), upper mode in 3–4 | 11.95 mHz | 17.6 | 19.3 | 18.6 | 17.5 | 19.1 |
| comp. thickness noise per sample | 0.045 pm | 0.043 | 0.046 | 0.043 | **0.043** | **0.046** |
| comp. thickness Allan 1 s, as output / no clock corr. (pm) | 0.038 / 0.030 | 0.033 / 0.033 | 0.034 / 0.034 | 0.035 / 0.035 | 0.034 / 0.032 | 0.033 / 0.033 |
| comp. thickness Allan 100 s, no clock corr. | 0.26 pm | 0.20 | 0.27 | 0.19 | 0.20 | 0.18 |
| rate noise (5 s window) | 0.016 pm/s | 0.018 | 0.021 | 0.021 | 0.018 | 0.021 |
| 1 Hz comb fM / fT | 0.48 / 7.8 mHz | 0.17 / 12.3 | 0.47 / 12.9 | 0.46 / 12.9 | 0.31 / 12.5 | 0.35 / 13.3 |

5-min segments of run 4: fM 5.53–5.95 mHz, mass amplitude 79–85 ppm. The fM
ASD bands were 8.0–10.0 / 3.1–3.4 / 1.9–2.2 mHz/√Hz, the same as run 3
(6.8–9.5 / 3.0–3.5 / 1.7–2.0) and the baseline (7.9 / 3.1 / 2.1).

**Conclusions**

- The linear PSU did not lower the noise. fM is 5 % higher than run 3 over 30
  min (5.84 vs 5.56 mHz; about 2σ of the segment scatter), fT is 10 % higher,
  and mass-amplitude noise is 7 % lower.
- Those differences are within the day-to-day scatter, or could come from the
  warmer room and board, so call the linear PSU a wash. The spectra overlap
  everywhere (`compare_psu_long/spectra.png`).

## Overall: fan and PSU do not set the noise floor

| configuration | fM noise | comp. thickness per sample | Allan 1 s, no clock corr. |
|---|---|---|---|
| full fan, standard PSU (run 1) | 5.67 mHz | 0.045 pm | 0.030 pm |
| low fan (run 3, 30 min) | 5.56 mHz | 0.043 pm | 0.032 pm |
| low fan + linear PSU (run 4, 30 min) | 5.84 mHz | 0.046 pm | 0.033 pm |
| low fan, run 2 (one-off, not reproduced) | 6.64 mHz | 0.050 pm | 0.046 pm |

- All three configurations agree to ±5 %, inside the run-to-run scatter.
  Neither supply ripple nor fan vibration or pickup is what limits the
  short-term noise.
- fT noise scaled with 1/amplitude when the temp mode changed (lower mode 237 →
  upper 168: 11.9 → 17.6 mHz). So the temp channel is signal-to-noise limited,
  and a higher temp-mode drive would lower it. (Refined in section 5: much of
  that fT noise was the LTC2986's 1 Hz comb, additive interference that also
  scales with 1/amplitude.)
- Extrapolating that SNR scaling to the mass amplitude (3100) predicts ~1 mHz
  for fM, but it measures 5.6 mHz. So fM is probably limited by something else:
  the crystal's own frequency flicker (Allan flat at ~0.7 ppb over 0.3–1 s) or
  the lock loop.
- A mass-drive-gain series (e.g. 0.125 / 0.25 / 0.5) would tell: if fM noise
  does not change with amplitude, no electronics change will reduce it.

## 5. Temperature IC (LTC2986) disconnected: 24 Nov 14:55–15:35 CET, 40 min

Linear PSU and low fan as in run 4. The user disconnected the LTC2986 at ~14:20.
The sensor was confirmed absent: every TemperatureEvent reads "no LTC2986
answering (status 0x00)", and the TEC reads "PT100: no current sensor reading".
The die temperature was still read every second, so the clock correction
worked as before. Settings were identical to run 4.

**Reboots on the way (not caused by the IC).** The Pitaya reset at ~14:36:30 and
~14:46:20 (and possibly once more right after). The first recording attempt
(`runs/5_no_temp_ic_crash/`, 4.5 min) ended in the first reset.

- The reset register read `REBOOT_STATUS = 0x00410000`: SWDT, the system
  watchdog. systemd pets the Zynq hardware watchdog with a 5 s timeout
  (`RuntimeWatchdogSec=5s`), so the system froze for ≥5 s each time; it did not
  lose power.
- Each freeze coincided with another Claude session (`Plot zoom cursor
  mismatch`, looking into the Pitaya's clock) running
  `systemctl list-unit-files` on the device: at 14:36:25, 14:45:05 and 14:46:19.
- Each time, that session's output stopped at that command and its SSH
  connection reset. During the 14:45 one, the instrument's API stopped
  answering.
- No reset since 14:47 with the IC still off. The software's retry when the
  chip is missing (open, poll status for 0.5 s, close, every 10 s) is harmless.
- So `systemctl list-unit-files` blocks PID 1 for more than 5 s on this box
  (why is not known) and the watchdog resets the instrument. Avoid it on the
  device, or raise the watchdog timeout.

**Recording `runs/5_no_temp_ic_2`:**

- It started at boot + 8.8 min, as for runs 3 and 4, by the watcher, which had
  survived TaskStop.
- A 1 Hz health monitor of mine (shell loop, curl, awk over SSH) ran on the
  Pitaya for the first 1430 s; 1440–2400 s is clean.
- The monitor put its own comb into fT and the thickness at its loop rate:
  0.85 Hz plus harmonics, a loop of ~1.18 s. Periodic activity on the Pitaya
  shows up in fT, so keep the box quiet during noise runs.

Matched windows against run 4 (`compare_no_ic/`):

| metric | 4 IC on, 1440–2400 s | 5 IC off, 1440–2400 s | 5 IC off + my monitor, 0–1430 s |
|---|---|---|---|
| fM noise (robust) | 5.65 mHz | **5.45** | 5.78 |
| fT noise (robust) | 18.7 mHz | **10.5** | 15.7 |
| 1 Hz comb, fT (1–4 Hz lines) | 12.9 mHz | **1.1** | 1.7 |
| 1 Hz line alone / 2 Hz / 3 Hz, fT | 12.4 / 2.2 / 1.4 mHz | 0 / 0.4 / 0.2 | 0.8 / 0.6 / 0.2 (plus 0.85 Hz comb) |
| fT ASD without lines, 0.05–0.5 / 0.5–1 / 1–2 / 2–5 Hz (mHz/√Hz) | 20.1 / 10.1 / 5.4 / 3.1 | 15.8 / 8.0 / 4.5 / 2.9 | 16.0 / 9.8 / 5.3 / 3.3 |
| same, run 3 (IC on, morning) | 15.2 / 7.1 / 4.5 / 2.6 | | |
| mass amplitude noise | 80 ppm | 72 | 100 |
| temp-mode amplitude | 167 | 178 | 178 |
| comp. thickness noise per sample | 0.0444 pm | **0.0416** | 0.0448 |
| comp. thickness Allan 1 s / 10 s, no clock corr. | 0.035 / 0.089 pm | 0.035 / 0.085 | 0.032 / 0.068 |
| 1 Hz comb, comp. thickness | 0.011 pm | 0.004 | 0.001 |
| die | 42.8 °C | 42.1 | 42.4 |

5-min segments of run 5:

| segments | fT (mHz) | fM (mHz) |
|---|---|---|
| 1440–2400 s (no monitor) | 10.3–10.6 | 5.3–5.5 |
| 0–1430 s (monitor running) | 14.9–16.2 | 5.3–6.2 |

**Conclusions**

- **The LTC2986's conversion round causes the 1 Hz comb in fT.** Without the
  chip the 1 Hz line went from 12.4 mHz to zero. The comb was most of fT's
  residual noise, which fell from 18.7 to 10.5 mHz.
- The line-free fT floor is about the same as before (compare run 3), and no
  0.1 Hz lines appear from the 10 s retries.
- Whether the coupling is the chip's own activity (excitation currents,
  conversions) or the CPU/SPI work of the round is not separated by this run.
  The monitor shows that CPU activity alone can make lines in fT.
- **The mass channel and the thickness hardly change:** fM −4 %, thickness
  −6 % per sample, Allan at 1 s unchanged. fT only enters the thickness at
  0.77 pm/Hz against 7.8 pm/Hz for fM, and the 1 Hz line cancels at τ = 1 s.
- The interference is additive. It hits the temp mode ~20× harder than the mass
  mode because its amplitude is ~20× smaller: the comb is 12.4 mHz in fT against
  0.35–0.48 mHz in fM. The same holds for the monitor's comb.
- Section 4 said fT noise "scales with 1/amplitude, so the temp channel is SNR
  limited". In fact, much of fT's noise in runs 1–4 was this interference, which
  also scales with 1/amplitude. A higher temp-mode drive would cut both.
- Production units without the chip get the quieter fT for free. On the
  calibration unit the comb could be avoided by reading the LTC2986 less often
  or only when needed. It matters for the crystal-as-thermometer (≈0.85 → 0.48 mK
  per sample at −22 Hz/°C), hardly for thickness.

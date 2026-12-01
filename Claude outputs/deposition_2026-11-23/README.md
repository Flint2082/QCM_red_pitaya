# 23 Nov 2026 Pd deposition, target 25 pm

Run: `qcm_run_2026-11-20_083553.csv`. This is the copy taken from rp-f0ea58 on 24 Nov; the original is still on the Pitaya. The Pitaya's clock resets to 20 Nov 08:19 UTC at every boot, so the date in the file name is wrong. The run was recorded between the end of the 23 Nov fan-low noise run (13:53) and the 24 Nov 10:05 boot.

## Setup (from the log)

- Crystal: fM 5972.6 kHz, temperature channel 6175.1 kHz (r = 1.0339; probably an anharmonic, not a B-mode). This crystal is not one of the archived ones.
- Active profile: `infi150307_AT_1_upper_B_mode`, which is the wrong crystal. The logged temperature and compensated columns are therefore meaningless. Use `freq_mass_hz` and `freq_temp_hz` only.
- T start was entered manually as 19.0 °C, mat_dens 12020 (Pd), no PT100 connected.
- The run started 16 min after a boot, while the board was still warming up (die 49.8 → 51.0 °C during the run).
- The file ends in 2625 zero bytes and has no RUN_STOP. Power was lost about 30 s after the last row, roughly 32.5 min after boot. Only those ~20–30 s are missing.

## Timeline (minutes since RUN_START)

| min | what | fM step | fT step | fT/fM |
|---|---|---|---|---|
| 0 | RUN_START + ZERO | | | |
| 2.53 | step of equal fraction on both channels (cause unknown) | +0.14 Hz | +0.14 | 0.98 |
| 6.85 | ZERO | | | |
| 7.03 | **shutter open**: thermal shock | +0.87 (fast) → +1.2 | +0.57 | 0.65 |
| 11.42 | **shutter closed**: shock reverses | −0.81 | −0.53 | 0.66 |
| 13.42 | step of equal fraction on both channels (cause unknown) | +0.39 | +0.40 | 1.02 |
| 15.92 | last row (power lost ≈ 16.3) | | | |

The shutter was open for 4.38 min. The open and close steps are mirror images, both in size and in their fT/fM ratio (0.65). Mass and clock steps would show a ratio of 1.03 instead, so these steps are thermal. The steps at 2.5 and 13.4 min have ratio ≈ 1, which fits a clock event or a mass event, not a thermal one. Possible causes are a source-supply switch or a touch on the cable or board.

## How much was deposited

- **GUI / log: 25 pm** once things settle after closing. It read 13 pm just before closing and −12 pm right after opening.
- **Best estimate: ≈ 14 pm, with a range of 11–16 pm (Sauerbrey 10.30 pm/Hz).** This is about 55 % of the target. The average rate was ≈ 3 pm/min (0.05 pm/s).
  - *Simple window comparison:* closed-shutter level after closing (12.3–13.35 min) against before opening (6.3–6.8 min), with the clock taken from the die temperature (0.20–0.30 ppm/°C, no lag). This gives 14.0–16.2 pm. The thermal-only combination fT − r·fM is almost the same in the two windows (0.44 vs 0.49 Hz), so the crystal's thermal state matches.
  - *Fit (`fitD.py`):* both closed periods fitted together with a deposit step, a thermal term g·(fT − r·fM) and the die clock. This gives 11.7–14.8 pm for κ = 0.20–0.30, central 13–14 pm. With κ left free the fit does not pin it down (0.14 or 0.38), so κ comes from earlier runs.
- **Why the GUI over-read by ≈ 10 pm:**
  1. The clock correction lags the die by 480 s, and the board was still warming after boot. Between the ZERO and the post-close window the applied correction changed by 1.23 Hz on fM, while the die-based clock moved 0.50 Hz. That difference is ≈ 8 pm.
  2. The profile's mass sensitivity is 1.33e-7 kg m⁻² Hz⁻¹ (11.2 pm Pd per Hz), against Sauerbrey 1.238e-7 for 5.97 MHz. That adds 8 %.
  3. The remainder is thermal drift after closing.

## Other observations

- The thermal shock at shutter opening (−12 pm apparent) is as large as the whole deposit. It reverses on closing, so the net error is small only if you wait about 1 min after closing before reading.
- Noise is not the limit: 1-s differences scatter by 0.010 Hz on fM, about 0.1 pm. Clock and thermal effects dominate.
- Pd(111) layer spacing is 0.225 nm, so 14 pm ≈ 0.06 monolayer.

## Files

- `run_083553_overview.png`: raw fM/fT, clock-corrected fM/fT, logged thickness, die temperature and applied clock correction.
- `deposition_estimate.png`: GUI thickness against the best estimate, the thermal-only signal, and the applied clock correction against the die-based one.
- `deposition_board_temp_removed.png` (`cleanfig.py`, optional 4th argument κ): thickness with the board-temperature clock term removed (die-based, 0.25 ppm/°C, no lag). It marks the shutter time (4 min 23 s), the deposit (13.7 pm, read at 13.0–13.4 min where fT − r·fM is back at its pre-open value) and the average rate (3.1 pm/min, 0.052 pm/s). At κ 0.20 / 0.30 the deposit is 12.7 / 14.8 pm.
- Scripts: `load.py` (reads the CSV and drops the zero-filled tail), `events.py`, `decomp.py`, `recon.py`, `fitD.py`, `depfig.py`, `fig.py`, `cleanfig.py`. Run them with the scratchpad venv (numpy/matplotlib) as `python script.py <dir with load.py> <csv> [out]`.

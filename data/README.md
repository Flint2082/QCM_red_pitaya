# data/

On the Red Pitaya the control software writes its runtime state here. Those
files are ignored by git (see [`.gitignore`](../.gitignore)). The files that are
tracked are examples and reference data.

## Tracked files

| file | contents |
|---|---|
| `crystals/TestCrystal.json`, `crystals/Test-1.json` | Example crystal profiles: calibration coefficients `fM_0`…`fM_3` and `fT_0`…`fT_3`, mode frequencies and usage counters. `TestCrystal` is the default profile of [`tools/test_comp_algorithm.py`](../tools/test_comp_algorithm.py). |
| `crystals/infi2439_SC_1_stepfree.json` | Calibration profile of SC-cut crystal `infi2439_SC_1`: cubic fit of the 2 Nov 2026 Peltier calibration with its frequency step left out. Adds the sensor parameters (`mass_sensitivity`, `sens_area`, `freq_virgin`, `tooling_ratio`). |
| `crystals/infi2439_SC_1_wkcal.json` | The same crystal, linear calibration from a weekend run (profile created 2 Nov 2026). |
| `calibration_data.csv` | Calibration points of the crystal used in early 2026: temperature (°C) against the temperature-mode and mass-mode frequency (Hz). |
| `output.csv` | Measurement export of the first evaporation test, 12 Mar 2026: Unix time, both mode frequencies, temperature, uncompensated and compensated thickness. Written by an older version of the software than the run logger in `data/runs/`. |
| `QCM_opdamptest_12_3_2026.trace.txt` | PLC trace of the same evaporation test (gold from a resistive source): evaporator power supply, the reference thickness sensor, and the QCM values received over OPC-UA. Read by [`tools/opc_data_plotter.py`](../tools/opc_data_plotter.py). The QCM thickness columns were logged with a gold density of 1934 kg/m³ instead of 19 320, so they read 10× too high. |

The calibration sessions of November 2026 onwards, with their points and fits,
are archived in [`calibrations/`](../calibrations).

## Written at runtime (not tracked)

| path | contents |
|---|---|
| `settings.json` | Instrument settings |
| `crystals/*.json` | Other crystal profiles made on the box. The tracked profiles above are updated in place too (hours active, total deposited). |
| `calibration/` | Calibration points (`points.json`) and the calibration sequence configuration (`sequence.json`) |
| `tec.json` | Peltier (TEC) controller settings |
| `materials.json` | Material library |
| `runs/` | Run logs, one CSV per measurement run |
| `sweeps/` | Frequency sweep CSVs |

The run logs are the only copy of a measurement. Copy them off the board, since
the SD card fills up.

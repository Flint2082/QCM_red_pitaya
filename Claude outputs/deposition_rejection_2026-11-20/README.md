# Temperature rejection on a real deposition: compensated SC-cut vs uncompensated AT-cut

20 Nov 2026. This replays the temperature history of the 12 March 2026 gold evaporation through two sensor models:

- the existing solution, an **uncompensated AT-cut**;
- ours, a **compensated SC-cut**.

The models are built from the November TEC calibrations. Scripts are in `scripts/`. Numbers are in `deposition_rejection.json`.

## 1. The March trace, corrected

`data/QCM_opdamptest_12_3_2026.trace.txt` was logged with **mat_dens = 1934 kg/m³ instead of 19 320**. `check_units.py` fits the trace's (comp − uncomp) against the February calibration curve and finds:

- 7.489 Hz per trace-nm;
- residual 0.006 trace-nm.

Consequences:

- **The deposit on our crystal was 8.2 nm of gold**, not ~82 or 159 nm. The reference sensor read 2.41.
- **The March compensation coefficients were right.** They are exactly the cubic fit of `data/calibration_data.csv`. The earlier "coefficients ~10× off" finding was this density error.
- **The trace's temperature column is trustworthy.** It is the crystal's own thermometer through a real calibration: 23.0 → 32.1 → 24.0 °C, heating up to +1.9 °C/min and cooling at −2.2 °C/min (60 s means).
- **The heating coincides with the 11.6 min deposit.**

## 2. Models (`sim.py`)

Each model gives the thickness error in pm of gold. A positive error means the sensor reads too thick.

**AT-cut, uncompensated:** static curve + thermal-transient term + hysteresis.
- Static curve, three cases:
  - AT_1 (20 Nov): −2.4 Hz/°C.
  - Their AT crystal (Aug): +0.94 Hz/°C.
  - An ideal cut angle: cubic only, turnover at the inflection. This is the best any AT can do.
- Transient term: −2.96 Hz per °C/min, measured on AT_1.
- Hysteresis gap: −3.7 Hz.

**SC-cut, compensated:** residual cubic of each crystal's own fit + its rate term (−0.02 to −0.11 Hz per °C/min) + its hysteresis gap.
- Four crystals, current mounts.
- Variants:
  - **after a remount:** the two measured remounts, both ways, without trim;
  - **with the in-situ trim:** a linear trim from a shutter-closed +10 °C ramp.

**Hysteresis model:** after the peak, the reading slides onto the cooling branch over 3 °C of travel, using the full-loop gap. This is conservative for a 9 °C excursion.

**Conversion:** SC 6.88 pm/Hz (13.3 ng/cm²·Hz). AT 6.41 pm/Hz (Sauerbrey at 5.98 MHz).

## 3. Results

Errors in pm of gold. The 1 % floor is the film thickness at which the peak error equals 1 %.

| Sensor | Peak error | At the deposit end | 1 % floor |
|---|---|---|---|
| AT_1, uncompensated | 146 | +78 | 15 nm |
| Their AT (Aug), uncompensated | 88 | −86 | 8.8 nm |
| AT ideal cut, uncompensated | 44 | −44 | 4.4 nm |
| SC uncompensated (4 crystals) | 255–269 | 219–231 | 26 nm |
| **SC compensated, own mount (4)** | **1.2–11, median 4.0** | 0.2–11 | **0.4 nm** (max 1.1) |
| SC compensated, remount + trim (4) | 1.9–12.5, median 7.2 | 0.7–12.5 | 0.7 nm |
| SC compensated, remount, no trim (4) | 12–32, median 26 | 2.6–28 | 2.6 nm |

**Improvement in peak error,** median of the compensated SC against each AT:

| AT crystal | SC own mount | SC with trim | SC remount, no trim |
|---|---|---|---|
| AT_1 | **37×** | 20× | 5.5× |
| Their AT (Aug) | **22×** | 12× | 3.3× |
| Ideal AT | **11×** | 6.2× | 1.7× |

**Sensitivity:**
- **AT transient term ×3,** in case radiant heating is worse than the TEC: AT peaks 107–163 pm. The SC is unchanged.
- **Temperature swing ×0.8 or ×1.2:** every error scales, the ratios do not.

![](fig2_errors.png)
![](fig3_summary.png)

**Zoom on the SC curves** (`fig5_sc_zoom.png`, `scripts/fig_zoom.py`), every curve labelled:
- During the deposit, every own-mount and trimmed curve stays within ±2.5 pm.
- After the peak, almost all of the remaining error is the modelled hysteresis slide. Fit residual and rate term together stay ≤ 2 pm.

![](fig5_sc_zoom.png)

## 4. Measured in situ (the March crystal itself, `fig4_insitu.png`)

**After the deposit:** the crystal cooled 5.9 °C at up to 2.2 °C/min.
- Uncompensated: −24 Hz (165 pm).
- Compensated: +0.07 Hz net, 1.1 Hz p2p.
- Slope: −0.04 Hz/°C.

**Before the deposit, source warming:** heating of 0.4 and 1.8 °C.
- Compensated drifted **+1.58 Hz per °C of heating**: 2.4 Hz ≈ 16 pm, reading thinner. Uncompensated moved 9.9 Hz.
- This follows the temperature (rms 0.15 Hz) better than the source power (0.30 Hz).
- Nothing came back on cooling.

**This is the main open risk.**
- If it is **desorption**, it is real mass and the AT would read it too.
- If it is **mount/glue hysteresis or radiant gradients acting on the B-mode thermometer**, and it carried on through the deposit, the March SC error would be ~99 pm. That is no better than an AT (`SC comp., March heating slope*` row in fig 3).
- The TEC rig cannot tell these apart, because it heats through the holder and the source is off.

## 5. Caveats

1. **The AT transient coefficient is from TEC heating.** A radiant thermal shock on the front face may differ. A 2024 SVC talk reportedly shows a ~46 Hz uncompensated thermal-shock shift (seen only in a search summary; conditions unknown).
2. **AT static error depends on the cut angle.** Hence the three cases. The ideal cut is a lower bound.
3. **The SC own-mount numbers use each crystal's own fit (in-sample).** The remount rows show what a calibration transfer costs.
4. **Both sensors see the same temperature path.** The commercial head is water-cooled, so its excursion may be smaller. Its face still heats radiantly.
5. **Drift is excluded** (AT_1 +1.3 Hz/h, SC 0.2–2.4 Hz/h).

## 6. Proposed success criterion

**"On the March evaporator profile, the compensated SC sensor's thermal thickness error is ≥ 10× smaller than an uncompensated AT-cut's, and ≤ 10 pm of gold, both at peak and at the end of the deposit."**

Three steps:
1. **Simulation from the calibrations:** met for own-mount and trimmed calibrations against real AT crystals (12–37×).
2. **IR rig, shutter-closed radiant heating:** SC and AT side by side. This measures the AT transient under radiant heat and tests the March heating drift (section 4).
3. **One real deposition logging both sensors.**

Sources: [SVC 2024 EIS presentation (Wayman)](https://www.svc.org/clientuploads/directory/resource_library/2024_EIS_06_Wayman_pptx.pdf), [US patent 6820485, SC-cut monitor crystals](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/6820485).

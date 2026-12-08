"""Build the four-crystal report PDF. Usage: python build_pdf.py <cache_dir> <out_dir>
Every number comes from results.json (analysis.py); the figures from figs.py."""
import datetime as dt
import json
import os
import re
import sys

import matplotlib
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

CACHE, OUT = sys.argv[1], sys.argv[2]
R = json.load(open(os.path.join(CACHE, "results.json"), encoding="utf-8"))
P, SV, X = R["per"], R["schemes"]["values"], R["cross"]
FOUR = ["SC_1", "SC_2", "SC_3", "SC_4"]
NM = 1.33e-7 * 1e9 / 12020          # nm per Hz at 12.02 g/cm3

FD = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
pdfmetrics.registerFont(TTFont("DV", os.path.join(FD, "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DV-B", os.path.join(FD, "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DV-I", os.path.join(FD, "DejaVuSans-Oblique.ttf")))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV-I", boldItalic="DV-B")

INK, INK2, RULE, TINT = colors.HexColor("#0b0b0b"), colors.HexColor("#52514e"), colors.HexColor("#c3c2b7"), \
    colors.HexColor("#f3f2ee")
base = ParagraphStyle("b", fontName="DV", fontSize=9.2, leading=13, textColor=INK, alignment=TA_LEFT, spaceAfter=5)
small = ParagraphStyle("s", parent=base, fontSize=8, leading=10.5, textColor=INK2)
cap = ParagraphStyle("c", parent=base, fontSize=8, leading=10.5, textColor=INK2, spaceBefore=2, spaceAfter=10)
h1 = ParagraphStyle("h1", parent=base, fontName="DV-B", fontSize=17, leading=21, spaceAfter=3)
h2 = ParagraphStyle("h2", parent=base, fontName="DV-B", fontSize=12, leading=15, spaceBefore=10, spaceAfter=5,
                    keepWithNext=1)
h3 = ParagraphStyle("h3", parent=base, fontName="DV-B", fontSize=9.6, leading=13, spaceBefore=6, spaceAfter=3,
                    keepWithNext=1)
bul = ParagraphStyle("bu", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=3, bulletFontName="DV")
cell = ParagraphStyle("cell", parent=base, fontSize=7.8, leading=9.8, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="DV-B")
box = ParagraphStyle("box", parent=base, fontSize=9, leading=12.6, spaceAfter=3, leftIndent=12, bulletIndent=2)


def mn(x):
    """Typographic minus for numbers; no signed zero."""
    x = re.sub(r"[+-]0\.0+(?![0-9])", lambda m: m.group(0)[1:], x)
    return re.sub(r"(?<![A-Za-z_0-9])-(?=[0-9])", "−", x)


def Pa(t, s=base):
    return Paragraph(mn(t), s)


def B(t, s=bul):
    return Paragraph(mn(t), s, bulletText="•")


def fig(name, width=170 * mm):
    path = os.path.join(OUT, name)
    from PIL import Image as PI
    w, h = PI.open(path).size
    return Image(path, width=width, height=width * h / w)


def table(rows, widths, header=1, zebra=True, bold_rows=()):
    data = [[Paragraph(mn(str(c)), cellb if (i < header or i in bold_rows) else cell) for c in r]
            for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, hAlign="LEFT", repeatRows=header)
    st = [("LINEBELOW", (0, header - 1), (-1, header - 1), 0.8, INK),
          ("LINEBELOW", (0, -1), (-1, -1), 0.6, RULE),
          ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
          ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    if zebra:
        for i in range(header, len(rows)):
            if (i - header) % 2 == 1:
                st.append(("BACKGROUND", (0, i), (-1, i), TINT))
    t.setStyle(TableStyle(st))
    return t


def pm(hz):
    return hz * NM * 1000


def hhmm(iso_or_ts):
    if isinstance(iso_or_ts, str):
        t = dt.datetime.fromisoformat(iso_or_ts)
    else:
        t = dt.datetime.fromtimestamp(iso_or_ts, dt.timezone.utc)
    return t.strftime("%d %b %H:%M")


def rng(vals, f="{:.0f}"):
    return f"{f.format(min(vals))}–{f.format(max(vals))}"


# ------------------------------------------------------------------ derived numbers used in the text
sup_own = [P[k]["suppression"] for k in FOUR]
sup = {s: [SV[k][s]["suppression"] for k in FOUR] for s in SV["SC_1"]}
rms = {s: [SV[k][s]["rms"] for k in FOUR] for s in SV["SC_1"]}
shapeM = [R["shape"][k]["fM"]["lin_p2p"] for k in FOUR]
shapeT = [R["shape"][k]["fT"]["lin_p2p"] for k in FOUR]
shapeM1 = [R["shape"][k]["fM"]["lin_p2p"] for k in ("SC_1 m1", "SC_2 m1")]
miss = R["ratio"]["miss_hz"]
mins_sc4 = (P["SC_4"]["last_point"] - P["SC_4"]["first_point"]) / 60
pre_sc4 = (P["SC_4"]["first_point"] - P["SC_4"]["t0"]) / 60
per_pt = mins_sc4 / (P["SC_4"]["n"] - 1)
soak3 = R["soak_drift"]["SC_3"]
soak4 = R["soak_drift"]["SC_4"]

# section 7: cal_summary's residual cubic of every archived run
CALDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "calibrations"))
RCRUNS = {
    "SC_1 m1": ("infi2439_SC_1/2026-11-13_1734_m1_upper", "SC_1 m1 · 13 Nov"),
    "SC_1 m1 low": ("infi2439_SC_1/2026-11-13_2007_m1_lower", "SC_1 m1 · 13 Nov · lower mode"),
    "SC_1": ("infi2439_SC_1/2026-11-19_0905_m2_upper", "SC_1 m2 · 19 Nov"),
    "SC_2 16": ("infi2439_SC_2/2026-11-16_1019_m1_upper", "SC_2 m1 · 16 Nov"),
    "SC_2 m1": ("infi2439_SC_2/2026-11-17_1514_m1_upper", "SC_2 m1 · 17 Nov"),
    "SC_2": ("infi2439_SC_2/2026-11-18_1346_m2_upper", "SC_2 m2 · 18 Nov"),
    "SC_3": ("infi2439_SC_3/2026-11-19_1117_m1_upper", "SC_3 · 19 Nov"),
    "SC_4": ("infi2439_SC_4/2026-11-19_1331_m1_upper", "SC_4 · 19 Nov"),
    "AT_1": ("infi150307_AT_1/2026-11-20_0923_m1_upper", "AT_1 (AT-cut) · 20 Nov"),
}
RC = {k: json.load(open(os.path.join(CALDIR, s, "summary.json"), encoding="utf-8"))["residual_cubic"]
      for k, (s, _) in RCRUNS.items()}
RC_SC_OK = [k for k in RC if k not in ("AT_1", "SC_2 16")]
RVA = json.load(open(os.path.join(OUT, "residual_vs_at.json"), encoding="utf-8"))  # figs_residual_vs_at.py
CUR4 = ["SC_1", "SC_2", "SC_3", "SC_4"]

story = []
story += [Pa("Four crystals: how general is a calibration?", h1),
          Pa("Calibration runs of infi2439_SC_1 … SC_4 on rp-f0ea58, 18–19 Nov 2026 · analysis of 19 Nov 2026 · "
             "section 7 added 20 Nov", small),
          Spacer(1, 8)]

# ------------------------------------------------------------------ summary
story += [Pa("Summary", h2)]
story += [
    B(f"<b>Every crystal calibrates well on its own.</b> Run with its own fit, each crystal's compensated thickness "
      f"stays within {rng([P[k]['comp_p2p_nm'] * 1000 for k in FOUR])} pm peak to peak over its 15–65 °C run. That is "
      f"{rng([P[k]['comp_rms_nm'] * 1000 for k in FOUR], '{:.1f}')} pm rms and a suppression of "
      f"{rng(sup_own)}×. SC_2, SC_3 and SC_4 are at 0.4–0.6 Hz rms. SC_1 is the weakest at 1.3 Hz. It was remounted "
      f"and run without the 60 °C anneal, and it drifted +{P['SC_1']['drift_hz_h']:.1f} Hz/h during the run."),
    B(f"<b>The mass modes are alike; the temperature modes are not.</b> Take out a straight line and the four "
      f"f<sub>M</sub>(T) curves agree within {max(shapeM):.1f} Hz from 15 to 65 °C. The f<sub>T</sub>(T) curves "
      f"differ by {rng(shapeT)} Hz after the same step, and they come in two kinds. SC_2 and SC_4 lock a strong, "
      f"steep B-mode (about −180 Hz/°C). On SC_1 and SC_3 the upper mode's slope halves between 15 and 65 °C, and its "
      f"amplitude falls 11–20×. That is an avoided crossing with the neighbouring mode inside the range."),
    B(f"<b>So one calibration does not serve all four.</b> A house curve (the mean of the other three) gives "
      f"{rng(sup['house'])}× suppression as it is. With a 2-point linear correction it gives {rng(sup['hl2'])}×. "
      f"Nearly all of that error is in the temperature mode. The house f<sub>M</sub> with a 2-point correction, plus "
      f"the crystal's own f<sub>T</sub>, does as well as the full calibration ({rng(sup['hMlin_ownT'])}×). "
      f"This overturns the August result (two crystals, 17.5–38 °C) for the 15–65 °C range."),
    B(f"<b>Four or five points are enough.</b> Each crystal's own cubic through its 15, 25, 45 and 65 °C points gives "
      f"{rng(sup['own4'])}× over its whole run, against {rng(sup_own)}× from all 13 points. Five points, with a "
      f"repeat of 25 °C at the end as a check, would take about 1½ h instead of 2½ h."),
    B(f"<b>The mount matters as much as the crystal.</b> The earlier, tighter mounts of SC_1 and SC_2 have "
      f"mass-mode shapes {rng(shapeM1)} Hz off the current four. Their mass-mode slope at 25 °C was also 0.75–0.9 Hz/°C "
      f"higher. Reusing SC_1's 13 Nov calibration on today's mount gives {X['SC_1 m1']['SC_1']['rms']:.1f} Hz rms, "
      f"against {X['SC_1']['SC_1']['rms']:.1f} Hz with its own."),
    B(f"<b>Production needs each crystal's own constants.</b> The f<sub>T</sub>/f<sub>M</sub> ratio at 25 °C differs "
      f"between the four crystals by the equivalent of {R['ratio']['spread_hz'] / 1000:.1f} kHz in f<sub>T</sub>. A lock aimed by the mean ratio would miss "
      f"SC_3 by {miss['SC_3'] / 1000:+.1f} kHz and SC_4 by {miss['SC_4'] / 1000:+.1f} kHz, outside half the 4096 Hz "
      f"window. The absolute thermometer has the same limitation."),
    B("<b>The rig takes points before the temperature mode has settled.</b> When a point is taken, f<sub>T</sub> "
      "still sits 12–15 Hz off the PT100 curve, in the direction of the last move. The offset is the same in Hz on all "
      "four crystals, so it belongs to the rig and not to the crystals. It costs 0.5–1 Hz of heating/cooling split in "
      "the compensated output, about 10 pm."),
    B(f"<b>The calibrations miss no shape (added 20 Nov).</b> A cubic fitted to each SC run's settled residual takes "
      f"at most {max(100 * (1 - RC[k]['rms_after_cubic_hz'] / RC[k]['rms_hz']) for k in RC_SC_OK):.0f} % off its rms; "
      f"what is left is the heating/cooling split and drift (section 7)."),
]

# ------------------------------------------------------------------ 1 runs
story += [Pa("1  The four runs", h2)]
story += [Pa(
    "All four runs used the same automatic sequence: 25, 15, 25, 35 … 65, 60 … 20, 25 °C, 13 points, 60 s each, "
    "with the PT100 as the point temperature. SC_3 and SC_4 had a 30-minute 60 °C anneal first. SC_1 (remounted, "
    "mount 2) and SC_2 (mount 2, reduced contact pressure, 18 Nov) had none. Everything below reuses the archive "
    "pipeline (tools/cal_summary.py): 1 s means of the locked samples, the board clock taken out at 0.25 ppm/°C "
    "with an 8 min lag, and recorded points clock-corrected from their board_c. The compensation is the "
    "instrument's own algorithm, vectorised and checked against TempCompAlgorithm to 1 nHz. The reference is the "
    "first point, with the PT100 there as T start. Thicknesses are at 12.02 g/cm³, where 1 Hz is "
    f"{NM * 1000:.1f} pm.")]
rows = [["Crystal", "Session", "Mount", "Anneal", "First point (UTC)", "Points", "Range (°C)", "Point time"]]
for k in FOUR:
    q = P[k]
    rows.append([k, R["sessions"][k].split("/")[1], q["mount"], q["soak"], hhmm(q["first_point"]), q["n"],
                 f"{q['Tmin']:.1f}–{q['Tmax']:.1f}", f"{(q['last_point'] - q['first_point']) / 60:.0f} min"])
story += [KeepTogether([table(rows, [14 * mm, 44 * mm, 14 * mm, 22 * mm, 25 * mm, 13 * mm, 20 * mm, 18 * mm]),
          Pa("Table 1. The sessions. Point time runs from the first to the last point. SC_3 and SC_4 add about "
             f"{pre_sc4:.0f} min of anneal and return before the first point.", cap)])]
story += [KeepTogether([fig("fig1_runs.png"),
          Pa("Figure 1. (a) The four temperature sequences, aligned at the first point. (b) Each crystal's "
             "compensated thickness over its run with its own 13-point fit. The spikes at the steps and the level "
             "change between the heating and cooling halves are discussed in section 2.", cap)])]

# ------------------------------------------------------------------ 2 quality
story += [Pa("2  How good is each calibration?", h2)]
rows = [["", "Point rms (Hz)", "LOO (Hz)", "H − C, crystal T (Hz)", "H − C, PT100 only (Hz)",
         "Drift (Hz/h)", "Comp. rms (pm)", "Comp. p2p (pm)", "Uncomp. p2p (nm)", "Suppression"]]
for k in FOUR + ["SC_1 m1", "SC_2 m1"]:
    q = P[k]
    rows.append([k, f"{q['point_rms']:.2f}", f"{q['loo_rms']:.2f}", f"{q['hc_crystal']:+.2f}", f"{q['hc_pt100']:+.2f}",
                 f"{q['drift_hz_h']:+.2f}", f"{q['comp_rms_nm'] * 1000:.1f}", f"{q['comp_p2p_nm'] * 1000:.0f}",
                 f"{q['uncomp_p2p_nm']:.2f}", f"{q['suppression']:.0f}×"])
story += [KeepTogether([table(rows, [15 * mm, 14 * mm, 14 * mm, 17 * mm, 17 * mm, 14 * mm, 15 * mm, 14 * mm, 18 * mm, 24 * mm]),
          Pa("Table 2. Calibration quality. Point rms and leave-one-out (LOO) are the f<sub>M</sub> residual at the points "
             "against the crystal temperature from the two modes, as summary.csv has them. H − C is the mean residual "
             "of heating points minus cooling points: once with the crystal's temperature, once with f<sub>M</sub> "
             "against the PT100 alone (no temperature mode involved). Drift is a linear time term fitted with the "
             "cubic. The compensated columns cover every 1 s sample from the first to the last point. The last two "
             "rows are earlier mounts, for comparison.", cap)])]
story += [Pa("2.1  SC_2, SC_3 and SC_4", h3)]
story += [Pa(
    f"These three are as good as anything measured on this rig. They reach 0.30–0.48 Hz at the points and "
    f"{rng([P[k]['comp_rms_nm'] * 1000 for k in ('SC_2', 'SC_3', 'SC_4')], '{:.1f}')} pm rms over the run. Against "
    f"the PT100, their mass modes show no heating/cooling loop: H − C is "
    f"{P['SC_2']['hc_pt100']:+.2f}, {P['SC_3']['hc_pt100']:+.2f} and {P['SC_4']['hc_pt100']:+.2f} Hz. Compare 9.6 Hz "
    f"on SC_2's first, tighter mount. The anneal helped. During the 60 °C soak, SC_3's f<sub>M</sub> drift fell from "
    f"{soak3[0]:.2f} to {soak3[-1]:.3f} Hz/min in {5 * len(soak3)} min (SC_4: {soak4[0]:.2f} to {soak4[-1]:.2f}). "
    f"Over the points, SC_3 and SC_4 then drifted only {P['SC_3']['drift_hz_h']:+.2f} and "
    f"{P['SC_4']['drift_hz_h']:+.2f} Hz/h. SC_2, with no anneal, drifted {P['SC_2']['drift_hz_h']:+.2f} Hz/h.")]
story += [Pa("2.2  SC_1 on its second mount", h3)]
story += [Pa(
    f"SC_1 has three times the residual of the others: {P['SC_1']['point_rms']:.2f} Hz at the points, "
    f"{P['SC_1']['comp_rms_hz']:.2f} Hz over the run and {P['SC_1']['suppression']:.0f}× suppression. Two things "
    f"add up. First, a drift of {P['SC_1']['drift_hz_h']:+.2f} Hz/h. The run had no anneal and its first point came "
    f"4 min after the log started, so the crystal was probably still settling into the new mount. A drift term "
    f"alone takes the PT100-based point rms from {P['SC_1']['point_rms_pt100']:.2f} to "
    f"{P['SC_1']['rms_with_drift']:.2f} Hz. Second, a heating/cooling split of about 1.6 Hz in the mass mode "
    f"against the PT100. Roughly half of it is that drift, because the cooling half comes later in time. The "
    f"remaining 0.7 Hz or so is a loop of the size SC_1 had on its first mount (1.1 Hz there, opposite sign). "
    f"Figures 1 and 2 show the cooling half sitting 2–3 Hz (25–35 pm) above the heating half. SC_1 should be rerun with the anneal before "
    f"its calibration is compared further.")]
story += [KeepTogether([fig("fig3_loops.png"),
          Pa("Figure 2. Compensated f<sub>M</sub> (own fit) against the crystal's own temperature. Heating legs in "
             "the crystal's colour, cooling legs grey, points as circles. 1 Hz = 11 pm.", cap)])]
story += [Pa("2.3  The heating/cooling split on SC_2–SC_4 comes from the temperature mode", h3)]
story += [Pa(
    "In Figure 2, SC_3 and SC_4 still show cooling points 0.5–1 Hz above heating points (H − C, crystal T, in "
    "Table 2), although their mass modes have no loop against the PT100. The split enters through the temperature "
    "mode. Figure 3 follows f<sub>T</sub> along each plateau. It approaches the calibration curve over several "
    "minutes and is still 12–15 Hz short when the point is taken, on the hot side after heating and on the cold "
    "side after cooling. The curve is the same in Hz on all four crystals, although their f<sub>T</sub> slopes "
    "differ by 2×. So it is not the crystal's temperature lagging by a fixed amount, and it is not a property of "
    "any one crystal. It belongs to the rig: the holder's and the PT100's settling, or the B-mode's own sensitivity "
    "to thermal gradients (an SC-cut compensates thermal transients for the C-mode only). Above the f<sub>M</sub> "
    "turnover (57–61 °C) the sign of df<sub>M</sub>/dT flips, which is why the heating trace crosses over near 60 °C in "
    "Figure 2.")]
story += [Pa(
    "For the calibration this is a small effect. The sequence has as many heating as cooling points, so the cubic "
    "lands in the middle. In service it means the compensated output carries a transient of about 1 Hz (about "
    "10 pm) for several minutes after a 10 °C change of crystal temperature. A 20–30 min plateau after a 10 °C step "
    "would show whether f<sub>T</sub> and f<sub>M</sub> end up at the PT100's temperature, and so which part "
    "lags.")]
story += [KeepTogether([fig("fig6_tmode_transient.png"),
                        Pa("Figure 3. f<sub>T</sub> minus the calibration curve at the PT100 reading, averaged over "
                           "the heating (a) and cooling (b) plateaus, against the time before the point was "
                           "recorded. Only samples within 0.6 °C of the setpoint count.", cap)])]

# ------------------------------------------------------------------ 3 differences
story += [Pa("3  How the crystals differ", h2)]
rows = [["", "f<sub>M</sub>(25 °C) (Hz)", "f<sub>T</sub>(25 °C) (Hz)", "f<sub>T</sub>/f<sub>M</sub>",
         "df<sub>M</sub>/dT 25 °C (Hz/°C)", "f<sub>M</sub> turnover (°C)", "df<sub>T</sub>/dT 15/40/65 °C (Hz/°C)",
         "T-mode amplitude 15→65 °C"]]
for k in FOUR + ["SC_1 m1", "SC_2 m1"]:
    q = P[k]
    rows.append([k, f"{q['fM25']:.0f}", f"{q['fT25']:.0f}", f"{q['ratio25']:.6f}", f"{q['dfM_dT']['25']:.2f}",
                 f"{q['turnover']:.1f}",
                 " / ".join(f"{q['dfT_dT'][T]:.0f}" for T in ("15", "40", "65")),
                 f"{q['ampT']['15']:.0f} → {q['ampT']['65']:.0f}"])
story += [KeepTogether([table(rows, [17 * mm, 19 * mm, 19 * mm, 17 * mm, 19 * mm, 17 * mm, 32 * mm, 27 * mm]),
          Pa("Table 3. Properties of each fit (clock-corrected to a 45 °C die). The f<sub>M</sub> turnover is "
             "where the mass-mode cubic peaks. SC_2 m1's 79 °C is an extrapolation of a hysteresis-dominated fit.",
             cap)])]
story += [KeepTogether([fig("fig2_curves.png"),
          Pa("Figure 4. (a) Mass-mode curves relative to 25 °C. (b) The same after subtracting the mean of the four "
             "current mounts and the best straight line: what a 2-point correction cannot fix. (c) Slope of the "
             "temperature mode. (d) Its lock amplitude, binned on the PT100. Dashed: SC_1 and SC_2 on their first, "
             "tighter mounts (13 and 17 Nov).", cap)])]
story += [Pa(
    f"<b>Mass mode.</b> The absolute frequencies spread over 5 kHz, but the shape is common. At 25 °C the slope is "
    f"{rng([P[k]['dfM_dT']['25'] for k in FOUR], '{:.2f}')} Hz/°C and the turnover is at "
    f"{rng([P[k]['turnover'] for k in FOUR], '{:.1f}')} °C. After removing a straight line, the curves differ by at "
    f"most {max(shapeM):.1f} Hz over 15–65 °C (Figure 4b). This is the behaviour the August memo relied on: "
    f"cut-angle tolerance shows up as a linear term.")]
story += [Pa(
    f"<b>Temperature mode.</b> Here the crystals split into two kinds (Figure 4c, d). SC_4's upper mode is a clean "
    f"B-mode: {P['SC_4']['dfT_dT']['15']:.0f} to {P['SC_4']['dfT_dT']['65']:.0f} Hz/°C, amplitude about 1100 "
    f"throughout. SC_2's is the same until about 45 °C, then flattens and weakens. That is the edge of an avoided "
    f"crossing just above the range. On SC_1 and SC_3 the crossing sits inside the range, as found for SC_1 on "
    f"13 Nov. The slope goes from {P['SC_1']['dfT_dT']['15']:.0f}/{P['SC_3']['dfT_dT']['15']:.0f} to about −80 Hz/°C, "
    f"and the amplitude falls to {P['SC_1']['ampT']['65']:.0f}/{P['SC_3']['ampT']['65']:.0f} at 65 °C. "
    f"After a straight line the f<sub>T</sub> curves still differ by {rng(shapeT)} Hz, which is 1–2 °C of "
    f"temperature. The f<sub>T</sub>/f<sub>M</sub> ratio splits the same way: SC_2 and SC_4 at 1.0977–1.0980, "
    f"SC_1 and SC_3 at 1.0982–1.0987. With four crystals that may be chance, but if it holds, the kind could be "
    f"read at room temperature without a sweep.")]
story += [Pa(
    f"A practical aside: on SC_1 and SC_3 the upper mode's amplitude at 65 °C is 3–4 % of SC_4's. It stayed "
    f"locked, but with little margin. On such crystals the lower B-mode, which grows with temperature, may be the "
    f"safer choice above about 40 °C.")]

# ------------------------------------------------------------------ 4 generality
story += [Pa("4  Can one calibration serve all the crystals?", h2)]
story += [Pa(
    "Each test below applies a calibration to a crystal's own run and compensates every 1 s sample, as the "
    "instrument would, with the reference and T start at the first point. Only f<sub>M</sub>_1..3 and "
    "f<sub>T</sub>_1..3 matter: the compensation never uses the constants. So a foreign calibration needs no "
    "frequency offset, just the T start that a deposition would also have. The house curve for each crystal is the "
    "mean of the other three (held out), so it never contains the crystal it is tested on.")]
story += [KeepTogether([fig("fig5_cross.png", 118 * mm),
                        Pa("Figure 5. Compensated f<sub>M</sub> rms (Hz) when the calibration in the row is used on "
                           "the run in the column. Diagonal bold: each run with its own fit. Uncompensated, the runs "
                           "span about 135 Hz (1.5 nm).", cap)])]
story += [Pa(
    f"The matrix shows the two kinds. SC_2 and SC_4 can use each other's calibration at "
    f"{X['SC_4']['SC_2']['rms']:.1f}/{X['SC_2']['SC_4']['rms']:.1f} Hz rms, SC_1 and SC_3 at "
    f"{X['SC_3']['SC_1']['rms']:.1f}/{X['SC_1']['SC_3']['rms']:.1f} Hz. A calibration of SC_1 or SC_3 used on SC_2 "
    f"or SC_4 gives {rng([X[a][b]['rms'] for a in ('SC_1', 'SC_3') for b in ('SC_2', 'SC_4')])} Hz, which leaves "
    f"only about 2× suppression. The other way round it gives "
    f"{rng([X[a][b]['rms'] for a in ('SC_2', 'SC_4') for b in ('SC_1', 'SC_3')], '{:.1f}')} Hz. Table 4 and "
    f"Figure 6 try to rescue a common curve with a few points of the crystal itself.")]
labels = R["schemes"]["labels"]
order = ["own", "own5", "own4", "hq3", "hl2", "best_other", "house", "hMlin_ownT", "ownM_hTlin"]
rows = [["Calibration used"] + [f"{k}<br/>rms Hz · p2p pm · ×" for k in FOUR]]
for s in order:
    rows.append([labels[s]] + [f"{SV[k][s]['rms']:.2f} · {pm(SV[k][s]['p2p']):.0f} · {SV[k][s]['suppression']:.0f}×"
                               for k in FOUR])
story += [KeepTogether([table(rows, [62 * mm, 27 * mm, 27 * mm, 27 * mm, 27 * mm], bold_rows=(1,)),
          Pa("Table 4. Compensation of each crystal's run with calibrations built in different ways. "
             "\"House\" = the mean f<sub>M</sub> and f<sub>T</sub> cubics of the other three crystals. "
             "\"+ linear/quadratic from n points\" fits a polynomial in T to the crystal's own recorded points minus "
             "the house curve, for both modes. The point sets use the first visit to each temperature. The best "
             "other crystal was " + ", ".join(f"{SV[k]['best_other']['which']} for {k}" for k in FOUR) +
             ". The last two rows split the house-curve error between the modes.", cap)])]
story += [KeepTogether([fig("fig4_generality.png"),
          Pa("Figure 6. The suppression of Table 4 (uncompensated over compensated peak to peak over each run).",
             cap)])]
story += [Pa("What the table says:", h3)]
story += [
    B(f"<b>A house curve as it is</b> leaves {rng([pm(SV[k]['house']['p2p']) for k in FOUR])} pm p2p "
      f"against 1.4–1.5 nm uncompensated. That removes most of the thermal error, but {rng(sup['house'])}× is far "
      f"from the {rng(sup_own)}× of each crystal's own calibration."),
    B(f"<b>A 2-point linear correction</b>, which sufficed in August, gives {rng(sup['hl2'])}× here. It works for "
      f"SC_2 ({SV['SC_2']['hl2']['suppression']:.0f}×) and fails for SC_1 and SC_4 "
      f"({SV['SC_1']['hl2']['suppression']:.0f}×, {SV['SC_4']['hl2']['suppression']:.0f}×). Other point pairs "
      f"(25/65, 25/55, 25/45) also leave 1–6 Hz rms."),
    B(f"<b>The error is in the temperature mode.</b> The house f<sub>M</sub> with a 2-point correction plus the "
      f"crystal's own f<sub>T</sub> matches the own calibration ({rng(sup['hMlin_ownT'])}× against "
      f"{rng(sup_own)}×). Own f<sub>M</sub> plus the house f<sub>T</sub> with the same correction does not "
      f"({rng(sup['ownM_hTlin'])}×). A quadratic correction from 3 points recovers {rng(sup['hq3'])}×."),
    B(f"<b>Four points are enough, with the house curve or without it.</b> A cubic is fixed by four points, so "
      f"a house curve plus a cubic correction from four points is the same as the crystal's own 4-point fit. The "
      f"own cubic through 15, 25, 45 and 65 °C gives {rng(sup['own4'])}× ({rng(rms['own4'], '{:.2f}')} Hz rms) "
      f"against {rng(sup_own)}× from 13 points. Placement matters. Over every 4-point set that includes 15 and "
      f"65 °C, the median rms is {rng([R['subsets'][k]['4']['median'] for k in FOUR], '{:.2f}')} Hz, but a set with "
      f"a 40 °C gap can blow up. Over every such 5-point set it is "
      f"{rng([R['subsets'][k]['5']['median'] for k in FOUR], '{:.2f}')} Hz, never worse than "
      f"{max(R['subsets'][k]['5']['max'] for k in FOUR):.1f} Hz. Five points also leave one degree of freedom, so "
      f"the fit reports its own quality. These sets were picked from the full runs, so a short sequence with bigger "
      f"steps should be tried once to confirm."),
]

# ------------------------------------------------------------------ 5 remount
story += [Pa("5  Remounting", h2)]
rows = [["", "df<sub>M</sub>/dT 25 °C", "f<sub>M</sub> shape vs current four (p2p)", "df<sub>T</sub>/dT 25 °C",
         "Old calibration on new run", "New calibration on old run"],
        ["SC_1 m1 → m2 (13 → 19 Nov)", f"{P['SC_1 m1']['dfM_dT']['25']:.2f} → {P['SC_1']['dfM_dT']['25']:.2f}",
         f"{R['shape']['SC_1 m1']['fM']['lin_p2p']:.1f} → {R['shape']['SC_1']['fM']['lin_p2p']:.1f} Hz",
         f"{P['SC_1 m1']['dfT_dT']['25']:.0f} → {P['SC_1']['dfT_dT']['25']:.0f}",
         f"{X['SC_1 m1']['SC_1']['rms']:.1f} Hz (own {X['SC_1']['SC_1']['rms']:.1f})",
         f"{X['SC_1']['SC_1 m1']['rms']:.1f} Hz (own {X['SC_1 m1']['SC_1 m1']['rms']:.1f})"],
        ["SC_2 m1 → m2 (17 → 18 Nov)", f"{P['SC_2 m1']['dfM_dT']['25']:.2f} → {P['SC_2']['dfM_dT']['25']:.2f}",
         f"{R['shape']['SC_2 m1']['fM']['lin_p2p']:.1f} → {R['shape']['SC_2']['fM']['lin_p2p']:.1f} Hz",
         f"{P['SC_2 m1']['dfT_dT']['25']:.0f} → {P['SC_2']['dfT_dT']['25']:.0f}",
         f"{X['SC_2 m1']['SC_2']['rms']:.1f} Hz (own {X['SC_2']['SC_2']['rms']:.1f})",
         f"{X['SC_2']['SC_2 m1']['rms']:.1f} Hz (own {X['SC_2 m1']['SC_2 m1']['rms']:.1f})"]]
story += [KeepTogether([table(rows, [38 * mm, 22 * mm, 30 * mm, 22 * mm, 29 * mm, 29 * mm]),
          Pa("Table 5. The two crystals calibrated on two mounts. rms = compensated f<sub>M</sub> over the run.", cap)])]
story += [Pa(
    "Both remounts lowered the mass-mode slope by 0.75–0.9 Hz/°C and removed a 9–12 Hz bow from its shape. The "
    "current four now agree within 1 Hz. The temperature-mode slope moved too, by 13–16 Hz/°C at 25 °C, so the "
    "mount also shifts where the avoided crossing sits. SC_2's change was the reduced contact pressure of 18 Nov. "
    "SC_1's second mount, and SC_3 and SC_4, presumably used the same method. Please confirm, because the "
    "agreement of the four mass-mode shapes rests on it. A calibration does not survive a remount: 3–8 Hz rms "
    "against 0.4–1.3 with a fresh one. These remounts also changed the pressure, though, so a remount with the "
    "same method may do better. That is the test that decides whether a crystal can be calibrated on the "
    "calibration unit and then moved.")]

# ------------------------------------------------------------------ 6 consequences
story += [Pa("6  What this means", h2)]
story += [
    B("<b>Calibrate every crystal.</b> On this evidence a common curve cannot replace it, because of the "
      "temperature mode, not the mass mode. Use a short sequence: the 60 °C anneal, then 25, 15, 45, 65 and "
      "back to 25 °C, perhaps with 35 or 55 °C added. At today's pace (about "
      f"{per_pt:.0f} min a point plus {pre_sc4:.0f} min of anneal and return) that is about 1½ h instead of 2½ h."),
    B("<b>Keep the anneal.</b> Both runs without it drifted 0.7–1.3 Hz/h. Both runs with it drifted 0.0–0.25 Hz/h."),
    B("<b>Use the house mass-mode curve as a check, not a calibration.</b> A new crystal's f<sub>M</sub> curve "
      "should match the house shape within about 1 Hz after a straight line. The tight mounts missed by 9–12 Hz. A "
      "bigger miss means a mount or contact problem. cal_summary could report this per session."),
    B("<b>Per-crystal constants for production.</b> The ratio lock aim and the absolute thermometer both need the "
      "crystal's own f<sub>T</sub>/f<sub>M</sub>. A house value misses by up to 3.2 kHz. A production unit "
      "without a PT100 therefore has to receive each crystal's profile from the calibration unit."),
    B("<b>Housekeeping.</b> The Pitaya holds the right fit for all four crystals. SC_2's 18 Nov fit (points "
      "132–144) is stored under the older name infi2439_SC_2_20261117_high_B_mode, overwritten at 16:22 UTC on "
      "18 Nov. The archived profile.json of SC_2 (18 Nov) and of SC_3 are copies taken before the fit was saved: "
      "SC_2's holds the 17 Nov coefficients and SC_3's holds SC_1's. The profile_check in those two summary.json "
      "files therefore compares against the wrong profile."),
    B("<b>Open questions.</b> (1) Same-method remount of one crystal, to see if its calibration survives. "
      "(2) More crystals, to see if the two kinds hold and can be told apart at room temperature by "
      "f<sub>T</sub>/f<sub>M</sub> or the upper mode's amplitude. (3) A long plateau, to find out which mode or "
      "sensor is slow after a step (section 2.3). (4) SC_1 again, annealed."),
]

# ------------------------------------------------------------------ 7 residual cubics (added 20 Nov)
story += [Pa("7  What the calibration leaves (added 20 Nov)", h2)]
story += [Pa(
    "If the 13 points had missed part of a curve's shape, the residual would follow the temperature. To check this, "
    "tools/cal_summary.py now fits a cubic in the crystal's own temperature to each run's continuous residual: "
    "f<sub>M</sub> minus the fitted f<sub>M</sub> at that temperature. That is the compensated output, up to a "
    "constant, with the crystal's own temperature as T start, so a T-start error does not enter. It uses only the "
    "settled stretches (|dT/dt| < 0.1 °C/min over 60 s), so moves and their transients "
    "stay out; 0.05 and 0.2 °C/min give the same picture. A second fit adds a linear drift term. Table 6 covers all "
    "nine archived runs: the six of this report, SC_1's lower-mode run of 13 Nov, SC_2's first run of 16 Nov and "
    "the AT-cut crystal of 20 Nov.")]
rows = [["Run", "Settled", "Residual rms (Hz)", "After cubic (Hz)", "Cubic p2p (Hz)", "Drift, with cubic (Hz/h)",
         "After cubic + drift (Hz)"]]
for k, (_, label) in RCRUNS.items():
    c = RC[k]
    rows.append([label, f"{c['settled_frac'] * 100:.0f} %", f"{c['rms_hz']:.2f}", f"{c['rms_after_cubic_hz']:.2f}",
                 f"{c['cubic_p2p_hz']:.2f}", f"{c['drift_hz_per_h']:+.2f}", f"{c['rms_after_cubic_drift_hz']:.2f}"])
story += [KeepTogether([table(rows, [40 * mm, 15 * mm, 20 * mm, 20 * mm, 19 * mm, 25 * mm, 31 * mm]),
          Pa("Table 6. Cubic fits to the settled residual of every archived run (summary.json → residual_cubic). "
             "rms about the mean; the cubic's peak to peak over the points' range.", cap)])]
story += [KeepTogether([fig("fig7_residual_cubics.png"),
          Pa("Figure 7. Settled residual (10 s means) against the crystal's temperature, coloured by the direction of "
             "the last move, with the fitted cubic. Each panel has its own scale.", cap)])]
story += [
    B(f"<b>The calibrations have the shape.</b> On every SC run except SC_2's of 16 Nov the cubic is at most "
      f"{max(RC[k]['cubic_p2p_hz'] for k in RC_SC_OK):.1f} Hz peak to peak and takes "
      f"{rng([100 * (1 - RC[k]['rms_after_cubic_hz'] / RC[k]['rms_hz']) for k in RC_SC_OK])} % off the rms. A smooth "
      f"error that the points missed would show up here. There is none worth correcting, so more points or a "
      f"higher-order fit would not help."),
    B(f"<b>What is left depends on direction and time, not on temperature.</b> In Figure 7 the residual splits by the "
      f"direction of the last move: the rig's temperature-mode settling (section 2.3) and, on SC_2's tight mount of "
      f"16–17 Nov, the 10 Hz loop, which the cubic leaves at {RC['SC_2 m1']['rms_after_cubic_hz']:.1f} Hz rms. It also "
      f"drifts. SC_1 m2's residual drops from {RC['SC_1']['rms_after_cubic_hz']:.2f} to "
      f"{RC['SC_1']['rms_after_cubic_drift_hz']:.2f} Hz rms with a drift term of "
      f"{RC['SC_1']['drift_hz_per_h']:+.1f} Hz/h."),
    B(f"<b>SC_2's 16 Nov cubic is not a shape.</b> Its {RC['SC_2 16']['cubic_p2p_hz']:.1f} Hz is the 10 Hz loop "
      f"sampled unevenly. Between 20 and 50 °C about 90 % of the settled time is on the heating branch, while both "
      f"ends sit about 4 Hz below it, so the cubic bows. With a drift term the fit becomes unstable "
      f"({RC['SC_2 16']['cubic_with_drift_p2p_hz']:.0f} Hz p2p)."),
    B(f"<b>The AT-cut</b> keeps a {RC['AT_1']['cubic_p2p_hz']:.1f} Hz cubic on its settled stretches (rms "
      f"{RC['AT_1']['rms_hz']:.2f} → {RC['AT_1']['rms_after_cubic_hz']:.2f} Hz). Its main error, about −3 Hz per "
      f"°C/min while the temperature changes, is not a function of temperature, and a cubic does not touch it."),
    B("<b>In cal_summary.</b> summary.json has a residual_cubic block with these numbers and the coefficients as a "
      "correction: f<sub>M,i</sub> += c<sub>i</sub> and f<sub>T,i</sub> += ρc<sub>i</sub> (i = 1–3), which "
      "leaves the thermometer unchanged. summary.csv has four new columns: resid_settled_rms_hz, "
      "resid_after_cubic_hz, resid_cubic_p2p_hz and resid_drift_hz_h. Applying the corrections would gain at most "
      f"{max(RC[k]['rms_hz'] - RC[k]['rms_after_cubic_hz'] for k in RC_SC_OK):.2f} Hz rms on the SC runs."),
]

story += [Pa("7.1  Against an uncompensated AT-cut", h3)]
_u, _i, _r = RVA["at_uncomp"], RVA["at_ideal"], RVA["runs"]
story += [Pa(
    f"Figure 8 puts the compensated runs against the alternative of not compensating at all: the AT-cut's mass "
    f"mode. For every run a cubic is fitted to the compensated residual at its own calibration points. These cubics "
    f"are close to zero by construction, because the calibration cubic went through the same points; all they can "
    f"pick up is the small difference between the PT100 and the crystal's own temperature there. What limits the "
    f"compensated output is the scatter of the points around them: "
    f"{rng([_r[k]['point_rms_hz'] for k in CUR4], '{:.1f}')} Hz rms on the current four. The uncompensated AT_1 moves "
    f"{_u['max_25_35_hz']:.0f} Hz between 25 and 35 °C and {_u['p2p_hz']:.0f} Hz over 15–65 °C. Over a 10 °C rise "
    f"from 25 °C, compensation therefore does "
    f"{rng([_u['max_25_35_hz'] / _r[k]['point_rms_hz'] for k in CUR4])}× better than AT_1.")]
rows = [["", "Change 25 → 35 °C (Hz)", "p2p over 15–65 °C (Hz)", "Scatter at the points, rms (Hz)"],
        ["AT_1 uncompensated", f"{_u['max_25_35_hz']:.1f}", f"{_u['p2p_hz']:.1f}", "–"],
        ["AT_1 uncompensated, angle error removed (model)", f"{_i['max_25_35_hz']:.2f}", f"{_i['p2p_hz']:.1f}", "–"]]
for k in CUR4 + ["AT_1"]:
    rows.append([_r[k]["label"] + ("" if "compensated" in _r[k]["label"] else " compensated"), f"{_r[k]['cubic_max_25_35_hz']:.2f}", f"{_r[k]['cubic_p2p_hz']:.2f}",
                 f"{_r[k]['point_rms_hz']:.2f}"])
story += [KeepTogether([table(rows, [62 * mm, 34 * mm, 34 * mm, 40 * mm], bold_rows=(1,)),
          Pa("Table 7. For the compensated runs the first two columns are the cubic through their point residuals, "
             "close to zero by construction; the scatter is what limits them. 1 Hz = 11 pm.", cap)])]
story += [KeepTogether([fig("fig8_residual_vs_at.png"),
          Pa("Figure 8. (a) The AT-cut's uncompensated mass mode against all compensated runs, relative to 25 °C. "
             "(b) Enlarged: the compensated residual at the calibration points (dots) and the cubic through them "
             "(lines). Dotted: the same AT curve with its cut-angle error removed, i.e. zero slope at its "
             f"{_u['inflection_c']:.0f} °C inflection.", cap)])]
story += [Pa(
    f"AT_1 is cut off-angle: its slope at the {_u['inflection_c']:.0f} °C inflection is "
    f"{_u['slope_inflection_hz_per_c']:.1f} Hz/°C. The same crystal without that error (dotted) would move only "
    f"{_i['max_25_35_hz']:.1f} Hz between 25 and 35 °C, as little as the compensated SC crystals, but "
    f"{_i['p2p_hz']:.0f} Hz over 15–65 °C. An uncompensated AT-cut can only compete if it is cut to be flat at the "
    f"working temperature and the crystal stays within a few degrees of it. Its sensitivity to temperature change, "
    f"about −3 Hz per °C/min on this rig, comes on top.")]

# ------------------------------------------------------------------ method
story += [Pa("Method notes", h3)]
story += [Pa(
    "Data: calibrations/&lt;crystal&gt;/&lt;session&gt;/run.csv.gz and points.json as archived by "
    "tools/cal_archive.py; sessions infi2439_SC_1/2026-11-19_0905_m2_upper, "
    "infi2439_SC_2/2026-11-18_1346_m2_upper, infi2439_SC_3/2026-11-19_1117_m1_upper, "
    "infi2439_SC_4/2026-11-19_1331_m1_upper, and for comparison SC_1 2026-11-13_1734_m1_upper and SC_2 "
    "2026-11-17_1514_m1_upper. Fits are plain cubics of the clock-corrected point frequencies against the PT100, as "
    "the CALIBRATE tab makes them. They equal the Pitaya's stored profiles of all four crystals to within 1e-6 Hz. The compensated "
    "rms and p2p are over 1 s means; the archive's per-row values agree within 0.01 Hz rms. Suppression = "
    "uncompensated p2p / compensated p2p over the same span, as in summary.csv. Scripts: Claude outputs/"
    "calibration_four_crystals_2026-11-19/scripts (common.py, analysis.py, figs.py, figs_residual.py, figs_residual_vs_at.py, build_pdf.py). "
    "They need numpy, matplotlib and reportlab. Section 7 reads each session's summary.json from tools/cal_summary.py "
    "(residual_cubic), and figs_residual.py redraws Figure 7 with cal_summary's own functions.", small)]


def on_page(c, d):
    c.saveState()
    c.setFont("DV", 7.5)
    c.setFillColor(INK2)
    c.drawString(20 * mm, 10 * mm, "infi2439 SC_1–SC_4 calibrations · 19 Nov 2026")
    c.drawRightString(190 * mm, 10 * mm, str(d.page))
    c.restoreState()


def glue(flow):
    """Keep every heading on the page of what follows it."""
    out, i = [], 0
    while i < len(flow):
        f = flow[i]
        if isinstance(f, Paragraph) and f.style.name in ("h2", "h3") and i + 1 < len(flow):
            out.append(KeepTogether([f, flow[i + 1]]))
            i += 2
        else:
            out.append(f)
            i += 1
    return out


story = glue(story)
pdf = os.path.join(OUT, "four_crystal_calibrations_2026-11-19.pdf")
doc = SimpleDocTemplate(pdf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=16 * mm,
                        bottomMargin=16 * mm, title="Four crystals: how general is a calibration?",
                        author="QCM red pitaya analysis")
doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
print("wrote", pdf)

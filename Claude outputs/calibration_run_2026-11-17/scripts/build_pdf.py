"""Build the calibration-check PDF for run qcm_run_2026-11-17_151450."""
import os, re, sys
import numpy as np
import matplotlib
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle,
                                PageBreak, KeepTogether)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from common import *

OUT = sys.argv[1]
FD = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
pdfmetrics.registerFont(TTFont("DV", os.path.join(FD, "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DV-B", os.path.join(FD, "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DV-I", os.path.join(FD, "DejaVuSans-Oblique.ttf")))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV-I", boldItalic="DV-B")

INK, INK2, RULE, TINT = colors.HexColor("#0b0b0b"), colors.HexColor("#52514e"), colors.HexColor("#c3c2b7"), colors.HexColor("#f3f2ee")
HEAT, COOL = colors.HexColor("#eb6834"), colors.HexColor("#2a78d6")
base = ParagraphStyle("b", fontName="DV", fontSize=9.2, leading=13, textColor=INK, alignment=TA_LEFT, spaceAfter=5)
small = ParagraphStyle("s", parent=base, fontSize=8, leading=10.5, textColor=INK2)
cap = ParagraphStyle("c", parent=base, fontSize=8, leading=10.5, textColor=INK2, spaceBefore=2, spaceAfter=10)
h1 = ParagraphStyle("h1", parent=base, fontName="DV-B", fontSize=17, leading=21, spaceAfter=3)
h2 = ParagraphStyle("h2", parent=base, fontName="DV-B", fontSize=12, leading=15, spaceBefore=10, spaceAfter=5)
h3 = ParagraphStyle("h3", parent=base, fontName="DV-B", fontSize=9.6, leading=13, spaceBefore=6, spaceAfter=3)
bul = ParagraphStyle("bu", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=3, bulletFontName="DV")
cell = ParagraphStyle("cell", parent=base, fontSize=8, leading=10, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="DV-B")


def P(t, s=base):
    return Paragraph(t, s)


def B(t):
    return Paragraph(t, bul, bulletText="•")


def fig(name, width=170 * mm):
    path = os.path.join(OUT, name)
    from PIL import Image as PI
    w, h = PI.open(path).size
    return Image(path, width=width, height=width * h / w)


def mn(x):
    """Typographic minus for numbers; no signed zero."""
    x = re.sub(r"[+-]0\.0(?![0-9])", "0.0", x)
    return re.sub(r"(?<![A-Za-z_0-9])-(?=[0-9])", "−", x)


def table(rows, widths, header=1, align_right_from=1, zebra=True):
    data = [[Paragraph(mn(str(c)), cellb if i < header else cell) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, hAlign="LEFT")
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


# ---------------- numbers ----------------
p = profile()
C = np.load(os.path.join(D, "compare.npy"), allow_pickle=True).item()
Hm = np.load(os.path.join(D, "hmodel.npy"), allow_pickle=True).item()
PM = np.load(os.path.join(D, "pointmetric.npy"), allow_pickle=True).item()
Pts = [q for q in points() if q["id"] >= 105]
dirs = ["start", "cooling", "heating", "heating", "heating", "heating", "heating",
        "cooling", "cooling", "cooling", "cooling", "cooling", "heating"]
came = ["(run start)", "from 25", "from 15", "from 25", "from 35", "from 45", "from 55",
        "from 65", "from 60", "from 50", "from 40", "from 30", "from 20"]
T = np.array([q["temperature"] for q in Pts])
fM = np.array([q["fMc"] for q in Pts])
fT = np.array([q["fTc"] for q in Pts])
Tx, r = resid(p, fM, fT)
loo = []
for i in range(len(Pts)):
    k = np.arange(len(Pts)) != i
    pp = dict(p)
    a = np.polyfit(T[k], fM[k], 3); b = np.polyfit(T[k], fT[k], 3)
    for j, key in enumerate("3210"):
        pp["fM_" + key] = a[j]; pp["fT_" + key] = b[j]
    loo.append(resid(pp, fM[i:i + 1], fT[i:i + 1])[1][0])
loo = np.array(loo)
cM = np.polyfit(T, fM, 3)
fit_ok = np.allclose(cM[::-1], [p["fM_0"], p["fM_1"], p["fM_2"], p["fM_3"]], rtol=1e-7)
rms_pts, rms_loo = np.sqrt(np.mean(r ** 2)), np.sqrt(np.mean(loo ** 2))
heat_idx = [i for i, d in enumerate(dirs) if d == "heating" and i != 12]
cool_idx = [i for i, d in enumerate(dirs) if d == "cooling" and i != 1]
c17 = C["17"]["c"]


def branch(c, TT, off):
    u = (TT - 40) / 25
    return sum(c[off + k] * u ** k for k in range(4))


z = np.load(os.path.join(D, "cont.npz"))
po = profile("infi2439_SC_2_20261113_high_B_mode")
Tn, rn = resid(p, z["fMc"], z["fTc"]); To, ro = resid(po, z["fMc"], z["fTc"])
i25 = np.argmin(np.abs(Tn - 25)); dd = (ro - rn) - (ro - rn)[i25]
prof_diff = {TT: np.median(dd[np.abs(Tn - TT) < 0.3]) for TT in (15, 25, 35, 45, 55, 65)}
logged = z["comp_logged"]
logged_p2p = np.nanmax(logged) - np.nanmin(logged)
new_p2p = np.nanmax(rn) - np.nanmin(rn)
NM = 1.33e-7 / 12020 * 1e9   # nm per Hz at 12.02 g/cm3
gap40 = branch(c17, 40, 0) - branch(c17, 40, 4)
R16 = C["16"]; ok16 = Hm["ok16"]; late = R16["t"][ok16] > 60
r16 = R16["r"][ok16]
rms16_alone = np.sqrt(np.mean((r16[late] - r16[late].mean()) ** 2))
rms16_model = np.sqrt(np.mean(Hm["e16"][late] ** 2))
rate17 = c17[8]
maxrate = np.nanmax(np.abs(C["17"]["rate"][C["17"]["legH"] | C["17"]["legC"]]))

# ---------------- document ----------------
story = []
story.append(P("Calibration check: 17 Nov 2026 run", h1))
story.append(P("Run <b>qcm_run_2026-11-17_151450</b> (15:14–18:19 UTC) · crystal infi2439_SC_2, upper B-mode · "
               "points 105–117 · profile <b>infi2439_SC_2_20261117_high_B_mode</b> (saved 18:21 UTC)", small))
story.append(Spacer(1, 8))

story.append(P("Short answers", h2))
story.append(B(f"<b>The fit is right, but this crystal limits it.</b> The profile is exactly the cubic through the 13 "
               f"clock-corrected points. The points were properly settled. The residual of {rms_pts:.1f} Hz rms "
               f"(leave-one-out {rms_loo:.1f} Hz) is not fit error. The points fall on two branches. The heating points at 25–55 °C "
               f"sit +3.4 to +5.0 Hz above the profile, the cooling points at 30–50 °C −4.0 to −5.9 Hz below it. "
               f"The points near the turning ends (15, 20, 60, 65 °C) and the last 25 °C point lie in between."))
story.append(B(f"<b>That is hysteresis, {gap40:.0f} Hz wide at 35–40 °C</b> (≈ {gap40 * NM:.2f} nm at 12.02 g/cm³). "
               "It closes at the turning points (15 and 65 °C). Which branch you are on depends on which way the crystal "
               "last moved, and how far."))
story.append(B(f"<b>It is not the slope (ramp rate).</b> The residual changes only while the temperature moves. "
               f"After that it holds its new value for the rest of the 10–15 min plateau, with no decay. "
               f"A fitted rate term is only {rate17:+.2f} Hz per °C/min: under 1.2 Hz at the fastest steps "
               f"({maxrate:.0f} °C/min), and zero where the points are taken. "
               "On 13 Nov the old crystal (SC_1) went through the same holder and the same kind of TEC steps and showed "
               "about 1 Hz, on its lower and its upper B-mode alike."))
story.append(B(f"<b>The B-mode does not matter.</b> The loop is in the mass mode. fM against the PT100 alone, with no "
               f"B-mode involved, shows it just as wide ({PM['17 Nov SC_2 upper']['pt100']:.1f} Hz). On SC_2 the lower "
               "B-mode would show the same loop, so not being able to lock it costs nothing here."))
story.append(B("<b>It is not a slope error in the calibration curve either.</b> Each branch on its own is a smooth curve "
               "(0.36 Hz rms). The profile runs within ±0.6 Hz of the mid-line between the two branches. That is the "
               "best any single curve can do."))
story.append(B("<b>It is reproducible.</b> The 16 Nov run on this crystal gave the same loop (10.6 / 12.1 / 8.6 Hz at "
               "30 / 40 / 50 °C, against 10.0 / 11.2 / 8.6 today). A second full cycle did not train it down. "
               "The 16 Nov and 17 Nov profiles differ by at most 1.8 Hz."))
story.append(Spacer(1, 4))
verdict = Table([[Paragraph(
    "<b>Verdict.</b> Keep the 17 Nov profile: as a single curve it is valid and well centred. Expect compensation "
    "errors set by the hysteresis: about 0.6–0.8 Hz per °C for the first ~10 °C that the crystal moves against "
    "its previous direction, saturating near 11 Hz (0.12 nm) after ~20 °C. Re-calibrating will not remove it. "
    "Find out whether it comes from the mount or from the crystal (section 5).", base)]],
    colWidths=[170 * mm])
verdict.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), TINT), ("LINEBEFORE", (0, 0), (0, -1), 2.5, INK),
                             ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                             ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
story.append(verdict)
story.append(PageBreak())

story.append(P("1  The run and the points", h2))
story.append(P("The sequence was 25, 15, 25, 35, 45, 55, 65, 60, 50, 40, 30, 20, 25 °C, with all 13 points taken "
               "automatically (PT100 source, 60 s window, fT drift limit 2 Hz/min). Both modes stayed locked for the whole "
               "run. The temperature mode's amplitude fell from 1170 at 15 °C to 335–410 at 60–65 °C, "
               "with a minimum of 214 at the start of the 60 → 50 °C step. The Zynq die stayed between 47.1 and 47.5 °C, so the "
               "board-clock correction (0.25 ppm/°C) moved the frequencies by less than 0.7 Hz over the run."))
story.append(KeepTogether([fig("fig1_overview.png"), P("Figure 1. Top: crystal temperature solved from the two modes with the new profile (colour) and the PT100 "
               "(grey). Bottom: compensation residual = clock-corrected fM minus the profile's fM at that crystal "
               "temperature. ▲ = point approached while heating, ▼ = while cooling. 1 Hz ≈ 0.011 nm at 12.02 g/cm³.", cap)]))

rows = [["Point", "Approach", "PT100 (°C)", "Crystal − PT100 (°C)", "Residual (Hz)", "Leave-one-out (Hz)",
         "fM drift (Hz/min)", "fT drift (Hz/min)"]]
for i, q in enumerate(Pts):
    d = dirs[i]
    tag = {"heating": "<font color='#eb6834'>▲</font> heating", "cooling": "<font color='#2a78d6'>▼</font> cooling"}.get(d, "start")
    rows.append([str(q["id"]), f"{tag} {came[i]}", f"{q['temperature']:.2f}", f"{Tx[i] - T[i]:+.3f}", f"{r[i]:+.2f}",
                 f"{loo[i]:+.2f}", f"{q['fM_drift']:+.3f}", f"{q['fT_drift']:+.2f}"])
rows.append(["rms", "", "", "", f"{rms_pts:.2f}", f"{rms_loo:.2f}", "", ""])
story.append(KeepTogether([table(rows, [12 * mm, 36 * mm, 17 * mm, 23 * mm, 19 * mm, 22 * mm, 20 * mm, 21 * mm]),
                           P("Table 1. The 13 points against the saved profile. Drifts are the recorder's own, over each point's "
                             "60 s window: all well inside the limits. The crystal thermometer agrees with the PT100 to "
                             "±0.14 °C. The three 25 °C points spread by 3.7 Hz: 105 (start), 107 (from 15 °C) and 117 "
                             "(from 20 °C, after the cooling leg).", cap)]))
story.append(P(f"Profile check: refitting the clock-corrected points with numpy gives the saved coefficients to 1e-8 "
               f"({'match' if fit_ok else 'NO MATCH'}). The fT side fits the PT100 to ±18 Hz (±0.1 °C). That spread "
               "is the PT100 lagging the crystal and does not affect the compensation, which uses only the relation between the two modes.", base))

story.append(P("2  The residual is a hysteresis loop", h2))
story.append(P("Plotted against the crystal's own temperature, the continuous record traces a loop (figure 2). The heating "
               "leg (15 → 65 °C) runs along an upper branch, the cooling leg (65 → 20 °C) along a lower one. Each branch "
               "is a smooth curve; a cubic per branch describes all the continuous data, ramps included, to 0.36 Hz rms. "
               "The two branches meet at the turning points and are furthest apart in the middle.", base))
story.append(KeepTogether([fig("fig2_loop.png"), P("Figure 2. Residual against crystal temperature. Thin lines: the 1 s data of each leg. Thick lines: cubic "
               "fits per branch. Dashed: the mid-line between the branches. Grey: the first 25 → 15 °C move and the "
               "final 20 → 25 °C move, which belong to neither long leg.", cap)]))
rows = [["Crystal T (°C)", "Heating branch (Hz)", "Cooling branch (Hz)", "Gap (Hz)", "Gap (nm)", "Mid-line vs profile (Hz)"]]
for TT in (20, 25, 30, 35, 40, 45, 50, 55, 60):
    h, c = branch(c17, TT, 0), branch(c17, TT, 4)
    rows.append([f"{TT}", f"{h:+.1f}", f"{c:+.1f}", f"{h - c:.1f}", f"{(h - c) * NM:.3f}", f"{(h + c) / 2:+.2f}"])
story.append(KeepTogether([table(rows, [24 * mm, 29 * mm, 29 * mm, 20 * mm, 20 * mm, 36 * mm]),
                           P("Table 2. Branches from the continuous data (relative to the saved profile). The gap is the "
                             "full width of the loop. The profile sits within ±0.6 Hz of the mid-line.", cap)]))
story.append(P("<b>How the gap opens.</b> After a reversal the gap grows by about 0.6–0.8 Hz per °C: 4 Hz after 5 °C "
               "(15 → 20 °C: 4.2; 65 → 60 °C: 3.1), 6–8 Hz after 10 °C, 8.6–10 Hz after 15 °C, and about 11 Hz after "
               "20–25 °C, where it saturates. The size of the error depends on how far the crystal has moved against its "
               "previous direction, not on how fast it moved.", base))

story.append(P("3  Is it the slope?", h2))
story.append(P("If 'the slope' means how fast the TEC ramps, three tests say no. A fourth shows which mode carries the loop.", base))
story.append(P("<b>(a) The residual stops when the temperature stops.</b> Aligning all 12 steps on their start (figure 3, "
               "left) shows the residual moving only during the first 2–5 minutes, while dT/dt is non-zero. After that it "
               "holds its new value for the rest of the plateau. A rate effect, such as a thermal gradient or a lag between "
               "the two modes, would die away within the holder's time constant (about 5 min) once the ramp stops. Here "
               "the offset stays, unchanged, until the next step.", base))
story.append(P(f"<b>(b) The rate term is small.</b> With the two branches removed, what is left correlates with dT/dt at "
               f"{rate17:+.2f} Hz per °C/min (figure 3, right): 0.30 instead of 0.36 Hz rms. Producing the 11 Hz gap with "
               f"that coefficient would take about 90 °C/min. On a 2 Hz/min-settled point (≈ 0.01 °C/min) the term is 0.001 Hz.", base))
story.append(KeepTogether([fig("fig3_rate.png"), P("Figure 3. Left: residual change since the previous point, and the crystal's dT/dt, for every step, aligned "
               "on the start of the move. Right: residual minus its branch curve against dT/dt (all samples of both legs), "
               "with the fitted rate term. The dotted lines mark ± half the branch gap for scale.", cap)]))
story.append(P("<b>(c) Same steps, other crystal, both B-modes.</b> On 13 Nov the old crystal (SC_1) was calibrated twice "
               "on the same holder, TEC hardware and sequence: first on its upper B-mode (17:34 UTC), then on its lower "
               "B-mode (20:07 UTC). Its steps were as fast as today's (up to 9.7 °C/min). Both loops are about 1 Hz wide; "
               "the new crystal's are 11–12 Hz (figure 4, table 3).", base))
story.append(KeepTogether([fig("fig4_four_runs.png"), P("Figure 4. The same analysis on four runs, each relative to a cubic through its own "
               "points and centred on its own mid-line at 40 °C. Top: the old crystal on its two B-modes. Bottom: the new "
               "crystal on its upper B-mode, on two days. The 16 Nov cooling leg ends at 30 °C.", cap)]))
rows = [["Run", "Crystal · B-mode", "Gap at 30 / 40 / 50 °C (Hz)", "Points H−C, via B-mode (Hz)",
         "Points H−C, PT100 only (Hz)", "Rate term (Hz per °C/min)", "Fastest step (°C/min)"]]
for key, run, label, pm in [("13u", "13 Nov 17:34", "SC_1 · upper", "13 Nov SC_1 upper"),
                            ("13", "13 Nov 20:07", "SC_1 · lower", "13 Nov SC_1 lower"),
                            ("16", "16 Nov 10:19", "SC_2 · upper", "16 Nov SC_2 upper"),
                            ("17", "17 Nov 15:14", "SC_2 · upper", "17 Nov SC_2 upper")]:
    Q = C[key]
    lg = Q["legH"] | Q["legC"]
    rows.append([run, label, " / ".join(f"{Q['gaps'][TT]:.1f}" for TT in (30, 40, 50)),
                 f"{PM[pm]['crystal']:.1f}", f"{PM[pm]['pt100']:.1f}", f"{Q['c'][8]:+.2f}",
                 f"{np.nanmax(np.abs(Q['rate'][lg])):.1f}"])
story.append(KeepTogether([table(rows, [22 * mm, 22 * mm, 28 * mm, 25 * mm, 25 * mm, 24 * mm, 22 * mm]),
                           P("Table 3. Hysteresis on both crystals and both B-modes. Gap: heating branch minus cooling branch "
                             "from the continuous data, as in figure 2. Points H−C: mean residual of the heating points at "
                             "25–55 °C minus that of the cooling points at 30–50 °C. 'Via B-mode' uses the crystal's own solved "
                             "temperature; 'PT100 only' fits fM as a cubic in the PT100 reading and uses no B-mode at all.", cap)]))
story.append(P("<b>(d) The loop is in the mass mode, not in the B-mode.</b> The B-mode only serves as the thermometer. "
               "If the hysteresis were in the thermometer, fM against an independent thermometer would show no loop. "
               f"Against the PT100 alone, though, SC_2's points split by {PM['17 Nov SC_2 upper']['pt100']:.1f} Hz today and "
               f"{PM['16 Nov SC_2 upper']['pt100']:.1f} Hz on 16 Nov. That is as much as through the B-mode "
               f"({PM['17 Nov SC_2 upper']['crystal']:.1f} and {PM['16 Nov SC_2 upper']['crystal']:.1f} Hz). The B-mode itself reads "
               "only 0.04 °C apart between heating and cooling (fT about 8 Hz), which would move the compensation by about 0.2 Hz. "
               "So fM shifts by itself, by about 10 Hz, at a fixed temperature.", base))
story.append(P("This answers the mode question. On SC_1 the two B-modes give the same narrow loop "
               f"({PM['13 Nov SC_1 upper']['crystal']:.1f} and {PM['13 Nov SC_1 lower']['crystal']:.1f} Hz), because they share "
               "the same mass mode. On SC_2 the lower B-mode would give the thermometer a different curve, but it "
               "would compensate the same hysteretic fM. It would show the same ~10 Hz loop. The difference is between "
               "the crystals, not the modes, so being unable to lock SC_2's lower B-mode at room temperature costs nothing "
               "on this metric. One more difference in table 3: the small rate term has opposite signs on the two crystals "
               "(−0.1 on SC_1, +0.1 on SC_2 Hz per °C/min). At these sizes it does not matter.", base))
story.append(P("If 'the slope' means the slope of the calibration curve, that is ruled out too. A wrong slope or shape gives "
               "a residual that depends on temperature only, the same in both directions. Here the two directions differ "
               "by up to 11 Hz at the same temperature.", base))

story.append(P("4  What you saw during the run", h2))
story.append(P(mn(f"During this run the instrument compensated with the previous profile (infi2439_SC_2_20261113_high_B_mode, "
               f"from the 16 Nov points). Its compensated mass frequency wandered by {logged_p2p:.1f} Hz peak-to-peak. With "
               f"the new profile the same data still give {new_p2p:.1f} Hz. The two profiles differ in compensation by "
               f"{prof_diff[15]:+.1f}, {prof_diff[25]:+.1f}, {prof_diff[35]:+.1f}, {prof_diff[45]:+.1f}, {prof_diff[55]:+.1f} "
               f"and {prof_diff[65]:+.1f} Hz at 15, 25, 35, 45, 55 and 65 °C (relative to 25 °C). Each is an average across "
               "the same loop, so the new calibration agrees with the old one, and neither can remove the loop."), base))

story.append(P("5  Where it comes from, and what to do", h2))
story.append(P("<b>Likely source.</b> The rig, TEC and sequence were the same for both crystals, and the B-mode makes no "
               "difference (section 3d). Only the crystal and its seating in the holder changed, and the loop grew about 9×. Frequency hysteresis on temperature cycling is "
               "commonly put down to mount stress with friction (the contacts slip at a threshold and keep their new force) or "
               "to stress in the electrodes. Pressing on the crystal-side BNC already shifted the frequency with the old "
               "crystal, so this holder does pass force to the crystal. This is not proven: the test below separates "
               "mount from crystal.", base))
story.append(P("Recommendations", h3))
story.append(B("<b>Keep the 17 Nov profile.</b> It is the right single curve: centred within ±0.6 Hz. A branch-only "
               "calibration is better only if the crystal will ever move in one direction."))
story.append(B("<b>Reseat test (about 1 h per loop).</b> Run a short loop now as a baseline: 25 → 35 → 45 → 35 → 25 °C, "
               "with points at each. Today's data predict 6–8 Hz between the two 35 °C points. Then take the crystal out, "
               "mount it again (rotated, if the holder allows) and repeat the loop. If the gap changes clearly, the mount "
               "is the cause; if it stays the same, the crystal is. A third crystal in the same holder settles it."))
story.append(B("<b>In deposition, keep the crystal temperature steady</b> and zero just before starting. Every °C the "
               "crystal moves against its previous direction costs about 0.7 Hz (0.008 nm), up to ~11 Hz (0.12 nm)."))
story.append(B("<b>Calibration procedure is fine.</b> The interleaved sequence is what exposed this. Longer soaks or "
               "slower ramps would give the same points: the plateaus show no decay."))
story.append(B(f"<b>Option: a hysteresis-aware compensation.</b> The loop is predictable from the crystal's own temperature "
               f"history. One state variable, driven by the solved temperature (it moves towards +1 while heating and −1 while cooling, "
               f"over a span of {Hm['theta']:.0f} °C), was fitted on today's run and applied unchanged to the 16 Nov run. It cut "
               f"the residual from {rms16_alone:.1f} to {rms16_model:.1f} Hz rms (figure 5). It is a proof of concept only: "
               "it does not know the state at power-up, and it has not been tested with radiant heating from a source."))
story.append(Spacer(1, 4))
story.append(KeepTogether([fig("fig5_state_model.png"), P("Figure 5. Held-out check of the state model on the 16 Nov run. Grey: residual with the 17 Nov profile "
               "alone. Black: after subtracting the state model fitted on 17 Nov. Only an offset and the unknown starting "
               "state were refitted. The first hour is not scored because the crystal's earlier history is unknown.", cap)]))

story.append(P("Method", h3))
story.append(P("Data: the run CSV at 10 Hz, averaged to 1 s. The points and profile were copied from the Pitaya "
               "(data/calibration/points.json, data/crystals). Both frequencies were divided by 1 + κ(T<sub>die,lagged</sub> − 45 °C)·10<super>−6</super> "
               "with κ = 0.25 ppm/°C and an 8 min lag, as the instrument does. The crystal temperature is solved from "
               "the mass-free combination fT − ρ·fM (ρ = fT<sub>0</sub>/fM<sub>0</sub>), as in absolute_temperature(). The residual is fM "
               "minus the profile's fM at that temperature. Ramp rate: derivative of the 30 s-smoothed solved temperature. "
               "Branch fit: one cubic in T per leg plus a shared rate term, by least squares over every 1 s sample of both legs. "
               "The same code was run on the 16 Nov log (5 s rows) and on both 13 Nov logs (10 Hz; SC_1 upper mode "
               "qcm_run_2026-11-13_173452, points 48–60; lower mode qcm_run_2026-11-13_200724, points 62–74).", small))

doc = SimpleDocTemplate(os.path.join(OUT, "calibration_check_2026-11-17.pdf"), pagesize=A4,
                        leftMargin=20 * mm, rightMargin=20 * mm, topMargin=17 * mm, bottomMargin=17 * mm,
                        title="Calibration check 17 Nov 2026", author="QCM analysis")


def footer(canvas, doc_):
    canvas.saveState()
    canvas.setFont("DV", 7.5)
    canvas.setFillColor(INK2)
    canvas.drawString(20 * mm, 10 * mm, "QCM calibration check · qcm_run_2026-11-17_151450")
    canvas.drawRightString(190 * mm, 10 * mm, f"{doc_.page}")
    canvas.restoreState()


doc.build(story, onFirstPage=footer, onLaterPages=footer)
print("written", fit_ok, rms_pts, rms_loo, gap40, logged_p2p, new_p2p, rms16_alone, rms16_model, Hm["theta"])

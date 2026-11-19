"""Remount check for infi2439_SC_2: m1 (16, 17 Nov) vs m2 (18 Nov)."""
import gzip, csv, json, math, os, sys
import numpy as np

REPO = r"D:\Repos\QCM_red_pitaya"
sys.path.insert(0, os.path.join(REPO, "tools"))
import cal_summary as cs  # noqa: E402

ROOT = os.path.join(REPO, "calibrations", "infi2439_SC_2")
SESS = ["2026-11-16_1019_m1_upper", "2026-11-17_1514_m1_upper", "2026-11-18_1346_m2_upper"]
HERE = os.path.dirname(os.path.abspath(__file__))


def raw(path, cols):
    out = {c: [] for c in cols}
    ev = []
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("event_type"):
                ev.append((row["timestamp_s"], row["event_type"], (row.get("event_detail") or "")[:120]))
                continue
            for c in cols:
                v = row.get(c)
                try:
                    out[c].append(float(v) if v not in (None, "") else math.nan)
                except ValueError:
                    out[c].append(math.nan)
    return {c: np.asarray(v) for c, v in out.items()}, ev


COLS = ["timestamp_s", "freq_mass_hz", "freq_temp_hz", "amp_mass", "amp_temp", "lock_mass", "lock_temp",
        "pt100_c", "tec_on", "tec_setpoint_c", "zynq_die_c", "quality_mass"]

print("== amplitudes near 25 degC (locked) ==")
for s in SESS:
    a, ev = raw(os.path.join(ROOT, s, "run.csv.gz"), COLS)
    st = json.load(open(os.path.join(ROOT, s, "settings_at_start.json")))
    osc = st.get("oscillators", st.get("settings", {}).get("oscillators"))
    m = (a["lock_mass"] > 0.5) & (abs(a["pt100_c"] - 25) < 1)
    m60 = (a["lock_mass"] > 0.5) & (abs(a["pt100_c"] - 60) < 1)
    print(s, "amp_mass@25", np.nanmedian(a["amp_mass"][m]), "@60", np.nanmedian(a["amp_mass"][m60]),
          "amp_temp@25", np.nanmedian(a["amp_temp"][m]), "gain", osc and {k: (v.get("manual_gain"), v.get("agc_enabled")) for k, v in osc.items()})

print("\n== morning runs ==")
for r in ["qcm_run_2026-11-18_091149", "qcm_run_2026-11-18_113244"]:
    a, ev = raw(os.path.join(HERE, "dl", r + ".csv.gz"), COLS)
    t = a["timestamp_s"]
    ok = np.isfinite(t)
    t0 = t[ok][0]
    print(r, "rows", ok.sum(), "dur min", (t[ok][-1] - t0) / 60)
    for e in ev:
        print("   ", round((float(e[0]) - t0) / 60, 1), e[1], e[2][:100])
    # 5 min bins
    tb = ((t - t0) // 300).astype(int)
    for b in range(0, tb[ok].max() + 1):
        k = ok & (tb == b)
        L = k & (a["lock_mass"] > 0.5)
        if not k.any():
            continue
        print(f"   {b*5:4d} min  pt100 {np.nanmean(a['pt100_c'][k]):6.2f}  tec {np.nanmax(a['tec_on'][k]):.0f} set {np.nanmean(a['tec_setpoint_c'][k]):5.1f}"
              f"  lockM {L.mean() if k.any() else 0:.2f}  fM {np.nanmean(a['freq_mass_hz'][L]) if L.any() else float('nan'):12.2f}"
              f"  fT {np.nanmean(a['freq_temp_hz'][k & (a['lock_temp']>0.5)]) if (k & (a['lock_temp']>0.5)).any() else float('nan'):12.1f}"
              f"  ampM {np.nanmedian(a['amp_mass'][k]):7.0f}  ampT {np.nanmedian(a['amp_temp'][k]):6.0f}")

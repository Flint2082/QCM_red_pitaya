"""noise_report on chosen time windows: window_report.py OUTDIR RUN:a-b [RUN:a-b ...]
(a, b in seconds from the run's first sample). Same metrics and figures as noise_report.py."""
import json, os, sys
import numpy as np

sys.path.insert(0, r"D:\Repos\QCM_red_pitaya\tools")
import noise_report as nr

_load = nr.load
WINDOW = {}


def load_window(run):
    M, T, before = _load(run)
    a, b = WINDOW[run]
    t0 = M["timestamp"][0]
    k = (M["timestamp"] >= t0 + a) & (M["timestamp"] < t0 + b)
    kT = (T["timestamp"] >= t0 + a) & (T["timestamp"] < t0 + b)
    return {n: v[k] for n, v in M.items()}, {n: v[kT] for n, v in T.items()}, before


nr.load = load_window


def main():
    outdir, specs = sys.argv[1], sys.argv[2:]
    runs = []
    for s in specs:
        run, w = s.rsplit(":", 1)
        a, b = (float(v) for v in w.split("-"))
        WINDOW[run] = (a, b)
        res, d = nr.analyse(run)
        res["window"] = f"{a:g}-{b:g} s"
        res["run"] = f"{res['run']}_{a:g}-{b:g}s"
        runs.append((res, d))
    nr.figures(outdir, runs)
    allres = [r for r, _ in runs]
    with open(os.path.join(outdir, "metrics.json"), "w") as f:
        json.dump(allres, f, indent=1)
    keys = list(allres[0].keys())
    w = max(len(k) for k in keys)
    for k in keys:
        txt = "  ".join(f"{v:12.4g}" if isinstance(v, float) else f"{str(v):>12}" for v in (r.get(k) for r in allres))
        print(f"{k:<{w}}  {txt}")


if __name__ == "__main__":
    main()

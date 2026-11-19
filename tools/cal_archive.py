#!/usr/bin/env python3
"""Archive a calibration session: one crystal, one seating in the holder, one
B-mode, one run.

    python tools/cal_archive.py list
    python tools/cal_archive.py pull qcm_run_2026-11-17_151450 --crystal infi2439_SC_2 \
        --mode upper --mount 1 --profile infi2439_SC_2_20261117_high_B_mode

Everything comes from the Pitaya's HTTP API (port 8000), so no SSH key is
needed. Nothing on the Pitaya is changed or deleted. Each session gets a folder

    calibrations/<crystal>/<YYYY-MM-DD_HHMM>_m<mount>_<mode>/
        run.csv.gz              the run log, all parts merged, as recorded
        points.json             the calibration points of this run, raw
        settings_at_start.json  the log's own SETTINGS row
        sequence.json tec.json settings.json   instrument config (see below)
        profile.json            the crystal profile fitted from these points
        session.json            what the logs do not record, and file hashes

and calibrations/<crystal>/crystal.json is started for the crystal. Files are
never overwritten: running pull again only adds what is missing, and stops on
a file whose content would change (unless --force).

The config files are only meaningful while they are still the ones the run
used, so by default they are taken only when the run ended less than 12 h ago
(--config / --no-config override). Runs and points can also come from local
files (--log, --points-from), for sessions archived after the fact.

Point fields that depend on the clock-correction setting at the time of the
download (fM_corr, fT_corr, clock_ppm) are dropped: the summary recomputes them
from the raw frequencies and board_c. See tools/cal_summary.py for the analysis.
"""

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROOT = os.path.join(REPO, "calibrations")
DEFAULT_HOST = "rp-f0ea58.local"
PORT = 8000
CONFIG_MAX_AGE_H = 12.0
CLOCK_DEPENDENT = ("fM_corr", "fT_corr", "clock_ppm")
MODES = ("upper", "lower")


# ----------------------------------------------------------------- helpers
def run_base(name: str) -> str:
    """qcm_run_2026-11-17_151450(.p02)(.csv) -> qcm_run_2026-11-17_151450"""
    name = os.path.basename(name)
    name = re.sub(r"\.csv(\.gz)?$", "", name)
    return re.sub(r"\.p\d+$", "", name)


def run_start(run: str) -> dt.datetime:
    m = re.match(r"qcm_run_(\d{4}-\d{2}-\d{2})_(\d{6})$", run)
    if not m:
        raise SystemExit(f"Not a run name: {run}")
    return dt.datetime.strptime(m.group(1) + m.group(2), "%Y-%m-%d%H%M%S").replace(tzinfo=dt.timezone.utc)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tool_version() -> str:
    try:
        return subprocess.run(["git", "-C", REPO, "describe", "--always", "--dirty"], capture_output=True,
                              text=True, timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def parse_ids(specs):
    out = set()
    for spec in specs or []:
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                out.update(range(int(a), int(b) + 1))
            else:
                out.add(int(part))
    return out


def utc(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="seconds")


class Pitaya:
    """The few GET endpoints the archive needs. The host name is resolved once:
    on Windows every request to a .local name costs ~1 s of mDNS otherwise."""

    def __init__(self, host: str, port: int = PORT, timeout: float = 60.0):
        try:
            ip = socket.gethostbyname(host)
        except OSError as e:
            raise SystemExit(f"Cannot resolve {host}: {e}")
        self.host, self.base, self.timeout = host, f"http://{ip}:{port}", timeout

    def get(self, path: str):
        try:
            with urllib.request.urlopen(self.base + path, timeout=self.timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise SystemExit(f"GET {path} on {self.host}: HTTP {e.code} {e.read()[:200]!r}")
        except OSError as e:
            raise SystemExit(f"GET {path} on {self.host}: {e}")

    def download(self, path: str, out):
        """Stream a response into a binary file object; returns bytes copied."""
        try:
            with urllib.request.urlopen(self.base + path, timeout=self.timeout) as r:
                n = 0
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    out.write(chunk)
                    n += len(chunk)
                return n
        except urllib.error.HTTPError as e:
            raise SystemExit(f"GET {path} on {self.host}: HTTP {e.code}")
        except OSError as e:
            raise SystemExit(f"GET {path} on {self.host}: {e}")


class Session:
    """A session folder that only ever gains files."""

    def __init__(self, path: str, force: bool):
        self.path, self.force = path, force
        os.makedirs(path, exist_ok=True)
        self.meta_path = os.path.join(path, "session.json")
        self.meta = json.load(open(self.meta_path, encoding="utf-8")) if os.path.exists(self.meta_path) else {}

    def has(self, name: str) -> bool:
        return os.path.exists(os.path.join(self.path, name))

    def write_json(self, name: str, obj) -> bool:
        data = (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
        return self.write_bytes(name, data)

    def write_bytes(self, name: str, data: bytes) -> bool:
        dest = os.path.join(self.path, name)
        if os.path.exists(dest):
            if open(dest, "rb").read() == data:
                return False
            if not self.force:
                raise SystemExit(f"{dest} exists with different content; not overwritten (use --force)")
        tmp = dest + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        print(f"  wrote {name}")
        return True


# ----------------------------------------------------------------- the log
def log_facts(gz_path: str) -> dict:
    """One pass over the stored log: span, rows, the SETTINGS row, events."""
    first = last = None
    rows = 0
    settings = None
    events = []
    with gzip.open(gz_path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ev = row.get("event_type")
            if ev:
                if ev == "SETTINGS" and settings is None:
                    try:
                        settings = json.loads(row.get("event_detail") or "")
                    except ValueError:
                        settings = row.get("event_detail")
                elif ev not in ("SAMPLE_RATE_LOW", "SAMPLE_RATE_OK", "SETTINGS"):
                    events.append({"time": utc(float(row["timestamp_s"])), "event": ev,
                                   "detail": (row.get("event_detail") or "")[:200]})
                continue
            try:
                ts = float(row["timestamp_s"])
            except (TypeError, ValueError):
                continue
            first = ts if first is None else first
            last = ts
            rows += 1
    if first is None:
        raise SystemExit(f"{gz_path}: no data rows")
    return {"start": first, "end": last, "rows": rows, "settings": settings, "events": events}


def store_log(session: Session, run: str, local_parts, pitaya_fn) -> bool:
    """run.csv.gz from local CSV parts (in order; header kept once) or from the API."""
    name = "run.csv.gz"
    dest = os.path.join(session.path, name)
    if os.path.exists(dest) and not session.force:
        print(f"  {name} already stored")
        return False
    tmp = dest + ".tmp"
    with gzip.open(tmp, "wb", compresslevel=6) as gz:
        if local_parts:
            header = None
            for p in local_parts:
                if run_base(p) != run:
                    raise SystemExit(f"{p} is not part of {run}")
                with open(p, "rb") as f:
                    h = f.readline()
                    if header is None:
                        header = h
                        gz.write(h)
                    elif h != header:
                        raise SystemExit(f"{p}: header differs from the first part")
                    shutil.copyfileobj(f, gz, 1 << 20)
            print(f"  stored {len(local_parts)} local part(s) as {name}")
        else:
            n = pitaya_fn().download(f"/runs/{run}.csv/download", gz)   # the server names runs by file
            print(f"  downloaded {n / 1e6:.1f} MB as {name}")
    os.replace(tmp, dest)
    return True


# ----------------------------------------------------------------- points
def collect_points(run: str, sources, extra_ids):
    """Points of this run from one or more points.json contents, merged by id.
    A point belongs to the run by its `run` field, or by being listed in
    extra_ids (points taken while no log was open carry run=None)."""
    by_id, rec_settings, used = {}, None, []
    for label, contents in sources:
        n = 0
        for q in contents.get("points", []):
            if run_base(str(q.get("run") or "")) == run or q.get("id") in extra_ids:
                q = {k: v for k, v in q.items() if k not in CLOCK_DEPENDENT}
                old = by_id.get(q["id"])
                if old is not None and abs(old["fM"] - q["fM"]) > 1e-6:
                    raise SystemExit(f"point {q['id']} differs between sources")
                by_id[q["id"]] = q
                n += 1
        if n:
            used.append(label)
            rec_settings = rec_settings or contents.get("settings")
    pts = sorted(by_id.values(), key=lambda q: q["time"])
    return pts, rec_settings, used


# ----------------------------------------------------------------- commands
def cmd_list(args):
    pi = Pitaya(args.host)
    runs = pi.get("/runs")
    cal = pi.get("/calibration")
    counts = {}
    for q in cal.get("points", []):
        counts[run_base(str(q.get("run") or "-"))] = counts.get(run_base(str(q.get("run") or "-")), 0) + 1
    archived = {}
    if os.path.isdir(args.root):
        for dirpath, _, files in os.walk(args.root):
            if "session.json" in files:
                m = json.load(open(os.path.join(dirpath, "session.json"), encoding="utf-8"))
                archived[m.get("run")] = os.path.relpath(dirpath, args.root)
    print(f"{'run':32s} {'MB':>7s} {'parts':>5s} {'points':>6s}  archived")
    for r in runs.get("runs", []):
        name = run_base(r.get("name", ""))
        print(f"{name:32s} {r.get('size', 0) / 1e6:7.1f} {r.get('parts', 1):5d} {counts.get(name, 0):6d}  "
              f"{archived.get(name, '')}")
    if counts.get("-"):
        print(f"\n{counts['-']} point(s) on the Pitaya carry no run (taken while no log was open).")
    print(f"Free on the Pitaya: {runs.get('free_bytes', 0) / 1e9:.1f} GB")


def cmd_pull(args):
    run = run_base(args.run)
    start = run_start(run)
    if args.mode not in MODES:
        raise SystemExit(f"--mode must be one of {MODES}")
    crystal_dir = os.path.join(args.root, args.crystal)
    folder = f"{start:%Y-%m-%d_%H%M}_m{args.mount}_{args.mode}"
    session = Session(os.path.join(crystal_dir, folder), args.force)
    print(f"Session {os.path.relpath(session.path, REPO)}")

    _pi = []

    def pitaya():
        if not _pi:
            _pi.append(Pitaya(args.host))
        return _pi[0]

    # crystal.json, once per crystal
    cpath = os.path.join(crystal_dir, "crystal.json")
    if not os.path.exists(cpath):
        with open(cpath, "w", encoding="utf-8") as f:
            json.dump({"crystal": args.crystal, "cut": "SC" if "_SC" in args.crystal else None, "supplier": None,
                       "lot": None, "nominal_frequency_hz": None, "received": None, "label_on_crystal": None,
                       "notes": ""}, f, indent=1)
            f.write("\n")
        print(f"  started {os.path.relpath(cpath, REPO)}: fill in what is known")

    # the log
    store_log(session, run, args.log, pitaya)
    facts = log_facts(os.path.join(session.path, "run.csv.gz"))
    if facts["settings"] is not None:
        session.write_json("settings_at_start.json", facts["settings"])

    # points
    sources = []
    for p in args.points_from or []:
        sources.append((os.path.abspath(p), json.load(open(p, encoding="utf-8-sig"))))
    if not args.points_from:
        sources.append((f"http://{args.host}:{PORT}/calibration", pitaya().get("/calibration")))
    pts, rec_settings, used = collect_points(run, sources, parse_ids(args.point_ids))
    if pts or not session.has("points.json"):
        session.write_json("points.json", {"run": run + ".csv", "recorder_settings": rec_settings,
                                           "points": pts})
    if not pts:
        print("  no recorded points for this run (cal_summary.py can derive them from the plateaus)")

    # config: only while it can still be the run's own
    age_h = (dt.datetime.now(dt.timezone.utc).timestamp() - facts["end"]) / 3600
    take_config = args.config if args.config is not None else age_h < CONFIG_MAX_AGE_H
    config_note = None
    if take_config:
        for name, path in (("sequence.json", "/calibration/sequence"), ("tec.json", "/tec"),
                           ("settings.json", "/settings")):
            if not session.has(name):
                session.write_json(name, pitaya().get(path))
        config_note = f"taken from the Pitaya {age_h:.1f} h after the run ended"
    for name, path in (("sequence.json", args.sequence_file), ("tec.json", args.tec_file)):
        if path:
            session.write_bytes(name, open(path, "rb").read())
    if not take_config and not (args.sequence_file or args.tec_file):
        config_note = (f"not captured: archived {age_h / 24:.1f} days after the run, when the Pitaya's "
                       "config may no longer be the run's; settings_at_start.json is the log's own")

    # profile
    if args.profile_file:
        session.write_bytes("profile.json", open(args.profile_file, "rb").read())
    elif args.profile:
        session.write_json("profile.json", pitaya().get(f"/crystals/{args.profile}"))

    # session.json
    meta = dict(session.meta)
    meta.update({
        "crystal": args.crystal,
        "mount": args.mount,
        "mode": args.mode,
        "holder": args.holder or meta.get("holder"),
        "run": run,
        "start_utc": utc(facts["start"]),
        "end_utc": utc(facts["end"]),
        "log_rows": facts["rows"],
        "complete": not args.partial,
        "points": {"count": len(pts), "ids": [q["id"] for q in pts], "sources": used},
        "events": facts["events"],
    })
    if args.profile or args.profile_file:
        meta["profile"] = args.profile or os.path.basename(args.profile_file)
    if config_note and "config" not in meta:
        meta["config"] = config_note
    if args.note:
        meta["notes"] = args.note
    meta.setdefault("notes", [])
    meta.setdefault("archived_utc", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    meta["archive_tool"] = tool_version()
    meta["files"] = {n: sha256(os.path.join(session.path, n)) for n in sorted(os.listdir(session.path))
                     if n != "session.json" and not n.endswith(".tmp") and not n.endswith(".png")
                     and n != "summary.json"}
    data = json.dumps(meta, indent=1, ensure_ascii=False) + "\n"
    with open(session.meta_path, "w", encoding="utf-8") as f:
        f.write(data)
    print(f"  session.json: {len(pts)} point(s), {facts['rows']} log rows, "
          f"{meta['start_utc']} to {meta['end_utc']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT, help="archive root (default: <repo>/calibrations)")
    ap.add_argument("--host", default=DEFAULT_HOST, help=f"Pitaya host (default {DEFAULT_HOST})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="runs on the Pitaya, their points, and what is archived")

    p = sub.add_parser("pull", help="archive one calibration run")
    p.add_argument("run", help="run name, e.g. qcm_run_2026-11-17_151450")
    p.add_argument("--crystal", required=True, help="crystal ID, e.g. infi2439_SC_2")
    p.add_argument("--mode", required=True, help="B-mode used as thermometer: upper or lower")
    p.add_argument("--mount", type=int, default=1, help="seating number of this crystal (a reseat is a new mount)")
    p.add_argument("--holder", help="holder used, if more than one exists")
    p.add_argument("--profile", help="name of the crystal profile fitted from this session (fetched from the Pitaya)")
    p.add_argument("--profile-file", help="the profile as a local JSON file instead")
    p.add_argument("--log", nargs="+", help="local CSV part(s) of the run, in order, instead of downloading")
    p.add_argument("--points-from", nargs="+", help="local points.json snapshot(s) instead of the Pitaya's")
    p.add_argument("--point-ids", nargs="+", help="extra point ids to include, e.g. 61 or 48-61")
    p.add_argument("--sequence-file", help="local sequence.json used for this run")
    p.add_argument("--tec-file", help="local tec.json used for this run")
    cfg = p.add_mutually_exclusive_group()
    cfg.add_argument("--config", dest="config", action="store_true", default=None,
                     help="take sequence/tec/settings from the Pitaya whatever the run's age")
    cfg.add_argument("--no-config", dest="config", action="store_false", help="never take them")
    p.add_argument("--partial", action="store_true", help="the sequence did not complete")
    p.add_argument("--note", nargs="+", help="notes for session.json (replace earlier ones)")
    p.add_argument("--force", action="store_true", help="overwrite files whose content differs")

    args = ap.parse_args()
    args.root = os.path.abspath(args.root)
    {"list": cmd_list, "pull": cmd_pull}[args.cmd](args)


if __name__ == "__main__":
    main()

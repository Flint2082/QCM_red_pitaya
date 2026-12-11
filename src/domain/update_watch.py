"""Restart the service onto newly installed code, and put the old code back if
the new one does not come up.

Not imported by the server. domain/updater.py reads this file when the server
starts and, on an install, writes that copy into .git/qcm-update/ and starts it
as a transient systemd unit (systemd-run): outside the qcm service, so the
restart it asks for does not kill it, and the code it runs is the code that was
running, whatever the update did to src/. Standard library only.

It restarts the service and waits for GET /version to report the expected
commit. If that never happens within --timeout (the new code crashes on import,
the bitstream does not load, ...) it moves the checkout back to --rollback-to
with `git reset --keep`, which leaves uncommitted changes alone, and restarts
again. The outcome goes into the state file, which the server reports under
GET /update/status.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request


def log(text):
    print(f"[UPDATE] {text}", flush=True)   # to the journal of the transient unit


def read_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_state(path, **fields):
    state = read_state(path)
    state.update(fields)
    tmp = path + ".watch.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def restart(service):
    # A unit that crashed often enough is refused until its failure is reset.
    subprocess.run(["systemctl", "reset-failed", service], capture_output=True)
    r = subprocess.run(["systemctl", "restart", service], capture_output=True, text=True)
    if r.returncode != 0:
        log(f"systemctl restart {service} failed: {r.stderr.strip()}")


def running_commit(port):
    """The commit the server answers with, "" when it answers without one
    (git missing), None when it does not answer."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/version", timeout=3) as r:
            data = json.load(r)
    except Exception:
        return None
    return (data.get("software") or {}).get("commit") or ""


def wait_for(commit, port, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = running_commit(port)
        if got == commit or got == "":
            return True
        time.sleep(2)
    return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--expect", required=True, help="commit the restarted server must run")
    ap.add_argument("--rollback-to", help="commit to go back to if it does not")
    ap.add_argument("--service", default="qcm")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--timeout", type=float, default=150)
    args = ap.parse_args(argv)

    time.sleep(1.0)   # let the server answer the request that started this
    log(f"Restarting {args.service} onto {args.expect[:7]}")
    restart(args.service)
    if wait_for(args.expect, args.port, args.timeout):
        log("It is running")
        write_state(args.state, result="running", finished=time.time())
        return 0
    if not args.rollback_to:
        log(f"Not running {args.expect[:7]} after {args.timeout:.0f} s")
        write_state(args.state, result="not_running", finished=time.time())
        return 1

    log(f"Not running {args.expect[:7]} after {args.timeout:.0f} s: going back to {args.rollback_to[:7]}")
    r = subprocess.run(["git", "-C", args.repo, "reset", "--keep", args.rollback_to],
                       capture_output=True, text=True)
    if r.returncode != 0:
        log(f"git reset --keep refused: {r.stderr.strip()}")
        write_state(args.state, result="rollback_refused", detail=r.stderr.strip()[-500:],
                    finished=time.time())
        return 1
    if hasattr(os, "sync"):
        os.sync()
    restart(args.service)
    ok = wait_for(args.rollback_to, args.port, args.timeout)
    log("Back on the old code" + ("" if ok else ", which is not answering either"))
    write_state(args.state, result="rolled_back" if ok else "rolled_back_not_running",
                finished=time.time())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""Passive noise recording on the Pitaya: every /ws message for N seconds, untouched.

Runs on the Pitaya, beside qcm, with qcm's venv. From the PC:

  scp tools/noise_rec.py root@rp-f0ea58.local:/root/
  ssh root@rp-f0ea58.local "setsid nohup /root/QCM_red_pitaya/.venv/bin/python /root/noise_rec.py baseline 1200 > /root/noise_runs/baseline.out 2>&1 < /dev/null &"

(setsid nohup: the recording survives a dropped SSH session.) Then analyse the
run directory on the PC with tools/noise_report.py.

Writes /root/noise_runs/<pitaya time>_<LABEL>/ with
  ws.jsonl.gz   every websocket message, one JSON object per line, plus "_rx" (receive time)
  before.json / after.json   settings, tec, version, state, uptime, loadavg, df, qcm CPU
  DONE          written last, once the recording is complete
It sends nothing to the instrument: no lock, zero, log or setting change. The
MeasurementEvents it records are the 10 Hz GUI stream: every tenth sample of the
100 Hz loop, not averages, so noise above 5 Hz folds into them.
"""
import asyncio, gzip, json, os, subprocess, sys, time, urllib.request

import websockets

API = "http://127.0.0.1:8000"
WS = "ws://127.0.0.1:8000/ws"      # not "localhost": that once took 10 s to resolve


def snapshot():
    snap = {"time": time.time()}
    for path in ("/settings", "/tec", "/version", "/state"):
        try:
            snap[path] = json.loads(urllib.request.urlopen(API + path, timeout=5).read())
        except Exception as e:
            snap[path] = f"unavailable: {e}"
    for name, cmd in (("uptime", "cat /proc/uptime"), ("loadavg", "cat /proc/loadavg"),
                      ("df", "df -k / | tail -1"),
                      ("qcm_ps", "ps -o pid,pcpu,rss,etime,args -C python3 -C python | grep -v noise_rec"),
                      ("die_raw", "cat /sys/bus/iio/devices/iio:device0/in_temp0_raw")):
        try:
            snap[name] = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception as e:
            snap[name] = f"unavailable: {e}"
    return snap


async def record(path, seconds):
    n, t_end, t_print = 0, time.time() + seconds, 0
    with gzip.open(path, "wt") as f:
        while time.time() < t_end:
            try:
                async with websockets.connect(WS, max_size=None) as ws:
                    while time.time() < t_end:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=2)
                        except asyncio.TimeoutError:
                            continue
                        rx = time.time()
                        try:
                            m = json.loads(raw)
                        except ValueError:
                            continue
                        m["_rx"] = rx
                        f.write(json.dumps(m, separators=(",", ":")) + "\n")
                        n += 1
                        if rx - t_print > 60:
                            t_print = rx
                            print(f"{time.strftime('%H:%M:%S')}  {n} messages, {t_end - rx:.0f} s to go", flush=True)
            except Exception as e:   # a dropped socket: note it and reconnect
                print(f"{time.strftime('%H:%M:%S')}  websocket error: {e!r}; reconnecting", flush=True)
                f.write(json.dumps({"type": "_reconnect", "_rx": time.time(), "error": repr(e)}) + "\n")
                await asyncio.sleep(1)
    return n


def main():
    label, seconds = sys.argv[1], float(sys.argv[2])
    out = os.path.join("/root/noise_runs", time.strftime("%Y%m%d_%H%M%S") + "_" + label)
    os.makedirs(out)
    with open(os.path.join(out, "before.json"), "w") as f:
        json.dump(snapshot(), f, indent=1)
    print(f"recording {seconds:.0f} s to {out}", flush=True)
    n = asyncio.run(record(os.path.join(out, "ws.jsonl.gz"), seconds))
    with open(os.path.join(out, "after.json"), "w") as f:
        json.dump(snapshot(), f, indent=1)
    print(f"done: {n} messages in {out}", flush=True)
    open(os.path.join(out, "DONE"), "w").close()


if __name__ == "__main__":
    main()

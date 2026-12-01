#!/bin/bash
# Record LABEL for SECONDS once the Pitaya has been up START_UP s; start over after any reboot.
LABEL=${1:-psu_linear}; SECONDS_REC=${2:-2400}; START_UP=${3:-520}; RUN_NO=${4:-4}
SSH="/c/Windows/System32/OpenSSH/ssh.exe -o BatchMode=yes -o ConnectTimeout=8"
SCP="/c/Windows/System32/OpenSSH/scp.exe -o BatchMode=yes"
HOST=root@rp-f0ea58.local
DEST="D:/Repos/QCM_red_pitaya/Claude outputs/noise_2026-11-23/runs/${RUN_NO}_$LABEL"
deadline=$(( $(date +%s) + 4 * 3600 ))
uptime_s() { $SSH $HOST 'cut -d. -f1 /proc/uptime' 2>/dev/null; }
attempt=0; prev=0; state=""; fresh=0   # fresh=1 once a boot younger than START_UP has been seen
while [ "$(date +%s)" -lt $deadline ]; do
  # 1. wait until up START_UP s and measuring
  while [ "$(date +%s)" -lt $deadline ]; do
    up=$(uptime_s)
    if [ -z "$up" ]; then [ "$state" != down ] && echo "$(date +%T) Pitaya unreachable"; state=down; sleep 20; continue; fi
    [ "$up" -lt "$prev" ] && echo "$(date +%T) reboot seen (uptime $up s)"
    prev=$up; state=up; [ "$up" -lt "$START_UP" ] && fresh=1
    if [ "$up" -ge "$START_UP" ] && [ $fresh = 1 ]; then
      meas=$($SSH $HOST 'curl -s http://127.0.0.1:8000/state' 2>/dev/null)
      case "$meas" in *'"measuring":true'*) break ;; esac
      echo "$(date +%T) up $up s but not measuring: $meas"
    fi
    sleep 15
  done
  attempt=$((attempt + 1)); lab=$LABEL; [ $attempt -gt 1 ] && lab=${LABEL}_$attempt
  echo "$(date +%T) starting $lab at uptime $prev s"
  $SSH $HOST "setsid nohup /root/QCM_red_pitaya/.venv/bin/python /root/noise_rec.py $lab $SECONDS_REC > /root/noise_runs/$lab.out 2>&1 < /dev/null & sleep 5; cat /root/noise_runs/$lab.out"
  R=$($SSH $HOST "sed -n 's/^recording .* to //p' /root/noise_runs/$lab.out")
  echo "run dir $R"
  # 2. wait for DONE, watching for a reboot
  rebooted=0
  while [ "$(date +%s)" -lt $deadline ]; do
    sleep 60
    up=$(uptime_s)
    [ -z "$up" ] && continue
    if [ "$up" -lt "$prev" ]; then echo "$(date +%T) reboot during the recording (uptime $up s); starting over"; prev=$up; rebooted=1; break; fi
    prev=$up
    $SSH $HOST "test -f $R/DONE" && break
  done
  [ $rebooted = 1 ] && continue
  [ $attempt -gt 1 ] && DEST="${DEST}_$attempt"
  $SCP -r "$HOST:$R" "$DEST" && echo "copied to $DEST" && ls -la "$DEST"
  $SSH $HOST "tail -2 /root/noise_runs/$lab.out; cat /proc/uptime"
  exit 0
done
echo "$(date +%T) gave up after 4 h"; exit 1

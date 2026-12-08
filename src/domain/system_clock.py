"""The Pitaya's wall clock: set from a client's, and kept for the next boot.

The Pitaya has no battery-backed clock and the lab network has no time server.
At boot fake-hwclock restores the time it last saved, and its hourly save is a
cron job on a system without cron: on 24 Nov 2026 every boot came up at the
same 2026-11-20 08:19:45 UTC, four days behind, and the run logs, their file
names and the calibration archive were dated by that.

So the GUI sends its PC's time when it connects (POST /clock/sync) and the
measurement worker steps the clock forward to it, between two samples, when it
is more than MIN_STEP_S behind. Forward only: much of the program measures
intervals in wall time (the TEC loop, the calibration sequence's soaks, lock
attempts, the run log), and a clock going back would hand those negative
intervals. Those that run while the clock may be stepped carry their anchors
across it (RateEstimator.shift, ClockCorrection.shift); the rest are the reason
the step is refused while they are busy (server.clock_sync). And the time is
saved every SAVE_INTERVAL_S, so that a reboot without a GUI loses only the time
the Pitaya was off instead of going back to the same old day.
"""

import os
import time
from datetime import datetime, timezone

MIN_STEP_S = 60.0          # closer than this is left alone: network delay, the PC's own error
SAVE_INTERVAL_S = 600.0
SAVE_FILE = "/etc/fake-hwclock.data"


def set_system_time(t: float) -> None:
    """Set the wall clock to t (Unix seconds). Needs root, and Linux."""
    time.clock_settime(time.CLOCK_REALTIME, t)


def save_for_boot(path: str = SAVE_FILE) -> bool:
    """Write the time now where fake-hwclock restores it from at boot, in its
    format (UTC, 'YYYY-MM-DD HH:MM:SS'). Written beside the file, synced and
    renamed over it: a power cut mid-write must not leave an empty file, which
    fake-hwclock cannot read. False where there is no fake-hwclock (a PC)."""
    if not os.path.exists(path):
        return False
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(datetime.fromtimestamp(time.time(), timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True

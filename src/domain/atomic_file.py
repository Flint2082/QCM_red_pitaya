"""Writing a file so that neither a power cut nor a full SD card leaves it half
written, and two writers at once never trip over each other.

The text goes to a temp file beside the target, is synced, and is renamed over
it: os.replace is atomic within a filesystem, so the old file stays intact
until the new one is complete. Each write has a temp file of its own. A fixed
name (path + ".tmp") was shared: when the GUI's APPLY sent its settings at
once, one save renamed the temp file away under another, which then failed
(ENOENT), and a rename while another save was still writing could have put a
half-written file in place. Writes to one path also take turns (a lock per
path), so the last to start is the last to land.
"""

import json
import os
import tempfile
import threading

_locks: dict = {}
_locks_guard = threading.Lock()


def lock_for(path: str) -> threading.Lock:
    """The lock writes to this path take turns on."""
    key = os.path.abspath(path)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.Lock()
        return lock


def write_text(path: str, text: str, encoding: str = "utf-8") -> None:
    """Replace the file at path with text, atomically. Raises OSError."""
    path = os.path.abspath(path)
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    with lock_for(path):
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=os.path.basename(path) + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding=encoding) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            # mkstemp makes the file private (0600); keep the mode the file had.
            try:
                mode = os.stat(path).st_mode & 0o777
            except OSError:
                mode = 0o644
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise


def write_json(path: str, data, indent: int = 2) -> None:
    """write_text of data as JSON."""
    write_text(path, json.dumps(data, indent=indent))

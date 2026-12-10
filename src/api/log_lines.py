"""What the LOGS tab shows of a line the server printed: its level, its source
and the message, read from how the line is written.

The code prints `[Tag] message`, or `[Tag] WARNING: message` (DEBUG, INFO,
WARNING, ERROR) to set the level. A line without a level gets WARNING when it
reads like a failure (could not, failed, lost, ...) and INFO otherwise. The
tags map onto a few sources, so the tab can colour and filter them; uvicorn's
own lines are recognised by their form, and a request that changes something
becomes a COMMAND line saying what was asked for.
"""

import re
from urllib.parse import parse_qsl, unquote

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# The tags the code prints with, lower case, and the source each belongs to.
SOURCES = {
    "lock": "LOCK",
    "autoconfig": "AUTO-CONFIG",
    "qcm": "MEASURE", "measure": "MEASURE",
    "run": "RUN", "runlogger": "RUN",
    "sweep": "SWEEP", "sweeplogger": "SWEEP",
    "tec": "TEC",
    "temp": "SENSORS",
    "cal": "CAL", "seq": "CAL",
    "settings": "SETTINGS", "material": "SETTINGS", "materials": "SETTINGS",
    "material log": "SETTINGS",
    "opcua": "OPC", "wago": "OPC", "opc": "OPC",
    "command": "COMMAND",
    "ws": "NETWORK", "network": "NETWORK",
    "api": "SYSTEM", "clock": "SYSTEM", "led": "SYSTEM", "application": "SYSTEM",
    "system": "SYSTEM",
}

_TAG = re.compile(r"^\[([A-Za-z][A-Za-z0-9 _-]{0,23})\]\s*")
_LEVEL = re.compile(r"^(DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL|FATAL)(:\s*|\s+-\s+|\s+(?=[A-Z]))", re.I)
# uvicorn pads its level to "INFO:     "; the bitstream loader writes "INFO: ".
_UVICORN = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL):\s{2,}")
_ACCESS = re.compile(r'^\S+:\d+ - "(GET|POST|PUT|DELETE|PATCH|WebSocket) ([^ "]+)[^"]*"\s*(\d{3})?')
_ERROR_WORDS = re.compile(r"unhandled exception|traceback|worker error|controller error|\bfatal\b", re.I)
_WARN_WORDS = re.compile(
    r"\b(fail(?:ed|s|ure)?|could not|cannot|can't|unavailable|lost|aborted|did not|"
    r"refus\w*|out of range|fault|ignor\w*|skipp\w*|jumped|"
    r"not (?:saved|read|taken|set|changed|found|zeroed|installed|logging))\b", re.I)
_PY_WARNING = re.compile(r"Warning\b|warnings\.warn|is not installed", re.I)
# Python warnings that come with every boot and ask nothing of the user.
_PY_NOISE = re.compile(r"Deprecat|is not installed", re.I)
_SECRET = re.compile(r"pass|token|secret|key", re.I)

# Requests that change something, by method and path pattern, with what the
# COMMAND line says. Those whose handler logs a line of its own (TEC on/off,
# deleting a run, the reboot, ...) are left out, so nothing is said twice.
_COMMANDS = [
    ("POST", r"/measurement/start", "START LOG"),
    ("POST", r"/measurement/stop", "STOP LOG"),
    ("POST", r"/measurement/zero", "ZERO"),
    ("POST", r"/measurement/get_lock", "GET LOCK"),
    ("POST", r"/cap_adjust/start", "Capacitor adjustment started"),
    ("POST", r"/cap_adjust/stop", "Capacitor adjustment stopped"),
    ("POST", r"/autoset/start", "AUTO-CONFIG started"),
    ("POST", r"/autoset/null", "NULL REFERENCE started"),
    ("POST", r"/sweep/start", "Sweep started"),
    ("POST", r"/sweep/abort", "Sweep / AUTO-CONFIG aborted"),
    ("POST", r"/settings/restore_defaults", "Settings restored to the defaults"),
    ("POST", r"/settings/([a-z_]+)", "Settings: {0}"),
    ("POST", r"/materials", "Material saved"),
    ("DELETE", r"/materials/([^/]+)", "Material deleted: {0}"),
    ("POST", r"/crystals/upload", "Crystal profile uploaded"),
    ("POST", r"/crystals", "Crystal profile created"),
    ("POST", r"/crystals/([^/]+)/apply", "Crystal profile applied: {0}"),
    ("POST", r"/crystals/([^/]+)/activate", "Crystal selected: {0}"),
    ("POST", r"/crystals/([^/]+)/save_current", "Crystal profile saved from the current settings: {0}"),
    ("DELETE", r"/crystals/([^/]+)", "Crystal profile deleted: {0}"),
    ("POST", r"/crystals/([^/]+)/deposits", "Deposit added to {0}'s log"),
    ("DELETE", r"/crystals/([^/]+)/deposits(?:/.*)?", "Deposit removed from {0}'s log"),
    ("POST", r"/runs/retry-log", "Run log: retry"),
    ("POST", r"/calibration/settings", "Calibration settings changed"),
    ("POST", r"/calibration/points", "Calibration point added"),
    ("DELETE", r"/calibration/points(?:/.*)?", "Calibration point(s) removed"),
    ("POST", r"/calibration/sequence", "Calibration sequence saved"),
    ("POST", r"/calibration/sequence/start", "Calibration sequence started"),
    ("POST", r"/calibration/sequence/stop", "Calibration sequence stopped"),
    ("POST", r"/calibration/sequence/skip", "Calibration sequence: step skipped"),
    ("POST", r"/tec/settings", "TEC settings changed"),
    ("POST", r"/tec/autotune/abort", "TEC autotune aborted"),
    ("POST", r"/opc/enabled", "OPC bridge {enabled}"),
    ("POST", r"/opc/connect", "OPC connection settings changed"),
]
_COMMANDS = [(m, re.compile("^" + p + "$"), text) for m, p, text in _COMMANDS]


def _query_text(query: str) -> str:
    """The query of a request as `a=1, b=2`, secrets hidden, kept short."""
    parts = []
    for k, v in parse_qsl(query, keep_blank_values=True):
        parts.append(f"{k}={'***' if _SECRET.search(k) else v}")
    text = ", ".join(parts)
    return text if len(text) <= 120 else text[:117] + "..."


def command_line(method: str, target: str, status: str | None):
    """(level, source, message) for one request uvicorn logged."""
    path, _, query = target.partition("?")
    path = unquote(path)
    code = int(status) if status and status.isdigit() else None
    if method in ("GET", "WebSocket") or path == "/clock/sync":
        return "DEBUG", "NETWORK", f"{method} {target}" + (f" → {code}" if code else "")
    if code is not None and code >= 400:
        return "WARNING", "NETWORK", f"{method} {path} refused ({code})"
    params = dict(parse_qsl(query, keep_blank_values=True))
    for m, pattern, text in _COMMANDS:
        hit = pattern.match(path)
        if m != method or not hit:
            continue
        groups = [g.replace("_", " ") if text.startswith("Settings") else g for g in hit.groups()]
        enabled = "switched on" if params.get("enabled") in ("true", "1") else "switched off"
        msg = text.format(*groups, enabled=enabled)
        shown = _query_text(query)
        if shown and "{enabled}" not in text:
            msg += f" ({shown})"
        return "INFO", "COMMAND", msg
    return "DEBUG", "NETWORK", f"{method} {target}" + (f" → {code}" if code else "")


def classify(line: str, stream: str = "stdout", prev=None):
    """(level, source, message) for one printed line. stream: stdout or
    stderr. prev: the (level, source) of the line before it on that stream,
    which an indented line (a continuation, a traceback frame) takes over."""
    text = line.rstrip()
    if prev and text[:1] in (" ", "\t"):
        return prev[0], prev[1], text

    m = _UVICORN.match(text)
    if m:
        rest = text[m.end():]
        access = _ACCESS.match(rest)
        if access:
            return command_line(access.group(1), access.group(2), access.group(3))
        level = m.group(1).upper()
        if level == "CRITICAL":
            level = "ERROR"
        if rest.startswith("connection "):
            return "DEBUG", "NETWORK", rest
        return ("DEBUG" if level == "INFO" else level), "SYSTEM", rest

    source = None
    tag = _TAG.match(text)
    if tag:
        source = SOURCES.get(tag.group(1).lower(), tag.group(1).upper())
        text = text[tag.end():]
    level = None
    lv = _LEVEL.match(text)
    if lv:
        level = lv.group(1).upper()
        level = {"WARN": "WARNING", "CRITICAL": "ERROR", "FATAL": "ERROR"}.get(level, level)
        text = text[lv.end():]
        if text[:1].islower():
            text = text[0].upper() + text[1:]
    if source is None:
        source = "SYSTEM"
    if level is None:
        if _ERROR_WORDS.search(text):
            level = "ERROR"
        elif stream == "stderr":
            level = ("DEBUG" if _PY_NOISE.search(text) else "WARNING") if _PY_WARNING.search(text) else "ERROR"
        elif _WARN_WORDS.search(text):
            level = "WARNING"
        else:
            level = "INFO"
    return level, source, text


def from_record(name: str, levelname: str, message: str):
    """(level, source, message) for a Python logging record."""
    level = {"WARN": "WARNING", "CRITICAL": "ERROR", "FATAL": "ERROR"}.get(levelname, levelname)
    if level not in LEVELS:
        level = "INFO"
    if name.startswith("asyncua") or name.startswith("opcua"):
        return level, "OPC", message
    if name.startswith("uvicorn"):
        return classify(f"{levelname}:     {message}")
    return level, "SYSTEM", f"{name}: {message}"

"""Wording shared by the log lines of the worker, the application and the API
server, so the LOGS tab says the same thing the same way wherever it came
from."""


def fmt_thickness(nm) -> str:
    """A thickness in pm below 1 nm and in nm from there up, as the GUI shows
    it: 52.31 pm, 5.012 nm."""
    try:
        v = float(nm)
    except (TypeError, ValueError):
        return "?"
    if abs(v) < 1:
        return f"{v * 1e3:.2f} pm"
    return f"{v:.3f} nm"


def fmt_duration(seconds) -> str:
    """1 h 05 min, 12 min 30 s, 45 s."""
    s = max(0, int(round(float(seconds))))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


def _mode_verdict(name: str, d) -> str | None:
    """Why one mode failed its lock conditions, or None when it met them."""
    if not d or not d.get("samples"):
        return f"{name}: no phase samples"
    mean, tol = d.get("mean_err"), d.get("tolerance")
    sigma, lim = d.get("sigma"), d.get("std_limit")
    if mean is not None and tol is not None and mean >= tol:
        return f"{name} never pulled in (|mean error| {mean:.2f} ≥ {tol:g} rad)"
    if sigma is not None and lim is not None and sigma >= lim:
        return f"{name} too noisy (σ {sigma:.3f} ≥ {lim:g} rad)"
    return None


def lock_failed_text(event) -> str:
    """One line on a failed lock attempt (a worker LockFailedEvent)."""
    reason = getattr(event, "reason", "timeout")
    if reason == "parked":
        return "GET LOCK with both modes parked (0 Hz): nothing to lock"
    if reason == "error":
        return f"The lock attempt stopped on an error: {getattr(event, 'message', '') or '?'}"
    fm = getattr(event, "freq_mass", None)
    where = f" at {fm:.0f} Hz" if isinstance(fm, (int, float)) and fm else ""
    why = [v for v in (_mode_verdict("mass mode", getattr(event, "mass", None)),
                       _mode_verdict("temp mode", getattr(event, "temp", None))) if v]
    return f"The mass mode did not lock{where}" + (f": {'; '.join(why)}" if why else "")

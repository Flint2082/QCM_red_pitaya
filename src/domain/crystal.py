import json
import os
import threading
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone


def _default_dir() -> str:
    base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "..", "..", "data", "crystals")


def profile_from_dict(data: dict) -> "CrystalProfile":
    """A profile from stored or uploaded JSON: unknown keys are dropped, and a
    material log that is not a list of entries is dropped too."""
    valid = {k: data[k] for k in CrystalProfile.__dataclass_fields__ if k in data}
    deposits = valid.get("deposits")
    if not isinstance(deposits, list):
        valid.pop("deposits", None)
    else:
        valid["deposits"] = [d for d in deposits if isinstance(d, dict) and d.get("id")]
    return CrystalProfile(**valid)


def sanitize_name(name: str) -> str:
    """Keep alphanumerics, hyphens, underscores and spaces; collapse spaces to underscores."""
    cleaned = "".join(c for c in name if c.isalnum() or c in "-_ ").strip()
    return cleaned.replace(" ", "_")


@dataclass
class CrystalProfile:
    name: str
    # Lock start frequencies
    freq_mass: float = 5983000.0
    freq_temp: float = 6570000.0
    # Pristine (uncoated) crystal frequency — Z-match reference; default 6 MHz, 0 = use run start
    freq_virgin: float = 6000000.0
    # Calibration coefficients (default: reference SC-cut calibration)
    fM_0: float = 5982438.448062406
    fM_1: float = 9.159340464734298
    fM_2: float = -0.10904938259265566
    fM_3: float = 0.00037590534093399105
    fT_0: float = 6574158.7173102535
    fT_1: float = -231.43245120384452
    fT_2: float = 1.2282423071087347
    fT_3: float = -0.0025499455088113026
    # Sensor parameters
    # Sauerbrey constant at freq_virgin, Z_q / (2 f^2): -13.3e-8 for a 6 MHz
    # SC-cut, -12.3e-8 for an AT-cut. It also gives the quartz impedance the
    # material Z-ratios are scaled to (domain/materials.py).
    mass_sensitivity: float = -13.3e-8  # kg/(m²·Hz) — negative: added mass lowers the frequency
    sens_area:        float = 5.25e-5  # m²
    tooling_ratio:    float = 1.0  # proportional scaling of reported thickness; 1.0 = no scaling
    # Usage stats
    hours_active:    float = 0.0
    total_deposited: float = 0.0  # nm, cumulative across sessions
    # What has been deposited on this crystal, oldest first: one entry per
    # thickness reference that was logged (see DEPOSIT_FIELDS), or added by hand.
    deposits: list = field(default_factory=list)
    # Metadata
    created:       str = ""
    last_modified: str = ""


# One deposit in a crystal's material log. Written by the server from the
# worker's DepositEvent (source "run") or from the operator (source "manual").
#   id                 unique within the crystal; a run's is its reference time
#   source             "run" or "manual"
#   material           library name, "" for manual film values
#   density            kg/m^3 the thickness was worked out with
#   z_ratio            the z the Lu-Lewis equation ran with (scaled to the cut)
#   start, end         ISO 8601 UTC
#   thickness_nm       film on the crystal: the reported thickness / tooling
#   areal_mass_ng_cm2  thickness x density
#   f_start, f_end     temperature-clean mass-mode frequency at the reference
#                      and at the last sample, Hz (None for a manual entry)
#   compensated        the thickness was temperature-compensated
#   runs               run logs it was recorded in
#   open               still being recorded
#   note               free text
DEPOSIT_FIELDS = ("id", "source", "material", "density", "z_ratio", "start", "end",
                  "thickness_nm", "areal_mass_ng_cm2", "f_start", "f_end",
                  "compensated", "runs", "open", "note")


def areal_mass_ng_cm2(thickness_nm, density) -> float | None:
    """Areal mass of a film, ng/cm^2, from its thickness (nm) and density (kg/m^3)."""
    try:
        return float(thickness_nm) * float(density) * 0.1
    except (TypeError, ValueError):
        return None


def deposit_summary(deposits: list) -> dict:
    """Totals of a material log: per material, and as layers (consecutive
    deposits of one material, oldest first), plus the frequency shift the
    logged deposits account for."""
    entries = sorted(deposits, key=lambda d: d.get("start") or "")
    per_material: dict[str, dict] = {}
    layers: list[dict] = []
    total_df, df_count = 0.0, 0
    for d in entries:
        name = d.get("material") or "(manual values)"
        t = d.get("thickness_nm") or 0.0
        mass = d.get("areal_mass_ng_cm2") or 0.0
        df = None
        if d.get("f_start") is not None and d.get("f_end") is not None:
            df = d["f_start"] - d["f_end"]
            total_df += df
            df_count += 1
        m = per_material.setdefault(name, {"material": name, "count": 0, "thickness_nm": 0.0,
                                           "areal_mass_ng_cm2": 0.0, "df_hz": 0.0})
        m["count"] += 1
        m["thickness_nm"] += t
        m["areal_mass_ng_cm2"] += mass
        m["df_hz"] += df or 0.0
        if layers and layers[-1]["material"] == name:
            layer = layers[-1]
        else:
            layer = {"material": name, "count": 0, "thickness_nm": 0.0,
                     "areal_mass_ng_cm2": 0.0, "first": d.get("start"), "last": None}
            layers.append(layer)
        layer["count"] += 1
        layer["thickness_nm"] += t
        layer["areal_mass_ng_cm2"] += mass
        layer["last"] = d.get("end") or d.get("start")
    return {"count": len(entries), "materials": list(per_material.values()), "layers": layers,
            "total_df_hz": total_df, "df_entries": df_count}


class CrystalManager:
    def __init__(self, crystals_dir: str | None = None):
        self.dir = crystals_dir or _default_dir()
        os.makedirs(self.dir, exist_ok=True)
        # Deposits are written from the event loop while REST requests save the
        # same profile from their own threads; one lock keeps a log update from
        # landing between another writer's load and save.
        self.lock = threading.RLock()

    def _path(self, name: str) -> str:
        return os.path.join(self.dir, f"{name}.json")

    def list_names(self) -> list[str]:
        try:
            return sorted(f[:-5] for f in os.listdir(self.dir) if f.endswith(".json"))
        except Exception:
            return []

    def load(self, name: str) -> CrystalProfile | None:
        path = self._path(name)
        if not os.path.exists(path):
            return None
        with open(path) as f:
            data = json.load(f)
        data["name"] = name  # canonical: name always comes from the filename
        return profile_from_dict(data)

    def save(self, profile: CrystalProfile):
        """Write the profile through a temp file, so a full SD card or a power
        cut mid-write leaves the old profile, calibration and material log
        intact instead of a truncated file."""
        now = datetime.now(timezone.utc).isoformat()
        if not profile.created:
            profile.created = now
        profile.last_modified = now
        path = self._path(profile.name)
        tmp = path + ".tmp"
        with self.lock:
            try:
                with open(tmp, "w") as f:
                    json.dump(asdict(profile), f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            except Exception:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise

    # ---- Material log ----

    def record_deposit(self, name: str, entry: dict) -> CrystalProfile | None:
        """Add a deposit to a crystal's log, or update the one with its id.
        Any other entry still marked open is closed: one reference is recorded
        at a time. None when there is no such crystal."""
        with self.lock:
            profile = self.load(name)
            if profile is None:
                return None
            for d in profile.deposits:
                if d.get("id") != entry["id"] and d.get("open"):
                    d["open"] = False
            for i, d in enumerate(profile.deposits):
                if d.get("id") == entry["id"]:
                    runs = list(d.get("runs") or [])
                    for r in entry.get("runs") or []:
                        if r not in runs:
                            runs.append(r)
                    merged = dict(d)
                    merged.update(entry)
                    merged["runs"] = runs
                    merged["note"] = d.get("note", "")  # the operator's, not the worker's
                    profile.deposits[i] = merged
                    break
            else:
                profile.deposits.append(entry)
            self.save(profile)
            return profile

    def delete_deposit(self, name: str, deposit_id: str) -> bool | None:
        """Remove one entry. None: no such crystal; False: no such entry."""
        with self.lock:
            profile = self.load(name)
            if profile is None:
                return None
            kept = [d for d in profile.deposits if d.get("id") != deposit_id]
            if len(kept) == len(profile.deposits):
                return False
            profile.deposits = kept
            self.save(profile)
            return True

    def clear_deposits(self, name: str) -> int | None:
        """Empty the log; returns how many entries went (None: no such crystal)."""
        with self.lock:
            profile = self.load(name)
            if profile is None:
                return None
            n = len(profile.deposits)
            profile.deposits = []
            self.save(profile)
            return n

    def delete(self, name: str) -> bool:
        path = self._path(name)
        if os.path.exists(path):
            os.remove(path)
            return True
        return False

    def exists(self, name: str) -> bool:
        return os.path.exists(self._path(name))

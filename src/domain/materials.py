"""Film materials: the density and Z-ratio a thickness is worked out with.

The library is one list, kept in data/materials.json. A box starts with ten
standard elements (STANDARD); the operator adds materials to it, changes them
and removes them, the standard ones included.

Z-ratio convention
------------------
A material's Z-ratio is stored the way published tables give it (Inficon's,
which most QCM controllers copy): z = Z_q / Z_f with Z_q the acoustic impedance
of **AT-cut** quartz, ZQ_AT. The Lu-Lewis (Z-match) equation needs Z_q of the
crystal actually in use, and that differs by cut: an SC-cut's C-mode is about
8 % stiffer, so on an SC crystal gold is 0.41, not the table's 0.381. The
quartz impedance is read from the crystal profile's mass sensitivity, which is
the Sauerbrey constant Z_q / (2 f^2) at the virgin frequency, so the scale is
2 |mass_sensitivity| f^2 / ZQ_AT: 1.00 for an AT-cut profile at -12.3e-8
kg/m2/Hz, 1.08 for an SC-cut one at -13.3e-8.

z = 1 (Z-match off) is not plain linear Sauerbrey: with the film's impedance
equal to the quartz's, the Lu-Lewis equation reduces to the period formula,
m = N_q rho_q (1/f - 1/f_virgin), which is Sauerbrey for small loads and stays
exact for any load of such a film.

When it matters
---------------
What decides it is the crystal's total load, delta = 1 - f/f_virgin, not one
deposit. Exact Lu-Lewis on a 6 MHz AT crystal (1 Dec 2026), shift at which the
thickness error reaches 0.1 % / 1 %:
- linear Sauerbrey: 0.1 % / 1 % (this code never uses it);
- z = 1 for gold: 1.9 % / 6 %, about (pi^2/3) |1 - z^2| delta^2; for films with
  z near 1 (Al) hardly ever, for soft films (z = 3) from 0.6 % / 2 %;
- a table z 10 % off, for gold: 10 % / 26 %, about (2 pi^2/3) z^2 eps delta^2.
A film of tens of nm on a fresh crystal is far below all of these.
"""

import json
import os
import re
import threading
from dataclasses import asdict, dataclass

# AT-cut quartz shear-wave acoustic impedance, kg/(m^2 s): 8.83e5 g/(cm^2 s),
# the basis of the published Z-ratio tables.
ZQ_AT = 8.834e6

# How the Z-ratio is used: "table" takes the material's, scaled to this
# crystal's quartz; "off" uses z = 1, the period formula.
ZMATCH_MODES = ("table", "off")

DENSITY_RANGE = (1.0, 100000.0)  # kg/m^3
Z_RANGE = (0.01, 20.0)
NAME_MAX = 32
_NAME_RE = re.compile(r"^[A-Za-z0-9 ._+\-()/%,]+$")


@dataclass(frozen=True)
class Material:
    name: str
    density: float      # kg/m^3
    z_ratio: float      # Z_q(AT) / Z_f, as published
    label: str = ""     # what it is ("gold"), for the standard elements


# The list a box starts with: bulk densities (CRC Handbook) and Z-ratios from
# the Inficon material table. They are ordinary entries: the operator can
# change or remove any of them. A thin film can be less dense than the bulk
# metal; where that is known, change the density or add the film under its
# own name.
STANDARD = (
    Material("Ag", 10490.0, 0.529, "silver"),
    Material("Al", 2700.0, 1.080, "aluminium"),
    Material("Au", 19320.0, 0.381, "gold"),
    Material("Cr", 7190.0, 0.305, "chromium"),
    Material("Cu", 8960.0, 0.437, "copper"),
    Material("Ni", 8908.0, 0.331, "nickel"),
    Material("Pd", 12023.0, 0.357, "palladium"),
    Material("Pt", 21450.0, 0.245, "platinum"),
    Material("Ti", 4506.0, 0.628, "titanium"),
    Material("W", 19250.0, 0.163, "tungsten"),
)

DEFAULT_MATERIAL = "Au"


def quartz_scale(mass_sensitivity: float, f_ref: float) -> float | None:
    """Z_q of the crystal over ZQ_AT, from its Sauerbrey constant (kg/m2/Hz,
    quoted at f_ref Hz). None when the profile gives nothing usable."""
    try:
        zq = 2.0 * abs(float(mass_sensitivity)) * float(f_ref) ** 2
    except (TypeError, ValueError):
        return None
    if not zq > 0:
        return None
    return zq / ZQ_AT


def effective_z(z_table: float, scale: float | None, zmatch: str) -> float:
    """The z the Lu-Lewis equation runs with: 1 with Z-match off, else the
    table value scaled to this crystal's quartz (unscaled without a scale)."""
    if zmatch == "off":
        return 1.0
    return round(float(z_table) * (scale if scale else 1.0), 5)


def validate_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise ValueError("a material needs a name")
    if len(name) > NAME_MAX:
        raise ValueError(f"a material name is at most {NAME_MAX} characters")
    if not _NAME_RE.match(name):
        raise ValueError("a material name may hold letters, digits, spaces and . _ + - ( ) / % , only")
    return name


def validate_values(density: float, z_ratio: float) -> tuple[float, float]:
    density, z_ratio = float(density), float(z_ratio)
    if not DENSITY_RANGE[0] <= density <= DENSITY_RANGE[1]:
        raise ValueError(f"density must be {DENSITY_RANGE[0]:g} to {DENSITY_RANGE[1]:g} kg/m3")
    if not Z_RANGE[0] <= z_ratio <= Z_RANGE[1]:
        raise ValueError(f"the Z-ratio must be {Z_RANGE[0]:g} to {Z_RANGE[1]:g}")
    return density, z_ratio


def log_token(name: str) -> str:
    """A material name as one space-free token for the run log's key=value rows."""
    return name.replace(" ", "_") if name else "-"


def _default_path() -> str:
    base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "..", "..", "data", "materials.json")


class MaterialLibrary:
    """The materials this box knows, in data/materials.json: one list, which
    starts as STANDARD and which the operator adds to, changes and prunes.
    Names are matched without regard to case."""

    def __init__(self, path: str | None = None):
        self.path = path or _default_path()
        self._lock = threading.Lock()
        self._items: dict[str, Material] = {m.name.lower(): m for m in STANDARD}
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                data = json.load(f)
        except FileNotFoundError:
            return   # a new box: the standard list
        except Exception as e:
            print(f"[Materials] Could not read {self.path}: {e}; using the standard list")
            return
        if "materials" in data:
            self._items = {}
            entries = data["materials"]
        else:
            entries = data.get("custom", [])   # 1 Dec 2026 format: the standard list + these
        for item in entries:
            try:
                name = validate_name(item["name"])
                density, z = validate_values(item["density"], item["z_ratio"])
            except (KeyError, TypeError, ValueError) as e:
                print(f"[Materials] Skipping a material in {self.path}: {e}")
                continue
            self._items[name.lower()] = Material(name, density, z, str(item.get("label") or ""))

    def _save(self) -> None:
        data = {"materials": [asdict(m) for m in self._sorted()]}
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _sorted(self) -> list[Material]:
        return sorted(self._items.values(), key=lambda m: m.name.lower())

    def get(self, name: str) -> Material | None:
        if not name:
            return None
        with self._lock:
            return self._items.get(name.lower())

    def all(self) -> list[Material]:
        with self._lock:
            return self._sorted()

    def as_dicts(self) -> list[dict]:
        return [asdict(m) for m in self.all()]

    def save(self, name: str, density: float, z_ratio: float) -> Material:
        """Add a material, or change the values of the one with this name in
        any case (it keeps its spelling and label). Raises ValueError for a
        bad name or value, OSError when the file cannot be written."""
        name = validate_name(name)
        density, z_ratio = validate_values(density, z_ratio)
        key = name.lower()
        with self._lock:
            old = self._items.get(key)
            if old is not None:
                name = old.name
            self._items[key] = Material(name, density, z_ratio, old.label if old else "")
            try:
                self._save()
            except Exception:
                if old is None:
                    del self._items[key]
                else:
                    self._items[key] = old
                raise
            return self._items[key]

    def delete(self, name: str) -> bool:
        key = (name or "").lower()
        with self._lock:
            old = self._items.pop(key, None)
            if old is None:
                return False
            try:
                self._save()
            except Exception:
                self._items[key] = old
                raise
            return True

"""Convert the run CSV to an npz of numeric columns (event rows dropped)."""
import csv, sys
import numpy as np
src, dst = sys.argv[1], sys.argv[2]
cols = ["timestamp_s","freq_mass_hz","freq_temp_hz","comp_mass_freq_hz","temperature_c","amp_mass","amp_temp",
        "lock_mass","lock_temp","pt100_c","cold_junction_c","zynq_die_c","clock_ppm","thickness_comp_nm","thickness_uncomp_nm"]
data = {c: [] for c in cols}
ev = []
with open(src, encoding="utf-8", newline="") as f:
    r = csv.DictReader(f)
    for row in r:
        if row["event_type"]:
            ev.append((row["timestamp_s"], row["event_type"], row["event_detail"][:300]))
            continue
        for c in cols:
            v = row.get(c, "")
            data[c].append(float(v) if v not in ("", None) else np.nan)
np.savez(dst, **{c: np.array(v) for c, v in data.items()})
for e in ev: print(e)
print(len(data["timestamp_s"]), "rows")

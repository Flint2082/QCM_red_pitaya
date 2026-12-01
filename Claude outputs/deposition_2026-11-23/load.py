import csv, sys, io, numpy as np
def load(path):
    raw = open(path, 'rb').read()
    nul = raw.find(b'\x00')
    if nul >= 0:
        cut = raw.rfind(b'\n', 0, nul) + 1
        print(f'# {path}: NUL from byte {nul} of {len(raw)} ({len(raw)-nul} zero bytes), keeping {cut}', file=sys.stderr)
        raw = raw[:cut]
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    ev = [(r['timestamp_s'], r['event_type'], r['event_detail'][:200]) for r in rows if r['event_type']]
    d = [r for r in rows if r['freq_mass_hz']]
    cols = {}
    for k in d[0].keys():
        if k in ('timestamp_iso','event_type','event_detail','temp_sensor_faults'): continue
        cols[k] = np.array([float(r[k]) if r[k] not in ('',) else np.nan for r in d])
    cols['faults'] = [r['temp_sensor_faults'] for r in d]
    return cols, ev

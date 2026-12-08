#!/usr/bin/env python3
"""Text view of an Altium .SchDoc or .PcbDoc, so that git can diff them.

Git cannot diff Altium's binary design files. With this script as a textconv
driver, `git diff`, `git log -p` and `git show` print what changed:

  SchDoc  every part with its parameters and footprint (one line per part, so a
          value change is a one-line diff), the free text and notes on the
          sheet, and the netlist: the pins on every net.
  PcbDoc  every footprint with its layer, position and rotation, the net names,
          and for each kind of layout primitive (tracks, vias, pours...) its
          size and hash, so you can see which kind changed.

Setup, once per clone (the diff=altium attribute is in .gitattributes):

  git config diff.altium.textconv "python tools/altium_text.py"

Then `git diff hw-v2.0 -- Hardware/QCM_hardware_V2/QCM_hardware_V2.SchDoc`
shows the schematic changes since the board was made. The binary file on disk
is untouched; this only changes what git prints.

Standard library only. Usage: python tools/altium_text.py FILE
It never fails: a file it cannot read prints its size and hash instead.
"""
import hashlib
import os
import re
import struct
import sys

END = 0xFFFFFFFA        # sector ids at or above this end a chain


# --------------------------------------------------------------------------
# OLE compound file (the container of every Altium binary document)

class CompoundFile:
    def __init__(self, data):
        if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise ValueError("not an OLE compound file")
        self.data = data
        self.ssz = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mssz = 1 << struct.unpack_from("<H", data, 0x20)[0]
        nfat, dir_start = struct.unpack_from("<II", data, 0x2C)
        self.cutoff, minifat_start, _, difat_start, ndifat = struct.unpack_from("<IIIII", data, 0x38)
        difat = list(struct.unpack_from("<109I", data, 0x4C))
        per = self.ssz // 4 - 1
        s = difat_start
        for _ in range(ndifat):
            if s >= END:
                break
            vals = struct.unpack_from(f"<{per + 1}I", data, self._off(s))
            difat += vals[:per]
            s = vals[per]
        self.fat = []
        for fs in difat[:nfat]:
            self.fat += struct.unpack_from(f"<{self.ssz // 4}I", data, self._off(fs))
        dirdata = self._chain(dir_start)
        self.entries = []
        for i in range(len(dirdata) // 128):
            e = dirdata[i * 128:(i + 1) * 128]
            nlen = struct.unpack_from("<H", e, 0x40)[0]
            left, right, child = struct.unpack_from("<III", e, 0x44)
            start, size = struct.unpack_from("<IQ", e, 0x74)
            if self.ssz == 512:
                size &= 0xFFFFFFFF          # version 3 files keep junk in the high half
            self.entries.append((e[:max(nlen - 2, 0)].decode("utf-16-le", "replace"), e[0x42],
                                 left, right, child, start, size))
        root = self.entries[0]
        self.ministream = self._chain(root[5])[:root[6]] if root[5] < END else b""
        mf = self._chain(minifat_start) if minifat_start < END else b""
        self.minifat = struct.unpack_from(f"<{len(mf) // 4}I", mf)
        self.streams = {}
        stack = [(root[4], "")]
        while stack:
            i, pre = stack.pop()
            if i >= len(self.entries):
                continue
            name, kind, left, right, child, _, _ = self.entries[i]
            stack += [(left, pre), (right, pre)]
            if kind == 2:
                self.streams[pre + name] = i
            elif kind == 1:
                stack.append((child, pre + name + "/"))

    def _off(self, sector):
        return (sector + 1) * self.ssz

    def _chain(self, s):
        out = []
        while s < END:
            if len(out) > len(self.fat):
                raise ValueError("FAT chain loops")
            out.append(self.data[self._off(s):self._off(s) + self.ssz])
            s = self.fat[s]
        return b"".join(out)

    def read(self, path):
        _, _, _, _, _, s, size = self.entries[self.streams[path]]
        if size >= self.cutoff:
            return self._chain(s)[:size]
        out = []
        while s < END and len(out) * self.mssz < size:
            out.append(self.ministream[s * self.mssz:(s + 1) * self.mssz])
            s = self.minifat[s]
        return b"".join(out)[:size]


def parse_props(raw):
    """b'|KEY=VALUE|...' -> dict with upper-case keys. Values are Windows-1252;
    a %UTF8%KEY holds the UTF-8 version of KEY and wins."""
    rec, utf8 = {}, {}
    for part in raw.split(b"|"):
        if b"=" in part:
            k, v = part.split(b"=", 1)
            k = k.decode("cp1252", "replace").upper()
            if k.startswith("%UTF8%"):
                utf8[k[6:]] = v.decode("utf-8", "replace")
            else:
                rec[k] = v.decode("cp1252", "replace")
    rec.update(utf8)
    return rec


def text_records(data, header_bits=24):
    """Length-prefixed records. SchDoc: 3-byte length + a type byte (0 = text);
    PcbDoc: a 4-byte length. Binary records come back as None."""
    i, mask = 0, (1 << header_bits) - 1
    while i + 4 <= len(data):
        word = struct.unpack_from("<I", data, i)[0]
        n, kind = word & mask, word >> header_bits
        body = data[i + 4:i + 4 + n]
        i += 4 + n
        yield parse_props(body.rstrip(b"\x00")) if kind == 0 else None


def natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


# --------------------------------------------------------------------------
# Schematic

SKIP_PARAMS = {"PINUNIQUEID", "COMMENT"}
TITLE_TEXT = {"File:", "Date:", "Sheet:", "of", "Engineer:", "Revision:", "Title", "Size", "Number"}


def coord(r, key):
    return int(r.get(key, 0) or 0) + int(r.get(key + "_FRAC", 0) or 0) / 100000.0


def on_segment(p, a, b, eps=1e-3):
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) > eps * max(1.0, abs(bx - ax) + abs(by - ay)):
        return False
    return min(ax, bx) - eps <= px <= max(ax, bx) + eps and min(ay, by) - eps <= py <= max(ay, by) + eps


def schdoc(cf, out):
    recs = list(text_records(cf.read("FileHeader")))
    body = [r or {} for r in recs[1:]]            # OWNERINDEX counts from the record after the header
    kids = {}
    for j, r in enumerate(body):
        if "OWNERINDEX" in r:
            kids.setdefault(int(r["OWNERINDEX"]), []).append(j)

    def owned(idx, kind, with_index=False):
        found = [(j, body[j]) for j in kids.get(idx, []) if body[j].get("RECORD") == kind]
        return found if with_index else [r for _, r in found]

    parts, pins, sheet_params = [], [], []
    for i, r in enumerate(body):
        if r.get("RECORD") != "1":
            continue
        des = next((d.get("TEXT", "?") for d in owned(i, "34")), "?")
        npart = int(r.get("PARTCOUNT", "2") or 2) - 1     # Altium stores the count plus one
        cur = r.get("CURRENTPARTID", "1")
        if npart > 1:
            des += "/" + chr(ord("A") + int(cur) - 1) if cur.isdigit() and 0 < int(cur) <= 26 else "/" + cur
        fields = {"comment": next((p.get("TEXT", "") for p in owned(i, "41")
                                   if p.get("NAME", "").upper() == "COMMENT"), r.get("COMMENT", ""))}
        for p in owned(i, "41"):
            name = p.get("NAME", "")
            if name.upper() not in SKIP_PARAMS and p.get("TEXT", "") not in ("", "*"):
                fields[name] = p.get("TEXT", "")
        foot = [m.get("MODELNAME", "") for j, _ in owned(i, "44", True) for m in owned(j, "45")
                if m.get("MODELTYPE", "").upper() == "PCBLIB" and m.get("ISCURRENT", "") == "T"]
        fields["footprint"] = ",".join(foot) or r.get("DESIGNITEMID", "")
        fields["lib"] = r.get("LIBREFERENCE", "")
        parts.append((des, fields))
        mode = r.get("DISPLAYMODE", "0")
        for p in owned(i, "2"):
            if p.get("OWNERPARTID", "-1") not in ("-1", "0", cur):
                continue
            if p.get("OWNERPARTDISPLAYMODE", "0") != mode:
                continue
            x, y, n = coord(p, "LOCATION.X"), coord(p, "LOCATION.Y"), coord(p, "PINLENGTH")
            dx, dy = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(p.get("PINCONGLOMERATE", "0")) & 3]
            pid = des.split("/")[0] + "." + p.get("DESIGNATOR", "?")
            pname = p.get("NAME", "")
            if pname and pname != p.get("DESIGNATOR"):
                pid += f"({pname})"
            pins.append((pid, (x + dx * n, y + dy * n)))

    # Free text, notes, text frames; the title block and loose digits are noise.
    texts = []
    for r in body:
        t = r.get("RECORD")
        if t in ("4", "28", "209"):
            txt = r.get("TEXT", "").replace("~1", " / ").strip()
            if txt and not txt.startswith("=") and txt not in TITLE_TEXT and re.search(r"[A-Za-z]", txt) \
                    and len(txt) > 1 and r.get("OWNERINDEX", "-1") in ("-1", "0", ""):
                texts.append(txt)
        elif t == "41" and r.get("OWNERINDEX") is None and r.get("TEXT", "*") not in ("*", ""):
            sheet_params.append(f"{r.get('NAME')} = {r.get('TEXT')}")

    # Netlist: wires, net labels, power ports and ports joined by union-find.
    wires = []
    for r in body:
        if r.get("RECORD") == "27":
            n = int(r.get("LOCATIONCOUNT", 0) or 0)
            wires.append([(coord(r, f"X{k}"), coord(r, f"Y{k}")) for k in range(1, n + 1)])
    names = []        # (name, point)
    for r in body:
        t = r.get("RECORD")
        if t in ("25", "17"):
            names.append((r.get("TEXT", ""), (coord(r, "LOCATION.X"), coord(r, "LOCATION.Y"))))
        elif t == "18":
            x, y, w = coord(r, "LOCATION.X"), coord(r, "LOCATION.Y"), coord(r, "WIDTH")
            vertical = int(r.get("STYLE", "0") or 0) in (4, 5, 6, 7)
            for pt in ((x, y), (x, y + w) if vertical else (x + w, y)):
                names.append(("port " + r.get("NAME", ""), pt))
    junctions = [(coord(r, "LOCATION.X"), coord(r, "LOCATION.Y")) for r in body if r.get("RECORD") == "29"]

    parent = list(range(len(wires) + len(pins) + len(names)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    def wires_at(pt):
        return [w for w, pts in enumerate(wires)
                if any(on_segment(pt, pts[k], pts[k + 1]) for k in range(len(pts) - 1))]

    for w, pts in enumerate(wires):
        for end in (pts[0], pts[-1]) if pts else ():
            for v in wires_at(end):
                union(w, v)
    for j in junctions:
        hit = wires_at(j)
        for v in hit[1:]:
            union(hit[0], v)
    P, N = len(wires), len(wires) + len(pins)
    points = [(P + i, pt) for i, (_, pt) in enumerate(pins)] + [(N + i, pt) for i, (_, pt) in enumerate(names)]
    by_point = {}
    for node, pt in points:
        by_point.setdefault((round(pt[0], 3), round(pt[1], 3)), []).append(node)
        for w in wires_at(pt):
            union(node, w)
    for nodes in by_point.values():
        for v in nodes[1:]:
            union(nodes[0], v)
    first = {}
    for i, (nm, _) in enumerate(names):
        if nm in first:
            union(N + i, first[nm])
        first.setdefault(nm, N + i)

    nets = {}
    for i, (pid, _) in enumerate(pins):
        nets.setdefault(find(P + i), [[], set()])[0].append(pid)
    for i, (nm, _) in enumerate(names):
        if find(N + i) in nets:
            nets[find(N + i)][1].add(nm)
    lines, single = [], []
    for pinlist, nmset in nets.values():
        pinlist.sort(key=natural)
        if not nmset and len(pinlist) == 1:
            single.append(pinlist[0])
            continue
        label = " = ".join(sorted(nmset, key=natural)) if nmset else "Net" + pinlist[0].split("(")[0].replace(".", "_")
        lines.append(f"{label}: {' '.join(pinlist)}")

    out.append("## Parts")
    for des, f in sorted(parts, key=lambda p: natural(p[0])):
        extra = " ".join(f"{k}={v}" for k, v in sorted(f.items()) if k not in ("comment", "footprint", "lib"))
        out.append(f"{des:8s} {f['comment']!s:24s} footprint={f['footprint']} lib={f['lib']}"
                   + (f" {extra}" if extra else ""))
    out.append("")
    out.append("## Text and notes on the sheet")
    out += sorted(texts, key=natural)
    if sheet_params:
        out.append("")
        out.append("## Sheet parameters")
        out += sorted(sheet_params)
    out.append("")
    out.append("## Nets")
    out += sorted(lines, key=natural)
    out.append("")
    out.append("## Unconnected pins")
    out += sorted(single, key=natural)


# --------------------------------------------------------------------------
# PCB

# Streams whose content is layout; each is summarised by size and hash.
LAYOUT = ("Arcs6", "Fills6", "Pads6", "Polygons6", "Regions6", "ShapeBasedRegions6", "Texts6", "Tracks6",
          "Vias6", "Dimensions6", "BoardRegions", "Rules6", "Classes6", "DifferentialPairs6")


def pcbdoc(cf, out):
    out.append("## Footprints (designator, footprint, layer, x, y, rotation)")
    rows, comps = [], []
    for r in text_records(cf.read("Components6/Data"), header_bits=32):
        comps.append((r or {}).get("SOURCEDESIGNATOR", "?"))
        if not r:
            continue
        try:
            rot = f"{float(r.get('ROTATION', '0')):g}"
        except ValueError:
            rot = r.get("ROTATION", "")
        rows.append((r.get("SOURCEDESIGNATOR", "?"),
                     f"{r.get('SOURCEDESIGNATOR', '?'):8s} {r.get('PATTERN', ''):28s} {r.get('LAYER', ''):7s} "
                     f"{r.get('X', '')} {r.get('Y', '')} rot={rot}"))
    out += [row for _, row in sorted(rows, key=lambda t: natural(t[0]))]
    out.append("")
    out.append("## Nets")
    nets = [(r or {}).get("NAME", "") for r in text_records(cf.read("Nets6/Data"), header_bits=32)]
    out += sorted(set(nets), key=natural)
    out.append("")
    out.append("## Layout (records, hash): a changed line = that kind of primitive changed")
    for name in LAYOUT:
        path = name + "/Data"
        if path in cf.streams:
            out.append(f"{name:20s} {summarise(cf.read(path), name, nets, comps)}")


def normalise(rec, kind, nets, comps):
    """A primitive record without what changes on a save that edits nothing:
    flags bit 0 (it toggles like the SELECTION= of the text records) and the
    net, polygon and component indices, which become the names they point to.
    Layout after the 5-byte header: layer, flags1, flags2, net u16, then for
    tracks/arcs/fills/regions polygon u16 and component u16."""
    d = bytearray(rec[5:])
    if len(d) < 9:
        return rec
    d[1] &= 0xFE
    net = struct.unpack_from("<H", d, 3)[0]
    tag = nets[net] if net < len(nets) else ""
    d[3:5] = b"\0\0"
    if kind != "Vias6":
        comp = struct.unpack_from("<H", d, 7)[0]
        tag += "|" + (comps[comp] if comp < len(comps) else "")
        d[5:9] = b"\0" * 4
    return rec[:5] + tag.encode("utf-8") + b"\0" + bytes(d)


def split(d, typed):
    """Split a primitive stream into records: typed = 1-byte type + 4-byte length
    (all records of one type), else a 4-byte length. None if it does not fit."""
    out, i, head = [], 0, 5 if typed else 4
    while i < len(d):
        if i + head > len(d):
            return None
        n = struct.unpack_from("<I", d, i + head - 4)[0]
        if (typed and d[i] != d[0]) or i + head + n > len(d):
            return None
        out.append(d[i:i + head + n])
        i += head + n
    return out


NORMALISED = ("Arcs6", "Fills6", "Regions6", "ShapeBasedRegions6", "Tracks6", "Vias6")


def summarise(d, kind, nets, comps):
    """Record count and an order-independent hash: Altium reorders primitives
    on save, so a plain hash would report changes that are not there."""
    typed = split(d, True)
    recs = typed or split(d, False)
    if recs is None:
        return f"{len(d):6d} bytes   {hashlib.sha1(d).hexdigest()[:12]}"
    if typed and kind in NORMALISED:
        recs = [normalise(r, kind, nets, comps) for r in recs]
    return f"{len(recs):6d} records {hashlib.sha1(b''.join(sorted(recs))).hexdigest()[:12]}"


# --------------------------------------------------------------------------

def main():
    path = sys.argv[1]
    with open(path, "rb") as f:
        data = f.read()
    out = []
    try:
        cf = CompoundFile(data)
        if "Components6/Data" in cf.streams:
            out.append("# Altium PCB (text view by tools/altium_text.py)")
            pcbdoc(cf, out)
        elif "FileHeader" in cf.streams:
            out.append("# Altium schematic (text view by tools/altium_text.py)")
            schdoc(cf, out)
        else:
            raise ValueError("no schematic or PCB streams")
    except Exception as e:                      # never break git diff
        out = [f"# {os.path.basename(path)}: no text view ({type(e).__name__}: {e})"]
    out.append("")
    out.append(f"# file: {len(data)} bytes, sha1 {hashlib.sha1(data).hexdigest()[:12]}")
    sys.stdout.buffer.write(("\n".join(out) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()

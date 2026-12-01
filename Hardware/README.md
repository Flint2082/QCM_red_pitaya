# Hardware

Altium Designer projects for the QCM electronics.

| Folder | Contents | Manufactured version |
|---|---|---|
| `PCB_Project/` | V1 analog board (`QCM_hardware.PrjPcb`, `QCM_circuit.*`): summing amplifier and crystal gain stage | tag `hw-v1.0` (Gerbers of 13 Jan 2026) |
| `QCM_hardware_V2/` | V2 board: Red Pitaya and fan mount, sub-rack shape, LTC2986 temperature front end (U3), 5 V DC-DC (U4) and 7809 (U5) supplies | tag `hw-v2.0` (Gerbers of 5 Oct 2026) |
| `QCM_frontpanel_V2/` | V2 front panel | no fab files in git |
| `Crystal_holder/` | Crystal holder PCB | tag `holder-v1.0` (Gerbers of 13 Aug 2026) |
| `MultiBoard_Project/` | 3D assembly of the V2 boards (`Assembly1.MbaDoc`, `collection.step`) | n/a |

## Manufactured vs current

- A **tag** marks the files that went to the fab. The zip in
  `Project Outputs for */` at that tag is exactly what the fab got.
- **`master`** holds the current design: fixes found on the built boards and
  improvements for the next order. Each change since the last order is listed in
  the change log below.

To open a manufactured version next to the current one:

```powershell
git worktree add ..\QCM_hw-v2.0 hw-v2.0
```

This makes a second checkout at the tag in a sibling folder; open its `.PrjPcb`
in Altium and don't save into it. Remove it with `git worktree remove ..\QCM_hw-v2.0`.
For a single file:
`git show hw-v2.0:Hardware/QCM_hardware_V2/QCM_hardware_V2.SchDoc > V2_as_built.SchDoc`.

Note on `hw-v2.0`: the SchDoc and PcbDoc at that tag were committed on 19 Oct,
two weeks after the Gerbers. If the two disagree, the zip is the board.

### Seeing what changed

Git cannot diff the binary SchDoc and PcbDoc files by itself.
[`tools/altium_text.py`](../tools/altium_text.py) turns them into text for
`git diff`, `git log -p` and `git show` (standard-library Python, no install).
Turn it on once per clone; `.gitattributes` already routes the files to it:

```powershell
git config diff.altium.textconv "python tools/altium_text.py"
```

Then, for example:

```powershell
git diff hw-v2.0 -- Hardware/QCM_hardware_V2/QCM_hardware_V2.SchDoc
```

shows every part whose value, footprint or parameters changed since the order,
added or removed parts, new notes on the sheet, and nets whose pins changed. For
a PcbDoc it shows moved or swapped footprints, net names, and which kind of
primitive changed (tracks, vias, pours, rules), not the geometry itself.
`git log -p -- <file>` walks the whole history of one board this way.

### Ordering a new revision

1. Fold every open item of the change log into the schematic and PCB.
2. Set the revision: the title block's `Revision` field (empty now) and a
   silkscreen text such as `QCM V2.1`, so the boards can be told apart.
3. Generate the outputs, commit the zip, then tag:
   `git tag -a hw-v2.1 -m "QCM_hardware_V2 rev 2.1, ordered <date> from <fab>"`
   and `git push origin hw-v2.1`.
4. Start a new section in the change log.

A minor revision stays in the same folder with a new tag. A redesign gets a new
folder, as V1 to V2 did.

Population differences (DNP, other value) belong in an Altium variant, not in a
copy of the project. V2 already has `low_profile_BNC` and `high_profile_BNC`. A
`production` variant with U3 and its parts not fitted would cover the units
without the LTC2986.

## QCM_hardware_V2 change log

### Since hw-v2.0 (in the schematic on `master`)

| Part | hw-v2.0 | Now | Date | Note |
|---|---|---|---|---|
| C30, C31 (U4, DC-DC) | 100 pF | 220 nF | 17 Nov (1 nF), 24 Nov | |
| C32, C33 (U4, DC-DC) | 100 nF | 22 µF | 24 Nov | `Value` parameter still says 68 nF; fix before making a BOM |
| C34, C35 (U5, 7809) | 100 pF | 220 nF | 17 Nov (1 nF), 24 Nov | |
| C36, C37 (U5, 7809) | 100 nF | 22 µF | 24 Nov | `Value` parameter still says 68 nF |
| C11 (U3 VREF_BYP, pin 11) | 10 µF | 10 µF | 17 Nov | Schematic note: "C11 needed to be 0.1uF"; the part value is not changed yet |

PCB (17 Nov save): no track or via moved and no footprint moved. The polygons
were re-poured (one region more), 12 vias got different solder-mask (tenting)
settings, and some design rules changed.

### Found on the built board, not in the schematic yet

From the LTC2986 bring-up, 26–28 Oct 2026:

- U3 (LTC2986) VDD is drawn on +5 V. The built board runs it at 3.3 V.
- U3 VREFOUT/VREFP (pins 13/14) has no capacitor. The datasheet asks for at
  least 1 µF.
- R22 (RTD sense resistor) has no value in the schematic. The software assumes
  1 kΩ (`RSENSE_OHMS`).
- U4's 400 kHz ripple (about 100 mV p-p) disturbed the LTC2986 readings. The
  C30–C37 change addresses it. A ferrite + LDO rail for U3 and the TSic was
  also suggested.

## Housekeeping

- Libraries: the V2 project lists `QCM_hardware_V2.SCHLIB` (not in the repo) and
  `T:\Flint\PcbLib1.PcbLib` (a network drive). The parts are embedded in the
  SchDoc and PcbDoc, so the design opens without them. Copy the libraries into
  `Hardware/Libraries/` to edit parts from a clone.
- The V1 and V2 projects still list CAMtastic `.Cam` files, which git no longer
  tracks. Remove them in Altium (right-click, Remove from Project) next time the
  project is open. The V2 project also points at `..\PCB_Project\CAMtastic2.Cam`.
- Still write the reason for a change in the commit message and the change log:
  the diff shows what changed, not why.
- Ignored as Altium-generated (see `.gitignore`): `History/`,
  `Project Logs for */`, `__Previews/`, everything in `Project Outputs for */`
  except the zip, `*.Cam`, `*.WAS`, `*.PrjPcbStructure`.

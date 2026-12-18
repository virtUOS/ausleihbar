# Door-display case

A printable case for the e-ink door signs (ADR-0022, `docs/door-displays.md`).
It holds the board **and** its battery and clips onto the existing 150 × 150 mm
door sign without drilling. Two printed parts: a back part that clips onto the
sign and a one-piece hood (front frame, top, floor, both side walls). Every
screw goes in from the wall side, so none can be reached while the case hangs. Two security grub screws clamp it to the sign's
aluminium rails. Charging happens on the wall: a power bank hangs from the
case in a separate cradle.

![5.79" case with cradle above the sign](previews/5.79-assembly_sign.png)

| Variant | Use | Board | Battery | Outer size (W × H × D from the wall) |
|---|---|---|---|---|
| `5.79` | meeting rooms and other rooms | CrowPanel 168 × 57 with its glued white end pieces; screwed to the back part through its five standoffs | EEMB LP103395, 95 × 33 × 10, behind the board | 172.6 × 62.6 × 25 mm |
| `2.1` | single offices | bare PCB 63 × 31 × 11.5, no mounting holes: pressed against the front frame | 55 × 35 × 10, left of the board | 150 × 42 × 16.5 mm |

The case sits 20 mm above the sign so a USB-C plug fits between them.

## Files

| File | Content |
|---|---|
| `case.scad` | entry point: pick `variant` and `part` (OpenSCAD customizer) |
| `params.scad` | **every dimension**, the variant table and estimates marked "measure" |
| `bracket.scad` | the clip: hidden tongue behind the sign, bridge, front lip with the grub screws |
| `back.scad` | plate on the wall, web to the bracket, battery ribs; 5.79: pillars under the standoffs; 2.1: pads pressing the board |
| `hood.scad` | one piece: front frame with the display window, top, floor (USB-C opening, BAT plug bay, cradle dovetail slot), side walls; the right wall has flexure keys (MENU, EXIT) and, on the 5.79", the dial slot |
| `cradle.scad` | cradle for the power bank (VRURC 20000 mAh, 107 × 69.5 × 25 mm) |
| `stl/` | ready-to-print STLs of every part, both variants, in print pose (as of the fitting test prints) |
| `tests/check_parts.py` | renders every part of both variants and checks sizes, clashes and the USB-C space |
| `previews/` | rendered pictures of every part |

## Print the test piece first

`bracket_test` is a 30 mm section of the clip with one screw. It prints in a few
minutes. Push it from above over the top edge at the right end of a real sign
(not along the side rail), until its closed end (the side stop) touches the
sign's right edge. Then check:

1. **Tongue:** does it slide into the gap behind the aluminium plate without
   force, and without play? Tune `tongue_t` (must stay below 4).
2. **Lip and bridge:** does the lip sit close to the rail? Tune `sign_t`,
   `lip_clear`, `rail_step`.
3. **Screw:** does it hit the middle of the side rail? Tune `rail_w`.
4. **Side stop:** does it clear the acrylic's lock screw? Tune `stop_h`.

First print (2026-12): tongue 3.4 mm and lip clearance 0.5 mm gave about 1 mm
play front to back; then 3.7 / 0.2 mm. Second print (whole back part, lying,
tree supports under the lip): the support residue made the slot too tight,
it had to be sanded to 7 mm, and the side stops were tight on the sign's
edges. Now `lip_clear` 0.7 (7.0 mm slot) and `stop_play` 1 mm per side.

Both variants fit after test prints (2026-12-18): the bracket, the display
windows, the keys (`keys`, `key_z`), USB-C, the 2.1" pads and the 5.79"
standoffs (`holes`; the four corner holes are slots). Still estimates,
marked "measure" in `params.scad`, though the case fits without them:

- 5.79": the standoff thread (M2.5 assumed, `board_screw_d`);
- 2.1": the self-tapping screw's pilot hole and head counterbore
  (`hood_screw_pilot`, `hood_screw_head_d`, `hood_screw_head_h`).

## Parts per sign

| Part | Count | Colour |
|---|---|---|
| `back` | 1 | any |
| `hood` | 1 | any |
| `bar` | 1 (5.79" only; print lying flat) | any |
| `cradle` | 1 per charging kit, not per sign (one per variant: its plate follows the hood depth) | any |

Ready-made STLs are in `stl/`. **After changing a dimension, export them
again** so they match the model: all at once with
`python3 tests/check_parts.py --export stl/`, or one at a time:
`openscad -o hood.stl -D 'variant="2.1"' -D 'part="hood"' -D print_pose=true case.scad`.

### Hardware per sign

- 2 × M3 heat-set inserts in the bracket lip (up to 5.7 mm long, Ø 4 mm hole,
  6 mm deep)
- 5.79": 5 × short M2.5 screws (about 5–6 mm, head up to 5.4 mm) from the
  wall side: they sit deep in the pillars, 1.5 mm behind the standoffs, so
  the board's original screws may already do (check the thread first)
- 2.1": 2 × self-tapping M3 × 8 screws with a point and a flat head (Ø 6 mm,
  about 1 mm high) from the wall side into the hood; they cut their own thread
  in the 2.5 mm pilot holes
- 2 × M3 × 6–8 **security grub screws, Torx with pin**, plus the matching bit
- 2.1": double-sided foam tape for the battery (the 5.79" battery is clamped
  by rails and snap arms on the back part)

## Print settings

- **PETG or ASA**, not PLA: corridors get warm, and PLA creeps under clamping load.
- 0.2 mm layers, 4 walls, 30 % infill; the clip at 100 % infill.
- Corners lifting off the bed shift the screw holes of the 5.79" back part: print it
  with a 5–8 mm brim, on a clean bed, without draught, part fan low.
- Orientation: the STLs from `--export` already lie this way (the parts
  are modelled in their mounted pose; `-D print_pose=true` turns them).
  **Switch the slicer's automatic supports off** and add only the ones named
  here: supports inside the hood or between bar, ledges and pillars would
  eat the 0.2–0.3 mm fits.
  - `back` **lying on its wall side**: plate, tongue, pillars, ribs,
    battery rails and snap arms grow straight up. Only the two front lips of the clip need
    support (tree supports from the tongue, painted on in the slicer; a
    0.2 mm top Z distance helps them come off). The deep screw bores in the
    pillars end in a short bridge.
  - `hood` **front face down**: side walls, top and floor stand vertically, the
    screw bosses (2.1) have 45° wedges, the slot boss is on top. The window
    and the USB-C opening bridge short spans; the bar ledges (5.79") are 2 mm
    overhangs. No supports.
  - `bar` lying on its side (6 mm face down) so the forked ends print as
    open slots. No supports.
  - `cradle` standing upright (cup floor down). No supports: the dovetail
    tab has 45° flanks and a 45° gusset carries the plate. The cup leaves 2 mm round the power bank
    (`pb_clear`); two small lips on the front top edges keep it from tipping
    out (`pb_lip`).

## Assembly

1. Melt the inserts into the bracket lip (from the rail side).
2. Lay the hood face down and put the board in from behind, display against
   the front frame, keys towards the right wall, USB-C over the floor opening.
3. Plug in the battery:
   - 5.79": the BAT plug points down into the bay below the floor; fold the
     cable back up behind the board. Put the battery's lower long side under
     the noses of the three rails on the back part, then press its upper long
     side down until the two snap arms click over it. Rails and arms squeeze
     it in height and hold it against the plate; the ribs at the ends keep it
     roughly in place sideways (98 mm room, the cable end may be the longer
     one).
   - 2.1": battery into the hood, just right of the left screw boss, cable
     through the floor groove to the connector.
4. 5.79" only: put the locking bar (`bar`) upright on the back of the board,
   about 5 mm left of the two small ledges on the hood floor and under the top
   wall, and slide it right so its forked ends take the ledges, up to their
   stops. It stays put there and keeps the hood from being pulled off
   forwards once the board is screwed.
5. Lay the back part on (its tab drops into the floor groove) and screw it
   from the wall side:
   - 5.79": the five short M2.5 screws down the pillar bores into the standoffs:
     start all five, push the board towards the keys, then tighten. The four
     corner holes are slots for a slightly shrunk or warped print. The
     back part's lock block drops into the gap left of the bar, so the bar
     can no longer slide out.
   - 2.1": the two self-tapping M3 × 8 screws into the hood, by hand and only
     until snug; the pads press the board into the
     front frame.
6. Turn in the two security grub screws until they just stand out at the back
   of the lip.
7. Push the case onto the sign from above, tongue behind the aluminium plate,
   side stops against the sign's edges, and tighten the two grub screws with
   the Torx-pin bit until it sits firm. Do not over-tighten: the screws press
   on the aluminium rail.

## Charging

Slide the cradle's dovetail tab into the slot under the case from the front, put the
power bank in, and connect it to the display's USB-C socket with a short cable
(an angled plug is tidiest). The board's charge LED glows through a small peep
hole — in the top wall on the 5.79", in the floor on the 2.1" — and goes off
when the battery is full. Take the cradle away afterwards; it is only held by
the slot, so do not pull on the cable.

## Keys

MENU and EXIT are tongues cut free in the right wall. Only a 4 mm strip at
the hinge is thinned to 1 mm; the rest stays full wall and carries the
chamfered button, so the button cannot break off the thin skin. On the 5.79"
the tongues hinge towards the wall (the thumb dial sits between the keys),
on the 2.1" they hinge upwards (no dial slot); the upper one ends at the top
wall and is about 2 mm shorter, so it presses a little harder. Inside, a small
recess takes the switch's plunger; its floor just touches the tip (`key_gap`).
If a key does not click, lower `key_gap`; if it is pressed all the time, raise it.

## Flashing (5.79")

The back part has two pin holes, each with a guide tube up to the board: the
one nearer the middle reaches BOOT, the outer one RESET (positions taken from
a photo, ±1.5 mm). Take the case off the sign, connect USB-C, hold BOOT with a
pin or opened paper clip and tap RESET to enter the download mode. Normally
the firmware flashes over USB without them.

## Checks

```bash
python3 tests/check_parts.py            # about 10 minutes
python3 tests/check_parts.py --previews # also regenerates previews/
```

The script fails on any OpenSCAD warning, on wrong sizes, on overlaps between
parts or with the board/battery/plunger/plug dummies, if anything blocks the
USB-C plug or the thumb dial, if a board screw misses its pillar (5.79) or the
pads miss the board (2.1), and if the board or battery can move.

## Deutsch — Kurzfassung

Gehäuse für die Türschilder aus zwei Druckteilen (Rückteil mit Klemme,
einteilige Haube). Es wird ohne Bohren auf das vorhandene Schild
gesteckt und mit zwei Sicherheits-Madenschrauben (Torx mit Stift) an den
Alu-Leisten festgeklemmt. Zuerst `bracket_test` drucken und am echten Schild
ausprobieren, dann die Werte in `params.scad` anpassen. Material PETG oder ASA.
Geladen wird an der Wand: Powerbank in die Ladeschale, Schale von vorn in die
Nut unter dem Gehäuse schieben.

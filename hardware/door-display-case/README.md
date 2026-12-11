# Door-display case

A printable case for the e-ink door signs (ADR-0022, `docs/door-displays.md`).
It holds the board **and** its battery and clips onto the existing 150 × 150 mm
door sign without drilling. Two security grub screws clamp it to the sign's
aluminium rails. Charging happens on the wall: a power bank hangs from the
case in a separate cradle.

![5.79" case with cradle above the sign](previews/5.79-assembly_sign.png)

| Variant | Use | Board | Battery | Outer size (W × H × D from the wall) |
|---|---|---|---|---|
| `5.79` | meeting rooms and other rooms | Elecrow acrylic sandwich 168 × 57 × 9 | EEMB LP103395, 95 × 33 × 10, behind the board | 183 × 68 × 25 mm |
| `2.1` | single offices | bare PCB 63 × 31 × 15 | 55 × 35 × 10, left of the board | 150 × 49 × 20 mm |

The case sits 20 mm above the sign so a USB-C plug fits between them.

## Files

| File | Content |
|---|---|
| `case.scad` | entry point: pick `variant` and `part` (OpenSCAD customizer) |
| `params.scad` | **every dimension**, the variant table and estimates marked "measure" |
| `bracket.scad` | the clip: hidden tongue behind the sign, bridge, front lip with the grub screws |
| `back.scad` | plate on the wall, web to the bracket, battery ribs, screw holes |
| `hood.scad` | front with the display window, top wall, floor with USB-C opening and cradle T-slot |
| `endcap.scad` | silver end caps; the right one has flexure keys (MENU, EXIT) and the dial opening |
| `cradle.scad` | cradle for the power bank (VRURC 20000 mAh, 107 × 69.5 × 25 mm) |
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
play front to back; now 3.7 / 0.2 mm.

Then measure the boards and check the values marked "measure" in
`params.scad`: USB-C position (`usb_x`), battery connector position (`bat_x`),
key positions (`keys`, `key_z`), the charge LED (`led`) and the display window
(`window`, `window_dx`, `window_dy`).

## Parts per sign

| Part | Count | Colour |
|---|---|---|
| `back` | 1 | white |
| `hood` | 1 | white |
| `endcap_left`, `endcap_right` | 1 each | silver |
| `cradle` | 1 per charging kit, not per sign | any |

Export all STLs at once with
`python3 tests/check_parts.py --export stl/`, or one at a time:
`openscad -o hood.stl -D 'variant="2.1"' -D 'part="hood"' case.scad`.

### Hardware per sign

- 8 × M3 heat-set inserts (up to 5.7 mm long, Ø 4 mm hole, 6 mm deep): 2 in the bracket lip,
  2 in the hood bosses, 4 in the end caps
- 6 × M3 × 6 button-head screws (ISO 7380) from the wall side
  (hood + end caps); their heads sit flush in the counterbores of the back plate
- 2 × M3 × 6–8 **security grub screws, Torx with pin**, plus the matching bit
- double-sided foam tape for the battery (optional)

## Print settings

- **PETG or ASA**, not PLA: corridors get warm, and PLA creeps under clamping load.
- 0.2 mm layers, 4 walls, 30 % infill; the clip at 100 % infill.
- Orientation:
  - `back` **standing on its bottom edge**: tongue and front lip stand on the
    bed, the bridge spans the 7 mm between them, the plate rises vertically.
    Use a brim. The small battery ribs and the hook tab overhang 1.5–2 mm.
  - `hood` **front face down**: the screw bosses have 45° wedges, the board
    stops grow from the front; the T-slot boss is then on top. The window and
    the USB-C opening bridge short spans.
  - end caps on their outer face.
  - `cradle` standing upright (cup floor down) with **tree supports under the
    plate** that carries the T-tab — the only part that needs supports.
- End caps in silver filament, or print everything in one job with AMS or the
  H2D's second nozzle.

## Assembly

1. Melt in the inserts: bracket lip (from the rail side), hood bosses, end caps.
2. Lay the hood face down and put the board in behind the window, USB-C over
   the floor opening, under the stops.
3. Put the battery between its ribs on the back part and plug it in; lay the
   cable in the floor groove of the hood.
4. Place the end caps beside the hood, then lay the back part on top (its tab
   drops into the floor groove of the hood) and drive all six screws from the
   wall side: two into the hood, two into each end cap.
5. Turn in the two security grub screws until they just stand out at the back
   of the lip.
6. Push the case onto the sign from above, tongue behind the aluminium plate,
   and tighten the two grub screws with the Torx-pin bit until it sits firm.
   Do not over-tighten: the screws press on the aluminium rail.

## Charging

Slide the cradle's T-tab into the slot under the case from the front, put the
power bank in, and connect it to the display's USB-C socket with a short cable
(an angled plug is tidiest). The board's charge LED glows through a small peep
hole — in the top wall on the 5.79", in the floor on the 2.1" — and goes off
when the battery is full. Take the cradle away afterwards; it is only held by
the T-slot, so do not pull on the cable.

## Checks

```bash
python3 tests/check_parts.py            # about 3 minutes
python3 tests/check_parts.py --previews # also regenerates previews/
```

The script fails on any OpenSCAD warning, on wrong sizes, on overlaps between
parts or with the board/battery dummies, and if anything blocks the USB-C plug.

## Deutsch — Kurzfassung

Gehäuse für die Türschilder, wird ohne Bohren auf das vorhandene Schild
gesteckt und mit zwei Sicherheits-Madenschrauben (Torx mit Stift) an den
Alu-Leisten festgeklemmt. Zuerst `bracket_test` drucken und am echten Schild
ausprobieren, dann die Werte in `params.scad` anpassen. Material PETG oder ASA.
Geladen wird an der Wand: Powerbank in die Ladeschale, Schale von vorn in die
Nut unter dem Gehäuse schieben.

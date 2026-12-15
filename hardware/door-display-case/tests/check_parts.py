#!/usr/bin/env python3
"""Render every (variant, part) of the door-display case headless and check it.

Each case renders case.scad with OpenSCAD, parses the ASCII STL and compares
the bounding box with the expected one (tolerance TOL mm). Any WARNING or
ERROR line in the OpenSCAD log fails the case.

Usage: python3 tests/check_parts.py [--previews] [--export DIR]
  --previews    also write previews/<variant>-<part>.png
  --export DIR  also write the printable STLs to DIR
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CASE = os.path.join(ROOT, "case.scad")
OPENSCAD = os.environ.get("OPENSCAD", "openscad")
TOL = 0.5
MAX_CLASH_MM3 = 1.0


def params():
    """Numeric constants from params.scad (simple `name = number;` lines)."""
    values = {}
    with open(os.path.join(ROOT, "params.scad")) as fh:
        for line in fh:
            m = re.match(r"\s*(\w+)\s*=\s*(-?[\d.]+)\s*;", line)
            if m:
                values[m.group(1)] = float(m.group(2))
    return values


def render(variant, part, extra=None):
    render.volume = 0.0
    """Render one part; return (bbox_min, bbox_max, log). bbox is None if empty."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "part.stl")
        cmd = [OPENSCAD, "-o", out, "-D", f'variant="{variant}"', "-D", f'part="{part}"']
        for key, val in (extra or {}).items():
            cmd += ["-D", f"{key}={val}"]
        cmd.append(CASE)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        log = proc.stdout + proc.stderr
        if proc.returncode != 0 and "top level object is empty" not in log:
            log += f"\nERROR: openscad exited with {proc.returncode}"
        if not os.path.exists(out):
            return None, None, log
        lo = [float("inf")] * 3
        hi = [float("-inf")] * 3
        tri = []
        volume = 0.0
        with open(out) as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("vertex"):
                    xyz = [float(v) for v in line.split()[1:4]]
                    lo = [min(a, b) for a, b in zip(lo, xyz)]
                    hi = [max(a, b) for a, b in zip(hi, xyz)]
                    tri.append(xyz)
                    if len(tri) == 3:
                        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
                        volume += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx)
                                   + az * (bx * cy - by * cx)) / 6.0
                        tri = []
        render.volume = abs(volume)
        if lo[0] == float("inf"):
            return None, None, log
        return lo, hi, log


def log_problems(log, part=""):
    problems = []
    for l in log.splitlines():
        if not l.startswith(("WARNING", "ERROR")) or "top level object is empty" in l:
            continue
        # assembly and probes combine touching parts, never printed as one
        if (part == "assembly" or part.startswith(("clash", "usb_probe", "battery_shift", "board_shift", "dial_probe", "screw_probe", "button_probe", "pad_probe", "bar_"))) and "2-manifold" in l:
            continue
        problems.append(l)
    return problems


P = params()

# Each case: (variant, part, expected bbox [(xmin,xmax),(ymin,ymax),(zmin,zmax)] or "empty")
# A None bound is not checked.
CASES = [
    ("5.79", "bracket_test",
     [(-P["test_len"] / 2, P["test_len"] / 2 + P["bracket_end_extra"] + P["stop_play"]),
      (-P["tongue_len"], P["bridge_t"]),
      (0, P["sign_wall_gap"] + P["sign_t"] + P["lip_clear"] + P["lip_t"])]),
    ("5.79", "back", [(-86.3, 86.3), (-P["tongue_len"], 82.6), (0, 18.7)]),
    ("2.1", "back", [(-78, 78), (-P["tongue_len"], 62), (0, 18.7)]),
    # one-piece hood: as wide as the back plate, the right key nubs 0.8 proud
    ("5.79", "hood", [(-86.3, 87.8), (10, 82.6), (3, 25)], {"tol": 0.05}),
    ("2.1", "hood", [(-75, 76.5), (14, 62), (3, 16.5)], {"tol": 0.05}),
    ("5.79", "assembly", [(-86.3, 87.8), (-P["tongue_len"], 82.6), (0, 25)]),
    ("2.1", "assembly", [(-78, 78), (-P["tongue_len"], 62), (0, 18.7)]),
    # board, battery, switch plungers and BAT plug must not touch the case
    ("5.79", "clash_content", "empty"),
    ("2.1", "clash_content", "empty"),
    ("5.79", "clash_back_hood", "empty"),
    ("2.1", "clash_back_hood", "empty"),
    ("5.79", "cradle", [(-38.75, 38.75), (-100.3, 19.1), (6, 59)]),
    ("2.1", "cradle", [(-38.75, 38.75), (-100.3, 19.1), (5.5, 53.7)]),
    ("5.79", "clash_cradle", "empty"),
    ("2.1", "clash_cradle", "empty"),
    ("5.79", "usb_probe", "empty"),
    ("2.1", "usb_probe", "empty"),
    # the thumb dial's edge must be reachable through the right wall
    ("5.79", "dial_probe", "empty"),
    # the screws must hit the pillars (5.79) and the pads must reach the board (2.1)
    ("5.79", "screw_probe", "hit"),
    ("5.79", "button_probe", "empty"),
    ("5.79", "bar", [(37, 43), (23.3, 80.3), (7.2, 16)]),
    # print poses (STL export): hood front face down at the bottom, cradle upright
    ("5.79", "hood", [(-86.3, 87.8), (-82.6, -10), (-25, -3)], {"defines": {"print_pose": "true"}, "tol": 0.05}),
    ("5.79", "cradle", [(-38.75, 38.75), (-59, -6), (-100.3, 19.1)], {"defines": {"print_pose": "true"}}),
    ("5.79", "bar_insert", "empty"),
    ("5.79", "bar_clash", "empty"),
    ("5.79", "bar_pull", "hit"),
    ("5.79", "bar_board", "hit"),
    ("5.79", "bar_locked", "hit"),
    ("5.79", "bar_hold", "hit"),
    ("5.79", "battery_shift", "hit", {"defines": {"shift_x": 0, "shift_y": 0, "shift_z": 1}}),
    ("2.1", "pad_probe", "hit"),
    ("2.1", "screw_probe_core", "empty"),
    ("2.1", "screw_probe_bite", "hit"),
    ("5.79", "battery_shift", "hit", {"defines": {"shift_x": 2, "shift_y": 0}}),
    ("5.79", "battery_shift", "hit", {"defines": {"shift_x": -2, "shift_y": 0}}),
    ("5.79", "battery_shift", "hit", {"defines": {"shift_x": 0, "shift_y": 2}}),
    ("5.79", "battery_shift", "hit", {"defines": {"shift_x": 0, "shift_y": -2}}),
    ("5.79", "board_shift", "hit", {"defines": {"shift_x": 0, "shift_y": 2}}),
    ("5.79", "board_shift", "hit", {"defines": {"shift_x": -2, "shift_y": 0}}),
    ("5.79", "board_shift", "hit", {"defines": {"shift_x": 2, "shift_y": 0}}),
    ("2.1", "battery_shift", "hit", {"defines": {"shift_x": 2, "shift_y": 0}}),
    ("2.1", "battery_shift", "hit", {"defines": {"shift_x": -2, "shift_y": 0}}),
    ("2.1", "battery_shift", "hit", {"defines": {"shift_x": 0, "shift_y": 2}}),
    ("2.1", "battery_shift", "hit", {"defines": {"shift_x": 0, "shift_y": -2}}),
    ("2.1", "board_shift", "hit", {"defines": {"shift_x": 0, "shift_y": 2}}),
    ("2.1", "board_shift", "hit", {"defines": {"shift_x": -2, "shift_y": 0}}),
    ("2.1", "board_shift", "hit", {"defines": {"shift_x": 2, "shift_y": 0}}),
]


def check_case(variant, part, expect, tol=TOL, extra=None):
    lo, hi, log = render(variant, part, extra)
    errors = log_problems(log, part)
    if expect == "empty":
        # touching faces leave zero-volume slivers; only real overlap counts
        if lo is not None and render.volume > MAX_CLASH_MM3:
            errors.append(f"overlap {render.volume:.1f} mm3 in bbox "
                          f"{[round(a, 1) for a in lo]}..{[round(b, 1) for b in hi]}")
    elif expect == "hit":
        # the shifted dummy must run into a printed part
        if lo is None or render.volume <= MAX_CLASH_MM3:
            errors.append("nothing stops this movement")
    elif lo is None:
        errors.append("render produced no geometry")
    else:
        for axis, (want, a, b) in enumerate(zip(expect, lo, hi)):
            if want is None:
                continue
            wlo, whi = want
            if wlo is not None and abs(a - wlo) > tol:
                errors.append(f"axis {'XYZ'[axis]} min {a:.2f} != {wlo:.2f}")
            if whi is not None and abs(b - whi) > tol:
                errors.append(f"axis {'XYZ'[axis]} max {b:.2f} != {whi:.2f}")
    return errors


PRINTED = ["bracket_test", "back", "hood", "bar", "cradle"]


def write_previews():
    out_dir = os.path.join(ROOT, "previews")
    os.makedirs(out_dir, exist_ok=True)
    for variant in ("5.79", "2.1"):
        for part in PRINTED + ["assembly_sign"]:
            if part in ("bracket_test", "bar") and variant == "2.1":
                continue  # one only / 5.79 only
            png = os.path.join(out_dir, f"{variant}-{part}.png")
            subprocess.run([OPENSCAD, "-o", png, "--imgsize=1200,900", "--autocenter", "--viewall",
                            "--camera=0,0,0,-20,-25,0,0",
                            "-D", f'variant="{variant}"', "-D", f'part="{part}"', CASE],
                           capture_output=True, text=True)
            print(f"preview {png}")


def export_stls(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for variant in ("5.79", "2.1"):
        for part in PRINTED:
            if part in ("bracket_test", "bar") and variant == "2.1":
                continue
            # the cradle's plate length follows the hood depth: one per variant
            name = part if part == "bracket_test" else f"{variant}-{part}"
            stl = os.path.join(out_dir, f"{name}.stl")
            subprocess.run([OPENSCAD, "-o", stl, "-D", f'variant="{variant}"', "-D", f'part="{part}"',
                            "-D", "print_pose=true", CASE], capture_output=True, text=True)
            print(f"export {stl}")


def main():
    if "--previews" in sys.argv:
        write_previews()
    if "--export" in sys.argv:
        export_stls(sys.argv[sys.argv.index("--export") + 1])
    failed = 0
    if not P.get("tongue_t", 99) < P.get("sign_wall_gap", 0):
        print("FAIL params: tongue_t must be < sign_wall_gap")
        failed += 1
    for case in CASES:
        variant, part, expect = case[:3]
        opts = case[3] if len(case) > 3 else {}
        errors = check_case(variant, part, expect, opts.get("tol", TOL), opts.get("defines"))
        status = "PASS" if not errors else "FAIL"
        label = f"{variant}/{part}" + (f" {opts['defines']}" if opts.get("defines") else "")
        print(f"{status} {label}")
        for e in errors:
            print(f"    {e}")
        failed += bool(errors)
    print(f"{len(CASES) - failed}/{len(CASES)} cases passed (+ params check)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

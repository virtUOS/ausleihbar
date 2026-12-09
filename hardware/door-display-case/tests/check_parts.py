#!/usr/bin/env python3
"""Render every (variant, part) of the door-display case headless and check it.

Each case renders case.scad with OpenSCAD, parses the ASCII STL and compares
the bounding box with the expected one (tolerance TOL mm). Any WARNING or
ERROR line in the OpenSCAD log fails the case.

Usage: python3 tests/check_parts.py [--previews]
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
    """Render one part; return (bbox_min, bbox_max, log). bbox is None if empty."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "part.stl")
        cmd = [OPENSCAD, "-o", out, "-D", f'variant="{variant}"', "-D", f'part="{part}"']
        for key, val in (extra or {}).items():
            cmd += ["-D", f"{key}={val}"]
        cmd.append(CASE)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        log = proc.stdout + proc.stderr
        if not os.path.exists(out):
            return None, None, log
        lo = [float("inf")] * 3
        hi = [float("-inf")] * 3
        with open(out) as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("vertex"):
                    xyz = [float(v) for v in line.split()[1:4]]
                    lo = [min(a, b) for a, b in zip(lo, xyz)]
                    hi = [max(a, b) for a, b in zip(hi, xyz)]
        if lo[0] == float("inf"):
            return None, None, log
        return lo, hi, log


def log_problems(log):
    return [l for l in log.splitlines() if l.startswith(("WARNING", "ERROR"))
            and "top level object is empty" not in l]


P = params()

# Each case: (variant, part, expected bbox [(xmin,xmax),(ymin,ymax),(zmin,zmax)] or "empty")
# A None bound is not checked.
CASES = [
    ("5.79", "bracket_test",
     [(-P["test_len"] / 2, P["test_len"] / 2 + P["bracket_end_extra"]),
      (-P["tongue_len"], P["bridge_t"]),
      (0, P["sign_wall_gap"] + P["sign_t"] + P["lip_clear"] + P["lip_t"])]),
    ("5.79", "back", [(-84.5, 84.5), (-P["tongue_len"], 86), (0, 18.5)]),
    ("2.1", "back", [(-77, 77), (-P["tongue_len"], 64), (0, 18.5)]),
    ("5.79", "usb_probe", "empty"),
    ("2.1", "usb_probe", "empty"),
]


def check_case(variant, part, expect):
    lo, hi, log = render(variant, part)
    errors = log_problems(log)
    if expect == "empty":
        if lo is not None:
            errors.append(f"expected empty, got bbox {lo}..{hi}")
    elif lo is None:
        errors.append("render produced no geometry")
    else:
        for axis, (want, a, b) in enumerate(zip(expect, lo, hi)):
            if want is None:
                continue
            wlo, whi = want
            if wlo is not None and abs(a - wlo) > TOL:
                errors.append(f"axis {'XYZ'[axis]} min {a:.2f} != {wlo:.2f}")
            if whi is not None and abs(b - whi) > TOL:
                errors.append(f"axis {'XYZ'[axis]} max {b:.2f} != {whi:.2f}")
    return errors


def main():
    failed = 0
    if not P.get("tongue_t", 99) < P.get("sign_wall_gap", 0):
        print("FAIL params: tongue_t must be < sign_wall_gap")
        failed += 1
    for variant, part, expect in CASES:
        errors = check_case(variant, part, expect)
        status = "PASS" if not errors else "FAIL"
        print(f"{status} {variant}/{part}")
        for e in errors:
            print(f"    {e}")
        failed += bool(errors)
    print(f"{len(CASES) - failed}/{len(CASES)} cases passed (+ params check)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

// Door-display case — entry point. Pick the variant and the part to export.
// Render a part: openscad -o out.stl -D 'variant="5.79"' -D 'part="body"' case.scad

variant = "5.79"; // [5.79, 2.1]
part = "bracket_test"; // [bracket_test, back, hood, cradle, assembly, assembly_sign, usb_probe]

include <params.scad>
include <bracket.scad>
include <back.scad>
include <hood.scad>
include <cradle.scad>

if (part == "bracket_test") {
    // one end of the bracket: fits over the right end of the sign
    bracket(test_len, [false, true]);
}

if (part == "back") back();
if (part == "hood") hood();
if (part == "cradle") cradle();
if (part == "assembly") { back(); hood(); }
if (part == "assembly_sign") {
    color("white") hood();
    color("silver") back();
    color("lightblue") cradle();
    %sign_dummy();
}

// Dummy board, battery, switch plungers and BAT plug at their nominal places
// (for clash checks).
module board_dummy() { translate([board_x0(), board_y0(), board_z0()]) cube(v("board")); }
module battery_dummy() { translate(battery_pos()) cube(v("battery")); }
module content() {
    board_dummy();
    battery_dummy();
    // MENU / EXIT plungers stand past the board's right edge
    for (k = [v("keys")[0], v("keys")[2]])
        translate([board_x0() + v("board")[0] - 0.01, board_y0() + k - 1.25, board_front() + v("key_z") - 1.25])
            cube([key_protrude + 0.01, 2.5, 2.5]);
    // BAT plug hanging down from the connector (5.79)
    if (v("bat_bay"))
        translate([board_x0() + v("bat_x") - jst_plug[0] / 2, board_y0() - jst_plug[2], board_front() - 3 - jst_plug[1]])
            cube([jst_plug[0], jst_plug[2] + 0.01, jst_plug[1]]);
}
module printed() { back(); hood(); }
// the pads press into the board on purpose: left out of the clash check
module printed_no_pads() { difference() { printed(); for (p = v("pads"))
    translate([board_x0() + p[0] - p[2] / 2 - 0.01, board_y0() + p[1] - p[3] / 2 - 0.01, back_t])
        cube([p[2] + 0.02, p[3] + 0.02, board_front() - p[4] + press - back_t + 0.01]); } }

// Debugging: which single part overlaps the content / another part.
other = "hood";
module single(name) {
    if (name == "back") back();
    if (name == "hood") hood();
}
if (part == "clash_one") intersection() { content(); single(other); }
// Fit probes: the board / battery dummy moved by (shift_x, shift_y) must hit
// something — otherwise it can rattle that way.
shift_x = 0;
shift_y = 0;
if (part == "battery_shift") intersection() { translate([shift_x, shift_y, 0]) battery_dummy(); printed(); }
if (part == "board_shift") intersection() { translate([shift_x, shift_y, 0]) board_dummy(); printed(); }
if (part == "content") content();
if (part == "clash_content") intersection() { content(); printed_no_pads(); }
// The existing sign (aluminium plate + acrylic + rails), for clash checks.
module sign_dummy() { translate([-sign_w / 2, -150, sign_wall_gap]) cube([sign_w, 150, sign_t]); }
if (part == "clash_cradle") intersection() { cradle(); union() { printed(); sign_dummy(); } }
if (part == "clash_back_hood") intersection() { back(); hood(); }

usb_probe_z0 = web_t + 0.5; // probe starts in front of the web

// Everything that would block a straight USB-C plug between case and sign.
// Expected to be empty.
if (part == "usb_probe")
    intersection() {
        union() { back(); hood(); cradle(); }
        translate([board_x0() + v("usb_x") - usb_open_w / 2, 0.5, usb_probe_z0])
            cube([usb_open_w, usb_gap - 1, 100]);
    }

// The thumb dial's edge (behind the slot) must be free: expected empty.
if (part == "dial_probe")
    intersection() {
        hood();
        translate([v("outer_w") / 2 - side_t - clr, board_y0() + v("keys")[1] - 6, board_front() + v("key_z") - 2.5])
            cube([side_t + clr + 1, 12, 5]);
    }
// Each board screw must run through a pillar (5.79).
if (part == "screw_probe")
    intersection() {
        back();
        for (p = hole_pos()) translate([p[0], p[1], back_t + 1]) cylinder(d = board_screw_d + 1, h = 2);
    }
// The pads must reach into the board (2.1).
if (part == "pad_probe") intersection() { back(); board_dummy(); }

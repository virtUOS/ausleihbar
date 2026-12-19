// Door-display case — entry point. Pick the variant and the part to export.
// Render a part: openscad -o out.stl -D 'variant="5.79"' -D 'part="body"' case.scad

variant = "5.79"; // [5.79, 2.1]
part = "bracket_test"; // [bracket_test, back, hood, bar, cradle, assembly, assembly_sign, usb_probe]
print_pose = false;     // true: turn hood and cradle into their print orientation (used for the STL export)

include <params.scad>
include <bracket.scad>
include <back.scad>
include <hood.scad>
include <cradle.scad>
include <bar.scad>

if (part == "bracket_test") {
    // one end of the bracket: fits over the right end of the sign
    bracket(test_len, [false, true]);
}

if (part == "back") back();
// print poses: hood front face down, cradle cup floor down (mounted Y becomes Z);
// back and bracket_test are already modelled lying on the bed side
if (part == "hood") if (print_pose) rotate([180, 0, 0]) hood(); else hood();
if (part == "cradle") if (print_pose) rotate([90, 0, 0]) cradle(); else cradle();
if (part == "bar") if (print_pose) rotate([0, 90, 0]) lock_bar(); else lock_bar();   // print: on its side, forks as open slots
if (part == "assembly") { back(); hood(); if (v("bar")) lock_bar(); }
if (part == "assembly_sign") {
    color("white") hood();
    color("silver") back();
    if (v("bar")) color("orange") lock_bar();
    color("lightblue") cradle();
    %sign_dummy();
}

// Dummy board, battery, switch plungers and BAT plug at their nominal places
// (for clash checks).
module board_dummy() { translate([board_x0(), board_y0(), board_z0()]) cube(v("board")); }
module battery_dummy() { translate(battery_pos()) cube(v("battery")); }
module content() {
    board_dummy();
    // the snap arms squeeze the battery on purpose (5.79): left out here
    translate(battery_pos()) cube(v("battery") - [0, v("bat_clamp") ? bat_squeeze : 0, 0]);
    // MENU / EXIT plungers stand past the board's right edge
    for (k = [v("keys")[0], v("keys")[2]])
        translate([board_x0() + v("board")[0] - 0.01, board_y0() + k - 1.25, board_front() + v("key_z") - 1.25])
            cube([key_protrude + min(key_gap, 0) + 0.01, 2.5, 2.5]);   // the keys touch the tips on purpose
    // BAT plug hanging down from the connector (5.79)
    if (v("bat_bay"))
        translate([board_x0() + v("bat_x") - jst_plug[0] / 2, board_y0() - jst_plug[2], board_front() - 3 - jst_plug[1]])
            cube([jst_plug[0], jst_plug[2] + 0.01, jst_plug[1]]);
}
module printed() { back(); hood(); if (v("bar")) lock_bar(); }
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
shift_z = 0;
if (part == "battery_shift") intersection() { translate([shift_x, shift_y, shift_z]) battery_dummy(); printed(); }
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
// Each board screw must run through a pillar's floor under the standoff (5.79).
if (part == "screw_probe")
    intersection() {
        back();
        for (p = hole_pos()) translate([p[0], p[1], board_z0() - frame_gap - pillar_floor + 0.2]) cylinder(d = board_screw_d + 1, h = 1);
    }
// Hood screws (2.1), head flush in its counterbore: head and core fit in
// without touching (empty), the thread (d = 3) bites into the hood (hit).
module hood_screws(d, head = true) {
    for (p = hood_boss_pos()) translate([p[0], p[1], hood_screw_head_h]) {
        cylinder(d = d, h = hood_screw_len);
        if (head) translate([0, 0, -1]) cylinder(d = 6, h = 0.99);
    }
}
if (part == "screw_probe_core") intersection() { hood_screws(2.2); printed(); }
if (part == "screw_probe_bite") intersection() { hood_screws(3, false); hood(); }
// A pin through the BOOT/RESET holes reaches the board unobstructed: expected empty
if (part == "button_probe") intersection() {
    for (p = button_pos()) translate([p[0], p[1], -1]) cylinder(d = button_hole_d - 0.4, h = board_z0() + 1);
    printed();
}
// The pads must reach into the board (2.1).
if (part == "pad_probe") intersection() { back(); board_dummy(); }

// Locking bar (5.79):
// - on its way in (left of its place) it must pass the ledges: expected empty
if (part == "bar_insert") intersection() { lock_bar(false); union() { hood(); board_dummy(); } }
// - in place it touches nothing (board nominal at the frame): expected empty
if (part == "bar_clash") intersection() { lock_bar(); union() { back(); hood(); board_dummy(); } }
// - hood pulled 1 mm forwards runs into the bar: hit
if (part == "bar_pull") intersection() { translate([0, 0, 1]) hood(); lock_bar(); }
// - bar pushed 1 mm forwards runs into the board: hit
if (part == "bar_board") intersection() { translate([0, 0, 1]) lock_bar(); translate([0, 0, -frame_gap]) board_dummy(); }
// - bar pushed 1 mm towards the wall is held by the ledges (forked ends): hit
if (part == "bar_hold") intersection() { translate([0, 0, -1]) lock_bar(); hood(); }
// - bar slid 1 mm back left runs into the lock block: hit
if (part == "bar_locked") intersection() { translate([-1, 0, 0]) lock_bar(); back(); }

// Door-display case — entry point. Pick the variant and the part to export.
// Render a part: openscad -o out.stl -D 'variant="5.79"' -D 'part="body"' case.scad

variant = "5.79"; // [5.79, 2.1]
part = "bracket_test"; // [bracket_test, back, hood, endcap_left, endcap_right, assembly, usb_probe]

include <params.scad>
include <bracket.scad>
include <back.scad>
include <hood.scad>
include <endcap.scad>

if (part == "bracket_test") {
    // one end of the bracket: fits over the right end of the sign
    bracket(test_len, [false, true]);
}

if (part == "back") back();
if (part == "hood") hood();
if (part == "endcap_left") endcap("left");
if (part == "endcap_right") endcap("right");
if (part == "assembly") { back(); hood(); endcap("left"); endcap("right"); }

// Dummy board and battery at their nominal places (for clash checks).
module content() {
    b = v("board");
    bat = v("battery");
    h = v("outer_h");
    translate([board_x0(), usb_gap + floor_t + clr, board_z0()]) cube(b);
    by = v("battery_pos") == "behind"
        ? usb_gap + floor_t + (h - wall - floor_t) / 2
        : usb_gap + floor_t + bat[1] / 2 + clr;
    translate([v("battery_x") - bat[0] / 2, by - bat[1] / 2, back_t]) cube(bat);
}
module printed() { back(); hood(); endcap("left"); endcap("right"); }

// Debugging: which single part overlaps the content / another part.
other = "hood";
module single(name) {
    if (name == "back") back();
    if (name == "hood") hood();
    if (name == "endcap_left") endcap("left");
    if (name == "endcap_right") endcap("right");
}
if (part == "clash_one") intersection() { content(); single(other); }
if (part == "content") content();
if (part == "clash_content") intersection() { content(); printed(); }
if (part == "clash_back_hood") intersection() { back(); hood(); }
if (part == "clash_caps") intersection() { union() { back(); hood(); } union() { endcap("left"); endcap("right"); } }

usb_probe_z0 = web_t + 0.5; // probe starts in front of the web

// Everything that would block a straight USB-C plug between case and sign.
// Expected to be empty.
if (part == "usb_probe")
    intersection() {
        union() { back(); hood(); }
        translate([-(sign_w / 2 - clip_len - 1), 0.5, usb_probe_z0])
            cube([2 * (sign_w / 2 - clip_len - 1), usb_gap - 1, 100]);
    }

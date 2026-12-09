// Door-display case — entry point. Pick the variant and the part to export.
// Render a part: openscad -o out.stl -D 'variant="5.79"' -D 'part="body"' case.scad

variant = "5.79"; // [5.79, 2.1]
part = "bracket_test"; // [bracket_test, back, usb_probe]

include <params.scad>
include <bracket.scad>
include <back.scad>

if (part == "bracket_test") {
    // one end of the bracket: fits over the right end of the sign
    bracket(test_len, [false, true]);
}

if (part == "back") back();

usb_probe_z0 = web_t + 0.5; // probe starts in front of the web

// Everything that would block a straight USB-C plug between case and sign.
// Expected to be empty.
if (part == "usb_probe")
    intersection() {
        union() { back(); }
        translate([-(sign_w / 2 - clip_len - 1), 0.5, usb_probe_z0])
            cube([2 * (sign_w / 2 - clip_len - 1), usb_gap - 1, 100]);
    }

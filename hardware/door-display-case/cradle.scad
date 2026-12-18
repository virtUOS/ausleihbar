// Charging cradle: slides with its dovetail tab into the slot under the case and
// hangs in front of the sign while the power bank charges the display.
// Prints upright (cup floor down) without support: dovetail tab, 45° gusset.
// Modelled in the mounted position of the current variant.

module cradle() {
    y0 = usb_gap;
    d = v("depth");
    sx = v("slot_x");
    sl = v("slot_len");
    in = [pb[0] + 2 * pb_clear, pb[2] + 2 * pb_clear];   // cup inside: X, Z
    lip_front = sign_wall_gap + sign_t + lip_clear + lip_t;
    cup_z0 = max(d - 1, lip_front + 0.5);              // back of the cup, in front of the clip's lip
    plate_top = y0 - slot_boss[1] - 0.3;
    plate_bot = plate_top - plate_t;
    pb_top = plate_bot - 1;
    pb_bottom = pb_top - pb[1];
    zr = d - sl + 1;                                   // rear end of tab and plate
    // dovetail tab (slot_clear smaller all round), standing on the plate
    translate([sx, y0 - slot_boss[1], zr])
        linear_extrude(sl - 1)
            difference() {
                offset(delta = -slot_clear) slot_profile();
                translate([-50, -50]) square([100, 50 - 0.3 + 0.01]);   // below the boss: plate
            }
    // plate from the tab forward to the cup, with a 45° gusset underneath down
    // to the cup's back wall: stiff, and prints upright without support
    translate([sx, 0, 0])
        hull() {
            translate([-10, plate_bot, zr]) cube([20, plate_t + 0.01, cup_z0 + cup_back_t - zr]);
            translate([-gusset_w / 2, plate_bot - (cup_z0 - zr), cup_z0])
                cube([gusset_w, 0.01, cup_back_t]);
        }
    // back wall of the cup; above the cup only a spine as wide as the slot
    // boss carries up to the plate, so the USB cable passes beside it
    translate([sx - in[0] / 2 - wall, pb_bottom - wall, cup_z0])
        cube([in[0] + 2 * wall, cup_h + wall, cup_back_t]);
    translate([sx - slot_boss[0] / 2, pb_bottom, cup_z0])
        cube([slot_boss[0], plate_top - pb_bottom, cup_back_t]);
    // cup: floor, sides and front up to cup_h; front cut-out shows the display/ports
    translate([sx - in[0] / 2 - wall, pb_bottom - wall, cup_z0])
        difference() {
            cube([in[0] + 2 * wall, cup_h + wall, in[1] + cup_back_t + wall]);
            translate([wall, wall, cup_back_t]) cube([in[0], cup_h + 0.01, in[1]]);
            translate([wall + 12, wall + 10, in[1] + cup_back_t - 0.01]) cube([in[0] - 24, cup_h, wall + 0.02]);
        }
    // lips on the front strips: keep the loose power bank from tipping out
    // forwards; the top is a 45° funnel, the underside a short overhang
    for (lx = [0, in[0] - 12])
        translate([sx - in[0] / 2 + lx, pb_bottom - wall, cup_z0 + cup_back_t + in[1] + 0.01])
            rotate([90, 0, 90]) linear_extrude(12)
                // points are [Y, Z] after the rotation
                polygon([[cup_h + wall, 0], [cup_h + wall - pb_lip[0], -pb_lip[0]],
                         [cup_h + wall - pb_lip[1], -pb_lip[0]], [cup_h + wall - pb_lip[1], 0]]);
}

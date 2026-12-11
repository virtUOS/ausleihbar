// Charging cradle: slides with its T-tab into the slot under the case and
// hangs in front of the sign while the power bank charges the display.
// Modelled in the mounted position of the current variant.

module cradle() {
    y0 = usb_gap;
    d = v("depth");
    sx = v("slot_x");
    in = [pb[0] + 2 * pb_clear, pb[2] + 2 * pb_clear];   // cup inside: X, Z
    lip_front = sign_wall_gap + sign_t + lip_clear + lip_t;
    cup_z0 = max(d - 1, lip_front + 0.5);              // back of the cup, in front of the clip's lip
    plate_top = y0 - slot_boss[1] - 0.3;
    pb_top = plate_top - 3 - 1;
    pb_bottom = pb_top - pb[1];
    // T-tab (0.4 mm smaller than the slot all round)
    translate([sx - (slot_head[0] - 0.8) / 2, y0 - slot_boss[1] + slot_neck[1] + 0.2, d - slot_len + 1])
        cube([slot_head[0] - 0.8, slot_head[1] - 0.4, slot_len - 1]);
    translate([sx - (slot_neck[0] - 0.8) / 2, plate_top - 0.01, d - slot_len + 1])
        cube([slot_neck[0] - 0.8, slot_neck[1] + 0.5, slot_len - 1]);
    // plate forward over the sign's lip to the cup
    translate([sx - 10, plate_top - 3, d - slot_len + 1]) cube([20, 3, cup_z0 + wall - (d - slot_len + 1)]);
    // back wall of the cup up to the plate
    translate([sx - in[0] / 2 - wall, pb_bottom - wall, cup_z0])
        cube([in[0] + 2 * wall, plate_top - (pb_bottom - wall), wall]);
    // cup: floor, sides and front up to cup_h; front cut-out shows the display/ports
    translate([sx - in[0] / 2 - wall, pb_bottom - wall, cup_z0])
        difference() {
            cube([in[0] + 2 * wall, cup_h + wall, in[1] + 2 * wall]);
            translate([wall, wall, wall]) cube([in[0], cup_h + 0.01, in[1]]);
            translate([wall + 12, wall + 10, in[1] + wall - 0.01]) cube([in[0] - 24, cup_h, wall + 0.02]);
        }
}

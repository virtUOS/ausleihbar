// Back part: plate on the wall, web down to the clip-on bracket, battery
// retention, board supports and the two hood screws (from the wall side, so
// they are unreachable while the case is mounted).

module back() {
    w = body_w();
    h = v("outer_h");
    y0 = usb_gap;
    top = usb_gap + h;
    bat = v("battery");
    union() {
        difference() {
            union() {
                // plate between the hood's top wall and the bottom
                translate([-w / 2, y0, 0]) cube([w, h - wall, back_t]);
                // web down to the bracket, flush with the tongue
                translate([-sign_w / 2 - bracket_end_extra, 0, 0])
                    cube([sign_w + 2 * bracket_end_extra, y0 + 1, web_t]);
                // hook tab that drops into the groove of the hood floor
                translate([-30, y0 + 1, back_t - 0.01]) cube([60, floor_t - 0.5 + 1, 2.2]);
            }
            // hood screws: counterbored from the wall side
            for (s = [-1, 1])
                translate([s * (w / 2 - hood_screw_inset), top - wall - 4, -0.01]) {
                    cylinder(d = hood_screw_d, h = back_t + 0.02);
                    cylinder(d = hood_screw_head_d, h = hood_screw_head_h);
                }
        }
        bracket(sign_w);
        // battery corner ribs
        bx = v("battery_x");
        by = v("battery_pos") == "behind"
            ? y0 + floor_t + (h - wall - floor_t) / 2
            : y0 + floor_t + bat[1] / 2 + clr;
        for (sx = [-1, 1], sy = [-1, 1])
            translate([bx + sx * (bat[0] / 2 + clr) + (sx < 0 ? -1.5 : 0),
                       by + sy * (bat[1] / 2 + clr) + (sy < 0 ? -1.5 : 0), back_t - 0.01])
                cube([1.5, 1.5, 6]);
        // board supports (only where the board stands off the plate)
        if (board_z0() > back_t + 0.5)
            for (x = [board_x0() + 6, board_x0() + v("board")[0] - 8])
                translate([x, y0 + floor_t + 8, back_t - 0.01])
                    cube([2, v("board")[1] - 16, board_z0() - back_t + 0.01]);
    }
}

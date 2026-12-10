// Back part: plate on the wall, web down to the clip-on bracket, battery
// retention, board supports and the two hood screws (from the wall side, so
// they are unreachable while the case is mounted).

// [x, y] of the end-cap screws (two per cap)
function endcap_screw_pos() = [
    for (sx = [-1, 1], y = [usb_gap + 8, usb_gap + v("outer_h") - 8])
        [sx * (body_w() / 2 + endcap_w / 2), y]
];

module back() {
    w = body_w();
    h = v("outer_h");
    y0 = usb_gap;
    top = usb_gap + h;
    bat = v("battery");
    union() {
        difference() {
            union() {
                // plate under the hood and both end caps
                translate([-v("outer_w") / 2, y0, 0]) cube([v("outer_w"), h - wall, back_t]);
                // web down to the bracket, flush with the tongue
                translate([-sign_w / 2 - bracket_end_extra, 0, 0])
                    cube([sign_w + 2 * bracket_end_extra, y0 + 0.01, web_t]);
                // hook tab that drops into the groove of the hood floor
                translate([v("tab")[0] - v("tab")[1] / 2, y0 + 1, back_t - 0.01]) cube([v("tab")[1], floor_t - 0.5 + 1, 2.2]);
            }
            // hood screws: counterbored from the wall side
            for (s = [-1, 1])
                translate([s * (w / 2 - hood_screw_inset), top - wall - 4, -0.01]) {
                    cylinder(d = hood_screw_d, h = back_t + 0.02);
                    cylinder(d = hood_screw_head_d, h = hood_screw_head_h);
                }
            // end-cap screws, same type
            for (p = endcap_screw_pos())
                translate([p[0], p[1], -0.01]) {
                    cylinder(d = hood_screw_d, h = back_t + 0.02);
                    cylinder(d = hood_screw_head_d, h = hood_screw_head_h);
                }
        }
        bracket(sign_w);
        // battery corner ribs
        bx = v("battery_x");
        by = v("battery_pos") == "behind"
            ? y0 + floor_t + (h - wall - floor_t) / 2
            : y0 + floor_t + bat[1] / 2 + clr;  // 2.1: battery stands on the floor
        // L-shaped ribs at the battery corners, touching both faces (+ clr).
        // A battery beside the board stands on the floor next to the left cap:
        // floor and cap hold it there, so only the corners towards the board.
        left = v("battery_pos") == "left";
        for (sx = [-1, 1], sy = [-1, 1]) if (!left || sx > 0) {
            cx = bx + sx * (bat[0] / 2 + clr);   // outside of the X face
            cy = by + sy * (bat[1] / 2 + clr);   // outside of the Y face
            // rib along the X face (stops movement in X)
            translate([sx > 0 ? cx : cx - 1.5, sy > 0 ? cy - 6 : cy, back_t - 0.01]) cube([1.5, 6, 6]);
            // rib along the Y face (stops movement in Y), not for a battery on the floor
            if (!(left && sy < 0))
                translate([sx > 0 ? cx - 6 : cx - 1.5, sy > 0 ? cy : cy - 1.5, back_t - 0.01]) cube([7.5, 1.5, 6]);  // overlaps the X rib at the corner
        }
        // board supports (only where the board stands off the plate)
        if (board_z0() > back_t + 0.5)
            for (x = [board_x0() + 6, board_x0() + v("board")[0] - 8])
                translate([x, y0 + floor_t + 8, back_t - 0.01])
                    cube([2, v("board")[1] - 16, board_z0() - back_t + 0.01]);
    }
}

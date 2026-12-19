// Back part: plate on the wall that closes the hood, web down to the clip-on
// bracket, battery ribs, and the board fixing:
//  5.79: pillars under the board's standoffs, M2.5 screws from the wall side;
//  2.1:  pads pressing the board's two connectors against the hood frame,
//        self-tapping M3 screws from the wall side into the hood.
// All screw heads sit on the wall side: unreachable while the case hangs.

// [x, y] of the board standoffs in case coordinates
function hole_pos() = [for (h = v("holes")) [board_x0() + h[0], board_y0() + h[1]]];

// [x, y] of BOOT/RESET in case coordinates
function button_pos() = [for (b = v("buttons")) [board_x0() + b[0], board_y0() + b[1]]];

module back() {
    w = v("outer_w");
    h = v("outer_h");
    y0 = usb_gap;
    bat = v("battery");
    bp = battery_pos();
    union() {
        difference() {
            union() {
                // plate under the whole hood
                translate([-w / 2, y0, 0]) cube([w, h, back_t]);
                // web down to the bracket, flush with the tongue
                translate([-sign_w / 2 - bracket_end_extra - stop_play, 0, 0])
                    cube([sign_w + 2 * (bracket_end_extra + stop_play), y0 + 0.01, web_t]);
                // hook tab that drops into the groove of the hood floor
                translate([v("tab")[0] - v("tab")[1] / 2, y0 + 1, back_t - 0.01]) cube([v("tab")[1], floor_t - 1, 2.2]);  // flush with the floor top
                // pillars under the standoffs: the board sits `frame_gap`
                // behind the front frame; trimmed to stay clr off the hood's
                // inner walls
                intersection() {
                    for (p = hole_pos())
                        translate([p[0], p[1], back_t - 0.01])
                            cylinder(d = pillar_d, h = board_z0() - frame_gap - back_t + 0.01);
                    translate([-w / 2 + side_t + clr, y0 + floor_t + clr, 0])
                        cube([w - 2 * side_t - 2 * clr, h - floor_t - wall - 2 * clr, board_z0()]);
                }
                // guide tubes for a pin to BOOT/RESET (5.79)
                for (p = button_pos())
                    translate([p[0], p[1], back_t - 0.01])
                        cylinder(d = button_hole_d + 3, h = board_z0() - button_tube_gap - back_t + 0.01);
                // lock block: fills the place the locking bar was slid in from
                if (v("bar"))
                    translate([bar_lock_x0(), bar_y0() + 15, back_t - 0.01])
                        cube([bar_slide - 2 * clr, bar_len() - 30, bar_z0() + bar[1] - back_t + 0.01]);
            }
            // board screws: deep counterbore from the wall side up to
            // pillar_floor behind the standoff, so short screws reach
            // (corner screws: slots in X, so the hole spacing may be a little off;
            // the bores are cut flat next to the hood walls, so the tubes stay closed)
            for (p = hole_pos()) {
                bx = p[0] - board_x0();
                s = bx < 10 ? hole_slot[0] : bx > v("board")[0] - 10 ? hole_slot[1] : 0;
                intersection() {
                    translate([p[0], p[1], -0.01]) {
                        hull() for (dx = [-s, s]) translate([dx, 0, 0]) cylinder(d = board_screw_d, h = board_z0() + 0.02);
                        hull() for (dx = [-s, s]) translate([dx, 0, 0]) cylinder(d = board_screw_head_d + 0.4, h = board_z0() - frame_gap - pillar_floor + 0.01);
                    }
                    translate([-w / 2 + side_t + clr + bore_wall, y0 + floor_t + clr + bore_wall, -1])
                        cube([w - 2 * (side_t + clr + bore_wall), h - floor_t - wall - 2 * (clr + bore_wall), board_z0() + 2]);
                }
            }
            // pin holes to BOOT/RESET, from the wall side through the tubes
            for (p = button_pos())
                translate([p[0], p[1], -0.01]) cylinder(d = button_hole_d, h = board_z0());
            // hood screws (2.1), counterbored from the wall side
            for (p = hood_boss_pos())
                translate([p[0], p[1], -0.01]) {
                    cylinder(d = hood_screw_d, h = back_t + 0.02);
                    cylinder(d = hood_screw_head_d, h = hood_screw_head_h);
                    // room for the flare under the head
                    translate([0, 0, hood_screw_head_h - 0.01]) cylinder(d1 = hood_screw_d + 1, d2 = hood_screw_d, h = 0.5);
                }
        }
        bracket(sign_w);
        // battery ribs at its ends and upper corners
        for (sx = [-1, 1]) {
            cx = sx > 0 ? bp[0] + bat[0] + clr : bp[0] - clr;   // outside of the X face
            cy = bp[1] + bat[1] + clr;                           // above the battery
            // rib along the X face (stops movement in X)
            translate([sx > 0 ? cx : cx - 1.5, bp[1] + 4, back_t - 0.01]) cube([1.5, bat[1] - 4, 6]);
            // rib above the battery (stops movement up), overlaps the X rib;
            // thinner where the hood's top wall is close (2.1)
            rib_t = min(1.5, y0 + h - wall - clr - cy);
            translate([sx > 0 ? cx - 6 : cx - 1.5, cy, back_t - 0.01]) cube([7.5, rib_t, 6]);
        }
        // battery clamp (5.79): the lower long side goes under the rails'
        // noses, the upper one is pressed in past the snap arms; both hold
        // it against the plate and squeeze it in Y
        if (v("bat_clamp")) {
            ztop = bp[2] + bat[2] + clr;                         // over the battery's front face
            rail_y0 = usb_gap + floor_t + clr;                   // clear of the hood floor
            for (r = bat_rails) {
                translate([bp[0] + r[0], rail_y0, back_t - 0.01])
                    cube([r[1] - r[0], bp[1] - rail_y0, ztop + 1.2 - back_t + 0.01]);
                translate([bp[0] + r[0], bp[1], ztop]) cube([r[1] - r[0], 1, 1.2]);
            }
            ya = bp[1] + bat[1] - bat_squeeze;                   // inner face of the arms
            for (f = bat_arms)
                translate([bp[0] + f * bat[0] - bat_arm[0] / 2, ya, 0]) rotate([90, 0, 90])
                    linear_extrude(bat_arm[0])
                        // [Y, Z]: arm, 1 mm nose over the battery, 45° lead-in on top
                        polygon([[0, back_t - 0.01], [bat_arm[1], back_t - 0.01], [bat_arm[1], ztop + 2.1],
                                 [0.6, ztop + 2.1], [-1, ztop + 0.5], [-1, ztop], [0, ztop]]);
        }
        // pads pressing the board's connectors into the frame (2.1)
        for (p = v("pads"))
            translate([board_x0() + p[0] - p[2] / 2, board_y0() + p[1] - p[3] / 2, back_t - 0.01])
                cube([p[2], p[3], board_front() - p[4] + press - back_t + 0.01]);
    }
}

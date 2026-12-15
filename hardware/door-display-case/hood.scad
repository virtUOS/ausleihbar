// Hood: one piece with the front frame (display window), top wall, floor and
// both side walls, open towards the wall. Printed face down without support.
// The right wall carries flexure keys for MENU/EXIT (and the 5.79 thumb-dial slot).
// Held by the board screws (5.79) or by two self-tapping M3 screws from the wall
// side (2.1), plus the back part's hook tab in a groove of the floor.

// [x, y] of the hood screws (only for boards without standoffs)
function hood_boss_pos() = len(v("holes")) > 0 ? [] : [
    for (i = [0, 1]) [(i == 0 ? -1 : 1) * (v("outer_w") / 2 - hood_screw_inset[i]), usb_gap + v("outer_h") - hood_screw_top]
];

module hood() {
    w = v("outer_w");
    h = v("outer_h");
    d = v("depth");
    y0 = usb_gap;
    top = y0 + h;
    b = v("board");
    win = v("window");
    bx = board_x0();
    by = board_y0();
    bf = board_front();
    bat = v("battery");
    bp = battery_pos();
    kz = bf + v("key_z");
    xr = w / 2;                       // outside of the right wall
    difference() {
        union() {
            // shell: frame, top, floor, side walls
            difference() {
                translate([-w / 2, y0, back_t]) cube([w, h, d - back_t]);
                translate([-w / 2 + side_t, y0 + floor_t, back_t - 0.01])
                    cube([w - 2 * side_t, h - floor_t - wall, bf - back_t + 0.01]);
            }
            // boss for the cradle's T-slot
            bz = max(web_t, d - v("slot_len") - 2);
            translate([v("slot_x") - slot_boss[0] / 2, y0 - slot_boss[1], bz])
                cube([slot_boss[0], slot_boss[1] + 0.01, d - bz]);
            // BAT plug bay below the floor (5.79): plug and cable stay inside
            if (v("bat_bay"))
                translate([bx + v("bat_x") - bay[0] / 2 - wall, y0 - bay[1], web_t])
                    cube([bay[0] + 2 * wall, bay[1] + 0.01, d - web_t]);
            // screw bosses under the top wall (2.1), with a 45° wedge towards
            // the front so they print without support (hood printed face down)
            for (p = hood_boss_pos())
                hull() {
                    translate([p[0], p[1], back_t]) cylinder(d = boss_d, h = 8);
                    translate([p[0] - boss_d / 2, top - wall - 0.01, back_t]) cube([boss_d, 0.01, min(8 + boss_d, bf - back_t + 0.5)]);
                }
            // boards without screws (2.1): stops above and left of the board
            if (len(v("holes")) == 0) {
                btop = by + b[1] + clr;
                for (x = [bx + 37, bx + 55])   // clear of the top connector and the green FPC tab
                    translate([x - 1, btop, board_z0() + 1]) cube([2, top - wall - btop + 0.01, bf - board_z0() - 1 + 0.01]);
                translate([bx - clr - 1.5, y0 + floor_t - 0.01, board_z0() + cable_groove[0] + 2])
                    cube([1.5, b[1] + clr + 0.01, bf - board_z0() - cable_groove[0] - 2 + 0.01]);
            }
            // ledges for the locking bar (5.79), on the floor and under the top
            // wall; the bar slides in front of them, a stop ends the slide
            if (v("bar"))
                for (yl = [y0 + floor_t - 0.01, top - wall - ledge[0]]) {
                    translate([bar_x0(), yl, ledge_z0()])
                        cube([bar[0] + clr + 1.5, ledge[0] + 0.01, ledge[1]]);
                    translate([bar_x0() + bar[0] + clr, yl, bar_zb()])
                        cube([1.5, ledge[0] + 0.01, bar_z0() + bar[1] - bar_zb()]);
                }
            // stops in front of a battery that does not sit behind the board
            if (bp[0] + bat[0] < bx)
                for (x = [bp[0] + bat[0] * 0.25, bp[0] + bat[0] * 0.75])
                    translate([x - 0.75, bp[1] + 4, bp[2] + bat[2] + clr])
                        cube([1.5, bat[1] - 8, bf - bp[2] - bat[2] - clr + 0.01]);
        }
        // (key nubs are added after the cuts, see below)
        // display window, centred on the board
        translate([bx + b[0] / 2 - win[0] / 2 + v("window_d")[0],
                   by + b[1] / 2 - win[1] / 2 + v("window_d")[1], bf - 0.01])
            cube([win[0], win[1], front_t + 0.02]);
        // MENU / EXIT: a tongue in the side wall, cut free by a U-slot. Only
        // its hinge is thinned to a 1 mm flexure; the rest stays full wall
        // and carries the button. 5.79: hinged towards the wall (the dial
        // sits between the keys); 2.1: hinged upwards (no dial).
        for (k = [v("keys")[0], v("keys")[2]]) {
            W = key_tongue[0];
            if (v("key_axis") == "z") {
                t0 = max(kz - key_tongue[1], back_t + 1.5);   // hinge
                t1 = kz + 3;                                  // free end
                ty = by + k - W / 2;
                translate([xr - side_t - 0.01, ty, t0 - 0.01]) cube([key_pocket + 0.01, W, key_hinge + 0.01]);
                difference() {
                    translate([xr - side_t - 0.01, ty - 0.6, t0]) cube([side_t + 0.02, W + 1.2, t1 + 0.6 - t0]);
                    translate([xr - side_t - 0.1, ty, t0 - 0.1]) cube([side_t + 0.2, W, t1 - t0 + 0.1]);
                }
            } else {
                tz = min(kz, bf - 1.2 - W / 2) - W / 2;       // clear of the front frame
                yh = min(by + k + key_tongue[1], top - wall); // hinge (top), below the top wall
                yf = by + k - 3;                              // free end
                translate([xr - side_t - 0.01, yh - key_hinge, tz]) cube([key_pocket + 0.01, key_hinge + 0.01, W]);
                difference() {
                    translate([xr - side_t - 0.01, yf - 0.6, tz - 0.6]) cube([side_t + 0.02, yh - yf + 0.6, W + 1.2]);
                    translate([xr - side_t - 0.1, yf, tz]) cube([side_t + 0.2, yh - yf + 0.1, W]);
                }
            }
            // recess for the plunger tip, which stands 0.7 mm into the wall;
            // its floor stays 0.2 mm in front of the tip
            translate([xr - side_t - 0.01, by + k - 2.25, kz - 2.25])
                cube([key_protrude - clr + 0.2 + 0.01, 4.5, 4.5]);
        }
        // thumb dial: slot through the right wall, chamfered outside
        if (v("dial"))
            translate([xr - side_t - 0.01, by + v("keys")[1], kz])
                hull() {
                    cube([0.01, dial_window[1], dial_window[0]], center = true);
                    translate([side_t + 0.02, 0, 0]) cube([0.01, dial_window[1] + 3, dial_window[0] + 3], center = true);
                }
        // dovetail slot, open towards the front
        translate([v("slot_x"), y0 - slot_boss[1], d - v("slot_len")])
            linear_extrude(v("slot_len") + 0.01) slot_profile();
        // peep hole for the charge LED (top wall or floor)
        led = v("led");
        // (square: a round hole crossing the 2.1 cable groove upsets CGAL)
        translate([bx + led[0] - led_hole_d / 2, led[1] == "top" ? top - wall - 0.01 : y0 - 0.01, bf - 4 - led_hole_d / 2])
            cube([led_hole_d, floor_t + 0.5, led_hole_d]);
        // pilot holes in the bosses, 0.8 mm deeper than the screw tip
        for (p = hood_boss_pos())
            translate([p[0], p[1], back_t - 0.01]) cylinder(d = hood_screw_pilot, h = hood_screw_len - (back_t - hood_screw_head_h) + 0.8);
        // groove for the back part's hook tab
        translate([v("tab")[0] - v("tab")[1] / 2 - clr, y0 + 0.8, back_t - 0.01])
            cube([v("tab")[1] + 2 * clr, floor_t - 0.8 + 0.01, 2.2 + clr + 0.01]);
        // USB-C opening below the board's socket
        usb_z0 = max(board_z0() - usb_open_extra, back_t);
        translate([bx + v("usb_x") - usb_open_w / 2, y0 - 0.01, usb_z0])
            cube([usb_open_w, floor_t + 0.02, bf - usb_z0]);   // stops at the frame
        bat_x = bx + v("bat_x");
        if (v("bat_bay"))
            // 5.79: bay below the BAT connector, open towards the battery
            translate([bat_x - bay[0] / 2, y0 - bay[1] + wall, back_t - 0.01])
                cube([bay[0], bay[1] - wall + floor_t + 0.02, bf - back_t + 0.01]);
        else
            // 2.1: groove from the battery (left) under the board edge to the connector
            translate([v("battery_x"), y0 + floor_t - cable_groove[1], board_z0() + 1])
                cube([bat_x - v("battery_x") + cable_groove[0], cable_groove[1] + 0.5, cable_groove[0]]);   // into the cavity
    }
    // key buttons: chamfered, standing proud of the wall over the plunger
    for (k = [v("keys")[0], v("keys")[2]]) {
        translate([xr - 0.01, by + k, kz])
            hull() {
                cube([0.01, key_button[0], key_button[1]], center = true);
                translate([key_button[2], 0, 0]) cube([0.01, key_button[0] - 1.2, key_button[1] - 1.2], center = true);
            }
    }
}

// Cradle slot cross-section (X, Y from the boss underside), the cradle's tab
// uses it shrunk by slot_clear. Neck, 45° flare to the head, 0.5 mm flat top.
module slot_profile() {
    n = slot_neck[0] / 2; h = slot_head / 2; f = slot_neck[1] + (h - n);
    polygon([[-n, -1], [n, -1], [n, slot_neck[1]], [h, f], [h, f + 0.5],
             [-h, f + 0.5], [-h, f], [-n, slot_neck[1]]]);
}

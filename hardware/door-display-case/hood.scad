// Hood: front with the display window, top wall and floor. Held by two M3
// screws from the wall side (inserts in bosses under the top wall) and by the
// back part's hook tab in a groove of the floor.

function hood_boss_pos() = [
    for (s = [-1, 1]) [s * (body_w() / 2 - hood_screw_inset), usb_gap + v("outer_h") - wall - 4]
];

module hood() {
    w = body_w();
    h = v("outer_h");
    d = v("depth");
    y0 = usb_gap;
    top = y0 + h;
    b = v("board");
    win = v("window");
    bx = board_x0();
    difference() {
        union() {
            translate([-w / 2, top - wall, 0]) cube([w, wall, d]);             // top wall
            translate([-w / 2, y0, web_t]) cube([w, floor_t, d - web_t]);      // floor
            translate([-w / 2, y0, d - front_t]) cube([w, h, front_t]);        // front
            // boss for the cradle's T-slot
            bz = max(web_t, d - slot_len - 3);   // stays in front of the web
            translate([v("slot_x") - slot_boss[0] / 2, y0 - slot_boss[1], bz])
                cube([slot_boss[0], slot_boss[1] + 0.01, d - bz]);
            for (p = hood_boss_pos())
                translate([p[0], p[1], back_t]) {
                    cylinder(d = boss_d, h = 8);
                    translate([-boss_d / 2, 0, 0]) cube([boss_d, top - wall - p[1] + 0.01, 8]);
                }
        }
        // display window, centred on the board
        translate([bx + b[0] / 2 - win[0] / 2 + window_dx,
                   y0 + floor_t + clr + b[1] / 2 - win[1] / 2 + window_dy, d - front_t - 0.01])
            cube([win[0], win[1], front_t + 0.02]);
        // T-slot, open towards the front
        translate([v("slot_x") - slot_neck[0] / 2, y0 - slot_boss[1] - 0.01, d - slot_len])
            cube([slot_neck[0], slot_neck[1] + 0.02, slot_len + 0.01]);
        translate([v("slot_x") - slot_head[0] / 2, y0 - slot_boss[1] + slot_neck[1], d - slot_len])
            cube([slot_head[0], slot_head[1], slot_len + 0.01]);
        // inserts in the bosses
        for (p = hood_boss_pos())
            translate([p[0], p[1], back_t - 0.01]) cylinder(d = insert_d, h = insert_depth);
        // groove for the back part's hook tab
        translate([v("tab")[0] - v("tab")[1] / 2 - clr, y0 + 0.8, back_t - clr])
            cube([v("tab")[1] + 2 * clr, floor_t, 2.2 + 2 * clr]);
        // USB-C opening below the board's socket
        translate([bx + v("usb_x") - usb_open_w / 2, y0 - 0.01, board_z0()])
            cube([usb_open_w, floor_t + 0.02, b[2]]);
        // battery-cable groove in the floor
        bat_x = bx + v("bat_x");
        if (v("battery_pos") == "behind")
            // 5.79: from the connector straight back to the battery
            translate([bat_x - cable_groove[0] / 2, y0 + floor_t - cable_groove[1], web_t - 0.01])
                cube([cable_groove[0], cable_groove[1] + 0.01, d - front_t - web_t]);
        else
            // 2.1: from the battery (left) under the board edge to the connector
            translate([v("battery_x"), y0 + floor_t - cable_groove[1], board_z0() + 1])
                cube([bat_x - v("battery_x") + cable_groove[0], cable_groove[1] + 0.01, cable_groove[0]]);
    }
}

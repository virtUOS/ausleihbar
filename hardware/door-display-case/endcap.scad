// Silver end caps = the case's side walls. Each is held by two M3 screws from
// the wall side. The right cap carries flexure plungers for MENU and EXIT and
// an opening for the thumb dial.

module endcap(side = "left") {
    w = body_w();
    h = v("outer_h");
    d = v("depth");
    y0 = usb_gap;
    sx = side == "left" ? -1 : 1;
    x0 = side == "left" ? -w / 2 - endcap_w : w / 2;
    keys = v("keys");
    kz = v("depth") - front_t + v("key_z");
    ky = y0 + floor_t + clr;   // board bottom edge
    difference() {
        translate([x0, y0, back_t]) cube([endcap_w, h, d - back_t]);
        // inserts from the wall side
        for (p = endcap_screw_pos()) if (sign(p[0]) == sx)
            translate([p[0], p[1], back_t - 0.01]) cylinder(d = insert_d, h = insert_depth);
        if (side == "right") {
            inner = w / 2;
            // MENU and EXIT: pocket from inside leaves a thin skin, U-slot frees a tongue
            for (k = [keys[0], keys[2]]) {
                translate([inner - 0.01, ky + k - 6, kz - 4])
                    cube([endcap_w - skin_t + 0.01, 12, 8]);
                translate([inner + endcap_w - skin_t - 0.01, ky + k - 5, kz - 3.5])
                    difference() {
                        cube([skin_t + 0.02, 10, 7]);
                        translate([-0.01, 0.6, 0.6]) cube([skin_t + 0.04, 9.4 + 0.01, 5.8]);
                    }
            }
            // thumb dial
            translate([inner - 0.01, ky + keys[1] - dial_window[1] / 2, kz - dial_window[0] / 2])
                cube([endcap_w + 0.02, dial_window[1], dial_window[0]]);
        }
    }
    // nubs on the key tongues, reaching to the key
    if (side == "right")
        for (k = [keys[0], keys[2]])
            translate([w / 2 + 0.6, ky + k - 2, kz - 1.5])  // 4 mm tall: tolerates ±1 mm
                cube([endcap_w - skin_t - 0.6 + 0.01, 4, 3]);
}

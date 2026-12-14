// Clip-on bracket: hidden tongue behind the sign's back plate, bridge over the
// top edge, front lip with a horizontal M3 grub screw at each selected end
// pressing on the aluminium rail. Bridge underside at Y = 0, back at Z = 0.

// len: sign span covered (sign_w for the full bracket)
// ends: [left, right] — whether that end carries a screw and the extra length
module bracket(len, ends = [true, true]) {
    x0 = -len / 2 - (ends[0] ? bracket_end_extra + stop_play : 0);
    x1 = len / 2 + (ends[1] ? bracket_end_extra + stop_play : 0);
    lip_z0 = sign_wall_gap + sign_t + lip_clear;
    depth = lip_z0 + lip_t;
    difference() {
        union() {
            // tongue, flush with the wall
            translate([x0, -tongue_len, 0]) cube([x1 - x0, tongue_len, tongue_t]);
            // bridge + front lip only at the clamping ends, so the middle stays
            // free for a straight USB-C plug hanging down in front of the sign
            for (i = [0, 1]) if (ends[i]) {
                cx0 = i == 0 ? x0 : max(x0, len / 2 - clip_len);
                cx1 = i == 0 ? min(x1, -len / 2 + clip_len) : x1;
                translate([cx0, 0, 0]) cube([cx1 - cx0, bridge_t, depth]);
                translate([cx0, -lip_h, lip_z0]) cube([cx1 - cx0, lip_h, lip_t]);
                // side stop over the sign's edge: fixes the bracket's X position,
                // so the grub screw lands on the rail and not on the acrylic
                sx0 = i == 0 ? x0 : len / 2 + stop_play;   // stop_play off the sign's edge
                translate([sx0, -stop_h, 0]) cube([bracket_end_extra, stop_h, depth]);
            }
        }
        // recess over the rail tops (rails stand rail_step above the plate)
        for (i = [0, 1]) if (ends[i]) {
            // (stops at the sign edge, so the side stop stays closed)
            rx = i == 0 ? -len / 2 : len / 2 - rail_w;
            translate([rx, -0.01, sign_wall_gap - 0.01])
                cube([rail_w, rail_step, sign_t + lip_clear + 0.02]);
        }
        // grub screws: insert from the rail side, clearance hole to the front
        for (i = [0, 1]) if (ends[i]) {
            sx = (i == 0 ? -1 : 1) * (len / 2 - rail_w / 2);
            translate([sx, -lip_h / 2, lip_z0 - 0.01]) {
                cylinder(d = insert_d, h = insert_depth + 0.01);
                cylinder(d = screw_clear_d, h = lip_t + 0.02);
            }
        }
    }
}

// Door-display case — all dimensions in mm.
// Coordinates: X = width (seen from the front, left -> right),
//              Y = height (up), Z = distance from the wall (wall = 0).
// The sign's top edge (plate/acrylic) is Y = 0, the sign is centred on X = 0.
// Values marked "measure" are estimates: print `bracket_test` and tune them.

// --- Existing door sign (standardised) ------------------------------------
sign_w = 150;           // width incl. aluminium rails
sign_t = 6;             // total thickness (plate + acrylic + rails)
sign_wall_gap = 4;      // aluminium back plate stands this far off the wall
sign_gap_depth = 15;    // the gap behind the plate reaches this far in from every edge
rail_w = 6;             // measure: width of one side rail seen from the front
rail_step = 1;          // measure: rail top stands this far above the plate top

// --- Layout ---------------------------------------------------------------
usb_gap = 20;           // free space between case bottom and sign top (USB-C plug)
wall = 2;               // general wall thickness

// --- Clip-on bracket --------------------------------------------------------
tongue_len = 12;        // how far the hidden tongue reaches down behind the plate
tongue_t = 3.7;         // tongue thickness (must stay < sign_wall_gap); test print: 3.4 + 0.5 lip gap = ~1 mm play
bridge_t = 3;           // bridge over the sign's top edge
lip_h = 12;             // front lip reaches as far down as the tongue (both stand on the bed)
lip_t = 8;              // front lip thickness (holds the heat-set insert)
lip_clear = 0.2;        // gap between lip and rail front face (tightened after the test print)
bracket_end_extra = 2;  // bracket extends this far beyond the sign at each end
stop_h = 12;            // side stop reaches this far down the sign edge (shorten if the acrylic lock screw is in the way)
insert_d = 4.0;         // hole for an M3 heat-set insert
insert_depth = 6;       // insert length (5.7) + a little
screw_clear_d = 3.4;    // M3 grub screw passes through the rest of the lip
clip_len = 30;          // length of each clamping end (bridge + lip)
test_len = 30;          // length of the bracket test piece (sign part)

// --- Case -------------------------------------------------------------------
endcap_w = 7;           // silver end caps = the case's side walls (hold key plungers + inserts)
back_t = 3;             // back plate (lies on the wall)
web_t = 3.4;            // web from case to bracket, flush with the tongue
front_t = 2;            // hood front (display side)
floor_t = 3;            // hood bottom wall (USB-C opening, cable groove)
clr = 0.3;              // clearance per side around boards and batteries
hood_screw_d = 3.4;     // M3 screws from the back into inserts in the hood
hood_screw_head_d = 6.2;
hood_screw_head_h = 2;
hood_screw_inset = 8;   // screw distance from the body's left/right end

// Variant data. board = [w, h, t] (t incl. connectors / acrylic sandwich),
// battery = [w, h, t]; *_x = position measured from the board's left edge
// seen from the front (measure on the real board); battery_x = battery centre.
V579 = [
    ["outer_w", 183], ["outer_h", 68], ["depth", 25],
    ["board", [168, 57, 9]], ["battery", [95, 33, 10]],
    ["battery_pos", "behind"], ["battery_x", -22],
    ["usb_x", 47.5], ["bat_x", 32],      // measured: socket left edge 43 mm from the board edge; JST from photo
    ["window", [140, 48.7]],             // active area 139 x 47.7 + margin
    ["keys", [41.5, 29.6, 16.4]],        // MENU, dial, EXIT plunger centres: Y from board bottom (measured: plungers 28 mm outer edge to outer edge)
    ["key_z", -4.5],                     // key centre Z relative to the board front (measure)
    ["tab", [0, 60]],                    // hook tab of the back part: X centre, width
    ["slot_x", 45],                      // cradle T-slot under the case (right of USB-C)
    ["led", [55, "top"]],                // measure: charge LED X from board left; wall with the peep hole
];
V21 = [
    ["outer_w", 150], ["outer_h", 49], ["depth", 20],
    ["board", [63, 31, 15]], ["battery", [55, 35, 10]],
    ["battery_pos", "left"], ["battery_x", -40],
    ["usb_x", 30.5], ["bat_x", 21],      // measured: socket left edge 26 mm from the board edge; JST from photo
    ["window", [57.5, 28.7]],            // measure: active area of the 2.13" panel
    ["keys", [26.9, 16.2, 4.3]],         // measured: plungers 25 mm outer to outer, EXIT ~4 mm from the bottom; photo
    ["key_z", -4],
    ["tab", [-3, 14]],
    ["slot_x", -45],
    ["led", [3, "bottom"]],                   // only free strip between battery and board
];
function vtable() = variant == "2.1" ? V21 : V579;
function v(key) = vtable()[search([key], vtable())[0]][1];
function body_w() = v("outer_w") - 2 * endcap_w;
// board's left edge (X) inside the body: 5.79 spans the body, 2.1 sits at the right end
function board_x0() = body_w() / 2 - v("board")[0] - clr;
// board's back face (Z): directly behind the hood front
function board_z0() = v("depth") - front_t - v("board")[2];

window_dx = 0;          // shift the display window (measure)
window_dy = 0;
usb_open_w = 14;        // opening in the floor for the USB-C plug
cable_groove = [5, 1.5];// width, depth of the battery-cable groove in the floor
boss_d = 6;             // insert bosses
led_hole_d = 3;         // peep hole for the charge LED
skin_t = 1.2;           // key flexure skin in the right end cap
dial_window = [6, 14];  // opening for the thumb dial: Z, Y

// --- Charging cradle (power bank VRURC 20000 mAh) -----------------------------
pb = [69.5, 107, 25];   // power bank standing upright: width, height, thickness
pb_clear = 0.6;
cup_h = 50;             // the cup holds the lower part of the power bank
slot_len = 15;          // T-slot under the case, open at the front
slot_neck = [6, 2.5];   // width, height
slot_head = [14, 2.5];
slot_boss = [24, 6];    // width, height of the boss below the floor

$fn = 48;

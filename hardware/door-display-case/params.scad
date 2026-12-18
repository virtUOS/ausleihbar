// Door-display case — all dimensions in mm.
// Coordinates: X = width (seen from the front, left -> right),
//              Y = height (up), Z = distance from the wall (wall = 0).
// The sign's top edge (plate/acrylic) is Y = 0, the sign is centred on X = 0.
// Both variants fit after test prints (2026-12-18). Values still marked
// "measure" are estimates no print has checked yet.

// --- Existing door sign (standardised) ------------------------------------
sign_w = 150;           // width incl. aluminium rails
sign_t = 6;             // total thickness (plate + acrylic + rails)
sign_wall_gap = 4;      // aluminium back plate stands this far off the wall
sign_gap_depth = 15;    // the gap behind the plate reaches this far in from every edge
rail_w = 6;             // print-tested: width of one side rail seen from the front
rail_step = 1;          // print-tested: rail top stands this far above the plate top

// --- Layout ---------------------------------------------------------------
usb_gap = 20;           // free space between case bottom and sign top (USB-C plug)
wall = 2;               // general wall thickness

// --- Clip-on bracket --------------------------------------------------------
tongue_len = 12;        // how far the hidden tongue reaches down behind the plate
tongue_t = 3.7;         // tongue thickness (must stay < sign_wall_gap); test print: 3.4 + 0.5 lip gap = ~1 mm play
bridge_t = 3;           // bridge over the sign's top edge
lip_h = 12;             // front lip reaches as far down as the tongue (both stand on the bed)
lip_t = 8;              // front lip thickness (holds the heat-set insert)
lip_clear = 0.7;        // gap between lip and rail front face: 7.0 mm slot (tree supports under the lip leave residue; sanded to 7 on the 2nd print)
bracket_end_extra = 2;  // bracket extends this far beyond the sign at each end
stop_play = 1;          // side stops stand this far off the sign's edges (2nd print: too tight)
stop_h = 12;            // side stop reaches this far down the sign edge (shorten if the acrylic lock screw is in the way)
insert_d = 4.0;         // hole for an M3 heat-set insert
insert_depth = 6;       // insert length (5.7) + a little
screw_clear_d = 3.4;    // M3 grub screw passes through the rest of the lip
clip_len = 25;          // length of each clamping end (bridge + lip); keeps the USB-C plug free
test_len = 30;          // length of the bracket test piece (sign part)

// --- Case -------------------------------------------------------------------
// One-piece hood (front frame, top, floor, both side walls), open towards the
// wall. The board lies against the front frame; the back part closes the hood.
// 5.79": five M2.5 screws from the wall side through pillars hold the board.
//        A printed locking bar behind the board, slid under two ledges of the
//        hood, keeps the hood from being pulled off forwards.
// 2.1":  two self-tapping M3 x 8 screws from the wall side into the hood; pads on the
//        back part press the board against the front frame.
side_t = 2;             // side walls of the hood
back_t = 3;             // back plate (lies on the wall)
web_t = 3.4;            // web from case to bracket, flush with the tongue
front_t = 2;            // hood front (display side): frame the display rests against
floor_t = 3;            // hood bottom wall (USB-C opening, cable groove)
clr = 0.3;              // clearance per side around boards and batteries
press = 0.3;            // 2.1: how far the pads push the board into the frame
frame_gap = 0.2;        // 5.79: the screwed board stays this far behind the frame (no load on the glass)
hood_screw_d = 3.4;     // 2.1: self-tapping M3 x 8 screws (flat head, pointed) from the back into the hood
hood_screw_len = 8;     // length below the head
hood_screw_pilot = 2.5; // pilot hole the screw cuts its thread into (measure: core ~2.1)
hood_screw_head_d = 6.8;   // counterbore for the 6 mm head (measure)
hood_screw_head_h = 1.6;   // its depth; the head is about 1 mm high (measure)
hood_screw_inset = [5, 8]; // screw distance from the hood's left end (beside the battery) / right end (clear of the keys)
hood_screw_top = 4.3;   // screw distance from the hood's top edge (the head's counterbore stays closed)
board_screw_d = 2.9;    // 5.79: M2.5 screws into the board's standoffs (measure: M2.5?)
hole_slot = [0.4, 0.25]; // 5.79: the four corner screws have slots, this much play to each side in X: left pair / right pair (key side); the middle one is round
bore_wall = 0.8;        // the screw bores are cut flat to keep this much pillar towards the hood walls (closed tubes)
board_screw_head_d = 5.4;
board_screw_head_h = 1.8;
pillar_d = 9;           // pillars under the board's standoffs (trimmed to clear the hood walls)
pillar_floor = 1.5;     // the screw head sits this far behind the standoff: short screws do
bar = [6, 3];           // locking bar: X width, Z thickness in front of the ledges
bar_back = 2.5;         // bar part behind the ledges: the forked ends slide onto them
ledge = [2, 2.7];       // hood ledges holding the bar: Y overlap, Z thickness
bar_fit = 0.12;         // play per side of the ledge in the bar's forked ends (0.3 was loose)
bar_slide = 5;          // the bar goes in this far left of its place, then slides right

// Variant data. board = [w, h, t]: t = display front to the board's rear
// bearing face (5.79: standoff ends; 2.1: tallest connector). battery = [w, h, t];
// *_x / holes / pads = positions from the board's left edge (seen from the
// front) and bottom edge; battery_x = battery centre in case coordinates.
V579 = [
    ["outer_w", 172.6], ["outer_h", 62.6], ["depth", 25],
    ["board", [168, 57, 6.5]],           // measured: display front to the standoff end faces
    ["battery", [98, 33, 10]], ["battery_x", -22],   // on the floor, behind the board, below the pin header
    ["usb_x", 47.5], ["bat_x", 32],      // measured: socket left edge 43 mm from the board edge; JST from photo
    ["bat_bay", true],                   // BAT plug points down: bay below the floor hides plug and cable
    ["window", [140, 48.7]], ["window_d", [2.7, 0]],   // active area 139 x 47.7 + margin; it sits right of the board centre (from a photo of the print)
    ["keys", [41.5, 29.6, 16.4]],        // MENU, dial, EXIT plunger centres: Y from board bottom (measured: plungers 28 mm outer edge to outer edge)
    ["key_z", -4.5],                     // key centre Z relative to the board front (print-tested)
    ["holes", [[3.6, 4.3], [3.6, 53.7], [164, 4.3], [164, 53.7], [134.6, 29]]],  // standoffs: the corner ones sit ~4 mm from the board ends (feet in the photo; their tips lean outwards there, hence the earlier 2.6)
    ["pads", []],
    ["bar", true], ["bar_x", 40],        // locking bar centre (X): between battery and middle standoff
    ["bat_clamp", true], ["bat_lift", 2],  // battery clamped by the back part alone: rails below, snap arms above
    ["dial", true], ["key_axis", "z"],   // thumb-dial slot; key tongues hinged towards the wall
    ["tab", [0, 60]],                    // hook tab of the back part: X centre, width
    ["slot_x", 0],                       // cradle slot under the case, centred
    ["slot_len", 20],
    ["led", [55, "top"]],                // charge LED X from board left; wall with the peep hole
    ["buttons", [[43, 52], [29.4, 52]]], // BOOT, RESET on the board's back (from the photo): reached with a pin through the back part
];
V21 = [
    ["outer_w", 150], ["outer_h", 42], ["depth", 16.5],   // height: board 31 + screw boss above it; depth: 11.5 board + 2 front + 3 back
    ["board", [63, 31, 11.5]],           // measured (caliper): display front to the top white connector
    ["battery", [55, 35, 10]], ["battery_x", -37.2],  // on the floor, right of the left screw boss
    ["usb_x", 30.5], ["bat_x", 21],      // measured: socket left edge 26 mm from the board edge; JST from photo
    ["bat_bay", false],
    ["window", [51, 25]], ["window_d", [1, 0]],      // active area of the 2.13" panel (print-tested)
    ["keys", [26.9, 16.2, 4.3]],         // measured: plungers 25 mm outer to outer, EXIT ~4 mm from the bottom; photo
    ["key_z", -4],
    ["holes", []],
    ["pads", [[27.9, 29, 10, 4, 11.5], [47.3, 4.2, 10, 4, 11.5]]],  // x, y centre, w, h, depth from the display front: the two white connectors (top measured, bottom print-tested)
    ["bar", false], ["bar_x", 0],        // held by screws into the hood instead
    ["bat_clamp", false], ["bat_lift", 0],
    ["dial", false], ["key_axis", "y"],  // no dial needed: no slot, longer key tongues hinged upwards
    ["tab", [-3, 14]],
    ["slot_x", 0],
    ["slot_len", 12],                    // limited by the 16.5 mm depth
    ["led", [3, "bottom"]],
    ["buttons", []],
];
function vtable() = variant == "2.1" ? V21 : V579;
function v(key) = vtable()[search([key], vtable())[0]][1];
// board's left edge (X): against the right side wall
function board_x0() = v("outer_w") / 2 - side_t - clr - v("board")[0];
// board's bottom edge (Y) and front face (Z, against the frame)
function board_y0() = usb_gap + floor_t + clr;
function board_front() = v("depth") - front_t;
function board_z0() = board_front() - v("board")[2];
// battery's lower-left corner: stands on the floor
function battery_pos() = [v("battery_x") - v("battery")[0] / 2, usb_gap + floor_t + clr + v("bat_lift"), back_t];

usb_open_w = 14;        // opening in the floor for the USB-C plug
usb_open_extra = 3;     // the opening reaches this far behind the board (thick plugs)
cable_groove = [5, 1.5];// width, depth of the battery-cable groove in the floor
bay = [12, 10];         // 5.79: width, depth below the floor of the BAT plug bay
jst_plug = [8, 4.5, 9]; // BAT plug + cable bend below the connector: w, t, length (for clash checks)
boss_d = 6;             // screw bosses
led_hole_d = 3;         // peep hole for the charge LED
// 5.79 battery clamp on the back part: rails under the battery's lower long
// side (X ranges from the battery's left end, clear of USB-C and BAT plug),
// snap arms over its upper long side (X centres as fractions of its length)
bat_rails = [[1, 9], [49, 61], [76, 88]];
bat_arms = [0.25, 0.75];
bat_arm = [10, 1.6];    // snap arm: X width, Y thickness
bat_squeeze = 0.2;      // arms stand this far inside the battery's nominal height
button_hole_d = 4.5;    // 5.79: pin holes for BOOT/RESET through the back part (case off the sign)
button_tube_gap = 2;    // the guide tube ends this far behind the standoff end faces
key_protrude = 1.0;     // measured: switch plunger tip beyond the board edge
key_gap = -0.1;         // recess floor to plunger tip: slightly negative = light contact, takes up the play (was 0.2: keys did not reach the switch)
key_pocket = 1.0;       // pocket at the tongue's hinge (leaves a 1 mm flexure)
key_tongue = [7, 12];   // key tongue: width, length from the switch to the hinge (2.1 upper key: shorter, up to the top wall)
key_hinge = 4;          // only the hinge is thinned to key_pocket; the rest stays full wall
key_button = [6, 5, 1.5];  // button on the tongue outside: Y, Z, height (chamfered)
dial_window = [7.5, 18];  // opening for the thumb dial: Z, Y (chamfered outside)

// --- Charging cradle (power bank VRURC 20000 mAh) -----------------------------
pb = [69.5, 107, 25];   // power bank standing upright: width, height, thickness
pb_clear = 2;           // per side: the power bank drops in loosely (0.6 was too tight)
pb_lip = [1.5, 4];      // lip on the cup's front top edges: inward, height (top chamfered as a funnel)
cup_h = 50;             // the cup holds the lower part of the power bank
// cradle slot under the case, open at the front: a dovetail (neck, then 45°
// flanks out to the head width) so the tab prints upright without support
slot_neck = [8, 2];     // width, height
slot_head = 14;         // width after the 45° flare
slot_clear = 0.4;       // tab smaller than the slot all round
plate_t = 4;            // cradle plate under the tab
cup_back_t = 4;         // back wall of the cup (carries the hanging load)
gusset_w = 6;           // width of the 45° gusset's lower edge at the cup
slot_boss = [24, 6];    // width, height of the boss below the floor

$fn = 48;

// --- Locking bar (5.79) -------------------------------------------------------
function bar_y0() = usb_gap + floor_t + clr;                    // above the floor
function bar_len() = v("outer_h") - floor_t - wall - 2 * clr;   // floor to top wall
function bar_z0() = board_z0() - frame_gap - clr - bar[1];      // just behind the board
function ledge_z0() = bar_z0() - clr - ledge[1];                 // hood ledges
function bar_zb() = ledge_z0() - clr - bar_back;                 // back of the bar
function bar_x0(slid = true) = v("bar_x") - bar[0] / 2 - (slid ? 0 : bar_slide);
function bar_lock_x0() = bar_x0(false) + clr;                   // lock block beside the bar

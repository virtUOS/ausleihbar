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
rail_proud = 1.5;       // measure: rail stands this far in front of the acrylic
rail_step = 1;          // measure: rail top stands this far above the plate top

// --- Layout ---------------------------------------------------------------
usb_gap = 20;           // free space between case bottom and sign top (USB-C plug)
wall = 2;               // general wall thickness

// --- Clip-on bracket --------------------------------------------------------
tongue_len = 12;        // how far the hidden tongue reaches down behind the plate
tongue_t = 3.4;         // tongue thickness (must stay < sign_wall_gap)
bridge_t = 3;           // bridge over the sign's top edge
lip_h = 10;             // front lip reaches this far down over the sign front
lip_t = 8;              // front lip thickness (holds the heat-set insert)
lip_clear = 0.5;        // gap between lip and rail front face
bracket_end_extra = 2;  // bracket extends this far beyond the sign at each end
insert_d = 4.0;         // hole for an M3 heat-set insert
insert_depth = 5.5;     // insert length + a little
screw_clear_d = 3.4;    // M3 grub screw passes through the rest of the lip
test_len = 30;          // length of the bracket test piece (sign part)

$fn = 48;

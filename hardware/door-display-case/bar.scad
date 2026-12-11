// Locking bar (5.79): sits behind the board, between the hood's ledges and the
// board. Pulling the hood forwards pushes the ledges against the bar and the
// bar against the screwed board. It goes in `bar_slide` left of its place,
// is slid right under the ledges, and the back part's lock block then fills
// the gap so it cannot slide back. Modelled in its mounted place.

module lock_bar(slid = true) {
    translate([bar_x0(slid), bar_y0(), bar_z0()]) cube([bar[0], bar_len(), bar[1]]);
}

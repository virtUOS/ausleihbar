// Locking bar (5.79): sits behind the board, between the hood's ledges and the
// board. Pulling the hood forwards pushes the ledges against the bar and the
// bar against the screwed board. It goes in `bar_slide` left of its place,
// is slid right under the ledges, and the back part's lock block then fills
// the gap so it cannot slide back. Modelled in its mounted place.

// The ends are forked: the ledge runs in the slot between the front part
// (between ledge and board) and the back part, so the bar stays put while
// the case is assembled.
module lock_bar(slid = true) {
    sy = ledge[0] - clr + clr;          // slot depth from each end (ledge minus the bar's gap to the wall, plus play)
    translate([bar_x0(slid), bar_y0(), 0])
        difference() {
            translate([0, 0, bar_zb()]) cube([bar[0], bar_len(), bar_z0() + bar[1] - bar_zb()]);
            for (y = [-0.01, bar_len() - sy])
                translate([-0.01, y, ledge_z0() - bar_fit]) cube([bar[0] + 0.02, sy + 0.01, ledge[1] + 2 * bar_fit]);
        }
}

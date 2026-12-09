// Door-display case — entry point. Pick the variant and the part to export.
// Render a part: openscad -o out.stl -D 'variant="5.79"' -D 'part="body"' case.scad

variant = "5.79"; // [5.79, 2.1]
part = "bracket_test"; // [bracket_test]

include <params.scad>
include <bracket.scad>

if (part == "bracket_test") {
    // one end of the bracket: fits over the right end of the sign
    bracket(test_len, [false, true]);
}

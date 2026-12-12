# The checks, their thresholds and sources

Every threshold is `assumed` (a design default, not measured on this printer) until a print confirms it.
The checks read the STL itself; units are millimetres.

| Check | Passes when | Source |
|---|---|---|
| `watertight` | no edge is used by only one face (boundary edges 0) | assumed: standard closed-mesh rule |
| `manifold` | no edge is shared by more than two faces | assumed: standard closed-mesh rule |
| `dimensions` | each side is within the larger of 0.2 mm and 1 % of `--target-mm` | assumed: design default |
| `plate_contact` | faces on the plate cover at least 30 % of the footprint's bounding area | assumed: design default |
| `plate_contact` with `--plate 'brim'` | some face touches the plate; the area, share and a note are reported | assumed: brim width and hold are learned by a test print |
| `overhangs` | faces tilted past 45 degrees from vertical, off the plate, are at most 10 % of the area | assumed: design default |
| `magnet_recess` | the pocket is empty, a ring of solid surrounds it (margin 1.2 mm) and solid covers it (1.0 mm) | assumed: design default |
| `min_wall` | the analyze report's `min_wall_mm` is at least `--min-wall` (default 0.8 mm) | assumed: design default |
| `fragile_features` | the report has no fragile parts and at most 5 % thin share | assumed: design default |
| `collisions` | never checked automatically | not checked automatically |
| `fit` | never checked automatically | not checked automatically |

## Reading the verdicts

- A vertex pair that is nearly, but not exactly, equal counts as an open edge, so `watertight` fails
  rather than passing. Say so; the fix is a repair, not a retry.
- `dimensions` is `not_checked` unless the owner or the design brief gave a size.
- `magnet_recess` is `not_checked` unless the owner gave the recess size. With no position it probes the
  footprint centroid.
- `min_wall` and `fragile_features` need a report from `blender analyze` on this exact file. A report for
  another file, or an older version of this one, is ignored.
- The overall `verdict` is `fail` when any check fails. `not_checked` never fails it, so a `pass` still
  needs the "Not checked automatically" list beside it.

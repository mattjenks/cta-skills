# Commands the refine skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes, and every path is workspace-relative. None of these writes the database; each `blender` op writes
new files under the workspace and prints them under `outputs`. `fab.py blender <op> --help` lists every
option.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --printer 'Vulcan' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

## Image prep for a lithophane

Run this before any mesh step. `--ratio`, `--flip` and `--contrast` are all required and have no defaults:
take them from the owner, a stored lesson or a test, and say which. `--ratio` is two numbers up to 100
joined by ':'; `--contrast` is 0.5 to 3.0. `--flip` is `none`, `vertical` or `horizontal`. Repeat `--input` for one to four images, each a workspace-relative path, copied in through `fabrication:capture`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender image-prep --design '<id>' --input 'reference-images/<id>/<image>.png' --ratio '<W:H>' --flip '<none|vertical|horizontal>' --contrast '<value>'
```

Report the output size and the values used; the answer prints them. Hand the output to `fabrication:capture` as a
`reference` asset with the ratio, flip and contrast in its `prompt` field.

## The steps

`--input` is the file the previous step printed. The first step takes the mesh `fabrication:capture`
registered (`.glb`, `.gltf`, `.obj` or `.stl`). A downloaded .blend is never captured or opened;
ask for a glTF, OBJ or STL export instead.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender repair --design '<id>' --input 'generated-meshes/<id>/<id>-mesh-1.glb'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender size --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend' --size-mm '80' --axis 'longest'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender base --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender base --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --rotate '0,180,0' --cut-mm '0.8'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender recess --design '<id>' --input 'blender-projects/<id>/<id>-base-1.blend' --diameter '25.1' --depth '1.2'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender preview --design '<id>' --input 'blender-projects/<id>/<id>-recess-1.blend'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender export --design '<id>' --input 'blender-projects/<id>/<id>-recess-1.blend'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender export --design '<id>' --input 'blender-projects/<id>/<id>-recess-1.blend' --format '3mf'
```

A painted design exports with `--format '3mf'` and prints `metrics.slots`; run `fabrication:color` first.

`--axis` is `x`, `y`, `z` or `longest`. `--x` and `--y` go together and default to the footprint centroid;
`--margin` and `--cover` tune `recess`. Omit `--diameter` and `--depth` to use the defaults in
`references/defaults.md`.

## Fragile details

`references/details.md` says when to run these and how to judge. `--input` is the sized model, or a piece.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender detail-find --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender detail-find --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --rotate '0,180,0' --tip-mm '1.2' --relief-mm '0.5' --face-tip-mm '0.8' --face-relief-mm '1.2' --thick-mm '3'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender detail-fix --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --plan 'validation-reports/<id>/<id>-detail-find-1.json' --stdin-json <<'FAB_EOF'
{"fixes":[{"spot":1,"fix":"flatten","face":false},{"spot":2,"fix":"thicken"}],"keep":[{"at":[12,0,40],"radius":3}]}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender base --design '<id>' --input 'blender-projects/<id>/<id>-detail-fix-1.blend' --solid 'exports/<id>/<id>-detail-solid-1.stl'
```

| Option | Range in mm, degrees for `--rotate` |
|---|---|
| `--tip-mm` | 0.4 to 2 |
| `--relief-mm` | 0.2 to 2 |
| `--face-tip-mm` | 0.4 to the tip size |
| `--face-relief-mm` | the relief to 3 |
| `--thick-mm` | 1 to 5 |
| `--rotate` | `x,y,z`, each -360 to 360 |

`--plan` is the report that `detail-find` printed under `outputs.report`. It holds the sizes and the turn.

| Key | Value |
|---|---|
| `fixes` | One or more of `{"spot", "fix", "face"}`. Each spot once. `face` is false when left out |
| `fix` | `flatten`, `fill`, `thicken`, `solid`, `leave` or `remove` |
| `owner_asked` | `true`, required in a `remove` entry, only when the owner asked |
| `keep` | Optional. Up to 20 balls `{"at":[x,y,z],"radius":r}`; radius 0.5 to 50 |

`--solid` takes an STL under `exports/<id>/`. Skip it when no spot was `solid`.

## Cut a part off

Look for a stored gap first:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --printer 'P2S' --material 'PLA' --text 'gap'
```

`--input` is the sized model, or its painted `.blend`. Every cut command takes the same uncut `--input`.
`--views` is the report that `feature-views` printed.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender feature-views --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut-preview --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --views 'validation-reports/<id>/<id>-feature-views-1.json' --stdin-json <<'FAB_EOF'
{"faces":[{"view":"front","line":[[900,450],[900,950]]}],"pick":{"view":"front","at":[1000,700]},"moves":true,"range":[0,90],"pivot":{"point":[22,0,38],"axis":[0,1,0]}}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --plan 'validation-reports/<id>/<id>-cut-preview-1.json'
```

`--plan` is the report that `cut-preview` printed under `outputs.report`. `cut` takes no stdin.

`cut-preview` runs the check, all but the outline. A failed verdict still exits 0 and writes the pictures,
which mark the spots and the swing touch. A preview never clears a mark. Its spots cannot be accepted.

### The preview request

Write the JSON on one line. It holds numbers, booleans and view names only.

| Key | Value |
|---|---|
| `faces` | 1 to 3. Each is `{"view":..,"line":[[x,y],[x,y]]}`, or `{"point":[x,y,z],"normal":[x,y,z]}` in mm |
| `pick` | A spot on the part that comes off: `{"view":..,"at":[x,y]}` or `{"point":[x,y,z]}` |
| `moves` | `true` or `false`, required |
| `gap_mm` | Moving: 0.1 to 2.0, default 0.4. Fixed: 0 to 0.5, default 0 |
| `range` | Required for a moving joint: `[lower,upper]` degrees, with 0 inside and two different ends |
| `pivot` | `{"point":[x,y,z],"axis":[x,y,z]}`. A moving joint needs it or a hole |
| `holes` | Up to 8 of `{"face":1,"diameter":[part,body],"depth":[part,body]}`, with `"at":[x,y,z]` optional |
| `margin`, `cover` | Wall kept beside and behind a hole, 0.4 to 10 mm; defaults 1.2 and 1.0 |

Picture pixels count from the top left of the full 1500 by 1500 picture. A depth of 0 puts no hole in that
piece. With a hole and no `pivot`, the part turns about the first hole's line.

To find a point in mm, read that view's camera in the views report:
`target + right * (x - 750) * scale / 1500 - up * (y - 750) * scale / 1500`. Use a straight view (front, back,
left, right or top). It sets two directions. Set the third from a second view. With `axis` equal to a view's `look`, a positive angle turns clockwise in that picture.

### Check pieces

With `--plan`, for pieces that `cut` failed and the owner trimmed. It takes no stdin unless spots are accepted.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut-check --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --piece 'blender-projects/<id>/<id>-revision-part-1.blend' --piece 'blender-projects/<id>/<id>-revision-body-1.blend' --plan 'validation-reports/<id>/<id>-cut-preview-1.json'
```

Without `--plan`, for pieces cut by hand. Stdin gives `gap_mm`, and both `pivot` and `range` to test a swing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut-check --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --piece 'blender-projects/<id>/<id>-revision-part-1.blend' --piece 'blender-projects/<id>/<id>-revision-body-1.blend' --stdin-json <<'FAB_EOF'
{"gap_mm":0.4,"pivot":{"point":[22,0,38],"axis":[0,1,0]},"range":[0,90]}
FAB_EOF
```

Accept spots only by the numbers the owner gave. `--previous` is the report of the run whose pictures the
owner saw, for the same model and pieces. A picture label `#2` is the number `2`. With `--previous`, stdin then
holds only `accept`.

For pieces cut by hand, `--previous` is a `cut-check` report made without a plan. The command takes the joint
from that report: the gap, the pivot and the range.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut-check --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --piece 'blender-projects/<id>/<id>-revision-part-1.blend' --piece 'blender-projects/<id>/<id>-revision-body-1.blend' --previous 'validation-reports/<id>/<id>-cut-check-1.json' --stdin-json <<'FAB_EOF'
{"accept":[2]}
FAB_EOF
```

For pieces from `blender cut`, give the same `--plan` too. `--previous` is then a `cut` or `cut-check` report.
The command refuses such a report without `--plan`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender cut-check --design '<id>' --input 'blender-projects/<id>/<id>-size-1.blend' --piece 'blender-projects/<id>/<id>-revision-part-1.blend' --piece 'blender-projects/<id>/<id>-revision-body-1.blend' --plan 'validation-reports/<id>/<id>-cut-preview-1.json' --previous 'validation-reports/<id>/<id>-cut-check-2.json' --stdin-json <<'FAB_EOF'
{"accept":[2]}
FAB_EOF
```

Only a surface spot can be accepted. Each outline area must also lie within 2 mm of an accepted spot, so a
large flare cannot be accepted. A swing, an overlap or a bad piece cannot be accepted either.

`--piece` takes a `.blend` under `blender-projects/<id>/` or an `.stl`. Pieces keep the uncut model's
coordinates, so a moved piece is refused.

## Re-check the recess

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender analyze --design '<id>' --input 'blender-projects/<id>/<id>-recess-1.blend' --diameter '25.1' --depth '1.2' --min-wall '0.8'
```

Pass the same `--diameter`, `--depth`, `--x`, `--y`, `--margin` and `--cover` the recess used (`metrics.recess`
from the `recess` result gives x and y). It also writes a JSON report under `validation-reports/<id>/`.

## Validate the export

Analyze the exported STL first: `validate` reads that report for `min_wall` and `fragile_features`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender analyze --design '<id>' --input 'exports/<id>/<id>-export-1.stl' --diameter '25.1' --depth '1.2' --min-wall '0.8'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl' --target-mm '80,60,25'
```

A part that prints on a brim passes `--plate 'brim'`:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl' --plate 'brim'
```

## File names for a revision

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'blend' --stem 'revision' --ext 'blend'
```

For cut pieces, use `--stem 'revision-part'` and `--stem 'revision-body'`.

## Reading the answer

Every `blender` run prints `op`, `design_id`, `ok`, `outputs` (kind or view to workspace-relative path) and
`metrics`. Read these keys:

| Op | Keys |
|---|---|
| image-prep | `outputs` path, the output size, and the ratio, flip and contrast used |
| repair | `metrics.manifold`, `metrics.boundary_edges`, `metrics.non_manifold_edges`, `metrics.loose_parts`, `metrics.metrics_before`, `metrics.size_mm` |
| size, base | `metrics.size_mm`, `metrics.manifold`; base also `metrics.contact_mm2` |
| recess | `metrics.recess` with `x`, `y`, `diameter`, `depth` |
| analyze | `metrics.min_wall_mm`, `metrics.thin_share`, `metrics.fragile_parts`, `metrics.recess` with `verdict`, `empty`, `ring_solid`, `cover_solid` |
| feature-views | `outputs.report`, and one picture for each view |
| cut-preview | `outputs.front`, `back`, `left`, `right`, `top`, `report`; `metrics.plan`, `check`, `part_size_mm`, `body_size_mm`, `holes` |
| cut | the five pictures, `outputs.part`, `body`, `report`; `metrics.check`, `metrics.paint.moved_mm2` (paint that took a new color), `holes` |
| cut-check | the five pictures and `report`; `metrics.check`, `metrics.cleared`, and `outputs.piece-1`, `piece-2` for each piece that a `--plan` pass cleared |
| preview | `outputs.front`, `outputs.back`, `outputs.right`, `outputs.underside` |
| export | `outputs.stl` |
| detail-find | `outputs.front`, `back`, `left`, `right`, `top`, `closeup-1` to `closeup-6`, `report`; `metrics.spots`, `closeups`, `broad`, `skipped`, `piece` |
| detail-fix | the same pictures, `outputs.blend`, `solid`, `report`; `metrics.check`, `fixed`, `weak`, `solid`, `specks` |

`metrics.check` of a preview, a cut or a check:

| Key | Meaning |
|---|---|
| `verdict` | `pass` or `fail` |
| `surface.spots` | `id`, `kind` (`added` or `missing`), `at`, `size_mm`, `worst_mm`; `surface.spots_total` counts all |
| `outline.<view>.areas` | `kind`, `mm2`, `at_px`: what differs in that view; not in a preview |
| `pieces` | per piece: closed, bodies, crumbs, `verdict` |
| `overlap` | where two pieces share space, or null |
| `swing` | `touch_deg` (lower side, upper side) and `at`, or null when not tested |

In the cut and check pictures, red is added surface, blue is missing surface and orange marks a touch. In a
preview, the gold piece comes off, the red line is the cut and labels mark the spots and a touch.

`validate` prints `verdict`, `checks` and `not_checked`. `workspace` prints JSON with `path` and
`relative_path`. Exit 2 is a refused value (a recess on a part too thin, a path outside the workspace); exit 1
is a tool failure (no Blender, too old, timeout). `design show` lists `missing_views` for the final-photos
reminder.

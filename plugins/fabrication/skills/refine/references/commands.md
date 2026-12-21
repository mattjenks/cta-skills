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
joined by ':'; `--contrast` is 0.5 to 3.0. `--flip` is `none`, `vertical` or `horizontal`. Repeat `--input` for one to four images, each a workspace-relative path.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender image-prep --design '<id>' --input 'reference-images/<id>/<image>.png' --ratio '<W:H>' --flip '<none|vertical|horizontal>' --contrast '<value>'
```

The answer prints the output size and the values used. Hand the output to `fabrication:capture` as a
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
| preview | `outputs.front`, `outputs.back`, `outputs.right`, `outputs.underside` |
| export | `outputs.stl` |

`validate` prints `verdict`, `checks` and `not_checked`. `workspace` prints JSON with `path` and
`relative_path`. Exit 2 is a refused value (a recess on a part too thin, a path outside the workspace); exit 1
is a tool failure (no Blender, too old, timeout). `design show` lists `missing_views` for the final-photos
reminder.

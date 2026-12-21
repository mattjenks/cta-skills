# Commands the color skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes, and every path is workspace-relative. `fab.py blender <op> --help` lists the options. Each op writes
new files under the workspace and prints them under `outputs`. None writes the database.

## Read the design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

The brief's `colors` line is the color list. Slot n is the nth color. A color name is 1 to 32 letters, digits,
spaces, `.`, `_` or `-`; give one to 16 colors.

## Segment

`--input` is the `.blend` a refine step printed (repair, size or base), under `blender-projects/<id>/`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender segment --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend' --colors '<number of colors in the design list>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender segment --design '<id>' --input 'blender-projects/<id>/<id>-segment-1.blend' --region '7'
```

`--signal` is `auto`, `body`, `color` or `shape`; `color` needs `--colors` (a whole number, 1 to 16). `--angle`
(1 to 45, default 7), `--merge-share` (0 to 0.05) and `--bump-mm` (0.1 to 10) tune it, each `assumed`.
It prints `outputs.blend` and `outputs.report` (the segment report, with every region id) and
`metrics.regions`. `--region N` re-splits that one region and writes a new `.blend` and a new report.

## Region preview

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender region-preview --design '<id>' --input 'blender-projects/<id>/<id>-segment-1.blend'
```

It prints PNGs under `outputs`: the views and up to eight close-ups of small regions. Each region has its
number drawn on it.

## Paint

Free text goes on stdin only, through `--stdin-json` and a quoted heredoc. Every key is text. `colors` is the
list in slot order, `labels` and `proposed` are `id=color` pairs, one for every region id of the report.
`proposed` is what the labeller answered; `labels` is what the owner approved. `label_model` is the model
from `references/models.md`. `border_passes` is optional, 0 to 3, default 2.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender paint --design '<id>' --input 'blender-projects/<id>/<id>-segment-1.blend' --stdin-json <<'FAB_EOF'
{"colors": "red,white,green", "labels": "1=red,2=white,3=green", "proposed": "1=red,2=red,3=green", "label_model": "<model from models.md>", "border_passes": "2"}
FAB_EOF
```

It exits 2 and writes nothing when an id is missing, unknown or labelled twice, or a color is off the list.
It prints `outputs.blend`, `outputs.report` (the paint report) and `metrics.corrected`, the count of labels
the owner changed from `proposed`.

## Next: refine

`fabrication:refine` takes the painted `.blend` through Recess and previews, then runs
`blender export --format '3mf'` and reads `metrics.slots`.

## Known gap: slicing

A painted 3MF needs a distinct filament colour for each filament in Bambu Studio. When two loaded filaments
share a colour, the slicer ignores the paint or crashes. The `slice` skill does not set this yet; tell the
owner to check it in Bambu Studio before slicing.

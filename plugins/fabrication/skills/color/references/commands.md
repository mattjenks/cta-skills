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

## Feature views

`--input` is the unpainted `.blend`. It renders six straight views: `front`, `back`, `left`, `right`, `top`
and `underside`. It also renders four high views that look down from each corner: `high-front-left`,
`high-front-right`, `high-back-left` and `high-back-right`. It prints the PNGs and `outputs.report`, the views
report that records each camera.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender feature-views --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend'
```

Close-ups take the newest views report and 1 to 12 boxes on stdin, each on a wide view. A box is
`[x0, y0, x1, y1]` in pixels of the 1500 frame. The new close-ups are numbered on from the last one. The new
report holds the old cameras too, so use it from now on. A report holds 24 close-ups; when it is full,
correct with the views you have.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender feature-views --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend' --views 'validation-reports/<id>/<id>-feature-views-1.json' --stdin-json <<'FAB_EOF'
{"closeups": [{"view": "front", "box": [610, 620, 720, 700]}]}
FAB_EOF
```

A painted render takes the painted `.blend` as `--input`, with the paint report of that file. It renders every
camera of the views report as `painted-<view>`. It takes no `--views` and writes no report.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender feature-views --design '<id>' --input 'blender-projects/<id>/<id>-paint-features-1.blend' --painted --paint-report 'validation-reports/<id>/<id>-paint-features-1.json'
```

`--mark-unsure` tints unsure faces magenta. Show this render to the owner only; the Check step gets the plain
painted render.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender feature-views --design '<id>' --input 'blender-projects/<id>/<id>-paint-features-1.blend' --painted --paint-report 'validation-reports/<id>/<id>-paint-features-1.json' --mark-unsure
```

## Paint features

Stdin holds the whole answer: `colors` (a list, in slot order), `base`, `label_model` and `features`. It may
hold `corrected` and `self_fixed`, both lists of feature names. `features` is what the Outline step returned.
The JSON stays on one line: a line break in it could end the heredoc and run the rest as a command.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender paint-features --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend' --views 'validation-reports/<id>/<id>-feature-views-2.json' --stdin-json <<'FAB_EOF'
{"colors": ["green", "white", "yellow"], "base": "body", "label_model": "sonnet", "features": [{"name": "body", "color": "green", "on": null, "outlines": []}, {"name": "cuff", "color": "white", "on": "body", "outlines": [{"view": "front", "points": [[500, 400], [1000, 400], [1000, 520], [500, 520]]}]}, {"name": "belt", "color": "yellow", "on": "body", "outlines": [{"view": "front", "points": [[500, 900], [1000, 900], [1000, 980], [500, 980]]}]}]}
FAB_EOF
```

It prints `outputs.blend`, `outputs.report` (the paint report) and `metrics.unseen_share`. The report's
`features` holds each feature's `color`, `area_mm2`, `unsure_mm2` and `pieces`.

### Change one feature

`--previous` is the newest paint report. `--input` stays the unpainted `.blend`. `--views` is the newest views
report. Stdin holds only `features`, `corrected` and `self_fixed`. A changed feature has `name`, `color`, `on`
and `outlines`. Its new outlines replace the earlier ones of the same views only. Every other view keeps its
outlines. So `"outlines": []` changes only the color or `on`. A new feature is taken as sent. To drop a
view's outlines, run a full `paint-features` without them.
That run starts a new record: see the end of "A color outside the list".
To remove one, send `{"name": "<name>", "remove": true}`, and resend any feature whose `on` named it. The base
cannot be removed. `corrected` may name a removed feature.
The report keeps the `label_model` of the first outline, even when another model redraws a feature.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender paint-features --design '<id>' --input 'blender-projects/<id>/<id>-repair-1.blend' --views 'validation-reports/<id>/<id>-feature-views-2.json' --previous 'validation-reports/<id>/<id>-paint-features-1.json' --stdin-json <<'FAB_EOF'
{"features": [{"name": "cuff", "color": "white", "on": "body", "outlines": [{"view": "front", "points": [[500, 410], [1000, 410], [1000, 520], [500, 520]]}]}, {"name": "belt", "remove": true}], "corrected": ["cuff", "belt"], "self_fixed": []}
FAB_EOF
```

A close-up for a correction goes through `feature-views --views` first.

### A color outside the list

`--previous` refuses a new color. When the owner names one, add it at the end of `colors` on the owner's word.
Then run a full `paint-features` without `--previous`. It takes the whole answer, so start from the earlier
report's `answer`. Put the new `colors` in it and change the feature's `color` inside it. Keep each feature
whole, with all its outlines. Add the name of each feature the owner just changed to `corrected`. In
`corrected` and `self_fixed`, keep only names still in `features`.
The new report starts with an empty `removed`. At hand-off, also give the `removed` and `corrected` names of
the earlier report.

## Render colors

A painted render shows colors that the Check step must map back to names. Build the key from the color list,
one line per color: "picture color = color name". Slot n is the nth color.

The last word of a name picks its picture color when it is one of these: `red`, `white` (renders light gray),
`green`, `yellow`, `black`, `blue`, `orange`, `purple`, `pink`, `brown`, `gray` or `grey` (renders medium
gray), `silver` (pale blue-gray), `gold`, `beige`, `tan`, `cyan` and `teal`. A hyphenated name such as
`sky-blue` is one other word.

Any other name takes the color of its slot:

| Slot | Picture color |
|---|---|
| 1 | coral red |
| 2 | light blue |
| 3 | light green |
| 4 | amber |
| 5 | lilac |
| 6 | pale yellow |
| 7 | light brown |
| 8 | light pink |
| 9 | bright cyan |
| 10 | olive yellow |
| 11 | dark magenta |
| 12 | teal blue |
| 13 | pale lavender |
| 14 | pale green |
| 15 | pale peach |
| 16 | periwinkle |

When two names give the same picture color, tell the owner that the check cannot tell them apart.

## Next: refine

`fabrication:refine` takes the painted `.blend` through Recess and previews, then runs
`blender export --format '3mf'` and reads `metrics.slots`. A `paint-features` `.blend` goes the same way.

## Then: pack or slice

The 3MF holds paint numbers and no colors. Keep the paint report's `colors` list with it: paint number 1 is
its first color.

- The part belongs in a multi-plate project: `fabrication:pack`, which maps the colors to filaments.
- Else: `fabrication:slice`, with `colours` set to those colors as hex, in slot order.

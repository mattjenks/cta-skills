# Commands the pack skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Argument values are in single
quotes, never double quotes. Each request is one JSON object on stdin with `--stdin-json` and a quoted
heredoc (`<<'FAB_EOF'`). Every file path is inside the workspace. An unknown key is refused.
`fab.py project <command> --help` lists every option.

## Show

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project show --input 'exports/dragon-project.3mf'
```

`show` takes no `--design`. A path with a character outside `[A-Za-z0-9._/ -]` goes on stdin:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project show --stdin-json <<'FAB_EOF'
{"input": "exports/dragon-project.3mf"}
FAB_EOF
```

### show answer

| Field | Holds |
|---|---|
| `plates` | Each plate with its `number`, `name` and object numbers. |
| `objects` | Each object with `number`, `name`, `plate` and `copies`. |
| `parts` | See the next table. |
| `filaments` | Each with `number`, `colour`, `type` and `preset`. |
| `ranges` | Height ranges in the project. |

### show part

| Field | Holds |
|---|---|
| `number` | The part number that `swap` and `add` take. |
| `object` | Its object number. |
| `name`, `role` | Role is `part`, `blocker`, `enforcer`, `modifier` or `negative`. |
| `filament`, `size_mm`, `faces` | The part's own filament, size and face count. |
| `uses` | How many parts share the mesh. Above 1, a swap is refused. |
| `split`, `other_paint` | Counts of split-face paint, and of support, seam and fuzzy skin paint. |

## Export a painted .blend first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender export --design '2026-12-08-small-dragon' --input 'blender-projects/2026-12-08-small-dragon/2026-12-08-small-dragon-paint-1.blend' --format '3mf'
```

An unpainted `.blend` takes `--format 'stl'`, because the 3mf export refuses it.
Use the path under `outputs` in the next request. The file holds paint numbers and no colors. So give the
colors from the paint report's `colors` list: paint number 1 is its first color.

## Filament proposals

Each filament is proposed once per part. Name a second paint number that should use it in `filaments`.
In `add` and `build`, a `modifier` or `negative` that does not touch the object's printable parts is a problem.

## Swap

Preview first. It writes pictures and no project.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project swap --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"input": "exports/dragon-project.3mf", "parts": [{"part": 1, "file": "exports/body-v2.3mf", "colours": {"1": "#000000", "2": "#FFFFFF"}}]}
FAB_EOF
```

With a new filament, and the new file's own position:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project swap --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"input": "exports/dragon-project.3mf", "parts": [{"part": 1, "file": "exports/body-v2.3mf", "align": "file", "previous": "exports/body-v1.stl", "filaments": {"1": 1, "2": {"preset": "Bambu PLA Basic @BBL P2S", "colour": "#0000FF"}}}], "settle": false}
FAB_EOF
```

After the owner's yes, run the same line and the same heredoc, plus `--approved` with the preview's
digest. The line then reads `project swap --design '<id>' --approved '<digest>' --stdin-json`.

| Key | Holds |
|---|---|
| `input` | The project `.3mf`. |
| `parts` | One entry per swapped part. |
| `settle` | `true` moves a lifted or sunk object onto the plate. Only on the owner's yes. |

| Part key | Holds |
|---|---|
| `part` | The part number from `show`. |
| `file` | The new version, `.3mf` or `.stl`. |
| `align` | `same_center` or `file`. Leave it out when the size is the same. |
| `previous` | The old version of this part's file. `file` needs it. |
| `colours` | Paint number to wanted color, `#RRGGBB`. |
| `filaments` | Paint number to a project filament number, or `{"preset", "colour"}` for a new one. |

A paint number that the new file does not have is refused. An unpainted file keeps the part's filament,
unless the file names a color of its own.

`colours` and `filaments` are for a `part` only. Any other role takes no paint, and `paint_lost` counts the
paint dropped from the old part and the new file.

`swap` and `add` refuse a project without full settings. `show` still reads it. The owner opens it in Bambu
Studio and saves it.

A painted number with no color is a problem, even when it is the only one. Name its color in `colours`, or
its filament in `filaments`. In `add`, `filament` also answers for it.

### swap answer

| Field | Holds |
|---|---|
| `written`, `digest` | `false` on a preview. The digest goes in `--approved`. |
| `pictures` | Preview only: each touched plate, then old and new part for each swap. |
| `output`, `check` | Written only: the new file, and the entries `unchanged` and `changed`. |
| `parts` | See the next table. |
| `recoloured` | Filaments moved a shade: `filament`, `from`, `to`. |
| `filaments_added` | Each new filament: `number`, `preset`, `colour`. |
| `filament_keys_copied` | Settings copied from another filament for the new ones. |
| `gcode_changed` | G-code settings that differ from the printer's preset, or a note that none could be compared. |
| `settle` | What the request asked. |
| `problems` | Reasons an approved run would refuse. |

### swap part

| Field | Holds |
|---|---|
| `part`, `name`, `role`, `object`, `filament`, `copies` | The swapped part. |
| `old_size_mm`, `new_size_mm` | Sizes in mm. |
| `placement` | `align` used (`same_size` when left out), and `needs_align`. |
| `colours` | Color table rows: `paint`, `faces`, `wanted`, `filament`, `choice` (`proposed` or `chosen`), `new`. |
| `paint_lost` | `old` and `new`, each with counts of `color`, `split` and support, seam and fuzzy skin paint. |
| `lift_mm`, `lifts_mm` | Height of the object's lowest point above the plate. `lifts_mm` lists copies that differ. |

## Add

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project add --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"input": "exports/dragon-project.3mf", "object": 1, "file": "exports/tip.stl", "name": "tip infill", "role": "modifier", "align": "file", "reference": {"part": 1, "file": "exports/body-v1.stl"}, "infill": "100%", "walls": 3}
FAB_EOF
```

A part centered on its object:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project add --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"input": "exports/dragon-project.3mf", "object": 2, "file": "exports/coil.stl", "name": "second coil", "role": "part", "align": "same_center", "filament": 4}
FAB_EOF
```

Approve it the same way: the same request, plus `--approved` with the digest.

| Key | Holds |
|---|---|
| `input`, `object`, `file` | The project, the object number from `show`, and the new mesh. |
| `name` | 1 to 64 characters of plain text, from the owner's words. |
| `role` | `part`, `blocker`, `enforcer`, `modifier` or `negative`. |
| `align` | Required: `same_center` or `file`. |
| `reference` | `{"part", "file"}`: a part of the same object and its old file. Only with `file`, and needed by it. |
| `filament` | A project filament, for a `part` or a `modifier`. |
| `colours`, `filaments` | As in `swap`, for a `part` only. |
| `infill`, `walls` | For a `modifier` only: `"0%"` to `"100%"`, and 0 to 20 wall loops. |

`add` has no `settle`.

### add answer

| Field | Holds |
|---|---|
| `written`, `digest`, `pictures`, `output`, `check` | As in `swap`. |
| `part` | See the next table. |
| `recoloured`, `filaments_added`, `filament_keys_copied`, `gcode_changed`, `problems` | As in `swap`. |

### add part

| Field | Holds |
|---|---|
| `part`, `name`, `role`, `object`, `filament`, `copies`, `size_mm` | The new part. |
| `placement` | `align` and `reference_part`. |
| `colours` | Color table rows, empty unless the role is `part`. |
| `paint_lost` | Counts of `color`, `split` and support, seam and fuzzy skin paint not kept. |
| `infill`, `walls` | As asked. |
| `lift_mm`, `lifts_mm` | As in `swap`. |

## Build

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" project build --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"printer": "Vulcan", "process": "0.20mm Standard @BBL P2S", "bed": "Textured PEI Plate",
 "filaments": [{"preset": "Bambu PLA Basic @BBL P2S", "colour": "#000000"},
               {"preset": "Bambu PLA Basic @BBL P2S", "colour": "#FFFFFF"}],
 "plates": [{"name": "Body", "objects": [{"name": "Body", "parts": [
   {"file": "exports/body-v2.3mf", "name": "shell", "role": "part", "colours": {"1": "#000000", "2": "#FFFFFF"}},
   {"file": "exports/tip.stl", "name": "tip infill", "role": "modifier", "infill": "100%"}]}]},
   {"name": "Spring", "objects": [{"name": "Spring", "parts": [
   {"file": "exports/coil.stl", "name": "coil", "role": "part", "filament": 2}]}]}]}
FAB_EOF
```

The preview starts no slicer. The approved run, with `--approved` and the digest, starts Bambu Studio once.

| Key | Holds |
|---|---|
| `printer` | `Vulcan` or `Daedalus`. |
| `process` | A process preset name for that printer. |
| `bed` | `Textured PEI Plate`, `Cool Plate`, `Engineering Plate`, `High Temp Plate` or `Supertack Plate`. |
| `filaments` | 1 to 16 of `{"preset", "colour"}`, in filament order. |
| `plates` | Each `{"name", "objects"}`. An object is `{"name", "parts"}` with at least one `part` role. |

| Part key | Holds |
|---|---|
| `file`, `name`, `role` | The mesh, its name and its role. |
| `filament` | A filament number, for a `part` or a `modifier`. |
| `colours` | For a `part` only: paint number to wanted color, `#RRGGBB`. |
| `filaments` | For a `part` only: paint number to filament number. It wins over `colours`. |
| `infill`, `walls` | For a `modifier` only. |

Each paint number takes the close filament of its `colours` value, else of its color in the file. A file from
`blender export` has no colors, so give the paint report's colors in `colours`. A number with no close
filament is a problem. Name a filament for it in `filaments`, or add one to the request. With `colours`,
`filament` sets only the part's own filament.

### build answer

| Field | Holds |
|---|---|
| `written`, `digest`, `pictures`, `output` | As in `swap`; one picture per plate. |
| `check` | Written only: the number of `objects` and `parts`. |
| `printer`, `process`, `bed` | As asked. |
| `slicer` | The note that approving runs Bambu Studio once. |
| `filaments` | Each with `number`, `preset` and `colour`. |
| `recoloured`, `problems` | As in `swap`. |
| `plates` | Each with `number`, `name` and `objects` (`name`, `size_mm`, `at_mm`, `parts`). |

### build part

| Field | Holds |
|---|---|
| `part`, `name`, `role`, `filament`, `size_mm` | One part. |
| `colours` | Color table rows. |
| `paint_lost` | Paint in the file that the project does not keep. |
| `infill`, `walls` | As asked. |

## Read the records

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset list --design '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '2026-12-08-small-dragon' --kind 'report' --stem 'pack'
```

`workspace` also answers `folder` and `folder_relative`. The root for `pictures` is `folder` without that ending.

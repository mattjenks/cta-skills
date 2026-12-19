# Commands the capture skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line. JSON keys
are the option names with underscores for dashes (`evidence_job`, `checked_on`, `source_ref`).
`fab.py <command> --help` lists every option.

## Find an old row

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'lesson' --printer 'Vulcan' --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'setting' --printer 'Vulcan' --material 'PLA'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --text 'glue' --include-superseded
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact show '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact legacy 'preset' '3'
```

`fact list` also takes `--nozzle`, `--filament`, `--role`, `--technique`, `--design` and `--maturity`. Each row
shows `conditions`, `maturity`, `origin` and `evidence` counts. `fact legacy` answers the fact id an old
preset or lesson id became. The old `lesson` and `preset` commands only print a rename notice and call `fact`.

## Look up a term first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" term lookup 'infill pattern'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" term lookup 'sparse_infill_pattern'
```

The answer holds `terms` (`config_key`, `label`, `tab`, `section`, `confirmed_by`). An empty list means an
unknown term: say the name could not be confirmed. Write a term only after the owner's yes:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" term add --stdin-json <<'FAB_EOF'
{"config_key": "sparse_infill_pattern", "label": "Sparse infill pattern", "tab": "Strength", "section": "Sparse infill", "confirmed_by": "matt"}
FAB_EOF
```

`confirmed_by` is `matt` or `source`. A `config_key` that is not a process key is refused.

## A lesson fact

Required: `kind` (`lesson`), `topic`, `statement`. Optional: `conditions`, `maturity` (`observation`, the
default, or `hypothesis`), `origin` (`manufacturer`, `personal_test`, `community`, `chat`), `evidence_text`,
`evidence_job`, `checked_on`, `design`, `source_ref`, `notes`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact add --stdin-json <<'FAB_EOF'
{"kind": "lesson", "topic": "first-layer", "statement": "Clean the plate with soap before PETG.", "origin": "chat", "conditions": [{"key": "printer", "value": "Vulcan"}, {"key": "material", "role": "model", "value": "PETG"}]}
FAB_EOF
```

A claim from a manual starts as a `hypothesis`:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact add --stdin-json <<'FAB_EOF'
{"kind": "lesson", "topic": "first-layer", "statement": "Clean the plate with soap before PETG.", "maturity": "hypothesis", "origin": "manufacturer", "source_ref": "manual p12"}
FAB_EOF
```

A print the owner names goes in `evidence_job`:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact add --stdin-json <<'FAB_EOF'
{"kind": "lesson", "topic": "first-layer", "statement": "Clean the plate with soap before PETG.", "origin": "personal_test", "evidence_text": "Reprint stuck after cleaning.", "evidence_job": "<job-label>"}
FAB_EOF
```

A job value (`<job-label>` above) must be an existing label in the inventory's print jobs; a design id is not a
job label. An unresolved printer, filament or job exits 2 with a hint. `--unverified` applies only to
`fact add` and `issue add`, and only if the owner agrees; the link stays unchecked. For `issue update` and
`experiment add|update`, an unresolved reference means asking the owner for a corrected value or dropping the
field. The answer holds the `fact` with its `id`, `conditions`, `maturity` and `needs_review`.

## Supersede and demote

The new fact exists first; then the old row points at it.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact supersede '7' --by '12'
```

Only the owner can lower a level. Run this only when the owner asks:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact demote '12' --to 'hypothesis' --note 'two prints failed on the new plate'
```

## An issue

Required: `title`, `symptom`. `observed` and `inferred` are separate. `status` is `open`, `testing`,
`resolved` or `unconfirmed`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" issue add --design '2026-12-08-small-dragon' --printer 'P2S' --stdin-json <<'FAB_EOF'
{"title": "Wing tips curl", "symptom": "Both wing tips lift off the plate.", "observed": "Tips lifted after layer 3; the plate was at 55 C.", "inferred": "Probably the part cooling is too strong."}
FAB_EOF
```

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" issue update '4' --status 'resolved' --resolution-lesson '12' --closed-on '2026-12-08'
```

## An experiment

Required: `variable`, and `issue` or `design`. Verdict is `pending`, `confirmed`, `refuted` or
`inconclusive`; set it only after a result is named.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" experiment add --issue '4' --stdin-json <<'FAB_EOF'
{"variable": "part cooling fan", "before": "100 percent", "after": "60 percent", "expected": "Tips stay down."}
FAB_EOF
```

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" experiment update '2' --verdict 'confirmed' --job '<job-label>' --stdin-json <<'FAB_EOF'
{"observed": "No curl at 60 percent."}
FAB_EOF
```

## A setting fact

Required: `kind` (`setting`), `config_key`, `value`. Optional: `name`, `tab`, `section`, `unit`, `when_set`
(`before_slice`, `preview`, `send`), `relative_to`, `relation`, `conditions`, `maturity`, `origin`,
`checked_on`, `source_ref`, `notes`.

`config_key` is a Bambu Studio config key, never a screen label. A key that is not a process key, or whose
term is unknown, is stored with `needs_review`, and the answer says `"term": "unconfirmed"`. Show a
`before_slice` fact and wait for a yes before this command: it changes every later slice.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact add --stdin-json <<'FAB_EOF'
{"kind": "setting", "name": "PETG smooth plate", "tab": "Cooling", "config_key": "fan_max_speed", "value": "60", "unit": "percent", "when_set": "before_slice", "conditions": [{"key": "printer", "value": "Vulcan"}, {"key": "nozzle_mm", "value": "0.4"}, {"key": "material", "role": "model", "value": "PETG"}]}
FAB_EOF
```

Condition keys: `printer` (`Vulcan` or `Daedalus`), `toolheads` (`one` or `per_slot`), `nozzle_mm`,
`material` and `filament` (with a `role`: `model`, `support`, `support_interface` or `prime_tower`),
`shared_nozzle`, `technique` (a name from `technique list`) and `job` (one of `quality`, `balanced`, `speed`,
`decorative`, `functional`, `load_bearing`, `figure`, `visible_top`, `supports_on`, `child`). All conditions
must hold. `relative_to` names another config key and `relation` is `offset` or `factor`; they go together.
The value then adjusts that key, so `support_top_z_distance` at an offset of `-0.04` from `layer_height`
follows the layer height:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact add --stdin-json <<'FAB_EOF'
{"kind": "setting", "name": "Support gap follows layer", "tab": "Support", "config_key": "support_top_z_distance", "value": "-0.04", "relative_to": "layer_height", "relation": "offset", "when_set": "before_slice", "conditions": [{"key": "job", "value": "supports_on"}]}
FAB_EOF
```

Change a setting that already has a fact by superseding it. Two facts at the same scope with different
values stop the next slice, and the error names both:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact supersede '3' --by '9'
```

## Review flagged facts

`fact review` lists the facts flagged `needs_review` and writes nothing. Show at most five with the conversion
you propose, wait for the owner's yes, then apply the approved ones. Each item names a fact `id` and may carry
`config_key`, `label`, `tab`, `section`, `conditions` or `technique`. A label goes to `term` as confirmed by
the owner.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact review
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact review --apply --stdin-json <<'FAB_EOF'
[{"id": 23, "config_key": "support_interface_pattern", "label": "Interface pattern", "tab": "Support", "section": "Support", "technique": "<technique name>"}]
FAB_EOF
```

## A technique

A technique is a named practice with its own conditions. Add one only on the owner's yes; `technique list`
shows the stored ones.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" technique add --stdin-json <<'FAB_EOF'
{"name": "<technique name>", "description": "<one sentence>", "conditions": [{"key": "material", "role": "support_interface", "value": "PETG"}]}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" technique list
```

## A light source

`light add` takes a name and the facts the owner gave. `--measured` names each fact the owner measured;
every other fact is `listed`. `light update` changes one record by id and flips a fact to `measured` only
when `--measured` names it. After a socket trial, record the bore and the job that proved it.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light add --name 'Test light' --diameter-mm '<mm>' --length-mm '<mm>' --measured 'diameter_mm'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light update '1' --diameter-mm '<mm>' --measured 'diameter_mm'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light update '1' --bore-mm '<mm>' --bore-job '<job-label>'
```

Free text goes through stdin:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light update '1' --stdin-json <<'FAB_EOF'
{"notes": "Twist cap sticks when it is cold."}
FAB_EOF
```

## A prepared lithophane image

The image sits under `reference-images/<id>/`. Register it in place as kind `reference`. The ratio, flip and
contrast that `fabrication:refine` used go in `prompt`, so a later print ties back to them.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'reference' --path 'reference-images/2026-12-08-small-dragon/2026-12-08-small-dragon-image-prep-1.png' --stdin-json <<'FAB_EOF'
{"prompt": "ratio <W:H>, flip <none|vertical|horizontal>, contrast <value>, from <owner|lesson|test>"}
FAB_EOF
```

## Check the design's photos

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
```

## Register a produced file

List the design's assets first, and compare paths:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset list --design '2026-12-08-small-dragon'
```

A report inside the workspace, registered in place (nothing is copied or moved):

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'report' --path 'validation-reports/2026-12-08-small-dragon/2026-12-08-small-dragon-concept-plan-1.md'
```

A slicer screenshot from outside the workspace, copied (never moved) to a generated name under the
workspace, only after the owner says yes to the source path:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'slice_screenshot' --path '/Users/example/Desktop/slice.png' --copy
```

A path that holds a single quote goes through stdin as the `path` key, with a quoted heredoc:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'slice_screenshot' --stdin-json <<'FAB_EOF'
{"path": "/Users/example/Desktop/owner's slice.png", "copy": true}
FAB_EOF
```

# Commands the capture skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line. JSON keys
are the option names with underscores for dashes (`evidence_job`, `checked_on`, `source_ref`).
`fab.py <command> --help` lists every option.

## Find an old row

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson list --printer 'P2S' --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" preset list --printer 'P2S' --filament 'acme-pla-black'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson list --text 'glue' --include-superseded
```

## A lesson

Required: `topic`, `statement`. Optional: `printer`, `nozzle`, `filament`, `plate`, `firmware`, `confidence`
(`confirmed`, `assumed`, `secondhand`, `contradicted`; default `assumed`), `origin` (`manufacturer`,
`personal_test`, `community`, `chat`), `evidence`, `evidence-job`, `checked-on`, `design`, `source-ref`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson add --stdin-json <<'FAB_EOF'
{"topic": "first-layer", "statement": "Clean the plate with soap before PETG.", "printer": "P2S", "confidence": "assumed", "origin": "chat"}
FAB_EOF
```

Confirmed, because a print is named:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson add --stdin-json <<'FAB_EOF'
{"topic": "first-layer", "statement": "Clean the plate with soap before PETG.", "printer": "P2S", "confidence": "confirmed", "origin": "personal_test", "evidence": "Reprint stuck after cleaning.", "evidence_job": "<job-label>"}
FAB_EOF
```

A job value (`<job-label>` above) must be an existing label in the inventory's print jobs; a design id is not a job label. An unresolved printer, filament or job exits 2 with a hint. `--unverified` applies only to `lesson add`, `issue add` and `preset add`, and only if the owner agrees; the link stays unchecked. For `issue update` and `experiment add|update`, an unresolved reference means asking the owner for a corrected value or dropping the field.

## Supersede

The new row exists first; then the old row points at it.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson supersede '7' --by '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" preset supersede '3' --by '9'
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

## A preset

Required: `name`, `tab`, `field`, `value`. Optional: `section`, `unit`, `printer`, `nozzle`, `filament`,
`plate`, `when` (`before_slice`, `preview`, `send`), `job`, `confidence`, `origin`, `checked-on`, `source-ref`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" preset add --stdin-json <<'FAB_EOF'
{"name": "PETG smooth plate", "tab": "Filament", "field": "Part cooling fan max", "value": "60", "unit": "percent", "printer": "P2S", "filament": "acme-petg-black"}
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
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'report' --stdin-json <<'FAB_EOF'
{"path": "validation-reports/2026-12-08-small-dragon/2026-12-08-small-dragon-owner's-notes-1.md"}
FAB_EOF
```

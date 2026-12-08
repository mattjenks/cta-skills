# Commands the migrate skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line. JSON keys
are the option names with underscores for dashes. `fab.py <command> --help` lists every option. These commands
write only to the database; none touches the knowledge base or Photos.

Columns per table: lessons and presets take `"origin"` (`kb_migration`, or the named source), `"confidence"`
and `"source_ref"` of `<file>#<section>`. Issues carry only source_ref (no origin, no confidence); a
secondhand issue is marked in its observed or inferred text, or with `"status": "unconfirmed"`. Designs take
`origin` and `kb_ref`. Text marked secondhand stays `secondhand`; nothing is `confirmed` on knowledge-base
text alone.

## Already migrated

Before each batch, list what is in the database with its source (JSON on stdout, rows have `source_ref`):

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --include-superseded
```

A proposed row is already migrated only when an existing row has the same source_ref and the same statement
(lessons), the same source_ref and the same title (issues), or the same source_ref and the same field and
value (presets); drop only those and list them as already migrated. Otherwise propose it; when the source_ref
matches but the content differs, show the existing row beside the proposal for the owner to decide.
For projects, `design list` returns each design's `kb_ref`, and `design show` on a proposed id says whether it
exists (`design add` fails for an existing id).

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list
```

## A lesson

Required: `topic`, `statement`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson add --stdin-json <<'FAB_EOF'
{"topic": "drying", "statement": "Dry PETG for six hours before printing; it's prone to stringing when damp.", "filament": "acme-petg-black", "origin": "kb_migration", "confidence": "secondhand", "source_ref": "materials.md#PETG"}
FAB_EOF
```

## An issue

Required: `title`, `symptom`. Keep `observed` and `inferred` apart.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" issue add --stdin-json <<'FAB_EOF'
{"title": "Corners lift on large flat parts", "symptom": "Corners curl off the plate after a few layers.", "observed": "Lift on the first large print.", "source_ref": "troubleshooting.md#Warping"}
FAB_EOF
```

## A preset

Required: `name`, `tab`, `field`, `value`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" preset add --stdin-json <<'FAB_EOF'
{"name": "PETG smooth plate", "tab": "Filament", "field": "Nozzle temperature", "value": "250", "unit": "C", "origin": "kb_migration", "confidence": "assumed", "source_ref": "materials.md#PETG"}
FAB_EOF
```

An unresolved printer, filament or job exits 2 with a hint. `--unverified` on these three commands links it
anyway, only if the owner agrees.

## A project as a design

Required: `id`, `title`, `kind`. `origin` is `original`, `remix` or `download`; `status` is any except
`closed`; `kb_ref` names the project file.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design add --stdin-json <<'FAB_EOF'
{"id": "2026-03-14-wall-hook", "title": "Wall hook", "kind": "functional", "origin": "original", "status": "printed", "kb_ref": "projects/wall-hook.md"}
FAB_EOF
```

## A file the project lists

Only for a file that exists (check first). A file outside the workspace needs `--copy`; one inside does not.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-03-14-wall-hook' --kind 'stl' --copy --path '/path/to/wall-hook.stl'
```

A missing file is reported to the owner, for example "wall-hook-v2.3mf does not exist: not registered".

## Check a design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-03-14-wall-hook'
```

## Errors

- Exit 2, `{"error": ...}`: bad input. Fix it or ask.
- Exit 1: a database or file failure. Report the message and stop.

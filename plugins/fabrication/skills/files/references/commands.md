# Commands the files skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Ids are in single quotes. Search words
and file paths go as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line.
`fab.py <command> --help` lists every option.

## Find

Read only. Every word must appear in the title or the design id, in any case. `words` is plain text, 200
characters at most.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files find --stdin-json <<'FAB_EOF'
{"words": "dragon lamp"}
FAB_EOF
```

Answer: `{"designs": [{"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "final": 1}]}`.

## Show

Writes nothing to the database. Give `--design` once for each design. The JSON is printed with or without `--out`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files show --design '2026-12-01-dragon-lamp'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files show --design '2026-12-01-dragon-lamp' --design '2026-12-08-small-dragon' --out '/tmp/files.json'
```

`--out` is an absolute `.json` path that does not exist yet, in an existing folder. It is created with mode 600.

```json
{"schema": "cta.fabrication.files", "schema_version": 1, "created_at": "2026-12-31T20:15:00+00:00",
 "designs": [{"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "license": null,
   "links": [{"url": "https://example.com/m/1", "label": "Original", "role": "original"}],
   "final": [{"asset_id": 7, "path": "exports/2026-12-01-dragon-lamp/final.3mf"}],
   "candidates": [], "missing": ["photo"], "ready": false,
   "sell": {"answer": "not_checked", "checked_on": null, "note": null, "recheck": false}}]}
```

- `final`: every marked 3MF, broken ones too. `candidates`: the design's unmarked 3MF files.
- `missing`: `design`, `final model`, `print settings`, `photo`. `ready` is true when it is empty.
- `print settings` appears only when a marked, readable model has none.
- `sell`: the owner's answer on selling the design (`yes`, `no`, `needs_license` or `not_checked`), its date and
  reason. `recheck` is true when the license or source changed since. It is null for an unknown design.

## Open

Writes nothing. Opens one 3MF of the design in Bambu Studio.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files open --design '2026-12-01-dragon-lamp'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files open --design '2026-12-01-dragon-lamp' --asset '7'
```

Answer: `{"opened": "<path>"}`, or `{"opened": null, "choose": [{"asset_id", "path"}]}` when the design has
several marked files or none. With none, `choose` is empty. A damaged or unsafe file exits 2.

## Mark final

Every file is checked before anything is written. Each must be a readable 3MF in the workspace, with a model
and print settings, and not a symlink. A file not registered yet is registered. The design's other 3MF files
are unmarked.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files final --design '2026-12-01-dragon-lamp' --stdin-json <<'FAB_EOF'
{"paths": ["exports/2026-12-01-dragon-lamp/base.3mf", "exports/2026-12-01-dragon-lamp/shade.3mf"]}
FAB_EOF
```

Answer: `{"design_id", "final": [{"asset_id", "path"}]}`. A refusal names the file by its position, such as
`--path 2`.

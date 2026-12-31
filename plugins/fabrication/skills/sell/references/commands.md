# Commands the sell skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Ids and codes are in single quotes.
The reason and search words go as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command
line. `fab.py <command> --help` lists every option.

## Find

Read only. Every word must appear in the title or the design id.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files find --stdin-json <<'FAB_EOF'
{"words": "dragon lamp"}
FAB_EOF
```

Answer: `{"designs": [{"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "final": 1}]}`.

## Show

Writes nothing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell show --design '2026-12-01-dragon-lamp'
```

```json
{"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "answer": "yes", "checked_on": "2026-12-04",
 "note": "My own model.", "recheck": true, "changed": ["license"], "license": "CC BY-NC",
 "source_url": "https://example.com/m/1",
 "links": [{"url": "https://example.com/m/2", "label": "Base", "role": "part"}]}
```

`links` holds the `original`, `part` and `remix_of` links.

## Set

`--answer` is `yes`, `no`, `needs_license` or `not_checked`. The reason is optional, plain text of at most 500
characters. The command saves today's date, and the license and source as they are now.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell set --design '2026-12-01-dragon-lamp' --answer 'yes' --stdin-json <<'FAB_EOF'
{"note": "The owner's reason, in their words."}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell set --design '2026-12-01-dragon-lamp' --answer 'not_checked'
```

With no reason, send `{}` on stdin. Either way the earlier reason is replaced. The answer has the shape of
`sell show`. `fab.py undo` restores the answer before the last write.

## List

Read only. Designs to check again come first.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell list --answer 'not_checked'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell list --recheck
```

```json
{"total": 1, "counts": {"yes": 2, "no": 0, "needs_license": 0, "not_checked": 1},
 "designs": [{"design_id": "2026-12-08-small-dragon", "title": "Small dragon", "status": "printing",
              "answer": "not_checked", "checked_on": null, "recheck": false}]}
```

`total` counts the designs listed; `counts` covers every design.

# Commands the import skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line.
`fab.py <command> --help` lists every option.

## Is the id free, or show an existing design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-19-wall-bracket'
```

Exit 2 with `no design` means the id is free. For an existing design, read `title` and `source_url` from the row.

## Open a new design

Origin is `download`. Kind is `remix` or another design kind. Brief and intent may stay out.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design add --stdin-json <<'FAB_EOF'
{"id": "2026-12-19-wall-bracket", "title": "Wall bracket", "kind": "remix", "origin": "download"}
FAB_EOF
```

## Copy the file

`--copy` copies a file from outside the workspace. The download stays where it was. Kinds: `model_3mf`,
`stl`, `mesh` (OBJ).

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-19-wall-bracket' --kind 'model_3mf' --path '/tmp/wall-bracket.3mf' --copy --source 'file'
```

Importing the same file again adds a new version of the asset.

## Record the source, license and designer

`source_url` is the page the model was downloaded from. A URL and a name here are short values.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design update '2026-12-19-wall-bracket' --source-url 'https://example.com/models/wall-bracket' --license 'CC-BY-4.0' --designer 'Example Designer'
```

Replace an existing `source_url` only after the owner says yes. Clear one with `--clear source_url`.

## Add another URL as a link

Roles: `reference`, `part`, `remix_of` (the CLI also accepts `original`). The URL and label go on stdin.
A URL equal to the `source_url` is refused with exit 2.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link add '2026-12-19-wall-bracket' --role 'reference' --stdin-json <<'FAB_EOF'
{"url": "https://example.com/designers/example", "label": "Designer page"}
FAB_EOF
```

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link list '2026-12-19-wall-bracket'
```

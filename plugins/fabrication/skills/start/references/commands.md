# Commands the start skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line.
`fab.py <command> --help` lists every option.

## Is the id free

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
```

Exit 2 with `no design` means the id is free.

## Open the design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design add --stdin-json <<'FAB_EOF'
{"id": "2026-12-08-small-dragon", "title": "Small dragon", "kind": "toy", "origin": "original", "brief": "size_mm: 80 x 40 x 30\nuse: desk toy\ncolors: green\nprinter: P2S\norientation: lying on its belly\nfunctional features: none"}
FAB_EOF
```

Add or change brief lines later with `design update`:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design update '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"brief": "size_mm: 80 x 40 x 30\nuse: desk toy\ncolors: green\nprinter: P2S"}
FAB_EOF
```

## Attach a file

Without `--copy` the file must already be inside the workspace. With `--copy` a file outside is copied in. A
caption or prompt goes on stdin.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'reference' --path '/tmp/dragon-sketch.png' --copy --source 'file'
```

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'reference' --path '/tmp/dragon-sketch.png' --copy --source 'file' --stdin-json <<'FAB_EOF'
{"prompt": "front view, wings folded"}
FAB_EOF
```

Asset kinds: `reference`, `idea_photo`, `concept`, `render`, `preview`, `slice_screenshot`, `prototype_photo`,
`final_photo`, `mesh`, `model_3mf`, `stl`, `blend`, `report`, `other`. Views: `front`, `back`, `left`, `right`,
`top`, `underside`, `three_quarter`, `detail`, `none`.

## Ideas and recall

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ideas scan
```

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --topic 'toy'
```

`recall` flags `dangling` references only among the rows it returns, and the list is empty when
`inventory.db` is missing. Say so when it matters.

## Add a model link

Record the main source in `source_url`. Add each other model with its role (`part`, `remix_of`, `original`,
`reference`). The url and label go on stdin.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link add '2026-12-08-small-dragon' --role 'part' --stdin-json <<'FAB_EOF'
{"url": "https://example.com/models/dragon-wing", "label": "Dragon wing"}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link list '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link remove 3
```

## Show the design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list
```

## Toy rules

`toy check` is read only. It lists the rules that apply to the design now, each with its newest result, and
`open`: the slugs still unanswered, failed, or overridden with no reason.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy check '2026-12-08-small-dragon' --stage 'start'
```

Answer: `{"applies": true, "age": 5, "rules": [{"slug", "title", "check_text", "stage", "max_age", "result",
"note", "job_label", "recorded_at"}], "open": ["<slug>"]}`. `result` is `unanswered`, `pass`, `fail` or
`override`. `age-intent` passes once `audience` and `age_min` are set with `design update`; it is never
recorded.

Record a result only after the owner answers that rule in this conversation. A pass or a fail needs no free
text:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'pass'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'fail'
```

A reason, and any override, go on stdin. An override needs the owner's reason, which is never left blank:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'override' --stdin-json <<'FAB_EOF'
{"note": "The owner's reason, in their words."}
FAB_EOF
```

Add `--job '<job-label>'` when the owner ties the answer to a linked print job. Echo each write in one line,
such as `toy:rule-slug pass (checked by you)`. Exit 2 means the rule or job does not apply: fix it or ask.

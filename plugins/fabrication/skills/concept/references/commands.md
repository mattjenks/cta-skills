# Commands the concept skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. None of these writes the database, except `toy record`. `fab.py <command> --help` lists every option.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list --kind 'toy'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --design '<id>'
```

## A lithophane: what was learned

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --topic 'lithophane'
```

## A stored light

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light show '<id|name>'
```

## An open design and its concepts

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset list --design '<id>' --kind 'concept'
```

## The report file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'report' --stem 'concept-plan'
```

## Reading the answer

`workspace` prints JSON. Write the report at its `path` key with the Write tool; `relative_path` is the
same file relative to the workspace and is what `fabrication:capture` registers. `--kind` here is an asset
kind, not a print kind. `design show` lists `missing_views` for the final-photos reminder.

## Toy rules

`toy check` is read only. It lists the rules that apply to the design now, each with its newest result, and
`open`: the slugs still unanswered, failed, or overridden with no reason.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy check '2026-12-08-small-dragon' --stage 'concept'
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

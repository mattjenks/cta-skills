# Commands the concept skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. None of these writes the database. `fab.py <command> --help` lists every option.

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

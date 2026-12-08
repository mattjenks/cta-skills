# Commands the remix skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. None of these writes the database. `fab.py <command> --help` lists every option.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list --kind 'remix'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --design '<id>'
```

## Reading 3MF metadata

Not `uv run` commands; they print to stdout and extract nothing. Never unzip to disk.

```
unzip -l '<file>'
unzip -p '<file>' 'Metadata/<entry>'
```

## An open design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

## The report file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'report' --stem 'remix-intake'
```

## Reading the answer

`workspace` prints JSON. Write the report at its `path` key with the Write tool; `relative_path` is the
same file relative to the workspace and is what `fabrication:capture` registers. `--kind` here is an asset
kind, not a print kind. `design show` lists `missing_views` for the final-photos reminder.

# Commands the troubleshoot skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. None of these writes the database. `fab.py <command> --help` lists every option.

## Recall first

The search word is one word the owner typed, never a sentence.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --text 'lifting'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --printer 'Vulcan' --filament '<slug>'
```

## An open design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

## The report file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'report' --stem 'diagnosis'
```

## Reading the answer

`workspace` prints JSON. Write the report at its `path` key with the Write tool; `relative_path` is the
same file relative to the workspace and is what `fabrication:capture` registers. `--kind` here is an asset
kind, not a print kind. `design show` lists `missing_views` for the final-photos reminder. An empty answer
from `recall` is not an error: say the records are thin and mark guidance `assumed`.

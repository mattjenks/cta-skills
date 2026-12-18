# Commands the validate skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes, and every path is workspace-relative. None of these writes the database. `fab.py <command> --help`
lists every option.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --printer 'Vulcan' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

## Run the checks

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl' --target-mm '80,60,25'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl' --recess-diameter '25.1' --recess-depth '1.2' --min-wall '0.8'
```

A part that prints on a brim passes `--plate 'brim'`; leave it off, or use `--plate 'flat'`, for the
30 percent footprint rule:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" validate --design '<id>' --path 'exports/<id>/<id>-export-1.stl' --plate 'brim'
```

`--recess-x` and `--recess-y` go together and default to the footprint centroid. `--margin` and `--cover`
apply only with `--recess-diameter`.

## Wall and fragile-part numbers

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender analyze --design '<id>' --input 'exports/<id>/<id>-export-1.stl'
```

This writes a JSON report under `validation-reports/<id>/`. `validate` reads the newest one whose recorded
sha256 equals the STL's, so run `validate` again afterwards.

## The report file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'report' --stem 'validation'
```

## Reading the answer

`validate` prints `design_id`, `path`, `sha256`, `verdict` (`pass` or `fail`), `checks` and `not_checked`.
Each check holds a `verdict` of `pass`, `fail` or `not_checked` with its numbers. `workspace` prints JSON;
write the report at its `path` key with the Write tool, and `relative_path` is what `fabrication:capture`
registers. `--kind` here is an asset kind, not a print kind. `design show` lists `missing_views` for the
final-photos reminder.

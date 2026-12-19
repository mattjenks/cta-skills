# Commands the fit skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. None of these writes the database. `fab.py <command> --help` lists every option.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --printer 'Vulcan' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --topic 'fit'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list --kind 'toy'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --design '<id>'
```

## A recorded assembly

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly find --kind 'joint'
```

Read only. Run it before planning a clearance. Show each row's values and maturity.

## An open design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
```

## A light socket

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" light show '<id or name>'
```

`light show` prints `diameter_mm`, `bore_mm` and `sources`, which marks each fact `listed` or `measured`.
A `listed` diameter is from a product listing: say so and ask for a caliper reading. Make the coupon
around that diameter with the steps below. After the trial, `fabrication:capture` runs `light update` with
`--bore-mm` and `--bore-job`.

## The coupon file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" blender coupon --design '<id>' --diameter '25.1' --depth '1.2' --steps '0.05,0.1,0.15,0.2,0.25'
```

`--steps` is the clearance per side, 0.05 to 0.25 mm in 0.05 mm steps (assumed). The answer prints the STL
path; hand it to `fabrication:capture`. Needs Blender; if it is missing, say so and stop.

## The report file

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'report' --stem 'fit-coupon'
```

## Reading the answer

`workspace` prints JSON. Write the report at its `path` key with the Write tool; `relative_path` is the
same file relative to the workspace and is what `fabrication:capture` registers. `--kind` here is an asset
kind, not a print kind. `design show` lists `missing_views` for the final-photos reminder.

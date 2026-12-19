# Commands the recall skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. These are the only commands this skill runs, and none of them writes. `fab.py recall --help` lists
every option.

## Everything that fits a scope

Facts (`facts`), issues, experiments and a `dangling` list, in one answer. Scope flags combine.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'Vulcan' --filament 'acme-petg-black'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'Vulcan' --nozzle '0.4' --material 'PETG' --role 'support_interface'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --technique '<technique name>' --maturity 'validated'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --design '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --text 'stringing'
```

Add `--include-superseded` to see rows that a newer row replaced.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'Vulcan' --topic 'first-layer' --include-superseded
```

## One kind only

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'lesson' --printer 'Vulcan' --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'setting' --printer 'Vulcan' --filament 'acme-petg-black'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --needs-review
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact show '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact legacy 'preset' '3'
```

`--needs-review` lists the facts waiting for the owner's yes. `fact legacy` answers the fact an old preset or
lesson id became.

## Parameter facts of an assembly

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --assembly 'snap-hinge' --printer 'P2S' --material 'PLA'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'parameter' --assembly 'snap-hinge'
```

`--assembly` takes a slug. A parameter fact names the parameter in `config_key` and never reaches the slicer.

## Techniques and terms

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" technique list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" technique show '<technique name>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" term lookup 'sparse_infill_pattern'
```

`technique show` answers the technique with its `conditions`, `settings` and `lessons`. `term lookup`
answers `terms` with the screen `label`, `tab` and `section` for a config key or a label.

## A design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list
```

## Feedback for a collector

Prints one JSON object of what was learned since a date (`YYYY-MM-DD`). Used only when the prompt says
`as a collector`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" feedback --since '2026-12-05'
```

## Reading the answer

- Each fact carries `maturity`, `origin`, `needs_review`, `conditions` and `evidence` (`supports` and
  `contradicts` counts), and the fields that say where it came from.
- `dangling` is a list of `{table, id, column, value}`. It covers only the rows returned, and it is empty
  when `inventory.db` is missing; tell the owner the inventory could not be checked.
- Writes (add, change, supersede, demote, review) are `fabrication:capture`. Promotion comes from
  `evidence add` in `fabrication:slice`.

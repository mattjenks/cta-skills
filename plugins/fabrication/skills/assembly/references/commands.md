# Commands the assembly skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. `fab.py assembly <command> --help` lists every option.

## Set up the environment

Run once, or when a command reports "CAD environment missing; run assembly setup". Safe to repeat.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly setup
```

## Find recorded assemblies

`--kind` is required: `hinge`, `spring`, `clip`, `latch`, `joint`, `fastener` or `other`. The answer lists
`assemblies`, each with `params`, `jobs` and `values`. An empty list carries the note "no recorded assembly fits".

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly find --kind 'hinge'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly find --kind 'hinge' --printer 'P2S' --material 'PLA' --nozzle '0.4'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly find --kind 'hinge' --text 'snap'
```

## Reuse a recorded assembly

`--slug` names a recorded assembly. Each `--set` is `name=number`; repeat it for more values.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly run --design '2026-12-08-small-dragon' --slug 'snap-hinge'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly run --design '2026-12-08-small-dragon' --slug 'snap-hinge' --printer 'P2S' --material 'PLA' --nozzle '0.4' --set 'clearance=0.25'
```

## A new assembly

`assembly new` prints the folder `path`. Write `part.py` there, then run it with `--path`.
The folder sits directly under `cad/<design id>/`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly new --design '2026-12-08-small-dragon' --kind 'hinge' --slug 'snap-hinge'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly new --design '2026-12-08-small-dragon' --kind 'hinge' --slug 'snap-hinge-wide' --from 'snap-hinge'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly run --design '2026-12-08-small-dragon' --path 'cad/2026-12-08-small-dragon/snap-hinge'
```

## Record after a good print

Needs a job with outcome `succeeded` or `succeeded_with_fixes`, the owner's yes, and `--confirmed` only
after that yes. `--name` is required: a short plain display name, at most 80 characters. Record needs an
earlier `assembly run --path` on the same folder with the same `part.py`; run it again if `part.py`
changed. The folder name becomes the recorded slug, and record refuses a slug already recorded.
`--from` names the assembly this one derives from. `--supersedes` retires that parent.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly record --design '2026-12-08-small-dragon' --path 'cad/2026-12-08-small-dragon/snap-hinge' --job '<job id>' --name 'Snap hinge' --confirmed
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" assembly record --design '2026-12-08-small-dragon' --path 'cad/2026-12-08-small-dragon/snap-hinge-wide' --job '<job id>' --name 'Wide snap hinge' --from 'snap-hinge' --supersedes --confirmed
```

## Read back

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --assembly 'snap-hinge' --printer 'P2S' --material 'PLA'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" fact list --kind 'parameter' --assembly 'snap-hinge'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
```

`design show` lists `missing_views` for the final-photos reminder.

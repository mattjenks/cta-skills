# Commands the update skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" ...`. Every argument value is in single
quotes, including a value copied from a stored note. `inv.py <command> --help` lists every option.

A record reference is `<type>:<label>` (`spool:24`, `order:P`, `job:<slug>`, `printer:P2S`) or a 32-hex uid.

## Look first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" show 'spool:24'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool list --status 'in_use'
```

## Spool: weigh, move, status

`grams` is the remaining filament weight in grams. The method is `scale`, `rfid`, `reported` or `estimate`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool weigh '24' '612' --method 'scale' --at '2026-11-29T18:00'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool weigh '24' '550' --method 'estimate' --estimate
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool move '24' 'dry box'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool status '24' 'used_up'
```

## Consumables count

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" stock count '0.4 mm nozzle' '6'
```

## A corrected field on any record

`edit` takes `field=value` pairs. It refuses `uid`, `id` and `created_at`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" edit 'order:P' --set 'paid_total=5497'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" edit 'spool:24' --set 'notes=bought on sale'
```

Money fields on `edit` are integer cents. A whole-number column takes digits only and a decimal column a
number; anything else exits 2. A filament's `slug` stays lowercase words joined by hyphens. Prefer the typed commands above when one exists.

## Delete

Show the record and wait for a yes first. It also removes the record's links; `undo` restores it.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" delete 'spool:27'
```

## Links

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" link add 'job:2026-11-29-widget' 'spool:24' --kind 'printed_with'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" link remove 'job:2026-11-29-widget' 'spool:24' --kind 'printed_with'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" link list 'spool:24'
```

## Undo

Reverses the most recent write. Takes no argument.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" undo
```

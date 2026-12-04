# Commands the refresh skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## Read the board (writes nothing)

The reply's `now` is the start time for `--since`. Rows carry `url`, `status`, `location`, `eta`,
`destination_city` and `destination_state`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --direction 'all'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --direction 'all' --number '1Z999AA10123456784'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --direction 'all' --store 'Example Store'
```

## Record a change (only when the page differs from the row)

`--location` is "City, ST" only.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" event add '1Z999AA10123456784' --status 'out_for_delivery' --location 'Springfield, IL' --at '2026-12-01T08:15:00' --eta '2026-12-01' --source 'carrier_page'
```

## Fill a missing destination (only when both are empty)

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment update '1Z999AA10123456784' --destination-city 'Springfield' --destination-state 'IL'
```

## The report (reads only)

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" refresh report --since '2026-12-01T06:00:00' --browser 'builtin' --blocked '1Z999AA10123456784'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" refresh report --since '2026-12-01T06:00:00' --browser 'none'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" refresh report --since '2026-12-01T06:00:00' --browser 'builtin' --store 'Example Store'
```

# Commands the monitor skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## The board

Result keys: `en_route` and `arrived`, each a list of rows with `recipient`, `store`, `carrier_name`,
`tracking_number`, `url`, `status`, `location`, `eta`, `delivered_at`, `age_hours` and `flags`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --store 'Example Store'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --recipient 'alex'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --direction 'all'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --number '1Z999AA10123456784'
```

## Refresh (only the refresh writes)

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" event add '1Z999AA10123456784' --status 'out_for_delivery' --location 'Springfield' --at '2026-12-01T08:15:00' --eta '2026-12-01' --source 'carrier_page'
```

## Collector (run by a controller)

Pass the refresh start time and each number whose page blocked. Result keys are in `schema.md`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" monitor --direction 'all' --collector --refreshed-since '2026-12-01T06:00:00' --blocked '1Z999AA10123456784'
```

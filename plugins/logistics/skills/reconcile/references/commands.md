# Commands the reconcile skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## The report

Result keys: `inventory`, `orders_without_shipment`, `delivered_not_received`, `shipments_without_order`,
`dangling_refs`, `returns_open`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" reconcile
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" reconcile --since '2026-11-01'
```

## Look closer

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment show '1Z999AA10123456784'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --store 'Example Store'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" query 'SELECT tracking_number, status, store FROM shipment WHERE archived = 0'
```

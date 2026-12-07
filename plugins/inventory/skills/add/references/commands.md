# Commands the add skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" ...`. Every argument value is in single
quotes. `inv.py <command> --help` lists every option.

## Look first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" org list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" product list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order list
```

## Org and product

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" org add --name 'Example Filament Co' --kind 'vendor'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" product add --name 'PLA Green' --kind 'filament' --manufacturer 'Example Filament Co' --material 'PLA' --color-name 'Green' --diameter-mm '1.75' --net-weight-g '1000' --slug 'example-pla-green'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" product add --name '0.4 mm nozzle' --kind 'consumable' --unit 'each'
```

A filament without `--slug` exits 2 and names the proposed one (manufacturer, material, Shore hardness, line,
colour). A slug that exists exits 2. `--shore-hardness '75A'` records a Shore hardness: a number 0-100 then A or D,
stored uppercase; anything else exits 2. `product list` shows `diameter_mm` and `shore_hardness` beside material.

## Order and lines

An order has a label, then one line per product. `--spool-labels` creates one spool per label, tied to the line.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order add --label 'P' --vendor 'Example Filament Co' --ordered-on '2026-11-20' --expected-on '2026-11-30' --paid-total '$54.97'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order line 'P' --product 'PLA Green' --qty '3' --list '$18.99' --spool-labels '24,25,26'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order show 'P'
```

## One spool

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool add --label '27' --product 'PLA Green' --received-on '2026-11-20' --notes 'gift'
```

An existing label exits 2 and changes nothing.

## Consumables received

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" stock receive '0.4 mm nozzle' '4' --at '2026-11-20'
```

## Printer, equipment and AMS

A label, an optional name (unique in any case; it works as a ref like the label), a model and a nozzle size only. Never an access code, IP address or serial number. Equipment is a product
of kind `equipment` bought on an order line (`<order label>:<n>`); the printer links to both.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" product add --name 'Example P2S' --kind 'equipment' --unit 'each'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order line 'P' --product 'Example P2S' --qty '1' --list '$549.00' --paid '$499.00'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" printer add --label 'P2S' --name 'Forge' --model 'Example P2S' --nozzle-mm '0.4' --product 'Example P2S' --order-line 'P:2'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" ams add --printer 'P2S' --slots '4'
```

Any `--printer` takes the label or the name, so `--printer 'forge'` finds the same printer. `edit printer:P2S --set name=Forge`
sets or changes the name.

## Bulk import

Show the rows and wait for a yes first. All of the file is imported or none of it; a failure exits 2 naming
the first bad record.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" import '/path/to/inventory.json'
```

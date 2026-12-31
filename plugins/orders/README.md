# orders

Keeps your print orders in a local database: sales, gifts and your own R&D. Say what someone wants, then ask what
to do, what is due and what is still missing. The [use case](../../docs/use-cases/orders.md) shows a typical order.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install orders@cta
```

## Skills

| Skill | What it does | Say |
|---|---|---|
| `/orders:add` | Saves an order from one message and lists what is missing. | "Sam wants a dragon lamp" |
| `/orders:show` | Lists, searches and shows orders. It changes nothing, and writes the digest file. | "what do I need to do?" |
| `/orders:update` | Changes status, dates, details, links, photos, designs and print jobs. Splits and undoes. | "Sam's lamp is printing" |
| `/orders:close` | Closes an order after checking that each design can be printed again. | "close order 12" |

Orders work on their own. Three things also need another plugin:

| For | Plugin |
|---|---|
| Linking designs, opening their files and closing an order that has a design | `fabrication` |
| Checking a print job | `inventory`. Without it the job is saved as not checked. |

An order with a design closes only when the design has a final model, print settings and a photo.

Web addresses are stored as you give them and never opened. Phone numbers and email addresses are left out of an
order's text, and the answer names the field.

## Database

`~/.local/share/cta/orders/orders.db`, in a folder only you can read (mode 700). Order photos are copied to
`photos/<order>/` in the same folder.

## Config

In `~/.config/cta/config.toml`:

```toml
[orders]
dir = "~/notes/orders"    # optional: another folder (absolute, `~` expanded, no `..`)
me = "Ada"                # the name on your own R&D orders
```

`CTA_ORDERS_DIR` sets the folder too, and wins over `dir`. Without `me`, an R&D order needs a name.

## Backup

The nightly [telemetry backup](../../telemetry/README.md) zips the database to `orders/orders-<day>.zip` and each
order's photos to `orders/photos/<order>-<day>.zip`, beside `[telemetry] backup_dir`. To restore, unzip
`orders.db` into the orders folder, and photos into its `photos/`.

## Script

```text
orders.py init
orders.py add --file PATH [--new]
orders.py update ORDER --file PATH
orders.py design ORDER --designs-file PATH [--item ID]
orders.py split ORDER --items ID,ID [--waiting-on me|them|nobody]
orders.py close ORDER [--designs-file PATH] [--on YYYY-MM-DD]
orders.py undo
orders.py list open|sales|gifts|rnd|due|finished|missing|design|search|health [--file PATH] [--all]
orders.py show ORDER
orders.py links ORDER [--designs-file PATH]
orders.py digest --out PATH
```

Names and text travel in a JSON file, never on the command line. The script deletes a request file after reading
it. Each command prints one JSON object. Exit codes: 0 done, 1 database or file failure, 2 bad input.

`undo` reverts the newest change. `list search` and `list finished` count cancelled orders as `cancelled`, and
`show ORDER` opens one by number. Lists show 25 rows and the total, and `--all` shows every row.

`digest` writes the overdue orders, those due within 7 days and the next few to a new file that only you can
read. It holds names, items, dates and statuses, and no notes, links, photos or contact details. The CTA Digest
asks for it with `/orders:show digest as a collector --out '<path>'`.

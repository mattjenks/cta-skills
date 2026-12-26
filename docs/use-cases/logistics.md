# Track packages and orders

Know what is coming, what arrived and what is missing. CTA reads your shipping emails, checks the carrier pages
and keeps one list.

**Plugins:** `logistics` for packages, `inventory` for the items inside them.

## Before you start

1. Install the plugins:

   ```text
   /plugin install logistics@cta
   /plugin install inventory@cta
   ```

2. Connect the Gmail connector in Claude.
3. Add your mailbox and the people who receive packages to `~/.config/cta/config.toml`:

   ```toml
   [[logistics.people]]
   label = "alex"
   match = ["alex", "a. example"]

   [[logistics.mailboxes]]
   label = "mine"
   via = "gmail"
   default_for = "alex"
   after_capture = "archive"     # archive | trash | keep
   ```

CTA archives and labels captured mail by default. It never deletes mail permanently. For a shared inbox that must
stay unchanged, see [the logistics config](../../plugins/logistics/README.md#config).

## Every day

| You want to | Say | Skill |
|---|---|---|
| Find new shipments in your email | "scan my email for packages" | `/logistics:scan` |
| Add a tracking number yourself | "track 1Z999AA10123456784, it's Sam's lamp" | `/logistics:track` |
| See what is on its way | "what's coming?" | `/logistics:monitor` |
| Get the latest carrier status | "check the carrier pages" | `/logistics:refresh` |

The [digest](staying-current.md) runs the scan, the refresh and the board for you twice a day.

## When a package arrives

A package and the items in it are two records:

| Record | Say | Skill |
|---|---|---|
| The items you ordered | "the spools came" or "two of the four widgets are here" | `/inventory:receive` |
| The package and its condition | "the Example Store box came damaged" | `/logistics:receive` |

Then check for gaps:

```text
/logistics:reconcile
```

It lists orders with no shipment, packages delivered but not received, shipments with no order, and open returns.

## Send and return

| You want to | Say | Skill |
|---|---|---|
| Compare shipping prices | "quote a 2 lb box to 90210" | `/logistics:quote` |
| Record a parcel you are sending | "I'm shipping this to Sam" | `/logistics:ship` |
| Start or follow a return | "return the Example Store lamp" | `/logistics:return` |

These skills record and draft. You buy the label and pay.

## Keep stock

| You want to | Say | Skill |
|---|---|---|
| Add an order or stock by hand | "I got three spools of green PLA" | `/inventory:add` |
| Ask what you have | "what's running low?" | `/inventory:check` |
| Record use | "used 2 nozzles" | `/inventory:log` |
| Fix or move a record | "move spool 24 to the dry box" or "undo" | `/inventory:update` |

## More detail

[Logistics reference](../../plugins/logistics/README.md): mailboxes, email handling and data location.

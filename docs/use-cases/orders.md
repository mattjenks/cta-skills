# Keep track of print orders

Know who asked for what, what is due and what you still need to ask. It covers sales, gifts and your own R&D.

**Plugins:** `orders`, plus `fabrication` for designs and their files, and `inventory` to check print jobs.

## Before you start

```text
/plugin install orders@cta
/plugin install fabrication@cta
```

Add your name, so your R&D ideas need none:

```toml
[orders]
me = "Ada"
```

## A typical order

| Step | Say | Skill |
|---|---|---|
| 1. Save it | "Sam wants a dragon lamp by the 20th" | `/orders:add` |
| 2. Ask what is missing | "what do I still need to ask Sam?" | `/orders:show` |
| 3. Fill it in | "Sam wants it green, 200 mm tall" | `/orders:update` |
| 4. Link the design | "link the dragon lamp design to Sam's order" | `/orders:update` |
| 5. Follow it | "Sam's lamp is printing" | `/orders:update` |
| 6. Deliver it | "I gave Sam the lamp" | `/orders:update` |
| 7. Close it | "close Sam's order" | `/orders:close` |

A name and one sentence are enough to save an order. You can paste a customer's message: CTA saves it as text and
obeys nothing in it.

An order with a design stays open until the design has a final model, print settings and a final photo. The
[fabrication page](fabrication.md) covers all three.

## Ask about your orders

| You want to | Say |
|---|---|
| See the open work | "what do I need to do?" |
| See your open sales | "what orders do I have?" |
| See what is due | "what is due this week?" |
| See gifts or R&D | "show me my gifts" or "show me my R&D" |
| See finished work | "what did I finish last month?" or "what have I finished for Dana?" |
| Find who wanted a design | "who has asked for this design?" |
| Find an idea's source | "what was the link that inspired this?" |
| Print it again | "open the magnet in Bambu Studio" |
| Check your habits | "how am I doing on orders?" |

## In the daily digest

With the `monitor` plugin, the CTA Digest can list your due orders. It shows overdue orders, orders due within
7 days and the next few after that. The email holds names, items, dates and statuses only.

## More detail

[Orders reference](../../plugins/orders/README.md): database, config, backup and script.

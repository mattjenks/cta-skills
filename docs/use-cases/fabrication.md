# Design and print in 3D

Take an object from idea to finished print, and keep what each print taught you. The skills are built for Bambu
Lab printers and Bambu Studio.

**Plugins:** `fabrication`, plus `inventory` for filament.

CTA prepares and checks the file. You start every print yourself.

## Before you start

```text
/plugin install fabrication@cta
/plugin install inventory@cta
```

Set up only the parts you will use:

| For | You need |
|---|---|
| Cleaning up and sizing models | Blender 4.2 or later |
| Slicing | Bambu Studio |
| Generating images and models | A Meshy account with API access, and Node 18 or later. Calls cost credits. |
| Reading printer status | A P2S or H3C with LAN access on. Run `/fabrication:printer` to set it up. |
| Importing idea photos | macOS Photos, with permission for Claude to control it |

The [fabrication reference](../../plugins/fabrication/README.md) has the setup for each one.

## Choose a starting point

| You have | Start with |
|---|---|
| An idea in words | `/fabrication:start` |
| Photos in your ideas album | `/fabrication:ideas` |
| A model you downloaded | `/fabrication:import`, then `/fabrication:remix` to change it |
| A need for a hinge, clip or latch | `/fabrication:assembly` |

## A typical design

| Step | Say | Skill |
|---|---|---|
| 1. Open the design | "I want to print a small dragon" | `/fabrication:start` |
| 2. Check the idea | "will this print?" | `/fabrication:concept` |
| 3. Make the image and model | "generate a concept image" | `/fabrication:generate` |
| 4. Clean it up | "make it 80 mm tall and printable" | `/fabrication:refine` |
| 5. Check the file | "check this STL" | `/fabrication:validate` |
| 6. Add color (optional) | "color this model" | `/fabrication:color` |
| 7. Go through the checklist | "is this ready to print?" | `/fabrication:prep` |
| 8. Slice it | "slice the dragon" | `/fabrication:slice` |
| 9. Print it | Press Print in Bambu Studio | You |
| 10. Record the result | "the print finished" | `/fabrication:slice` |
| 11. Finish | "close out the dragon" | `/fabrication:closeout` |

Meshy generation spends credits. CTA quotes the price and runs a call only after you type the exact approval,
such as `approve q3`.

## Helpers along the way

| You want to | Skill |
|---|---|
| Fit a magnet, NFC tag or press fit | `/fabrication:fit` |
| Put several parts or plates in one project | `/fabrication:pack` |
| Get a second look at your own slice | `/fabrication:slice-review` |
| See what a printer is doing or has loaded | `/fabrication:printer` |
| Tune flow for a filament | `/fabrication:calibrate` |

## Keep the final files

Save the finished project from Bambu Studio as a 3MF in your workspace, with its print settings. Then CTA can
find it, check it and open it again.

| You want to | Say | Skill |
|---|---|---|
| Mark the file you print | "mark this 3MF as final" | `/fabrication:files` |
| Check a design is ready to reprint | "is the dragon ready to reprint?" | `/fabrication:files` |
| Print it again | "open the dragon file" | `/fabrication:files` |

A design is ready to reprint when it has a final model, print settings and a final photo. `/fabrication:closeout`
records the photos.

## Know what you may sell

CTA keeps your own answer for each design. It gives no advice about licenses or the law.

| You want to | Say | Skill |
|---|---|---|
| Check one design | "can I sell the dragon lamp?" | `/fabrication:sell` |
| Record your answer | "mark this as OK to sell" | `/fabrication:sell` |
| See what you never checked | "which designs haven't I checked?" | `/fabrication:sell` |

`/fabrication:closeout` also asks once, and you can skip. When a license or source changes later, the answer
says to check again.

## Learn from each print

| When | Say | Skill |
|---|---|---|
| Something went wrong | "my first layer is lifting" | `/fabrication:troubleshoot` |
| You learned something | "PETG on the smooth plate needs glue" | `/fabrication:capture` |
| You are about to start | "what do I know about PETG?" | `/fabrication:recall` |

Other fabrication skills look up these records before they advise you, so captured lessons carry into the next
print.

## Track filament

| You want to | Say | Skill |
|---|---|---|
| Check stock before a print | "how much is left on spool 24?" | `/inventory:check` |
| Record what a print used | "the dragon used 40 g of spool 24" | `/inventory:log` |
| Record a spool's weight | "spool 24 weighs 612 g" | `/inventory:update` |

## More detail

[Fabrication reference](../../plugins/fabrication/README.md): Meshy, printers, slicing, backup and config.

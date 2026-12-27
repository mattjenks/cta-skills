# Fix fragile details

Fur, tufts, claws and thin necks print brittle, snap off or need supports. `blender detail-find` lists them as
numbered spots. You judge each spot. `blender detail-fix` applies the whole list at once and checks its own
result. `references/commands.md` has the command lines. Both commands need Blender 4.5 or later. A very heavy
model can need 8 GB of memory.

## When to run it

- Run it after size, and before color and any cut.
- Run it again for a piece that prints another way up. Give that run its own `--rotate`.

## 1. Recall the stored sizes

Run `recall` and `fact list` for the printer, nozzle and material. Pass each stored size to the find as an
option. A stored size wins over the default. Every default is `assumed` until a print confirms it.

## 2. Find

Run `blender detail-find`. It changes nothing. Give `--rotate` the same turn that `base` will use, because
hanging depends on the print direction.

It draws the spots on five views and draws close-ups of the six largest spots that are not walls.
`metrics.closeups` says which spot each close-up shows. There are at most 60 spots, so one spot can be wide.
`metrics.broad` counts broad overhangs: supports or the print direction handle those. When `metrics.skipped`
names a kind, say that it was not measured.

## 3. Judge each spot

Look at every picture. Read each spot's row in `metrics.spots`: `id`, `kind`, `at`, `size_mm`, `thinnest_mm`,
`stands_mm` and `holds_mm3`. Decide which spots are on a face. Give each spot a fix and a reason. Do this
yourself, without asking about each spot. A listed spot changes nothing until you choose a fix for it. Leave a
sturdy part that is only listed, such as the underside of a nose or a ridge.

| Kind | What it is | Allowed fixes |
|---|---|---|
| `tip` | A thin point that stands off the body | all |
| `hanging` | A small underside that starts in air | flatten, fill, leave, remove |
| `slender` | A thin, long part | thicken, solid, leave, remove |
| `neck` | A narrow place with something heavier beyond it | thicken, solid, leave |
| `wall` | A thin wall of a hollow part | leave |

## 4. Choose the fix

Choose in this order: flatten, fill under, thicken, solid inside, leave.

| `fix` | What it does | Use it for |
|---|---|---|
| `flatten` | Trims the tip so it reads as texture | Fur, tufts, thin edges |
| `fill` | Adds a 45-degree slope under a small overhang, at most 1 mm deep | Hanging fur and edges |
| `thicken` | Grows the part evenly, to at most 3 mm | Fingers, claws, horns |
| `solid` | Keeps the shape and writes a shape that prints at 100 % infill | Hat tips, necks, fingers |
| `leave` | Changes nothing and lists the spot | A spot no fix suits |
| `remove` | Takes the detail off | Only a spot the owner names |

- Use `remove` only on the owner's word. Then add `"owner_asked": true` to that entry.
- A spot that holds something heavier (`holds_mm3` over 1) is thickened or solid inside. It is not cut.
- **On a face the look wins.** Set `"face": true`. Only tips thinner than 0.8 mm are trimmed, and they may stand
  1.2 mm off the body. No fill goes under a face. List what stays weak.
- Add a `keep` ball to protect a part of a wide spot: `{"at": [x, y, z], "radius": 3}`, in mm, at most 20.
  One change still happens in a ball: a loose crumb of at most 1 mm³ is deleted, because it cannot print.

- **On a working part the fit wins.** A clip, latch, hinge, pin, thread or slot has its size for a reason. Never
  flatten, fill or thicken a surface that slides, snaps or mates. A thin arm that must bend stays as thick as it
  is: use `solid` or `leave`. A sharp edge listed as a `tip` on such a part is `leave`.

A spot you do not list is left alone.

## 5. Apply

Run `blender detail-fix` with the same `--input`, the find report as `--plan` and the whole list on stdin. It
writes a new `.blend` under `outputs.blend` and keeps the old one. Paint is kept.

## 6. Read the check

Read `metrics.check.verdict`. A failed check also exits 0 and writes the file, marked. `export`, `cut` and
`repair` refuse that file. Never export it. Say what failed, then run again from the same input with another
list.

| `metrics.check.failures` | Meaning |
|---|---|
| `changed` | The surface moved over 0.1 mm outside the chosen spots; `changed.at` says where |
| `open` | The model is no longer watertight |
| `pieces` | The number of separate pieces changed, or a cavity changed its volume, or one piece was swapped for another |
| `hole` | A new hole goes through the model |
| `loose` | A piece over 1 mm³ came off |

- `metrics.fixed` gives `removed_mm3`, `added_mm3` and `changed` for each spot. `metrics.specks` counts
  deleted crumbs. A `thicken` row also gives `reached_mm`, the middle thickness the spot has now.
- A passed check still allows the surface outside the chosen spots to move up to 0.1 mm.
- When `changed` is false, say plainly that the spot did not change. Never call it fixed.
- A flat face is at least 10 mm² of one plane with 1.2 mm (the tip size) of material behind it, such as a
  joint or a base. Within 1.5 mm of it, a `flatten` cuts only what stands on the face. A claw beside a base,
  or a fur tuft beside a joint, may stay. Say plainly when such a spot did not change.
- `metrics.weak` lists what the find still sees. `was` is the spot number from before.
- A removed thick part leaves a stub of about 0.4 mm. A sharp corner inside a flattened spot may lose about
  0.14 mm. Say so when it applies.

## 7. Show the owner

1. Show the before and after pictures. Each picture has before on the left and after on the right.
   - The five full views are clean: no numbers, rings or spot colors. A painted model shows its paint.
     Use them to judge the look: fur, a face, a sword, an antenna, a thin handle or a clip.
   - The close-ups carry the spot numbers and colors. The `detail-find` pictures carry them on every view.
2. Show one table: spot, fix, reason.
3. Then list every spot that stays weak, with the reason. Name what was not checked, from the report's
   `not_checked`.

Then stop and wait. Export only after the owner says yes.

## 8. Corrections

For "leave the brows" or "flatten 4 more", run `detail-fix` again with the same input and the same find report.
Send the whole new list. Never run a correction on top of the last result.

## Pieces from a cut

On a piece from `blender cut`, use only `flatten` and `leave`. Nothing within 1.5 mm of a cut face changes.

## The solid shape

A `solid` fix writes `outputs.solid`, an STL under `exports/<id>/`, when the check passes.

1. Pass it to `base` as `--solid`. `base` writes the moved copy under `outputs.solid`. When `base` is skipped,
   keep the `detail-fix` STL.
2. After export, hand it to `fabrication:pack` to add it to the project. Use `role` `modifier`, `align` `file`,
   `infill` `100%` and the exported model as `reference`.

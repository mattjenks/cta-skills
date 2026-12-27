# Remix playbook: changing a downloaded 3MF

How the owner changes someone else's model for the Bambu P2S: recolor, resize, split, slot. Written
from earlier remixes (several paint passes, two joint redesigns, one hinge fix). Values from those
prints are `assumed` for new models until a print or test confirms them. Add to this after every
remix.

## Rules

1. **Change only what was asked.** When fixing feedback, touch only the named regions. After each
   pass, show that everything else matches the previous file (a face-by-face color diff outside the
   fixed regions).
2. **Default to the simplest shape that matches the request.** A shelf is a plain rectangle unless
   the owner asks for more. Propose any extra feature (a tab, tenon, key), with its reason, and wait.
3. **Understand how the parts meet before redesigning.** Render the original from the side and from
   behind, with the wall plane. The first slot design assumed the shelf reached the wall; it did not.
4. **Paint whole features, edge to edge.** A plate is one color from groove to groove. No color on the
   neighbouring skin, no slivers of another color inside it, no ragged edges.
5. **Clear old paint completely before repainting a region.** Leftover paint from an earlier pass
   shows up as bleed.
6. **Hand over a closed mesh.** Every split must leave the mesh watertight: zero boundary edges, zero
   non-manifold edges, one body, checked before handover. Bambu Studio's open-edge warning on opening
   the file is the test the owner sees.
7. **Review against the unpainted model.** Every painted render sits beside the same view unpainted,
   including close-ups where colors meet.
8. **Separate plates for single-color parts.** A part in its own color on its own plate costs no swaps.
   Swaps, not size, drive multicolor time.

## Intake

Answer these before any work; ask the owner only for what the files cannot tell.

| Question | Where the answer comes from |
|---|---|
| License: can it be modified, can prints be sold? | 3MF metadata and the model page |
| Printer, nozzle, plate | Stored setup, unless the owner says otherwise |
| Filament per slot: brand, material, color (the filament slug) | The owner's message, checked against the database (`inventory:check`) |
| Color map: which feature gets which color | The owner's message, read back as a table of feature and color; ask about anything ambiguous ("small horns above the brows: gold?") |
| What stays exactly as designed | Ask: "Anything about the look, or how it hangs or stands, that must not change?" |
| Size | A percentage of which file. The designer's file may already be scaled (one was at 155%) |
| Assembly: what touches what, and what touches the wall, table or floor | Renders of the original from the side and back |
| Plates: one, or split single-color parts out | Propose a split when one color is a separate, simple part |

## Order of work

Stop for the owner's review where marked. Each stop shows renders and numbers, never only a description.

1. **Read the original.** Plates, objects, parts, build-item transform, profile, scale. Keep the
   download untouched: work on a copy, and register the original as a `model_3mf` file.
2. **Assembly check.** Render front, side, back and top. Note what is cut, hidden or touching.
3. **Structural proposal (stop).** Splits, slots, extra plates, size, with renders and the
   time and filament effect of each option. Fits: 0.2-0.35 mm clearance a side for a sliding glue fit
   (`assumed`; one slot used 0.24 mm top and bottom and 0.35 mm at the back). A pinless snap hinge
   needs end clearance between the knuckles: 0.05 mm a side bound and had to be filed; 0.55 mm a side
   is on trial and not yet printed (`assumed`). Print a small test coupon when the fit matters
   (`fabrication:fit`).
4. **Geometry edits (not done by this skill).** Exact booleans, then after every cut or split: a
   watertight check, one body, no non-manifold edges. On a painted mesh, a cutting solid can pick up
   paint by accident, and a cut face lined up with a painted face can replace it unpainted. Check paint
   area per color and the swap count after every cut. For a flat cut, use the cut step of
   `fabrication:refine`. After a cut by hand, run its `cut-check` before anything moves the pieces. Both
   work on a repaired mesh, not on the 3MF. For a thin part
   that could break, use the details step of `fabrication:refine`.
5. **Paint (stop).** By region type, below. Send the numbered region sheet for the owner to mark
   before painting anything ambiguous.
6. **Paint review (stop).** Plain-beside-painted renders: front, three-quarter both sides, below, and
   close-ups of every junction (jaw to neck, plate edges, slot edges, hands).
7. **Pack and slice.** Record time, changes and grams per slot. Menu path in Bambu Studio: path not
   confirmed.
8. **Handover.** The file path, a preview image, the size table in mm and inches, time, grams, cost
   and a "check in Bambu Studio" list: open-edge warning, color per slot, plates.
9. **After the owner's hand edits.** If the owner fixes paint in Bambu Studio, ask them to save over
   the print file (or save a copy named `..._hand-edited`) and say which regions changed. Compare the
   edited paint with the delivered paint and record what was missed (a lesson, through
   `fabrication:capture`).
10. **Post for the designer (after the print).** `fabrication:closeout` drafts it. It is not
    repeated here.

## Painting by region type

A Bambu 3MF stores paint per triangle. A triangle takes one color, so a border inside a large triangle
zig-zags unless the mesh is split along it.

| Region | Method that worked | Methods that failed |
|---|---|---|
| Large plates, armor, scales with a sculpted outline | Split the surface into smooth patches (neighbouring faces within 7 degrees), so each plate is one patch. Render the patches with numbers, pick the plates by hand, settle groove faces between plates by a crease watershed, fill grooves between two picked plates | Lasso outline (bled), crease watershed alone (stopped mid-plate), triangle density (spilled onto smooth skin) |
| Spikes and small horns | Height above a heavily smoothed copy of the surface; split the mesh exactly on the line at the base | Painting whole triangles (ragged base, bleed onto skin) |
| Big horns, claws, eyeballs | Crease watershed: seed inside and well outside, let the color edge settle in the deepest groove | Distance from a point (bled past the groove) |
| Teeth in a closed mouth | A band between the gum lines, keeping faces thinner than 1.5 mm by an inward ray | Protrusion (the teeth touch the lip, no free tip) |
| Cut faces hidden after assembly | Base color (no swaps) | Copying the nearest color (streaks on long triangles) |

All of the above is `assumed` for a new model.

## Checks after painting

- Zoom in. Faults show at close zoom that a whole-model render hides: gaps in the eyes and color
  mixing along plate rims. Render each junction close enough that single triangles show.
- Rims: where a plate curves back into the body, every rim face is one color or the other, with no
  alternating strip. Look along the rim, not only face-on.
- Small parts: count them against the model (every tooth, every eye) and list any only partly painted.
- Specks: islands below about 0.15 mm2 take the surrounding color (`assumed`).
- Diff against the previous pass outside the regions being fixed: zero, or explained.
- Area of the accent color and the swap count against the previous pass: bleed shows as extra area.

By hand in Bambu Studio (community advice, not manufacturer documentation; path not confirmed): fill
with edge detection paints a region in one click, and a lower smart-fill angle breaks the model into
smaller regions. Use the triangle or circle brush for detail and gap fill for missed spots. On dense
sculpts, edge detection can fill a single triangle; outline with the brush and fill inside with edge
detection off.

## Multicolor cost

Figures in this section come from one earlier print and are `assumed` for any other.

- Swaps dominate: one plate spent about 8.7 of 19 hours purging, and only 35 of 148 g of accent
  filament ended up in the model.
- Moving a single-color part to its own plate removed all its swaps.
- Not yet tried: flushing into objects' infill or into a sacrificial object. The manufacturer's wiki
  says it needs the prime tower; one forum report saved most of the purge for about 50% more print
  time. Opaque walls are needed so infill color does not show through (`assumed`).
- Batching multicolor prints spreads the swaps over more pieces.

## Numbered region sheet

Words like "plates", "scales" and "bleed" are clear on a picture and ambiguous on a mesh. Send a
numbered region sheet: the unpainted model beside the same view with every candidate region numbered
and tinted, at 3-5 angles. The owner answers with numbers:

```text
Gold: 66, 88, 90, 123, 160 ... (or "all numbered regions on the belly except 263, 295")
Black: 207, 208
Unsure: 244, show closer
```

Paint feedback in one line: "Good: <regions>. Wrong: <numbers>. Rule: <the rule>. Fix only these
regions; change nothing else, and show me a diff of what changed."

## After hand edits and lessons

| Correction seen | Cause | Rule now |
|---|---|---|
| Shelf did not touch the wall | Assumed the board reached it | Assembly check first; simplest joint |
| One color reversed | Color map read loosely | Read the map back as a table, ask about edge cases |
| 9 open edges on opening | Exact splits left T-junctions | Watertight check after every split |
| Plates painted only in the middle | Methods stopped short | Region methods table; exact split at spike bases |
| Odd extrusion on the shelf | A glue tab, never explained | Explain every non-obvious feature |
| Scaled twice | Base file was already at 155% | State what a percentage is of |
| Hinge bound | 0.05 mm end clearance | End clearance for snap hinges (`assumed`) |
| Swaps jumped from 21 to 51 | New cut faces inherited paint | Compare paint area and swaps after each cut |

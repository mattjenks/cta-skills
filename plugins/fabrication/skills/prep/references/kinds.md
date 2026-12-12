# Pre-print checklists

One checklist per print kind. Read only the section for the kind in play. Every item is a question for the
owner or for a later Blender run, never a claim that the model passes. Each item starts `unverified` and
moves to `checked by owner` only on the owner's answer. No code here checks geometry. Every value is `assumed`
until a print or test confirms it.

## lithophane

A surface whose thickness changes how much light passes through. The brief sets the shape, the light and
the mounting. Ask only the groups the brief calls for. Run `recall --topic 'lithophane'` first and say which
values are learned. Mark an unknown "Unknown: smallest test" and name one test: a test strip, a fit coupon,
a short test print or a hang test. Results go to `fabrication:capture` with topic `lithophane`.

Checklist (all items start `unverified`):

Every lithophane:

- Final size: what are the overall width, depth and height in mm after scaling?
- Thickness range: what are the minimum and maximum thickness in mm?
- Viewing side: which side does the viewer see, and where does the light enter?
- Filament: which color? One light color works best.
- Mesh: how will the mesh be made from the image? Unknown: smallest test (test strip).
- Image values (ratio, flip, contrast): Unknown: smallest test (test strip).
- Detail at final size: is the finest image detail wider than the nozzle width?
- Minimum wall: is the thinnest wall at least two line widths (twice the nozzle width)?
- Overhangs and support access: which overhangs need supports, and can a tool reach each one?

Light:

- Which light is used, where does it sit, and how is it held? Read a stored light with `light show`.
- How is the light switched and what battery feeds it?

Light inside a closed shape:

- Socket: does the bore fit the light's record? Unknown: smallest test (fit coupon).
- Vent: is there a vent hole? Unknown: smallest test (short test print).
- Switch reach: can the owner reach the switch from outside?
- Battery: can the owner change the battery from outside?
- Dark area: is the darkest image area away from the socket?

Hanging:

- Hanging: what does it hang from, and can the join hold the weight? Unknown: smallest test (hang test).

Print orientation and plate:

- Plate: which way up does it print, and is the image flipped to match?
- Plate contact: what touches the plate, a brim or a base? Unknown: smallest test (short test print).

Flat panel lit from behind:

- Flat back: only for a panel. Is the back flat so it sits against the light?
- Fit features: does the frame or stand fit the panel with a tolerance?

## relief

A flat surface with raised shapes, viewed from the front.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- Depth: how far does the tallest part rise above the base plate, in mm?
- Undercuts: which shapes are wider at the top than where they join, and how are they supported?
- Base plate: is it thick enough not to warp or flex?
- Thin raised lines: which survive slicing and handling at final size?
- Magnet recess or hanging hole: is there one, and is it hidden and strong enough?

## functional

A print that has to fit, hold or move something real.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- Fit features: list each hole, slot and snap tab with the mating part and its measured size in mm.
- Tolerance: how much clearance does each mating surface have, and is a test fit planned?
- Load direction: does the load run across the layer lines, not along them?
- Magnet recess: if a magnet is used, is the pocket sized for it with a thin cover layer?
- Support on fit surfaces: could a split or new orientation avoid supports there?

## lightbox

A shell that holds a light and shows a lit picture or shape.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- LED pocket: is there a pocket for the light, a cable route and room to reach it?
- Wall opacity: which walls must pass light, and are they thin and light colored enough?
- Light path: can light leak at joins, or fail to reach the picture?
- Fit features: does the lid or back open without breaking thin walls, and do parts fit with a tolerance?
- Color count: how many color changes, and can any be merged?

## toy

A print handled by hands, often small ones; includes an RC car.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- Joints: do pin, hinge and snap sizes fit, and can nothing pinch a finger?
- Small parts: can any part detach and be swallowed?
- Wheels and axles: do wheels spin freely, with bore clearance in mm?
- Thin points: which parts (horns, antennae, tails, spoilers) are thin enough to snap first?
- Magnet recess: if magnets hold parts on, is the pocket closed so a magnet cannot come out?

## fidget

A print with moving parts that must work straight off the bed.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- Clearances: what is the gap in mm between each pair of moving parts?
- No supports in gaps: can everything print without supports inside a gap?
- Sagging overhangs: which overhangs over a gap sag, and is there a shallower angle?
- Fused parts: do any parts touch the plate or each other in the first layer?
- Fit features: which pins and snap ends wear first, and are they thick enough?

## decoration

A print that is shown, not loaded: a figurine, ornament or sign.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- Detail survival: which features are smaller than the nozzle width at final size?
- Color changes: how many per layer range, and can close colors merge?
- Thin protrusions: which horns, wings or antennae break in support removal?
- Mounting: is there a hook, flat foot or magnet recess, hidden and strong?
- Fit features: does any stand or base fit its part with a tolerance?

## remix

A change to someone else's design.

Checklist (all items start `unverified`):

- Final size: what are the overall width, depth and height in mm after scaling?
- Minimum wall: what is the thinnest wall in mm, and is it at least two line widths (twice the nozzle width)?
- Flat base and first layer: does the model sit flat on the plate with enough contact area?
- Overhangs and support access: which overhangs need supports, and can a tool reach each support to remove it?
- License: does the source license allow a remix and sharing it?
- Unchanged parts: which parts must stay as published, and do they still match?
- Original prints: did the original print before the change, per its own notes?
- Fit features: do changed mating parts still fit the unchanged ones, with a tolerance?
- Magnet recess: if added, is the pocket sized and covered?

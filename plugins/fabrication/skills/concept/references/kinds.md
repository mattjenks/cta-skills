# Print kinds

Critique and view rules for each print kind. Read only the section for the kind in play. Every value here
is `assumed` until a print or test confirms it.

## lithophane

A lithophane is a surface whose thickness changes how much light passes through. The brief sets the shape,
the light and the mounting. Apply only the groups below that the brief calls for. Run
`recall --topic 'lithophane'` first and list which values are learned and which are unknown. Mark an
unknown "Unknown: smallest test" and propose one test: a test strip, a fit coupon, a short test print or a
hang test. Results go to `fabrication:capture` with topic `lithophane`.

Every lithophane:

- Shape and size: what is the shape, and how big is it in mm?
- Viewing side: which side does the viewer see, and where does the light enter?
- Thickness range: Unknown: smallest test (test strip). Thin spots glow, thick spots stay dark.
- Finest detail: is it wider than the nozzle width? Detail smaller than that is lost in slicing.
- Filament: which color? One light color works best; many color changes ruin the gradient.
- Mesh: how will the mesh be made from the image? Unknown: smallest test (test strip).
- Image values (ratio, flip, contrast): Unknown: smallest test (test strip).

Light:

- Which light, where does it sit (behind, inside, below) and how is it held?
- How is it switched and what battery feeds it? Read a light from the records with `light show`.

Light inside a closed shape:

- Socket: does the bore fit the light's record? Unknown: smallest test (fit coupon, `fabrication:fit`).
- Vent: is there a vent hole for heat and air? Unknown: smallest test (short test print).
- Switch and battery: can the owner reach both from outside?
- Dark area: is the darkest part of the image away from the socket?

Hanging:

- What does it hang from, and can the socket and its join hold the weight? Never a pass.
  Unknown: smallest test (hang test).

Print orientation and plate:

- Which way up does it print, so must the image be flipped? Unknown: smallest test (short test print).
- What touches the plate? Brim or flat base? Unknown: smallest test (short test print).
- Which parts need supports, and can a tool reach them?

Flat panel lit from behind:

- Only when the brief describes a panel: a flat back sits against the light. A back with relief fails.

View rules:

- One straight-on view of the source image; the front is the viewing side.
- Landmarks: eyes or focal points, the frame edge, the brightest and the darkest area.

## relief

A relief is a flat surface with raised shapes, viewed from the front.

Critique rules:

- Set a depth budget: how far the highest part rises above the base.
- Undercuts (shapes wider at the top than where they join) need supports; call each one out.
- The base plate must be thick enough not to warp or flex.
- Thin raised lines may be lost in slicing or snap in handling.
- Each color change adds a layer pause; count them.

View rules:

- One straight-on view plus one raking-light view to show depth.
- Landmarks: the outline corners, the tallest feature, the deepest recess.

## functional

A functional print has to fit, hold or move something real.

Critique rules:

- List every fit feature (holes, slots, snap tabs) with the mating part and its measured size.
- Check wall thickness against the nozzle width; walls under two line widths are weak.
- State the load direction: layers split along the layer lines, so keep the weak axis away from the load.
- Allow a tolerance for each mating surface, and test-fit before relying on it.
- Prefer a split or a new orientation over supports on a fit surface.

View rules:

- Front, top and one section view with dimensions shown.
- Landmarks: each mounting hole, each mating face, the edge all sizes are measured from.

## lightbox

A lightbox is a shell that holds a light and shows a lit picture or shape.

Critique rules:

- Trace the light path from the LED to the surface the viewer sees.
- Wall opacity: thin light walls glow, thick or dark walls block light; name which walls must pass light.
- There must be a pocket for the LED and a route for its cable, with room to reach it.
- Count the color changes; each adds time and a risk of a misprint.
- A lid or back must open without breaking thin walls.

View rules:

- Front lit, front unlit and one rear view showing the LED pocket.
- Landmarks: the LED pocket, the cable exit, the brightest region, the frame edge.

## toy

A toy is handled by hands, often small ones. This includes an RC car (a radio-controlled car).

Critique rules:

- Joints: check pin, hinge and snap sizes, and that nothing pinches a finger.
- Small parts: anything that could detach must be fixed or too large to swallow.
- Wheels and axles: check axle diameter, wheel bore clearance and that wheels spin without rubbing.
- RC car: note where the motor, battery and receiver sit and how stiff the chassis is under drive load.
- Strength at thin points: horns, antennae, spoilers and tails snap first; thicken or shorten them.
- For a thin part on the finished mesh, `fabrication:refine` finds and fixes it.

View rules:

- Front, back, left, right and top; the front points where the toy drives or faces.
- Landmarks: the eyes or headlights, the wheels, the tail or rear bumper, the tallest point.

## fidget

A fidget has moving parts that must work straight off the bed.

Critique rules:

- Name each moving part and its clearance to its neighbor; print-in-place parts need a gap.
- It must print without supports; supports inside a gap cannot be removed.
- Overhangs over a gap sag; call out each one and a shallower angle as the fix.
- Parts that touch while printing fuse; check the first layer separately.
- Thin pins and snap ends wear out first.

View rules:

- Front and one open or exploded view showing the gaps.
- Landmarks: each moving part, each gap, the face that sits on the bed.

## decoration

A decoration is shown, not loaded: a figurine, ornament or sign.

Critique rules:

- Detail survival: features smaller than the nozzle width at final size are lost; scale or simplify.
- Color changes: count them per layer range and merge areas that are close in color.
- Mounting: a hook, a flat foot, a magnet pocket or a hole; check it is strong and hidden.
- Thin protrusions (horns, wings, antennae) break in support removal; name each with a smallest fix.
- For a thin part on the finished mesh, `fabrication:refine` finds and fixes it.
- Overhangs need supports; say where, and whether a tilt avoids them.

View rules:

- Front, back, left and right, plus the top if the crown matters.
- Landmarks: the face, the tallest feature, the base outline, one asymmetric detail.

## remix

A remix changes someone else's design.

Critique rules:

- License first: read the source license and say whether a remix and a share are allowed.
- Name what must not change: the parts that keep the original's identity or that the license protects.
- List only the parts to change; everything else stays as published.
- Check the original already prints, using its own notes, before judging the change.
- Defer the remix steps to `fabrication:remix`; this skill only critiques and plans views.

View rules:

- Match the original's published views so the change is easy to compare.
- Landmarks: every part that must not change, plus the changed part's attachment point.

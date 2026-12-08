# Print kinds

Critique and view rules for each print kind. Read only the section for the kind in play. Every value here
is `assumed` until a print or test confirms it.

## lithophane

A lithophane is a thin panel whose thickness changes how much light passes through.

Critique rules:

- Name the minimum and maximum thickness; thin spots glow, thick spots stay dark.
- Check there is a backlight plan: a light source behind the panel and a way to hold it.
- The back must be flat so it sits against the light; a back with relief fails.
- Detail smaller than the nozzle width is lost in slicing.
- Prefer one light filament; many color changes ruin the light gradient.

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

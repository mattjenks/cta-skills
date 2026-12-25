# Defaults

Every value is `assumed` until a print or a test confirms it, and every one came from the design for this
skill, not from a measurement. Change one only when the owner gave a measured size.

| Default | Value | Source |
|---|---|---|
| Recess | 6.2 mm diameter by 2.2 mm deep, at the footprint centroid | design default, assumed |
| Margin around the recess | 1.2 mm | design default, assumed |
| Cover above the recess | 1.0 mm | design default, assumed |
| Minimum wall | 0.8 mm | design default, assumed |
| Overhang angle | 45 degrees | design default, assumed |
| Plate contact | at least 30 % of the footprint's bounding area | design default, assumed |
| Blender timeout | 600 s; 1800 s for a cut | design default, assumed |
| Gap at a moving joint | 0.4 mm, 0.1 to 2.0 allowed; half comes off each side | design default, assumed |
| Gap at a fixed cut | 0 mm, 0 to 0.5 allowed | design default, assumed |
| Preview tries for a clean cut | 5 before the best one is shown | design default, assumed |
| Cut check limit | 0.1 mm off the uncut surface fails | design default, assumed |
| Wall beside and behind a cut hole | 1.2 mm and 1.0 mm | design default, assumed |
| Minimum Blender version | 4.2 | design default, assumed |

Units are millimetres everywhere (1 Blender unit is 1 mm) and the STL is exported at scale 1.0.

A recess is refused (exit 2, no file written) when the part is shorter than depth plus cover, or when less
than the margin or the cover would be left. For hardware the owner measured, take the size from
`fabrication:fit`, whose coupon finds the clearance, not from this table.

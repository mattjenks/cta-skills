"""A parametric assembly. `assembly new` copies this file as part.py with KIND set.

Rules for this file:
- KIND is one of: hinge, spring, clip, latch, joint, fastener, other.
- PARAMS lists every number a caller may change: name, unit (mm, deg or count), default, min, max, doc.
  Names match ^[a-z][a-z0-9_]*$.
- build(values) takes a dict of name to number and returns a Part, or a dict of part name to Part.
- Import only build123d and the standard library. Write nothing; the runner exports the parts.
"""
from build123d import Box, Cylinder, Pos

KIND = "other"

PARAMS = [
    {"name": "size", "unit": "mm", "default": 20.0, "min": 5.0, "max": 100.0,
     "doc": "edge length of the block"},
    {"name": "pin_d", "unit": "mm", "default": 4.0, "min": 2.0, "max": 10.0,
     "doc": "diameter of the pin"},
]


def build(values):
    size = values["size"]
    block = Box(size, size, size)
    pin = Pos(0, 0, size / 2) * Cylinder(values["pin_d"] / 2, size / 2)
    return {"block": block, "pin": pin}

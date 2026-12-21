#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Writes a painted 3MF: one mesh, one object, a Bambu Studio `paint_color` per triangle.

Standard library only. Imports no other fab module, so Blender's Python can load it.
"""
from __future__ import annotations

import zipfile
from xml.sax.saxutils import quoteattr

MAX_SLOT = 16

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    '</Types>')
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')


def slot_code(slot: int) -> str | None:
    """The `paint_color` value for a filament slot. Slot 1 is the default and has none."""
    if not isinstance(slot, int) or isinstance(slot, bool) or not 1 <= slot <= MAX_SLOT:
        raise ValueError(f"slot must be 1 to {MAX_SLOT}")
    if slot == 1:
        return None
    if slot == 2:
        return "8"
    return format(slot - 3, "X") + "C"


def write_painted(path: str, vertices: list[tuple[float, float, float]],
                  triangles: list[tuple[int, int, int]], slots: list[int]) -> None:
    if len(slots) != len(triangles):
        raise ValueError("slots needs one entry per triangle")
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n'
           '<model unit="millimeter" xml:lang="en-US" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
           '<resources><object id="1" type="model" name="Model"><mesh><vertices>']
    for x, y, z in vertices:
        out.append(f'<vertex x="{float(x):.6f}" y="{float(y):.6f}" z="{float(z):.6f}"/>')
    out.append("</vertices><triangles>")
    count = len(vertices)
    for (a, b, c), slot in zip(triangles, slots):
        if not all(0 <= int(i) < count for i in (a, b, c)):
            raise ValueError("triangle index out of range")
        code = slot_code(slot)
        extra = f" paint_color={quoteattr(code)}" if code else ""
        out.append(f'<triangle v1="{int(a)}" v2="{int(b)}" v3="{int(c)}"{extra}/>')
    out.append('</triangles></mesh></object></resources>'
               '<build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _RELS)
        zf.writestr("3D/3dmodel.model", "".join(out))

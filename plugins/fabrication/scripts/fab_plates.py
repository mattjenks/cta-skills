"""Pictures of the plates and parts of a project, as RGB PNG files.

The owner approves a change from these pictures, so a part is never dropped: it keeps its own
colors, a face too thin to cover a pixel center is drawn as a line, and a part outside the
picture leaves a mark on the edge. This runs on up to millions of triangles in plain Python, so
the work per triangle and per pixel stays inline.
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from array import array
from pathlib import Path

from fab_db import FabDbError, FabError
from fab_project import MeshData

SIZE = 1000                       # pixels on the longer side
MAX_PIXELS_DRAWN = 500_000_000    # per picture, over every layer
BACKGROUND = (132, 152, 178)      # apart from white and black parts
BED = (148, 168, 192)
BED_EDGE = (44, 52, 68)
DIVIDER = (70, 82, 104)
EDGE_OF_PART = (28, 32, 40)       # one pixel around the parts, for colors near the background
OFF_PICTURE = (230, 20, 20)       # marks a part that is past the edge of the picture
FALLBACK = (255, 0, 255)          # a filament with no usable color
OUTLINES = {"blocker": (255, 140, 0), "modifier": (0, 90, 255),
            "enforcer": (0, 220, 60), "negative": (150, 0, 255)}
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")
_LIGHT = (-0.35, 0.45, 0.82)      # right, up, towards the viewer
_LEVELS = 64
_REACH = 0.5                      # the plate picture grows at most half a bed past a side
_FLUSH = 1e-4                     # mm; a later shape this close behind an earlier one wins
_NONE = float("-inf")


def _rgb(colour: object) -> tuple[int, int, int]:
    if not isinstance(colour, str) or not _COLOUR.fullmatch(colour):
        return FALLBACK
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def _shades(rgb: tuple[int, int, int]) -> list[bytes]:
    """The color at each light level. Dark colors are lifted, so black still has a shape."""
    lift = 80 * (1 - max(rgb) / 255)
    out = []
    for level in range(_LEVELS):
        light = 0.25 + 0.75 * level / (_LEVELS - 1)
        out.append(bytes(min(255, int(c * (0.45 + 0.55 * light) + lift * light)) for c in rgb))
    return out


def _palette(shape: dict) -> list[list[bytes]]:
    """Shades by slot; slot 0 is the part's own filament."""
    colours = shape.get("colours") or []
    own = shape.get("own", 1)
    fallback = _shades(FALLBACK)
    table = [fallback] * 256
    for number, colour in enumerate(colours[:255], 1):
        table[number] = _shades(_rgb(colour))
    table[0] = table[own] if 0 < own < 256 else fallback
    return table


def _world(shape: dict) -> tuple[array, array, array]:
    """The x, y and z of every vertex, after the part's transform."""
    v = shape["mesh"].vertices
    m = shape["transform"]
    x, y, z = v[0::3], v[1::3], v[2::3]
    return tuple(array("d", [a * m[k] + b * m[k + 3] + c * m[k + 6] + m[k + 9]
                             for a, b, c in zip(x, y, z)]) for k in range(3))


def _extent(worlds: list[tuple]) -> list[tuple[float, float]]:
    """(lowest, highest) on each axis over the parts that have vertices."""
    found = [w for w in worlds if w[0]]
    if not found:
        return [(0.0, 0.0)] * 3
    return [(min(min(w[k]) for w in found), max(max(w[k]) for w in found)) for k in range(3)]


class _Canvas:
    def __init__(self, width: int, height: int, work: list[int] | None = None):
        self.width, self.height = width, height
        self.work = [0] if work is None else work   # covered pixels, shared by the layers
        self.rgb = bytearray(bytes(BACKGROUND) * (width * height))
        self.depth = [_NONE] * (width * height)

    def spend(self, pixels: int) -> None:
        self.work[0] += pixels
        if self.work[0] > MAX_PIXELS_DRAWN:
            raise FabError("the parts overlap too much to picture")

    def rect(self, x0: int, y0: int, x1: int, y1: int, colour: tuple) -> None:
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, self.width), min(y1, self.height)
        if x1 > x0:
            row = bytes(colour) * (x1 - x0)
            for y in range(y0, y1):
                at = 3 * (y * self.width + x0)
                self.rgb[at:at + len(row)] = row

    def png(self) -> bytes:
        stride = 3 * self.width
        raw = b"".join(b"\0" + self.rgb[y * stride:(y + 1) * stride] for y in range(self.height))

        def chunk(kind: bytes, body: bytes) -> bytes:
            return (struct.pack(">I", len(body)) + kind + body
                    + struct.pack(">I", zlib.crc32(kind + body)))

        head = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def _line(canvas: _Canvas, a: tuple, b: tuple, colour: bytes, behind: float) -> None:
    """A one pixel line from (x, y, depth) to (x, y, depth), `behind` farther than that."""
    width, height, rgb, depth = canvas.width, canvas.height, canvas.rgb, canvas.depth
    low, high = 0.0, 1.0   # the piece of the line that is inside the canvas
    for start, delta, size in ((a[0], b[0] - a[0], width), (a[1], b[1] - a[1], height)):
        if delta:
            first, last = sorted(((0 - start) / delta, (size - start) / delta))
            low, high = max(low, first), min(high, last)
        elif not 0 <= start < size:
            return
    if low > high:
        return
    steps = int((high - low) * max(abs(b[0] - a[0]), abs(b[1] - a[1]))) + 1
    canvas.spend(steps)
    for step in range(steps + 1):
        t = low + (high - low) * step / steps
        x, y = int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t)
        if 0 <= x < width and 0 <= y < height:
            i = y * width + x
            d = a[2] + (b[2] - a[2]) * t - behind
            if d > depth[i]:
                depth[i] = d
                rgb[3 * i:3 * i + 3] = colour


def _raster(canvas: _Canvas, mesh: MeshData, us: list, vs: list, ds: list,
            palette: list) -> None:
    """Draw the triangles with a z-buffer. us and vs are pixels, ds grows towards the viewer."""
    width, height, rgb, depth = canvas.width, canvas.height, canvas.rgb, canvas.depth
    lu, lv, ld = _LIGHT
    top = _LEVELS - 1
    sqrt, ceil = math.sqrt, math.ceil
    corners = iter(mesh.triangles)
    drawn = 0   # covered pixels not yet counted on the canvas
    limit = MAX_PIXELS_DRAWN - canvas.work[0]
    for a, b, c, slot in zip(corners, corners, corners, mesh.slots):
        ax, bx, cx = us[a], us[b], us[c]
        ay, by, cy = vs[a], vs[b], vs[c]
        x0 = x1 = ax
        if bx < x0:
            x0 = bx
        elif bx > x1:
            x1 = bx
        if cx < x0:
            x0 = cx
        elif cx > x1:
            x1 = cx
        y0 = y1 = ay
        if by < y0:
            y0 = by
        elif by > y1:
            y1 = by
        if cy < y0:
            y0 = cy
        elif cy > y1:
            y1 = cy
        if x1 < 0 or y1 < 0 or x0 >= width or y0 >= height:
            continue
        small = x1 - x0 < 1.0 and y1 - y0 < 1.0
        if small:   # one pixel, so test the depth before any more work
            x = int((ax + bx + cx) / 3)
            y = int((ay + by + cy) / 3)
            if not (0 <= x < width and 0 <= y < height):
                continue
            i = y * width + x
            z = (ds[a] + ds[b] + ds[c]) / 3
            drawn += 1
            if z <= depth[i]:
                continue
        az = ds[a]
        ux, uy, uz = bx - ax, by - ay, ds[b] - az
        wx, wy, wz = cx - ax, cy - ay, ds[c] - az
        # The normal in (right, up, viewer); pixel rows grow downwards.
        nx = uz * wy - uy * wz
        ny = uz * wx - ux * wz
        nz = uy * wx - ux * wy
        if nz < 0:   # towards the viewer, whichever way the face is wound or mirrored
            nx, ny, nz = -nx, -ny, -nz
        length = sqrt(nx * nx + ny * ny + nz * nz)
        light = (nx * lu + ny * lv + nz * ld) / length if length else ld
        shade = palette[slot][int(light * top) if light > 0 else 0]
        if small:
            depth[i] = z
            rgb[3 * i:3 * i + 3] = shade
            continue

        covered = False
        area = ux * wy - uy * wx
        if area:
            step_x = (uz * wy - wz * uy) / area
            step_y = (wz * ux - uz * wx) / area
            (px, py), (qx, qy), (rx, ry) = sorted(((ax, ay), (bx, by), (cx, cy)),
                                                  key=lambda p: p[1])
            first, last = ceil(py - 0.5), ceil(ry - 0.5)
            for y in range(first if first > 0 else 0, last if last < height else height):
                centre = y + 0.5
                left = px + (rx - px) * (centre - py) / (ry - py)
                if centre < qy:
                    right = px + (qx - px) * (centre - py) / (qy - py)
                else:
                    right = qx + (rx - qx) * (centre - qy) / (ry - qy) if ry > qy else qx
                if right < left:
                    left, right = right, left
                start, stop = ceil(left - 0.5), ceil(right - 0.5)
                if start < 0:
                    start = 0
                if stop > width:
                    stop = width
                if start >= stop:
                    continue
                covered = True
                drawn += stop - start
                z = az + (start + 0.5 - ax) * step_x + (centre - ay) * step_y
                row = y * width
                for i in range(row + start, row + stop):
                    if z > depth[i]:
                        depth[i] = z
                        rgb[3 * i:3 * i + 3] = shade
                    z += step_x
        if drawn > limit:
            break
        if not covered:   # thinner than a pixel, or seen edge on: keep its longest side
            points = ((ax, ay, az), (bx, by, ds[b]), (cx, cy, ds[c]))
            ends = max(((points[0], points[1]), (points[1], points[2]), (points[2], points[0])),
                       key=lambda e: (e[0][0] - e[1][0]) ** 2 + (e[0][1] - e[1][1]) ** 2)
            _line(canvas, *ends, shade, 0.01 if abs(nz) <= 0.01 * length else 0.0)


    canvas.spend(drawn)


def _over(canvas: _Canvas, shape: dict, us: list, vs: list, ds: list, slack: float) -> None:
    """Draw a later shape: where it is within `slack` behind what is there, it wins."""
    width, depth = canvas.width, canvas.depth
    x0, x1 = max(int(min(us)) - 1, 0), min(int(max(us)) + 2, width)
    rows = range(max(int(min(vs)) - 1, 0), min(int(max(vs)) + 2, canvas.height))
    if x0 >= x1:
        return
    before = []
    for y in rows:
        at = slice(y * width + x0, y * width + x1)
        before.append((at, depth[at]))
        depth[at] = [d - slack for d in depth[at]]
    _raster(canvas, shape["mesh"], us, vs, ds, _palette(shape))
    for at, old in before:   # untouched pixels get their depth back
        depth[at] = map(max, depth[at], old)


def _ring(canvas: _Canvas, mask: _Canvas, colour: tuple, thick: int) -> None:
    """Color the pixels within `thick` of what `mask` covers, outside it."""
    width, height = canvas.width, canvas.height
    covered = mask.depth
    whole = (1 << 8 * width) - 1
    rows = [int.from_bytes(bytes([d != _NONE for d in covered[y * width:(y + 1) * width]]), "big")
            for y in range(height)]
    grown = rows
    for _ in range(thick):
        grown = [(row | row << 8 | row >> 8 | (grown[y - 1] if y else 0)
                  | (grown[y + 1] if y + 1 < height else 0)) & whole
                 for y, row in enumerate(grown)]
    pixel = bytes(colour)
    for y in range(height):
        edge = grown[y] & ~rows[y]
        if not edge:
            continue
        flags = edge.to_bytes(width, "big")
        x = flags.find(1)
        while x >= 0:
            i = y * width + x
            canvas.rgb[3 * i:3 * i + 3] = pixel
            x = flags.find(1, x + 1)


def _draw(canvas: _Canvas, views: list[tuple], scale: float) -> None:
    """Draw (shape, us, vs, ds) lists: the parts in their colors, then the other roles as lines."""
    masks: dict[str, _Canvas] = {}
    for shape, us, vs, ds in views:
        role = shape.get("role", "part")
        if role in OUTLINES:
            if role not in masks:
                masks[role] = _Canvas(canvas.width, canvas.height, canvas.work)
            _raster(masks[role], shape["mesh"], us, vs, ds, _palette(shape))
    parts = [view for view in views if view[0].get("role", "part") not in OUTLINES]
    for number, (shape, us, vs, ds) in enumerate(parts):
        if number:
            _over(canvas, shape, us, vs, ds, _FLUSH * scale)
        else:
            _raster(canvas, shape["mesh"], us, vs, ds, _palette(shape))
    _ring(canvas, canvas, EDGE_OF_PART, 1)
    for role, colour in OUTLINES.items():
        if role in masks:
            # a dark casing keeps the line readable on a part of the same color
            _ring(canvas, masks[role], EDGE_OF_PART, 3)
            _ring(canvas, masks[role], colour, 2)


def _save(canvas: _Canvas, out: Path) -> None:
    data = canvas.png()
    out = Path(out)
    try:
        fh = out.open("xb")
    except FileExistsError:
        raise FabError(f"the picture {out.name} is already there") from None
    except OSError as exc:
        raise FabDbError(f"the picture cannot be written: {exc.strerror}") from exc
    try:
        with fh:
            fh.write(data)
    except OSError as exc:
        out.unlink(missing_ok=True)
        raise FabDbError(f"the picture cannot be written: {exc.strerror}") from exc


def plate_picture(shapes: list[dict], bed: tuple[float, float], out: Path) -> None:
    """One plate from above: x right, y up. Transforms are in plate coordinates."""
    worlds = [_world(s) for s in shapes]
    near = [w for w in worlds if w[0] and all(
        max(w[k]) >= -_REACH * size and min(w[k]) <= (1 + _REACH) * size
        for k, size in enumerate(bed))]
    frame = []   # (lowest, highest) on x and y: the bed, grown to the parts within reach
    for size, (low, high) in zip(bed, _extent(near)):
        frame.append((max(min(0.0, low), -_REACH * size),
                      min(max(size, high), (1 + _REACH) * size)))
    margin = 0.02 * max(high - low for low, high in frame)
    (left, right), (bottom, upper) = [(low - margin, high + margin) for low, high in frame]
    scale = SIZE / max(right - left, upper - bottom)
    canvas = _Canvas(max(1, round((right - left) * scale)), max(1, round((upper - bottom) * scale)))

    bx0, bx1 = round(-left * scale), round((bed[0] - left) * scale)
    by0, by1 = round((upper - bed[1]) * scale), round(upper * scale)
    edges = ((bx0 - 1, by0 - 1, bx1 + 1, by0 + 1), (bx0 - 1, by1 - 1, bx1 + 1, by1 + 1),
             (bx0 - 1, by0 - 1, bx0 + 1, by1 + 1), (bx1 - 1, by0 - 1, bx1 + 1, by1 + 1))
    canvas.rect(bx0, by0, bx1, by1, BED)
    for edge in edges:
        canvas.rect(*edge, BED_EDGE)

    views, lost = [], []
    for shape, (x, y, z) in zip(shapes, worlds):
        if not x:
            continue
        views.append((shape, [(a - left) * scale for a in x], [(upper - b) * scale for b in y],
                      [c * scale for c in z]))
        if min(x) < left or max(x) > right or min(y) < bottom or max(y) > upper:
            lost.append(((min(x) + max(x)) / 2, (min(y) + max(y)) / 2))
    _draw(canvas, views, scale)

    # The bed edge stays readable across a part: a thin dashed line over it.
    for at in range(bx0, bx1, 12):
        canvas.rect(at, by0, min(at + 4, bx1), by0 + 1, BED_EDGE)
        canvas.rect(at, by1 - 1, min(at + 4, bx1), by1, BED_EDGE)
    for at in range(by0, by1, 12):
        canvas.rect(bx0, at, bx0 + 1, min(at + 4, by1), BED_EDGE)
        canvas.rect(bx1 - 1, at, bx1, min(at + 4, by1), BED_EDGE)
    for x, y in lost:
        px = min(max(int((x - left) * scale), 8), canvas.width - 9)
        py = min(max(int((upper - y) * scale), 8), canvas.height - 9)
        if not (left <= x <= right and bottom <= y <= upper):
            canvas.rect(px - 8, py - 8, px + 8, py + 8, OFF_PICTURE)
    _save(canvas, out)


def pair_picture(old: list[dict], new: list[dict], out: Path) -> None:
    """Old left, new right; from above in the top row, from the front below. One scale."""
    sides = [(shapes, [_world(s) for s in shapes]) for shapes in (old, new)]
    # One frame for both sides, so a part that moved or lifted shows it.
    extent = _extent([w for _, worlds in sides for w in worlds])
    wide, deep, tall = (high - low for low, high in extent)
    pad = 0.04 * max(wide, deep, tall) or 1.0
    column, upper, lower = wide + 2 * pad, deep + 2 * pad, tall + 2 * pad
    scale = SIZE / max(2 * column, upper + lower)
    canvas = _Canvas(max(2, round(2 * column * scale)), max(2, round((upper + lower) * scale)))
    mid_x, mid_y = ((low + high) / 2 for low, high in extent[:2])
    low_z = extent[2][0]
    floor = (upper + lower - pad) * scale   # both front views stand on one line

    views = []
    for side, (shapes, worlds) in enumerate(sides):
        across = (side + 0.5) * column * scale
        for shape, (x, y, z) in zip(shapes, worlds):
            if not x:
                continue
            us = [across + (a - mid_x) * scale for a in x]
            # from above: y up, higher z is nearer
            views.append((shape, us, [upper / 2 * scale - (b - mid_y) * scale for b in y],
                          [c * scale for c in z]))
            # from the front: z up, lower y is nearer
            views.append((shape, us, [floor - (c - low_z) * scale for c in z],
                          [-b * scale for b in y]))
    _draw(canvas, views, scale)
    middle, row = canvas.width // 2, round(upper * scale)
    canvas.rect(middle - 1, 0, middle + 1, canvas.height, DIVIDER)
    canvas.rect(0, row - 1, canvas.width, row + 1, DIVIDER)
    _save(canvas, out)

"""STL reader and printability checks. Standard library only; units are mm."""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from typing import NamedTuple

from fab_db import FabError

MAX_TRIANGLES = 2_000_000
MAX_ASCII_BYTES = 200 * 1024 * 1024

Vec = tuple[float, float, float]


class Mesh(NamedTuple):
    vertices: list[tuple[float, float, float]]
    faces: list[tuple[int, int, int]]


_VERTEX = re.compile(r"\bvertex\s+(\S+)\s+(\S+)\s+(\S+)", re.IGNORECASE)


def _weld(triangles) -> Mesh:
    vertices: list[Vec] = []
    index: dict[Vec, int] = {}
    faces: list[tuple[int, int, int]] = []
    for tri in triangles:
        ids = []
        for p in tri:
            for c in p:
                if not math.isfinite(c):
                    raise FabError("STL has a coordinate that is not a finite number")
            key = (round(p[0], 6) + 0.0, round(p[1], 6) + 0.0, round(p[2], 6) + 0.0)
            i = index.get(key)
            if i is None:
                i = index[key] = len(vertices)
                vertices.append(key)
            ids.append(i)
        faces.append((ids[0], ids[1], ids[2]))
    return Mesh(vertices, faces)


def _read_binary(data: bytes, n: int) -> Mesh:
    body = memoryview(data)[84:]
    tris = []
    for rec in struct.iter_unpack("<12fH", body):
        tris.append((rec[3:6], rec[6:9], rec[9:12]))
    return _weld(tris)


def _read_ascii(data: bytes) -> Mesh:
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise FabError("not an STL file: neither binary nor ASCII STL") from None
    if not text.lstrip().lower().startswith("solid"):
        raise FabError("not an STL file: neither binary nor ASCII STL")
    points = []
    for m in _VERTEX.finditer(text):
        try:
            points.append(tuple(float(g) for g in m.groups()))
        except ValueError:
            raise FabError("STL has a coordinate that is not a number") from None
    if not points or len(points) % 3:
        raise FabError("STL is empty or truncated")
    if len(points) // 3 > MAX_TRIANGLES:
        raise FabError(f"STL has more than {MAX_TRIANGLES} triangles")
    return _weld(zip(points[0::3], points[1::3], points[2::3]))


def read_stl(path: Path) -> Mesh:
    path = Path(path)
    if not path.is_file():
        raise FabError(f"{path} is not a regular file")
    size = path.stat().st_size
    if size == 0:
        raise FabError(f"{path} is empty")
    if size > max(84 + 50 * MAX_TRIANGLES, MAX_ASCII_BYTES):
        raise FabError(f"{path} is too large to read")
    data = path.read_bytes()
    if size >= 84:
        (n,) = struct.unpack_from("<I", data, 80)
        if 84 + 50 * n == size:
            if n == 0:
                raise FabError("STL has no triangles")
            if n > MAX_TRIANGLES:
                raise FabError(f"STL has more than {MAX_TRIANGLES} triangles")
            return _read_binary(data, n)
    if size > MAX_ASCII_BYTES:
        raise FabError(f"{path} is too large to read")
    return _read_ascii(data)


def write_stl(path: Path, mesh: Mesh) -> None:
    out = bytearray(80) + struct.pack("<I", len(mesh.faces))
    for a, b, c in mesh.faces:
        out += struct.pack("<12fH", 0, 0, 0, *mesh.vertices[a], *mesh.vertices[b], *mesh.vertices[c], 0)
    Path(path).write_bytes(bytes(out))


def bounds(mesh: Mesh):
    xs, ys, zs = zip(*mesh.vertices)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _edge_counts(mesh: Mesh) -> dict[tuple[int, int], int]:
    counts: dict[tuple[int, int], int] = {}
    for a, b, c in mesh.faces:
        for u, v in ((a, b), (b, c), (c, a)):
            if u == v:
                continue
            key = (u, v) if u < v else (v, u)
            counts[key] = counts.get(key, 0) + 1
    return counts


def check_watertight(mesh: Mesh) -> dict:
    n = sum(1 for k in _edge_counts(mesh).values() if k == 1)
    return {"verdict": "pass" if n == 0 else "fail", "boundary_edges": n}


def check_manifold(mesh: Mesh) -> dict:
    n = sum(1 for k in _edge_counts(mesh).values() if k > 2)
    return {"verdict": "pass" if n == 0 else "fail", "non_manifold_edges": n}


def check_dimensions(mesh: Mesh, target) -> dict:
    lo, hi = bounds(mesh)
    size = [round(h - l, 6) for l, h in zip(lo, hi)]
    if target is None:
        return {"verdict": "not_checked", "size_mm": size, "target_mm": None}
    ok = all(abs(s - t) <= max(0.2, 0.01 * t) for s, t in zip(size, target))
    return {"verdict": "pass" if ok else "fail", "size_mm": size, "target_mm": list(target)}


def _normal_area(mesh: Mesh, face):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (mesh.vertices[i] for i in face)
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length == 0:
        return (0.0, 0.0, 0.0), 0.0
    return (nx / length, ny / length, nz / length), length / 2


def _contact_faces(mesh: Mesh):
    """Yield (face, area) for faces on the plate: within 0.01 mm of min z, facing down."""
    min_z = bounds(mesh)[0][2]
    for face in mesh.faces:
        if all(mesh.vertices[i][2] - min_z <= 0.01 for i in face):
            n, area = _normal_area(mesh, face)
            if n[2] < -0.99:
                yield face, area


BRIM_NOTE = "brim width and hold are learned by a test print; this check reads the STL, not the slice"


def check_plate_contact(mesh: Mesh, min_share: float = 0.30, plate: str = "flat") -> dict:
    lo, hi = bounds(mesh)
    footprint = (hi[0] - lo[0]) * (hi[1] - lo[1])
    contact = sum(a for _, a in _contact_faces(mesh))
    share = contact / footprint if footprint > 0 else 0.0
    passed = contact > 0 if plate == "brim" else share >= min_share
    result = {
        "verdict": "pass" if passed else "fail",
        "contact_mm2": contact,
        "footprint_mm2": footprint,
        "share": share,
        "plate": plate,
    }
    if plate == "brim":
        result["note"] = BRIM_NOTE
    return result


def check_overhangs(mesh: Mesh, angle_deg: float = 45.0, max_share: float = 0.10) -> dict:
    contact = {f for f, _ in _contact_faces(mesh)}
    limit = -math.cos(math.radians(angle_deg))
    total = over = 0.0
    for face in mesh.faces:
        n, area = _normal_area(mesh, face)
        total += area
        if n[2] < limit and face not in contact:
            over += area
    share = over / total if total > 0 else 0.0
    return {
        "verdict": "pass" if share <= max_share else "fail",
        "overhang_mm2": over,
        "total_mm2": total,
        "share": share,
    }


def footprint_centroid(mesh: Mesh) -> tuple[float, float]:
    sx = sy = total = 0.0
    for face, area in _contact_faces(mesh):
        pts = [mesh.vertices[i] for i in face]
        sx += area * sum(p[0] for p in pts) / 3
        sy += area * sum(p[1] for p in pts) / 3
        total += area
    if total == 0:
        lo, hi = bounds(mesh)
        return ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
    return (sx / total, sy / total)


_JITTER = ((1.0e-4, 0.7e-4), (-0.6e-4, 1.1e-4), (0.3e-4, -1.3e-4))


def _crossings(mesh: Mesh, x: float, y: float, z: float) -> int:
    """Triangles crossed by a +Z ray from (x, y, z) (Moller-Trumbore)."""
    count = 0
    verts = mesh.vertices
    for face in mesh.faces:
        p0, p1, p2 = verts[face[0]], verts[face[1]], verts[face[2]]
        if x < min(p0[0], p1[0], p2[0]) or x > max(p0[0], p1[0], p2[0]):
            continue
        if y < min(p0[1], p1[1], p2[1]) or y > max(p0[1], p1[1], p2[1]):
            continue
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        # direction d = (0, 0, 1): h = d x e2
        h = (-e2[1], e2[0], 0.0)
        a = e1[0] * h[0] + e1[1] * h[1]
        if abs(a) < 1e-12:
            continue
        f = 1.0 / a
        s = (x - p0[0], y - p0[1], z - p0[2])
        u = f * (s[0] * h[0] + s[1] * h[1])
        if u < 0.0 or u > 1.0:
            continue
        q = (
            s[1] * e1[2] - s[2] * e1[1],
            s[2] * e1[0] - s[0] * e1[2],
            s[0] * e1[1] - s[1] * e1[0],
        )
        v = f * q[2]
        if v < 0.0 or u + v > 1.0:
            continue
        t = f * (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2])
        if t > 1e-9:
            count += 1
    return count


def inside(mesh: Mesh, point: Vec) -> bool:
    x, y, z = point
    votes = sum(_crossings(mesh, x + dx, y + dy, z) % 2 for dx, dy in _JITTER)
    return votes >= 2


def check_recess(
    mesh: Mesh,
    diameter: float,
    depth: float,
    x: float,
    y: float,
    margin: float = 1.2,
    cover: float = 1.0,
) -> dict:
    z0 = bounds(mesh)[0][2]
    mid = z0 + depth / 2

    pocket = [(x, y)] + [
        (x + 0.35 * diameter * math.cos(k * math.pi / 2), y + 0.35 * diameter * math.sin(k * math.pi / 2))
        for k in range(4)
    ]
    empty = not any(inside(mesh, (px, py, mid)) for px, py in pocket)

    r = diameter / 2 + margin / 2
    # Offset by 22.5 degrees so no probe lands on a square pocket's corner direction.
    ring = [
        (x + r * math.cos(math.radians(22.5 + 45 * k)), y + r * math.sin(math.radians(22.5 + 45 * k)))
        for k in range(8)
    ]
    ring_solid = all(inside(mesh, (px, py, mid)) for px, py in ring)

    cover_solid = inside(mesh, (x, y, z0 + depth + cover / 2))
    ok = empty and ring_solid and cover_solid
    return {
        "verdict": "pass" if ok else "fail",
        "empty": empty,
        "ring_solid": ring_solid,
        "cover_solid": cover_solid,
        "x": x,
        "y": y,
    }

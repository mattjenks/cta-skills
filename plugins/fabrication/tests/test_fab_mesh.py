import math
import struct

import pytest

import fab_mesh
from fab_db import FabError
from fab_mesh import Mesh


def _build(tris):
    verts, index, faces = [], {}, []
    for tri in tris:
        ids = []
        for p in tri:
            key = tuple(round(c, 6) for c in p)
            if key not in index:
                index[key] = len(verts)
                verts.append(key)
            ids.append(index[key])
        faces.append(tuple(ids))
    return Mesh(verts, faces)


def _box_tris(x0, y0, z0, x1, y1, z1):
    a, b, c, d = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
    e, f, g, h = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
    quads = [
        (a, d, c, b),  # bottom, normal -z
        (e, f, g, h),  # top, normal +z
        (a, b, f, e),  # front, normal -y
        (b, c, g, f),  # right, normal +x
        (c, d, h, g),  # back, normal +y
        (d, a, e, h),  # left, normal -x
    ]
    tris = []
    for q0, q1, q2, q3 in quads:
        tris.append((q0, q1, q2))
        tris.append((q0, q2, q3))
    return tris


def cube(size, origin=(0, 0, 0)):
    ox, oy, oz = origin
    return _build(_box_tris(ox, oy, oz, ox + size, oy + size, oz + size))


def drop_face(mesh, i):
    return Mesh(list(mesh.vertices), [f for k, f in enumerate(mesh.faces) if k != i])


def jitter_vertex(mesh, i, d):
    """Move one corner of triangle i by d mm in x, for that triangle only."""
    verts = list(mesh.vertices)
    faces = list(mesh.faces)
    x, y, z = verts[faces[i][0]]
    verts.append((x + d, y, z))
    faces[i] = (len(verts) - 1, faces[i][1], faces[i][2])
    return Mesh(verts, faces)


def cube_with_recess(size=20, d=6.2, depth=2.2):
    lo, hi = size / 2 - d / 2, size / 2 + d / 2
    boxes = [
        (0, 0, 0, size, lo, depth),
        (0, hi, 0, size, size, depth),
        (0, lo, 0, lo, hi, depth),
        (hi, lo, 0, size, hi, depth),
    ]
    if depth < size:
        boxes.append((0, 0, depth, size, size, size))
    tris = []
    for box in boxes:
        tris.extend(_box_tris(*box))
    return _build(tris)


def rotate_x(mesh, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return Mesh([(x, y * c - z * s, y * s + z * c) for x, y, z in mesh.vertices], mesh.faces)


def ascii_stl(mesh):
    out = ["solid t"]
    for a, b, c in mesh.faces:
        out.append("facet normal 0 0 0\n outer loop")
        for i in (a, b, c):
            out.append("  vertex %r %r %r" % tuple(mesh.vertices[i]))
        out.append(" endloop\nendfacet")
    out.append("endsolid t")
    return "\n".join(out) + "\n"


def test_cube_is_watertight_and_manifold():
    m = cube(20)
    assert fab_mesh.check_watertight(m)["verdict"] == "pass"
    assert fab_mesh.check_watertight(m)["boundary_edges"] == 0
    assert fab_mesh.check_manifold(m)["verdict"] == "pass"


def test_missing_face_fails_watertight():
    r = fab_mesh.check_watertight(drop_face(cube(20), 0))
    assert r["boundary_edges"] == 3
    assert r["verdict"] == "fail"


def test_near_coincident_vertices_fail_watertight():
    r = fab_mesh.check_watertight(jitter_vertex(cube(20), 0, 1e-3))
    assert r["verdict"] == "fail"


def test_binary_and_ascii_round_trip(tmp_path):
    binary = tmp_path / "b.stl"
    fab_mesh.write_stl(binary, cube(20))
    m = fab_mesh.read_stl(binary)
    assert len(m.faces) == 12 and len(m.vertices) == 8
    text = tmp_path / "a.stl"
    text.write_text(ascii_stl(cube(20)))
    m2 = fab_mesh.read_stl(text)
    assert len(m2.faces) == 12 and len(m2.vertices) == 8


def test_binary_starting_with_solid_is_still_binary(tmp_path):
    p = tmp_path / "s.stl"
    fab_mesh.write_stl(p, cube(20))
    data = bytearray(p.read_bytes())
    data[0:5] = b"solid"
    p.write_bytes(bytes(data))
    assert len(fab_mesh.read_stl(p).faces) == 12


def _binary(tris):
    out = bytearray(80) + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12fH", 0, 0, 0, *t[0], *t[1], *t[2], 0)
    return bytes(out)


def _bad_cases():
    good = _binary([((0, 0, 0), (1, 0, 0), (0, 1, 0))])
    return {
        "empty": b"",
        "truncated": good[:-10],
        "header_lies": bytes(80) + struct.pack("<I", 1000) + good[84:] * 2,
        "hello": b"hello",
        "ascii_nan": b"solid t\nfacet normal 0 0 0\nouter loop\nvertex nan nan nan\n"
        b"vertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n",
        "binary_inf": _binary([((0, 0, 0), (float("inf"), 0, 0), (0, 1, 0))]),
        "zero_triangles": _binary([]),
    }


@pytest.mark.parametrize("name", list(_bad_cases()))
def test_bad_files_raise(tmp_path, name):
    p = tmp_path / "x.stl"
    p.write_bytes(_bad_cases()[name])
    with pytest.raises(FabError):
        fab_mesh.read_stl(p)


def test_directory_raises(tmp_path):
    d = tmp_path / "x.stl"
    d.mkdir()
    with pytest.raises(FabError):
        fab_mesh.read_stl(d)


def test_too_many_triangles_raises(tmp_path, monkeypatch):
    p = tmp_path / "x.stl"
    fab_mesh.write_stl(p, cube(20))
    monkeypatch.setattr(fab_mesh, "MAX_TRIANGLES", 5)
    with pytest.raises(FabError):
        fab_mesh.read_stl(p)


def test_dimensions():
    m = cube(20)
    assert fab_mesh.check_dimensions(m, (20, 20, 20))["verdict"] == "pass"
    assert fab_mesh.check_dimensions(m, (20, 20, 25))["verdict"] == "fail"
    assert fab_mesh.check_dimensions(m, None)["verdict"] == "not_checked"


def test_plate_contact_cube_full_share():
    r = fab_mesh.check_plate_contact(cube(20))
    assert r["share"] == pytest.approx(1.0)
    assert r["verdict"] == "pass"
    assert fab_mesh.check_plate_contact(rotate_x(cube(20), 45))["verdict"] == "fail"


def test_overhangs():
    r = fab_mesh.check_overhangs(cube(20))
    assert r["share"] == 0.0 and r["verdict"] == "pass"
    t = _build(_box_tris(8, 0, 0, 12, 20, 10) + _box_tris(0, 0, 10, 20, 20, 20))
    r = fab_mesh.check_overhangs(t)
    assert r["verdict"] == "fail" and r["share"] > 0.10


def test_inside():
    m = cube(20)
    assert fab_mesh.inside(m, (10, 10, 10)) is True
    assert fab_mesh.inside(m, (30, 10, 10)) is False


def test_recess_present_passes():
    r = fab_mesh.check_recess(cube_with_recess(), 6.2, 2.2, 10, 10)
    assert r["verdict"] == "pass"
    assert r["empty"] and r["ring_solid"] and r["cover_solid"]


def test_footprint_centroid_of_recess_part():
    cx, cy = fab_mesh.footprint_centroid(cube_with_recess())
    assert (cx, cy) == (pytest.approx(10), pytest.approx(10))


def test_recess_missing_fails():
    r = fab_mesh.check_recess(cube(20), 6.2, 2.2, 10, 10)
    assert r["empty"] is False and r["verdict"] == "fail"


def test_recess_through_hole_fails():
    r = fab_mesh.check_recess(cube_with_recess(depth=20), 6.2, 20, 10, 10)
    assert r["cover_solid"] is False
    assert r["verdict"] == "fail"


def test_plate_contact_plate_field():
    assert fab_mesh.check_plate_contact(cube(20))["plate"] == "flat"
    r = fab_mesh.check_plate_contact(rotate_x(cube(20), 45), plate="brim")
    assert r["plate"] == "brim" and "note" in r

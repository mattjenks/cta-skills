"""Test-only: measure made-up meshes with known weak details, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_detail_rules.py \
      -- <out.json> [check name ...]

Writes {check name: "ok" or the traceback}.
"""
import functools
import json
import math
import sys
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.append(str(Path(__file__).resolve().parent))

from blender_cut_rules import box, ico, join, ops  # noqa: E402

import details  # noqa: E402

CHECKS = {}
BEAD_BALL = 4 / 3 * math.pi * 4 ** 3


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------ meshes

def cone(base, toward, r1, r2, length, segments=32):
    """A closed cone from `base` along `toward`."""
    bm = bmesh.new()
    turn = Vector((0, 0, 1)).rotation_difference(Vector(toward).normalized()).to_matrix().to_4x4()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=r1, radius2=r2,
                          depth=length, matrix=Matrix.Translation(base) @ turn
                          @ Matrix.Translation((0, 0, length / 2)))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.normal_update()
    return bm


def tuft(base, toward, length=4, segments=32):
    return cone(base, toward, .5, .05, length, segments)


def brick(low, high):
    """A box from corner `low` to corner `high`."""
    low, high = Vector(low), Vector(high)
    bm = box(1)
    bm.transform(Matrix.Translation((low + high) / 2) @ Matrix.Diagonal((*(high - low), 1)))
    bm.normal_update()
    return bm


def combine(body, *parts, operation="UNION", solver="EXACT"):
    target = ops.temp_object("body", body)
    cutter = ops.temp_object("parts", join(*parts))
    modifier = target.modifiers.new("combine", "BOOLEAN")
    modifier.operation, modifier.object, modifier.solver = operation, cutter, solver
    mesh = bpy.data.meshes.new_from_object(
        target.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    out = bmesh.new()
    out.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    ops.drop_object(cutter)
    ops.drop_object(target)
    out.normal_update()
    return out


@functools.cache
def toy(segments=32):
    """A ball with two tufts at +x, a finger at +y, a ball on a neck at +z, a nose at -x and a
    ridge at -y."""
    out = ico((0, 0, 0), 12)
    # one at a time: parts of one cutter must not overlap each other
    for part in (tuft((11, 0, 0), (1, 0, 0), segments=segments),
                 tuft((11, 0, 2.5), (1, 0, 0), segments=segments),
                 cone((0, 11, 0), (0, 1, 0), 1, 1, 10, segments),
                 cone((0, 0, 11), (0, 0, 1), 1, 1, 5), ico((0, 0, 19), 4),
                 ico((-12, 0, 0), 2.5), brick((-4, -14.3, -1.2), (4, -11, 1.2))):
        out = combine(out, part)
    return out


def beaded(radius):
    """A ball with a bead of `radius` on a neck 1 mm wide."""
    out = combine(ico((0, 0, 0), 8), cone((0, 0, 7), (0, 0, 1), .5, .5, 4))
    return combine(out, ico((0, 0, 10.6 + radius), radius))


def bar_block():
    """A block with a bar on its +x side: 1 mm out, 2 mm tall, 8 mm long with rounded ends."""
    ends = [(y + math.cos(a), math.sin(a)) for y, first in ((3, -90), (-3, 90))
            for a in (math.radians(first + 15 * i) for i in range(13))]
    bm = bmesh.new()
    face = bm.faces.new([bm.verts.new((9.5, y, z)) for y, z in ends])
    out = bmesh.ops.extrude_face_region(bm, geom=[face])["geom"]
    bmesh.ops.translate(bm, vec=(1.5, 0, 0),
                        verts=[v for v in out if isinstance(v, bmesh.types.BMVert)])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    return combine(box(20), bm)


def hollow(wall):
    inside = box(20 - 2 * wall)
    bmesh.ops.reverse_faces(inside, faces=inside.faces[:])
    return join(box(20), inside)


# ------------------------------------------------------------------ helpers

def find(bm, down=(0, 0, -1), **sizes):
    return details.find(bm, details.Sizes(**sizes), Vector(down))


@functools.cache
def toy_found(segments=32):
    return find(toy(segments))


def of_kind(found, kind):
    return [s for s in found.spots if s.kind == kind]


def rows(found):
    return [details.spot_row(s) for s in found.spots]


def refused(bm, *words):
    try:
        find(bm)
    except details.DetailFailed as error:
        for word in words:
            assert word in str(error), str(error)
    else:
        raise AssertionError("not refused")


def toy_counts(found):
    tips, slender, necks = (of_kind(found, k) for k in ("tip", "slender", "neck"))
    assert [s.count for s in tips] == [2], rows(found)
    assert len(slender) == 1 and len(necks) == 1, rows(found)
    assert not of_kind(found, "wall"), rows(found)
    return tips[0], slender[0], necks[0]


# ------------------------------------------------------------------ checks

@check
def toy_kinds():
    found = toy_found()
    tip, finger, neck = toy_counts(found)
    assert tip.at.x > 13 and finger.at.y > 19, rows(found)
    assert abs(neck.holds_mm3 - BEAD_BALL) < .1 * BEAD_BALL, neck.holds_mm3
    for spot in found.spots:
        assert (spot.at - Vector((-14.5, 0, 0))).length > 3, ("nose", details.spot_row(spot))
        assert (spot.at - Vector((0, -14.3, 0))).length > 3, ("ridge", details.spot_row(spot))
    assert [s.id for s in found.spots] == list(range(1, len(found.spots) + 1))
    assert [s.kind for s in found.spots][:3] == ["neck", "tip", "slender"], rows(found)
    assert found.skipped == [] and .12 <= found.grid_mm <= .2


@check
def toy_sturdy_parts():
    found = toy_found()
    for spot in found.spots:
        if spot.kind == "hanging":  # both have small undersides in the air
            continue
        points = found.fine[0][found.fine[1][spot.faces]].reshape(-1, 3)
        nose = min((Vector(p) - Vector((-14.5, 0, 0))).length for p in points.tolist())
        ridge = min((Vector(p) - Vector((0, -14.3, 0))).length for p in points.tolist())
        assert nose > 3 and ridge > 3, (nose, ridge, details.spot_row(spot))


@check
def slender_under_tip():
    # a slender size under the tip size keeps a rod that the tip size takes off
    rod = cone((4, 0, 0), (1, 0, 0), .8, .8, 6)
    bmesh.ops.subdivide_edges(rod, edges=[e for e in rod.edges if e.calc_length() > 3], cuts=15,
                              use_grid_fill=True)
    bmesh.ops.triangulate(rod, faces=rod.faces[:])
    tips = of_kind(find(combine(box(10), rod), tip=2, slender=1), "tip")
    assert len(tips) == 1 and tips[0].size.x > 4, [details.spot_row(s) for s in tips]


@check
def measures():
    tip, finger, _ = toy_counts(toy_found())
    assert abs(finger.thinnest - 2) < .2 and finger.stands > 7, details.spot_row(finger)
    assert tip.stands > 2.5, details.spot_row(tip)


@check
def coarse():
    toy_counts(toy_found(6))


@check
def bead():
    found = find(beaded(2))
    necks = of_kind(found, "neck")
    assert len(necks) == 1 and necks[0].holds_mm3 > 25, rows(found)
    assert not of_kind(found, "tip"), rows(found)


@check
def bead_beside_tuft():
    found = find(combine(beaded(2), tuft((7, 0, 0), (1, 0, 0))))
    assert len(of_kind(found, "neck")) == 1, rows(found)
    assert [s.count for s in of_kind(found, "tip")] == [1], rows(found)


@check
def small_bead():
    found = find(beaded(1))
    tips = of_kind(found, "tip")
    assert len(tips) == 1 and tips[0].holds_mm3 > 1, rows(found)


@check
def fur_by_neck():
    out = combine(ico((0, 0, 0), 10), cone((0, 0, 9), (0, 0, 1), 1, 1, 6))
    out = combine(out, ico((0, 0, 18), 4))
    for x, y in ((1.3, 0), (3.6, 0), (3, 2.5), (3, -2.5)):
        out = combine(out, tuft((x, y, 9.3), (0, 0, 1)))
    found = find(out)
    assert len(of_kind(found, "neck")) == 1, rows(found)
    tips = of_kind(found, "tip")
    assert sum(s.count for s in tips) == 4, rows(found)


@check
def corners():
    turns = ((0, 0, 0, (0, 0, 0)), (45, 0, 0, (.03, .05, .07)), (0, 45, 0, (.06, 0, .01)),
             (0, 0, 45, (.11, .09, .02)), (35, 45, 0, (0, .04, .1)), (10, 20, 30, (.05, .05, .05)),
             (54.7, 0, 45, (.02, .1, .03)), (71, 13, 52, (.09, .01, .06)))
    sizes = ({}, {"tip": .4}, {"tip": 2}, {"relief": .2}, {"relief": 2})
    for x, y, z, offset in turns:
        bm = box(20)
        bm.transform(Matrix.Translation(offset)
                     @ Matrix.Rotation(math.radians(z), 4, "Z")
                     @ Matrix.Rotation(math.radians(y), 4, "Y")
                     @ Matrix.Rotation(math.radians(x), 4, "X"))
        bm.normal_update()
        for chosen in sizes:
            found = find(bm, **chosen)
            assert not found.spots, (x, y, z, chosen, rows(found))


@check
def thin_body():
    found = find(combine(brick((-20, -20, 0), (20, 20, 2.4)), tuft((0, 0, 2), (0, 0, 1))))
    assert [s.kind for s in found.spots] == ["tip"], rows(found)
    assert found.skipped == ["slender", "neck"]


@check
def long_fur():
    out = brick((-6, -10, -5), (0, 10, 5))
    for i in range(12):
        out = combine(out, tuft((-.5, -8.25 + 1.5 * i, 0), (1, 0, 0), length=7.5))
    found = find(out)
    assert of_kind(found, "tip"), rows(found)
    assert not of_kind(found, "wall"), rows(found)


@check
def thin_ledge():
    found = find(combine(box(20), brick((9.5, -4, -.5), (11, 4, .5))))
    assert [s.kind for s in found.spots] == ["tip"], rows(found)


@check
def ledge():
    bm = bar_block()
    found = find(bm)
    assert [s.kind for s in found.spots] == ["hanging"], rows(found)
    assert [s.kind for s in find(bm, down=(0, 0, 1)).spots] == ["hanging"]
    turned = find(bm, down=(-1, 0, 0))
    assert not of_kind(turned, "hanging"), rows(turned)
    shelf = find(combine(box(20), brick((9.5, -5, -1), (20, 5, 1))))
    assert shelf.broad == 1 and not of_kind(shelf, "hanging"), (shelf.broad, rows(shelf))


@check
def hollow_box():
    found = find(hollow(1))
    assert found.spots and {s.kind for s in found.spots} == {"wall"}, rows(found)
    assert abs(found.spots[0].thinnest - 1) < .05, rows(found)
    thick = find(hollow(4))
    assert not thick.spots, rows(thick)


@check
def cup():
    found = find(combine(box(20), brick((-9, -9, -4), (9, 9, 12)), operation="DIFFERENCE"))
    assert of_kind(found, "wall") and not of_kind(found, "tip"), rows(found)


@check
def plain():
    found = find(ico((0, 0, 0), 12))
    assert not found.spots, rows(found)


@check
def too_thin():
    refused(brick((-10, -10, 0), (10, 10, .8)), "nothing thicker")


@check
def many():
    golden = math.pi * (3 - math.sqrt(5))
    tufts = []
    for i in range(200):
        z = 1 - 2 * (i + .5) / 200
        ring = math.sqrt(1 - z * z)
        out = Vector((ring * math.cos(golden * i), ring * math.sin(golden * i), z))
        tufts.append(tuft(out * 29.5, out))
    found = find(combine(ico((0, 0, 0), 30, subdivisions=6), *tufts, solver="MANIFOLD"))
    assert len(found.spots) <= details.SPOTS_MAX, len(found.spots)
    assert sum(s.count for s in found.spots) == 200, [(s.kind, s.count) for s in found.spots]


@check
def same_twice():
    assert rows(find(toy())) == rows(toy_found())


@check
def large():
    real = details.level

    def no_grid(*_):
        raise AssertionError("a grid was built")

    details.level = no_grid
    try:
        refused(box(800), "too large", "cut it first")
    finally:
        details.level = real


@check
def open_mesh():
    bm = box(10)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY")
    refused(bm, "repair")


def main():
    out, *names = sys.argv[sys.argv.index("--") + 1:]
    results = {}
    for name in names or CHECKS:
        try:
            CHECKS[name]()
            results[name] = "ok"
        except Exception:  # noqa: BLE001 - each check reports its own failure
            results[name] = traceback.format_exc()
    Path(out).write_text(json.dumps(results))


if __name__ == "__main__":
    main()

"""Test-only: measure made-up meshes with known weak details, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_detail_rules.py \
      -- <out.json> [check name ...]

Writes {check name: "ok" or the traceback}.
"""
import contextlib
import functools
import itertools
import json
import math
import sys
import time
import traceback
import types
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.append(str(Path(__file__).resolve().parent))

from blender_cut_rules import box, ico, join, ops  # noqa: E402

import cut_check  # noqa: E402
import cuts  # noqa: E402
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


def furred_neck():
    """A ball with a head on a neck and four tufts beside it, one of which touches the neck."""
    out = combine(ico((0, 0, 0), 10), cone((0, 0, 9), (0, 0, 1), 1, 1, 6))
    out = combine(out, ico((0, 0, 18), 4))
    for x, y in ((1.3, 0), (3.6, 0), (3, 2.5), (3, -2.5)):
        out = combine(out, tuft((x, y, 9.3), (0, 0, 1)))
    return out


def tufted_ball():
    return combine(ico((0, 0, 0), 12), tuft((11, 0, 0), (1, 0, 0)))


@contextlib.contextmanager
def patched(name, value):
    real = getattr(details, name)
    setattr(details, name, value)
    try:
        yield
    finally:
        setattr(details, name, real)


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


def manifold(bm, cutter, operation):
    return combine(bm, cutter, operation=operation, solver="MANIFOLD")


def apply(bm, found, picks, keeps=(), down=(0, 0, -1), **sizes):
    """Fix the picked spots: each pick is (spot, fix) or (spot, fix, on a face)."""
    choices = [details.Choice(spot, fix, bool(face and face[0])) for spot, fix, *face in picks]
    return details.apply(bm, found, choices, details.Sizes(**sizes), Vector(down), keeps,
                         manifold)


def refused_fix(bm, found, picks, word):
    try:
        apply(bm, found, picks)
    except details.DetailFailed as error:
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
    verts, tris = found.fine
    for spot in found.spots:
        if spot.kind == "hanging":  # both have small undersides in the air
            continue
        points = [Vector(p) for p in verts[tris[spot.faces]].reshape(-1, 3).tolist()]
        bump = min((p - Vector((-12, 0, 0))).length - 2.5 for p in points)
        ridge = min((p - Vector((max(-4, min(p.x, 4)), max(-14.3, min(p.y, -11)),
                                 max(-1.2, min(p.z, 1.2))))).length for p in points)
        assert bump > 3 and ridge > 3, (bump, ridge, details.spot_row(spot))
    assert [s.id for s in found.spots] == list(range(1, len(found.spots) + 1))
    assert [s.kind for s in found.spots][:3] == ["neck", "tip", "slender"], rows(found)
    assert found.skipped == [] and .12 <= found.grid_mm <= .2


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
    found = find(furred_neck())
    assert len(of_kind(found, "neck")) == 1, rows(found)
    tips = of_kind(found, "tip")
    assert sum(s.count for s in tips) == 4, rows(found)


@check
def speck_is_no_neck():
    # a bead barely over the slender size leaves a speck of shrunken body: about 19 mm3 grown back
    found = find(beaded(1.65))
    assert not of_kind(found, "neck"), rows(found)
    tips = of_kind(found, "tip")
    assert len(tips) == 1 and 14 < tips[0].holds_mm3 < 20, rows(found)


@check
def specks_make_no_neck():
    # two beads barely over the slender size on one neck: each leaves a speck of about 17 mm3
    out = combine(ico((0, 0, 0), 8), cone((0, 0, 7), (0, 0, 1), .5, .5, 4))
    for x in (-1.5, 1.5):
        out = combine(out, ico((x, 0, 11.9), 1.65))
    found = find(out)
    assert not of_kind(found, "neck"), rows(found)


@check
def shortcut_as_full():
    def full(mesh, core, height, out):
        return core.measure(mesh.verts)

    for bm in (toy(), furred_neck()):
        short = rows(find(bm))
        with patched("_tip_heights", full):
            assert rows(find(bm)) == short, (short, rows(find(bm)))


@check
def span_limit():
    # one row of tufts, each within reach of the next, 27 mm from end to end
    out = brick((-6, -16, -5), (0, 16, 5))
    for i in range(16):
        out = combine(out, tuft((-.5, -13.5 + 1.8 * i, 0), (1, 0, 0)))
    found = find(out)
    tips = of_kind(found, "tip")
    assert len(tips) > 1 and sum(s.count for s in tips) == 16, rows(found)
    assert all(max(s.size) <= details.SPOT_SPAN_MM for s in tips), rows(found)


@check
def coarser_grid():
    bm = tufted_ball()
    with patched("VOXELS_MAX", 2_000_000):
        found = find(bm)
    assert details.GRID_MM < found.grid_mm <= .2, found.grid_mm
    assert [s.kind for s in found.spots] == ["tip"], rows(found)
    with patched("VOXELS_MAX", 500_000):
        refused(bm, "too large")


@check
def added_faces():
    bm = tufted_ball()
    start = len(bm.calc_loop_triangles())
    full = find(bm)
    assert len(full.fine[1]) - start > 2000  # so the cap below is reached
    assert "fine detail" not in full.skipped, full.skipped
    with patched("ADDED_MAX", 2000):
        found = find(bm)
    assert len(found.fine[1]) - start <= 2000, len(found.fine[1]) - start
    assert "fine detail" in found.skipped, found.skipped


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
    assert len(found.spots) == details.SPOTS_MAX == 60, len(found.spots)
    assert max(s.count for s in found.spots) <= 20, [s.count for s in found.spots]
    for kind in details.KINDS:
        stands = [s.stands for s in of_kind(found, kind)]
        assert stands == sorted(stands, reverse=True), (kind, stands)
    assert sum(s.count for s in found.spots) == 200, [(s.kind, s.count) for s in found.spots]


@check
def same_twice():
    assert rows(find(toy())) == rows(toy_found())


@check
def measuring_mesh():
    bm = combine(box(10), tuft((4, 0, 0), (1, 0, 0), length=5, segments=6))
    before = [tuple(v.co) for v in bm.verts], len(bm.faces)
    found = find(bm)
    assert ([tuple(v.co) for v in bm.verts], len(bm.faces)) == before
    verts, tris = found.fine
    tips = of_kind(found, "tip")
    assert tips, rows(found)
    for tip in tips:
        corners = verts[tris[tip.faces]].tolist()
        longest = max((Vector(c[i]) - Vector(c[i - 1])).length for c in corners for i in range(3))
        assert longest <= .5 + 1e-6, longest


@check
def row_shape():
    for row in rows(toy_found()):
        assert set(row) == {"id", "kind", "at", "size_mm", "thinnest_mm", "stands_mm", "count",
                            "holds_mm3"}, row
        numbers = [*row["at"], *row["size_mm"], row["thinnest_mm"], row["stands_mm"],
                   row["holds_mm3"]]
        assert all(n == round(n, 2) for n in numbers), row


@check
def walls_stay_apart():
    found = find(combine(hollow(1), tuft((9.5, 0, 0), (1, 0, 0))))
    kinds = [s.kind for s in found.spots]
    assert kinds[0] == "tip" and set(kinds[1:]) == {"wall"}, rows(found)
    assert found.spots[0].count == 1 and found.spots[0].size.x < 5, rows(found)
    verts, tris = found.fine
    for wall in of_kind(found, "wall"):
        assert verts[tris[wall.faces]][..., 0].max() < 10.01, rows(found)


def on_block(low, high, *more):
    """The hanging spots of a block with a ledge from `low` to `high` on its +x side."""
    out = combine(box(20), brick(low, high))
    for part in more:
        out = combine(out, brick(*part))
    found = find(out)
    assert found.broad == 0, found.broad
    return of_kind(found, "hanging")


@check
def hanging_needs_air():
    bar = (9.5, -4, -1), (11, 4, 1)

    def below(gap):
        return (9.5, -5, -10), (11.5, 5, -1 - gap)

    assert not on_block(*bar, below(.4))
    assert len(on_block(*bar, below(.8))) == 1


@check
def hanging_needs_area():
    def peg(width):  # its underside is .45 mm out and `width` wide
        return on_block((9.5, -width / 2, -.5), (10.45, width / 2, .5))

    assert not peg(.45)  # .2 mm2
    assert len(peg(1)) == 1  # .45 mm2


@check
def hanging_needs_width():
    def rib(out):  # its underside is 4 mm long and `out` wide
        return on_block((9.5, -2, -.5), (10 + out, 2, .5))

    assert not rib(.2)
    assert len(rib(.5)) == 1


@check
def order_by_stands():
    # spots far apart that no joining touches, so their order shows
    out = box(20)
    for y, length in ((-6, 3), (0, 6), (6, 4.5)):
        out = combine(out, tuft((9.5, y, 0), (1, 0, 0), length=length))
    found = find(out)
    assert [s.kind for s in found.spots] == ["tip"] * 3, rows(found)  # no hanging patch across
    assert [round(s.at.y) for s in found.spots] == [0, 6, -6], rows(found)


@check
def nearest_join_first():
    out = box(20)
    for y in (-7, 0, 4):
        out = combine(out, tuft((9.5, y, 0), (1, 0, 0)))
    with patched("SPOTS_MAX", 2):
        found = find(out)
    spots = sorted((s.count, round(s.at.y)) for s in found.spots)
    assert len(spots) == 2 and spots[0] == (1, -7) and spots[1][0] == 2, rows(found)


@check
def thin_places_stay_two():
    # a top face in strips, with one that is not thin between two that are: only that strip's own
    # edges run from one thin place to the other
    def void(low, high):
        bm = brick(low, high)
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        return bm

    outer = box(20)
    for axis, at in ((0, -6), (0, -.4), (0, .4), (0, 6), (1, -3), (1, 3)):
        normal = Vector((1 - axis, axis, 0))
        bmesh.ops.bisect_plane(outer, geom=[*outer.verts, *outer.edges, *outer.faces],
                               plane_co=normal * at, plane_no=normal)
    bmesh.ops.triangulate(outer, faces=outer.faces[:])
    bm = join(outer, void((-6, -3, 3), (-.2, 3, 9)), void((.2, -3, 3), (6, 3, 9)))
    with patched("JOIN_MM", 0), patched("EDGE_MM", 100):  # as cut here, not made finer
        found = find(bm)
    assert [s.kind for s in found.spots] == ["wall"] * 2, rows(found)


def lattice(count):
    """A made-up mesh of `count` one-triangle details, 3 mm apart in rows, with many equal
    distances, and its details."""
    side = math.ceil(count ** (1 / 3))
    at = np.array([(i % side, i // side % side, i // side ** 2) for i in range(count)], float) * 3
    corners = np.array([(0, 0, 0), (.4, 0, 0), (0, .4, 0)])
    mesh = types.SimpleNamespace(verts=(at[:, None] + corners).reshape(-1, 3),
                                 tris=np.arange(3 * count).reshape(-1, 3))
    found = [details._Detail("tip" if i % 3 else "hanging", np.array([i]), verts=mesh.tris[i])
             for i in range(count)]
    return mesh, found


def plain_fewest(mesh, found):
    """_fewest as the rule reads: every pair kept, the nearest of one kind joined first."""
    spots, pairs, number = {}, {}, itertools.count()

    def add(detail):
        points = mesh.verts[detail.verts]
        new, middle = next(number), tuple(((points.min(0) + points.max(0)) / 2).tolist())
        for other, (there, place) in spots.items():
            if there.kind == detail.kind:
                pairs[frozenset((new, other))] = (math.dist(middle, place),
                                                  *sorted(((middle, new), (place, other))))
        spots[new] = detail, middle

    for detail in found:
        add(detail)
    while pairs and len(spots) > details.SPOTS_MAX:
        _, (_, a), (_, b) = min(pairs.values())
        joined = details._merged(mesh, [spots.pop(a)[0], spots.pop(b)[0]])
        pairs = {k: v for k, v in pairs.items() if a not in k and b not in k}
        add(joined)
    return [detail for detail, _ in spots.values()]


def members(found):
    return [(d.kind, d.count, d.faces.tolist()) for d in found]


@check
def join_as_plain():
    mesh, found = lattice(300)
    assert members(details._fewest(mesh, found)) == members(plain_fewest(mesh, found))


@check
def join_many_fast():
    mesh, found = lattice(4000)
    start = time.perf_counter()
    out = details._joined(mesh, found)
    took = time.perf_counter() - start
    assert len(out) == details.SPOTS_MAX and sum(d.count for d in out) == 4000, len(out)
    assert took < 5, took


@check
def gap_stops_when_near():
    # two rows of points 1 mm apart, side by side: every point of one is near enough
    at = np.array([(x, y, 0) for y in (0, 1) for x in range(50)], float)
    mesh = types.SimpleNamespace(verts=at)
    rows_of = [details._Detail("tip", None, verts=np.arange(50) + 50 * y) for y in (0, 1)]
    asked = []

    class Counting:
        def __init__(self, size):
            self.tree = KDTree(size)
            self.insert, self.balance = self.tree.insert, self.tree.balance

        def find(self, point):
            asked.append(point)
            return self.tree.find(point)

    with patched("KDTree", Counting):
        near = details._gap(mesh, *rows_of, {}, details.JOIN_MM)
        assert near <= details.JOIN_MM and len(asked) == 1, (near, len(asked))
        assert details._gap(mesh, *rows_of, {}) == 1


def spot_of(kind, holds=0.0):
    return details.Spot(1, kind, Vector(), Vector(), 1.0, 1.0, 1.0, 1, np.zeros(0, int), holds)


SUITS = {"tip": {"flatten", "fill", "thicken", "solid", "leave", "remove"},
         "hanging": {"flatten", "fill", "leave", "remove"},
         "slender": {"thicken", "solid", "leave", "remove"},
         "neck": {"thicken", "solid", "leave"},
         "wall": {"leave"}}


@check
def not_allowed():
    assert details.FIXES == ("flatten", "fill", "thicken", "solid", "leave", "remove")
    for kind, suits in SUITS.items():
        for fix in details.FIXES:
            reason = details.allowed(spot_of(kind), fix)
            assert (reason is None) == (fix in suits), (kind, fix, reason)
            assert reason is None or kind in reason, reason
    assert "unknown" in details.allowed(spot_of("tip"), "sand")
    for fix in ("flatten", "remove"):
        assert "thicken it" in details.allowed(spot_of("tip", 1.5), fix)
        assert details.allowed(spot_of("tip", 1.0), fix) is None
    found = find(beaded(1))
    bead_tip = of_kind(found, "tip")[0]
    for fix in ("flatten", "remove"):
        assert details.allowed(bead_tip, fix), bead_tip.holds_mm3
    refused_fix(beaded(1), found, [(bead_tip, "flatten")], "thicken it")
    refused_fix(toy(), toy_found(), [(of_kind(toy_found(), "tip")[0], "fill", True)], "face")


def points_of(bm):
    return np.array([v.co[:] for v in bm.verts])


def at_tufts(points):
    return (points[:, 0] > 9) & (np.abs(points[:, 1]) < 3) & (points[:, 2] > -3) & (
        points[:, 2] < 6)


def kept_all(before, after):
    """Whether every point of `before` is still a point of `after`."""
    tree = KDTree(len(after))
    for number, point in enumerate(after):
        tree.insert(point, number)
    tree.balance()
    return all(tree.find(point)[2] < 1e-4 for point in before)


def frustum(start):
    """The volume of a toy tuft beyond `start` mm from its base: a cone from radius .5 to .05."""
    near = .5 - .45 * start / 4
    return math.pi * (4 - start) / 3 * (near ** 2 + near * .05 + .05 ** 2)


@check
def flatten_tufts():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]
    before = points_of(bm)
    assert (np.linalg.norm(before[at_tufts(before)], axis=1) - 12).max() > 2.5
    out = apply(bm, found, [(tip, "flatten")])
    after = points_of(out.bm)
    above = np.linalg.norm(after[at_tufts(after)], axis=1).max() - 12
    assert above < .55, above
    assert cuts.closed(out.bm)
    assert np.array_equal(points_of(bm), before)  # the input is left alone
    # the finger, neck, bump and ridge
    assert kept_all(before[~at_tufts(before)], after)
    row, = out.rows
    assert row["id"] == tip.id and row["fix"] == "flatten" and row["face"] is False, row
    # each cone is cut where it passes .5 mm above the ball: at x = sqrt(12.5 ** 2 - z ** 2)
    gone = sum(frustum(math.sqrt(12.5 ** 2 - z ** 2) - 11) for z in (0, 2.5))
    assert abs(row["removed_mm3"] - gone) < .2 * gone and row["added_mm3"] == 0, (row, gone)
    assert out.solid is None and out.specks == 0


def subdivided(bm):
    """The mesh with vertices all along its long edges, so that a cut into it moves some."""
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if e.calc_length() > 2], cuts=20,
                              use_grid_fill=True)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    return bm


def beside(part, tuft_at, sturdy):
    """Flatten a tuft on a ball beside `part`: every vertex of the part that `sturdy` picks
    stays, and the tuft comes down."""
    bm = combine(combine(ico((0, 0, 0), 12), subdivided(part)), tuft(tuft_at, (1, 0, 0)))
    found = find(bm)
    tip, = of_kind(found, "tip")
    before = points_of(bm)
    mine = before[sturdy(before)]
    assert len(mine) > 100, len(mine)
    out = apply(bm, found, [(tip, "flatten")])
    after = points_of(out.bm)
    assert kept_all(mine, after), "the sturdy part was cut"
    assert out.rows[0]["removed_mm3"] > .3, out.rows


@check
def flatten_spares_finger():
    # the finger is 2 mm thick and .1 mm from the tuft
    beside(cone((11, 0, 0), (1, 0, 0), 1, 1, 9), (11, 1.6, 0),
           lambda p: (p[:, 0] > 12.2) & (np.hypot(p[:, 1], p[:, 2]) < 1.001))


@check
def flatten_on_thin_model():
    # the smoother body erases the whole plate, so the guard alone sets the height
    bm = combine(brick((-20, -20, 0), (20, 20, 2.4)), tuft((0, 0, 2), (0, 0, 1)))
    found = find(bm)
    tip, = of_kind(found, "tip")
    out = apply(bm, found, [(tip, "flatten")])
    above = points_of(out.bm)[:, 2].max() - 2.4
    assert .25 < above < .55, above


@check
def flatten_spares_ridge():
    # the ridge is 2.4 mm thick, stands 2.3 mm and is .2 mm from the tuft
    beside(brick((11, -4, -1.2), (14.3, 4, 1.2)), (11, 0, 1.9),
           lambda p: (p[:, 0] > 12.2) & (p[:, 2] < 1.201))


def on_fin(part, face):
    """Flatten a tuft on a 2.4 mm fin that stands off a ball, and return the height left on the
    fin. No vertex of the fin away from the tuft moves."""
    fin = subdivided(brick((11, -6, -1.2), (20, 6, 1.2)))
    bm = combine(combine(ico((0, 0, 0), 12), fin), part)
    found = find(bm)
    tip = of_kind(found, "tip")[0]
    before = points_of(bm)
    away = np.hypot(before[:, 0] - 15, before[:, 1]) > 1
    mine = before[away & (before[:, 0] > 13) & (np.abs(before[:, 2]) < 1.201)]
    assert len(mine) > 500, len(mine)
    after = points_of(apply(bm, found, [(tip, "flatten", face)]).bm)
    assert kept_all(mine, after), "the fin was cut"
    near = (np.hypot(after[:, 0] - 15, after[:, 1]) < .8) & (after[:, 2] > 0)
    return after[near][:, 2].max() - 1.2


@check
def flatten_on_fin():
    above = on_fin(tuft((15, 0, .9), (0, 0, 1)), face=False)
    assert .25 < above < .55, above


@check
def face_keeps_more_on_fin():
    above = on_fin(cone((15, 0, 1), (0, 0, 1), .35, .35, 4), face=True)
    assert abs(above - 1.2) < .1, above


@check
def no_fix_is_ignored():
    # a fix that was asked for changes something, or says why not
    found = toy_found()
    tip, finger = of_kind(found, "tip")[0], of_kind(found, "slender")[0]
    for spot, fix in ((tip, "fill"), (finger, "thicken"), (finger, "solid")):
        try:
            out = apply(toy(), found, [(spot, fix)])
        except details.DetailFailed:
            continue
        assert out.solid is not None or not np.array_equal(points_of(out.bm),
                                                           points_of(toy())), fix


def height_at_tufts(bm):
    points = points_of(bm)
    return np.linalg.norm(points[at_tufts(points)], axis=1).max() - 12


@check
def face_keeps_more():
    for thick, kept in ((.7, 1.2), (1.0, None)):
        bm = combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), thick / 2, thick / 2, 4))
        found = find(bm)
        tip, = of_kind(found, "tip")
        out = apply(bm, found, [(tip, "flatten", True)])
        assert out.rows[0]["face"] is True, out.rows
        if kept:
            assert abs(height_at_tufts(out.bm) - kept) < .1, height_at_tufts(out.bm)
        else:  # thick enough to keep on a face: nothing moves
            assert kept_all(points_of(bm), points_of(out.bm)), height_at_tufts(out.bm)


@check
def keep_ball():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]
    out = apply(bm, found, [(tip, "flatten")], keeps=[(Vector((13, 0, 0)), 2.1)])

    def tuft_top(mesh, low, high):
        points = points_of(mesh)
        near = at_tufts(points) & (points[:, 2] > low) & (points[:, 2] < high)
        return np.linalg.norm(points[near], axis=1).max() - 12

    assert tuft_top(out.bm, -1, 1) == tuft_top(bm, -1, 1) > 2.5, tuft_top(out.bm, -1, 1)
    assert tuft_top(out.bm, 1.5, 4) < .55, tuft_top(out.bm, 1.5, 4)


@check
def remove_finger():
    bm, found = toy(), toy_found()
    finger = of_kind(found, "slender")[0]
    out = apply(bm, found, [(finger, "remove")])

    def where(points):
        return (points[:, 1] > 9) & (np.abs(points[:, 0]) < 3) & (np.abs(points[:, 2]) < 3)

    before, after = points_of(bm), points_of(out.bm)
    above = np.linalg.norm(after[where(after)], axis=1).max() - 12
    assert above < .45, above
    assert cuts.closed(out.bm) and kept_all(before[~where(before)], after)
    assert out.rows[0]["removed_mm3"] > 20, out.rows


def holds_point(bm, point):
    """Whether the point is inside the closed mesh: a ray from it leaves an odd number of times."""
    tree = BVHTree.FromBMesh(bm)
    way = Vector((.3571, .4832, .7994)).normalized()
    at, count = Vector(point), 0
    while (hit := tree.ray_cast(at, way))[0] is not None:
        at, count = hit[0] + way * 1e-5, count + 1
    return count % 2 == 1


def faces_and_points(bm):
    return ([v.co[:] for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces])


@check
def solid_tip():
    bm, found = toy(), toy_found()
    neck = of_kind(found, "neck")[0]
    bm.verts.index_update()
    before = faces_and_points(bm)
    out = apply(bm, found, [(neck, "solid")])
    out.bm.verts.index_update()
    assert faces_and_points(out.bm) == before and faces_and_points(bm) == before
    assert out.solid is not None and cuts.closed(out.solid)
    # the neck is 1 mm in radius and shows from z 12 to z 15; the opened body fills its two ends
    for z in (12.45, 13, 14, 14.6):
        for x, y in ((0, 0), (.95, 0), (-.95, 0), (0, .95), (0, -.95)):
            assert holds_point(out.solid, (x, y, z)), (x, y, z)
    for far in ((0, 0, 0), (0, 0, 21), (13, 0, 0), (0, 15, 0)):
        assert not holds_point(out.solid, far), far
    row, = out.rows
    assert row["removed_mm3"] == row["added_mm3"] == 0, row


def width(bm, point, way):
    """How wide the mesh is at `point`, measured along `way` from outside."""
    tree = BVHTree.FromBMesh(bm)
    point, way = Vector(point), Vector(way).normalized()
    near = tree.ray_cast(point - way * 4, way)[0]
    far = tree.ray_cast(point + way * 4, -way)[0]
    return (far - near).length


def bodies(bm):
    """How many separate shells the mesh has."""
    verts, tris = cut_check._arrays(bm)
    return len(np.unique(details.label(len(verts), tris.ravel(), np.roll(tris, -1, 1).ravel())))


@check
def thicken_finger():
    bm, found = toy(), toy_found()
    finger = of_kind(found, "slender")[0]
    out = apply(bm, found, [(finger, "thicken")])
    for way in ((1, 0, 0), (0, 0, 1), (1, 0, 1)):  # the finger shows from y 12 to y 21
        wide = width(out.bm, (0, 16.5, 0), way)
        assert abs(wide - 3) < .2, (way, wide)
    assert cuts.closed(out.bm) and bodies(out.bm) == 1
    row, = out.rows
    assert row["added_mm3"] > 25 and row["removed_mm3"] == 0, row  # 3 mm for 2 over 9 mm


@check
def taper():
    # a claw 2.8 mm wide where it leaves the ball at x 11.9, and .3 mm at its tip
    bm = combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), 1.53, .15, 9.92))
    found = find(bm)
    claw = of_kind(found, "slender")[0]
    out = apply(bm, found, [(claw, "thicken")])
    points = points_of(out.bm)
    along = points[points[:, 0] > 12.3]
    widest = 2 * np.hypot(along[:, 1], along[:, 2]).max()
    assert widest < 3.2, widest
    for way in ((0, 1, 0), (0, 0, 1)):
        base = width(out.bm, (12.3, 0, 0), way), width(bm, (12.3, 0, 0), way)
        assert abs(base[0] - base[1]) < .2, base
    assert width(out.bm, (19.5, 0, 0), (0, 1, 0)) > 1.6  # it grew where it was thin
    assert cuts.closed(out.bm) and bodies(out.bm) == 1


def cavity_volume(bm):
    """The volume of the mesh's cavity shells, as a positive number."""
    verts, tris = cut_check._arrays(bm)
    shell = details.label(len(verts), tris.ravel(), np.roll(tris, -1, 1).ravel())[tris[:, 0]]
    volumes = np.bincount(shell, details._volume(verts, tris))
    return -volumes[volumes < 0].sum()


def furry_shell():
    """A hollow ball with walls 1.5 mm thick and two tufts."""
    out = ico((0, 0, 0), 12)
    for part in (tuft((11, 0, 0), (1, 0, 0)), tuft((11, 0, 2.5), (1, 0, 0))):
        out = combine(out, part)
    inside = ico((0, 0, 0), 10.5)
    bmesh.ops.reverse_faces(inside, faces=inside.faces[:])
    return join(out, inside)


def wall(bm):
    """The least distance from the outer surface to the middle, less the cavity's 10.5 mm."""
    verts, tris = cut_check._arrays(bm)
    points = np.concatenate((verts, verts[tris].mean(1)))
    far = np.linalg.norm(points, axis=1)
    return far[far > 11].min() - 10.5, len(far[(far > 10.51) & (far < 11.9)])


def hollow_keeps(fix):
    bm = furry_shell()
    found = find(bm)
    tip, = of_kind(found, "tip")
    out = apply(bm, found, [(tip, fix)])
    before, after = cavity_volume(bm), cavity_volume(out.bm)
    assert abs(after - before) < .001 * before, (fix, before, after)
    points = points_of(bm)
    assert kept_all(points[np.linalg.norm(points, axis=1) < 10.6], points_of(out.bm)), fix
    thin, between = wall(out.bm)
    assert thin > wall(bm)[0] - .02 and not between, (fix, thin, wall(bm), between)
    assert cuts.closed(out.bm) and bodies(out.bm) == 2, (fix, bodies(out.bm))
    return out


@check
def hollow_trim():
    out = hollow_keeps("flatten")
    assert height_at_tufts(out.bm) < .55


@check
def hollow_thicken():
    out = hollow_keeps("thicken")
    assert out.rows[0]["added_mm3"] > 1, out.rows


def under_bar(bm):
    """The area that faces down, within 45 degrees, under the bar of `bar_block`."""
    bm.normal_update()
    return sum(f.calc_area() for f in bm.faces
               if f.normal.z <= -details.HANG_COS and f.calc_center_median().x > 10.001
               and -3 < f.calc_center_median().z < -.9)


@check
def fill_ledge():
    bm = bar_block()
    found = find(bm)
    ledge_spot, = of_kind(found, "hanging")
    before = under_bar(bm)
    assert before > 6, before
    out = apply(bm, found, [(ledge_spot, "fill")])
    assert under_bar(out.bm) < .2 * before, (under_bar(out.bm), before)
    points = points_of(out.bm)
    low = points[points[:, 0] > 10.001][:, 2].min()
    assert low > -1 - 1.05, low
    assert low < -1.6, low  # a slope, not a skin
    assert cuts.closed(out.bm) and bodies(out.bm) == 1
    assert kept_all(points_of(bm)[points_of(bm)[:, 0] < 9], points)
    row, = out.rows
    assert 1 < row["added_mm3"] < 8 and row["removed_mm3"] == 0, row
    assert not of_kind(find(out.bm), "hanging"), rows(find(out.bm))


@check
def hollow_fill():
    out = hollow_keeps("fill")
    assert out.rows[0]["added_mm3"] > .2, out.rows


@check
def fill_is_smooth():
    # a straight ledge that runs at a slant to the fill grid
    turn = Matrix.Rotation(math.radians(20), 4, "Z")
    bm = bar_block()
    bm.transform(turn)
    bm.normal_update()
    found = find(bm)
    ledge_spot, = of_kind(found, "hanging")
    out = apply(bm, found, [(ledge_spot, "fill")]).bm
    out.normal_update()
    was, back = BVHTree.FromBMesh(bm), turn.inverted()

    low = min(v.co.z for v in out.verts if was.find_nearest(v.co)[3] > .15)

    def new(face):  # the fill's own surface, along the straight part of the ledge
        middle = face.calc_center_median()
        # the depth limit cuts the fill off at its foot, which is a real edge
        return (abs((back @ middle).y) < 2.5 and was.find_nearest(middle)[3] > .15
                and middle.z > low + .15)

    faces = {f for f in out.faces if new(f) and f.calc_area() > 1e-5}
    assert len(faces) > 200, len(faces)
    angles = [math.degrees(a.normal.angle(b.normal))
              for a, b in (e.link_faces for e in out.edges) if a in faces and b in faces]
    assert max(angles) < 15, (max(angles), float(np.mean(np.array(angles) >= 15)))


@check
def flatten_spares_joint_face():
    # a cap of a ball: the flat face and its sharp edge are a joint; one tuft is beside the edge
    bm = subdivided(combine(ico((0, 0, 0), 12), brick((-8, -13, -13), (13, 13, 13)),
                            operation="DIFFERENCE"))
    for x in (-8.7, -11):
        out_ = Vector((x, 0, math.sqrt(144 - x * x))).normalized()
        bm = combine(bm, tuft(out_ * 11.6, out_))
    found = find(bm)
    tips = of_kind(found, "tip")
    before = points_of(bm)
    face = before[before[:, 0] > -8 - 1e-5]
    assert len(face) > 100, len(face)
    out = apply(bm, found, [(s, "flatten") for s in tips])
    after = points_of(out.bm)
    assert kept_all(face, after), "the joint face or its edge moved"
    changed = np.concatenate((moved(out.bm, bm), moved(bm, out.bm)))
    assert changed[:, 0].max() < -8 - 1.5 + .15, changed[:, 0].max()
    far = after[(after[:, 0] < -10.2) & (after[:, 2] > 3) & (np.abs(after[:, 1]) < 1.5)]
    above = np.linalg.norm(far, axis=1).max() - 12
    assert above < .55, above


def trimmed_reach(part):
    """How far a part on a ball reaches along +x, before and after its tips are flattened."""
    bm = combine(ico((0, 0, 0), 12), part)
    found = find(bm)
    out = apply(bm, found, [(s, "flatten") for s in of_kind(found, "tip")])
    return points_of(bm)[:, 0].max() - 12, points_of(out.bm)[:, 0].max() - 12


@check
def flatten_takes_thin_fin():
    # its broad sides are flat and large, but there is little material behind them
    before, after = trimmed_reach(brick((11, -4, -.3), (18, 4, .3)))
    assert after < 1, (before, after)


@check
def flatten_takes_spike_end():
    before, after = trimmed_reach(cone((11.8, 0, 0), (1, 0, 0), 2, .05, 15, 3))
    assert after < before - 3, (before, after)


@check
def flatten_spares_small_joint_face():
    # a joint face of 12 mm2 at the end of a stub that widens outward; a tuft is beside its edge
    bm = combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), .7, 1.96, 3))
    bm = subdivided(bm)
    bm = combine(bm, tuft((13.7, 0, 1.45), (0, 0, 1), length=4))
    found = find(bm)
    before = points_of(bm)
    face = before[before[:, 0] > 14 - 1e-4]
    assert len(face) >= 32, len(face)
    out = apply(bm, found, [(s, "flatten") for s in of_kind(found, "tip")])
    assert out.rows[0]["removed_mm3"] > .1, out.rows
    assert kept_all(face, points_of(out.bm)), "the joint face or its edge moved"


@check
def flat_sided_bar_thickens():
    bm = combine(ico((0, 0, 0), 12), brick((11, -.7, -.7), (31, .7, .7)))
    found = find(bm)
    bar, = of_kind(found, "slender")
    out = apply(bm, found, [(bar, "thicken")])
    assert width(out.bm, (22, 0, 0), (0, 0, 1)) > 2.5, width(out.bm, (22, 0, 0), (0, 0, 1))


@check
def touching():
    # a finger to thicken and, .2 mm from it, a tuft to flatten: thickened, the finger takes the gap
    out = combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), 1, 1, 9))
    out = combine(out, tuft((11, 1.7, 0), (1, 0, 0)))
    found = find(out)
    finger, = of_kind(found, "slender")
    tip, = of_kind(found, "tip")
    fixed = apply(out, found, [(tip, "flatten"), (finger, "thicken")])
    assert cuts.closed(fixed.bm) and bodies(fixed.bm) == 1, bodies(fixed.bm)
    points = points_of(fixed.bm)
    # beyond the thickened finger's own 1.5 mm radius, on the tuft's side
    clear = (points[:, 0] > 11) & (points[:, 1] > 0) & (np.hypot(points[:, 1], points[:, 2]) > 1.6)
    clear &= (points[:, 1] < 3) & (np.abs(points[:, 2]) < 1.5)
    above = np.linalg.norm(points[clear], axis=1).max() - 12
    assert above < .55, above
    assert width(fixed.bm, (16, 0, 0), (0, 0, 1)) > 2.8


def moved(one, other):
    """The vertices and face middles of `one` that lie over .02 mm off the surface of `other`."""
    tree = BVHTree.FromBMesh(other)
    verts, tris = cut_check._arrays(one)
    points = np.concatenate((verts, verts[tris].mean(1)))
    return points[[tree.find_nearest(p)[3] > .02 for p in points.tolist()]]


@check
def regions_hold_every_change():
    bm, found = toy(), toy_found()
    tip, finger = of_kind(found, "tip")[0], of_kind(found, "slender")[0]
    neck = of_kind(found, "neck")[0]
    for picks in ([(tip, "flatten"), (finger, "thicken"), (neck, "solid")], [(tip, "fill")]):
        out = apply(bm, found, picks)
        changed = np.concatenate((moved(out.bm, bm), moved(bm, out.bm)))
        assert len(changed) > 20 and details.inside(out.regions, changed).all(), (
            picks[0][1], len(changed), changed[~details.inside(out.regions, changed)][:5])
        # the bump, the ridge and the far side of the ball; and the neck, which keeps its shape
        far = np.array([(-14.5, 0, 0), (0, -14.3, 0), (0, 0, -12), (1, 0, 13)], float)
        assert not details.inside(out.regions, far).any(), picks[0][1]
    assert [spot for spot, _ in apply(bm, found, [(finger, "thicken")]).regions] == [finger.id]
    assert apply(bm, found, [(finger, "solid")]).regions == []


@check
def regions_reach_past_the_tool():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]
    tools = []

    def keeping(mesh, tool, operation):
        tools.append(tool.copy())
        return manifold(mesh, tool, operation)

    out = details.apply(bm, found, [details.Choice(tip, "flatten", False)], details.Sizes(),
                        Vector((0, 0, -1)), (), keeping)
    tool, = tools
    tool.normal_update()
    at = np.array([v.co for v in tool.verts])
    way = np.array([v.normal for v in tool.verts])
    step = found.grid_mm
    assert details.inside(out.regions, at + way * 1.2 * step).all()
    assert details.inside(out.regions, at + way * 5 * step).mean() < .1


def rod_cut_loose(kept, *more):
    return rod(kept, *more)[1]


def rod(kept, *more):
    """(the mesh before, the fix) for a rod 1 mm thick on a ball.

    The rod is trimmed but for a ball of `kept` mm at its end, so the end comes loose."""
    bm = combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), .5, .5, 6))
    if more:
        bm = join(bm, *more)
    found = find(bm)
    far = max(of_kind(found, "tip"), key=lambda s: s.at.x)
    return bm, apply(bm, found, [(far, "flatten")], keeps=[(Vector((17, 0, 0)), kept)])


@check
def specks_are_deleted():
    out = rod_cut_loose(1.0)  # an end of .8 mm3
    assert out.specks == 1 and bodies(out.bm) == 1, (out.specks, bodies(out.bm))
    assert cuts.closed(out.bm) and points_of(out.bm)[:, 0].max() < 12.6


@check
def larger_loose_pieces_stay():
    out = rod_cut_loose(2.5)  # an end of 2 mm3, which the check is to fail
    assert out.specks == 0 and bodies(out.bm) == 2, (out.specks, bodies(out.bm))


@check
def a_speck_that_was_there_stays():
    out = rod_cut_loose(1.0, box(.6, (0, 0, 30)))
    assert out.specks == 1 and bodies(out.bm) == 2, (out.specks, bodies(out.bm))
    assert points_of(out.bm)[:, 2].max() > 30


@check
def keep_ball_stops_additions():
    bm, found = toy(), toy_found()
    finger, neck = of_kind(found, "slender")[0], of_kind(found, "neck")[0]
    out = apply(bm, found, [(finger, "thicken")], keeps=[(Vector((0, 19.5, 0)), 2.5)])
    assert abs(width(out.bm, (0, 19.5, 0), (1, 0, 0)) - 2) < .05
    assert abs(width(out.bm, (0, 14.5, 0), (1, 0, 0)) - 3) < .2
    out = apply(bm, found, [(neck, "solid")], keeps=[(Vector((0, 0, 14)), 1.5)])
    assert holds_point(out.solid, (0, 0, 12.45)) and not holds_point(out.solid, (0, 0, 14))


@check
def keep_ball_stops_fill():
    bm = bar_block()
    found = find(bm)
    ledge_spot, = of_kind(found, "hanging")
    keep = Vector((10.5, 0, -1.5))
    out = apply(bm, found, [(ledge_spot, "fill")], keeps=[(keep, 1.2)])
    near = [(Vector(p) - keep).length for p in moved(out.bm, bm).tolist()]
    assert near and min(near) > 1.2 - .2, min(near)


@check
def additions_leave_no_pinholes():
    # a thin skin weaves across the surface it grows from, and can close off tiny voids
    for bm, kind in ((toy(), "neck"), (furred_neck(), "tip")):
        found = find(bm)
        out = apply(bm, found, [(of_kind(found, kind)[0], "thicken")])
        assert bodies(out.bm) == bodies(bm) == 1, (kind, bodies(out.bm))
        assert cuts.closed(out.bm) and out.specks == 0, (kind, out.specks)


def pinched(bm=None):
    """The mesh, by default a ball with a tuft, with a sliver that hangs on one vertex on top."""
    bm = bm or tufted_ball()
    at = min(bm.verts, key=lambda v: (v.co - Vector((0, 0, 12))).length)
    a, b, c = (bm.verts.new(at.co + Vector(o))
               for o in ((.05, 0, .1), (-.05, .05, .1), (0, -.05, .1)))
    for face in ((at, a, b), (at, b, c), (at, c, a), (a, c, b)):
        bm.faces.new(face)
    bm.normal_update()
    return bm


@check
def pinched_sliver_is_deleted():
    # a sliver that hangs on the body by one vertex: a cut anywhere sets it loose
    bm = pinched()
    found = find(bm)
    tip = of_kind(found, "tip")[0]
    out = apply(bm, found, [(tip, "flatten")])
    assert bodies(bm) == 1 and bodies(out.bm) == 1 and out.specks == 1, (bodies(out.bm), out.specks)


def outside(bm, out):
    """The points that moved or went missing and lie in no region."""
    changed = np.concatenate((moved(out.bm, bm), moved(bm, out.bm)))
    assert len(changed), "nothing changed"
    return changed[~details.inside(out.regions, changed)]


@check
def cut_speck_has_a_region():
    bm, out = rod(1.0)
    assert out.specks == 1 and not len(outside(bm, out)), outside(bm, out)[:5]


@check
def deleted_slivers_have_a_region():
    # the sliver is far from the spot, so no tool's region covers it: after a cut, after an addition
    for fix in ("flatten", "thicken"):
        bm = pinched()
        found = find(bm)
        tip = of_kind(found, "tip")[0]
        out = apply(bm, found, [(tip, fix)])
        assert bodies(out.bm) == 1, (fix, bodies(out.bm))
        sliver = np.array([(0, 0, 12.1), (.05, 0, 12.1), (0, -.05, 12.1)], float)
        assert not len(outside(bm, out)) and details.inside(out.regions, sliver).all(), (
            fix, outside(bm, out)[:5])
        assert {spot for spot, _ in out.regions} == {tip.id}, (fix, out.regions)


@check
def speck_in_keep_ball_is_deleted():
    # a floating crumb cannot print, so it goes even from a keep ball; nothing else there changes
    centre = Vector((17, 0, 0))
    bm, out = rod(1.0, box(.2, (17, .8, 0)))  # a crumb of its own, also in the ball
    before, after = points_of(bm), points_of(out.bm)

    def in_ball(points):
        return points[np.linalg.norm(points - np.array(centre), axis=1) < 1.0]

    assert out.specks == 1 and bodies(out.bm) == 2, (out.specks, bodies(out.bm))
    assert kept_all(before[before[:, 1] > .65], after)  # the crumb that was there
    assert kept_all(in_ball(after), before) and len(in_ball(after)) == 8, len(in_ball(after))
    assert not len(outside(bm, out)), outside(bm, out)[:5]



@check
def deleted_bits_go_to_their_spot():
    # the rod's loose end goes to the rod; the sliver, which no tool reaches, to the nearest spot
    other = tuft((-11, 0, 0), (-1, 0, 0))
    ball = combine(combine(ico((0, 0, 0), 12), cone((11, 0, 0), (1, 0, 0), .5, .5, 6)), other)
    bm = pinched(ball)
    found = find(bm)
    tips = sorted(of_kind(found, "tip"), key=lambda s: s.at.x)
    left, right = tips[0], tips[-1]
    assert left.at.x < -13 and right.at.x > 16, rows(found)
    for picks in ([(left, "flatten"), (right, "flatten")], [(right, "flatten"), (left, "flatten")]):
        out = apply(bm, found, picks, keeps=[(Vector((17, 0, 0)), 1.0)])
        assert out.specks == 2, out.specks
        end, sliver = (16.5, 0, .5), (0, -.05, 12.1)
        for point, spot in ((end, right), (sliver, right)):
            holding = {i for i, grid in out.regions
                       if details.inside([(i, grid)], np.array([point], float))[0]}
            assert holding == {spot.id}, (point, holding, left.id, right.id)


def too_large(bm, found, spot, fix):
    """The fix is refused, naming the spot and what to do."""
    try:
        apply(bm, found, [(spot, fix)])
    except details.DetailFailed as error:
        for word in (f"spot {spot.id}", "cut the model", "leave the spot"):
            assert word in str(error), str(error)
    else:
        raise AssertionError("not refused")


@check
def fill_grid_is_bounded():
    bm = bar_block()
    found = find(bm)
    spot, = of_kind(found, "hanging")

    def built(*_):
        raise AssertionError("the grid was built")

    middles = details._Slopes.points
    details._Slopes.points = built
    try:
        with patched("CELLS_MAX", 1000), patched("_sample", built), patched("_layers", built):
            too_large(bm, found, spot, "fill")
    finally:
        details._Slopes.points = middles


@check
def tool_volume_is_bounded():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]
    with patched("CELLS_MAX", 1000):
        too_large(bm, found, tip, "flatten")
    finger = of_kind(found, "slender")[0]
    with patched("CELLS_MAX", 1000):
        too_large(bm, found, finger, "thicken")
    # two small patches far apart make a box that neither of them does
    tool, inner = details._Tool(.12), np.full((3, 3, 3), -.1, np.float32)
    for first in ((0, 0, 0), (100, 100, 100)):
        tool.add(np.array(first), inner)
    with patched("CELLS_MAX", 1000):
        try:
            tool.volume(details._Model(toy(), .12, 1.0), True, 7)
        except details.DetailFailed as error:
            assert "spot 7" in str(error), str(error)
        else:
            raise AssertionError("not refused")


@check
def region_grids_are_bounded():
    bm, found = toy(), toy_found()
    tip, finger = of_kind(found, "tip")[0], of_kind(found, "slender")[0]

    def built(*_):
        raise AssertionError("a grid was built")

    for spot, fix in ((tip, "flatten"), (finger, "thicken"), (finger, "solid")):
        with patched("CELLS_MAX", 1000), patched("_dense", built):
            too_large(bm, found, spot, fix)


@check
def wider_grid_is_bounded():
    # thickening reads the model further out than its region: that grid counts too
    bm, found = toy(), toy_found()
    finger = of_kind(found, "slender")[0]
    sizes, real = [], details._dense

    def noted(grid, first, shape):
        sizes.append(math.prod(shape))
        return real(grid, first, shape)

    with patched("_dense", noted):
        apply(bm, found, [(finger, "thicken")])
    with patched("CELLS_MAX", max(sizes) - 1):
        too_large(bm, found, finger, "thicken")


@check
def remove_tufts():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]
    out = apply(bm, found, [(tip, "remove")])
    assert height_at_tufts(out.bm) < .25, height_at_tufts(out.bm)
    assert cuts.closed(out.bm) and bodies(out.bm) == 1
    before, after = points_of(bm), points_of(out.bm)
    assert kept_all(before[~at_tufts(before)], after)
    assert out.rows[0]["removed_mm3"] > .5, out.rows


@check
def remove_hanging():
    # the bar is 2 mm thick, so the rule keeps it: only its sharp lower edges lose a little
    bm = bar_block()
    found = find(bm)
    ledge_spot, = of_kind(found, "hanging")
    out = apply(bm, found, [(ledge_spot, "remove")])
    assert cuts.closed(out.bm) and bodies(out.bm) == 1
    changed = np.concatenate((moved(out.bm, bm), moved(bm, out.bm)))
    assert len(changed), "nothing was removed"
    # the rule keeps everything over .6 mm from the underside, which curves up at the bar's ends
    verts, tris = found.fine
    reach = verts[tris[ledge_spot.faces]][..., 2].max() + .6
    assert reach < 0 and changed[:, 2].max() < reach + .05, (changed[:, 2].max(), reach)
    above = points_of(bm)
    assert kept_all(above[above[:, 2] > 0], points_of(out.bm))
    assert 0 < out.rows[0]["removed_mm3"] < 1, out.rows


@check
def bead_is_not_cut():
    # a 2 mm bead on a thin neck holds more than a trim may take: it is thickened instead
    bm = beaded(1)
    found = find(bm)
    bead_tip = of_kind(found, "tip")[0]
    assert bead_tip.holds_mm3 > 1, rows(found)
    for fix in ("flatten", "remove"):
        refused_fix(bm, found, [(bead_tip, fix)], "thicken it")


@check
def open_result_is_refused():
    bm, found = toy(), toy_found()
    tip = of_kind(found, "tip")[0]

    def leaky(mesh, tool, operation):
        out = manifold(mesh, tool, operation)
        out.faces.ensure_lookup_table()
        bmesh.ops.delete(out, geom=[out.faces[0]], context="FACES_ONLY")
        return out

    try:
        details.apply(bm, found, [details.Choice(tip, "flatten", False)], details.Sizes(),
                      Vector((0, 0, -1)), (), leaky)
    except details.DetailFailed as error:
        assert "left the mesh open" in str(error), str(error)
    else:
        raise AssertionError("not refused")



@check
def large():
    def no_grid(*_):
        raise AssertionError("a grid was built")

    with patched("level", no_grid):
        refused(box(800), "too large", "cut it first")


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


@check
def boolean_that_did_not_run_raises():
    body, miss = ico((0, 0, 0), 8), ico((30, 0, 0), 1)
    faces = len(body.faces)
    assert len(ops.manifold_boolean(body, miss, "DIFFERENCE").faces) == faces  # ran, cut nothing
    flipped, opened = body.copy(), ico((8, 0, 0), 3)
    flipped.faces.ensure_lookup_table()
    flipped.faces[0].normal_flip()
    opened.faces.ensure_lookup_table()
    bmesh.ops.delete(opened, geom=[opened.faces[0]], context="FACES")
    for mesh, cutter in ((flipped, ico((8, 0, 0), 3)), (flipped, miss), (body, opened)):
        for operation in ("DIFFERENCE", "UNION"):
            try:
                ops.manifold_boolean(mesh, cutter, operation)
            except ops.OpFailed as error:
                assert "did not run" in str(error), str(error)
            else:
                raise AssertionError(f"not raised: {operation}")


if __name__ == "__main__":
    main()

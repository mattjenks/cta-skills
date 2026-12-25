"""Test-only: judge good and damaged cuts of made-up meshes, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_check_rules.py \
      -- <out.json> [check name ...]

Writes {check name: "ok" or the traceback}.
"""
import contextlib
import itertools
import json
import math
import sys
import traceback
from pathlib import Path

import bmesh
import numpy as np
from mathutils import Matrix, Vector

sys.path.append(str(Path(__file__).resolve().parent))

from blender_cut_rules import (ONE, PICK, TWO, box, cuts, drill, figure, hole, ico,  # noqa: E402
                               inward, join, pinched, subtract, two_boxes)

import cut_check  # noqa: E402

CHECKS = {}
PX = .05


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------ meshes

def tube(xs=None, radius=8, segments=96):
    """A closed cylinder along x with a ring of vertices at every x in `xs`."""
    xs = sorted(set(xs or [i / 2 for i in range(-60, 61)]))
    bm = bmesh.new()
    rings = [[bm.verts.new((x, radius * math.cos(a), radius * math.sin(a)))
              for a in (math.tau * i / segments for i in range(segments))] for x in xs]
    for near_ring, far_ring in itertools.pairwise(rings):
        for i in range(segments):
            j = (i + 1) % segments
            bm.faces.new((near_ring[i], near_ring[j], far_ring[j]))
            bm.faces.new((near_ring[i], far_ring[j], far_ring[i]))
    for ring, x, turn in ((rings[0], xs[0], -1), (rings[-1], xs[-1], 1)):
        hub = bm.verts.new((x, 0, 0))
        for i in range(segments):
            bm.faces.new((hub, ring[i], ring[(i + 1) % segments])[::turn])
    bm.normal_update()
    assert bm.calc_volume(signed=True) > 0
    return bm


def block(size, centre=(0, 0, 0), turn_z=0):
    """A box of `size` at `centre`, then turned `turn_z` degrees about the z axis."""
    bm = box(1)
    bm.transform(Matrix.Rotation(math.radians(turn_z), 4, "Z") @ Matrix.Translation(centre)
                 @ Matrix.Diagonal((*size, 1)))
    bm.normal_update()
    return bm


def slope(angle):
    """The unit normal of a cut that meets the arm's surface at `angle` degrees."""
    turn = math.radians(90 - angle)
    return Vector((math.cos(turn), 0, math.sin(turn)))


def arm_cut(angle, gap, model=None):
    model = model or tube()
    return model, cuts.split(model, [(Vector(), slope(angle))], Vector((30, 0, 0)), gap=gap)


def pull(bm, uncut, where, depth):
    """Move the outside vertices that `where` picks by `depth` mm along the uncut normal."""
    tree = cuts.solid_of(uncut).tree
    moved = []
    for v in bm.verts:
        _, normal, _, off = tree.find_nearest(v.co)
        if off < 1e-3 and where(v.co):
            moved.append((v, normal.copy()))
    assert moved, "nothing to move"
    for v, normal in moved:
        v.co += normal * depth
    bm.normal_update()
    return bm


def bump(bm, at, height, reach=2):
    at = Vector(at)
    for v in bm.verts:
        off = (v.co - at).length
        if off < reach:
            v.co += Vector((0, v.co.y, v.co.z)).normalized() * height * (1 - off / reach)
    bm.normal_update()
    return bm


# ------------------------------------------------------------------ pictures

VIEWS = {"front": ((1, 0, 0), (0, 0, 1)), "back": ((-1, 0, 0), (0, 0, 1)),
         "left": ((0, -1, 0), (0, 0, 1)), "right": ((0, 1, 0), (0, 0, 1)),
         "top": ((1, 0, 0), (0, 1, 0))}  # (right, up) of the picture


def to_px(points, view, centre, size):
    right, up = (np.array(v, float) for v in VIEWS[view])
    rel = np.asarray(points, float).reshape(-1, 3) - centre
    return np.stack((rel @ right / PX + size / 2, size / 2 - rel @ up / PX), 1)


def draw(meshes, view, centre, size):
    """The mask of the pixels whose centre a triangle covers."""
    mask = np.zeros(size * size, bool)
    for bm in meshes:
        tris = np.array([[loop.vert.co[:] for loop in t] for t in bm.calc_loop_triangles()])
        flat = to_px(tris, view, centre, size).reshape(-1, 3, 2) - .5
        low = np.ceil(flat.min(1) - 1e-6).astype(int)
        span = np.maximum(np.floor(flat.max(1) + 1e-6).astype(int) - low + 1, 0)
        count = span[:, 0] * span[:, 1]
        which = np.repeat(np.arange(len(flat)), count)
        step = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        x = low[which, 0] + step % span[which, 0]
        y = low[which, 1] + step // span[which, 0]
        a, b, c = (flat[which, i] for i in range(3))

        s = np.stack([(q[:, 0] - p[:, 0]) * (y - p[:, 1]) - (q[:, 1] - p[:, 1]) * (x - p[:, 0])
                      for p, q in ((a, b), (b, c), (c, a))])
        inside = ((s >= -1e-6).all(0) | (s <= 1e-6).all(0)) & (np.abs(s).sum(0) > 0)
        mask[(y * size + x)[inside]] = True
    return mask.reshape(size, size)


def outlines(uncut, pieces, gap, excused):
    """outline() of every view, over pictures projected from the meshes."""
    low, high = (np.array(f([v.co[:] for v in uncut.verts], 0)) for f in (np.min, np.max))
    centre = (low + high) / 2
    size = int((max(high - low) + 6) / PX)
    out = {}
    for view in VIEWS:
        points = to_px(excused, view, centre, size) if len(excused) else np.zeros((0, 2))
        out[view] = cut_check.outline(draw([uncut], view, centre, size),
                                      draw(pieces, view, centre, size), PX, gap, points)
    return out


def passed(picture):
    return picture["added_mm2"] == 0 and picture["missing_mm2"] == 0


# ------------------------------------------------------------------ measures

def of_kind(found, kind):
    return [s for s in found["spots"] if s["kind"] == kind]


def no_spots(uncut, pieces, gap, faces=None, label=""):
    found = cut_check.surface(uncut, pieces, gap, faces)
    assert found["spots"] == [] and found["spots_total"] == 0, (label, found["spots_total"],
                                                               found["spots"][:4])
    return found


def good(uncut, cut, gap, label="", pictures=True):
    found = no_spots(uncut, [cut.part, cut.body], gap, cut.faces, label)
    if pictures:
        for view, picture in outlines(uncut, [cut.part, cut.body], gap, found["excused"]).items():
            assert passed(picture), (label, view, picture)
    return found


def near(spots, point, reach=2):
    return any((Vector(s["at"]) - Vector(point)).length <= reach for s in spots)


@contextlib.contextmanager
def healing(stand_in=None):
    """Count the calls of cuts.heal, which returns `stand_in()` when one is given."""
    real, calls = cuts.heal, []

    def heal(bm):
        calls.append(1)
        return stand_in() if stand_in else real(bm)

    cuts.heal = heal
    try:
        yield calls
    finally:
        cuts.heal = real


# ------------------------------------------------------------------ good cuts

@check
def good_fixed():
    for angle in (90, 60, 40, 30):
        model, cut = arm_cut(angle, 0)
        found = good(model, cut, 0, angle)
        assert found["spacing_mm"] == cut_check.SPACING_MM and found["excused"] == [], angle


@check
def good_gap():
    for angle in (90, 60, 40, 30):
        model, cut = arm_cut(angle, .4)
        found = good(model, cut, .4, angle)
        assert len(found["excused"]) > 100, (angle, len(found["excused"]))


@check
def good_thinned():
    cut_check.SAMPLES_MAX = 3000
    try:
        # long triangles, so grid points and not vertices have to cover the slot
        model, cut = arm_cut(30, .4, tube(range(-30, 31, 6)))
        found = good(model, cut, .4)
        assert found["spacing_mm"] > cut_check.SPACING_MM, found["spacing_mm"]
    finally:
        cut_check.SAMPLES_MAX = 400_000


# Past the body's widest point, so the plane crosses the arm alone: ONE also grazes the body at
# about 9 degrees, where a gap is known to show a false missing spot.
ARM = [(Vector((21.5, 0, 40)), Vector((1, 0, .05)).normalized())]


@check
def good_figure():
    for planes, gap in ((ONE, 0), (ARM, 0), (ARM, .4), (TWO, 0), (TWO, .4)):
        model = figure()
        cut = cuts.split(model, planes, PICK, gap=gap)
        before = [len(bm.verts) for bm in (model, cut.part, cut.body)]
        good(model, cut, gap, (planes[0][0].x, len(planes), gap))
        assert [len(bm.verts) for bm in (model, cut.part, cut.body)] == before, "input changed"
    model = figure()
    cut = cuts.split(model, ARM, PICK, gap=.4)
    drill(cut, hole((21.5, 0, 40), (4, 4), (3, 3)))
    good(model, cut, .4, "drilled", pictures=False)


@check
def good_far_from_the_origin():
    move = Vector((700, -600, 500))
    model = figure()
    model.transform(Matrix.Translation(move))
    cut = cuts.split(model, [(co + move, no) for co, no in TWO], PICK + move, gap=.4)
    good(model, cut, .4, pictures=False)


@check
def good_without_faces():
    for angle in (90, 60):
        for gap in (0, .4):
            model, cut = arm_cut(angle, gap)
            no_spots(model, [cut.part, cut.body], gap, label=(angle, gap))


# ------------------------------------------------------------------ damaged cuts

@check
def ledge():
    model = tube()
    _, cut = arm_cut(90, 0, model)
    pull(cut.body, model, lambda co: co.x > -3.1, -.3)
    with healing() as calls:
        found = cut_check.surface(model, [cut.part, cut.body], 0, cut.faces)
    missing = of_kind(found, "missing")
    assert missing and not of_kind(found, "added"), found["spots"][:4]
    assert abs(missing[0]["worst_mm"] - .3) <= .05, missing[0]
    assert not calls, "a ledge on a clean model cannot be a fold, so nothing is healed"


def flare(at):
    model, cut = arm_cut(90, 0)
    bump(cut.body, at, 1)
    found = cut_check.surface(model, [cut.part, cut.body], 0, cut.faces)
    added = of_kind(found, "added")
    assert added and near(added, at), found["spots"][:4]
    assert abs(added[0]["worst_mm"] - 1) < .15, added[0]
    return outlines(model, [cut.part, cut.body], 0, found["excused"])


@check
def front_flare():
    pictures = flare((-10, -8, 0))
    assert passed(pictures["front"]) and passed(pictures["back"]), pictures


@check
def side_flare():
    front = flare((-10, 0, 8))["front"]
    assert front["added_mm2"] > .2 and front["missing_mm2"] == 0, front
    assert [a["kind"] for a in front["areas"]] == ["added"], front
    assert off_px(front["areas"][0], (-10, 0, 8.5)) <= 20, front


def off_px(area, point):
    """Pixels from an area of the front picture of the arm to a point of the model."""
    at = to_px(point, "front", np.zeros(3), int((60 + 6) / PX))[0]
    return math.dist(area["at_px"], at)


@check
def two_flares():
    model, cut = arm_cut(90, 0)
    bump(cut.body, (-20, 0, 8), 1)
    bump(cut.part, (15, 0, 8), .6)
    front = outlines(model, [cut.part, cut.body], 0, [])["front"]
    areas = front["areas"]
    assert len(areas) == 2 and [a["kind"] for a in areas] == ["added"] * 2, front
    assert areas[0]["mm2"] > areas[1]["mm2"] > 0, front
    assert abs(sum(a["mm2"] for a in areas) - front["added_mm2"]) < 1e-9, front
    assert off_px(areas[0], (-20, 0, 8.5)) <= 20 and off_px(areas[1], (15, 0, 8.3)) <= 20, front
    json.dumps(front)


@check
def coarse_faces():
    # a notch in a side that two triangles make, away from every vertex and face centre
    cut = cuts.split(box(20), [(Vector(), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    body = subtract(cut.body, block((1, 1.5, 1.5), (10, 6, -6)))
    found = cut_check.surface(box(20), [cut.part, body], 0, cut.faces)
    missing = of_kind(found, "missing")
    assert missing and near(missing, (10, 6, -6), 1), found["spots"][:4]


@check
def dense_ledge():
    # a groove 0.3 mm wide and deep, far from the cut, on a mesh with more vertices than the limit
    model = tube([-30, *range(-28, 30, 2), -10.31, -10.3, -10.15, -10, -9.99, 30])
    _, cut = arm_cut(90, 0, model)
    pull(cut.body, model, lambda co: -10.305 < co.x < -9.995, -.3)
    cut_check.SAMPLES_MAX = 100
    try:
        assert len(model.verts) > cut_check.SAMPLES_MAX
        found = cut_check.surface(model, [cut.part, cut.body], 0, cut.faces)
    finally:
        cut_check.SAMPLES_MAX = 400_000
    missing = of_kind(found, "missing")
    assert missing and all(-10.4 < s["at"][0] < -9.9 for s in missing), found["spots"][:4]


@check
def wide_gap():
    for angle in (90, 60, 30):
        model, cut = arm_cut(angle, .8)
        for faces in (cut.faces, None):
            found = cut_check.surface(model, [cut.part, cut.body], .4, faces)
            assert of_kind(found, "missing") and not of_kind(found, "added"), (angle,
                                                                               found["spots"])


@check
def past_corner():
    model = figure()
    cut = cuts.split(model, TWO, PICK, gap=.4)
    # along the first face's plane x = 17, just below the corner at z = 35.3 and near the part
    body = subtract(cut.body, block((.4, 40, .6), (17, 0, 34.6)))
    found = cut_check.surface(model, [cut.part, body], .4, cut.faces)
    missing = of_kind(found, "missing")
    assert missing and all(abs(s["at"][0] - 17) < .3 and 33 < s["at"][2] < 35 for s in missing), (
        found["spots"][:4])


@check
def lost_hip():
    model = figure()
    cut = cuts.split(model, ONE, PICK, gap=.4)
    co, normal = cut.faces[0]
    # a 0.4 mm slab on the cut plane itself, down at the hip
    centre = Vector((19, 0, 5))
    centre -= normal * (centre - co).dot(normal)
    slab = block((.4, 40, 22))
    slab.transform(Matrix.Translation(centre)
                   @ Vector((1, 0, 0)).rotation_difference(normal).to_matrix().to_4x4())
    body = subtract(cut.body, slab)
    found = cut_check.surface(model, [cut.part, body], .4, cut.faces)
    missing = of_kind(found, "missing")
    assert any(s["at"][2] < 16 for s in missing), found["spots"][:4]


@check
def folded_model():
    model = join(ico((0, 0, 0), 10, subdivisions=4), ico((12, 6, 0), 10, subdivisions=4))
    for gap in (0, .4):
        cut = cuts.split(model, [(Vector((6, 0, 0)), Vector((1, 0, 0)))], Vector((22, 0, 0)),
                         gap=gap)
        assert cut.healed
        with healing() as calls:
            no_spots(model, [cut.part, cut.body], gap, cut.faces, gap)
        assert len(calls) == 1, calls
    # the inner folds excuse nothing on the outside
    for v in cut.body.verts:
        if (v.co - Vector((-10, 0, 0))).length < 3:
            v.co.x += .5
    found = cut_check.surface(model, [cut.part, cut.body], .4, cut.faces)
    assert near(of_kind(found, "missing"), (-10, 0, 0), 4), found["spots"][:4]
    # open air beside a sample settles it, whatever the healed model says
    with healing(lambda: box(200)) as calls:
        found = cut_check.surface(model, [cut.part, cut.body], .4, cut.faces)
    assert calls and near(of_kind(found, "missing"), (-10, 0, 0), 4), found["spots"][:4]


@check
def lost_surface():
    model = join(box(20), inward(box(16)))
    cut = cuts.split(box(20), [(Vector(), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    with healing(lambda: box(20)):  # a healing that fills the cavity
        found = cut_check.surface(model, [cut.part, cut.body], 0, cut.faces)
    missing = of_kind(found, "missing")
    assert missing and abs(missing[0]["worst_mm"] - 2) < .05, found["spots"][:4]


@check
def spots():
    # each of the 26 bumps gives an added spot, and a missing one where the surface was
    model, cut = arm_cut(90, 0)
    for i in range(25):
        x, turn = -28 + i, i * 2.4
        bump(cut.body, (x, 8 * math.cos(turn), 8 * math.sin(turn)), .3 + i * .02, .8)
    bump(cut.part, (20, 0, 8), 2)
    found = cut_check.surface(model, [cut.part, cut.body], 0, cut.faces)
    assert set(found) == {"spots", "spots_total", "spacing_mm", "excused"}, set(found)
    listed = found["spots"]
    assert len(listed) == cut_check.SPOTS_MAX == 20 and found["spots_total"] == 52, (
        len(listed), found["spots_total"])
    assert [s["id"] for s in listed] == list(range(1, 21))
    worst = [s["worst_mm"] for s in listed]
    assert worst == sorted(worst, reverse=True), worst
    assert set(listed[0]) == {"id", "kind", "at", "size_mm", "worst_mm"}
    assert near(listed[:1], (20, 0, 10), 1) and 1 < listed[0]["size_mm"][0] < 5, listed[0]
    json.dumps(found)


# ------------------------------------------------------------------ pictures, pieces and swing

@check
def outline_rules():
    none = np.zeros((0, 2))
    solid = np.zeros((200, 200), bool)
    solid[50:150, 50:150] = True
    for wide, counted in ((3, False), (4, True)):  # a square of 4 pixels is over 0.1 mm
        pieces = solid.copy()
        pieces[80:120, 150:150 + wide] = True
        found = cut_check.outline(solid, pieces, PX, 0, none)
        assert (found["added_mm2"] > 0) == counted and found["missing_mm2"] == 0, (wide, found)
        assert len(found["areas"]) == counted, found
    assert set(found) == {"added_mm2", "missing_mm2", "areas"}, set(found)
    assert abs(found["added_mm2"] - 160 * PX ** 2) < 1e-9, found
    at = found["areas"][0]["at_px"]
    assert 150 <= at[0] < 154 and 80 <= at[1] < 120, found
    pieces = solid.copy()  # an L, whose middle is outside it, with a square at two corners
    pieces[10:50, 50:54] = pieces[10:14, 50:130] = True
    pieces[14:22, 130:138] = pieces[2:10, 130:138] = True
    pieces[160:168, 60:68] = True
    areas = cut_check.outline(solid, pieces, PX, 0, none)["areas"]
    assert [round(a["mm2"] / PX ** 2) for a in areas] == [160 + 320 - 16 + 64 + 64, 64], areas
    assert all(pieces[a["at_px"][1], a["at_px"][0]] and not solid[a["at_px"][1], a["at_px"][0]]
               for a in areas), areas
    bitten = solid.copy()
    bitten[50:70, 50:70] = False
    bitten[150:162, 80:92] = True
    areas = cut_check.outline(solid, bitten, PX, 0, none)["areas"]
    assert [a["kind"] for a in areas] == ["missing", "added"], areas
    slot = solid.copy()
    slot[:, 92:108] = False  # 0.8 mm
    found = cut_check.outline(solid, slot, PX, .4, none)
    assert found["missing_mm2"] > 1 and found["added_mm2"] == 0, found
    slot = solid.copy()
    slot[:, 96:104] = False  # the planned 0.4 mm
    assert passed(cut_check.outline(solid, slot, PX, .4, none))
    wide = solid.copy()
    wide[:, 90:110] = False
    rows, cols = np.mgrid[50:150:4, 90:110:4]
    points = np.stack((cols.ravel() + .5, rows.ravel() + .5), 1)
    assert passed(cut_check.outline(solid, wide, PX, .4, points))
    assert not passed(cut_check.outline(solid, wide, PX, .4, points[:len(points) // 2]))
    flared = solid.copy()
    flared[80:120, 150:160] = True
    over = np.array([[155, 100]])
    assert cut_check.outline(solid, flared, PX, .4, over)["added_mm2"] > 0, "added was excused"
    full = np.ones((40, 40), bool)  # a picture filled to its edge closes to itself
    assert passed(cut_check.outline(full, full, PX, .4, none))


@check
def huge_triangles():
    # the grid count comes from the area: a 600 mm box stays within the cap
    found = no_spots(box(600), [box(600)], 0)
    assert .5 < found["spacing_mm"] < 3, found["spacing_mm"]


@check
def many_small_triangles():
    # 720,000 triangles just over the spacing, with a 40 mm flat one among them: the three points
    # each must have do not coarsen the grid, so a small pad on the large one is still sampled
    side = 600
    along = np.arange(side + 1) * .4  # legs of 0.4 mm, so a longest side of 0.57 mm
    x, y = np.meshgrid(along, along, indexing="ij")
    verts = np.stack((x, y, np.zeros_like(x)), -1).reshape(-1, 3)
    at = np.arange(len(verts)).reshape(x.shape)
    a, b, c, d = (m.ravel() for m in (at[:-1, :-1], at[1:, :-1], at[1:, 1:], at[:-1, 1:]))
    tris = np.concatenate((np.stack((a, b, c), 1), np.stack((a, c, d), 1),
                           [np.arange(3) + len(verts)]))
    verts = np.concatenate((verts, [(0, 0, 10), (40, 0, 10), (0, 40, 10)]))
    points, of, spacing = cut_check._fill(verts, tris)
    assert spacing < .7, spacing
    large = points[of == len(tris) - 1][:, :2]
    for corner in ((5, 5), (12.3, 20.7), (30, 4.2), (1, 36.5)):  # pads of 1 mm
        assert ((large >= corner) & (large <= np.add(corner, 1))).all(1).any(), corner


@check
def crumb():
    model = figure()
    cut = cuts.split(model, ONE, PICK)
    found = cut_check.solid([cut.part, cut.body], model)
    assert found == [{"closed": True, "bodies": 1, "crumbs": 0, "verdict": "pass"}] * 2, found
    loose = cut_check.solid([cut.part, join(cut.body, box(.79, (60, 0, 0)))], model)
    assert loose[1] == {"closed": True, "bodies": 2, "crumbs": 1, "verdict": "fail"}, loose
    assert loose[0]["verdict"] == "pass"
    two = cut_check.solid([join(cut.body, box(5, (60, 0, 0)))], model)
    assert two == [{"closed": True, "bodies": 2, "crumbs": 0, "verdict": "fail"}], two
    opened = cut.part.copy()
    opened.faces.ensure_lookup_table()
    bmesh.ops.delete(opened, geom=[opened.faces[0]], context="FACES")
    found = cut_check.solid([opened], model)[0]
    assert not found["closed"] and found["verdict"] == "fail", found
    hollow = join(box(20), inward(box(16)))
    assert cut_check.solid([hollow], hollow) == [
        {"closed": True, "bodies": 1, "crumbs": 0, "verdict": "pass"}], "a cavity is a body"


@check
def overlapping():
    for gap in (0, .4):
        model = figure()
        cut = cuts.split(model, TWO, PICK, gap=gap)
        assert cut_check.overlap([cut.part, cut.body]) is None, gap
    cut = cuts.split(figure(), ARM, PICK)
    cut.part.transform(Matrix.Translation(-cut.faces[0][1] * .3))
    found = cut_check.overlap([cut.body, cut.part])
    assert found and found["pieces"] == [0, 1] and .1 < found["depth_mm"] < .35, found
    assert abs(found["at"][0] - 21.5) < .5, found
    json.dumps(found)
    ring = join(box(20), inward(box(16)))
    assert cut_check.overlap([ring, box(10)]) is None, "a cavity counted as solid"


X, Z = Vector((1, 0, 0)), Vector((0, 0, 1))


@check
def swing_clear():
    _, cut = arm_cut(90, .4)
    found = cut_check.swing(cut.part, [cut.body], Vector(), X, 0, 360)
    assert found == {"verdict": "pass", "touch_deg": [None, None], "at": None, "step_deg": 2.0}, (
        found)


def plate(turn=0, above=False):
    """A plate along x from 5 to 10, 1 mm thick, on one side of the plane at `turn` degrees."""
    return block((5, 1, 6), (7.5, .5 if above else -.5, 0), turn)


@check
def swing_hits():
    found = cut_check.swing(plate(), [plate(40, True)], Vector(), Z * 3, -90, 90)
    assert found["verdict"] == "fail" and found["touch_deg"][0] is None, found
    assert abs(found["touch_deg"][1] - 40) <= found["step_deg"] <= 2, found
    at = Vector(found["at"])
    assert abs(math.degrees(math.atan2(at.y, at.x)) - 40) < 3, found
    back = cut_check.swing(plate(above=True), [plate(-40)], Vector(), Z, -90, 90)
    assert back["touch_deg"][1] is None and abs(back["touch_deg"][0] + 40) <= back["step_deg"], back
    json.dumps(found)
    far = block((5, 1, 6), (45, 0, 0))  # out of the plate's reach
    assert cut_check.swing(plate(), [far], Vector(), Z, -180, 180)["verdict"] == "pass"
    step = cut_check.swing(block((1, 1, 1), (100, 0, 0)), [block((1, 1, 1), (0, 100, 0))],
                           Vector(), Z, 0, 20)["step_deg"]
    assert abs(step - math.degrees(1 / math.hypot(100.5, .5))) < .01, step


@check
def swing_middle():
    # the pin meets the middle of a face 40 mm square, well away from its corners and edges
    face = block((40, 1, 40), (22, -.5, 0))
    pin = block((1, 1, 1), (22, .5, 0), 30)
    found = cut_check.swing(face, [pin], Vector(), Z, -90, 90)
    assert found["verdict"] == "fail" and found["touch_deg"][0] is None, found
    assert 30 <= found["touch_deg"][1] <= 30 + found["step_deg"], found


@check
def swing_end():
    found = cut_check.swing(plate(), [plate(40.7, True)], Vector(), Z, 0, 41)
    assert found["step_deg"] == 2 and found["touch_deg"] == [None, 41], found
    found = cut_check.swing(plate(above=True), [plate(-40.7)], Vector(), Z, -41, 0)
    assert found["touch_deg"] == [-41, None], found


@check
def fold_limits():
    uncut = box(20)
    with healing(lambda: box(20)):
        found = cut_check._inner_folds(uncut, cuts.solid_of(uncut),
                                       np.array([(0, 0, 9.95), (0, 0, 8), (0, 0, 12)], float),
                                       np.zeros((3, 3)))
    assert found.tolist() == [False, True, False], found


@check
def step_floor():
    step = cut_check.swing(block((1, 1, 1), (300, 0, 0)), [block((1, 1, 1), (0, 300, 0))],
                           Vector(), Vector((0, 0, 1)), 0, 5)["step_deg"]
    assert step == .25, step


@check
def pinched_pieces():
    # a surface that touches itself along an edge: closed, one body, nothing lost or shared
    model = two_boxes()
    for gap in (0, .4):
        cut = cuts.split(model, [(Vector(), Vector((0, 1, 0)))], Vector((0, 10, 0)), gap=gap)
        pieces = [cut.part, cut.body]
        good(model, cut, gap, gap)
        found = cut_check.solid(pieces, model)
        assert found == [{"closed": True, "bodies": 1, "crumbs": 0, "verdict": "pass"}] * 2, found
        assert cut_check.overlap(pieces) is None, gap


@check
def pinched_shell_is_one_body():
    bm = pinched(box(20), box(20, (20, 0, 20)))
    assert cut_check.solid([bm], bm)[0]["bodies"] == 1


@check
def pinched_edge_inside_the_gap():
    # half of one box hangs on the part by the edge alone, which the gap takes: it is reported
    model = two_boxes()
    cut = cuts.split(model, [(Vector((10, 0, 10)), Vector((1, 0, -1)).normalized())],
                     Vector((10, 0, -10)), gap=.4)
    found = cut_check.surface(model, [cut.part, cut.body], .4, cut.faces)
    assert near(of_kind(found, "missing"), (30, 0, 10), 15), found["spots"][:4]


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

"""Test-only: check the cut on made-up meshes, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_cut_rules.py -- <out.json>

Writes {check name: "ok" or the traceback}.
"""
import functools
import json
import math
import random
import struct
import sys
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts" / "blender"
sys.path.append(str(SCRIPTS))

import cuts  # noqa: E402
import ops  # noqa: E402

CHECKS = {}


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------ meshes

def ico(centre, radius, scale=(1, 1, 1), subdivisions=5):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=radius)
    bm.transform(Matrix.Translation(centre) @ Matrix.Diagonal((*scale, 1)))
    bm.normal_update()
    return bm


def box(size, centre=(0, 0, 0)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.transform(Matrix.Translation(centre))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.normal_update()
    return bm


def inward(bm):
    bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    bm.normal_update()
    return bm


def join(*meshes):
    out = bmesh.new()
    for bm in meshes:
        mesh = bpy.data.meshes.new("part")
        bm.to_mesh(mesh)
        out.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
    out.normal_update()
    return out


@functools.cache
def figure_mesh():
    """A body with an arm at z = 40 and a hip at z = 5; both cross x = 19."""
    ops.clear_scene()
    body = ops.temp_object("body", ico((0, 0, 30), 20, (1, .8, 1.5)))
    for centre, radius in (((24, 0, 40), 8), ((22, 0, 5), 9)):
        limb = ops.temp_object("limb", ico(centre, radius, (1.6, .8, .8)))
        ops.boolean(body, limb, "UNION")
        ops.drop_object(limb)
    bm = bmesh.new()
    bm.from_mesh(body.data)
    ops.drop_object(body)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
    bm.normal_update()
    return bm


def figure():
    return figure_mesh().copy()


PICK = Vector((36, 2, 42))
ONE = [(Vector((19, 0, 40)), Vector((1, 0, .05)).normalized())]
TWO = [(Vector((17, 0, 40)), Vector((1, 0, 0))), (Vector((0, 0, 35.3)), Vector((0, 0, 1)))]
THREE = [TWO[0], (Vector((0, 0, 35.3)), Vector((0, .1, 1)).normalized()),
         (Vector((0, -3, 0)), Vector((0, 1, 0)))]


# ------------------------------------------------------------------ measures

def shut(bm):
    return bool(bm.faces) and all(len(e.link_faces) == 2 for e in bm.edges)


def even(bm):
    """Closed, where two folds of the surface may touch along an edge."""
    return bool(bm.faces) and all(len(e.link_faces) >= 2 and len(e.link_faces) % 2 == 0
                                  for e in bm.edges)


def volume(bm):
    return bm.calc_volume(signed=True)


def cap_faces(bm, number=None):
    layer = bm.faces.layers.int["fab_cap"]
    return [f for f in bm.faces if (f[layer] == number if number else f[layer] > 0)]


def numbers(bm):
    layer = bm.faces.layers.int["fab_cap"]
    return sorted({f[layer] for f in bm.faces} - {0})


def assert_pieces(cut, model, tolerance=.01):
    assert shut(cut.part) and shut(cut.body), "a piece is open"
    assert volume(cut.part) > 0 and volume(cut.body) > 0, (volume(cut.part), volume(cut.body))
    lost = volume(cut.part) + volume(cut.body) - volume(model)
    assert abs(lost) <= tolerance, f"volumes are off by {lost} mm3"


def refused(reason, *args, **kwargs):
    try:
        cuts.split(*args, **kwargs)
    except cuts.CutFailed as refusal:
        assert reason in str(refusal), f"refused for another reason: {refusal}"
    else:
        raise AssertionError(f"not refused: {reason}")


# ------------------------------------------------------------------ checks

@check
def aims_at_the_pick():
    faces = cuts.aim([(Vector((10, 0, 0)), Vector((-3, 0, 0)))], Vector((12, 1, 1)))
    assert faces == [(Vector((10, 0, 0)), Vector((1, 0, 0)))], faces


def figure_cut(planes):
    model = figure()
    cut = cuts.split(model, planes, PICK)
    assert_pieces(cut, model)
    expected = list(range(1, len(planes) + 1))
    assert numbers(cut.part) == expected and numbers(cut.body) == expected, (
        numbers(cut.part), numbers(cut.body))
    assert not cut.healed and abs(cut.nudge_mm) <= .04
    assert min(v.co.z for v in cut.part.verts) > 25, "the hip left the body"
    low = [v.co.x for v in cut.body.verts if v.co.z < 15]
    assert abs(max(low) - max(v.co.x for v in model.verts if v.co.z < 15)) < 1e-4, "the hip changed"
    return cut


@check
def one_face():
    cut = figure_cut(ONE)
    area = sum(f.calc_area() for f in cap_faces(cut.part))
    assert abs(cut.cap_area_mm2 - area) < 1e-3 and area > 50, (cut.cap_area_mm2, area)
    co, no = cut.faces[0]
    assert cut.rim and all(abs((p - co).dot(no)) < 1e-4 for edge in cut.rim for p in edge), "rim"
    ends = [tuple(round(c, 4) for c in p) for edge in cut.rim for p in edge]
    assert all(ends.count(p) == 2 for p in ends), "the rim is not a closed loop"


@check
def two_faces():
    figure_cut(TWO)


@check
def three_faces():
    figure_cut(THREE)


def random_planes(count):
    u = random.uniform
    return [(Vector((17 + random.random() * 4, 0, 40)),
             Vector((1, u(-.3, .3), u(-.3, .3))).normalized()),
            (Vector((19, 0, 35 + random.random() * 3)),  # on the arm, so that it reaches the part
             Vector((u(-.2, .2), u(-.2, .2), 1)).normalized()),
            (Vector((0, -5 + random.random() * 4, 40)),
             Vector((0, 1, u(-.2, .2))).normalized())][:count]


def all_close(model, cases, pick):
    failed = []
    for k, planes in enumerate(cases):
        try:
            assert_pieces(cuts.split(model, planes, pick), model, .01 + 1e-5 * volume(model))
        except (cuts.CutFailed, AssertionError) as exc:
            failed.append((k, len(planes), str(exc)))
    assert not failed, f"{len(failed)} of {len(cases)} failed: {failed}"


@check
def random_cuts():
    random.seed(3)
    all_close(figure(), [random_planes(random.choice((1, 2, 3))) for _ in range(40)], PICK)


@check
def random_cuts_far_from_the_origin():
    random.seed(3)
    move = Vector((200, 200, 200))
    model = figure()
    model.transform(Matrix.Translation(move))
    all_close(model, [[(co + move, no) for co, no in random_planes(2)] for _ in range(12)],
              PICK + move)


def repaired_hollow_box(folder):
    """A 20 mm box with a 2 mm wall, as repair saves it: the cavity's faces point outward."""
    bm = join(box(20), inward(box(16)))
    data = b"\0" * 80 + struct.pack("<I", len(bm.faces))
    for f in bm.faces:
        data += struct.pack("<12fH", *f.normal, *[c for v in f.verts for c in v.co], 0)
    stl, blend = Path(folder) / "hollow.stl", Path(folder) / "hollow.blend"
    stl.write_bytes(data)
    ops.op_repair({"input": str(stl), "outputs": {"blend": str(blend)}})
    out = bmesh.new()
    out.from_mesh(ops.get_model({"input": str(blend)}).data)
    return out


@check
def hollow():
    with tempfile.TemporaryDirectory() as folder:
        model = repaired_hollow_box(folder)
    truth = 20 ** 3 - 16 ** 3
    oriented = model.copy()
    assert cuts.orient(oriented) == 1
    assert abs(volume(oriented) - truth) < .01, volume(oriented)
    healed = cuts.heal(oriented)
    assert abs(volume(healed) - truth) <= .001 * truth, volume(healed)

    through = cuts.split(model, [(Vector((0, 0, 0)), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    assert_pieces(through, oriented)
    assert abs(through.cap_area_mm2 - (400 - 256)) < .1, through.cap_area_mm2
    assert abs(volume(through.part) - truth / 2) < .1, volume(through.part)

    under = cuts.split(model, [(Vector((0, 0, -9)), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    assert_pieces(under, oriented)
    assert abs(volume(under.body) - 400) < .1, volume(under.body)
    assert cuts.orient(under.part.copy()) == 1, "the cavity left the part"
    assert abs(volume(under.part) - (truth - 400)) < .1, volume(under.part)


@check
def gap():
    for planes in (ONE, TWO):
        model = figure()
        cut = cuts.split(model, planes, PICK, gap=.4)
        assert shut(cut.part) and shut(cut.body)
        assert volume(cut.part) + volume(cut.body) < volume(model) - 10
        for bm, side in ((cut.part, .2), (cut.body, -.2)):
            for number, (co, no) in enumerate(planes, 1):
                faces = cap_faces(bm, number)
                assert faces, f"no cut face {number}"
                off = max(abs((v.co - co).dot(no) - side) for f in faces for v in f.verts)
                assert off <= abs(cut.nudge_mm) + 1e-4, (number, side, off)


@check
def keeps_attributes():
    model = figure()
    slot = model.faces.layers.int.new("fab_slot")
    color = model.loops.layers.float_color.new("fab_color")
    for i, face in enumerate(model.faces):
        face[slot] = 1 + i % 4
        for loop in face.loops:
            loop[color] = (i % 7 / 7, i % 11 / 11, i % 13 / 13, 1)

    def key(face):
        return tuple(sorted(tuple(round(c, 3) for c in v.co) for v in face.verts))

    def values(bm, face):
        layer = bm.loops.layers.float_color["fab_color"]
        return (face[bm.faces.layers.int["fab_slot"]],
                sorted((tuple(round(c, 3) for c in l.vert.co), tuple(round(c, 4) for c in l[layer]))
                       for l in face.loops))

    cut = cuts.split(model, TWO, PICK)
    before = {key(f): values(model, f) for f in model.faces}
    for bm in (cut.part, cut.body):
        same = [f for f in bm.faces if key(f) in before]
        assert len(same) > 100, len(same)
        assert all(values(bm, f) == before[key(f)] for f in same), "a value changed"


@check
def cuts_a_piece_again():
    part = cuts.split(figure(), ONE, PICK).part
    cut = cuts.split(part, [(Vector((28, 0, 40)), Vector((1, 0, 0)))], PICK)
    assert_pieces(cut, part)
    assert numbers(cut.part) == [1] and numbers(cut.body) == [1], (numbers(cut.part),
                                                                  numbers(cut.body))


@check
def folded():
    # two shells that pass through each other where the plane cuts them
    model = join(ico((0, 0, 0), 10, subdivisions=4), ico((12, 6, 0), 10, subdivisions=4))
    slot = model.faces.layers.int.new("fab_slot")
    color = model.loops.layers.float_color.new("fab_color")
    for face in model.faces:
        face[slot] = 2
        for loop in face.loops:
            loop[color] = (.5, .25, 1, 1)
    cut = cuts.split(model, [(Vector((6, 0, 0)), Vector((1, 0, 0)))], Vector((22, 0, 0)))
    assert cut.healed
    for bm in (cut.part, cut.body):  # healing keeps the painted values
        layer = bm.faces.layers.int["fab_cap"]
        surface = [f for f in bm.faces if not f[layer]]
        assert {f[bm.faces.layers.int["fab_slot"]] for f in surface} == {2}
        corner = bm.loops.layers.float_color["fab_color"]
        assert {tuple(l[corner]) for f in surface for l in f.loops} == {(.5, .25, 1, 1)}
    assert shut(cut.part) and shut(cut.body) and volume(cut.part) > 0 and volume(cut.body) > 0
    # one shell pushed through itself at the plane
    model = ico((0, 0, 0), 10, subdivisions=4)
    for v in model.verts:
        if v.co.z > 7:
            v.co.z -= 22
    model.normal_update()
    try:
        cut = cuts.split(model, [(Vector((0, 0, -11)), Vector((0, 0, 1)))], Vector((10, 0, 0)))
    except cuts.CutFailed:
        return
    # the merged folds may touch along edges, which leaves no hole
    assert even(cut.part) and even(cut.body), "an open piece came back"


@check
def nudged():
    # the plane lies on the shoulder of a step, where no fill can close
    ops.clear_scene()
    base = ops.temp_object("base", box(20))
    post = ops.temp_object("post", box(10, (0, 0, 14)))
    ops.boolean(base, post, "UNION")
    ops.drop_object(post)
    model = bmesh.new()
    model.from_mesh(base.data)
    ops.drop_object(base)
    cut = cuts.split(model, [(Vector((0, 0, 10)), Vector((0, 0, 1)))], Vector((0, 0, 19)))
    assert cut.nudge_mm == .01 and not cut.healed, (cut.nudge_mm, cut.healed)
    assert abs(cut.faces[0][0].z - 10.01) < 1e-5 and cut.faces[0][1] == Vector((0, 0, 1)), cut.faces
    assert_pieces(cut, model)
    assert abs(volume(cut.part) - 100 * 8.99) < .01, volume(cut.part)


@check
def overlapping_shells():
    for x in (16, 20, 24):
        model = join(ico((0, 0, 30), 20, (1, .8, 1.5)), ico((x, 0, 40), 8, (1.6, .8, .8), 4))
        assert cuts.orient(model) == 0, x
        assert volume(model) > volume(ico((0, 0, 30), 20, (1, .8, 1.5))), x


@check
def crossing_shells_are_not_nested():
    # a bar with both ends inside the two arms of a notched block, and its middle out in the notch
    ops.clear_scene()
    block = ops.temp_object("block", box(20))
    notch = ops.temp_object("notch", box(10, (7, 0, 0)))
    ops.boolean(block, notch, "DIFFERENCE")
    ops.drop_object(notch)
    shape = bmesh.new()
    shape.from_mesh(block.data)
    ops.drop_object(block)
    bar = box(2)
    bar.transform(Matrix.Translation((6, 0, 0)) @ Matrix.Diagonal((1, 1, 8, 1)))
    assert cuts.orient(join(shape, bar)) == 0


@check
def a_face_that_does_not_touch_the_part():
    # the second plane crosses the top of the body, which the first has already left behind
    refused("cut face 2 does not touch the part; leave it out or move it", figure(),
            [ONE[0], (Vector((0, 0, 55)), Vector((0, 0, -1)))], PICK)


@check
def a_lump_in_a_cavity_goes_with_the_part():
    model = join(box(20), inward(box(16)), box(4))
    cut = cuts.split(model, [(Vector((0, 0, -9)), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    assert_pieces(cut, model)
    assert abs(volume(cut.body) - 400) < .01, volume(cut.body)
    assert abs(volume(cut.part) - (20 * 20 * 19 - 16 ** 3 + 4 ** 3)) < .01, volume(cut.part)


@check
def winding():
    two = cuts.solid_of(join(ico((0, 0, 0), 10), ico((12, 0, 0), 10)))
    for point in ((6, .1, .1), (6, 0, 0), (0, 0, 0), (12, 0, 0)):
        assert not cuts.is_outside(two, Vector(point)), point
    assert cuts.is_outside(two, Vector((30, 0, 0)))
    shell = join(ico((0, 0, 0), 10), ico((0, 0, 0), 5))
    assert cuts.orient(shell) == 1
    hollowed = cuts.solid_of(shell)
    assert cuts.is_outside(hollowed, Vector((0, 0, 0)))
    assert not cuts.is_outside(hollowed, Vector((7, 0, 0)))


@check
def refusals():
    up = Vector((0, 0, 1))
    mid = [(Vector((0, 0, 0)), up)]
    top = Vector((0, 0, 10))
    refused("away from the surface", box(20), mid, Vector((0, 0, 13)))
    refused("misses", box(20), [(Vector((0, 0, 30)), up)], top)
    refused("flat side", box(20), [(Vector((0, 0, 10)), up)], Vector((10, 0, 0)))
    open_box = box(20)
    open_box.faces.ensure_lookup_table()
    bmesh.ops.delete(open_box, geom=[open_box.faces[0]], context="FACES")
    refused("not closed", open_box, mid, top)


# ------------------------------------------------------------------ pinched edges

def pinched(*meshes):
    """The meshes joined into one, so that boxes which share an edge share its vertices."""
    bm = join(*meshes)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
    bm.normal_update()
    return bm


def numbers_of(bm, edge):
    """The cut face numbers of the faces on an edge."""
    layer = bm.faces.layers.int["fab_cap"]
    return sorted(f[layer] for f in edge.link_faces)


def two_boxes():
    """Two 20 mm boxes that share the edge along y at x = 10, z = 10."""
    bm = pinched(box(20), box(20, (20, 0, 20)))
    assert sorted(len(e.link_faces) for e in bm.edges)[-2:] == [2, 4], "no pinched edge"
    return bm


def cut_pinched(plane, pick, gaps=(0, .4)):
    model = two_boxes()
    co, normal = Vector(plane[0]), Vector(plane[1]).normalized()
    for gap_mm in gaps:
        cut = cuts.split(model, [(co, normal)], Vector(pick), gap=gap_mm)
        assert even(cut.part) and even(cut.body), "a piece is open"
        assert volume(cut.part) > 0 and volume(cut.body) > 0
        planned = gap_mm * cut.cap_area_mm2
        lost = volume(model) - volume(cut.part) - volume(cut.body)
        assert abs(lost - planned) <= .01, (gap_mm, lost, planned)
    return cut


@check
def pinched_part():
    # the upper half of one box, and the whole of the other, which hangs on it by the edge
    cut = cut_pinched(((0, 0, 0), (0, 0, 1)), (0, 0, 10))
    assert abs(volume(cut.part) - (400 * 9.8 + 8000)) < .01, volume(cut.part)
    assert max(len(e.link_faces) for e in cut.part.edges) == 4


@check
def pinched_body():
    cut = cut_pinched(((0, 0, 20), (0, 0, 1)), (20, 0, 30))
    assert abs(volume(cut.part) - 400 * 9.8) < .01, volume(cut.part)
    assert max(len(e.link_faces) for e in cut.body.edges) == 4


@check
def pinched_edge_across_the_cut():
    # the plane crosses the shared edge: the cut face is two squares that meet at a corner
    cut = cut_pinched(((0, 0, 0), (0, 1, 0)), (0, 10, 0))
    assert abs(cut.cap_area_mm2 - 800) < .01, cut.cap_area_mm2
    holed = cut_pinched(((0, 0, 0), (0, 1, 0)), (0, 10, 0), (0,))
    assert numbers(holed.part) == [1] and len(holed.rim) >= 8, len(holed.rim)


@check
def pinched_edge_in_the_cut():
    # the plane holds the whole shared edge and crosses both boxes there
    cut = cut_pinched(((10, 0, 10), (1, 0, -1)), (10, 0, -10), (0,))
    # the shared edge has four faces, two of them cut faces, so it is part of the cut's rim
    shared = [e for e in cut.part.edges if len(e.link_faces) == 4]
    assert shared and any(numbers_of(cut.part, e) == [0, 0, 1, 1] for e in shared), (
        [numbers_of(cut.part, e) for e in shared])
    ends = {frozenset((tuple(a), tuple(b))) for a, b in cut.rim}
    assert all(frozenset(tuple(v.co) for v in e.verts) in ends for e in shared), cut.rim


@check
def pinched_cavity_goes_with_the_part():
    cavity = pinched(box(4, (0, 0, -2)), box(4, (4, 0, 2)))
    model = join(box(20), inward(cavity))
    cut = cuts.split(model, [(Vector((0, 0, -9)), Vector((0, 0, 1)))], Vector((0, 0, 10)))
    assert even(cut.part) and even(cut.body)
    assert abs(volume(cut.body) - 400) < .01, volume(cut.body)
    assert abs(volume(cut.part) - (20 * 20 * 19 - 128)) < .01, volume(cut.part)


@check
def three_faces_on_an_edge():
    # a wall across the inside of a box: no edge has one face, and the wall's sides have three
    model = box(20)
    halved = bmesh.ops.bisect_plane(model, geom=[*model.verts, *model.edges, *model.faces],
                                    dist=1e-6, plane_co=(0, 0, 0), plane_no=(0, 0, 1))
    loop = [e for e in halved["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
    bmesh.ops.contextual_create(model, geom=loop)
    model.normal_update()
    assert {len(e.link_faces) for e in model.edges} == {2, 3}
    refused("not closed", model, [(Vector((0, 0, 5)), Vector((0, 0, 1)))], Vector((0, 0, 10)))


# ------------------------------------------------------------------ holes and paint

def subtract(bm, cutter_bm):
    target, cutter = ops.temp_object("piece", bm), ops.temp_object("cutter", cutter_bm)
    ops.boolean(target, cutter, "DIFFERENCE")
    out = bmesh.new()
    out.from_mesh(target.data)
    ops.drop_object(cutter)
    ops.drop_object(target)
    return out


def hole(at, diameter=(5, 5), depth=(6, 8), face=1):
    return cuts.Hole(face, None if at is None else Vector(at), diameter, depth)


def drill(cut, *holes, margin=1.2, cover=1.0):
    return cuts.drill(cut, list(holes), margin, cover)


def box_cut(normal=(0, 0, 1), size=20, pick=(0, 0, 10), **kwargs):
    return cuts.split(box(size), [(Vector(), Vector(normal).normalized())], Vector(pick), **kwargs)


def prism(diameter, depth):
    """The volume of a 64-sided prism."""
    return 32 * (diameter / 2) ** 2 * math.sin(2 * math.pi / 64) * depth


@check
def hole_pair():
    for gap_mm in (0, .4):
        normal = Vector((.2, .1, 1)).normalized()
        cut = box_cut(normal, size=30, pick=(0, 0, 15), gap=gap_mm)
        before = volume(cut.part), volume(cut.body)
        at = Vector((2, 1, 0))
        at -= normal * at.dot(normal)
        found = drill(cut, hole(at))
        assert [sorted(d) for d in found] == [["at", "depth", "diameter", "face"]], found
        assert found[0]["face"] == 1 and (Vector(found[0]["at"]) - at).length < .05, found
        json.dumps(found)
        co = cut.faces[0][0]
        for bm, side, deep, was in ((cut.part, 1, 6, before[0]), (cut.body, -1, 8, before[1])):
            assert shut(bm), "a drilled piece is open"
            drop = was - volume(bm)
            assert abs(drop - prism(5, deep)) <= .01 * prism(5, deep), (gap_mm, deep, drop)
            wall = []  # the hole's vertices: on the line through `at`, to this depth
            for v in {v for f in cap_faces(bm, 1) for v in f.verts}:
                along = (v.co - co).dot(normal)
                radial = ((v.co - at) - normal * (v.co - at).dot(normal)).length
                if abs(radial - 2.5) < 1e-3:
                    wall.append(side * along - gap_mm / 2)
            assert len(wall) >= 128, len(wall)
            assert abs(min(wall)) < 1e-3 and abs(max(wall) - deep) < 1e-3, (min(wall), max(wall))


@check
def hole_left_out():
    cut = box_cut()
    before = volume(cut.part), volume(cut.body)
    drill(cut, hole((0, 0, 0), depth=(0, 8)))
    assert volume(cut.part) == before[0] and before[1] - volume(cut.body) > 100


@check
def hole_default_place():
    cut = box_cut(pick=(10, 0, 5))
    found = drill(cut, hole(None))
    assert Vector(found[0]["at"]).length < 1e-4, found
    ring = cuts.split(join(box(20), inward(box(16))), [(Vector(), Vector((0, 0, 1)))],
                      Vector((0, 0, 10)))
    try:
        drill(ring, hole(None, (1, 1), (1, 1)))
    except cuts.CutFailed as refusal:
        assert "place" in str(refusal), refusal
    else:
        raise AssertionError("a hole over nothing was drilled")


def hole_says(words, cut, *holes):
    before = volume(cut.part), volume(cut.body)
    try:
        drill(cut, *holes)
    except cuts.CutFailed as refusal:
        assert all(word in str(refusal) for word in words), f"{words}: {refusal}"
    else:
        raise AssertionError(f"not refused: {words}")
    assert (volume(cut.part), volume(cut.body)) == before, "a refused hole changed a piece"


@check
def hole_refused():
    # to its side, then past its end; the wall is in the reason
    hole_says(("part", "0.70 mm", "side"), box_cut(), hole((6.8, 0, 0), depth=(6, 0)))
    hole_says(("body", "0.50 mm", "end"), box_cut(), hole((0, 0, 0), depth=(6, 9.5)))
    drill(box_cut(), hole((0, 0, 0), depth=(8.9, 8.9)))  # 1.1 mm: over cover, under margin
    drill(box_cut(), hole((6.2, 0, 0)))  # 1.3 mm to the side
    # just under the need: rounded down, so the wall left never reads as enough
    hole_says(("leaves 1.19 mm", "needs 1.2 mm"), box_cut(), hole((6.304, 0, 0), depth=(6, 0)))
    # a part that tapers: sound at half the depth, out near the end
    cone = bmesh.new()
    bmesh.ops.create_cone(cone, cap_ends=True, cap_tris=True, segments=64, radius1=15,
                          radius2=2, depth=30, matrix=Matrix.Translation((0, 0, 5)))
    taper = cuts.split(cone, [(Vector(), Vector((0, 0, 1)))], Vector((0, 0, 20)))
    drill(cuts.split(cone, taper.faces, Vector((0, 0, 20))), hole((0, 0, 0), depth=(8.75, 0)))
    hole_says(("part", "side"), taper, hole((0, 0, 0), depth=(17.5, 0)))
    # out through a second cut face
    corner = cuts.split(box(20), [(Vector(), Vector((0, 0, 1))), (Vector(), Vector((1, 0, 0)))],
                        Vector((10, 0, 5)))
    hole_says(("part", "0.50 mm"), corner, hole((3, 0, 0), depth=(6, 0)))
    hole_says(("another hole", "0.50 mm"), box_cut(), hole((-3, 0, 0)), hole((2.5, 0, 0)))
    for place in ((0, 0, 3), (15, 0, 0)):
        hole_says(("not on cut face 1",), box_cut(), hole(place))
    hole_says(("cut face 2",), box_cut(), hole((0, 0, 0), face=2))


def points(bm):
    return {tuple(v.co) for v in bm.verts}


def drilled_clean(cut, holes, **kwargs):
    """Drill, then check each piece: closed, its old vertices where they were, its old shells and
    edge counts kept, and only the bores' volume gone."""
    pieces = (cut.part, cut.body)
    before = [(points(bm), volume(bm), len(cuts._shells(list(bm.faces))),
               sum(len(e.link_faces) != 2 for e in bm.edges)) for bm in pieces]
    drill(cut, *holes, **kwargs)
    for side, (bm, (old, was, shells, bad)) in enumerate(zip((cut.part, cut.body), before)):
        assert shut(bm) == (bad == 0) and even(bm), "a drilled piece is open"
        assert old <= points(bm), "a vertex moved or went"
        assert len(cuts._shells(list(bm.faces))) == shells, "a shell was added or lost"
        assert sum(len(e.link_faces) != 2 for e in bm.edges) == bad, "new bad edges"
        bores = sum(prism(h.diameter[side], h.depth[side]) for h in holes)
        assert abs(was - volume(bm) - bores) <= .01 * bores, (side, was - volume(bm), bores)


@check
def two_holes_in_one_face():
    drilled_clean(box_cut(size=30, pick=(0, 0, 15)),
                  [hole((-6, 0, 0)), hole((6, 2, 0), (4, 6), (3, 9))])


@check
def holes_on_two_faces():
    cut = cuts.split(box(30), [(Vector(), Vector((0, 0, 1))), (Vector(), Vector((1, 0, 0)))],
                     Vector((15, 0, 7)))
    drilled_clean(cut, [hole((7.5, 0, 0), depth=(3, 3)), hole((0, 0, 7.5), depth=(3, 3), face=2)])


@check
def hole_in_a_ring():
    ring = cuts.split(join(box(30), inward(box(10))), [(Vector(), Vector((0, 0, 1)))],
                      Vector((0, 0, 15)))
    drilled_clean(ring, [hole((10, 0, 0))])
    assert abs(sum(f.calc_area() for f in cap_faces(ring.part)
                   if all(abs(v.co.z) < 1e-4 for v in f.verts)) - (800 - prism(5, 1))) < .01


def cube_void(size, centre):
    """A 30 mm box with a cubic hollow, cut through its middle: the part is the upper half."""
    model = join(box(30), inward(box(size, centre)))
    return cuts.split(model, [(Vector(), Vector((0, 0, 1)))], Vector((0, 0, 15)))


HOLLOW = ("hole on cut face 1 runs into a hollow in the part",)


@check
def hole_over_a_void_at_the_mouth():
    hole_says(HOLLOW, cube_void(1, (2, 0, 0)), hole((0, 0, 0), (10, 10), (8, 0)))


@check
def hole_around_a_bubble():
    hole_says(HOLLOW, cube_void(1, (0, 0, 3)), hole((0, 0, 0), (10, 10), (8, 0)))


@check
def hole_across_a_thin_hollow():
    # a thin rod of a hollow that passes between the wall samples, with no corner inside the hole
    u = Vector((0, 0, 1)).orthogonal().normalized()
    turn = Matrix.Rotation(math.radians(7.5), 4, "Z") @ u.to_track_quat("X", "Z").to_matrix().to_4x4()
    rod = box(1)
    rod.transform(Matrix.Translation((0, 0, 3.25)) @ turn @ Matrix.Diagonal((16, .05, .05, 1)))
    model = join(box(30), inward(rod))
    cut = cuts.split(model, [(Vector(), Vector((0, 0, 1)))], Vector((0, 0, 15)))
    try:
        drill(cut, hole((0, 0, 0), (10, 10), (8, 0)), margin=.4, cover=.4)
    except cuts.CutFailed as refusal:
        assert HOLLOW[0] in str(refusal), refusal
    else:
        raise AssertionError("drilled through a thin hollow")


@check
def hole_clear_of_a_void():
    for at in ((7.2, 0, 0), (7.2, 0, 3)):
        drilled_clean(cube_void(1, at), [hole((0, 0, 0), (10, 10), (8, 8))])


@check
def hole_beside_crossing_folds():
    # two shells that pass through each other, well below the cut
    model = join(box(30), box(8, (0, 0, -15)))
    drilled_clean(cuts.split(model, [(Vector((0, 0, 5)), Vector((0, 0, 1)))], Vector((0, 0, 15))),
                  [hole((0, 0, 5))])


@check
def hole_far_from_the_origin():
    move = Vector((500, -500, 500))
    model = box(20)
    model.transform(Matrix.Translation(move))
    cut = cuts.split(model, [(move.copy(), Vector((.2, .1, 1)).normalized())],
                     move + Vector((0, 0, 10)))
    drilled_clean(cut, [hole(move)])


PLANE = [(Vector((19, 0, 40)), Vector((1, 0, 0)))]


def painted():
    """The figure with slot 2 on the arm and slot 1 on the rest."""
    model = figure()
    layer = model.faces.layers.int.new("fab_slot")
    for face in model.faces:
        centre = face.calc_center_median()
        face[layer] = 2 if centre.x > 19 and centre.z > 25 else 1
    return model


def painted_rod(*bands):
    """A rod along x with its arm end at x > 0: slot 1 on the body and slot 2 on the arm.

    `bands` are (x where a color starts, slot), rising; each has an edge loop of its own.
    """
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=True, segments=64, radius1=5, radius2=5,
                          depth=40, matrix=Matrix.Rotation(math.pi / 2, 4, "Y"))
    for x, _ in bands:
        bmesh.ops.bisect_plane(bm, geom=[*bm.verts, *bm.edges, *bm.faces], dist=1e-6,
                               plane_co=(x, 0, 0), plane_no=(1, 0, 0))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.normal_update()
    layer = bm.faces.layers.int.new("fab_slot")
    for face in bm.faces:
        face[layer] = 1
        for x, slot in bands:
            if face.calc_center_median().x > x:
                face[layer] = slot
    return bm


def rod_cut(model, gap=0):
    return cuts.split(model, [(Vector(), Vector((1, 0, 0)))], Vector((20, 0, 0)), gap=gap)


def slotted(bm, slot, cap=False):
    """The faces of the outside surface, or of the cut with `cap`, at `slot`."""
    layer, caps = bm.faces.layers.int["fab_slot"], bm.faces.layers.int["fab_cap"]
    return [f for f in bm.faces if f[layer] == slot and bool(f[caps]) == cap]


@check
def paint_strip():
    for gap_mm in (0, 2):
        cut = rod_cut(painted_rod((-.8 - gap_mm / 2, 2)), gap_mm)
        strip = sum(f.calc_area() for f in slotted(cut.body, 2))
        assert strip > 20, strip
        found = cuts.settle_paint(cut)
        assert not slotted(cut.body, 2), "the strip stayed on the body"
        assert not slotted(cut.part, 1) and slotted(cut.part, 2)
        assert abs(found["moved_mm2"] - strip) < 1e-3 and found["cap_slots"] == [2, 1], found


@check
def paint_kept():
    model = figure()
    layer = model.faces.layers.int.new("fab_slot")
    for face in model.faces:
        c = face.calc_center_median()
        face[layer] = 3 if 19 < c.x < 29 and abs(c.y) < 1 and c.z > 40 else (2 if c.x > 19 else 1)
    cut = cuts.split(model, PLANE, PICK)

    def stripe():
        return {tuple(f.calc_center_median()) for f in slotted(cut.part, 3)}

    before = stripe()
    assert len(before) > 20, len(before)
    found = cuts.settle_paint(cut)
    assert stripe() == before and found["cap_slots"] == [2, 1], (len(stripe()), found)


@check
def paint_two_thin_strips():
    # two colors side by side at the edge: both take the body's color
    cut = rod_cut(painted_rod((-.8, 3), (-.4, 2)))
    assert slotted(cut.body, 2) and slotted(cut.body, 3)
    cuts.settle_paint(cut)
    assert not slotted(cut.body, 2) and not slotted(cut.body, 3)


def to_segment(point, a, b):
    along = (point - a).dot(b - a) / max((b - a).length_squared, 1e-12)
    return (point - a.lerp(b, min(max(along, 0), 1))).length


@check
def paint_strip_on_coarse_triangles():
    # 0.8 mm by face centre on the figure: triangles of about 1 mm put corners out near 1.6 mm
    edge = cuts._cut_faces(cuts.split(figure(), PLANE, PICK).body)[1]

    def off(point):
        return min(to_segment(point, a, b) for a, b in edge)

    model = painted()
    layer = model.faces.layers.int["fab_slot"]
    for face in model.faces:
        if face[layer] == 1 and off(face.calc_center_median()) < .8:
            face[layer] = 2
    cut = cuts.split(model, PLANE, PICK)
    strip = slotted(cut.body, 2)
    assert len(strip) > 100, len(strip)
    assert max(off(v.co) for f in strip for v in f.verts) > 1.5
    cuts.settle_paint(cut)
    assert not slotted(cut.body, 2), f"{len(slotted(cut.body, 2))} strip faces stayed on the body"


@check
def paint_patch_reaching_past_the_band():
    # one face of the patch has its centre 1.6 mm from the edge: the whole patch stays
    model = painted_rod((-2.9, 1), (-1, 3))
    layer = model.faces.layers.int["fab_slot"]
    past = next(f for f in model.faces
                if -1.7 < f.calc_center_median().x < -1.6 and max(v.co.x for v in f.verts) < -.9)
    past[layer] = 3
    cut = rod_cut(model)

    def patch():
        return {tuple(f.calc_center_median()) for f in slotted(cut.body, 3)}

    before = patch()
    assert len(before) > 64 and min(c[0] for c in before) < -1.6, len(before)
    found = cuts.settle_paint(cut)
    assert patch() == before, (len(before), len(patch()))
    assert found["moved_mm2"] == 0 and type(found["moved_mm2"]) is float, found


@check
def paint_largest_patch_stays():
    # the whole body lies in the band: the smaller patch moves, the larger one never does
    for start, larger in ((-5, 1), (-15, 3)):
        cut = rod_cut(painted_rod((start, 3)))
        cuts.settle_paint(cut, band=50)
        layer = cut.body.faces.layers.int["fab_slot"]
        assert {f[layer] for f in cut.body.faces} == {larger}, (start, larger)


@check
def cap_color():
    cut = cuts.split(painted(), PLANE, PICK)
    drill(cut, hole((19, 0, 40), (4, 4), (3, 3)))
    found = cuts.settle_paint(cut)
    assert found["cap_slots"] == [2, 1], found
    for bm, slot in zip((cut.part, cut.body), found["cap_slots"]):
        layer = bm.faces.layers.int["fab_slot"]
        assert len(cap_faces(bm)) > 128  # the hole's faces are cut faces too
        assert {f[layer] for f in cap_faces(bm)} == {slot}
    plain = box_cut()
    assert cuts.settle_paint(plain) == {}


def main():
    results = {}
    for name, fn in CHECKS.items():
        try:
            fn()
            results[name] = "ok"
        except Exception:  # noqa: BLE001 - each check reports its own failure
            results[name] = traceback.format_exc()
    Path(sys.argv[sys.argv.index("--") + 1]).write_text(json.dumps(results))


if __name__ == "__main__":  # the check rules import the builders above
    main()

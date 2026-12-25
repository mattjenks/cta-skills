"""Test-only: check the cut on made-up meshes, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_cut_rules.py -- <out.json>

Writes {check name: "ok" or the traceback}.
"""
import functools
import json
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
    assert shut(cut.part) and shut(cut.body), "an open piece came back"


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


def main():
    results = {}
    for name, fn in CHECKS.items():
        try:
            fn()
            results[name] = "ok"
        except Exception:  # noqa: BLE001 - each check reports its own failure
            results[name] = traceback.format_exc()
    Path(sys.argv[sys.argv.index("--") + 1]).write_text(json.dumps(results))


main()

"""Test-only: check the feature-painting rules one at a time, on small hand-built tables.

Run directly with Blender (argument list, never a shell), for its numpy:
  blender -b --factory-startup --disable-autoexec --python blender_feature_rules.py -- <out.json>

Writes {check name: "ok" or the traceback}. Each check fails if its rule is taken out.

The cameras are 1500 mm across 1500 pixels and look level at the origin, so a face there shows at
pixel (750, 750) in every view. A view's weight for a face is then its facing squared times 1500 over
its scale.
"""
import json
import math
import sys
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts" / "blender"
sys.path += [str(HERE), str(SCRIPTS)]

import color_fixtures  # noqa: E402
import feature_paint  # noqa: E402
import ops  # noqa: E402

CHECKS = {}


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------ the vote

def camera(turn=0.0, weight=1.0):
    """A level view turned `turn` degrees from the front, with `weight` times its pixels per mm."""
    a = math.radians(turn)
    return {"target": [0.0, 0.0, 0.0], "right": [math.cos(a), -math.sin(a), 0.0],
            "up": [0.0, 0.0, 1.0], "look": [math.sin(a), math.cos(a), 0.0],
            "scale": 1500.0 / weight, "size": 1500}


def square(half, x=750.0, y=750.0):
    return [[x - half, y - half], [x + half, y - half], [x + half, y + half], [x - half, y + half]]


INSIDE = square(50)  # holds the face at the origin
AWAY = square(50, 100.0, 100.0)  # drawn somewhere else, so the view says "not this face"


def features(*specs):
    """The base, then (name, on, {view: outline}) each."""
    out = [{"name": "body", "on": None, "outlines": []}]
    for name, on, outlines in specs:
        out.append({"name": name, "on": on,
                    "outlines": [{"view": v, "points": p} for v, p in outlines.items()]})
    return out


def poll(views, found, facings=(1.0,), hidden=()):
    """vote on faces at the origin, one per facing toward the front view; returns (label, share,
    unsure). In a `hidden` view something stands in front of the faces."""
    normal = np.array([[math.sqrt(1 - c * c), -c, 0.0] for c in facings])
    table = {"count": len(facings), "centre": np.zeros((len(facings), 3)), "normal": normal}
    depth = {name: np.full((feature_paint.CELLS, feature_paint.CELLS),
                           -1e3 if name in hidden else 1e6) for name in views}
    label, share, _, _ = feature_paint.vote(table, views, depth, found)
    return label, share, feature_paint.unsure(label, share, table)


@check
def seen_needs_facing():
    found = features(("spot", "body", {"front": INSIDE}))
    label, _, _ = poll({"front": camera()}, found, facings=(0.06, 0.04, -1.0))
    assert label.tolist() == [1, -1, -1], label.tolist()


@check
def upper_feature_beats_a_smaller_one_below():
    found = features(("low", "body", {"front": square(20)}), ("up", "low", {"front": square(60)}))
    label, _, _ = poll({"front": camera()}, found)
    assert label.tolist() == [2], label.tolist()


@check
def weight_is_facing_squared():
    # one view head on says yes; two turned to a facing of 0.6 say no: 1 against 2 x 0.36
    turn = math.degrees(math.acos(0.6))
    views = {"front": camera(), "a": camera(turn), "b": camera(-turn)}
    found = features(("spot", "body", {"front": INSIDE, "a": AWAY, "b": AWAY}))
    label, share, _ = poll(views, found)
    assert label.tolist() == [1], (label.tolist(), share.tolist())
    assert abs(share[0] - 1 / 1.72) < 1e-4, share.tolist()


@check
def closeup_weight_is_capped():
    # a close-up at 10 times the pixels per mm counts 4, so five wide views outvote it
    wide = {name: camera() for name in ("front", "a", "b", "c", "d")}
    outlines = {**{name: AWAY for name in wide}, "close": square(400)}
    label, share, _ = poll({**wide, "close": camera(weight=10.0)},
                           features(("spot", "body", outlines)))
    assert label.tolist() == [0], (label.tolist(), share.tolist())
    assert abs(share[0] - 5 / 9) < 1e-4, share.tolist()


def _rival(upper_share):
    """A face that both views give to "low", while "up" on it gets `upper_share`."""
    views = {"front": camera(), "other": camera(weight=(1 - upper_share) / upper_share)}
    found = features(("low", "body", {"other": INSIDE}),
                     ("up", "low", {"front": INSIDE, "other": AWAY}))
    label, share, doubt = poll(views, found)
    assert label.tolist() == [1] and share[0] >= 0.6, (label.tolist(), share.tolist())
    return bool(doubt[0])


@check
def unsure_when_an_upper_feature_is_close():
    assert _rival(0.45), "a feature on the winner at 0.45 must leave it unsure"
    assert not _rival(0.35), "a feature on the winner at 0.35 must not"


def _base_face(feature_share):
    views = {"front": camera(), "other": camera(weight=(1 - feature_share) / feature_share)}
    label, share, doubt = poll(views, features(("spot", "body", {"front": INSIDE, "other": AWAY})))
    assert label.tolist() == [0], label.tolist()
    assert abs(share[0] - (1 - feature_share)) < 1e-4, share.tolist()
    return bool(doubt[0])


@check
def base_face_is_unsure_by_the_largest_feature_share():
    assert _base_face(0.45), "a base face with a feature at 0.45 must be unsure"
    assert not _base_face(0.35), "a base face with a feature at 0.35 must not"


def _behind(front, other=None, hidden=("front",), facing=1.0):
    """A face "front" cannot see, inside or outside spot's outline there; "other" sees it. Returns
    (label, share)."""
    views = {"front": camera(), "other": camera()}
    outlines = {"front": front, **({"other": other} if other else {})}
    label, share, _ = poll(views, features(("spot", "body", outlines)), facings=(facing,),
                           hidden=hidden)
    return label.tolist(), share.tolist()


@check
def face_behind_an_outline_is_unseen():
    # -1 is what ops counts in unseen_share, and what clean fills from the neighbours
    assert _behind(INSIDE) == ([-1], [0.0]), _behind(INSIDE)
    turned = _behind(INSIDE, hidden=(), facing=0.04)  # not turned enough to the camera to be seen
    assert turned == ([-1], [0.0]), turned
    label, _ = _behind(INSIDE)
    out = cleaned(label + [1], [1.0, 100.0], [(0, 1, SHARP, 1.0)], count=2)
    assert out == [1, 1], out


@check
def face_behind_an_outline_stays_base_when_another_view_speaks():
    out = _behind(INSIDE, other=AWAY)
    assert out == ([0], [1.0]), out


@check
def hidden_face_outside_every_outline_stays():
    out = _behind(AWAY)
    assert out == ([0], [1.0]), out


@check
def face_behind_an_outline_keeps_a_feature_vote():
    views = {"front": camera(), "other": camera()}
    found = features(("spot", "body", {"front": INSIDE}), ("dot", "body", {"other": INSIDE}))
    label, share, _ = poll(views, found, hidden=("front",))
    assert label.tolist() == [2] and share.tolist() == [1.0], (label.tolist(), share.tolist())


# ------------------------------------------------------------------ cleaning

SPOT = [[0, 0], [1, 0], [1, 1]]


def cleaned(labels, areas, edges, near=(), support=None, count=3):
    """clean() on faces joined by `edges`: (face, face, angle, length). Feature 0 is the base and the
    others have one outline each."""
    found = features(*[(f"f{n}", "body", {"front": SPOT}) for n in range(1, count)])
    fa, fb, angle, weight = (np.array(column) for column in zip(*edges))
    table = {"fa": fa.astype(np.int64), "fb": fb.astype(np.int64), "angle": angle.astype(float),
             "weight": weight.astype(float), "area": np.array(areas, dtype=float)}
    nearby = np.zeros(len(labels), dtype=bool)
    nearby[list(near)] = True
    held = {key: np.array(faces, dtype=np.int64) for key, faces in (support or {}).items()}
    return feature_paint.clean(np.array(labels), table, found, held, nearby).tolist()


FLAT, SHARP = 0.0, 45.0


def _patch(rest_of_surface):
    """A smooth patch of ten faces, eight of feature 1 and two (8, 9) of feature 2, whose piece goes on
    to face 10 across a sharp edge. Face 11 is the rest of the surface. Only face 8 is near an edge."""
    edges = [(n, n + 1, FLAT, 1.0) for n in range(9)]
    edges += [(8, 10, SHARP, 1.0), (9, 10, SHARP, 1.0), (0, 11, SHARP, 1.0)]
    return cleaned([1] * 8 + [2, 2, 2, 0], [1.0] * 11 + [rest_of_surface], edges, near=[8])


@check
def snap_relabels_near_faces():
    out = _patch(10_000.0)
    assert out[8] == 1, out


@check
def snap_leaves_far_faces():
    out = _patch(10_000.0)
    assert out[9] == 2 and out[10] == 2, out


@check
def snap_leaves_a_large_patch():
    out = _patch(500.0)  # the patch is about 2 % of the surface
    assert out[8] == 2, out


@check
def largest_piece_stays_without_votes():
    # two pieces of feature 1 apart on the base; only the small one has outline votes
    out = cleaned([1, 0, 1], [10.0, 100.0, 2.0], [(0, 1, SHARP, 1.0), (1, 2, SHARP, 1.0)],
                  support={(1, 0): [2]})
    assert out == [1, 0, 1], out


@check
def small_base_piece_goes_from_under_1_mm2():
    out = cleaned([0, 1, 0, 0], [100.0, 20.0, 0.5, 1.5],
                  [(0, 1, SHARP, 1.0), (1, 2, SHARP, 1.0), (1, 3, SHARP, 1.0)])
    assert out == [0, 1, 1, 0], out


def _holes(areas, support=None):
    """Face 0 is feature 1; every other face is a base piece on it."""
    edges = [(0, n, SHARP, 1.0) for n in range(1, len(areas))]
    return cleaned([1] + [0] * (len(areas) - 1), areas, edges, support=support, count=2)


@check
def small_hole_in_a_feature_is_filled():
    out = _holes([1000.0, 100.0, 9.0, 11.0])  # under 1 % of the feature is under 10 mm2
    assert out == [1, 0, 1, 0], out


@check
def largest_base_piece_stays_though_under_1_percent():
    out = _holes([1000.0, 5.0, 2.0])
    assert out == [1, 0, 1], out


@check
def hole_is_measured_against_the_whole_features_it_touches():
    # feature 1 is faces 0, 1 and 2 (600 mm2), feature 2 face 3 (400 mm2), feature 3 face 4, which
    # no hole touches. Face 6 (9 mm2) touches faces 0 and 3: under 1 % of features 1 and 2, whole.
    # Face 7 (11 mm2) touches two pieces of feature 1, which counts once: over 1 % of it
    out = cleaned([1, 1, 1, 2, 3, 0, 0, 0], [100.0, 400.0, 100.0, 400.0, 5000.0, 900.0, 9.0, 11.0],
                  [(0, 6, SHARP, 2.0), (3, 6, SHARP, 1.0), (0, 7, SHARP, 1.0), (2, 7, SHARP, 1.0),
                   (1, 5, SHARP, 1.0), (4, 5, SHARP, 1.0)],
                  support={(1, 0): [0], (1, 1): [2]}, count=4)
    assert out == [1, 1, 1, 2, 3, 0, 1, 0], out


@check
def stray_takes_the_longest_border():
    # face 0 is a stray of feature 3, whose larger piece is face 4. Its borders: 6 mm with feature 1 in
    # two edges, 5 mm with feature 2 in three edges (the longest one is 4 mm), 1 mm with the base
    out = cleaned([3, 1, 2, 0, 3], [1.0, 20.0, 30.0, 100.0, 40.0],
                  [(0, 1, SHARP, 3.0), (0, 1, SHARP, 3.0), (0, 2, SHARP, 4.0), (0, 2, SHARP, 0.5),
                   (0, 2, SHARP, 0.5), (0, 3, SHARP, 1.0), (1, 3, SHARP, 1.0), (2, 3, SHARP, 1.0),
                   (3, 4, SHARP, 1.0)], count=4)
    assert out == [1, 1, 2, 0, 3], out


# ------------------------------------------------------------------ border cutting

def _pixel(view, point):
    rel = [p - t for p, t in zip(point, view["target"])]
    across, up = (sum(r * a for r, a in zip(rel, view[axis])) / view["scale"] * 1500
                  for axis in ("right", "up"))
    return [750 + across, 750 - up]


def _cut_cube(limit=None):
    """Run the border cutting on the cube with two circles; return the faces it added."""
    with tempfile.TemporaryDirectory() as folder:
        stl = Path(folder) / "cube.stl"
        cube = color_fixtures.circles_cube_stl(stl)
        ops.import_file(str(stl))
    mesh = bpy.context.scene.objects[0].data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1.0e-4)
    bm.to_mesh(mesh)
    tree = ops.BVHTree.FromBMesh(bm)
    bm.free()
    euler = ops.REGION_VIEWS["front"][0]
    views = {"front": ops.view_camera(euler, (10.0, 10.0, 10.0), 23.0)}
    found = [{**f, "outlines": [{"view": v, "points": [_pixel(views[v], p) for p in points]}
                                for v, points in f["outlines"]]} for f in cube["features"]]
    depth = {"front": ops.cast_depth(tree, views["front"], 100.0, feature_paint.CELLS)}
    if limit is not None:
        ops.CUT_ADDED_MAX = limit
    return ops.cut_borders(mesh, views, depth, found, feature_paint)


@check
def a_face_centred_off_the_frame_is_cut_where_it_shows():
    # one face from the lower left of the frame to far outside it; its centre is off the frame
    tri = np.array([[[-700.0, 0.0, -700.0], [5000.0, 0.0, -700.0], [-700.0, 0.0, 5000.0]]])
    views = {"front": camera()}
    depth = {"front": np.full((feature_paint.CELLS, feature_paint.CELLS), 1e6)}

    def cut(y, at):
        found = features(("spot", "body", {"front": square(50, *at)}))
        normal = np.array([[0.0, y, 0.0]])
        return feature_paint.crossed(tri, tri.mean(axis=1), normal, views, depth, found).tolist()

    assert cut(-1.0, (300.0, 1000.0)) == [True], "an outline on its visible part must cut it"
    assert cut(-1.0, (300.0, 1550.0)) == [False], "an outline beside it must not"
    assert cut(1.0, (300.0, 1000.0)) == [False], "a face turned away must not be cut"


@check
def cutting_past_the_limit_is_refused():
    assert ops.CUT_ADDED_MAX == 2_000_000
    assert _cut_cube() > 5
    try:
        added = _cut_cube(limit=5)
    except ops.OpFailed as refusal:
        assert "over 5 faces" in str(refusal), refusal
    else:
        raise AssertionError(f"{added} faces added past a limit of 5")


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

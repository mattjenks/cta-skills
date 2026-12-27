"""Test-only: judge good and damaged detail fixes of made-up meshes, inside Blender.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec --python blender_detail_check_rules.py \
      -- <out.json> [check name ...]

Writes {check name: "ok" or the traceback}.
"""
import functools
import json
import sys
import traceback
from pathlib import Path

import bmesh
from mathutils import Vector

sys.path.append(str(Path(__file__).resolve().parent))

from blender_detail_rules import (
    BEAD_BALL,
    apply,
    box,
    brick,
    combine,
    cone,
    find,
    holds_point,
    hollow,
    ico,
    join,
    of_kind,
    toy,
    toy_found,
)

# these are found only once the rules above have added their folder to the path
import detail_check
import details

CHECKS = {}
DOWN = Vector((0, 0, -1))


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------ helpers

def judged(before, after, regions=(), failures=()):
    """Compare, and require exactly these failures."""
    out = detail_check.compare(before, after, list(regions))
    assert out["failures"] == list(failures), out
    assert out["verdict"] == ("fail" if failures else "pass"), out
    return out


def far_vertex(bm):
    """The vertex of the toy's ball farthest from every spot."""
    bm.verts.ensure_lookup_table()
    way = Vector((-1, 1, -1)).normalized()
    return max((v for v in bm.verts if v.co.length < 12.01), key=lambda v: v.co.dot(way))


def region(tool, step=.25, spot=1):
    """What a fix with `tool` may change, as `Fixed.regions` holds it."""
    return [(spot, details._region(tool, step))]


def moved(bm, distance):
    """A copy with one far vertex of the ball moved outward."""
    out = bm.copy()
    vertex = far_vertex(out)
    vertex.co += vertex.co.normalized() * distance
    out.normal_update()
    return out


@functools.cache
def flattened():
    """The toy with its tufts flattened, as a `Fixed`."""
    found = toy_found()
    return apply(toy(), found, [(of_kind(found, "tip")[0], "flatten")])


# ------------------------------------------------------------------ checks

@check
def good():
    found = toy_found()
    tip, finger = of_kind(found, "tip")[0], of_kind(found, "slender")[0]
    hanging = of_kind(found, "hanging")[0]
    for spot, fix in ((tip, "flatten"), (hanging, "fill"), (finger, "thicken")):
        fixed = apply(toy(), found, [(spot, fix)])
        out = judged(toy(), fixed.bm, fixed.regions)
        assert set(out) == {"verdict", "changed", "closed", "pieces", "holes", "loose_mm3",
                            "failures"}, out
        assert out["changed"]["worst_mm"] <= detail_check.LIMIT_MM and out["closed"], (fix, out)
        assert out["pieces"] == [1, 1] and out["holes"] == [0, 0], (fix, out)
        assert out["loose_mm3"] == 0, (fix, out)


@check
def moved_vertex_fails():
    fixed = flattened()
    after = moved(fixed.bm, .15)
    out = judged(toy(), after, fixed.regions, ["changed"])
    assert detail_check.LIMIT_MM == .1 < out["changed"]["worst_mm"] < .16, out
    assert (Vector(out["changed"]["at"]) - far_vertex(after).co).length < 1, out


@check
def small_move_passes():
    fixed = flattened()
    # the cutting engine alone moves a flawed mesh by up to .057 mm
    out = judged(toy(), moved(fixed.bm, .05), fixed.regions)
    assert .025 < out["changed"]["worst_mm"] <= .051, out


@check
def bump_on_large_face_fails():
    # one vertex, .15 mm over the middle of a face 20 mm wide
    after = box(20)
    after.faces.ensure_lookup_table()
    face = max(after.faces, key=lambda f: f.calc_center_median().z)
    middle = bmesh.ops.poke(after, faces=[face])["verts"][0]
    middle.co.z += .15
    after.normal_update()
    out = judged(box(20), after, failures=["changed"])
    assert abs(out["changed"]["worst_mm"] - .15) < .001, out
    # seen the other way round as well: a bump taken off is a change too
    judged(after, box(20), failures=["changed"])


@check
def change_between_samples_fails():
    # a low pyramid on a wide face: its top, its corners and every face centre are unchanged
    # or in the region, and the rest of its slopes is not
    after = box(20)
    after.faces.ensure_lookup_table()
    face = max(after.faces, key=lambda f: f.calc_center_median().z)
    middle = bmesh.ops.poke(after, faces=[face])["verts"][0]
    middle.co.z += .75  # .15 mm high where the slopes leave the region
    after.normal_update()
    judged(box(20), after, region(ico((0, 0, 10), 8)), ["changed"])


def over_ball():
    """A region over the part of the toy's ball that `far_vertex` is on."""
    return region(ico(Vector((-1, 1, -1)).normalized() * 12, 3))


@check
def deleted_face_fails():
    fixed = flattened()
    after = fixed.bm.copy()
    after.verts.ensure_lookup_table()
    bmesh.ops.delete(after, geom=[far_vertex(after).link_faces[0]], context="FACES_ONLY")
    out = judged(toy(), after, fixed.regions + over_ball(), ["open"])
    assert out["closed"] is False, out


@check
def empty_result_fails():
    out = detail_check.compare(toy(), bmesh.new(), [])
    assert out["verdict"] == "fail" and {"open", "changed"} <= set(out["failures"]), out
    json.dumps(out, allow_nan=False)


@check
def lost_coordinate_fails():
    fixed = flattened()
    after = fixed.bm.copy()
    far_vertex(after).co.x = float("nan")
    out = detail_check.compare(toy(), after, fixed.regions)
    assert "changed" in out["failures"], out
    json.dumps(out, allow_nan=False)


def cut_from(bm, tool):
    return combine(bm, tool, operation="DIFFERENCE", solver="MANIFOLD")


@check
def drilled_ridge_fails():
    fixed = flattened()
    after = cut_from(fixed.bm, cone((0, -13.2, -3), (0, 0, 1), .5, .5, 6))
    around = region(brick((-2, -15, -2), (2, -11.5, 2)))
    out = judged(toy(), after, fixed.regions + around, ["hole"])
    assert out["holes"] == [0, 1], out


@check
def loop_trimmed():
    # a thin tuft that leaves the ball, bends and comes back to it
    bm = ico((0, 0, 0), 12)
    for end in (-3, 3):
        base = Vector((11, end, 0))
        way = Vector((14.5, 0, 0)) - base
        bm = combine(bm, cone(base, way, .35, .35, way.length), solver="MANIFOLD")
    bm = combine(bm, ico((14.5, 0, 0), .45), solver="MANIFOLD")
    found = find(bm)
    tip, = of_kind(found, "tip")
    fixed = apply(bm, found, [(tip, "flatten")])
    out = judged(bm, fixed.bm, fixed.regions)
    assert out["holes"] == [1, 0], out


def all_of(size=30):
    """A region that covers everything, so that only the shells can fail."""
    return region(box(size), step=.5)


def hollowed(side):
    """A 20 mm box with a closed cavity of `side`."""
    inside = box(side)
    bmesh.ops.reverse_faces(inside, faces=inside.faces[:])
    return join(box(20), inside)


@check
def lost_cavity_fails():
    out = judged(hollow(2), hollow(2), all_of())
    assert out["pieces"] == [2, 2], out
    out = judged(hollow(2), box(20), all_of(), ["pieces"])
    assert out["pieces"] == [2, 1], out


@check
def resized_cavity_fails():
    judged(hollowed(16), hollowed(16.004), all_of())  # .075 % more
    judged(hollowed(16), hollowed(16.02), all_of(), ["pieces"])  # .38 % more
    judged(hollowed(16), hollowed(15.98), all_of(), ["pieces"])


@check
def cut_neck_fails():
    fixed = flattened()
    slab = brick((-2, -2, 13), (2, 2, 14))
    after = cut_from(fixed.bm, slab)
    around = region(brick((-2.5, -2.5, 12.5), (2.5, 2.5, 14.5)))
    out = judged(toy(), after, fixed.regions + around, ["pieces", "loose"])
    assert out["pieces"] == [1, 2] and out["loose_mm3"] > .95 * BEAD_BALL, out
    assert out["loose_mm3"] < 1.1 * BEAD_BALL, out


def with_bit(side):
    """A 20 mm box and a separate cube of `side` beside it."""
    return join(box(20), brick((14, 0, 0), (14 + side, side, side)))


def around_bit():
    return region(brick((13, -1, -1), (17, 3, 3)))


@check
def speck_may_disappear():
    out = judged(with_bit(.9), box(20), around_bit())  # .73 mm3
    assert out["pieces"] == [2, 1], out
    judged(with_bit(.9), with_bit(.9), around_bit())


@check
def speck_outside_regions_stays():
    judged(with_bit(.9), box(20), failures=["changed", "pieces"])
    # half in the region is not wholly inside it
    half = region(brick((13, -1, -1), (14, 3, 3)), step=.1)
    judged(with_bit(.9), box(20), half, ["changed", "pieces"])


@check
def larger_bit_stays():
    judged(with_bit(1.1), box(20), around_bit(), ["pieces"])  # 1.33 mm3


@check
def new_speck_fails():
    out = judged(box(20), with_bit(.9), around_bit(), ["pieces"])
    assert out["pieces"] == [1, 2] and .7 < out["loose_mm3"] < .76, out


@check
def small_void_may_not_disappear():
    void = brick((0, 0, 0), (.9, .9, .9))
    bmesh.ops.reverse_faces(void, faces=void.faces[:])
    judged(join(box(20), void), box(20), all_of(), ["pieces"])


@check
def swapped_specks_fail():
    # as many surfaces as before, but one came off and another was made
    after = join(box(20), brick((-15, 0, 0), (-14.1, .9, .9)))
    around = around_bit() + region(brick((-17, -1, -1), (-13, 3, 3)))
    out = judged(with_bit(.9), after, around, ["pieces"])
    assert out["pieces"] == [2, 2], out


@check
def two_fingers():
    # 1.1 mm thick with 1.5 mm between them: grown to 3 mm they meet
    bm = ico((0, 0, 0), 12)
    for z in (-1.3, 1.3):
        bm = combine(bm, cone((0, 11, z), (0, 1, 0), .55, .55, 9))
    found = find(bm)
    fixed = apply(bm, found, [(spot, "thicken") for spot in found.spots if spot.kind != "hanging"])
    assert holds_point(fixed.bm, (0, 17, 0)), "the fingers did not meet"
    out = judged(bm, fixed.bm, fixed.regions, ["hole"])
    assert out["holes"] == [0, 1], out


def weak(after, *picks, keeps=()):
    """still_weak for the toy with `picks` of (spot, fix) applied, and `after` instead of the
    result when given."""
    found = toy_found()
    choices = [details.Choice(spot, fix, False) for spot, fix in picks]
    if after is None:
        after = apply(toy(), found, list(picks), keeps=keeps).bm
    return detail_check.still_weak(after, found, choices, details.Sizes(), DOWN)


def toy_spot(kind):
    return of_kind(toy_found(), kind)[0]


@check
def weak_after_flatten():
    rows = weak(None, (toy_spot("tip"), "flatten"))
    assert all(set(r) == set(details.spot_row(toy_spot("tip"))) | {"was"} for r in rows), rows
    was = {r["kind"]: r["was"] for r in rows if r["kind"] != "hanging"}
    assert was == {"slender": toy_spot("slender").id, "neck": toy_spot("neck").id}, rows


@check
def weak_after_thicken():
    rows = weak(None, (toy_spot("slender"), "thicken"))
    assert toy_spot("slender").id not in [r["was"] for r in rows], rows
    assert not [r for r in rows if r["kind"] == "slender"], rows
    was = [r["was"] for r in rows if r["kind"] in ("tip", "neck")]
    assert was == [toy_spot("neck").id, toy_spot("tip").id], rows


@check
def thickened_but_still_thin_is_listed():
    # a ball in which nothing changes holds most of the finger at its old thickness
    keeps = [(Vector((0, 17, 0)), 6)]
    rows = weak(None, (toy_spot("slender"), "thicken"), keeps=keeps)
    assert [r["was"] for r in rows if r["kind"] == "slender"] == [toy_spot("slender").id], rows


@check
def new_spot_was_nothing():
    after = combine(toy(), cone((0, 0, -11), (0, 0, -1), .5, .05, 4))
    rows = weak(after)
    new = [r for r in rows if r["at"][2] < -13]
    assert new and all(r["was"] is None for r in new), rows
    assert any(r["was"] == toy_spot("neck").id for r in rows), rows


@check
def stray_point_is_no_surface():
    # a vertex of no face, which a boolean does not keep
    before = box(20)
    before.verts.new((30, 0, 0))
    judged(before, box(20))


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

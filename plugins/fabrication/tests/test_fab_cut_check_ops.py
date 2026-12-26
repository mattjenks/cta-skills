"""Piece roles, and cut-check on hand-made pieces and its pictures, in headless Blender. The model and the helpers
are those of test_fab_cut_ops.py; this file keeps each of the two near a minute.
"""
import json
import subprocess
from pathlib import Path

import fab_blender
import fab_mesh
import pytest
from fab_mesh import Mesh
from test_fab_cut_ops import (ARM, BODY, FAILED, FLARE, FRONT, NOD, PART, ROLE, STUB, TOP_EDGE,
                              blender, check, colors_at, cut, cut_params, edited, export, failed,
                              good, model, moving, pictures, pixel, plain, plan_checks, pytestmark,
                              refused, role_of, shared, stl, union, whole)


def test_spot_labels_cannot_be_read_as_letters(tmp_path):
    ops_dir = str(Path(fab_blender.OPS_SCRIPT).parent)
    result = {"surface": {"spots": [{"id": 1, "kind": "added", "at": [0, 0, 0],
                                     "size_mm": [1, 1, 1]}]}, "swing": None, "overlap": None}
    out = tmp_path / "labels.json"
    code = (f"import json, sys\nsys.path.append({ops_dir!r})\nimport ops\n"
            f"marks = ops.spot_marks({result!r})\n"
            f"open({str(out)!r}, 'w').write(json.dumps([m['label'] for m in marks]))\n")
    subprocess.run([str(fab_blender.find_blender()), "-b", "--factory-startup",
                    "--disable-autoexec", "--python-exit-code", "1", "--python-expr", code],
                   check=True, capture_output=True, timeout=120)
    assert json.loads(out.read_text()) == ["#1"]


# ------------------------------------------------------------------ cut-check on hand-made pieces

def test_flare_is_marked_and_can_be_accepted(model, tmp_path):
    part, body = stl(tmp_path, "part.stl", PART, FLARE), stl(tmp_path, "body.stl", BODY, STUB)
    found, written = check(model, [part, body], tmp_path / "first")
    result = found["check"]
    assert result["verdict"] == "fail"
    # the flare itself, and the patch of the arm it hides
    spots = result["surface"]["spots"]
    assert sorted(s["kind"] for s in spots) == ["added", "missing"]
    [added] = [s for s in spots if s["kind"] == "added"]
    assert 29 <= added["at"][0] <= 30 and added["at"][1] < -4.5
    assert not result["outline"]["front"]["areas"] and result["outline"]["top"]["areas"]
    x, y = pixel(FRONT, (29.5, -5, 40.5))
    near = [(x + dx, y + dy) for dx in range(-20, 21, 4) for dy in range(-20, 21, 4)
            if dx * dx + dy * dy <= 400]
    assert any(r > g + 0.25 and r > b + 0.25
               for r, g, b in colors_at(written["front"], near, tmp_path)), "no red mark"

    found, new = check(model, [part, body], tmp_path / "accepted", marked=2, accept=spots)
    assert found["check"]["verdict"] == "pass"
    # a passing check with no plan writes no piece
    assert found["cleared"] == [] and not Path(new["piece-1"]).exists()
    assert found["check"]["accepted"] == [1, 2]

    second = (36, -5, 37, 37, -4, 38)
    two = stl(tmp_path, "two.stl", PART, FLARE, second)
    found, _ = check(model, [two, body], tmp_path / "two", accept=spots)
    assert found["check"]["verdict"] == "fail"
    assert len(found["check"]["surface"]["spots"]) == 4 and len(found["check"]["accepted"]) == 2


def test_outline_far_from_the_accepted_spot_stays_failed(model, tmp_path):
    plate = (22, -9, 40, 32, -4, 41)  # its area's middle is far from either spot's one point
    small = (37, -5, 37, 38, -4, 38)  # its area in the top view is near its spot
    part = stl(tmp_path, "part.stl", PART, plate, small)
    body = stl(tmp_path, "body.stl", BODY, STUB)
    first, _ = check(model, [part, body], tmp_path / "first")
    spots = first["check"]["surface"]["spots"]
    again, _ = check(model, [part, body], tmp_path / "again", accept=spots)
    assert len(again["check"]["accepted"]) == len(spots)
    assert again["check"]["verdict"] == "fail"


def test_spots_past_the_list_stay_failed(model, tmp_path):
    # 21 shallow dents change no outline, so only the count keeps the check failed
    dents = [(x, -10, z, x + 1, -9, z + 1) for x in (2, 7, 12) for z in range(3, 45, 6)]
    part = stl(tmp_path, "part.stl", PART)
    body = stl(tmp_path, "body.stl", BODY, STUB, minus=dents)
    first, written = check(model, [part, body], tmp_path / "first")
    # the surface a dent lost is drawn blue, though the uncut face it sits on is 16 x 50 mm
    [(r, g, b)] = colors_at(written["front"], [pixel(FRONT, (2.5, -10, 3.5))], tmp_path)
    assert b > r + 0.2, "no blue patch"
    surface = first["check"]["surface"]
    assert surface["spots_total"] == 21 and len(surface["spots"]) == 20
    assert not any(v["areas"] for v in first["check"]["outline"].values())
    again, _ = check(model, [part, body], tmp_path / "again", accept=surface["spots"])
    assert len(again["check"]["accepted"]) == 20
    assert again["check"]["verdict"] == "fail"


def test_moved_piece_and_wild_coordinates_are_refused(model, tmp_path):
    body = stl(tmp_path, "body.stl", BODY, STUB)

    def refuse(part, text):
        params = {"pieces": [part, body], "plan_sha256": None, "gap_mm": 0.0, "faces": None,
                  "pivot": None, "range": None, "accept": []}
        refused(blender("cut-check", model, pictures(tmp_path), params, tmp_path), text)

    refuse(stl(tmp_path, "moved.stl", (24, -4, 36, 45, 4, 44)),
           "the pieces are not where they were cut")
    for name, far in (("huge.stl", 1e30), ("out.stl", -1500)):
        mesh = union(PART)
        mesh = Mesh([(far, v[1], v[2]) if i == 0 else v for i, v in enumerate(mesh.vertices)],
                    mesh.faces)
        fab_mesh.write_stl(tmp_path / name, mesh)
        refuse(str(tmp_path / name), "beyond 1000 mm")
    assert not list(tmp_path.glob("*.png"))


# ------------------------------------------------------------------ roles

def test_each_piece_records_its_role(whole, failed, tmp_path):
    for metrics, outputs in (whole, failed):
        assert [role_of(outputs[n], tmp_path) for n in ("part", "body")] == ["part", "body"]
    based = str(tmp_path / "based.blend")
    good(plain("base", failed[1]["part"], {"blend": based}))
    assert role_of(based, tmp_path) == "part"


def test_unmarked_pieces_are_not_written_again(whole, model, tmp_path):
    metrics, outputs = whole
    found, written = check(model, [outputs["part"], outputs["body"]], tmp_path, marked=2,
                           plan_sha256="a" * 64, **plan_checks(metrics))
    assert found["check"]["verdict"] == "pass" and found["cleared"] == []
    assert not Path(written["piece-1"]).exists() and not Path(written["piece-2"]).exists()


def test_pieces_in_the_wrong_order_are_refused(model, tmp_path):
    # about the top edge the arm only tips into the body one way, so body first would pass
    metrics, outputs = cut(model, tmp_path / "cut", **moving(TOP_EDGE, 0, 30))
    assert metrics["check"]["swing"]["verdict"] == "fail"
    params = {"pieces": [outputs["body"], outputs["part"]], "plan_sha256": "a" * 64,
              "accept": [], **plan_checks(metrics)}
    written = {**pictures(tmp_path), "piece-1": str(tmp_path / "piece-1.blend"),
               "piece-2": str(tmp_path / "piece-2.blend")}
    refused(blender("cut-check", model, written, params, tmp_path),
            "pass the part first, then the body")
    assert not [path for path in written.values() if Path(path).exists()]
    for name in ("part", "body"):
        refused(export(outputs[name], tmp_path), FAILED)


def test_piece_with_no_role_is_never_cleared(failed, model, tmp_path):
    metrics, outputs = failed
    bare = edited(outputs["part"], str(tmp_path / "bare.blend"), f"del mesh[{ROLE!r}]")
    found, written = check(model, [bare, outputs["body"]], tmp_path / "check", marked=2,
                           plan_sha256="a" * 64, **{**plan_checks(metrics), "range": [0, 0]})
    assert found["check"]["verdict"] == "pass"
    assert found["cleared"] == [2]
    assert not Path(written["piece-1"]).exists()
    refused(export(bare, tmp_path), FAILED)


# ------------------------------------------------------------------ what accept cannot cover

def accepted_all(model, pieces, folder):
    """cut-check with every spot it reports accepted."""
    first, _ = check(model, pieces, folder / "first")
    spots = first["check"]["surface"]["spots"]
    found, _ = check(model, pieces, folder / "again", accept=spots)
    result = found["check"]
    assert len(result["accepted"]) == result["surface"]["spots_total"]
    return result


def test_overlap_cannot_be_accepted(model, tmp_path):
    part = stl(tmp_path, "part.stl", (18.7, -4, 36, 40, 4, 44))  # 0.3 mm into the body
    body = stl(tmp_path, "body.stl", BODY, STUB)
    result = accepted_all(model, [part, body], tmp_path)
    assert result["overlap"] is not None and result["verdict"] == "fail"


def test_crumb_cannot_be_accepted(model, tmp_path):
    # 0.125 mm3, loose just off the arm: its spot and outline can be accepted, the crumb cannot.
    # One inside the arm would count as a cavity, which is not a body.
    arm, crumb = union(PART), union((30, -4.9, 40, 30.5, -4.4, 40.5))
    first = len(arm.vertices)
    both = Mesh(arm.vertices + crumb.vertices,
                arm.faces + [tuple(first + i for i in face) for face in crumb.faces])
    fab_mesh.write_stl(tmp_path / "part.stl", both)
    body = stl(tmp_path, "body.stl", BODY, STUB)
    result = accepted_all(model, [str(tmp_path / "part.stl"), body], tmp_path)
    assert result["pieces"][0]["verdict"] == "fail" and result["verdict"] == "fail"


# ------------------------------------------------------------------ a surface that touches itself

FOLD_BODY = (16, -10, 50, 24, 10, 56)  # shares the edge x = 16, z = 50 with the body
FOLD_ARM = (40, -4, 44, 46, 4, 50)  # shares the edge x = 40, z = 44 with the arm


def test_pinched_edges_are_cut_and_checked_from_blend_and_stl(tmp_path):
    pinched = str(tmp_path / "pinched.blend")
    repaired = good(plain("repair", stl(tmp_path, "pinched.stl", BODY, ARM, FOLD_BODY, FOLD_ARM),
                          {"blend": pinched}))
    assert repaired["non_manifold_edges"] and not repaired["boundary_edges"]
    metrics, outputs = cut(pinched, tmp_path / "cut", gap_mm=0.4)
    assert metrics["check"]["verdict"] == "pass"
    for name in ("part", "body"):
        good(export(outputs[name], tmp_path, name))
    for n, pieces in enumerate(([outputs["part"], outputs["body"]],
                                [str(tmp_path / "part.stl"), str(tmp_path / "body.stl")])):
        found, _ = check(pinched, pieces, tmp_path / f"check{n}", **plan_checks(metrics))
        assert found["check"]["verdict"] == "pass", (n, found["check"]["pieces"])
        assert [p["closed"] for p in found["check"]["pieces"]] == [True, True]


# ------------------------------------------------------------------ modifiers not yet applied

UNAPPLIED = "apply the modifiers first"


def modified(blend, saved):
    """A copy of `blend` with a live modifier, which export would apply and a check would not."""
    return edited(blend, saved, "bpy.data.objects['Model'].modifiers.new('m', 'DISPLACE')")


def test_a_piece_with_an_unapplied_modifier_is_refused(whole, model, tmp_path):
    part = modified(whole[1]["part"], str(tmp_path / "part.blend"))
    params = {"pieces": [part, whole[1]["body"]], "plan_sha256": None, "gap_mm": 0.4,
              "faces": None, "pivot": None, "range": None, "accept": []}
    refused(blender("cut-check", model, pictures(tmp_path), params, tmp_path), UNAPPLIED)
    assert not list(tmp_path.glob("*.png"))


def test_a_model_with_an_unapplied_modifier_is_not_cut_or_checked(whole, model, tmp_path):
    source = modified(model, str(tmp_path / "modified.blend"))
    params = {"pieces": [whole[1]["part"], whole[1]["body"]], "plan_sha256": None, "gap_mm": 0.4,
              "faces": None, "pivot": None, "range": None, "accept": []}
    written = {**pictures(tmp_path), "part": str(tmp_path / "part.blend"),
               "body": str(tmp_path / "body.blend")}
    for op, given in (("cut-preview", cut_params()), ("cut-check", params),
                      ("cut", {"plan": whole[0]["plan"], "plan_sha256": "a" * 64})):
        refused(blender(op, source, written, given, tmp_path), UNAPPLIED)
    assert not [path for path in written.values() if Path(path).exists()]


@pytest.mark.parametrize("code, message", [
    ("o.shape_key_add(name='Basis'); o.shape_key_add(name='Flare').value = 1", "shape keys"),
    ("c = o.constraints.new('LIMIT_SCALE'); c.use_max_x = True; c.max_x = .5", "constraints"),
    ("l = bpy.data.objects.new('L', bpy.data.lattices.new('L')); "
     "bpy.context.scene.collection.objects.link(l); o.parent = l; o.parent_type = 'LATTICE'",
     "parent"),
])
def test_a_piece_that_export_would_reshape_is_refused(whole, model, tmp_path, code, message):
    part = edited(whole[1]["part"], str(tmp_path / "part.blend"),
                  "o = bpy.data.objects['Model']; " + code)
    params = {"pieces": [part, whole[1]["body"]], "plan_sha256": None, "gap_mm": 0.4,
              "faces": None, "pivot": None, "range": None, "accept": []}
    refused(blender("cut-check", model, pictures(tmp_path), params, tmp_path), message)
    assert not list(tmp_path.glob("*.png"))


# ------------------------------------------------------------------ what a preview already shows

# A tuft on the arm whose stem stands inside the 0.4 mm gap: its head is on neither piece.
STEM = (18.9, -1, 44, 19.1, 1, 45)
HEAD = (19, -1, 45, 21, 1, 46)


def marked(png, point, color, folder):
    """Whether `color` shows within 2 mm of `point` in a front picture."""
    x, y = pixel(FRONT, point)
    near = [(x + dx, y + dy) for dx in range(-48, 49, 3) for dy in range(-48, 49, 3)
            if dx * dx + dy * dy <= 48 * 48]
    return any(color(r, g, b) for r, g, b in colors_at(png, near, folder))


def test_preview_shows_the_tuft_the_cut_would_lose(tmp_path):
    tufted = str(tmp_path / "tufted.blend")
    good(plain("repair", stl(tmp_path, "tufted.stl", BODY, ARM, STEM, HEAD), {"blend": tufted}))
    outputs = pictures(tmp_path)
    metrics = good(blender("cut-preview", tufted, outputs, cut_params(gap_mm=0.4), tmp_path))
    result = metrics["check"]
    assert result["verdict"] == "fail"
    [spot] = result["surface"]["spots"]
    assert spot["kind"] == "missing"
    assert 19 <= spot["at"][0] <= 21 and 45 <= spot["at"][2] <= 46, spot["at"]
    # no piece holds the head, so blue there is the mark
    assert marked(outputs["front"], (20.5, -1, 45.5), lambda r, g, b: b > r + 0.2, tmp_path)
    # from above the head lies over the part, where the blue patch must still show
    top = {**FRONT, "up": [0, 1, 0]}
    head, part = colors_at(outputs["top"], [pixel(top, (20.5, 0.5, 46)), pixel(top, (30, 0, 44))],
                           tmp_path)
    assert head[2] > head[0] + 0.2, "no blue patch over the part"
    assert part[0] > part[2] + 0.2, "the part under it is gold"
    assert marked(outputs["front"], (19, -4, 40), lambda r, g, b: r > g + 0.25 and r > b + 0.25,
                  tmp_path), "no cut line"


def test_preview_shows_a_swing_that_touches(model, tmp_path):
    outputs = pictures(tmp_path)
    metrics = good(blender("cut-preview", model, outputs, moving(NOD, -6.5, 6.5), tmp_path))
    result = metrics["check"]
    assert result["verdict"] == "fail" and result["swing"]["verdict"] == "fail"
    assert not result["surface"]["spots"] and result["overlap"] is None
    assert marked(outputs["front"], result["swing"]["at"],
                  lambda r, g, b: r > g + 0.2 and g > b + 0.1, tmp_path), "no orange mark"

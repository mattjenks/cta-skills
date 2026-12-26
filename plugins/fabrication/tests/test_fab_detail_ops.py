"""The detail-find and detail-fix ops, and base with a solid shape, run for real in headless Blender.
Skipped where Blender is absent.

The models are built once in Blender: a ball of radius 8 with two tufts at +x and a finger at +y, and
variants of it that are painted, cut, marked or broken.
"""
import json
import struct
import subprocess
from pathlib import Path

import pytest

import fab_blender
import fab_mesh
from test_fab_cut_ops import (MARK, VIEWS, blender, box_tris, edited, good, inspect, no_blender,
                              plain, refused)
from fab_mesh import Mesh

pytestmark = pytest.mark.skipif(no_blender(), reason="Blender is not installed")

TESTS = Path(__file__).parent
DETAIL_MARK = "fab_detail_failed"
FAILED = "this model failed its detail check"
SIZES = {"tip": 1.2, "relief": 0.5, "face_tip": 0.8, "face_relief": 1.2, "thick": 3.0}
CLOSEUPS = tuple(f"closeup-{n}" for n in range(1, 7))
ROW_KEYS = {"id", "kind", "at", "size_mm", "thinnest_mm", "stands_mm", "count", "holds_mm3"}

BUILD = """
import sys
sys.path.append({tests!r})
import bmesh, bpy
from blender_detail_rules import brick, combine, cone, ico, ops, tuft

folder = {folder!r}


def ball():
    out = ico((0, 0, 0), 8)
    for part in (tuft((7, 0, 0), (1, 0, 0)), tuft((7, 0, 2.5), (1, 0, 0)),
                 cone((0, 7, 0), (0, 1, 0), 1, 1, 10)):
        out = combine(out, part)
    return out


def save(name, bm, change=None):
    obj = ops.model_from_bm(bm)
    if change:
        change(obj)
    ops.save_blend(folder + "/" + name + ".blend")


def painted(obj):
    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    slot = bm.faces.layers.int.new("fab_slot")
    body = bm.faces.layers.int.new("fab_body")
    color = bm.loops.layers.float_color.new("fab_color")
    uv = bm.loops.layers.uv.new("fab_uv")
    for face in bm.faces:
        tuft_face = face.calc_center_median().x > 8.3
        face[slot] = 2 if tuft_face else 1
        face[body] = 0
        face.material_index = face[slot] - 1
        for loop in face.loops:
            loop[color] = (0.05, 0.6, 0.05, 1) if tuft_face else (0.6, 0.05, 0.05, 1)
            loop[uv].uv = (0.25, 0.25)
    bm.to_mesh(mesh)
    bm.free()
    for name in ("red", "green"):
        mesh.materials.append(bpy.data.materials.new("fab_slot_" + name))
    mesh["fab_colors"] = ["red", "green"]
    image = bpy.data.images.new("fab_texture", 4, 4)
    image.pixels.foreach_set([0.5] * 64)
    image.file_format = "PNG"
    image.pack()
    image.use_fake_user = True


def mirrored(obj):
    obj.scale.x = -1  # the baked mesh is inside out


def flipped(obj):
    obj.data.polygons[0].flip()


def marked(key):
    def change(obj):
        obj.data[key] = "x"
    return change


def modifier(obj):
    obj.modifiers.new("m", "SUBSURF")


def nan(obj):
    obj.data.vertices[0].co.x = float("nan")


save("model", ball())
# a finger with a tuft close beside it
save("beside", combine(combine(ico((0, 0, 0), 8), cone((0, 7, 0), (0, 1, 0), 1, 1, 10)),
                       tuft((0, 7, 2.1), (0, 1, 0))))
save("plain", ico((0, 0, 0), 8))
save("painted", ball(), painted)
save("cut_marked", ball(), marked("fab_cut_failed"))
save("detail_marked", ball(), marked("fab_detail_failed"))
save("modifier", ball(), modifier)
save("nan", ball(), nan)
save("mirrored", ball(), mirrored)
save("flipped", ball(), flipped)
shelf = combine(brick((0, -5, 0), (10, 5, 20)), brick((9, -3, 18.5), (12, 3, 20)))
save("shelf", shelf)

def piece(obj):
    mesh = obj.data
    cap = mesh.attributes.new("fab_cap", "INT", "FACE")
    cap.data.foreach_set("value", [1 if all(mesh.vertices[v].co.x > -1e-4 for v in p.vertices)
                                   else 0 for p in mesh.polygons])
    mesh["fab_cut_role"] = "part"


block = brick((-10, -8, -8), (0, 8, 8))
for x in (-1.0, -7.0):
    block = combine(block, cone((x, 0, 7), (0, 0, 1), .8, .05, 2))  # 1 mm over the block
save("piece", block, piece)
"""


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    folder = tmp_path_factory.mktemp("detail-models")
    script = folder / "build.py"
    script.write_text(BUILD.format(tests=str(TESTS), folder=str(folder)))
    subprocess.run([str(fab_blender.find_blender()), "-b", "--factory-startup",
                    "--disable-autoexec", "--python-exit-code", "1", "--python", str(script)],
                   check=True, capture_output=True, timeout=300)
    return {p.stem: str(p) for p in folder.glob("*.blend")}


def find_outputs(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    return {name: str(folder / f"{name}.png") for name in (*VIEWS, *CLOSEUPS)}


def find(model, folder, rotate=(0, 0, 0)) -> dict:
    return blender("detail-find", model, find_outputs(folder),
                   {"sizes": SIZES, "rotate": list(rotate)}, folder)


def fix(model, folder, found, choices, keep=(), face=False, **over):
    """(result, outputs) of detail-fix with `choices` as {spot id: fix}."""
    outputs = {**find_outputs(folder), "blend": str(folder / "fixed.blend"),
               "solid": str(folder / "solid.stl")}
    params = {"sizes": SIZES, "rotate": [0, 0, 0], "mesh": found["mesh"], "spots": found["spots"],
              "choices": [{"spot": n, "fix": how, "face": face} for n, how in choices.items()],
              "keep": list(keep), **over}
    return blender("detail-fix", model, outputs, params, folder), outputs


def ids(found, kind):
    return [s["id"] for s in found["spots"] if s["kind"] == kind]


@pytest.fixture(scope="module")
def found(models, tmp_path_factory):
    folder = tmp_path_factory.mktemp("detail-found")
    return {**good(find(models["model"], folder)), "folder": folder}


@pytest.fixture(scope="module")
def flattened(models, found, tmp_path_factory):
    folder = tmp_path_factory.mktemp("detail-flat")
    choices = dict.fromkeys(ids(found, "tip"), "flatten")
    result, outputs = fix(models["model"], folder, found, choices)
    return good(result), outputs


def top(blend, folder, near=None) -> float:
    """The largest x (or z, near x) of the vertices of the saved model."""
    stl = str(folder / "top.stl")
    good(plain("export", blend, {"stl": stl}))
    if near is None:
        return bounds(stl)[1][0]
    return max(p[2] for p in points(stl) if abs(p[0] - near) < 0.6 and abs(p[1]) < 0.6)


def test_find_writes_pictures_and_rows(found):
    assert ids(found, "tip") and ids(found, "slender")
    assert all(set(row) == ROW_KEYS for row in found["spots"])
    assert len(found["mesh"]) == 64 and found["piece"] is False and found["faces"] > 0
    assert set(found) >= {"broad", "grid_mm", "skipped"}
    for name in VIEWS:
        assert (found["folder"] / f"{name}.png").stat().st_size > 1000
    closeups = found["closeups"]
    assert closeups and set(closeups.values()) <= {s["id"] for s in found["spots"]}
    for number in closeups:
        assert (found["folder"] / f"closeup-{number}.png").stat().st_size > 1000


def test_find_on_a_plain_model_is_empty(models, tmp_path):
    metrics = good(find(models["plain"], tmp_path))
    assert metrics["spots"] == [] and metrics["closeups"] == {}
    assert (tmp_path / "front.png").stat().st_size > 1000


def test_fix_flattens_and_passes(found, flattened, tmp_path):
    metrics, outputs = flattened
    assert metrics["check"]["verdict"] == "pass", metrics["check"]
    assert metrics["solid"] is False and not Path(outputs["solid"]).exists()
    assert top(outputs["blend"], tmp_path) < 8.8  # the tufts reached x = 11
    rows = {row["id"]: row for row in metrics["fixed"]}
    assert set(rows) == set(ids(found, "tip"))
    assert all(row["changed"] is True and row["removed_mm3"] > 0 for row in rows.values())
    assert set(ids(found, "slender")) & {row["was"] for row in metrics["weak"]}
    assert Path(outputs["front"]).stat().st_size > 1000
    width, height = inspect(["pixels", outputs["front"]], tmp_path / "size.json")["size"]
    assert width == 2 * height  # before and after, side by side


def test_a_face_spot_keeps_more(models, found, flattened, tmp_path):
    result, outputs = fix(models["model"], tmp_path, found,
                          dict.fromkeys(ids(found, "tip"), "flatten"), face=True)
    assert all(row["face"] is True for row in good(result)["fixed"])
    bare = top(flattened[1]["blend"], tmp_path)
    assert top(outputs["blend"], tmp_path) > bare + 0.3


def test_a_keep_ball_stops_the_trim(models, found, tmp_path):
    ball = {"at": [10, 0, 0], "radius": 1.5}  # round the end of the lower tuft
    result, outputs = fix(models["model"], tmp_path, found,
                          dict.fromkeys(ids(found, "tip"), "flatten"), keep=[ball])
    good(result)
    assert top(outputs["blend"], tmp_path) > 10.5  # the tuft ends at x = 11


SEEN = """
import json
import sys
sys.path.append({scripts!r})
import bpy
import numpy as np
import ops

out, *pngs = sys.argv[sys.argv.index("--") + 1:]
found = {{}}
for path in pngs:
    image = bpy.data.images.load(path)
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    halves = []
    for half in np.split(pixels.reshape(height, width, 4)[:, :, :3], width // height, axis=1):
        colored = half[half.max(2) - half.min(2) > 0.12]
        linear = ((colored + 0.055) / 1.055) ** 2.4
        hue = linear / linear.max(1, keepdims=True)
        slots = [np.array(rgb) / max(rgb) for rgb in ops.REGION_PALETTE[:2]]
        halves.append({{"colored": len(colored), "drawn": int((half.mean(2) < 0.75).sum()),
                        "slots": [int((np.abs(hue - s).max(1) < 0.12).sum()) for s in slots]}})
    found[path] = halves
with open(out, "w") as handle:
    json.dump(found, handle)
"""


def seen(folder, *pngs) -> list:
    """For each picture, what each of its square halves holds: its colored pixels, its pixels
    that are not background, and the pixels in the hue of paint slot 1 and 2."""
    script, out = folder / "seen.py", folder / "seen.json"
    script.write_text(SEEN.format(scripts=str(fab_blender.OPS_SCRIPT.parent)))
    subprocess.run([str(fab_blender.find_blender()), "-b", "--factory-startup",
                    "--disable-autoexec", "--python-exit-code", "1", "--python", str(script),
                    "--", str(out), *map(str, pngs)], check=True, capture_output=True, timeout=120)
    found = json.loads(out.read_text())
    return [found[str(png)] for png in pngs]


def test_fix_full_views_are_clean(flattened, tmp_path):
    _, outputs = flattened
    for view, halves in zip(VIEWS, seen(tmp_path, *(outputs[v] for v in VIEWS))):
        assert len(halves) == 2
        for half in halves:  # before, after
            assert half["colored"] == 0, (view, halves)  # no tag, ring or spot color
            assert half["drawn"] > 5000, (view, halves)  # the model itself


def test_fix_closeups_and_find_keep_their_tags(found, flattened, tmp_path):
    metrics, outputs = flattened
    pictures = [found["folder"] / f"{v}.png" for v in VIEWS]
    pictures += [outputs[f"closeup-{n}"] for n in metrics["closeups"]]
    for halves in seen(tmp_path, *pictures):
        assert all(half["colored"] > 500 for half in halves), halves


def test_fix_full_views_show_the_paint(models, tmp_path):
    found = good(find(models["painted"], tmp_path / "find"))
    result, outputs = fix(models["painted"], tmp_path / "fix", found,
                          dict.fromkeys(ids(found, "tip"), "flatten"))
    good(result)
    (front,) = seen(tmp_path, outputs["front"])
    for half in front:  # slot 1 is the ball, slot 2 the tufts; no spot color beside them
        red, green = half["slots"]
        assert red > 5000 and green > 50, front
        assert red + green > 0.97 * half["colored"], front


def test_thicken_that_is_not_needed_changes_nothing(models, found, tmp_path):
    (finger,) = ids(found, "slender")  # 2 mm thick
    result, _ = fix(models["model"], tmp_path, found, {finger: "thicken"},
                    sizes={**SIZES, "thick": 1.0})
    metrics = good(result)
    (row,) = metrics["fixed"]
    assert row["changed"] is False and row["added_mm3"] == 0 == row["removed_mm3"]
    assert finger in {weak["was"] for weak in metrics["weak"]}  # still listed
    assert row["reached_mm"] == pytest.approx(2, abs=.2)


def test_thicken_reports_the_thickness_it_reached(models, found, tmp_path):
    (finger,) = ids(found, "slender")
    result, _ = fix(models["model"], tmp_path, found, {finger: "thicken"})
    (row,) = good(result)["fixed"]
    assert row["changed"] is True and row["reached_mm"] > 2.5


def test_solid_and_leave_rows(models, found, tmp_path):
    (finger,) = ids(found, "slender")
    tip = ids(found, "tip")[0]
    result, outputs = fix(models["model"], tmp_path, found, {finger: "solid", tip: "leave"})
    metrics = good(result)
    changed = {row["id"]: row["changed"] for row in metrics["fixed"]}
    assert changed == {finger: True, tip: False}
    assert metrics["solid"] is True and Path(outputs["solid"]).stat().st_size > 84


def test_a_neighbor_solid_does_not_count_for_a_spot(models, tmp_path):
    found = good(find(models["beside"], tmp_path / "find"))
    (tip,), (finger,) = ids(found, "tip"), ids(found, "slender")
    keep = [{"at": [0, y, 2.1], "radius": 1.3} for y in (7, 8, 9, 10, 11)]  # all of the tuft
    result, _ = fix(models["beside"], tmp_path / "fix", found, {tip: "solid", finger: "solid"},
                    keep=keep)
    changed = {row["id"]: row["changed"] for row in good(result)["fixed"]}
    assert changed == {tip: False, finger: True}


def test_fix_refuses_a_changed_mesh(models, found, tmp_path):
    result, _ = fix(models["model"], tmp_path, found, {1: "leave"}, mesh="0" * 64)
    refused(result, "the details changed; run detail-find again")


def test_fix_refuses_rows_that_differ(models, found, tmp_path):
    rows = [dict(row) for row in found["spots"]]
    rows[0]["stands_mm"] += 0.01
    result, outputs = fix(models["model"], tmp_path, found, {1: "leave"}, spots=rows)
    refused(result, "the details changed; run detail-find again")
    assert not Path(outputs["blend"]).exists()


@pytest.mark.parametrize("name", ["mirrored", "flipped"])
def test_faces_the_wrong_way_are_refused_until_repaired(models, found, name, tmp_path):
    refused(find(models[name], tmp_path / "find"), "run repair first")
    result, outputs = fix(models[name], tmp_path / "fix", found, {1: "leave"})
    refused(result, "run repair first")
    assert not Path(outputs["blend"]).exists()
    repaired = str(tmp_path / "repaired.blend")
    good(plain("repair", models[name], {"blend": repaired}))
    assert good(find(repaired, tmp_path / "again"))["spots"]


PATCH = """
import sys
sys.path.append({folder!r})
import detail_check
detail_check.LIMIT_MM = -1
import ops
ops.main()
"""


def test_failed_check_marks_the_file_and_export_refuses(models, found, tmp_path, monkeypatch):
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(PATCH.format(folder=str(fab_blender.OPS_SCRIPT.parent)))
    with monkeypatch.context() as patch:
        patch.setattr(fab_blender, "OPS_SCRIPT", wrapper)
        result, outputs = fix(models["model"], tmp_path, found, {1: "leave"})
    assert good(result)["check"]["verdict"] == "fail"
    bad = outputs["blend"]
    refused(plain("export", bad, {"stl": str(tmp_path / "x.stl")}), FAILED)
    refused(plain("repair", bad, {"blend": str(tmp_path / "r.blend")}), FAILED)
    params = {"faces": [{"point": [0, 0, 0], "normal": [1, 0, 0]}], "pick": {"point": [8, 0, 0]},
              "gap_mm": 0.0, "moves": False, "pivot": None, "range": None, "holes": [],
              "margin": 1.2, "cover": 1.0, "views": None, "mesh": None}
    pictures = {view: str(tmp_path / f"cut-{view}.png") for view in VIEWS}
    refused(blender("cut-preview", bad, pictures, params, tmp_path), FAILED)
    moved = str(tmp_path / "base.blend")
    good(plain("base", bad, {"blend": moved}))
    refused(plain("export", moved, {"stl": str(tmp_path / "y.stl")}), FAILED)


def test_a_failed_check_writes_no_solid_shape(models, found, tmp_path, monkeypatch):
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(PATCH.format(folder=str(fab_blender.OPS_SCRIPT.parent)))
    monkeypatch.setattr(fab_blender, "OPS_SCRIPT", wrapper)
    (finger,) = ids(found, "slender")
    result, outputs = fix(models["model"], tmp_path, found, {finger: "solid"})
    metrics = good(result)
    assert metrics["check"]["verdict"] == "fail"
    assert metrics["solid"] is False and not Path(outputs["solid"]).exists()


@pytest.mark.parametrize("name, text", [
    ("cut_marked", "failed its cut check"), ("detail_marked", FAILED),
    ("modifier", "apply the modifiers"), ("nan", "not a number")])
def test_unfit_files_are_refused_by_both_ops(models, found, tmp_path, name, text):
    refused(find(models[name], tmp_path / "find"), text)
    result, _ = fix(models[name], tmp_path / "fix", found, {1: "leave"})
    refused(result, text)


def test_paint_beside_a_trim_is_kept(models, tmp_path):
    found = good(find(models["painted"], tmp_path / "find"))
    result, outputs = fix(models["painted"], tmp_path / "fix", found,
                          dict.fromkeys(ids(found, "tip"), "flatten"))
    assert good(result)["check"]["verdict"] == "pass"
    after = inspect([], tmp_path / "after.json", outputs["blend"])
    slots = after["attributes"]["fab_slot"]["values"]
    assert set(slots) <= {1, 2}
    colors = after["attributes"]["fab_color"]["face_mean"]
    for centre, slot, color in zip(after["centroids"], slots, colors):
        if centre[0] < 6:  # untouched
            assert slot == 1 and color[0] > 0.5
        assert max(color[:3]) > 0.5, "a black face"  # red or green, never black
    assert "fab_body" in after["attributes"] and "fab_uv" in after["uv_maps"]
    assert after["props"]["fab_colors"] == ["red", "green"] and after["materials"] == 2
    assert [i["packed"] for i in after["images"] if i["name"] == "fab_texture"] == [True]
    assert "fab_old" not in after["attributes"]
    good(fab_blender.run({"op": "export", "input": outputs["blend"],
                          "outputs": {"model_3mf": str(tmp_path / "p.3mf")},
                          "params": {"format": "3mf"}}))


@pytest.fixture(scope="module")
def piece(models, tmp_path_factory):
    folder = tmp_path_factory.mktemp("detail-piece")
    return {**good(find(models["piece"], folder)), "folder": folder}


def test_cut_piece_allows_only_flatten(models, piece, tmp_path):
    assert piece["piece"] is True
    for how in ("fill", "solid", "remove"):
        result, _ = fix(models["piece"], tmp_path / how, piece, {ids(piece, "tip")[0]: how})
        refused(result, "only flatten or leave")


def test_cut_piece_keeps_its_joint(models, piece, tmp_path):
    result, outputs = fix(models["piece"], tmp_path, piece,
                          dict.fromkeys(ids(piece, "tip"), "flatten"))
    assert good(result)["check"]["verdict"] == "pass"
    assert top(outputs["blend"], tmp_path, near=-1.0) > 8.9  # 1 mm from the cut face: kept
    assert top(outputs["blend"], tmp_path, near=-7.0) < 8.7
    after = inspect([], tmp_path / "after.json", outputs["blend"])
    assert after["props"]["fab_cut_role"] == "part"
    assert 1 in after["attributes"]["fab_cap"]["values"]


def points(stl: str) -> list:
    data = Path(stl).read_bytes()
    return [struct.unpack_from("<3f", data, 84 + 50 * n + 12 + 12 * c)
            for n in range(struct.unpack_from("<I", data, 80)[0]) for c in range(3)]


def bounds(stl: str):
    every = points(stl)
    return [min(p[i] for p in every) for i in range(3)], [max(p[i] for p in every) for i in range(3)]


def test_solid_follows_base(models, tmp_path):
    solid = str(tmp_path / "solid.stl")
    good(plain("export", models["model"], {"stl": solid}))  # the model itself, as a solid
    params = {"rotate": [90, 0, 30], "cut_mm": 0.4, "solid": solid}
    moved, shape = str(tmp_path / "base.blend"), str(tmp_path / "moved.stl")
    good(plain("base", models["model"], {"blend": moved, "solid": shape}, params))
    model = str(tmp_path / "model.stl")
    good(plain("export", moved, {"stl": model}))
    (low, high), (solid_low, solid_high) = bounds(model), bounds(shape)
    assert solid_low[2] == pytest.approx(low[2] - 0.4, abs=0.01)  # moved alike, never cut
    assert solid_high == pytest.approx(high, abs=0.01)
    assert solid_low[:2] == pytest.approx(low[:2], abs=0.4)


def test_a_wild_solid_is_refused_by_base(models, tmp_path):
    mesh = Mesh([(0, 0, 0), (2000, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    fab_mesh.write_stl(tmp_path / "wild.stl", mesh)
    params = {"solid": str(tmp_path / "wild.stl")}
    outputs = {"blend": str(tmp_path / "b.blend"), "solid": str(tmp_path / "s.stl")}
    refused(plain("base", models["model"], outputs, params), "not a number or is beyond")
    assert not Path(outputs["blend"]).exists()


def test_down_follows_rotate(models, tmp_path):
    upright = good(find(models["shelf"], tmp_path / "a"))
    assert ids(upright, "hanging")
    turned = good(find(models["shelf"], tmp_path / "b", rotate=(180, 0, 0)))
    assert not ids(turned, "hanging")

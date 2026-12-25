"""The cut-preview, cut and cut-check ops, run for real in headless Blender. Skipped where Blender
is absent.

The model is a 16 x 20 x 50 mm body with an 8 x 8 mm arm from x = 16 to 40 at z = 36 to 44, cut at
x = 19. Every op is called through fab_blender.run with its params in a payload file, as fab.py does.
"""
import json
import subprocess
from pathlib import Path

import pytest

import fab_blender
import fab_mesh
import fab_slice
from fab_db import FabDbError
from fab_mesh import Mesh

INSPECT = Path(__file__).parent / "blender_inspect.py"
VIEWS = ("front", "back", "left", "right", "top")
BODY = (0, -10, 0, 16, 10, 50)
ARM = (16, -4, 36, 40, 4, 44)
STUB = (16, -4, 36, 19, 4, 44)  # what the body keeps of the arm
PART = (19, -4, 36, 40, 4, 44)
FLARE = (29, -5, 40, 30, -4, 41)  # a 1 mm bump facing the front, inside the front outline
MARK = "fab_cut_failed"
FAILED = "this piece failed its cut check"
SPIN = {"point": [19, 0, 40], "axis": [1, 0, 0]}  # the arm turns in place
NOD = {"point": [19, 0, 40], "axis": [0, 1, 0]}  # the arm's cut face tips into the body


def no_blender() -> bool:
    try:
        fab_blender.find_blender()
    except FabDbError:
        return True
    return False


pytestmark = pytest.mark.skipif(no_blender(), reason="Blender is not installed")


# ------------------------------------------------------------------ models

def box_tris(x0, y0, z0, x1, y1, z1):
    a, b, c, d = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
    e, f, g, h = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
    tris = []
    for q in ((a, d, c, b), (e, f, g, h), (a, b, f, e), (b, c, g, f), (c, d, h, g), (d, a, e, h)):
        tris.append((q[0], q[1], q[2]))
        tris.append((q[0], q[2], q[3]))
    return tris


def union(*boxes, minus=()) -> Mesh:
    """One closed surface around axis-aligned boxes, less those in `minus`: the outer faces of a
    shared grid of cells."""
    lines = [sorted({box[axis + end] for box in (*boxes, *minus) for end in (0, 3)})
             for axis in range(3)]

    def filled(cell):
        if any(not 0 <= i < len(lines[a]) - 1 for a, i in enumerate(cell)):
            return False
        mid = [(lines[a][i] + lines[a][i + 1]) / 2 for a, i in enumerate(cell)]
        inside = (any(all(box[a] < mid[a] < box[a + 3] for a in range(3)) for box in group)
                  for group in (boxes, minus))
        return next(inside) and not next(inside)

    verts, index, faces = [], {}, []
    sides = ((0, 0, -1), (0, 0, 1), (0, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0))  # as box_tris
    for i in range(len(lines[0]) - 1):
        for j in range(len(lines[1]) - 1):
            for k in range(len(lines[2]) - 1):
                if not filled((i, j, k)):
                    continue
                tris = box_tris(lines[0][i], lines[1][j], lines[2][k],
                                lines[0][i + 1], lines[1][j + 1], lines[2][k + 1])
                for n, (di, dj, dk) in enumerate(sides):
                    if filled((i + di, j + dj, k + dk)):
                        continue
                    for tri in tris[2 * n:2 * n + 2]:
                        for p in tri:
                            if p not in index:
                                index[p] = len(verts)
                                verts.append(p)
                        faces.append(tuple(index[p] for p in tri))
    return Mesh(verts, faces)


def stl(folder: Path, name: str, *boxes, minus=()) -> str:
    fab_mesh.write_stl(folder / name, union(*boxes, minus=minus))
    return str(folder / name)


# ------------------------------------------------------------------ calls

def blender(op, source, outputs, params, folder: Path) -> dict:
    """Run a cut op the way fab.py does: the params go in a private file."""
    payload = folder / "params.json"
    payload.write_text(json.dumps(params))
    return fab_blender.run({"op": op, "input": source, "outputs": outputs,
                            "params": {"payload": str(payload)}})


def plain(op, source, outputs, params=None) -> dict:
    return fab_blender.run({"op": op, "input": source, "outputs": outputs, "params": params or {}})


def good(result: dict) -> dict:
    assert result["ok"], result.get("reason")
    return result["metrics"]


def refused(result: dict, text: str) -> None:
    assert not result["ok"]
    assert text in result["reason"]


def pictures(folder: Path) -> dict:
    return {view: str(folder / f"{view}.png") for view in VIEWS}


def cut_params(**over) -> dict:
    return {"faces": [{"point": [19, 0, 40], "normal": [1, 0, 0]}], "pick": {"point": [30, -4, 40]},
            "gap_mm": 0.0, "moves": False, "pivot": None, "range": None, "holes": [],
            "margin": 1.2, "cover": 1.0, "views": None, "mesh": None, **over}


def moving(pivot, lo, hi, **over) -> dict:
    return cut_params(gap_mm=0.4, moves=True, pivot=pivot, range=[lo, hi], **over)


def cut(model, folder: Path, sha="a" * 64, **over):
    """Preview then cut into `folder`; (metrics, outputs)."""
    folder.mkdir(parents=True, exist_ok=True)
    plan = good(blender("cut-preview", model, pictures(folder), cut_params(**over), folder))["plan"]
    outputs = {**pictures(folder), "part": str(folder / "part.blend"),
               "body": str(folder / "body.blend")}
    metrics = good(blender("cut", model, outputs, {"plan": plan, "plan_sha256": sha}, folder))
    return {**metrics, "plan": plan}, outputs


def check(model, pieces, folder: Path, marked=0, **over) -> tuple[dict, dict]:
    """Run cut-check; (metrics, outputs). piece-<n> is offered for each of the first `marked`."""
    folder.mkdir(parents=True, exist_ok=True)
    outputs = {**pictures(folder),
               **{f"piece-{n}": str(folder / f"piece-{n}.blend") for n in range(1, marked + 1)}}
    params = {"pieces": [str(p) for p in pieces], "plan_sha256": None, "gap_mm": 0.0,
              "faces": None, "pivot": None, "range": None, "accept": [], **over}
    return good(blender("cut-check", model, outputs, params, folder)), outputs


def export(blend: str, folder: Path, name="out") -> dict:
    return plain("export", blend, {"stl": str(folder / f"{name}.stl")})


# ------------------------------------------------------------------ pictures

def inspect(args: list, out: Path, blend: str | None = None) -> dict:
    cmd = [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
           *([blend] if blend else []), "--python", str(INSPECT), "--", str(out), *args]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return json.loads(out.read_text())


def colors_at(png: str, pixels: list, folder: Path) -> list:
    numbers = [str(v) for xy in pixels for v in xy]
    found = inspect(["pixels", png, *numbers], folder / "pixels.json")
    return [p["rgb"] for p in found["points"]]


def pixel(camera: dict, point) -> tuple[float, float]:
    offset = [p - t for p, t in zip(point, camera["target"])]
    across = camera["size"] / camera["scale"]
    right = sum(a * b for a, b in zip(offset, camera["right"]))
    up = sum(a * b for a, b in zip(offset, camera["up"]))
    return camera["size"] / 2 + right * across, camera["size"] / 2 - up * across


# The cut pictures' front view: centred on the model, its longest side times 1.25 across.
FRONT = {"target": [20, 0, 25], "right": [1, 0, 0], "up": [0, 0, 1], "scale": 62.5, "size": 1500}


# ------------------------------------------------------------------ shared runs

@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    with pytest.MonkeyPatch.context() as env:
        folder = tmp_path_factory.mktemp("cuts")
        env.setenv("CTA_CONFIG", str(folder / "no-config.toml"))
        yield folder


@pytest.fixture(scope="module")
def model(shared):
    out = shared / "model.blend"
    good(plain("repair", stl(shared, "model.stl", BODY, ARM), {"blend": str(out)}))
    return str(out)


@pytest.fixture(scope="module")
def whole(model, shared):
    """A moving cut that passes."""
    return cut(model, shared / "whole", **{k: v for k, v in moving(SPIN, -90, 90).items()})


@pytest.fixture(scope="module")
def failed(model, shared):
    """A moving cut that fails only its swing: the cut face tips into the body at 6 degrees."""
    return cut(model, shared / "failed", **moving(NOD, -6.5, 6.5))


def plan_checks(metrics) -> dict:
    """The params cut-check takes from a plan."""
    return {key: metrics["plan"][key] for key in ("gap_mm", "faces", "pivot", "range")}


# ------------------------------------------------------------------ cut-preview

def test_line_and_pick_on_a_view(model, tmp_path):
    views = {name: str(tmp_path / f"fv-{name}.png") for name in (
        "front", "back", "left", "right", "top", "underside", "high-front-left",
        "high-front-right", "high-back-left", "high-back-right")}
    seen = good(plain("feature-views", model, views))
    front = seen["views"]["front"]
    x19 = pixel(front, (19, 0, 40))[0]
    params = cut_params(faces=[{"view": "front", "line": [[x19, 100], [x19, 1100]]}],
                        pick={"view": "front", "at": list(pixel(front, (30, 0, 40)))},
                        views=seen["views"], mesh=seen["mesh"])
    plan = good(blender("cut-preview", model, pictures(tmp_path), params, tmp_path))["plan"]
    [face] = plan["faces"]
    assert face["normal"] == pytest.approx([1, 0, 0], abs=1e-3)
    assert face["point"][0] == pytest.approx(19, abs=1e-3)
    assert plan["pick"]["point"] == pytest.approx([30, -4, 40], abs=1e-3)
    assert "views" not in plan and "mesh" not in plan
    params["mesh"] = "0" * 64
    refused(blender("cut-preview", model, pictures(tmp_path), params, tmp_path),
            "run feature-views again")


def test_preview_pictures_and_metrics(model, tmp_path):
    outputs = pictures(tmp_path)
    metrics = good(blender("cut-preview", model, outputs, cut_params(), tmp_path))
    for path in outputs.values():
        assert Path(path).read_bytes().startswith(b"\x89PNG")
    part, body, rim = colors_at(outputs["front"], [pixel(FRONT, (30, -4, 40)),
                                                   pixel(FRONT, (8, -10, 20)),
                                                   pixel(FRONT, (19, -4, 40))], tmp_path)
    assert part[2] > part[0] + 0.2, "the part is blue"
    assert max(body) - min(body) < 0.05, "the body is grey"
    assert rim[0] > rim[1] + 0.25 and rim[0] > rim[2] + 0.25, "the cut line is red"
    assert metrics["part_size_mm"] == pytest.approx([21, 8, 8], abs=1e-3)
    assert metrics["body_size_mm"] == pytest.approx([19, 20, 50], abs=1e-3)
    assert metrics["cap_area_mm2"] == pytest.approx(64, abs=1e-2)
    assert metrics["nudge_mm"] == 0 and metrics["healed"] is False and metrics["holes"] == []


def test_cut_refusals_come_before_the_pictures(model, tmp_path):
    for over, text in (
            ({"pick": {"point": [30, -20, 40]}}, "away from the surface"),
            ({"pick": {"view": "front", "at": [10, 10]}}, "views"),
            ({"moves": True, "range": [-9, 9]}, "a moving joint needs a pivot"),
            ({"moves": True, "pivot": SPIN}, "a moving joint needs a range")):
        refused(blender("cut-preview", model, pictures(tmp_path), cut_params(**over), tmp_path), text)
    assert not list(tmp_path.glob("*.png"))


# ------------------------------------------------------------------ cut

def test_cut_passes_and_exports(whole, tmp_path):
    metrics, outputs = whole
    assert metrics["check"]["verdict"] == "pass"
    assert metrics["check"]["swing"]["verdict"] == "pass"
    assert metrics["check"]["accepted"] == []
    assert "excused" not in metrics["check"]["surface"]
    assert set(metrics["check"]["outline"]) == set(VIEWS)
    assert metrics["part"]["manifold"] and metrics["body"]["manifold"]
    for name in ("part", "body"):
        good(export(outputs[name], tmp_path, name))
    for view in VIEWS:
        assert Path(outputs[view]).read_bytes().startswith(b"\x89PNG")


def test_holes_are_drilled_and_give_the_pivot(model, tmp_path):
    hole = {"face": 1, "at": None, "diameter": [3, 3.2], "depth": [4, 5]}
    metrics, outputs = cut(model, tmp_path, gap_mm=0.4, moves=True, range=[-30, 30],
                           holes=[hole])
    [drilled] = metrics["holes"]
    assert drilled["at"] == pytest.approx([19, 0, 40], abs=1e-3)
    assert metrics["plan"]["holes"][0]["at"] == pytest.approx([19, 0, 40], abs=1e-3)
    assert metrics["plan"]["pivot"]["point"] == pytest.approx([19, 0, 40], abs=1e-3)
    assert metrics["plan"]["pivot"]["axis"] == pytest.approx([1, 0, 0], abs=1e-6)
    assert metrics["check"]["verdict"] == "pass"
    good(export(outputs["part"], tmp_path))
    mesh = fab_mesh.read_stl(tmp_path / "out.stl")
    assert any(v[0] == pytest.approx(23.2, abs=1e-3) for v in mesh.vertices), "the hole's end"


def test_painted_pieces_keep_their_slots(model, tmp_path):
    segmented, painted = str(tmp_path / "seg.blend"), str(tmp_path / "paint.blend")
    regions = good(plain("segment", model, {"blend": segmented}, {"signal": "shape"}))["region_list"]
    slots = {str(r["id"]): 2 if r["centroid"][0] > 16.5 else 1 for r in regions}
    good(plain("paint", segmented, {"blend": painted},
               {"colors": ["white", "red"], "slots": slots, "border_passes": 0}))
    metrics, outputs = cut(painted, tmp_path / "cut")
    assert metrics["paint"]["cap_slots"] == [2, 1]
    holds = {}
    for name in ("part", "body"):
        path = tmp_path / f"{name}.3mf"
        found = good(plain("export", outputs[name], {"model_3mf": str(path)}, {"format": "3mf"}))
        holds[name] = {int(k) for k, v in found["expected_slots"].items() if v}
        assert set(fab_slice.painted_slots(path)) == holds[name]
    assert holds == {"part": {2}, "body": {1, 2}}


# ------------------------------------------------------------------ the failed mark

def test_failed_check_blocks_export_and_repair(failed, tmp_path):
    metrics, outputs = failed
    assert metrics["check"]["verdict"] == "fail"
    assert metrics["check"]["swing"]["verdict"] == "fail"
    assert not metrics["check"]["surface"]["spots"]
    for name in ("part", "body"):
        based = str(tmp_path / f"{name}-base.blend")
        good(plain("base", outputs[name], {"blend": based}))
        for blend in (outputs[name], based):
            refused(export(blend, tmp_path, name), FAILED)
            refused(plain("repair", blend, {"blend": str(tmp_path / "again.blend")}), FAILED)
    assert not list(tmp_path.glob("*.stl")) and not (tmp_path / "again.blend").exists()
    refused(blender("cut-preview", outputs["body"], pictures(tmp_path), cut_params(), tmp_path),
            FAILED)


def test_swing_failure_stays_marked_without_its_plan(failed, model, tmp_path):
    metrics, outputs = failed
    pieces = [outputs["part"], outputs["body"]]
    base = plan_checks(metrics)
    for folder, over in (("noplan", {**base, "range": [0, 0]}),
                         ("other", {**base, "range": [0, 0], "plan_sha256": "b" * 64})):
        found, written = check(model, pieces, tmp_path / folder, marked=2, **over)
        assert found["check"]["verdict"] == "pass"
        assert found["cleared"] == []
        assert not Path(written["piece-1"]).exists() and not Path(written["piece-2"]).exists()
    found, _ = check(model, pieces, tmp_path / "same", marked=2, plan_sha256="a" * 64, **base)
    assert found["check"]["verdict"] == "fail" and found["cleared"] == []
    refused(export(outputs["part"], tmp_path), FAILED)


def test_trimmed_piece_is_cleared_on_a_new_file(failed, model, tmp_path):
    metrics, outputs = failed
    trimmed = str(tmp_path / "trimmed.blend")
    edit = ("import bpy\n"
            "mesh = bpy.data.objects['Model'].data\n"
            "for v in mesh.vertices:\n"
            "    if v.co.x < 19.25: v.co.x = 19.28\n"
            f"bpy.ops.wm.save_as_mainfile(filepath={trimmed!r})\n")
    subprocess.run([str(fab_blender.find_blender()), "-b", "--factory-startup",
                    "--disable-autoexec", outputs["part"], "--python-expr", edit],
                   check=True, capture_output=True, timeout=120)
    found, written = check(model, [trimmed, outputs["body"]], tmp_path / "ok", marked=2,
                           plan_sha256="a" * 64, **plan_checks(metrics))
    assert found["check"]["verdict"] == "pass"
    assert found["cleared"] == [1, 2]
    good(export(written["piece-1"], tmp_path, "cleared"))
    refused(export(trimmed, tmp_path), FAILED)
    refused(export(outputs["body"], tmp_path), FAILED)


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

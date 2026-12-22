"""Feature painting: views with recorded cameras, run for real in headless Blender.

One module fixture builds the repaired meshes and their wide views once; each test copies that tree
into its own workspace, so later tests spend Blender runs only on what they check.
"""
import contextlib
import copy
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import color_fixtures
import fab
import fab_blender
from fab_db import FabDbError
from test_fab_blender_ops import (  # noqa: F401 - `design` is a fixture, used by name
    DID, no_blender, ok, run, ws)
from test_fab_color import png_size

pytestmark = pytest.mark.skipif(no_blender(), reason="Blender is not installed")

INSPECT = Path(__file__).parent / "blender_inspect.py"
VIEW_NAMES = ("front", "back", "left", "right", "top", "underside")


def _quiet(*argv) -> dict:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fab.main(list(argv))
    assert code == 0, err.getvalue()
    return json.loads(out.getvalue())


@pytest.fixture(scope="module")
def golden(tmp_path_factory):
    """A workspace and database holding two repaired meshes and the wide views of each."""
    base = tmp_path_factory.mktemp("golden")
    (base / "workspace").mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CTA_FABRICATION_DIR", str(base / "fabrication"))
        patch.setenv("CTA_FABRICATION_WORKSPACE", str(base / "workspace"))
        patch.setenv("CTA_INVENTORY_DIR", str(base / "inventory"))
        patch.setenv("CTA_CONFIG", str(base / "missing-config.toml"))
        patch.delenv("CTA_FABRICATION_BACKUP_DIR", raising=False)
        _quiet("design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy")
        corners = color_fixtures.offset_cubes_stl(base / "workspace" / "cubes.stl")
        color_fixtures.vertex_color_obj(base / "workspace" / "painted.obj")
        built = {"base": base, "corners": corners}
        for key, name in (("plain", "cubes.stl"), ("painted", "painted.obj")):
            repaired = _quiet("blender", "repair", "--design", DID, "--input", name)
            blend = repaired["outputs"]["blend"]
            built[key] = {"blend": blend,
                          "views": _quiet("blender", "feature-views", "--design", DID, "--input", blend)}
    return built


@pytest.fixture
def views(golden, tmp_path):
    """The golden tree copied into this test's own workspace and database."""
    for name in ("workspace", "fabrication"):
        shutil.copytree(golden["base"] / name, tmp_path / name, dirs_exist_ok=True)
    return golden


def read_report(out: dict) -> dict:
    return json.loads((ws() / out["outputs"]["report"]).read_text())


def all_files() -> list[str]:
    return sorted(p.relative_to(ws()).as_posix() for p in ws().rglob("*") if p.is_file())


def pixels(png: str, points, tmp_path: Path) -> dict:
    """Per point: its color, and the columns and rows the model covers within 20 pixels of it."""
    out = tmp_path / "pixels.json"
    flat = [str(v) for point in points for v in point]
    cmd = [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
           "--python", str(INSPECT), "--", str(out), "pixels", str(ws() / png), *flat]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return json.loads(out.read_text())


def project(camera: dict, point) -> tuple[float, float]:
    rel = [p - t for p, t in zip(point, camera["target"])]
    dot = lambda axis: sum(r * a for r, a in zip(rel, camera[axis]))  # noqa: E731
    return (750 + dot("right") / camera["scale"] * 1500, 750 - dot("up") / camera["scale"] * 1500)


def closeup_argv(views, *extra):
    plain = views["plain"]
    return ("blender", "feature-views", "--design", DID, "--input", plain["blend"],
            "--views", plain["views"]["outputs"]["report"], "--stdin-json", *extra)


def feed(monkeypatch, data) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def one_box(view="front", box=(600, 600, 900, 900)) -> dict:
    return {"closeups": [{"view": view, "box": list(box)}]}


def closeups(capsys, monkeypatch, views, data, report=None) -> dict:
    feed(monkeypatch, data)
    argv = list(closeup_argv(views))
    if report is not None:
        argv[argv.index("--views") + 1] = report
    return ok(capsys, *argv)


def test_feature_views_records_cameras(views, tmp_path):
    out = views["plain"]["views"]
    for name in VIEW_NAMES:
        assert png_size(ws() / out["outputs"][name]) == (1500, 1500)
    report = read_report(out)
    assert report["kind"] == "feature-views"
    assert report["input"] == views["plain"]["blend"]
    assert len(report["mesh"]) == 64 and int(report["mesh"], 16) >= 0
    assert set(report["views"]) == set(VIEW_NAMES)
    assert len({camera["scale"] for camera in report["views"].values()}) == 1
    assert all(camera["size"] == 1500 for camera in report["views"].values())
    front = report["views"]["front"]
    outer = project(front, views["corners"]["outer"])
    inner = project(front, views["corners"]["inner"])
    seen = pixels(out["outputs"]["front"], (outer, inner), tmp_path)["points"]
    # the small cube's top right corner: the model ends there, rightwards and upwards
    assert abs(seen[0]["cols"][1] + 1 - outer[0]) <= 2
    assert abs(seen[0]["rows"][0] - outer[1]) <= 2
    # its bottom left corner: the model starts there
    assert abs(seen[1]["cols"][0] - inner[0]) <= 2
    assert abs(seen[1]["rows"][1] + 1 - inner[1]) <= 2


def test_feature_views_uses_own_color(views, tmp_path):
    # the OBJ importer stands the file up, so its first (red) face looks backwards
    red = pixels(views["painted"]["views"]["outputs"]["back"], ((750, 750),), tmp_path)
    r, g, _ = red["points"][0]["rgb"]
    assert r > 0.5 and g < 0.3
    gray = pixels(views["plain"]["views"]["outputs"]["front"], ((600, 900),), tmp_path)
    r, g, b = gray["points"][0]["rgb"]
    assert max(r, g, b) - min(r, g, b) < 0.05
    assert max(abs(c - k) for c, k in zip((r, g, b), gray["background"])) > 0.03


def test_closeup_frames_the_box(capsys, monkeypatch, views):
    before = read_report(views["plain"]["views"])
    out = closeups(capsys, monkeypatch, views, one_box(box=(900, 300, 1200, 500)))
    assert set(out["outputs"]) == {"closeup-1", "report"}
    assert png_size(ws() / out["outputs"]["closeup-1"]) == (1500, 1500)
    report = read_report(out)
    front, close = report["views"]["front"], report["views"]["closeup-1"]
    assert close["of"] == "front"
    assert close["scale"] == pytest.approx(front["scale"] * 0.2 * 1.3, rel=0.01)
    assert close["look"] == pytest.approx(front["look"], abs=1e-6)
    # the box's centre, (1050, 400), is the middle of the close-up
    assert project(front, close["target"]) == pytest.approx((1050, 400), abs=0.5)
    assert {name: report["views"][name] for name in VIEW_NAMES} == before["views"]
    assert report["mesh"] == before["mesh"]


def test_second_closeup_run_appends(capsys, monkeypatch, views):
    first = closeups(capsys, monkeypatch, views, one_box())
    second = closeups(capsys, monkeypatch, views, one_box("top", (100, 100, 400, 400)),
                      report=first["outputs"]["report"])
    assert set(second["outputs"]) == {"closeup-2", "report"}
    old, new = read_report(first)["views"], read_report(second)["views"]
    assert new["closeup-1"] == old["closeup-1"]
    assert new["closeup-2"]["of"] == "top"
    assert set(new) == {*VIEW_NAMES, "closeup-1", "closeup-2"}


def test_closeup_run_refuses_a_changed_mesh(capsys, monkeypatch, views):
    rel = views["plain"]["views"]["outputs"]["report"]
    report = read_report(views["plain"]["views"])
    report["mesh"] = "0" * 64
    (ws() / rel).write_text(json.dumps(report))
    before = all_files()
    feed(monkeypatch, one_box())
    code, _, err = run(capsys, *closeup_argv(views))
    assert code == 2 and "run feature-views again" in err
    assert all_files() == before


BAD_STDIN = {
    "view not in the report": one_box("closeup-1"),
    "unknown view": one_box("x/../y"),
    "outside the frame": one_box(box=(0, 0, 1501, 100)),
    "negative": one_box(box=(-1, 0, 100, 100)),
    "x1 not above x0": one_box(box=(300, 100, 300, 400)),
    "y1 not above y0": one_box(box=(100, 400, 300, 100)),
    "13 close-ups": {"closeups": one_box()["closeups"] * 13},
    "no close-ups": {"closeups": []},
    "unknown key": {**one_box(), "extra": 1},
    "unknown key in a close-up": {"closeups": [{**one_box()["closeups"][0], "extra": 1}]},
    "boolean": one_box(box=(True, 0, 100, 100)),
    "text": one_box(box=("0", 0, 100, 100)),
    "three numbers": one_box(box=(0, 0, 100)),
    "view is a list": one_box(["front"]),
    "not an object": "[]",
    "not json": "{",
    "deeply nested": '{"closeups":' + "[" * 100_000 + "]" * 100_000 + "}",
    "5000-digit number": '{"closeups":[{"view":"front","box":[0,0,100,' + "9" * 5000 + "]}]}",
    "400-digit number": '{"closeups":[{"view":"front","box":[0,0,100,' + "9" * 400 + "]}]}",
    "NaN": '{"closeups":[{"view":"front","box":[0,0,100,NaN]}]}',
    "too long": " " * 2_000_001,
}


@pytest.mark.parametrize("case", BAD_STDIN)
def test_closeup_input_refused(capsys, monkeypatch, views, case):
    before = all_files()
    feed(monkeypatch, BAD_STDIN[case])
    code, _, err = run(capsys, *closeup_argv(views))
    assert code == 2, err
    assert all_files() == before


def test_closeup_input_that_is_not_text_refused(capsys, monkeypatch, views):
    before = all_files()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"\xff\xfe{"), encoding="utf-8"))
    code, _, err = run(capsys, *closeup_argv(views))
    assert code == 2 and "not valid JSON" in err, err
    assert all_files() == before


def _camera(**changes):
    def change(report):
        report["views"]["front"].update(changes)
    return change


def _closeup_names(*names):
    def change(report):
        for name in names:
            report["views"][name] = {**report["views"]["front"], "of": "front"}
    return change


BAD_REPORTS = {
    "a view named x/../y": _closeup_names("x/../y"),
    "closeup-25": _closeup_names("closeup-25"),
    "a wide view is missing": lambda r: r["views"].pop("top"),
    "no room for another close-up": _closeup_names("closeup-24"),
    "unknown camera key": _camera(extra=1),
    "scale 0": _camera(scale=0),
    "scale is a boolean": _camera(scale=True),
    "infinite": _camera(target=[0, 0, float("inf")]),
    "huge": _camera(right=[10 ** 400, 0, 0]),
    "short vector": _camera(up=[0, 1]),
    "a wide view with of": _camera(of="front"),
    "of a close-up": lambda r: r["views"].update(
        {"closeup-1": {**r["views"]["front"], "of": "closeup-1"}}),
    "wrong kind": lambda r: r.update(kind="segment"),
    "another input": lambda r: r.update(input="blends/other.blend"),
    "no mesh": lambda r: r.pop("mesh"),
    "mesh is not a digest": lambda r: r.update(mesh="a" * 3_000_000),
    "over 8 MiB": lambda r: r.update(pad="x" * (8 * 1024 * 1024)),
}


@pytest.mark.parametrize("case", BAD_REPORTS)
def test_closeup_report_refused(capsys, monkeypatch, views, case):
    path = ws() / views["plain"]["views"]["outputs"]["report"]
    report = json.loads(path.read_text())
    BAD_REPORTS[case](report)
    path.write_text(json.dumps(report))
    before = all_files()
    feed(monkeypatch, one_box())
    code, _, err = run(capsys, *closeup_argv(views))
    assert code == 2 and "run feature-views again" in err, err
    assert all_files() == before


@pytest.mark.parametrize("case", ["outside the folder", "a symlink", "a symlinked folder", "missing",
                                  "deeply nested"])
def test_closeup_report_path_refused(capsys, monkeypatch, views, case):
    real = ws() / views["plain"]["views"]["outputs"]["report"]
    given = real.parent / "other.json"
    if case == "outside the folder":
        given = ws() / "validation-reports" / "other.json"
        shutil.copy(real, given)
    elif case == "a symlink":
        given.symlink_to(real)
    elif case == "a symlinked folder":
        (real.parent / "link").symlink_to(real.parent, target_is_directory=True)
        given = real.parent / "link" / real.name
    elif case == "deeply nested":
        given.write_text("[" * 100_000 + "]" * 100_000)
    before = all_files()
    feed(monkeypatch, one_box())
    argv = list(closeup_argv(views))
    argv[argv.index("--views") + 1] = str(given)
    code, _, err = run(capsys, *argv)
    assert code == 2 and "run feature-views again" in err, err
    assert all_files() == before


@pytest.mark.parametrize("flag", ["--views", "--stdin-json"])
def test_views_and_stdin_go_together(capsys, monkeypatch, views, flag):
    argv = list(closeup_argv(views))
    if flag == "--views":
        argv.remove("--stdin-json")
    else:
        del argv[argv.index("--views"):argv.index("--views") + 2]
    before = all_files()
    feed(monkeypatch, one_box())
    code, _, err = run(capsys, *argv)
    assert code == 2 and "--views and --stdin-json go together" in err, err
    assert all_files() == before


@pytest.mark.parametrize("how", ["refused", "crashed"])
def test_failed_views_leave_no_file(capsys, monkeypatch, views, how):
    def fail_after_two(payload, timeout=None):
        for path in list(payload["outputs"].values())[:2]:
            Path(path).write_bytes(b"\x89PNG half a run")
        if how == "crashed":
            raise FabDbError("Blender exit 1")
        return {"ok": False, "reason": "no", "metrics": {}}

    before = all_files()
    monkeypatch.setattr(fab_blender, "run", fail_after_two)
    code, _, _ = run(capsys, "blender", "feature-views", "--design", DID, "--input",
                     views["plain"]["blend"])
    assert code == (1 if how == "crashed" else 2)
    assert all_files() == before


# The labeller's answer, checked without Blender.

FRONT_VIEWS = {"views": {"front": {}}}


def answer() -> dict:
    return {"colors": ["green", "white", "yellow", "black"], "base": "body", "label_model": "sonnet",
            "features": [
                {"name": "body", "color": "green", "on": None, "outlines": []},
                {"name": "eye_left", "color": "yellow", "on": "body", "outlines": [
                    {"view": "front", "points": [[610, 640], [700, 632], [705, 700]],
                     "unsure": [[610, 640], [700, 632]]}]}]}


def _eye(data: dict) -> dict:
    return data["features"][1]


def _outline(data: dict) -> dict:
    return _eye(data)["outlines"][0]


def _ring(count: int) -> list:
    return [[n, n * n % 97] for n in range(count)]


def _features(data: dict, total: int) -> None:
    data["features"] += [{**copy.deepcopy(_eye(data)), "name": f"spot_{n}"}
                         for n in range(total - len(data["features"]))]


def test_check_features_accepts_good():
    assert fab._check_features(answer(), FRONT_VIEWS) == answer()


AT_THE_LIMIT = {
    "40 features": lambda d: _features(d, 40),
    "200 outlines": lambda d: _eye(d).update(outlines=[copy.deepcopy(_outline(d))] * 200),
    "3 points": lambda d: _outline(d).update(points=[[0, 0], [1500, 0], [1500, 1500]]),
    "64 points": lambda d: _outline(d).update(points=_ring(64)),
    "64 unsure points": lambda d: _outline(d).update(unsure=_ring(64)),
    "no unsure": lambda d: _outline(d).pop("unsure"),
    "fractions": lambda d: _outline(d).update(points=[[0.5, 0.5], [2.5, 0.5], [2.5, 1.5]]),
    "16 colors": lambda d: d["colors"].extend(f"color {n}" for n in range(12)),
    "on nothing": lambda d: _eye(d).update(on=None),
    "corrected and self_fixed": lambda d: d.update(corrected=["eye_left"], self_fixed=["body"]),
}


@pytest.mark.parametrize("case", AT_THE_LIMIT)
def test_check_features_accepts_at_the_limit(case):
    data = answer()
    AT_THE_LIMIT[case](data)
    expected = copy.deepcopy(data)
    assert fab._check_features(data, FRONT_VIEWS) == expected


# case -> (change to the good answer, the field the error must name)
BAD_ANSWERS = {
    "color off the list": (lambda d: _eye(d).update(color="red"), "color"),
    "color is a list": (lambda d: _eye(d).update(color=["yellow"]), "color"),
    "duplicate color": (lambda d: d["colors"].append("Green"), "colors"),
    "bad color name": (lambda d: d["colors"].append("red "), "colors"),
    "color name is a number": (lambda d: d["colors"].append(3), "colors"),
    "no colors": (lambda d: d.update(colors=[]), "colors"),
    "17 colors": (lambda d: d["colors"].extend(f"color {n}" for n in range(13)), "colors"),
    "colors is text": (lambda d: d.update(colors="green"), "colors"),
    "no colors key": (lambda d: d.pop("colors"), "colors"),
    "duplicate name": (lambda d: _eye(d).update(name="body"), "name"),
    "bad name": (lambda d: _eye(d).update(name="Eye Left"), "name"),
    "33-character name": (lambda d: _eye(d).update(name="a" * 33), "name"),
    "name is a list": (lambda d: _eye(d).update(name=["eye"]), "name"),
    "no base key": (lambda d: d.pop("base"), "base"),
    "base is not a feature": (lambda d: d.update(base="torso"), "base"),
    "base is a list": (lambda d: d.update(base=["body"]), "base"),
    "base with an on": (lambda d: d["features"][0].update(on="eye_left"), "base"),
    "base with outlines": (lambda d: d["features"][0].update(outlines=[_outline(d)]), "base"),
    "unknown on": (lambda d: _eye(d).update(on="head"), "on"),
    "on is a list": (lambda d: _eye(d).update(on=["body"]), "on"),
    "on itself": (lambda d: _eye(d).update(on="eye_left"), "loop"),
    "loop of on": (lambda d: (_features(d, 3), _eye(d).update(on="spot_0"),
                              d["features"][2].update(on="eye_left")), "loop"),
    "no outline": (lambda d: _eye(d).update(outlines=[]), "outlines"),
    "outlines is not a list": (lambda d: _eye(d).update(outlines={}), "outlines"),
    "unknown view": (lambda d: _outline(d).update(view="closeup-1"), "view"),
    "view is a list": (lambda d: _outline(d).update(view=["front"]), "view"),
    "2 points": (lambda d: _outline(d).update(points=_ring(3)[:2]), "points"),
    "65 points": (lambda d: _outline(d).update(points=_ring(65)), "points"),
    "points is not a list": (lambda d: _outline(d).update(points="1,2"), "points"),
    "three coordinates": (lambda d: _outline(d)["points"].append([1, 2, 3]), "points"),
    "coordinate 1501": (lambda d: _outline(d)["points"].append([1501, 0]), "points"),
    "coordinate -1": (lambda d: _outline(d)["points"].append([0, -1]), "points"),
    "coordinate true": (lambda d: _outline(d)["points"].append([True, 0]), "points"),
    "coordinate NaN": (lambda d: _outline(d)["points"].append([float("nan"), 0]), "points"),
    "coordinate is huge": (lambda d: _outline(d)["points"].append([10 ** 400, 0]), "points"),
    "zero area": (lambda d: _outline(d).update(points=[[0, 0], [5, 5], [9, 9]]), "area"),
    "1 unsure point": (lambda d: _outline(d).update(unsure=[[0, 0]]), "unsure"),
    "65 unsure points": (lambda d: _outline(d).update(unsure=_ring(65)), "unsure"),
    "unsure outside the frame": (lambda d: _outline(d).update(unsure=[[0, 0], [0, 1501]]), "unsure"),
    "41 features": (lambda d: _features(d, 41), "features"),
    "no features": (lambda d: d.update(features=[]), "features"),
    "features is not a list": (lambda d: d.update(features={}), "features"),
    "201 outlines": (lambda d: _eye(d).update(outlines=[_outline(d)] * 201), "outlines"),
    "201 outlines over features": (
        lambda d: (_eye(d).update(outlines=[_outline(d)] * 101), _features(d, 3)), "outlines"),
    "unknown key": (lambda d: d.update(extra=1), "answer"),
    "unknown key in a feature": (lambda d: _eye(d).update(extra=1), r"features\[1\]"),
    "a feature lacks on": (lambda d: _eye(d).pop("on"), r"features\[1\]"),
    "a feature is text": (lambda d: d["features"].append("nose"), r"features\[2\]"),
    "unknown key in an outline": (lambda d: _outline(d).update(extra=1), r"outlines\[0\]"),
    "an outline lacks points": (lambda d: _outline(d).pop("points"), r"outlines\[0\]"),
    "label_model gpt": (lambda d: d.update(label_model="gpt"), "label_model"),
    "no label_model": (lambda d: d.pop("label_model"), "label_model"),
    "corrected not a feature": (lambda d: d.update(corrected=["nose"]), "corrected"),
    "corrected is text": (lambda d: d.update(corrected="body"), "corrected"),
    "corrected holds a list": (lambda d: d.update(corrected=[["body"]]), "corrected"),
    "self_fixed not a feature": (lambda d: d.update(self_fixed=["nose"]), "self_fixed"),
}


@pytest.mark.parametrize("case", BAD_ANSWERS)
def test_check_features_refuses(case):
    change, field = BAD_ANSWERS[case]
    data = answer()
    change(data)
    with pytest.raises(fab.FabError, match=field):
        fab._check_features(data, FRONT_VIEWS)


def test_check_features_refuses_a_non_object():
    with pytest.raises(fab.FabError, match="answer"):
        fab._check_features([], FRONT_VIEWS)

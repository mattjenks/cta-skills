"""The cut-preview, cut and cut-check commands. The fake Blender stands in for the ops: it writes
each output it is offered and echoes the params it was given. One test at the end runs the real one.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import fab
import fab_blender
import fab_mesh
from fab_db import FabDbError
from fab_mesh import Mesh
from test_fab_blender import DID, design, fake_blender, ok, put, run, ws  # noqa: F401
from test_fab_cut_ops import box_tris

OTHER = "2026-12-07-test-wyvern"
CAMERA = {"target": [0, 0, 0], "right": [1, 0, 0], "up": [0, 0, 1], "look": [0, 1, 0],
          "scale": 100, "size": 1500}
VIEWS = ("front", "back", "left", "right", "top")
MODEL = f"blender-projects/{DID}/model.blend"
ONE = f"blender-projects/{DID}/one.blend"
TWO = f"blender-projects/{DID}/two.stl"
FACE = {"point": [19, 0, 40], "normal": [1, 0, 0]}
HOLE = {"face": 1, "diameter": [3, 3.2], "depth": [4, 5]}
PIVOT = {"point": [19, 0, 40], "axis": [1, 0, 0]}
SPOT = {"id": 1, "kind": "added", "at": [1, 2, 3], "size_mm": [1, 1, 1], "worst_mm": 0.5}

FAKE = """\
open({log!r}, "a").write("run\\n")
prm = json.load(open(payload["params"]["payload"]))
op = payload["op"]
for name, path in payload["outputs"].items():
    if not name.startswith("piece-") or int(name[6:]) in {cleared!r}:
        open(path, "wb").write(b"written")
metrics = {{"seen": prm, "outputs_offered": sorted(payload["outputs"])}}
if op == "cut-preview":
    keys = ("gap_mm", "moves", "range", "margin", "cover", "faces", "pick", "pivot", "holes")
    plan = {{k: prm[k] for k in keys}}
    plan["faces"] = [f if "point" in f else {{"point": [19, 0, 0], "normal": [1, 0, 0]}}
                     for f in plan["faces"]]
    if "at" in plan["pick"]:
        plan["pick"] = {{"point": [30, 0, 40]}}
    if plan["moves"] and plan["pivot"] is None:
        plan["pivot"] = {{"point": [19, 0, 40], "axis": [1, 0, 0]}}
    plan.update(json.loads({patch!r}))
    metrics["plan"] = plan
else:
    metrics["check"] = {{"verdict": {verdict!r}, "surface": {{"spots": {spots!r}}}}}
    metrics["cleared"] = {cleared!r}
if {reason!r} is not None:
    emit({{"ok": False, "op": op, "reason": {reason!r}, "metrics": {{}}}})
else:
    emit({{"ok": True, "op": op, "metrics": metrics}})
"""


@pytest.fixture(autouse=True)
def _backup(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_FABRICATION_BACKUP_DIR", str(tmp_path / "backup"))


@pytest.fixture
def blender(fake_blender, tmp_path):
    """Install the fake; calls() counts the ops it ran."""
    log = tmp_path / "runs.log"

    def install(*, verdict="pass", cleared=(), spots=(), patch=None, reason=None):
        fake_blender(FAKE.format(log=str(log), verdict=verdict, cleared=list(cleared),
                                 spots=list(spots), patch=json.dumps(patch or {}), reason=reason))

    install.calls = lambda: len(log.read_text().splitlines()) if log.exists() else 0
    install()
    return install


@pytest.fixture
def files(design):
    put(MODEL, b"model")
    put(ONE, b"one")
    put(TWO, b"two")


def sha(rel: str) -> str:
    return hashlib.sha256((ws() / rel).read_bytes()).hexdigest()


def read(rel: str) -> dict:
    return json.loads((ws() / rel).read_text())


def every_file() -> set[str]:
    return {p.relative_to(ws()).as_posix() for p in ws().rglob("*") if p.is_file()}


def feed(monkeypatch, data):
    text = data if isinstance(data, str) else json.dumps(data)
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def request_(**over) -> dict:
    data = {"faces": [dict(FACE)], "pick": {"point": [30, 0, 40]}, "moves": False, **over}
    return {k: v for k, v in data.items() if v is not ...}


def views_report() -> str:
    report = {"kind": "feature-views", "input": MODEL, "mesh": "0" * 64,
              "views": {name: CAMERA for name in fab.FEATURE_VIEWS}}
    put(f"validation-reports/{DID}/views.json", json.dumps(report).encode())
    return f"validation-reports/{DID}/views.json"


def preview_argv(*extra, input=MODEL):
    return ["blender", "cut-preview", "--design", DID, "--input", input, *extra, "--stdin-json"]


def cut_argv(plan, input=MODEL, did=DID):
    return ["blender", "cut", "--design", did, "--input", input, "--plan", plan]


def check_argv(*extra, pieces=(ONE, TWO), input=MODEL, did=DID):
    return ["blender", "cut-check", "--design", did, "--input", input,
            *[a for piece in pieces for a in ("--piece", piece)], *extra]


def preview(capsys, monkeypatch, **over) -> str:
    feed(monkeypatch, request_(**over))
    return ok(capsys, *preview_argv())["outputs"]["report"]


def refused(capsys, argv, text: str):
    before = every_file()
    code, out, err = run(capsys, *argv)
    assert code == 2, err or out
    message = json.loads(err)["error"]
    assert text in message, message
    assert every_file() == before
    return message


# ------------------------------------------------------------------ the request's ranges

def face(**over):
    return {"faces": [{**FACE, **over}]}


def line(*points, view="front"):
    return {"faces": [{"view": view, "line": list(points)}]}


def hole(**over):
    return {"holes": [{**HOLE, **over}]}


RANGES = {
    "no faces": ({"faces": []}, "faces"),
    "four faces": ({"faces": [FACE] * 4}, "faces"),
    "faces missing": ({"faces": ...}, "faces"),
    "faces not a list": ({"faces": FACE}, "faces"),
    "face not an object": ({"faces": [5]}, "faces[0]"),
    "face key": (face(extra=1), "faces[0]"),
    "point high": (face(point=[1001, 0, 0]), "faces[0].point"),
    "point low": (face(point=[0, -1000.1, 0]), "faces[0].point"),
    "point huge int": (face(point=[0, 0, 10 ** 400]), "faces[0].point"),
    "point short": (face(point=[0, 0]), "faces[0].point"),
    "point bool": (face(point=[True, 0, 0]), "faces[0].point"),
    "point text": (face(point=["1", 0, 0]), "faces[0].point"),
    "point nan": (face(point=[float("nan"), 0, 0]), "faces[0].point"),
    "normal zero": (face(normal=[0, 0, 0]), "faces[0].normal"),
    "normal tiny": (face(normal=[1e-30, 0, 0]), "faces[0].normal"),
    "normal high": (face(normal=[1001, 0, 0]), "faces[0].normal"),
    "line short": (line([100, 100], [100, 109]), "faces[0].line"),
    "line high": (line([100, 100], [1501, 100]), "faces[0].line"),
    "line low": (line([-1, 100], [200, 100]), "faces[0].line"),
    "line one point": (line([100, 100]), "faces[0].line"),
    "line bool": (line([True, 100], [200, 100]), "faces[0].line"),
    "pick missing": ({"pick": ...}, "pick"),
    "pick key": ({"pick": {"point": [0, 0, 0], "extra": 1}}, "pick"),
    "pick far": ({"pick": {"point": [0, 0, 1001]}}, "pick.point"),
    "pick pixel": ({"pick": {"view": "front", "at": [0, 1501]}}, "pick.at"),
    "moves missing": ({"moves": ...}, "moves"),
    "moves number": ({"moves": 1}, "moves"),
    "fixed gap high": ({"gap_mm": 0.51}, "gap_mm"),
    "fixed gap negative": ({"gap_mm": -0.1}, "gap_mm"),
    "moving gap low": ({"moves": True, "range": [0, 9], "pivot": PIVOT, "gap_mm": 0.09}, "gap_mm"),
    "moving gap high": ({"moves": True, "range": [0, 9], "pivot": PIVOT, "gap_mm": 2.01}, "gap_mm"),
    "gap bool": ({"gap_mm": True}, "gap_mm"),
    "gap text": ({"gap_mm": "0.4"}, "gap_mm"),
    "range missing": ({"moves": True, "pivot": PIVOT}, "range"),
    "range low": ({"range": [-361, 0]}, "range"),
    "range high": ({"range": [0, 361]}, "range"),
    "range without 0": ({"range": [5, 90]}, "range"),
    "range below 0": ({"range": [-90, -5]}, "range"),
    "range backwards": ({"range": [9, -9]}, "range"),
    "moving range no travel": ({"moves": True, "range": [0, 0], "pivot": PIVOT}, "range"),
    "range one": ({"range": [0]}, "range"),
    "range nan": ({"range": [float("nan"), 9]}, "range"),
    "no pivot, no hole": ({"moves": True, "range": [0, 9]}, "pivot"),
    "pivot key": ({"pivot": {**PIVOT, "extra": 1}}, "pivot"),
    "pivot far": ({"pivot": {**PIVOT, "point": [1001, 0, 0]}}, "pivot.point"),
    "pivot axis zero": ({"pivot": {**PIVOT, "axis": [0, 0, 0]}}, "pivot.axis"),
    "holes not a list": ({"holes": {}}, "holes"),
    "nine holes": ({"holes": [HOLE] * 9}, "holes"),
    "hole key": (hole(extra=1), "holes[0]"),
    "hole face 2": (hole(face=2), "holes[0].face"),
    "hole face 0": (hole(face=0), "holes[0].face"),
    "hole face bool": (hole(face=True), "holes[0].face"),
    "hole face float": (hole(face=1.0), "holes[0].face"),
    "hole far": (hole(at=[0, 0, 1001]), "holes[0].at"),
    "diameter low": (hole(diameter=[0.9, 3]), "holes[0].diameter"),
    "diameter high": (hole(diameter=[3, 50.1]), "holes[0].diameter"),
    "diameter single": (hole(diameter=3), "holes[0].diameter"),
    "depth negative": (hole(depth=[-1, 3]), "holes[0].depth"),
    "depth high": (hole(depth=[3, 100.1]), "holes[0].depth"),
    "depths both 0": (hole(depth=[0, 0]), "holes[0].depth"),
    "margin low": ({"margin": 0.39}, "margin"),
    "margin high": ({"margin": 10.1}, "margin"),
    "cover low": ({"cover": 0.39}, "cover"),
    "cover high": ({"cover": 10.1}, "cover"),
    "cover text": ({"cover": "1"}, "cover"),
    "unknown key": ({"views": {}}, "the only keys are"),
}


@pytest.mark.parametrize("case", RANGES)
def test_request_refused_by_field(case, capsys, monkeypatch, files, blender):
    over, field = RANGES[case]
    feed(monkeypatch, request_(**over))
    extra = ("--views", views_report()) if case.startswith(("line", "pick pixel")) else ()
    refused(capsys, preview_argv(*extra), field)
    assert blender.calls() == 0


@pytest.mark.parametrize("text", ["", "[]", "{", '{"a": 1}'])
def test_bad_stdin_refused(text, capsys, monkeypatch, files, blender):
    feed(monkeypatch, text)
    refused(capsys, preview_argv(), "--stdin-json")


def test_preview_needs_stdin(capsys, files, blender):
    refused(capsys, preview_argv()[:-1], "--stdin-json")


def test_limits_are_allowed(capsys, monkeypatch, files, blender):
    feed(monkeypatch, request_(faces=[{"point": [1000, -1000, 0], "normal": [0, 0, -1]}] * 3,
                               moves=True, gap_mm=2.0, range=[-360, 360], pivot=PIVOT,
                               holes=[{**HOLE, "face": 3, "diameter": [1, 50],
                                       "depth": [0, 100]}] * 8,
                               margin=0.4, cover=10))
    ok(capsys, *preview_argv())


# ------------------------------------------------------------------ defaults and views

def test_defaults(capsys, monkeypatch, files, blender):
    feed(monkeypatch, request_())
    out = ok(capsys, *preview_argv())
    assert out["metrics"]["seen"] == {
        "faces": [FACE], "pick": {"point": [30, 0, 40]}, "gap_mm": 0, "moves": False,
        "pivot": None, "range": None, "holes": [], "margin": 1.2, "cover": 1.0,
        "views": None, "mesh": None}
    assert set(out["outputs"]) == {*VIEWS, "report"}
    assert out["outputs"]["front"] == f"previews/{DID}/{DID}-cut-preview-front-1.png"
    report = read(out["outputs"]["report"])
    assert set(report) == {"kind", "input", "input_sha256", "plan"}
    assert (report["kind"], report["input"], report["input_sha256"]) == ("cut-preview", MODEL,
                                                                        sha(MODEL))
    assert set(report["plan"]) == {"faces", "pick", "gap_mm", "moves", "pivot", "range", "holes",
                                   "margin", "cover"}


def test_moving_defaults_leave_the_pivot_to_the_first_hole(capsys, monkeypatch, files, blender):
    feed(monkeypatch, request_(moves=True, range=[-9, 9], holes=[HOLE]))
    out = ok(capsys, *preview_argv())
    seen = out["metrics"]["seen"]
    assert seen["gap_mm"] == 0.4 and seen["pivot"] is None
    assert seen["holes"] == [{**HOLE, "at": None}]
    assert read(out["outputs"]["report"])["plan"]["pivot"] == PIVOT


def test_views_go_to_blender(capsys, monkeypatch, files, blender):
    views = views_report()
    feed(monkeypatch, request_(**line([100, 100], [100, 110]),
                               pick={"view": "back", "at": [0, 1500]}))
    out = ok(capsys, *preview_argv("--views", views))
    assert out["metrics"]["seen"]["mesh"] == "0" * 64
    assert set(out["metrics"]["seen"]["views"]) == set(fab.FEATURE_VIEWS)


@pytest.mark.parametrize("over,field", [
    (line([100, 100], [100, 300]), "faces[0].view"),
    ({"pick": {"view": "front", "at": [1, 1]}}, "pick.view"),
])
def test_view_without_views_refused(over, field, capsys, monkeypatch, files, blender):
    feed(monkeypatch, request_(**over))
    refused(capsys, preview_argv(), field)


@pytest.mark.parametrize("over,field", [
    (line([100, 100], [100, 300], view="closeup-9"), "faces[0].view"),
    ({"pick": {"view": "side", "at": [1, 1]}}, "pick.view"),
    ({"pick": {"view": 3, "at": [1, 1]}}, "pick.view"),
])
def test_view_the_report_lacks_refused(over, field, capsys, monkeypatch, files, blender):
    views = views_report()
    feed(monkeypatch, request_(**over))
    refused(capsys, preview_argv("--views", views), field)


@pytest.mark.parametrize("patch,field", [
    ({"faces": [{"point": [1500, 0, 0], "normal": [1, 0, 0]}]}, "faces[0].point"),
    ({"pick": {"point": [0, float("nan"), 0]}}, "pick.point"),
    ({"moves": True, "gap_mm": 0.4, "range": [0, 9], "pivot": None}, "pivot"),
])
def test_resolved_plan_out_of_range_leaves_no_files(patch, field, capsys, monkeypatch, files,
                                                    blender):
    blender(patch=patch)
    feed(monkeypatch, request_())
    refused(capsys, preview_argv(), field)
    assert blender.calls() == 1


# ------------------------------------------------------------------ cut

def test_cut_writes_pieces_pictures_and_report(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch, moves=True, range=[-9, 9], holes=[HOLE])
    out = ok(capsys, *cut_argv(plan))
    assert set(out["outputs"]) == {*VIEWS, "part", "body", "report"}
    assert out["outputs"]["part"] == f"blender-projects/{DID}/{DID}-cut-part-1.blend"
    assert out["metrics"]["check"]["verdict"] == "pass"
    seen = out["metrics"]["seen"]
    assert seen == {"plan": read(plan)["plan"], "plan_sha256": sha(plan)}
    report = read(out["outputs"]["report"])
    assert set(report) == {"kind", "input", "input_sha256", "plan", "plan_sha256", "pieces",
                           "check"}
    assert report["plan_sha256"] == sha(plan)
    assert report["kind"] == "cut" and report["input_sha256"] == sha(MODEL)
    assert report["pieces"] == [{"path": out["outputs"][n], "sha256": sha(out["outputs"][n])}
                                for n in ("part", "body")]
    assert report["check"] == out["metrics"]["check"]


def test_a_failed_check_keeps_its_files(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    blender(verdict="fail")
    out = ok(capsys, *cut_argv(plan))
    assert out["metrics"]["check"]["verdict"] == "fail"
    assert all((ws() / path).read_bytes() for path in out["outputs"].values())


@pytest.mark.parametrize("op", ["cut-preview", "cut", "cut-check"])
@pytest.mark.parametrize("failure", ["refused", "crashed"])
def test_a_failed_run_leaves_no_file(op, failure, capsys, monkeypatch, files, blender,
                                     fake_blender):
    plan = preview(capsys, monkeypatch)
    if failure == "refused":
        blender(reason="pass the part first, then the body: piece 1 is the body")
    else:
        fake_blender("""\
            for path in payload["outputs"].values():
                open(path, "wb").write(b"half")
            sys.exit(3)
        """)
    feed(monkeypatch, request_())
    argv = {"cut-preview": preview_argv(), "cut": cut_argv(plan),
            "cut-check": check_argv("--plan", plan)}[op]
    before = every_file()
    code, _, err = run(capsys, *argv)
    assert every_file() == before
    if failure == "refused":
        assert code == 2
        assert json.loads(err)["error"] == "pass the part first, then the body: piece 1 is the body"
    else:
        assert code == 1


@pytest.mark.parametrize("op", ["cut-preview", "cut", "cut-check"])
def test_cut_ops_get_the_long_timeout(op, capsys, monkeypatch, files, blender):
    assert fab.CUT_TIMEOUT_S == 1800
    plan = preview(capsys, monkeypatch)
    seen = []
    real = fab_blender.run

    def spy(payload, timeout=None):
        seen.append((timeout, set(payload["params"])))
        return real(payload, timeout)

    monkeypatch.setattr(fab_blender, "run", spy)
    feed(monkeypatch, request_())
    ok(capsys, *{"cut-preview": preview_argv(), "cut": cut_argv(plan),
                 "cut-check": check_argv("--plan", plan)}[op])
    assert seen == [(1800, {"payload"})]  # the request never sits on a command line


# ------------------------------------------------------------------ stored plans

def rewrite(report: str, change) -> None:
    data = read(report)
    change(data)
    (ws() / report).write_text(json.dumps(data))


def plan_set(key, value):
    return lambda data: data["plan"].__setitem__(key, value)


EDITS = {
    "gap": (plan_set("gap_mm", 3), "gap_mm"),
    "no gap key is fine but a text one is not": (plan_set("gap_mm", "0"), "gap_mm"),
    "range": (plan_set("range", [1, 2]), "range"),
    "no travel": (lambda d: d["plan"].update(moves=True, gap_mm=0.4, range=[0, 0],
                                             pivot=dict(PIVOT)), "range"),
    "pivot gone": (lambda d: d["plan"].update(moves=True, gap_mm=0.4, range=[0, 9], pivot=None,
                                              holes=[dict(HOLE)]), "pivot"),
    "view face": (plan_set("faces", [{"view": "front", "line": [[0, 0], [0, 99]]}]),
                  "faces[0].view"),
    "view pick": (plan_set("pick", {"view": "front", "at": [1, 1]}), "pick.view"),
    "far point": (plan_set("faces", [{"point": [1e30, 0, 0], "normal": [1, 0, 0]}]),
                  "faces[0].point"),
    "extra key": (plan_set("mesh", "x"), "the plan"),
    "not an object": (lambda d: d.__setitem__("plan", []), "the plan"),
    "no plan": (lambda d: d.pop("plan"), "the plan"),
}


def both(plan, **over):
    return {"cut": cut_argv(plan, **over), "cut-check": check_argv("--plan", plan, **over)}


@pytest.mark.parametrize("op", ["cut", "cut-check"])
@pytest.mark.parametrize("edit", EDITS)
def test_edited_plan_refused(edit, op, capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    change, field = EDITS[edit]
    rewrite(plan, change)
    message = refused(capsys, both(plan)[op], field)
    assert "run cut-preview again" in message
    assert blender.calls() == 1


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_plan_of_another_design_refused(op, capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    ok(capsys, "design", "add", "--id", OTHER, "--title", "Test Wyvern", "--kind", "toy")
    model = f"blender-projects/{OTHER}/model.blend"
    one = f"blender-projects/{OTHER}/one.blend"
    put(model, b"model")
    put(one, b"one")
    argv = {"cut": cut_argv(plan, input=model, did=OTHER),
            "cut-check": check_argv("--plan", plan, input=model, did=OTHER, pieces=(one, TWO))}
    refused(capsys, argv[op], "run cut-preview again")


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_plan_for_another_input_refused(op, capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    other = f"blender-projects/{DID}/copy.blend"
    put(other, b"model")  # the same bytes under another name
    refused(capsys, both(plan, input=other)[op], "run cut-preview again")


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_changed_input_refused(op, capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    put(MODEL, b"changed")
    refused(capsys, both(plan)[op], "the model changed")


@pytest.mark.parametrize("kind", ["another kind", "outside", "not json", "too big"])
def test_unusable_plan_file_refused(kind, capsys, monkeypatch, files, blender, tmp_path):
    plan = preview(capsys, monkeypatch)
    if kind == "another kind":
        rewrite(plan, lambda d: d.__setitem__("kind", "cut"))
    elif kind == "outside":
        (tmp_path / "plan.json").write_text((ws() / plan).read_text())
        plan = str(tmp_path / "plan.json")
    elif kind == "not json":
        (ws() / plan).write_text("{")
    else:
        monkeypatch.setattr(fab, "VIEW_REPORT_MAX", 10)
    refused(capsys, cut_argv(plan), "run cut-preview again")


def test_cut_needs_a_plan_and_takes_no_stdin(capsys, files, blender):
    refused(capsys, ["blender", "cut", "--design", DID, "--input", MODEL], "--plan")
    refused(capsys, [*cut_argv("x"), "--stdin-json"], "unrecognized arguments")


# ------------------------------------------------------------------ cut-check: the pieces

def test_check_without_a_plan(capsys, monkeypatch, files, blender):
    out = ok(capsys, *check_argv())
    assert out["metrics"]["seen"] == {
        "pieces": [str((ws() / ONE).resolve()), str((ws() / TWO).resolve())],
        "plan_sha256": None, "gap_mm": 0, "faces": None, "pivot": None, "range": None,
        "accept": []}
    assert set(out["outputs"]) == {*VIEWS, "report"}
    assert out["metrics"]["outputs_offered"] == sorted(VIEWS)  # no piece is offered without a plan
    report = read(out["outputs"]["report"])
    assert set(report) == {"kind", "input", "input_sha256", "pieces", "joint", "check"}
    assert report["joint"] == {"gap_mm": 0, "moves": False, "pivot": None, "range": None}
    assert report["kind"] == "cut-check" and report["input"] == MODEL
    assert report["pieces"] == [{"path": p, "sha256": sha(p)} for p in (ONE, TWO)]


def test_check_takes_a_swing_on_stdin(capsys, monkeypatch, files, blender):
    feed(monkeypatch, {"pivot": PIVOT, "range": [-9, 9]})
    seen = ok(capsys, *check_argv("--stdin-json"))["metrics"]["seen"]
    assert (seen["gap_mm"], seen["pivot"], seen["range"]) == (0.4, PIVOT, [-9, 9])
    feed(monkeypatch, {"gap_mm": 0.5})
    assert ok(capsys, *check_argv("--stdin-json"))["metrics"]["seen"]["gap_mm"] == 0.5


@pytest.mark.parametrize("data,field", [
    ({"gap_mm": 0.6}, "gap_mm"),
    ({"pivot": PIVOT}, "range"),
    ({"range": [-9, 9]}, "pivot"),
    ({"pivot": PIVOT, "range": [1, 9]}, "range"),
    ({"pivot": PIVOT, "range": [0, 0]}, "range"),
    ({"pivot": {"point": [0, 0, 0], "axis": [0, 0, 0]}, "range": [0, 9]}, "pivot.axis"),
    ({"faces": []}, "the only keys are"),
])
def test_check_request_refused(data, field, capsys, monkeypatch, files, blender):
    feed(monkeypatch, data)
    refused(capsys, check_argv("--stdin-json"), field)


def test_check_with_a_plan(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch, moves=True, range=[-9, 9], pivot=PIVOT)
    seen = ok(capsys, *check_argv("--plan", plan))["metrics"]["seen"]
    stored = read(plan)["plan"]
    assert seen["plan_sha256"] == sha(plan)
    assert {k: seen[k] for k in ("gap_mm", "faces", "pivot", "range")} == {
        k: stored[k] for k in ("gap_mm", "faces", "pivot", "range")}


def test_check_of_a_fixed_plan_has_no_swing(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch, range=[-9, 9], pivot=PIVOT)
    seen = ok(capsys, *check_argv("--plan", plan))["metrics"]["seen"]
    assert seen["pivot"] is None and seen["range"] is None


@pytest.mark.parametrize("key", ["gap_mm", "pivot", "range", "faces"])
def test_check_with_a_plan_takes_only_accept(key, capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    feed(monkeypatch, {key: None})
    refused(capsys, check_argv("--plan", plan, "--stdin-json"), "the only keys are accept")


def test_unused_piece_files_are_removed(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    three = f"blender-projects/{DID}/three.blend"
    put(three, b"three")
    blender(cleared=[3])
    out = ok(capsys, *check_argv("--plan", plan, pieces=(ONE, TWO, three)))
    assert out["metrics"]["outputs_offered"] == sorted([*VIEWS, "piece-1", "piece-3"])
    assert set(out["outputs"]) == {*VIEWS, "piece-3", "report"}
    assert sorted(p.name for p in (ws() / "blender-projects" / DID).glob("*cut-check*")) == [
        f"{DID}-cut-check-piece-3-1.blend"]


def outside(tmp_path):
    path = tmp_path / "outside.stl"
    path.write_bytes(b"x")
    return str(path)


def link_out(tmp_path):
    (ws() / "link.stl").symlink_to(outside(tmp_path))
    return "link.stl"


def hard_link(_tmp_path):
    os.link(ws() / ONE, ws() / "same.stl")
    return "same.stl"


PIECES = {
    "one piece": (lambda t: [ONE], "2 to 8"),
    "nine pieces": (lambda t: [TWO] * 9, "2 to 8"),
    "twice": (lambda t: [TWO, TWO], "twice"),
    "twice by another path": (lambda t: [ONE, f"./{ONE}"], "twice"),
    "twice by a hard link": (lambda t: [ONE, hard_link(t)], "twice"),
    "blend elsewhere": (lambda t: [TWO, str(put("other.blend").name)], "must sit under"),
    "outside": (lambda t: [TWO, outside(t)], "outside the workspace"),
    "traversal": (lambda t: [TWO, "../outside.stl"], "outside the workspace"),
    "symlink": (lambda t: [TWO, link_out(t)], "outside the workspace"),
    "null byte": (lambda t: [TWO, "a\x00.stl"], "--piece is not a valid path"),
    "empty": (lambda t: [TWO, ""], "--piece is required"),
    "missing": (lambda t: [TWO, "gone.stl"], "--piece is not an existing file"),
    "extension": (lambda t: [TWO, str(put("x.obj").name)], "takes .blend, .stl"),
}


@pytest.mark.parametrize("case", PIECES)
def test_pieces_refused(case, capsys, files, blender, tmp_path):
    make, text = PIECES[case]
    refused(capsys, check_argv(pieces=make(tmp_path)), text)
    assert blender.calls() == 0


def test_eight_pieces_are_allowed(capsys, files, blender):
    pieces = [put(f"p{n}.stl").name for n in range(8)]
    ok(capsys, *check_argv(pieces=pieces))


def test_check_input_must_be_a_blend(capsys, files, blender):
    refused(capsys, check_argv(input=TWO), "takes .blend input")


# ------------------------------------------------------------------ cut-check: accept

def checked(capsys, blender, **over) -> str:
    blender(verdict="fail", spots=[SPOT, {**SPOT, "id": 2, "kind": "missing"}], **over)
    return ok(capsys, *check_argv())["outputs"]["report"]


def accept(capsys, monkeypatch, previous, numbers, **over):
    feed(monkeypatch, {"accept": numbers})
    return ok(capsys, *check_argv("--previous", previous, "--stdin-json", **over))


def test_accept_takes_the_spots_of_the_earlier_report(capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    seen = accept(capsys, monkeypatch, previous, [2])["metrics"]["seen"]
    assert seen["accept"] == [{"kind": "missing", "at": [1, 2, 3], "worst_mm": 0.5}]


def test_accept_takes_the_spots_of_a_cut(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    blender(verdict="fail", spots=[SPOT])
    out = ok(capsys, *cut_argv(plan))
    pieces = (out["outputs"]["part"], out["outputs"]["body"])
    feed(monkeypatch, {"accept": [1]})
    seen = ok(capsys, *check_argv("--plan", plan, "--previous", out["outputs"]["report"],
                                  "--stdin-json", pieces=pieces))
    assert len(seen["metrics"]["seen"]["accept"]) == 1


@pytest.mark.parametrize("numbers", [[3], [0], [True], [1.0], ["1"], [1, 1], 1, None])
def test_accept_number_refused(numbers, capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    feed(monkeypatch, {"accept": numbers})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "accept")


def test_accept_and_previous_go_together(capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--stdin-json"), "--previous")
    feed(monkeypatch, {})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "accept")
    refused(capsys, check_argv("--previous", previous), "accept")


@pytest.mark.parametrize("changed", [MODEL, ONE, TWO])
def test_accept_after_a_change_refused(changed, capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    put(changed, b"changed")
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "run cut-check again")


def spot_set(key, value):
    return lambda d: d["check"]["surface"]["spots"][0].__setitem__(key, value)


@pytest.mark.parametrize("change", [
    spot_set("kind", "solid"), spot_set("at", [1e30, 0, 0]), spot_set("worst_mm", 1e9),
    spot_set("worst_mm", "1"), lambda d: d.__setitem__("kind", "cut-preview"),
    lambda d: d.__setitem__("check", None), lambda d: d["check"].__setitem__("surface", []),
    lambda d: d["check"]["surface"].__setitem__("spots", [5]),
    lambda d: d.__setitem__("pieces", d["pieces"][:1]),
    lambda d: d.__setitem__("pieces", None),
    lambda d: d.__setitem__("input", ONE),
])
def test_edited_previous_report_refused(change, capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    rewrite(previous, change)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "run cut-check again")


# ------------------------------------------------------------------ cut-check: the joint

def joint_of(seen):
    return {k: seen[k] for k in ("gap_mm", "pivot", "range")}


def test_a_swing_stays_tested_when_a_spot_is_accepted(capsys, monkeypatch, files, blender):
    blender(verdict="fail", spots=[SPOT])
    feed(monkeypatch, {"gap_mm": 0.6, "pivot": PIVOT, "range": [-9, 9]})
    first = ok(capsys, *check_argv("--stdin-json"))["outputs"]["report"]
    used = {"gap_mm": 0.6, "pivot": PIVOT, "range": [-9, 9]}
    assert read(first)["joint"] == {**used, "moves": True}
    out = accept(capsys, monkeypatch, first, [1])
    assert joint_of(out["metrics"]["seen"]) == used
    second = out["outputs"]["report"]  # and it carries on to the next run
    assert read(second)["joint"] == {**used, "moves": True}
    assert joint_of(accept(capsys, monkeypatch, second, [1])["metrics"]["seen"]) == used


@pytest.mark.parametrize("key", ["gap_mm", "pivot", "range", "faces"])
def test_previous_without_a_plan_takes_only_accept(key, capsys, monkeypatch, files, blender):
    previous = checked(capsys, blender)
    feed(monkeypatch, {"accept": [1], key: None})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "the only keys are accept")


def planned_report(capsys, monkeypatch, blender, op) -> tuple[str, str, tuple]:
    """(plan, a failed report made with it by `op`, its pieces)"""
    plan = preview(capsys, monkeypatch, moves=True, range=[-9, 9], pivot=PIVOT)
    blender(verdict="fail", spots=[SPOT])
    if op == "cut":
        out = ok(capsys, *cut_argv(plan))
        return plan, out["outputs"]["report"], (out["outputs"]["part"], out["outputs"]["body"])
    return plan, ok(capsys, *check_argv("--plan", plan))["outputs"]["report"], (ONE, TWO)


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_a_report_made_with_a_plan_needs_it_again(op, capsys, monkeypatch, files, blender):
    plan, previous, pieces = planned_report(capsys, monkeypatch, blender, op)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--previous", previous, "--stdin-json", pieces=pieces), "--plan")
    feed(monkeypatch, {"accept": [1]})
    out = ok(capsys, *check_argv("--plan", plan, "--previous", previous, "--stdin-json",
                                 pieces=pieces))
    stored = read(plan)["plan"]
    assert joint_of(out["metrics"]["seen"]) == joint_of(stored)
    assert read(out["outputs"]["report"])["joint"] == {**joint_of(stored), "moves": True}


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_accept_with_another_plan_refused(op, capsys, monkeypatch, files, blender):
    _, previous, pieces = planned_report(capsys, monkeypatch, blender, op)
    other = preview(capsys, monkeypatch, moves=False)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--plan", other, "--previous", previous, "--stdin-json",
                               pieces=pieces), "was not made with this --plan")


@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_accept_from_a_report_without_the_plan_hash_refused(op, capsys, monkeypatch, files,
                                                            blender):
    plan, previous, pieces = planned_report(capsys, monkeypatch, blender, op)
    rewrite(previous, lambda d: d.pop("plan_sha256"))
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--plan", plan, "--previous", previous, "--stdin-json",
                               pieces=pieces), "was not made with this --plan")


def test_accept_with_a_plan_from_a_check_without_one_refused(capsys, monkeypatch, files, blender):
    plan = preview(capsys, monkeypatch)
    previous = checked(capsys, blender)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--plan", plan, "--previous", previous, "--stdin-json"),
            "was not made with this --plan")


def joint_set(**over):
    return lambda d: d["joint"].update(over)


@pytest.mark.parametrize("change", [
    lambda d: d.pop("joint"), lambda d: d.__setitem__("joint", None),
    lambda d: d["joint"].pop("range"), joint_set(extra=1), joint_set(moves=1),
    joint_set(gap_mm=None), joint_set(gap_mm=3), joint_set(pivot=None), joint_set(range=None),
    joint_set(range=[1, 9]), joint_set(moves=False), joint_set(range=[0, 0]),
    joint_set(pivot={"point": [0, 0, 0], "axis": [0, 0, 0]}),
])
def test_a_report_without_a_usable_joint_refused(change, capsys, monkeypatch, files, blender):
    blender(verdict="fail", spots=[SPOT])
    feed(monkeypatch, {"pivot": PIVOT, "range": [-9, 9]})
    previous = ok(capsys, *check_argv("--stdin-json"))["outputs"]["report"]
    rewrite(previous, change)
    feed(monkeypatch, {"accept": [1]})
    refused(capsys, check_argv("--previous", previous, "--stdin-json"), "run cut-check again")


# ------------------------------------------------------------------ the real Blender

def test_end_to_end(capsys, monkeypatch, design):
    try:
        fab_blender.find_blender()
    except FabDbError:
        pytest.skip("Blender is not installed")
    tris = box_tris(0, -5, 0, 40, 5, 10)
    verts = list(dict.fromkeys(p for tri in tris for p in tri))
    fab_mesh.write_stl(ws() / "box.stl",
                       Mesh(verts, [tuple(verts.index(p) for p in tri) for tri in tris]))
    model = ok(capsys, "blender", "repair", "--design", DID, "--input", "box.stl")["outputs"]["blend"]
    feed(monkeypatch, {"faces": [{"point": [30, 0, 5], "normal": [1, 0, 0]}],
                       "pick": {"point": [40, 0, 5]}, "moves": False})
    plan = ok(capsys, *preview_argv(input=model))["outputs"]["report"]
    cut = ok(capsys, *cut_argv(plan, input=model))
    assert cut["metrics"]["check"]["verdict"] == "pass"
    pieces = (cut["outputs"]["part"], cut["outputs"]["body"])
    check = ok(capsys, *check_argv("--plan", plan, input=model, pieces=pieces))
    assert check["metrics"]["check"]["verdict"] == "pass"
    assert check["metrics"]["cleared"] == []
    assert set(check["outputs"]) == {*VIEWS, "report"}
    assert not list((ws() / "blender-projects" / DID).glob("*piece*"))
    assert all((ws() / path).stat().st_size for out in (cut, check) for path in out["outputs"].values())


# ------------------------------------------------------------------ the pictures' private folder

@pytest.mark.parametrize("end", ["timeout", "exit"])
@pytest.mark.parametrize("op", ["cut", "cut-check"])
def test_a_killed_or_failed_run_leaves_no_folder(op, end, tmp_path, monkeypatch):
    """Blender cannot clean up when it is killed, so the folder is made and removed outside it."""
    seen = []

    def run(command, **kwargs):
        folder = Path(json.loads(command[-1])["scratch"])
        assert folder.parent == tmp_path and folder.name.startswith("fab-masks-")
        assert folder.stat().st_mode & 0o777 == 0o700
        (folder / "front.png").write_bytes(b"mask")
        seen.append(folder)
        if end == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 1, "", "stopped")

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(fab_blender, "find_blender", lambda: Path("blender"))
    monkeypatch.setattr(fab_blender, "blender_version", lambda exe: (5, 0, 0))
    monkeypatch.setattr(fab_blender.subprocess, "run", run)
    with pytest.raises(FabDbError):
        fab_blender.run({"op": op, "input": "model.blend", "outputs": {}, "params": {}})
    assert len(seen) == 1 and not list(tmp_path.glob("fab-masks-*"))

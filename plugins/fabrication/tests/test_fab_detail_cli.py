"""The detail-find and detail-fix commands, and base --solid. The fake Blender stands in for the
ops: it writes each output it is offered and records the params it was given. One test runs the
real one.
"""
import json
import struct

import pytest

import fab_blender
import fab_mesh
from test_fab_blender import DID, design, fake_blender, ok, put, run, ws  # noqa: F401
from test_fab_cut_cli import OTHER, _backup, every_file, feed, read, refused, sha  # noqa: F401
from test_fab_cut_ops import box_tris
from fab_mesh import Mesh

MODEL = f"blender-projects/{DID}/model.blend"
OTHER_MODEL = f"blender-projects/{DID}/other.blend"
SOLID = f"exports/{DID}/shape.stl"
PICTURES = ("front", "back", "left", "right", "top")
CLOSEUPS = tuple(f"closeup-{n}" for n in range(1, 7))
SECRET = "zzz-not-to-echo"
ROW = {"id": 1, "kind": "tip", "at": [1.0, 2.0, 3.0], "size_mm": [1.0, 1.0, 1.0],
       "thinnest_mm": 0.3, "stands_mm": 2.0, "count": 1, "holds_mm3": 0.0}
ROWS = [ROW, {**ROW, "id": 2, "kind": "slender"}]
DEFAULTS = {"tip": 1.2, "relief": 0.5, "face_tip": 0.8, "face_relief": 1.2, "thick": 3.0}
CHECK = {"verdict": "pass", "failures": []}
FIND_KEYS = {"kind", "input", "input_sha256", "sizes", "rotate", "mesh", "piece", "spots", "broad",
             "skipped", "closeups"}
FIX_KEYS = {"kind", "input", "input_sha256", "plan_sha256", "fixes", "keep", "check", "fixed",
            "weak", "not_checked", "output", "output_sha256"}

FAKE = """\
log = {log!r}
params = payload["params"]
seen = json.load(open(params["payload"])) if "payload" in params else params
open(log, "a").write(json.dumps({{"params": seen, "offered": sorted(payload["outputs"])}}) + "\\n")
op = payload["op"]
for name, path in payload["outputs"].items():
    if name.startswith("closeup-") and int(name[8:]) > 2:
        continue
    if name == "solid" and op == "detail-fix" and not {solid!r}:
        continue
    open(path, "wb").write(b"written")
if op == "detail-find":
    metrics = {{"spots": {rows!r}, "broad": 0, "grid_mm": 0.12, "skipped": {skipped!r},
               "mesh": "a" * 64, "piece": False, "closeups": {{"1": 1, "2": 2}}, "faces": 4}}
else:
    metrics = {{"check": {check!r}, "fixed": [{{"id": 1, "changed": True}}], "weak": [],
               "solid": {solid!r}, "closeups": {{"1": 1, "2": 2}}, "specks": 0, "faces": 4}}
if {reason!r} is not None:
    emit({{"ok": False, "op": op, "reason": {reason!r}, "metrics": {{}}}})
else:
    emit({{"ok": True, "op": op, "metrics": metrics}})
"""


@pytest.fixture
def blender(fake_blender, tmp_path):
    """Install the fake; calls() gives what each run of it was told."""
    log = tmp_path / "runs.log"

    def install(*, solid=False, check=CHECK, skipped=(), reason=None, rows=ROWS):
        fake_blender(FAKE.format(log=str(log), solid=solid, check=check, skipped=list(skipped),
                                 reason=reason, rows=rows))

    install.calls = lambda: ([json.loads(x) for x in log.read_text().splitlines()]
                             if log.exists() else [])
    install()
    return install


@pytest.fixture
def files(design):
    put(MODEL, b"model")
    put(OTHER_MODEL, b"other")
    put(SOLID, b"solid")


def find_argv(*extra, input=MODEL, did=DID):
    return ["blender", "detail-find", "--design", did, "--input", input, *extra]


def fix_argv(plan, input=MODEL):
    return ["blender", "detail-fix", "--design", DID, "--input", input, "--plan", plan,
            "--stdin-json"]


def find(capsys, *extra, input=MODEL) -> str:
    return ok(capsys, *find_argv(*extra, input=input))["outputs"]["report"]


def ask(monkeypatch, *fixes, **over):
    feed(monkeypatch, {"fixes": list(fixes) or [{"spot": 1, "fix": "flatten"}], **over})


def test_find_report_and_names(capsys, blender, files):
    got = ok(capsys, *find_argv("--rotate", "0,180,0", "--tip-mm", "1", "--thick-mm", "4"))
    report = read(got["outputs"]["report"])
    assert got["outputs"]["report"] == f"validation-reports/{DID}/{DID}-detail-find-1.json"
    assert set(report) == FIND_KEYS
    assert report["kind"] == "detail-find" and report["input_sha256"] == sha(MODEL)
    assert report["sizes"] == {**DEFAULTS, "tip": 1.0, "thick": 4.0}
    assert report["rotate"] == [0, 180, 0] and report["spots"] == ROWS
    sent = blender.calls()[0]["params"]
    assert sent == {"sizes": report["sizes"], "rotate": report["rotate"]}


def test_unused_closeups_are_removed(capsys, blender, files):
    got = ok(capsys, *find_argv())
    assert set(got["outputs"]) == {*PICTURES, "closeup-1", "closeup-2", "report"}
    assert not list(ws().rglob("*closeup-3*"))
    assert all(f"previews/{DID}/{DID}-detail-find-" in got["outputs"][n] for n in PICTURES)


@pytest.mark.parametrize("option, value", [
    ("--tip-mm", "0.39"), ("--tip-mm", "2.01"), ("--relief-mm", "0.19"), ("--relief-mm", "2.01"),
    ("--face-tip-mm", "0.39"), ("--face-tip-mm", "1.21"), ("--face-relief-mm", "0.49"),
    ("--face-relief-mm", "3.01"), ("--thick-mm", "0.99"), ("--thick-mm", "5.01"),
    ("--rotate", "361,0,0"), ("--rotate", "0,-361,0"), ("--rotate", "0,0"), ("--tip-mm", "nan")])
def test_numbers_out_of_range(capsys, blender, files, option, value):
    refused(capsys, find_argv(f"{option}={value}"), option)
    assert blender.calls() == []


def test_face_defaults_stay_within_the_chosen_sizes(capsys, blender, files):
    sizes = read(find(capsys, "--tip-mm", "0.5", "--relief-mm", "1.5"))["sizes"]
    assert sizes["face_tip"] == 0.5 and sizes["face_relief"] == 1.5


def test_fix_report_and_names(capsys, monkeypatch, blender, files):
    plan = find(capsys)
    ask(monkeypatch, {"spot": 1, "fix": "flatten"}, keep=[{"at": [1, 2, 3], "radius": 3}])
    got = ok(capsys, *fix_argv(plan))
    out = got["outputs"]
    assert out["blend"] == f"blender-projects/{DID}/{DID}-detail-fix-1.blend"
    assert "solid" not in out and "solid" not in blender.calls()[1]["offered"]
    report = read(out["report"])
    assert set(report) == FIX_KEYS
    assert report["plan_sha256"] == sha(plan) and report["input_sha256"] == sha(MODEL)
    assert report["output"] == out["blend"] and report["output_sha256"] == sha(out["blend"])
    assert report["keep"] == [{"at": [1, 2, 3], "radius": 3}]
    assert report["not_checked"] == ["load", "other print directions", "detail under 0.2 mm"]
    assert blender.calls()[1]["params"] == {
        "sizes": DEFAULTS, "rotate": [0, 0, 0], "mesh": "a" * 64, "spots": ROWS,
        "choices": report["fixes"], "keep": report["keep"]}


def test_unlisted_spots_stay(capsys, monkeypatch, blender, files):
    plan = find(capsys)
    ask(monkeypatch, {"spot": 2, "fix": "thicken"})
    report = read(ok(capsys, *fix_argv(plan))["outputs"]["report"])
    assert report["fixes"] == [{"spot": 1, "fix": "leave", "face": False},
                               {"spot": 2, "fix": "thicken", "face": False}]


def test_solid_shape_and_skipped_kinds(capsys, monkeypatch, blender, files):
    blender(solid=True, skipped=["neck"])
    plan = find(capsys)
    ask(monkeypatch, {"spot": 2, "fix": "solid"})
    got = ok(capsys, *fix_argv(plan))
    assert got["outputs"]["solid"] == f"exports/{DID}/{DID}-detail-solid-1.stl"
    assert read(got["outputs"]["report"])["not_checked"][-1] == "neck"


def test_a_solid_that_was_not_written_is_removed(capsys, monkeypatch, blender, files):
    plan = find(capsys)
    ask(monkeypatch, {"spot": 2, "fix": "solid"})
    assert "solid" not in ok(capsys, *fix_argv(plan))["outputs"]
    assert not list(ws().rglob("*detail-solid*"))


def test_an_asked_removal_is_accepted(capsys, monkeypatch, blender, files):
    plan = find(capsys)
    ask(monkeypatch, {"spot": 1, "fix": "remove", "owner_asked": True})
    report = read(ok(capsys, *fix_argv(plan))["outputs"]["report"])
    assert report["fixes"][0]["fix"] == "remove"


def test_failed_check_exits_0_and_says_fail(capsys, monkeypatch, blender, files):
    blender(check={"verdict": "fail", "failures": ["open"]})
    plan = find(capsys)
    ask(monkeypatch)
    got = ok(capsys, *fix_argv(plan))
    assert got["metrics"]["check"]["verdict"] == "fail"
    assert read(got["outputs"]["report"])["check"]["verdict"] == "fail"


@pytest.mark.parametrize("how", ["other file", "changed file", "other kind", "outside the folder",
                                 "broken JSON"])
def test_fix_needs_the_report_of_this_file(capsys, monkeypatch, blender, files, how):
    plan, source = find(capsys), MODEL
    if how == "other file":
        source = OTHER_MODEL
    elif how == "changed file":
        put(MODEL, b"model, changed")
    elif how == "other kind":
        put(plan, json.dumps({**read(plan), "kind": "cut-preview"}).encode())
    elif how == "outside the folder":
        moved = f"validation-reports/{OTHER}/find.json"
        put(moved, (ws() / plan).read_bytes())
        plan = moved
    else:
        put(plan, b"{")
    ask(monkeypatch)
    refused(capsys, fix_argv(plan, input=source), "run detail-find again")
    assert len(blender.calls()) == 1


@pytest.mark.parametrize("change", [
    {"sizes": {**DEFAULTS, "tip": 9}}, {"sizes": {**DEFAULTS, "face_tip": 1.5}},
    {"sizes": {**DEFAULTS, "extra": 1}}, {"rotate": [0, 0, 999]}, {"mesh": SECRET},
    {"spots": [{**ROW, "extra": 1}]}, {"spots": [{**ROW, "kind": SECRET}]},
    {"spots": [{**ROW, "at": [1001, 0, 0]}]}, {"spots": [ROW, ROW]},
    {"spots": [{**ROW, "stands_mm": "2"}]}, {"skipped": [SECRET]}, {"piece": 1}])
def test_stored_sizes_are_checked_again(capsys, monkeypatch, blender, files, change):
    plan = find(capsys)
    put(plan, json.dumps({**read(plan), **change}).encode())
    ask(monkeypatch)
    message = refused(capsys, fix_argv(plan), "run detail-find again")
    assert SECRET not in message and len(blender.calls()) == 1


def fixes(*items):
    return {"fixes": list(items)}


ONE_FIX = {"spot": 1, "fix": "flatten"}
BALL = {"at": [0, 0, 0], "radius": 3}
BAD = {
    "unknown key": {"fixes": [ONE_FIX], SECRET: 1},
    "unknown fix key": fixes({**ONE_FIX, SECRET: 1}),
    "spot not listed": fixes({"spot": 777, "fix": "flatten"}),
    "spot as text": fixes({"spot": "1", "fix": "flatten"}),
    "spot bool": fixes({"spot": True, "fix": "flatten"}),
    "spot twice": fixes(ONE_FIX, ONE_FIX),
    "unknown fix": fixes({"spot": 1, "fix": SECRET}),
    "fix not text": fixes({"spot": 1, "fix": ["flatten"]}),
    "face as text": fixes({**ONE_FIX, "face": SECRET}),
    "radius 0": {**fixes(ONE_FIX), "keep": [{**BALL, "radius": 0}]},
    "radius high": {**fixes(ONE_FIX), "keep": [{**BALL, "radius": 51}]},
    "radius nan": {**fixes(ONE_FIX), "keep": [{**BALL, "radius": float("nan")}]},
    "place far": {**fixes(ONE_FIX), "keep": [{**BALL, "at": [0, 1001, 0]}]},
    "ball key": {**fixes(ONE_FIX), "keep": [{**BALL, "extra": 1}]},
    "21 balls": {**fixes(ONE_FIX), "keep": [BALL] * 21},
    "keep not a list": {**fixes(ONE_FIX), "keep": BALL},
    "empty fixes": fixes(),
    "fixes missing": {"keep": []},
    "remove unasked": fixes({"spot": 1, "fix": "remove"}),
    "remove not true": fixes({"spot": 1, "fix": "remove", "owner_asked": 1}),
    "fill on a face": fixes({"spot": 1, "fix": "fill", "face": True}),
}


@pytest.mark.parametrize("name", BAD)
def test_fix_request_is_checked(capsys, monkeypatch, blender, files, name):
    plan = find(capsys)
    feed(monkeypatch, BAD[name])
    message = refused(capsys, fix_argv(plan), "")
    for value in (SECRET, "777", "1001"):
        assert value not in message
    assert len(blender.calls()) == 1


def test_fix_needs_stdin_and_plan(capsys, blender, files):
    plan = find(capsys)
    refused(capsys, fix_argv(plan)[:-1], "--stdin-json")
    refused(capsys, ["blender", "detail-fix", "--design", DID, "--input", MODEL, "--stdin-json"],
            "--plan")


@pytest.mark.parametrize("op", ["detail-find", "detail-fix"])
def test_failed_run_leaves_no_file(capsys, monkeypatch, blender, files, op):
    plan = find(capsys)
    blender(reason="the details changed; run detail-find again", solid=True)
    ask(monkeypatch, {"spot": 2, "fix": "solid"})
    refused(capsys, find_argv() if op == "detail-find" else fix_argv(plan), "details changed")


def test_base_solid_is_moved_and_named(capsys, blender, files):
    got = ok(capsys, "blender", "base", "--design", DID, "--input", MODEL, "--solid", SOLID)
    assert got["outputs"]["solid"] == f"exports/{DID}/{DID}-base-solid-1.stl"
    assert blender.calls()[0]["params"]["solid"] == str(ws().resolve() / SOLID)
    plain = ok(capsys, "blender", "base", "--design", DID, "--input", MODEL)
    assert set(plain["outputs"]) == {"blend"}


def test_base_solid_path_is_checked(capsys, blender, files):
    put(f"exports/{OTHER}/shape.stl", b"x")
    put(f"generated-meshes/{DID}/shape.stl", b"x")
    put(f"exports/{DID}/shape.3mf", b"x")
    for bad in (f"exports/{OTHER}/shape.stl", f"generated-meshes/{DID}/shape.stl",
                f"exports/{DID}/shape.3mf", f"exports/{DID}/none.stl",
                f"exports/{DID}/../{OTHER}/shape.stl", "/etc/hosts"):
        refused(capsys, ["blender", "base", "--design", DID, "--input", MODEL, "--solid", bad], "")
    assert blender.calls() == []


def test_a_failed_base_with_a_solid_leaves_no_file(capsys, blender, files):
    blender(reason="no")
    refused(capsys, ["blender", "base", "--design", DID, "--input", MODEL, "--solid", SOLID], "no")


# ------------------------------------------------------------------ end to end

def no_blender() -> bool:
    try:
        fab_blender.find_blender()
    except fab_blender.FabDbError:
        return True
    return False


@pytest.mark.skipif(no_blender(), reason="Blender is not installed")
def test_find_then_fix_end_to_end(capsys, monkeypatch, design):
    """A block with a thin spike 3 mm tall on top: found, trimmed, then moved onto the plate."""
    tris = box_tris(-8, -8, -8, 8, 8, 0)
    # the spike replaces part of the top face, so the mesh stays one closed surface
    top = [t for t in tris if all(p[2] == 0 for p in t)]
    tris = [t for t in tris if t not in top]
    ring = [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)]
    edge = [(-8, -8, 0), (8, -8, 0), (8, 8, 0), (-8, 8, 0)]
    for n in range(4):
        m = (n + 1) % 4
        tris += [(edge[n], edge[m], ring[m]), (edge[n], ring[m], ring[n]),
                 (ring[n], ring[m], (0, 0, 3))]
    verts = sorted({p for t in tris for p in t})
    mesh = Mesh(verts, [tuple(verts.index(p) for p in t) for t in tris])
    source = ws() / f"generated-meshes/{DID}/spike.stl"
    source.parent.mkdir(parents=True, exist_ok=True)
    fab_mesh.write_stl(source, mesh)
    model = ok(capsys, "blender", "repair", "--design", DID,
               "--input", f"generated-meshes/{DID}/spike.stl")["outputs"]["blend"]

    found = ok(capsys, *find_argv(input=model))
    report = read(found["outputs"]["report"])
    assert set(report) == FIND_KEYS and report["spots"]
    (tip,) = [s["id"] for s in report["spots"] if s["kind"] == "tip"]
    feed(monkeypatch, {"fixes": [{"spot": tip, "fix": "flatten"}]})
    got = ok(capsys, *fix_argv(found["outputs"]["report"], input=model))
    fixed = read(got["outputs"]["report"])
    assert set(fixed) == FIX_KEYS and fixed["check"]["verdict"] == "pass"
    assert fixed["fixed"][0]["changed"] is True
    assert (ws() / got["outputs"]["blend"]).stat().st_size > 0

    based = ok(capsys, "blender", "export", "--design", DID, "--input", got["outputs"]["blend"])
    moved = ok(capsys, "blender", "base", "--design", DID, "--input", got["outputs"]["blend"],
               "--solid", based["outputs"]["stl"])
    data = (ws() / moved["outputs"]["solid"]).read_bytes()
    assert struct.unpack_from("<I", data, 80)[0] > 0

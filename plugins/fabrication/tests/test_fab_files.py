"""`files final | show | find | open`: the finished files of a design."""

import hashlib
import io
import json
import os
import sys
import zipfile
from array import array
from datetime import datetime
from pathlib import Path

import pytest

import fab
import fab_db
import fab_slice
from project_fixtures import box, build_project, settings_for

DID = "2026-12-01-dragon-lamp"
OTHER = "2026-12-02-desk-tray"
UNKNOWN = "2026-12-09-no-such-thing"


def run(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(
            stdin if isinstance(stdin, str) else json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = run(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys, monkeypatch, design_id=DID, title="Dragon lamp"):
    ok(capsys, monkeypatch, "design", "add", "--id", design_id, "--title", title, "--kind", "toy")


@pytest.fixture
def ws(capsys, monkeypatch):
    root = fab_db.workspace()
    (root / "exports" / DID).mkdir(parents=True)
    add_design(capsys, monkeypatch)
    return root


def model(ws, name="final.3mf", *, settings=True, faces=True, size=10):
    mesh = box(size, 10, 10)
    if not faces:
        mesh.triangles, mesh.slots = array("i"), array("B")
    path = ws / "exports" / DID / name
    build_project(path, [{"name": "lamp", "parts": [{"mesh": mesh}]}],
                  plates=[{"name": "one", "objects": [1]}],
                  settings=settings_for() if settings else None)
    return path


def rel(name):
    return f"exports/{DID}/{name}"


def flip(path):
    """Damage the compressed bytes of the mesh entry."""
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo("3D/Objects/object_1.model")
    data = bytearray(path.read_bytes())
    start = info.header_offset + 30 + len(info.filename) + 10
    for i in range(start, start + 40):
        data[i] ^= 0xFF
    path.write_bytes(bytes(data))


def photo(capsys, monkeypatch, ws, design_id=DID):
    path = ws / "previews" / f"{design_id}.jpg"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"jpg")
    ok(capsys, monkeypatch, "asset", "add", "--design", design_id, "--kind", "final_photo",
       "--path", str(path))
    return path


def register(capsys, monkeypatch, path, kind="model_3mf", approved=False):
    conn = fab_db.connect()
    try:
        asset_id = fab.add_asset(conn, DID, kind, path, approved=approved)
        conn.commit()
        return asset_id
    finally:
        conn.close()


def assets(kind="model_3mf"):
    conn = fab_db.connect(readonly=True)
    try:
        return {r["path"]: dict(r) for r in conn.execute(
            "SELECT * FROM asset WHERE kind=? ORDER BY id", (kind,))}
    finally:
        conn.close()


def log_count():
    conn = fab_db.connect(readonly=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM change_log").fetchone()[0]
    finally:
        conn.close()


def final(capsys, monkeypatch, *names):
    return ok(capsys, monkeypatch, "files", "final", "--design", DID, "--path",
              *[rel(n) for n in names])


def shown(capsys, monkeypatch, design_id=DID):
    (design,) = ok(capsys, monkeypatch, "files", "show", "--design", design_id)["designs"]
    return design


# --- final ----------------------------------------------------------------------------------

def test_final_marks_the_set_and_unmarks_the_old_one(ws, capsys, monkeypatch):
    for name in ("old.3mf", "base.3mf", "shade.3mf"):
        model(ws, name)
    register(capsys, monkeypatch, ws / rel("old.3mf"), approved=True)
    register(capsys, monkeypatch, ws / rel("base.3mf"))
    before = assets()[rel("base.3mf")]["sha256"]
    changed = model(ws, "base.3mf", size=20).read_bytes()
    final(capsys, monkeypatch, "base.3mf", "shade.3mf")
    got = assets()
    assert {p: r["approved"] for p, r in got.items()} == {
        rel("old.3mf"): 0, rel("base.3mf"): 1, rel("shade.3mf"): 1}
    assert got[rel("base.3mf")]["sha256"] == hashlib.sha256(changed).hexdigest() != before
    ok(capsys, monkeypatch, "undo")
    got = assets()
    assert {p: r["approved"] for p, r in got.items()} == {rel("old.3mf"): 1, rel("base.3mf"): 0}
    assert got[rel("base.3mf")]["sha256"] == before


def test_final_registers_an_unregistered_file(ws, capsys, monkeypatch):
    path = model(ws, "it's final.3mf")
    data = ok(capsys, monkeypatch, "files", "final", "--design", DID, "--stdin-json",
              stdin={"paths": [str(path)]})
    row = assets()[rel("it's final.3mf")]
    assert row["approved"] == 1 and row["sha256"]
    assert data == {"design_id": DID, "final": [{"asset_id": row["id"], "path": row["path"]}]}


@pytest.mark.parametrize("case", ["stl", "no settings", "no triangles", "not a zip", "flipped",
                                  "outside", "symlink", "other kind", "missing", "unknown design",
                                  "quote", "bad stdin", "no path"])
def test_final_refuses(case, ws, capsys, monkeypatch, tmp_path):
    good = model(ws, "good.3mf")
    bad = ws / rel("bad.3mf")
    design, argv, stdin = DID, ["--path", rel("good.3mf"), rel("bad.3mf")], None
    if case == "stl":
        bad = ws / rel("bad.stl")
        bad.write_bytes(b"solid x\nendsolid x\n")
        argv = ["--path", rel("good.3mf"), rel("bad.stl")]
    elif case == "no settings":
        model(ws, "bad.3mf", settings=False)
    elif case == "no triangles":
        model(ws, "bad.3mf", faces=False)
    elif case == "not a zip":
        bad.write_bytes(b"plain text")
    elif case == "flipped":
        flip(model(ws, "bad.3mf"))
    elif case == "outside":
        outside = tmp_path / "bad.3mf"
        outside.write_bytes(good.read_bytes())
        argv = ["--path", str(outside)]
    elif case == "symlink":
        bad.symlink_to(good)
    elif case == "other kind":
        model(ws, "bad.3mf")
        register(capsys, monkeypatch, bad, kind="other")
    elif case == "unknown design":
        design, argv = UNKNOWN, ["--path", rel("good.3mf")]
    elif case == "quote":
        model(ws, "it's.3mf")
        argv = ["--path", rel("it's.3mf")]
    elif case == "bad stdin":
        argv, stdin = ["--stdin-json"], {"paths": "exports/secret-value.3mf"}
    elif case == "no path":
        argv = []
    before = assets(), log_count()
    code, out, err = run(capsys, monkeypatch, "files", "final", "--design", design, *argv,
                         stdin=stdin)
    assert code == 2 and out == "", err
    message = json.loads(err)["error"]
    field = {"unknown design": "--design", "bad stdin": "--stdin-json"}.get(case, "--path")
    assert message.startswith(field), message
    assert "good" not in message and "bad." not in message and "secret" not in message
    assert UNKNOWN not in message
    assert (assets(), log_count()) == before


# --- show -----------------------------------------------------------------------------------

def test_show_missing_values(ws, capsys, monkeypatch):
    design = shown(capsys, monkeypatch)
    assert design["missing"] == ["final model", "photo"] and design["ready"] is False
    path = model(ws)
    asset_id = register(capsys, monkeypatch, path)
    assert shown(capsys, monkeypatch)["candidates"] == [{"asset_id": asset_id, "path": rel("final.3mf")}]
    final(capsys, monkeypatch, "final.3mf")
    assert shown(capsys, monkeypatch)["missing"] == ["photo"]
    picture = photo(capsys, monkeypatch, ws)
    ok(capsys, monkeypatch, "design", "update", DID, "--source-url", "https://example.com/m/1",
       "--license", "CC-BY")
    ok(capsys, monkeypatch, "design", "link", "add", DID, "--url",
       "https://example.com/m/2", "--label", "Base")
    design = shown(capsys, monkeypatch)
    assert design == {
        "design_id": DID, "title": "Dragon lamp", "license": "CC-BY",
        "links": [{"url": "https://example.com/m/1", "label": "Original", "role": "original"},
                  {"url": "https://example.com/m/2", "label": "Base", "role": "part"}],
        "final": [{"asset_id": asset_id, "path": rel("final.3mf")}],
        "candidates": [], "missing": [], "ready": True,
        "sell": {"answer": "not_checked", "checked_on": None, "note": None, "recheck": False}}
    good = path.read_bytes()

    model(ws, settings=False)
    assert shown(capsys, monkeypatch)["missing"] == ["print settings"]
    model(ws, faces=False)
    assert shown(capsys, monkeypatch)["missing"] == ["final model"]
    path.write_bytes(good)
    flip(path)
    assert shown(capsys, monkeypatch)["missing"] == ["final model"]
    path.unlink()
    assert shown(capsys, monkeypatch)["missing"] == ["final model"]
    other = model(ws, "elsewhere.3mf")
    path.symlink_to(other)
    assert shown(capsys, monkeypatch)["missing"] == ["final model"]
    path.unlink()
    path.write_bytes(good)
    picture.unlink()
    assert shown(capsys, monkeypatch)["missing"] == ["photo"]

    assert shown(capsys, monkeypatch, UNKNOWN) == {
        "design_id": UNKNOWN, "title": None, "license": None, "links": [], "final": [],
        "candidates": [], "missing": ["design"], "ready": False, "sell": None}


def test_show_carries_the_sell_answer(ws, capsys, monkeypatch):
    assert shown(capsys, monkeypatch)["sell"] == {
        "answer": "not_checked", "checked_on": None, "note": None, "recheck": False}
    assert shown(capsys, monkeypatch, UNKNOWN)["sell"] is None


def test_show_checks_every_marked_model(ws, capsys, monkeypatch):
    model(ws, "a.3mf")
    model(ws, "b.3mf")
    final(capsys, monkeypatch, "a.3mf", "b.3mf")
    photo(capsys, monkeypatch, ws)
    (ws / rel("b.3mf")).write_bytes(b"broken")
    add_design(capsys, monkeypatch, OTHER, "Desk tray")
    data = ok(capsys, monkeypatch, "files", "show", "--design", DID, OTHER)
    assert [d["design_id"] for d in data["designs"]] == [DID, OTHER]
    assert data["designs"][0]["missing"] == ["final model"]
    assert data["designs"][1]["missing"] == ["final model", "photo"]
    assert (data["schema"], data["schema_version"]) == ("cta.fabrication.files", 1)
    assert datetime.fromisoformat(data["created_at"]).utcoffset().total_seconds() == 0


def test_show_out_refuses_an_existing_file(ws, capsys, monkeypatch, tmp_path):
    out = tmp_path / "result.json"
    old = os.umask(0)
    try:
        data = ok(capsys, monkeypatch, "files", "show", "--design", DID, "--out", str(out))
    finally:
        os.umask(old)
    assert json.loads(out.read_text()) == data
    assert out.stat().st_mode & 0o777 == 0o600
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "target.json")
    before = out.read_text()
    for bad in (str(out), str(link), "relative.json", str(tmp_path / "result.txt"),
                str(tmp_path / "no-folder" / "r.json")):
        code, stdout, err = run(capsys, monkeypatch, "files", "show", "--design", DID, "--out", bad)
        assert code == 2 and stdout == "", bad
        assert "--out" in json.loads(err)["error"] and bad not in err
    assert out.read_text() == before
    assert not (tmp_path / "target.json").exists() and not Path("relative.json").exists()


# --- find -----------------------------------------------------------------------------------

def test_find_needs_every_word(ws, capsys, monkeypatch):
    add_design(capsys, monkeypatch, OTHER, "Desk tray for a lamp")
    model(ws)
    final(capsys, monkeypatch, "final.3mf")

    def find(words):
        return ok(capsys, monkeypatch, "files", "find", "--stdin-json",
                  stdin={"words": words})["designs"]

    assert find("LAMP dragon") == [{"design_id": DID, "title": "Dragon lamp", "final": 1}]
    assert [d["design_id"] for d in find("lamp")] == [DID, OTHER]
    assert find("lamp tray")[0]["final"] == 0
    assert find("dragon tray") == []
    for stdin in ({"words": "  "}, {"words": 7}, {}, {"words": "a", "more": 1}, "not json"):
        code, out, err = run(capsys, monkeypatch, "files", "find", "--stdin-json", stdin=stdin)
        assert code == 2, stdin
    assert run(capsys, monkeypatch, "files", "find")[0] == 2


# --- open -----------------------------------------------------------------------------------

@pytest.fixture
def opener(tmp_path, monkeypatch):
    """A fake `open` on PATH that records its arguments."""
    folder = tmp_path / "bin"
    folder.mkdir()
    log = tmp_path / "opened.txt"
    exe = folder / "open"
    exe.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{log}"\n')
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("CTA_BAMBU_STUDIO", raising=False)
    return lambda: log.read_text().splitlines() if log.exists() else []


def test_open_one_many_none(ws, capsys, monkeypatch, opener):
    argv = ("files", "open", "--design", DID)
    assert ok(capsys, monkeypatch, *argv) == {"opened": None, "choose": []}
    model(ws, "a.3mf")
    model(ws, "b.3mf")
    final(capsys, monkeypatch, "a.3mf")
    count = log_count()
    target = str((ws / rel("a.3mf")).resolve())
    assert ok(capsys, monkeypatch, *argv) == {"opened": target}
    assert opener() == ["-a", fab_slice.DEFAULT_APP, target]
    assert log_count() == count

    final(capsys, monkeypatch, "a.3mf", "b.3mf")
    count, rows = log_count(), assets()
    data = ok(capsys, monkeypatch, *argv)
    assert data == {"opened": None, "choose": [
        {"asset_id": r["id"], "path": p} for p, r in rows.items()]}
    assert len(opener()) == 3
    chosen = str(rows[rel("b.3mf")]["id"])
    assert ok(capsys, monkeypatch, *argv, "--asset", chosen) == {
        "opened": str((ws / rel("b.3mf")).resolve())}
    assert len(opener()) == 6 and log_count() == count


@pytest.mark.parametrize("case", ["script", "broken", "symlink", "gone", "bad asset", "words",
                                  "unknown design"])
def test_open_refuses(case, ws, capsys, monkeypatch, opener):
    path = model(ws)
    final(capsys, monkeypatch, "final.3mf")
    argv = ["--design", DID]
    if case == "script":
        settings = {**settings_for(), "post_process": ["/bin/sh"]}
        build_project(path, [{"name": "lamp", "parts": [{"mesh": box(1, 1, 1)}]}],
                      plates=[{"name": "one", "objects": [1]}], settings=settings)
    elif case == "broken":
        flip(path)
    elif case == "symlink":
        path.rename(path.with_name("real.3mf"))
        path.symlink_to(path.with_name("real.3mf"))
    elif case == "gone":
        path.unlink()
    elif case == "bad asset":
        argv += ["--asset", "999"]
    elif case == "words":
        argv += ["--asset", "secret"]
    else:
        argv = ["--design", UNKNOWN]
    code, out, err = run(capsys, monkeypatch, "files", "open", *argv)
    assert code == 2 and out == "", err
    field = {"bad asset": "--asset", "words": "--asset", "unknown design": "--design"}.get(
        case, "the file")
    assert json.loads(err)["error"].startswith(field), err
    assert "secret" not in err and UNKNOWN not in err and "999" not in err
    assert opener() == []

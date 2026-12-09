import json
import os
from pathlib import Path

import fab
import fab_db

DID = "2026-12-07-test-dragon"


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys, design_id=DID):
    return ok(capsys, "design", "add", "--id", design_id, "--title", "Test Dragon", "--kind", "toy")


def change_log_count():
    conn = fab_db.connect()
    try:
        return conn.execute("SELECT count(*) FROM change_log").fetchone()[0]
    finally:
        conn.close()


def test_workspace_prints_folder_and_first_name(capsys):
    add_design(capsys)
    out = ok(capsys, "workspace", "--design", DID, "--kind", "report", "--stem", "concept-plan")
    assert out["name"] == f"{DID}-concept-plan-1.md"
    assert out["folder_relative"] == f"validation-reports/{DID}"
    assert Path(out["folder"]).is_dir()
    assert not Path(out["path"]).exists()


def test_workspace_defaults_and_extension(capsys):
    add_design(capsys)
    out = ok(capsys, "workspace", "--design", DID, "--kind", "report")
    assert out["name"] == f"{DID}-report-1.md"
    out = ok(capsys, "workspace", "--design", DID, "--kind", "slice_screenshot", "--ext", "png")
    assert out["name"] == f"{DID}-slice-screenshot-1.png"
    assert out["folder_relative"] == f"previews/{DID}"


def test_workspace_blend_and_stl_extensions(capsys):
    add_design(capsys)
    out = ok(capsys, "workspace", "--design", DID, "--kind", "blend", "--stem", "revision",
             "--ext", "blend")
    assert out["name"] == f"{DID}-revision-1.blend"
    assert out["folder_relative"] == f"blender-projects/{DID}"
    out = ok(capsys, "workspace", "--design", DID, "--kind", "stl", "--ext", "stl")
    assert out["name"] == f"{DID}-stl-1.stl"
    assert out["folder_relative"] == f"exports/{DID}"


def test_workspace_skips_existing_names_and_is_repeatable(capsys):
    add_design(capsys)
    folder = fab_db.workspace() / "validation-reports" / DID
    folder.mkdir(parents=True)
    (folder / f"{DID}-report-1.md").write_text("first")
    (folder / f"{DID}-report-2.md").write_text("second")
    first = ok(capsys, "workspace", "--design", DID, "--kind", "report")
    assert first["name"] == f"{DID}-report-3.md"
    assert (folder / f"{DID}-report-1.md").read_text() == "first"
    assert (folder / f"{DID}-report-2.md").read_text() == "second"
    again = ok(capsys, "workspace", "--design", DID, "--kind", "report")
    assert again == first


def test_workspace_dangling_symlink_counts_as_taken(capsys, tmp_path):
    add_design(capsys)
    folder = fab_db.workspace() / "validation-reports" / DID
    folder.mkdir(parents=True)
    (folder / f"{DID}-report-1.md").write_text("first")
    (folder / f"{DID}-report-2.md").write_text("second")
    os.symlink(tmp_path / "nowhere.md", folder / f"{DID}-report-3.md")
    out = ok(capsys, "workspace", "--design", DID, "--kind", "report")
    assert out["name"] == f"{DID}-report-4.md"


def test_workspace_hostile_values_refused(capsys):
    add_design(capsys)
    workspace = fab_db.workspace()
    for stem in ["../x", "a/b", "A", "", "-x", "a--b", "a\n"]:
        code, out, err = run(capsys, "workspace", "--design", DID, "--kind", "report", "--stem", stem)
        assert code == 2, stem
    for ext in [".md", "m/d", "MD", "", "toolongext1", "command", "a\n"]:
        code, out, err = run(capsys, "workspace", "--design", DID, "--kind", "report", "--ext", ext)
        assert code == 2, ext
    assert not (workspace / "validation-reports").exists()


def test_workspace_unknown_kind_and_design_refused(capsys):
    add_design(capsys)
    workspace = fab_db.workspace()
    code, _, _ = run(capsys, "workspace", "--design", DID, "--kind", "nope")
    assert code == 2
    code, _, _ = run(capsys, "workspace", "--design", "Bad", "--kind", "report")
    assert code == 2
    code, _, _ = run(capsys, "workspace", "--design", "2026-12-07-no-such-dragon", "--kind", "report")
    assert code == 2
    assert not (workspace / "validation-reports").exists()


def test_workspace_symlinked_kind_folder_refused(capsys, tmp_path):
    add_design(capsys)
    outside = tmp_path / "outside"
    outside.mkdir()
    workspace = fab_db.workspace()
    os.symlink(outside, workspace / "validation-reports")
    code, _, _ = run(capsys, "workspace", "--design", DID, "--kind", "report")
    assert code == 2
    assert list(outside.iterdir()) == []


def test_workspace_writes_no_database_rows(capsys):
    add_design(capsys)
    before = change_log_count()
    ok(capsys, "workspace", "--design", DID, "--kind", "report", "--stem", "concept-plan")
    assert change_log_count() == before

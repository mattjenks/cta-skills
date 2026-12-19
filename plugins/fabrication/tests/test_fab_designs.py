import io
import json
import sqlite3
import sys
from pathlib import Path

import pytest

import fab
import fab_db

INVENTORY_SCRIPTS = Path(__file__).resolve().parents[2] / "inventory" / "scripts"
DID = "2026-12-07-test-dragon"


def run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv, **kw):
    code, out, err = run(capsys, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys, design_id=DID):
    return ok(capsys, "design", "add", "--id", design_id, "--title", "Test Dragon", "--kind", "toy")


def count(table):
    conn = fab_db.connect()
    try:
        sql = {"design": "SELECT COUNT(*) FROM design", "asset": "SELECT COUNT(*) FROM asset",
               "design_job": "SELECT COUNT(*) FROM design_job",
               "design_link": "SELECT COUNT(*) FROM design_link"}[table]
        return conn.execute(sql).fetchone()[0]
    finally:
        conn.close()


def make_inventory(label):
    sys.path.insert(0, str(INVENTORY_SCRIPTS))
    try:
        import inv_db
        inv = inv_db.connect()
        inv_db.write(inv, "print_job", "insert", {"label": label})
        inv.commit()
        inv.close()
    finally:
        sys.path.remove(str(INVENTORY_SCRIPTS))


def test_design_add_and_show(capsys):
    add_design(capsys)
    out = ok(capsys, "design", "show", DID)
    assert out["design"]["design_id"] == DID
    assert out["missing_views"] == ["front", "back", "right"]
    assert out["assets"] == [] and out["jobs"] == []
    listed = ok(capsys, "design", "list", "--kind", "toy")
    assert [d["design_id"] for d in listed["designs"]] == [DID]


@pytest.mark.parametrize(
    "bad", ["Dragon", "2026-12-07-Dragon", "2026-12-07-a/../b", f"{DID}\n"]
)
def test_design_id_rejected(capsys, bad):
    code, _, _ = run(capsys, "design", "add", "--id", bad, "--title", "T", "--kind", "toy")
    assert code == 2
    assert count("design") == 0


def test_design_status_closed_refused_outside_closeout(capsys):
    code, _, _ = run(capsys, "design", "add", "--id", DID, "--title", "T", "--kind", "toy",
                     "--status", "closed")
    assert code == 2
    add_design(capsys)
    code, _, err = run(capsys, "design", "update", DID, "--status", "closed")
    assert code == 2 and "closeout close" in err
    assert ok(capsys, "design", "show", DID)["design"]["status"] == "idea"
    ok(capsys, "design", "update", DID, "--status", "concept", "--title", "New")
    assert ok(capsys, "design", "show", DID)["design"]["title"] == "New"
    ok(capsys, "design", "drop", DID, "--reason", "not wanted")
    d = ok(capsys, "design", "show", DID)["design"]
    assert d["status"] == "dropped" and d["drop_reason"] == "not wanted"


def test_asset_path_outside_workspace_refused(capsys, tmp_path):
    add_design(capsys)
    ws = tmp_path / "workspace"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.jpg").write_bytes(b"x")
    (ws / "link").symlink_to(outside)
    for path in ("../outside/x.jpg", str(outside / "x.jpg"), "link/x.jpg"):
        code, _, _ = run(capsys, "asset", "add", "--design", DID, "--kind", "reference", "--path", path)
        assert code == 2, path
    assert count("asset") == 0


def test_asset_add_in_workspace_hashes_and_stores_relative(capsys, tmp_path):
    add_design(capsys)
    f = tmp_path / "workspace" / "previews" / "a.jpg"
    f.parent.mkdir()
    f.write_bytes(b"abc")
    out = ok(capsys, "asset", "add", "--design", DID, "--kind", "preview", "--path", str(f))
    row = ok(capsys, "asset", "list", "--design", DID)["assets"][0]
    assert row["id"] == out["asset_id"]
    assert row["path"] == "previews/a.jpg"
    assert row["sha256"] == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert row["version"] == 1


def test_asset_copy_generates_name_and_never_moves_source(capsys, tmp_path):
    add_design(capsys)
    src = tmp_path / "elsewhere" / "My Photo.jpg"
    src.parent.mkdir()
    src.write_bytes(b"pic")
    ok(capsys, "asset", "add", "--design", DID, "--kind", "reference", "--path", str(src), "--copy")
    assert src.read_bytes() == b"pic"
    dest = tmp_path / "workspace" / "reference-images" / DID / f"{DID}-reference-1.jpg"
    assert dest.read_bytes() == b"pic"
    row = ok(capsys, "asset", "list", "--design", DID)["assets"][0]
    assert row["path"] == f"reference-images/{DID}/{DID}-reference-1.jpg"


def test_copy_of_outside_blend_refused(capsys, tmp_path):
    add_design(capsys)
    src = tmp_path / "elsewhere" / "scene.blend"
    src.parent.mkdir()
    src.write_bytes(b"BLENDER")
    code, _, err = run(capsys, "asset", "add", "--design", DID, "--kind", "blend", "--path", str(src), "--copy")
    assert code == 2
    assert "glTF, OBJ or STL" in err
    assert not (tmp_path / "workspace" / "blender-projects").exists() or not list(
        (tmp_path / "workspace" / "blender-projects").rglob("*.blend"))
    assert count("asset") == 0


def test_asset_copy_drops_extension_ending_in_newline(capsys, tmp_path):
    add_design(capsys)
    src = tmp_path / "elsewhere" / "photo.jpg\n"
    src.parent.mkdir()
    src.write_bytes(b"pic")
    ok(capsys, "asset", "add", "--design", DID, "--kind", "reference", "--path", str(src), "--copy")
    row = ok(capsys, "asset", "list", "--design", DID)["assets"][0]
    assert row["path"] == f"reference-images/{DID}/{DID}-reference-1"


def test_copy_never_overwrites_existing_file(capsys, tmp_path):
    add_design(capsys)
    folder = tmp_path / "workspace" / "reference-images" / DID
    folder.mkdir(parents=True)
    existing = folder / f"{DID}-reference-1.jpg"
    existing.write_bytes(b"keep")
    src = tmp_path / "s.jpg"
    src.write_bytes(b"new")
    ok(capsys, "asset", "add", "--design", DID, "--kind", "reference", "--path", str(src), "--copy")
    assert existing.read_bytes() == b"keep"
    assert (folder / f"{DID}-reference-2.jpg").read_bytes() == b"new"


def test_asset_version_increments_per_kind_view(capsys, tmp_path):
    add_design(capsys)
    for i, (kind, view) in enumerate([("concept", "front"), ("concept", "front"),
                                      ("concept", "back"), ("render", "front")]):
        f = tmp_path / "workspace" / f"f{i}.png"
        f.write_bytes(bytes([i]))
        ok(capsys, "asset", "add", "--design", DID, "--kind", kind, "--view", view, "--path", f.name)
    versions = [a["version"] for a in ok(capsys, "asset", "list", "--design", DID)["assets"]]
    assert versions == [1, 2, 1, 1]
    only = ok(capsys, "asset", "list", "--design", DID, "--kind", "render")["assets"]
    assert len(only) == 1
    ok(capsys, "asset", "update", str(only[0]["id"]), "--approved", "--view", "back")
    row = ok(capsys, "asset", "list", "--design", DID, "--kind", "render")["assets"][0]
    assert row["approved"] == 1 and row["view"] == "back"


def test_asset_bad_photos_id_refused(capsys, tmp_path):
    add_design(capsys)
    (tmp_path / "workspace" / "a.jpg").write_bytes(b"a")
    code, _, _ = run(capsys, "asset", "add", "--design", DID, "--kind", "reference", "--path", "a.jpg",
                     "--photos-id", "not-an-id")
    assert code == 2 and count("asset") == 0


def test_job_link_requires_resolvable_label(capsys):
    add_design(capsys)
    code, _, _ = run(capsys, "job", "link", "--design", DID, "--job", "job-a", "--role", "final")
    assert code == 2 and count("design_job") == 0
    out = ok(capsys, "job", "link", "--design", DID, "--job", "job-a", "--role", "final", "--unverified")
    assert out["job"]["unverified"] == 1 and out["job"]["seq"] == 1
    make_inventory("job-b")
    out = ok(capsys, "job", "link", "--design", DID, "--job", "job-b", "--role", "test")
    assert out["job"]["unverified"] == 0 and out["job"]["seq"] == 2
    code, _, _ = run(capsys, "job", "link", "--design", DID, "--job", "job-zzz", "--role", "test")
    assert code == 2
    assert [j["job_label"] for j in ok(capsys, "design", "show", DID)["jobs"]] == ["job-a", "job-b"]


def test_undo_reverts_last_write(capsys):
    add_design(capsys)
    out = ok(capsys, "undo")
    assert out["undone"]["rows"][0]["table_name"] == "design"
    assert count("design") == 0
    code, _, _ = run(capsys, "undo")
    assert code == 2


def test_stdin_json_free_text(capsys, monkeypatch):
    brief = 'it\'s $(echo x) "q"'
    ok(capsys, "design", "add", "--stdin-json", monkeypatch=monkeypatch, stdin=json.dumps(
        {"id": DID, "title": "T", "kind": "toy", "brief": brief}))
    assert ok(capsys, "design", "show", DID)["design"]["brief"] == brief
    code, _, _ = run(capsys, "design", "update", DID, "--stdin-json",
                     stdin='{"bogus": "x"}', monkeypatch=monkeypatch)
    assert code == 2
    code, _, _ = run(capsys, "design", "update", DID, "--title", "A", "--stdin-json",
                     stdin='{"title": "B"}', monkeypatch=monkeypatch)
    assert code == 2
    code, _, _ = run(capsys, "design", "update", DID, "--stdin-json",
                     stdin='[1]', monkeypatch=monkeypatch)
    assert code == 2


def test_export_csv_guards_formulas(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", '=HYPERLINK("x")', "--kind", "toy")
    code, out, _ = run(capsys, "export", "--table", "design")
    assert code == 0
    assert "'=HYPERLINK(" in out
    assert ',=HYPERLINK' not in out and '\n=HYPERLINK' not in out
    code, _, _ = run(capsys, "export", "--table", "sqlite_master")
    assert code == 2


def test_init_creates_database(capsys):
    out = ok(capsys, "init")
    assert out["user_version"] == 10
    assert fab_db.db_path().exists()


def test_db_error_exits_1(capsys, monkeypatch):
    def boom(*a, **k):
        raise sqlite3.OperationalError("locked")
    monkeypatch.setattr(fab_db, "connect", boom)
    code, _, err = run(capsys, "design", "list")
    assert code == 1 and "database error" in err


def test_copy_through_symlinked_folder_writes_nothing_outside(capsys, tmp_path):
    add_design(capsys)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "workspace" / "reference-images").symlink_to(outside, target_is_directory=True)
    src = tmp_path / "s.jpg"
    src.write_bytes(b"pic")
    code, _, err = run(capsys, "asset", "add", "--design", DID, "--kind", "reference",
                       "--path", str(src), "--copy")
    assert code == 2, err
    assert list(outside.iterdir()) == []
    assert count("asset") == 0


def test_argparse_errors_are_json_exit_2(capsys):
    for argv in (("bogus",), ("export", "--table", "nope")):
        code, out, err = run(capsys, *argv)
        assert code == 2
        assert "error" in json.loads(err)


def test_failed_copy_removes_partial_file_and_reports_file_error(capsys, tmp_path, monkeypatch):
    add_design(capsys)
    src = tmp_path / "s.jpg"
    src.write_bytes(b"pic")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(fab.shutil, "copyfileobj", boom)
    code, _, err = run(capsys, "asset", "add", "--design", DID, "--kind", "reference",
                       "--path", str(src), "--copy")
    assert code == 1
    msg = json.loads(err)["error"]
    assert "database" not in msg
    folder = tmp_path / "workspace" / "reference-images" / DID
    assert list(folder.iterdir()) == []
    assert count("asset") == 0


def _asset_file(tmp_path):
    f = tmp_path / "workspace" / "previews" / "j.jpg"
    f.parent.mkdir(exist_ok=True)
    f.write_bytes(b"abc")
    return str(f)


def test_asset_job_label_must_resolve(capsys, tmp_path):
    add_design(capsys)
    path = _asset_file(tmp_path)
    base = ("asset", "add", "--design", DID, "--kind", "preview", "--path", path)
    code, _, _ = run(capsys, *base, "--job", "job-x")
    assert code == 2 and count("asset") == 0
    out = ok(capsys, *base, "--job", "job-x", "--unverified")
    row = ok(capsys, "asset", "list", "--design", DID)["assets"][0]
    assert row["id"] == out["asset_id"] and row["job_label"] == "job-x"
    make_inventory("job-y")
    other = tmp_path / "workspace" / "previews" / "k.jpg"
    other.write_bytes(b"def")
    out = ok(capsys, "asset", "add", "--design", DID, "--kind", "preview", "--path", str(other),
             "--job", "job-y")
    assert out["version"] == 2


def test_asset_update_job_label_must_resolve(capsys, tmp_path):
    add_design(capsys)
    out = ok(capsys, "asset", "add", "--design", DID, "--kind", "preview", "--path", _asset_file(tmp_path))
    aid = str(out["asset_id"])
    code, _, _ = run(capsys, "asset", "update", aid, "--job", "job-x")
    assert code == 2
    assert ok(capsys, "asset", "list", "--design", DID)["assets"][0]["job_label"] is None
    updated = ok(capsys, "asset", "update", aid, "--job", "job-x", "--unverified")
    assert updated["asset"]["job_label"] == "job-x"
    make_inventory("job-y")
    assert ok(capsys, "asset", "update", aid, "--job", "job-y")["asset"]["job_label"] == "job-y"


def test_asset_stdin_json_booleans_are_strict(capsys, tmp_path, monkeypatch):
    add_design(capsys)
    body = {"design": DID, "kind": "preview", "path": _asset_file(tmp_path)}
    for key in ("approved", "copy"):
        code, _, err = run(capsys, "asset", "add", "--stdin-json", monkeypatch=monkeypatch,
                           stdin=json.dumps({**body, key: "false"}))
        assert code == 2 and key in err, key
        assert count("asset") == 0
    ok(capsys, "asset", "add", "--stdin-json", monkeypatch=monkeypatch,
       stdin=json.dumps({**body, "approved": True, "copy": False}))
    assert ok(capsys, "asset", "list", "--design", DID)["assets"][0]["approved"] == 1


def test_designer_round_trips(capsys, monkeypatch):
    ok(capsys, "design", "add", "--stdin-json", stdin=json.dumps(
        {"id": "2026-12-12-x", "title": "X", "kind": "toy", "designer": "Some Maker"}),
        monkeypatch=monkeypatch)
    assert ok(capsys, "design", "show", "2026-12-12-x")["design"]["designer"] == "Some Maker"
    ok(capsys, "design", "update", "2026-12-12-x", "--designer", "Other Maker")
    assert ok(capsys, "design", "show", "2026-12-12-x")["design"]["designer"] == "Other Maker"
    conn = fab_db.connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 10
    finally:
        conn.close()


def test_design_notes_round_trip(capsys, monkeypatch):
    ok(capsys, "design", "add", "--stdin-json", stdin=json.dumps(
        {"id": "2026-12-12-x", "title": "X", "kind": "toy", "notes": "line one\nline two"}),
        monkeypatch=monkeypatch)
    assert ok(capsys, "design", "show", "2026-12-12-x")["design"]["notes"] == "line one\nline two"
    ok(capsys, "design", "update", "2026-12-12-x", "--stdin-json", stdin=json.dumps({"notes": "new"}),
       monkeypatch=monkeypatch)
    assert ok(capsys, "design", "show", "2026-12-12-x")["design"]["notes"] == "new"


def test_design_update_clears_a_field(capsys):
    ok(capsys, "design", "add", "--id", "2026-12-12-x", "--title", "X", "--kind", "toy",
       "--kb-ref", "projects/x.md", "--license", "CC-BY")
    out = ok(capsys, "design", "update", "2026-12-12-x", "--clear", "kb_ref")
    assert out["design"]["kb_ref"] is None and out["design"]["license"] == "CC-BY"
    code, _, err = run(capsys, "design", "update", "2026-12-12-x", "--clear", "title")
    assert code == 2
    code, _, err = run(capsys, "design", "update", "2026-12-12-x", "--clear", "license",
                       "--license", "MIT")
    assert code == 2 and "license" in err


@pytest.mark.parametrize("field", fab.DESIGN_CLEARABLE)
def test_design_update_clears_every_clearable_field(capsys, field):
    ok(capsys, "design", "add", "--id", "2026-12-12-x", "--title", "X", "--kind", "toy",
       "--brief", "b", "--source-url", "https://example.com/m", "--license", "CC-BY",
       "--kb-ref", "projects/x.md", "--designer", "D", "--notes", "n", "--purpose", "functional",
       "--audience", "child", "--age-min", "6", "--priority", "quality")
    clears = ["--clear", field] + (["--clear", "age_min"] if field == "audience" else [])
    out = ok(capsys, "design", "update", "2026-12-12-x", *clears)
    assert out["design"][field] is None
    assert out["design"]["title"] == "X"


def test_design_update_clear_twice_is_fine(capsys):
    ok(capsys, "design", "add", "--id", "2026-12-12-x", "--title", "X", "--kind", "toy", "--brief", "b")
    out = ok(capsys, "design", "update", "2026-12-12-x", "--clear", "brief", "--clear", "brief")
    assert out["design"]["brief"] is None


def test_design_update_clearing_audience_keeps_age_rule(capsys):
    ok(capsys, "design", "add", "--id", "2026-12-12-x", "--title", "X", "--kind", "toy",
       "--audience", "child", "--age-min", "6")
    code, _, err = run(capsys, "design", "update", "2026-12-12-x", "--clear", "audience")
    assert code == 2 and "age_min" in err


# ------------------------------------------------------------------ design links

URL = "https://example.com/models/dragon"


def link_add(capsys, url=URL, design=DID, *extra):
    return run(capsys, "design", "link", "add", design, "--url", url, *extra)


def test_link_add_then_show(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy",
       "--source-url", "https://example.com/source")
    out = ok(capsys, "design", "link", "add", DID, "--url", URL, "--label", "Body")
    assert out["link"]["url"] == URL
    shown = ok(capsys, "design", "show", DID)
    assert len(shown["links"]) == 1
    assert shown["links"][0]["url"] == URL
    assert shown["links"][0]["label"] == "Body"
    assert shown["links"][0]["role"] == "part"
    assert shown["design"]["source_url"] == "https://example.com/source"


def test_show_without_links_is_empty_list(capsys):
    add_design(capsys)
    assert ok(capsys, "design", "show", DID)["links"] == []


def test_link_equal_to_source_url_refused(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy", "--source-url", URL)
    code, _, err = link_add(capsys)
    assert code == 2 and "source_url" in err
    assert count("design_link") == 0


def test_link_twice_refused(capsys):
    add_design(capsys)
    ok(capsys, "design", "link", "add", DID, "--url", URL)
    code, _, err = link_add(capsys)
    assert code == 2 and "already linked" in err
    assert count("design_link") == 1


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "https://example.com/a b", "https://example.com/it's",
    "https://example.com/$(id)", 'https://example.com/"x', "https://example.com/`x`",
    "https://example.com/a\\b", "https://example.com/a\tb", "ftp://example.com/x",
    "https://example.com/" + "a" * 2000])
def test_link_bad_url_refused(capsys, url):
    add_design(capsys)
    code, _, err = link_add(capsys, url)
    assert code == 2, err
    assert count("design_link") == 0


def test_link_scheme_is_case_insensitive(capsys):
    add_design(capsys)
    assert link_add(capsys, "HTTPS://example.com/x")[0] == 0


def test_link_stdin_only_url(capsys, monkeypatch):
    add_design(capsys)
    out = ok(capsys, "design", "link", "add", DID, "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"url": URL, "label": "Body", "role": "remix_of"}))
    assert out["link"]["role"] == "remix_of"


@pytest.mark.parametrize("payload", [
    {"url": 5}, {"url": URL, "role": "bogus"}, {"url": URL, "label": "x" * 201},
    {"url": URL, "label": 7}, {"url": URL, "role": 3}, {"url": URL, "label": "a\nb"}, {"label": "no url"}])
def test_link_bad_stdin_refused(capsys, monkeypatch, payload):
    add_design(capsys)
    code, _, err = run(capsys, "design", "link", "add", DID, "--stdin-json", monkeypatch=monkeypatch,
                       stdin=json.dumps(payload))
    assert code == 2, err
    assert count("design_link") == 0


def test_link_bad_role_flag_refused(capsys):
    add_design(capsys)
    assert link_add(capsys, URL, DID, "--role", "bogus")[0] == 2


def test_link_unknown_design_refused(capsys):
    assert link_add(capsys, URL, "2026-12-07-no-such")[0] == 2


def test_link_list(capsys):
    add_design(capsys)
    ok(capsys, "design", "link", "add", DID, "--url", URL)
    assert [r["url"] for r in ok(capsys, "design", "link", "list", DID)["links"]] == [URL]
    code, _, _ = run(capsys, "design", "link", "list", "2026-12-07-no-such")
    assert code == 2


def test_link_undo_removes_row(capsys):
    add_design(capsys)
    ok(capsys, "design", "link", "add", DID, "--url", URL)
    ok(capsys, "undo")
    assert count("design_link") == 0


def test_link_remove(capsys):
    add_design(capsys)
    link_id = ok(capsys, "design", "link", "add", DID, "--url", URL)["link"]["id"]
    out = ok(capsys, "design", "link", "remove", str(link_id))
    assert out["removed"]["url"] == URL
    assert count("design_link") == 0
    code, _, _ = run(capsys, "design", "link", "remove", str(link_id))
    assert code == 2


def test_dropped_design_takes_link(capsys):
    add_design(capsys)
    ok(capsys, "design", "drop", DID, "--reason", "test")
    assert link_add(capsys)[0] == 0


@pytest.mark.parametrize("label", ["a" + chr(0x202E) + "b", "a" + chr(0x2028) + "b", "a" + chr(0x2029) + "b", "a" + chr(0x85) + "b"])
def test_link_label_refuses_format_and_separator_chars(capsys, label):
    add_design(capsys)
    code, _, err = link_add(capsys, URL, DID, "--label", label)
    assert code == 2, err
    assert count("design_link") == 0


def test_link_url_refuses_bidi_override(capsys):
    add_design(capsys)
    code, _, err = link_add(capsys, "https://example.com/a" + chr(0x202E) + "b")
    assert code == 2, err
    assert count("design_link") == 0


def test_export_design_link_table(capsys):
    add_design(capsys)
    ok(capsys, "design", "link", "add", DID, "--url", URL)
    code, out, err = run(capsys, "export", "--table", "design_link")
    assert code == 0, err
    assert URL in out


def test_undo_after_link_remove_restores_row(capsys):
    add_design(capsys)
    link_id = ok(capsys, "design", "link", "add", DID, "--url", URL)["link"]["id"]
    ok(capsys, "design", "link", "remove", str(link_id))
    assert count("design_link") == 0
    ok(capsys, "undo")
    assert count("design_link") == 1


def test_link_empty_label_is_null(capsys):
    add_design(capsys)
    out = ok(capsys, "design", "link", "add", DID, "--url", URL, "--label", "")
    assert out["link"]["label"] is None


def test_link_empty_label_from_stdin_is_null(capsys, monkeypatch):
    add_design(capsys)
    out = ok(capsys, "design", "link", "add", DID, "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"url": URL, "label": ""}))
    assert out["link"]["label"] is None

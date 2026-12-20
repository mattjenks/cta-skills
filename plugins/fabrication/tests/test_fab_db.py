import os
import sqlite3
import sys
from pathlib import Path

import pytest

import fab_db

INVENTORY_SCRIPTS = Path(__file__).resolve().parents[2] / "inventory" / "scripts"


def _design(conn, design_id="2026-01-01-demo"):
    return fab_db.write(conn, "design", "insert", {"design_id": design_id, "title": "Demo", "kind": "toy"})


def test_fab_dir_env_then_config_then_default(tmp_path, monkeypatch):
    assert fab_db.fab_dir() == tmp_path / "fabrication"
    assert fab_db.db_path() == tmp_path / "fabrication" / "fab.db"
    monkeypatch.delenv("CTA_FABRICATION_DIR")
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(f'[fabrication]\ndir = "{tmp_path}/fromcfg"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert fab_db.fab_dir() == tmp_path / "fromcfg"
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert fab_db.fab_dir() == tmp_path / "home" / ".local/share/cta/fabrication"


def test_config_dir_with_dotdot_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CTA_FABRICATION_DIR")
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(f'[fabrication]\ndir = "{tmp_path}/a/../b"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    with pytest.raises(fab_db.FabError):
        fab_db.fab_dir()


def test_workspace_and_albums(tmp_path, monkeypatch):
    assert fab_db.workspace() == tmp_path / "workspace"
    assert fab_db.albums() == {"ideas": "3D Print Ideas", "gallery": "3D Print Gallery"}
    cfg = tmp_path / "cfg.toml"
    cfg.write_text('[fabrication]\nideas_album = "I"\ngallery_album = "G"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert fab_db.albums() == {"ideas": "I", "gallery": "G"}


def test_migrate_sets_user_version_11():
    conn = fab_db.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 11
    assert fab_db.migrate(conn) == 11
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def _link(conn, **kw):
    row = {"design_id": "2026-01-01-demo", "url": "https://example.com/a"}
    row.update(kw)
    return fab_db.write(conn, "design_link", "insert", row)


def test_design_link_defaults_role_part():
    conn = fab_db.connect()
    _design(conn)
    rid = _link(conn)
    row = conn.execute("SELECT * FROM design_link WHERE id = ?", (rid,)).fetchone()
    assert row["role"] == "part" and row["created_at"] and row["updated_at"]


@pytest.mark.parametrize("bad", [{"role": "bogus"}, {"url": "ftp://x"}])
def test_design_link_rejects_bad_role_or_url(bad):
    conn = fab_db.connect()
    _design(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO design_link (design_id, url, role) VALUES (?, ?, ?)",
                     ("2026-01-01-demo", bad.get("url", "https://example.com/a"), bad.get("role", "part")))


def test_design_link_duplicate_refused():
    conn = fab_db.connect()
    _design(conn)
    _link(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO design_link (design_id, url) VALUES (?, ?)",
                     ("2026-01-01-demo", "https://example.com/a"))


def test_write_logs_and_undo_reverts():
    conn = fab_db.connect()
    rid = _design(conn)
    log = conn.execute("SELECT * FROM change_log").fetchone()
    assert log["table_name"] == "design" and log["op"] == "insert" and log["before_json"] is None
    assert "2026-01-01-demo" in log["after_json"]
    out = fab_db.undo(conn)
    assert out["batch"] is None
    assert [r["row_id"] for r in out["rows"]] == [rid]
    assert conn.execute("SELECT count(*) FROM design").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 0


def test_write_update_and_delete_undo():
    conn = fab_db.connect()
    rid = _design(conn)
    fab_db.write(conn, "design", "update", {"title": "New"}, rid)
    fab_db.undo(conn)
    assert conn.execute("SELECT title FROM design").fetchone()[0] == "Demo"
    fab_db.write(conn, "design", "delete", {}, rid)
    fab_db.undo(conn)
    assert conn.execute("SELECT count(*) FROM design").fetchone()[0] == 1


_COUNT_SQL = {"fact": "SELECT count(*) FROM fact", "fact_condition": "SELECT count(*) FROM fact_condition",
              "change_log": "SELECT count(*) FROM change_log"}


def _count(conn, table):
    return conn.execute(_COUNT_SQL[table]).fetchone()[0]


def _fact_group(conn):
    with fab_db.write_group(conn) as batch:
        fid = fab_db.write(conn, "fact", "insert", {"kind": "lesson", "statement": "demo"})
        for value in ("a", "b", "c"):
            fab_db.write(conn, "fact_condition", "insert",
                         {"fact_id": fid, "key": "material", "value": value})
    return batch


def test_undo_reverts_whole_group():
    conn = fab_db.connect()
    base = (_count(conn, "fact"), _count(conn, "fact_condition"), _count(conn, "change_log"))
    batch = _fact_group(conn)
    assert batch == 1
    assert conn.execute("SELECT DISTINCT batch FROM change_log").fetchall()[0][0] == 1
    out = fab_db.undo(conn)
    assert out["batch"] == 1 and len(out["rows"]) == 4
    assert [r["table_name"] for r in out["rows"]] == ["fact_condition"] * 3 + ["fact"]
    assert (_count(conn, "fact"), _count(conn, "fact_condition"), _count(conn, "change_log")) == base


def test_undo_single_write_unchanged():
    conn = fab_db.connect()
    facts = _count(conn, "fact")
    _fact_group(conn)
    rid = _design(conn)
    assert conn.execute("SELECT batch FROM change_log ORDER BY id DESC").fetchone()[0] is None
    out = fab_db.undo(conn)
    assert out["batch"] is None and [r["row_id"] for r in out["rows"]] == [rid]
    assert _count(conn, "fact") == facts + 1


def test_group_numbers_increase_and_undo_takes_newest():
    conn = fab_db.connect()
    facts = _count(conn, "fact")
    assert _fact_group(conn) == 1
    assert _fact_group(conn) == 2
    assert fab_db.undo(conn)["batch"] == 2
    assert _count(conn, "fact") == facts + 1


def test_write_after_group_is_ungrouped():
    conn = fab_db.connect()
    _fact_group(conn)
    _design(conn)
    assert conn.execute("SELECT batch FROM change_log ORDER BY id DESC").fetchone()[0] is None


def test_write_refuses_unknown_table():
    conn = fab_db.connect()
    for table in ("sqlite_master", "change_log", "nope"):
        with pytest.raises(fab_db.FabError):
            fab_db.write(conn, table, "insert", {"x": 1})


def test_inside_workspace_accepts_child_and_refuses_escape(tmp_path):
    ws = fab_db.workspace()
    (ws / "a").mkdir()
    assert fab_db.inside_workspace(ws / "a" / "f.jpg") == (ws / "a" / "f.jpg").resolve()
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / "link").symlink_to(outside)
    for bad in ("../x", "/etc/hosts", ws / "link" / "f.jpg", ws / "link"):
        with pytest.raises(fab_db.FabError):
            fab_db.inside_workspace(bad)


def test_resolve_returns_none_without_inventory():
    assert fab_db.inventory_ro() is None
    assert fab_db.resolve("job", "x") is None


def test_undo_refuses_tampered_log_row():
    conn = fab_db.connect()
    _design(conn)
    conn.execute("UPDATE change_log SET table_name='sqlite_master'")
    conn.commit()
    with pytest.raises(fab_db.FabDbError):
        fab_db.undo(conn)
    assert conn.execute("SELECT count(*) FROM design").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 1
    conn.execute("UPDATE change_log SET table_name='design', after_json='{\"bogus\": 1}'")
    conn.commit()
    with pytest.raises(fab_db.FabDbError):
        fab_db.undo(conn)
    assert conn.execute("SELECT count(*) FROM design").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 1


def test_missing_views_lists_required_only():
    conn = fab_db.connect()
    _design(conn)
    d = "2026-01-01-demo"
    assert fab_db.missing_views(conn, d) == ["front", "back", "right"]
    for view, kind in (("front", "final_photo"), ("back", "concept"), ("left", "final_photo")):
        fab_db.write(conn, "asset", "insert", {"design_id": d, "kind": kind, "view": view,
                                               "path": f"{view}-{kind}.jpg"})
    assert fab_db.missing_views(conn, d) == ["back", "right"]


def test_next_free_never_overwrites(tmp_path):
    ws = fab_db.workspace()
    (ws / "out").mkdir()
    (ws / "out" / "x-1.jpg").write_bytes(b"keep")
    path, fh = fab_db.next_free(ws / "out", "x", ".jpg")
    fh.close()
    assert path.name == "x-2.jpg"
    assert (ws / "out" / "x-1.jpg").read_bytes() == b"keep"
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / "ln").symlink_to(outside)
    with pytest.raises(fab_db.FabError):
        fab_db.next_free(ws / "ln", "x", ".jpg")


def test_resolve_reads_inventory_readonly(tmp_path):
    sys.path.insert(0, str(INVENTORY_SCRIPTS))
    try:
        import inv_db
        inv = inv_db.connect()
        inv_db.write(inv, "printer", "insert", {"label": "P1"})
        inv_db.write(inv, "print_job", "insert", {"label": "job-a"})
        inv.commit()
        inv.close()
    finally:
        sys.path.remove(str(INVENTORY_SCRIPTS))
    inv_file = tmp_path / "inventory" / "inventory.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(inv_file) + suffix)
        if p.exists():
            os.utime(p, (1_000_000, 1_000_000))
    before = inv_file.stat().st_mtime
    assert fab_db.resolve("job", "job-a") is True
    assert fab_db.resolve("job", "nope") is False
    assert fab_db.resolve("printer", "P1") is True
    assert fab_db.resolve("filament", "nope") is False
    assert inv_file.stat().st_mtime == before


def test_migration_008_columns_and_seed():
    conn = fab_db.connect()
    fact_cols = {r["name"] for r in conn.execute("PRAGMA table_info(fact)")}
    assert {"config_key", "relative_to", "relation", "maturity"} <= fact_cols
    assert "checklist_json" in {r["name"] for r in conn.execute("PRAGMA table_info(slice)")}
    rows = conn.execute("SELECT * FROM fact WHERE kind='setting'").fetchall()
    assert len(rows) == 21

    def conds(row):
        return {(c["key"], c["value"]) for c in
                conn.execute("SELECT key, value FROM fact_condition WHERE fact_id=?", (row["id"],))}
    quality = [r for r in rows if r["config_key"] == "process_preset" and ("job", "quality") in conds(r)]
    assert [r["value"] for r in quality] == ["0.16mm Standard"]
    speed = [r for r in rows if r["config_key"] == "outer_wall_speed"]
    assert len(speed) == 1
    assert speed[0]["relation"] == "factor" and speed[0]["relative_to"] == "outer_wall_speed"
    for r in rows:
        assert r["origin"] == "chat" and r["maturity"] == "hypothesis" and r["notes"]
        assert not {k for k, _ in conds(r)} & {"printer", "nozzle_mm", "filament"}
    assert quality[0]["notes"] == "Quality priority: finer 0.16 mm layers."
    load = [r for r in rows if r["config_key"] == "wall_loops" and ("job", "load_bearing") in conds(r)]
    assert [r["notes"] for r in load] == [
        "Load-bearing part: four walls and 25% infill carry load; "
        "a stronger designer value is never lowered."]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact (kind, config_key, value, relation) VALUES ('setting','f','1','ratio')")

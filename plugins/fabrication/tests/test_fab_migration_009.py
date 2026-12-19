"""Migration 009: preset and lesson become scoped facts."""
import json
import sqlite3

import pytest

import fab_db


def _v8(tmp_path):
    """A database at schema version 8 (migrations 001-008 only), as a plain connection."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for version, mig in fab_db._migration_files():
        if version <= 8:
            conn.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
    return path, conn


def _lesson(conn, id, topic="topic", statement="statement", printer=None, nozzle_mm=None, filament=None,
            plate=None, firmware=None, confidence="assumed"):
    conn.execute("INSERT INTO lesson (id, topic, statement, printer, nozzle_mm, filament, plate, firmware,"
                 " confidence) VALUES (?,?,?,?,?,?,?,?,?)",
                 (id, topic, statement, printer, nozzle_mm, filament, plate, firmware, confidence))


def _preset(conn, id, field="wall_loops", printer=None, nozzle_mm=None, applies_when="[]",
            superseded_by=None, validated_by_job=None):
    conn.execute("INSERT INTO preset (id, name, tab, field, value, printer, nozzle_mm, applies_when,"
                 " superseded_by, validated_by_job) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (id, f"preset {id}", "Strength", field, "3", printer, nozzle_mm, applies_when,
                  superseded_by, validated_by_job))


def _migrate(path, conn):
    conn.commit()
    conn.close()
    return fab_db.connect(path)


def _conds(conn, fact_id):
    return sorted(tuple(r) for r in conn.execute(
        "SELECT key, role, value FROM fact_condition WHERE fact_id=?", (fact_id,)))


def test_lessons_keep_their_ids(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 20, confidence="confirmed")
    conn = _migrate(path, conn)
    row = conn.execute("SELECT * FROM fact WHERE id=20").fetchone()
    assert row["kind"] == "lesson" and row["maturity"] == "validated"
    assert row["legacy_table"] == "lesson" and row["legacy_id"] == 20
    assert row["topic"] == "topic" and row["statement"] == "statement"


def test_presets_follow_lessons(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 110)
    conn = _migrate(path, conn)
    row = conn.execute("SELECT * FROM fact WHERE legacy_table='preset' AND legacy_id=1").fetchone()
    assert row["id"] == 111 and row["kind"] == "setting"
    assert row["config_key"] == "process_preset"
    assert row["value"] == "0.16mm Standard" and row["tab"] == "Job"


def test_confidence_map(tmp_path):
    path, conn = _v8(tmp_path)
    for i, conf in enumerate(["assumed", "secondhand", "confirmed", "contradicted"], start=1):
        _lesson(conn, i, confidence=conf)
    conn = _migrate(path, conn)
    got = {r["id"]: r for r in conn.execute("SELECT * FROM fact WHERE kind='lesson'")}
    assert [got[i]["maturity"] for i in (1, 2, 3, 4)] == ["hypothesis", "hypothesis", "validated", "hypothesis"]
    assert "migrated from contradicted" in got[4]["notes"]
    assert "contradicted" not in (got[1]["notes"] or "")


def test_scope_to_conditions(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 5)
    _preset(conn, 50, printer="P2S", nozzle_mm=0.4, applies_when='["quality"]')
    conn = _migrate(path, conn)
    fid = conn.execute("SELECT id FROM fact WHERE legacy_table='preset' AND legacy_id=50").fetchone()["id"]
    assert _conds(conn, fid) == [("job", None, "quality"), ("nozzle_mm", None, "0.4"),
                                 ("printer", None, "Vulcan")]
    assert conn.execute("SELECT needs_review FROM fact WHERE id=?", (fid,)).fetchone()[0] == 0


def test_h3c_maps_to_daedalus(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 5, printer="H3C")
    conn = _migrate(path, conn)
    assert _conds(conn, 5) == [("printer", None, "Daedalus")]


def test_free_text_flagged(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 20, filament="PLA with PETG interface")
    _preset(conn, 50, field="Top Z distance")
    conn = _migrate(path, conn)
    assert conn.execute("SELECT needs_review FROM fact WHERE id=20").fetchone()[0] == 1
    fid = conn.execute("SELECT id FROM fact WHERE legacy_table='preset' AND legacy_id=50").fetchone()[0]
    assert conn.execute("SELECT needs_review FROM fact WHERE id=?", (fid,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM fact_condition WHERE key='filament'").fetchone()[0] == 0


def test_fk_rewritten(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 20)
    _lesson(conn, 110)
    _preset(conn, 40, superseded_by=3)
    conn.execute("INSERT INTO issue (id, title, symptom, resolution_lesson) VALUES (1, 't', 's', 20)")
    conn.execute("INSERT INTO experiment (issue_id, variable, lesson_id) VALUES (1, 'v', 20)")
    conn = _migrate(path, conn)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT resolution_lesson FROM issue WHERE id=1").fetchone()[0] == 20
    assert conn.execute("SELECT lesson_id, issue_id FROM experiment").fetchone()[:] == (20, 1)
    fk = {r["table"] for r in conn.execute("PRAGMA foreign_key_list(issue)")}
    assert fk == {"fact"}
    assert {r["table"] for r in conn.execute("PRAGMA foreign_key_list(experiment)")} == {"issue", "fact"}
    moved = conn.execute("SELECT superseded_by FROM fact WHERE legacy_table='preset' AND legacy_id=40").fetchone()
    assert moved[0] == 113


def test_malformed_applies_when_flagged(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 5)
    _preset(conn, 50, applies_when='{"a":1}')
    _preset(conn, 51, applies_when="not json")
    _preset(conn, 52, printer="X1C")
    _preset(conn, 53, applies_when='["quality", "bogus"]')
    conn = _migrate(path, conn)
    rows = {r["legacy_id"]: r for r in conn.execute("SELECT * FROM fact WHERE legacy_table='preset'")}
    for old in (50, 51, 52, 53):
        assert rows[old]["needs_review"] == 1
    for old in (50, 51):
        assert _conds(conn, rows[old]["id"]) == []
    assert _conds(conn, rows[52]["id"]) == []
    assert _conds(conn, rows[53]["id"]) == [("job", None, "quality")]


def test_old_scope_kept(tmp_path):
    path, conn = _v8(tmp_path)
    _lesson(conn, 20, plate="Textured PEI Plate", firmware="01.02")
    _lesson(conn, 21, filament="PETG")
    _preset(conn, 50, validated_by_job="J1")
    conn = _migrate(path, conn)
    one = conn.execute("SELECT * FROM fact WHERE id=20").fetchone()
    assert json.loads(one["legacy_scope"]) == {"plate": "Textured PEI Plate", "firmware": "01.02"}
    assert one["needs_review"] == 1
    two = conn.execute("SELECT * FROM fact WHERE id=21").fetchone()
    assert json.loads(two["legacy_scope"]) == {"filament": "PETG"} and two["needs_review"] == 1
    three = conn.execute("SELECT * FROM fact WHERE legacy_table='preset' AND legacy_id=50").fetchone()
    assert json.loads(three["legacy_scope"]) == {"validated_by_job": "J1"} and three["needs_review"] == 1
    clean = conn.execute("SELECT * FROM fact WHERE legacy_table='preset' AND legacy_id=1").fetchone()
    assert clean["legacy_scope"] is None and clean["needs_review"] == 0


def test_old_tables_gone(tmp_path):
    path, conn = _v8(tmp_path)
    conn = _migrate(path, conn)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not names & {"preset", "lesson"}
    assert {"fact", "fact_condition", "technique", "technique_condition", "term", "job_context",
            "job_material", "job_technique", "job_fact", "evidence"} <= names
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 10
    assert "batch" in {r["name"] for r in conn.execute("PRAGMA table_info(change_log)")}


def test_seeded_presets_survive(tmp_path):
    path, conn = _v8(tmp_path)
    seeded = conn.execute("SELECT COUNT(*) FROM preset").fetchone()[0]
    conn = _migrate(path, conn)
    rows = conn.execute("SELECT * FROM fact WHERE kind='setting'").fetchall()
    assert len(rows) == seeded
    quality = [r for r in rows if r["config_key"] == "process_preset"
               and ("job", None, "quality") in _conds(conn, r["id"])]
    assert [r["value"] for r in quality] == ["0.16mm Standard"]
    assert all(r["maturity"] == "hypothesis" and r["origin"] == "chat" for r in rows)
    assert sum(r["needs_review"] for r in rows) == 0


def test_check_constraints(tmp_path):
    conn = fab_db.connect(tmp_path / "new.db")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact (kind, config_key, value, relation) VALUES ('setting','f','1','ratio')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact (kind, topic, statement, maturity) VALUES ('lesson','t','s','sure')")
    conn.execute("INSERT INTO fact (kind, topic, statement) VALUES ('lesson','t','s')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact_condition (fact_id, key, value) VALUES (1, 'colour', 'red')")


def test_tables_constant():
    assert {"fact", "fact_condition", "technique", "technique_condition", "term", "job_context",
            "job_material", "job_technique", "job_fact", "evidence"} <= fab_db.TABLES
    assert not fab_db.TABLES & {"preset", "lesson"}

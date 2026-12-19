"""Migration 010: parameter facts, the assembly key and the assembly tables."""
import sqlite3

import pytest

import fab_db


def _v9(tmp_path):
    """A database at schema version 9 (migrations 001-009 only), as a plain connection."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for version, mig in fab_db._migration_files():
        if version <= 9:
            conn.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
    return path, conn


def _migrate(path, conn):
    conn.commit()
    conn.close()
    return fab_db.connect(path)


def test_v9_facts_keep_ids_and_conditions(tmp_path):
    path, conn = _v9(tmp_path)
    conn.execute("INSERT INTO fact (id, kind, name, config_key, value) VALUES (9007, 'setting', 'walls', 'wall_loops', '3')")
    conn.execute("INSERT INTO fact (id, kind, topic, statement) VALUES (9009, 'lesson', 'adhesion', 'clean the plate')")
    conn.execute("INSERT INTO fact_condition (fact_id, key, value) VALUES (9007, 'printer', 'example-printer')")
    conn.execute("INSERT INTO job_context (id, design_id, job_label) VALUES (1, NULL, 'a')")
    conn.execute("INSERT INTO evidence (job_context_id, fact_id, direction) VALUES (1, 9009, 'supports')")
    conn.execute("INSERT INTO technique (id, name) VALUES (9001, 'tech')")
    conn.execute("INSERT INTO technique_condition (technique_id, key, value) VALUES (9001, 'printer', 'p')")
    new = _migrate(path, conn)
    assert new.execute("PRAGMA user_version").fetchone()[0] == 10
    assert {9007, 9009} <= {r["id"] for r in new.execute("SELECT id FROM fact")}
    assert new.execute("SELECT value FROM fact WHERE id = 9007").fetchone()["value"] == "3"
    cond = new.execute("SELECT key, value FROM fact_condition WHERE fact_id = 9007").fetchall()
    assert [tuple(r) for r in cond] == [("printer", "example-printer")]
    ev = new.execute("SELECT fact_id, direction FROM evidence WHERE fact_id = 9009").fetchall()
    assert [tuple(r) for r in ev] == [(9009, "supports")]
    assert new.execute("SELECT COUNT(*) FROM technique_condition WHERE technique_id = 9001").fetchone()[0] == 1
    idx = [r["name"] for r in new.execute("PRAGMA index_list(fact)")]
    assert "fact_legacy" in idx
    assert new.execute("PRAGMA foreign_key_check").fetchall() == []


def test_parameter_kind_and_assembly_key_allowed(tmp_path):
    conn = fab_db.connect(tmp_path / "new.db")
    fid = conn.execute("INSERT INTO fact (kind, name) VALUES ('parameter', 'pin_clearance')").lastrowid
    conn.execute("INSERT INTO fact_condition (fact_id, key, value) VALUES (?, 'assembly', 'hinge-a')", (fid,))
    tid = conn.execute("INSERT INTO technique (name) VALUES ('tech-010')").lastrowid
    conn.execute("INSERT INTO technique_condition (technique_id, key, value) VALUES (?, 'assembly', 'hinge-a')", (tid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact (kind, name) VALUES ('other', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fact_condition (fact_id, key, value) VALUES (?, 'bogus', 'x')", (fid,))


def test_new_tables_in_TABLES():
    assert {"assembly", "assembly_param", "design_assembly", "job_assembly"} <= fab_db.TABLES


def _assembly(conn, slug="hinge-a"):
    conn.execute("INSERT INTO assembly (slug, kind, name, path, code_sha256) VALUES (?, 'hinge', 'Hinge', 'p', 'h')",
                 (slug,))


def test_job_assembly_unique(tmp_path):
    conn = fab_db.connect(tmp_path / "new.db")
    _assembly(conn)
    conn.execute("INSERT INTO job_context (id, job_label) VALUES (1, 'a')")
    conn.execute("INSERT INTO job_assembly (job_context_id, assembly_id, how) VALUES (1, 1, 'detected')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO job_assembly (job_context_id, assembly_id, how) VALUES (1, 1, 'stated')")


def test_assembly_constraints(tmp_path):
    conn = fab_db.connect(tmp_path / "new.db")
    _assembly(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _assembly(conn)  # slug unique
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assembly (slug, kind, name, path, code_sha256) VALUES ('b', 'bogus', 'n', 'p', 'h')")
    conn.execute("INSERT INTO assembly_param (assembly_id, name, unit, default_value, min_value, max_value)"
                 " VALUES (1, 'gap', 'mm', 1, 0, 2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assembly_param (assembly_id, name, unit, default_value, min_value, max_value)"
                     " VALUES (1, 'gap', 'mm', 1, 0, 2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assembly_param (assembly_id, name, unit, default_value, min_value, max_value)"
                     " VALUES (1, 'x', 'inch', 1, 0, 2)")

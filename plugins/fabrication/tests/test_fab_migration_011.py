"""Migration 011: toy rules, design toy checks and the seed rules."""
import re
import sqlite3

import pytest

import fab_db


def _v10(tmp_path):
    """A database at schema version 10 (migrations 001-010 only), as a plain connection."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for version, mig in fab_db._migration_files():
        if version <= 10:
            conn.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
    return path, conn


def _migrate(path, conn):
    conn.commit()
    conn.close()
    return fab_db.connect(path)


def test_v10_migrates_to_11_and_seeds_rules(tmp_path):
    path, conn = _v10(tmp_path)
    new = _migrate(path, conn)
    assert new.execute("PRAGMA user_version").fetchone()[0] == 11
    rows = [tuple(r) for r in new.execute("SELECT slug, stage, max_age FROM toy_rule ORDER BY id").fetchall()]
    assert rows == [
        ('age-intent', 'start', 17),
        ('magnets-planned', 'start', 13),
        ('small-parts-banned', 'concept', 2),
        ('small-parts-warning', 'concept', 5),
        ('detachable-parts', 'concept', 13),
        ('points-edges', 'concept', 7),
        ('pinch-entrapment', 'concept', 13),
        ('material-papers', 'prep', 12),
        ('magnet-pockets-closed', 'prep', 13),
        ('printed-edges', 'closeout', 7),
        ('tracking-record', 'closeout', 12),
    ]


def test_seed_rows_active_sourced_and_no_claim_words(tmp_path):
    path, conn = _v10(tmp_path)
    new = _migrate(path, conn)
    rows = new.execute("SELECT slug, title, check_text, status, source FROM toy_rule").fetchall()
    assert rows
    banned = re.compile(r"\b(safe|compliant|certified)\b", re.IGNORECASE)
    for row in rows:
        assert row["status"] == "active", row["slug"]
        assert row["source"], row["slug"]
        assert not banned.search(row["title"]), row["slug"]
        assert not banned.search(row["check_text"]), row["slug"]


def test_seed_sources_match_the_design(tmp_path):
    path, conn = _v10(tmp_path)
    new = _migrate(path, conn)
    sources = dict(new.execute("SELECT slug, source FROM toy_rule").fetchall())
    astm = "https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety/ASTM-F-963-Chart"
    magnets = "https://www.cpsc.gov/Business--Manufacturing/Business-Education/FAQ?p=3071"
    small_batch = "https://cpsc.gov/Business--Manufacturing/Small-Business-Resources/Small-Batch-Manufacturers-and-Third-Party-"
    general = "https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety"
    assert sources["small-parts-banned"] == astm
    assert sources["small-parts-warning"] == astm
    assert sources["detachable-parts"] == astm
    assert sources["magnets-planned"] == magnets
    assert sources["magnet-pockets-closed"] == magnets
    assert sources["tracking-record"] == small_batch
    assert sources["age-intent"] == general
    assert sources["points-edges"] == general


def test_unverified_rules_end_with_age_limit_note(tmp_path):
    path, conn = _v10(tmp_path)
    new = _migrate(path, conn)
    for slug in ("small-parts-warning", "points-edges"):
        text = new.execute("SELECT check_text FROM toy_rule WHERE slug = ?", (slug,)).fetchone()[0]
        assert text.endswith(" (age limit unverified)"), slug
    text = new.execute("SELECT check_text FROM toy_rule WHERE slug = 'detachable-parts'").fetchone()[0]
    assert "unverified" not in text


def test_bad_values_refused(tmp_path):
    conn = fab_db.connect(tmp_path / "new.db")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO toy_rule (slug, title, check_text, stage, max_age) "
                     "VALUES ('bad-stage', 'T', 'C', 'other', 5)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO toy_rule (slug, title, check_text, stage, max_age) "
                     "VALUES ('bad-age', 'T', 'C', 'start', 18)")
    conn.execute("INSERT INTO design (design_id, title, kind) VALUES ('2026-12-20-toy-check', 'Toy', 'toy')")
    rule_id = conn.execute("SELECT id FROM toy_rule WHERE slug = 'points-edges'").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO design_toy_check (design_id, rule_id, result) "
                     "VALUES ('2026-12-20-toy-check', ?, 'maybe')", (rule_id,))


def test_new_tables_in_TABLES():
    assert {"toy_rule", "design_toy_check"} <= fab_db.TABLES

import json
import sqlite3

import fab
import fab_db

DID = "2026-12-07-test-dragon"


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_design_add_with_intent(capsys):
    code, out, err = run(capsys, "design", "add", "--id", DID, "--title", "Test Dragon",
                         "--kind", "toy", "--purpose", "decorative", "--audience", "child",
                         "--age-min", "6", "--priority", "quality")
    assert code == 0, err
    design = json.loads(out)["design"]
    assert (design["purpose"], design["audience"], design["age_min"], design["priority"]) == (
        "decorative", "child", 6, "quality")
    code, out, err = run(capsys, "design", "update", DID, "--priority", "speed")
    assert code == 0, err
    assert json.loads(out)["design"]["priority"] == "speed"


def test_age_min_needs_child_audience(capsys):
    code, out, err = run(capsys, "design", "add", "--id", DID, "--title", "Test Dragon",
                         "--kind", "toy", "--audience", "adult", "--age-min", "6")
    assert code == 2
    assert "age_min is only for a child audience" in err


def test_bad_priority_exit_2(capsys):
    code, out, err = run(capsys, "design", "add", "--id", DID, "--title", "Test Dragon",
                         "--kind", "toy", "--priority", "fastest")
    assert code == 2
    assert "quality" in err and "balanced" in err and "speed" in err


def test_old_design_has_null_intent(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for version, mig in fab_db._migration_files():
        if version <= 2:
            conn.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = {version};")
            conn.execute("COMMIT") if conn.in_transaction else None
    conn.execute("INSERT INTO design (design_id, title, kind) VALUES (?, 'Old', 'toy')", (DID,))
    conn.commit()
    conn.close()
    conn = fab_db.connect(path)
    row = conn.execute("SELECT * FROM design WHERE design_id=?", (DID,)).fetchone()
    assert [row[k] for k in ("purpose", "audience", "age_min", "priority")] == [None] * 4
    conn.execute("SELECT id, design_id, status, seconds FROM slice")
    conn.close()


def test_slice_table_not_in_tables():
    assert "slice" not in fab_db.TABLES

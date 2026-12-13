import json

import fab
import fab_db


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


def add_lesson(capsys, statement):
    return ok(capsys, "lesson", "add", "--topic", "adhesion", "--statement", statement,
              "--confidence", "confirmed", "--origin", "personal_test")["lesson"]["id"]


def test_feedback_lists_and_counts(capsys):
    old = add_lesson(capsys, "old lesson")
    new = add_lesson(capsys, "new lesson")
    gone = add_lesson(capsys, "replaced lesson")
    ok(capsys, "lesson", "supersede", str(gone), "--by", str(new))
    sql("UPDATE lesson SET updated_at='2026-01-01T09:00:00' WHERE id=?", (old,))
    sql("UPDATE lesson SET updated_at='2026-12-10T09:00:00' WHERE id IN (?, ?)", (new, gone))
    preset = ok(capsys, "preset", "add", "--name", "base", "--tab", "Process", "--field", "speed", "--unverified",
                "--value", "60", "--unit", "mm/s")["preset"]["id"]
    sql("UPDATE preset SET updated_at='2026-12-11T09:00:00' WHERE id=?", (preset,))
    open_issue = ok(capsys, "issue", "add", "--title", "Warping", "--symptom", "corners lift")["issue"]["id"]
    done = ok(capsys, "issue", "add", "--title", "Stringing", "--symptom", "strings")["issue"]["id"]
    ok(capsys, "issue", "update", str(done), "--status", "resolved")
    sql("UPDATE issue SET updated_at='2026-01-01T09:00:00' WHERE id=?", (open_issue,))
    sql("UPDATE issue SET updated_at='2026-12-11T09:00:00' WHERE id=?", (done,))
    ok(capsys, "design", "add", "--id", "2026-12-07-test-box", "--title", "Test Box", "--kind", "toy")
    sql("UPDATE design SET status='closed', closed_at='2026-12-11T10:00:00', one_shot=1, "
        "accepted_missing='[\"left\"]' WHERE design_id='2026-12-07-test-box'")

    sql("UPDATE preset SET created_at='2026-01-01T00:00:00', updated_at='2026-01-01T00:00:00' "
        "WHERE origin='chat'")  # migration seed rows are not this test's presets
    out = ok(capsys, "feedback", "--since", "2026-12-01")
    assert out["schema"] == "cta.fabrication.feedback" and out["version"] == 1
    assert out["since"] == "2026-12-01"
    assert out["counts"] == {"lessons": 1, "presets": 1, "issues_open": 1,
                             "issues_changed": 1, "designs_closed": 1}
    assert [r["statement"] for r in out["lessons"]] == ["new lesson"]
    assert set(out["lessons"][0]) == {"id", "topic", "statement", "printer", "filament",
                                      "confidence", "origin", "updated_at"}
    assert [r["name"] for r in out["presets"]] == ["base"]
    assert set(out["presets"][0]) == {"id", "name", "printer", "filament", "tab", "field",
                                      "value", "unit", "confidence", "updated_at"}
    assert [r["title"] for r in out["issues_open"]] == ["Warping"]
    assert set(out["issues_open"][0]) == {"id", "title", "printer", "status", "opened_on"}
    assert [r["title"] for r in out["issues_changed"]] == ["Stringing"]
    closed = out["designs_closed"][0]
    assert closed["design_id"] == "2026-12-07-test-box" and closed["accepted_missing"] == ["left"]
    assert closed["one_shot"] == 1 and closed["closed_at"] == "2026-12-11T10:00:00"
    assert set(closed) == {"design_id", "title", "kind", "one_shot", "accepted_missing", "closed_at"}

    later = ok(capsys, "feedback", "--since", "2026-12-12")
    assert later["counts"]["lessons"] == 0 and later["counts"]["designs_closed"] == 0


def test_feedback_is_read_only(capsys):
    add_lesson(capsys, "kept")

    def snapshot():
        conn = fab_db.connect()
        try:
            return conn.execute("SELECT COUNT(*), MAX(updated_at) FROM lesson").fetchone()[:], \
                conn.total_changes
        finally:
            conn.close()

    before = snapshot()[0]
    ok(capsys, "feedback", "--since", "2026-01-01")
    assert snapshot()[0] == before
    assert ok(capsys, "lesson", "list")["lessons"][0]["statement"] == "kept"


def test_feedback_rejects_bad_dates(capsys):
    for bad in ("yesterday", "20261212", "2026-13-40", "2026-12-12; DROP TABLE lesson"):
        code, out, err = run(capsys, "feedback", "--since", bad)
        assert code == 2 and out == "" and "error" in err
    code, _, _ = run(capsys, "feedback")
    assert code == 2


def test_feedback_caps_lists_at_fifty(capsys):
    for i in range(51):
        add_lesson(capsys, f"lesson {i:02d}")
    out = ok(capsys, "feedback", "--since", "2000-01-01")
    assert out["counts"]["lessons"] == 51 and len(out["lessons"]) == 50
    assert out["lessons"][0]["statement"] == "lesson 50"

import io
import json
import sys
from pathlib import Path

import fab

INVENTORY_SCRIPTS = Path(__file__).resolve().parents[2] / "inventory" / "scripts"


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


def make_inventory(printers=(), filaments=(), jobs=()):
    sys.path.insert(0, str(INVENTORY_SCRIPTS))
    try:
        import inv_db
        inv = inv_db.connect()
        for label in printers:
            inv_db.write(inv, "printer", "insert", {"label": label})
        for slug in filaments:
            pid = inv_db.write(inv, "product", "insert", {"kind": "filament", "name": slug})
            inv_db.write(inv, "filament", "insert",
                         {"product_id": pid, "material": "PLA", "slug": slug})
        for label in jobs:
            inv_db.write(inv, "print_job", "insert", {"label": label})
        inv.commit()
        inv.close()
    finally:
        sys.path.remove(str(INVENTORY_SCRIPTS))


def rename_job(old, new):
    sys.path.insert(0, str(INVENTORY_SCRIPTS))
    try:
        import inv_db
        inv = inv_db.connect()
        row = inv.execute("SELECT id FROM print_job WHERE label=?", (old,)).fetchone()
        inv_db.write(inv, "print_job", "update", {"label": new}, row[0])
        inv.commit()
        inv.close()
    finally:
        sys.path.remove(str(INVENTORY_SCRIPTS))


def lesson(capsys, topic, statement, *extra):
    return ok(capsys, "lesson", "add", "--topic", topic, "--statement", statement, *extra)


def test_lesson_add_and_recall_by_scope(capsys):
    make_inventory(printers=["p2s", "h3c"], filaments=["sunlu-pla-black"])
    lesson(capsys, "bed", "P2S wide lesson", "--printer", "p2s")
    lesson(capsys, "bed", "H3C lesson", "--printer", "h3c")
    out = ok(capsys, "recall", "--printer", "p2s", "--filament", "sunlu-pla-black")
    assert [r["statement"] for r in out["lessons"]] == ["P2S wide lesson"]
    assert set(out) == {"lessons", "issues", "experiments", "presets", "dangling"}
    listed = ok(capsys, "lesson", "list", "--printer", "h3c")
    assert [r["statement"] for r in listed["lessons"]] == ["H3C lesson"]


def test_unknown_inventory_ref_needs_unverified(capsys):
    code, _, err = run(capsys, "lesson", "add", "--topic", "t", "--statement", "s",
                       "--printer", "ghost")  # no inventory database at all
    assert code == 2 and "ghost" in err
    make_inventory(printers=["p2s"])
    code, _, _ = run(capsys, "lesson", "add", "--topic", "t", "--statement", "s", "--printer", "ghost")
    assert code == 2
    code, _, _ = run(capsys, "lesson", "add", "--topic", "t", "--statement", "s",
                     "--evidence-job", "no-such-job")
    assert code == 2
    code, _, _ = run(capsys, "preset", "add", "--name", "n", "--tab", "t", "--field", "f",
                     "--value", "v", "--filament", "no-such")
    assert code == 2
    assert ok(capsys, "recall")["lessons"] == []
    row = lesson(capsys, "t", "s", "--printer", "ghost", "--unverified")["lesson"]
    assert row["unverified"] == 1
    assert lesson(capsys, "t", "s2", "--printer", "p2s")["lesson"]["unverified"] == 0


def test_supersede_hides_old_unless_included(capsys):
    old = lesson(capsys, "t", "old")["lesson"]["id"]
    new = lesson(capsys, "t", "new")["lesson"]["id"]
    ok(capsys, "lesson", "supersede", str(old), "--by", str(new))
    assert [r["statement"] for r in ok(capsys, "recall")["lessons"]] == ["new"]
    both = ok(capsys, "recall", "--include-superseded")["lessons"]
    assert [r["statement"] for r in both] == ["old", "new"]
    assert both[0]["superseded_by"] == new
    p1 = ok(capsys, "preset", "add", "--name", "a", "--tab", "t", "--field", "f", "--value", "1")["preset"]["id"]
    p2 = ok(capsys, "preset", "add", "--name", "b", "--tab", "t", "--field", "f", "--value", "2")["preset"]["id"]
    ok(capsys, "preset", "supersede", str(p1), "--by", str(p2))
    assert [r["name"] for r in ok(capsys, "preset", "list")["presets"] if r["origin"] != "chat"] == ["b"]
    code, _, _ = run(capsys, "lesson", "supersede", str(old), "--by", "999")
    assert code == 2
    assert len(ok(capsys, "lesson", "list", "--include-superseded")["lessons"]) == 2


def test_experiment_needs_issue_or_design(capsys):
    code, _, err = run(capsys, "experiment", "add", "--variable", "temp")
    assert code == 2 and "--issue" in err
    iid = ok(capsys, "issue", "add", "--title", "Stringing", "--symptom", "strings")["issue"]["id"]
    exp = ok(capsys, "experiment", "add", "--variable", "temp", "--issue", str(iid))["experiment"]
    assert exp["issue_id"] == iid and exp["verdict"] == "pending"
    upd = ok(capsys, "experiment", "update", str(exp["id"]), "--observed", "less", "--verdict", "confirmed")
    assert upd["experiment"]["verdict"] == "confirmed"
    got = ok(capsys, "issue", "update", str(iid), "--status", "resolved", "--closed-on", "2026-12-08")
    assert got["issue"]["status"] == "resolved" and got["issue"]["closed_on"] == "2026-12-08"
    assert ok(capsys, "recall")["experiments"][0]["observed"] == "less"


def test_recall_reports_dangling(capsys):
    make_inventory(jobs=["old-label"])
    lesson(capsys, "t", "s", "--evidence-job", "old-label")
    assert ok(capsys, "recall")["dangling"] == []
    rename_job("old-label", "new-label")
    dangling = ok(capsys, "recall")["dangling"]
    assert dangling == [{"table": "lesson", "id": 1, "column": "evidence_job", "value": "old-label"}]


def test_lesson_stdin_json_keeps_quotes(capsys, monkeypatch):
    text = "Don't use '$(rm)'"
    out = ok(capsys, "lesson", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"topic": "shell", "statement": text, "nozzle": 0.4}))
    assert out["lesson"]["nozzle_mm"] == 0.4
    assert ok(capsys, "recall")["lessons"][0]["statement"] == text
    code, _, _ = run(capsys, "lesson", "add", "--topic", "x", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=json.dumps({"topic": "y", "statement": "s"}))
    assert code == 2


def test_recall_text_is_parameterized(capsys):
    lesson(capsys, "t", "plain 100% lesson")
    assert ok(capsys, "recall", "--text", "x' OR 1=1 --")["lessons"] == []
    assert len(ok(capsys, "recall", "--text", "PLAIN")["lessons"]) == 1
    assert ok(capsys, "recall", "--text", "%")["lessons"][0]["statement"] == "plain 100% lesson"
    assert ok(capsys, "recall", "--text", "_____")["lessons"] == []


def test_preset_add_and_nozzle_scope(capsys):
    ok(capsys, "preset", "add", "--name", "n", "--tab", "Process", "--field", "Walls", "--value", "3",
       "--nozzle", "0.4", "--when", "before_slice")
    ok(capsys, "preset", "add", "--name", "m", "--tab", "Process", "--field", "Walls", "--value", "2",
       "--nozzle", "0.6")
    got = ok(capsys, "recall", "--nozzle", "0.4")["presets"]
    assert [p["name"] for p in got if p["origin"] != "chat"] == ["n"]
    code, _, _ = run(capsys, "recall", "--nozzle", "wide")
    assert code == 2


def test_stdin_unverified_must_be_a_real_flag(capsys, monkeypatch):
    make_inventory(printers=["p2s"])
    code, _, err = run(capsys, "lesson", "add", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=json.dumps({"topic": "t", "statement": "s", "printer": "ghost",
                                         "unverified": "false"}))
    assert code == 2 and "unverified" in err
    assert ok(capsys, "recall", "--include-superseded")["lessons"] == []
    row = ok(capsys, "lesson", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"topic": "t", "statement": "s", "printer": "ghost",
                               "unverified": True}))["lesson"]
    assert row["unverified"] == 1
    row = ok(capsys, "lesson", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"topic": "t", "statement": "s2", "printer": "p2s", "unverified": 0}))["lesson"]
    assert row["unverified"] == 0


def test_empty_reference_is_null(capsys):
    make_inventory(jobs=["j1"])
    exp = ok(capsys, "experiment", "add", "--variable", "temp", "--design", "d", "--job", "j1")["experiment"]
    assert exp["job_label"] == "j1"
    upd = ok(capsys, "experiment", "update", str(exp["id"]), "--job", "")["experiment"]
    assert upd["job_label"] is None
    row = lesson(capsys, "t", "s", "--printer", "")["lesson"]
    assert row["printer"] is None and row["unverified"] == 0


def test_supersede_refuses_self_and_cycles(capsys):
    a = lesson(capsys, "t", "a")["lesson"]["id"]
    b = lesson(capsys, "t", "b")["lesson"]["id"]
    c = lesson(capsys, "t", "c")["lesson"]["id"]
    assert run(capsys, "lesson", "supersede", str(a), "--by", str(a))[0] == 2
    ok(capsys, "lesson", "supersede", str(a), "--by", str(b))
    code, _, err = run(capsys, "lesson", "supersede", str(b), "--by", str(a))
    assert code == 2 and "cycle" in err
    ok(capsys, "lesson", "supersede", str(b), "--by", str(c))
    assert run(capsys, "lesson", "supersede", str(c), "--by", str(a))[0] == 2
    rows = {r["id"]: r for r in ok(capsys, "lesson", "list", "--include-superseded")["lessons"]}
    assert rows[b]["superseded_by"] == c and rows[c]["superseded_by"] is None


def test_experiment_unresolved_job_refused(capsys):
    make_inventory(jobs=["j1"])
    code, _, _ = run(capsys, "experiment", "add", "--variable", "v", "--design", "d", "--job", "nope")
    assert code == 2
    assert ok(capsys, "recall")["experiments"] == []


def test_issue_and_preset_add_stdin_and_dangling(capsys, monkeypatch):
    make_inventory(printers=["p2s"], filaments=["pla"], jobs=["j1"])
    iss = ok(capsys, "issue", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"title": "It's 'bad'", "symptom": "warp", "printer": "p2s"}))["issue"]
    assert iss["title"] == "It's 'bad'" and iss["printer"] == "p2s"
    pre = ok(capsys, "preset", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"name": "n", "tab": "t", "field": "f", "value": "1", "printer": "p2s",
                               "filament": "pla", "job": "j1"}))["preset"]
    assert pre["validated_by_job"] == "j1"
    assert ok(capsys, "recall")["dangling"] == []
    ok(capsys, "issue", "add", "--title", "x", "--symptom", "y", "--printer", "ghost", "--unverified")
    ghost = ok(capsys, "preset", "add", "--name", "m", "--tab", "t", "--field", "f", "--value", "2",
               "--printer", "ghost", "--unverified")["preset"]["id"]
    dangling = ok(capsys, "recall")["dangling"]
    assert {"table": "issue", "id": 2, "column": "printer", "value": "ghost"} in dangling
    assert {"table": "preset", "id": ghost, "column": "printer", "value": "ghost"} in dangling

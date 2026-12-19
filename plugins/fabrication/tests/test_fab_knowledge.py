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


def fact(capsys, monkeypatch, data):
    return ok(capsys, "fact", "add", "--stdin-json", stdin=json.dumps(data), monkeypatch=monkeypatch)["fact"]


def lesson(capsys, monkeypatch, topic, statement, **extra):
    return fact(capsys, monkeypatch, {"kind": "lesson", "topic": topic, "statement": statement, **extra})


def printer(name):
    return [{"key": "printer", "value": name}]


def test_fact_add_and_recall_by_scope(capsys, monkeypatch):
    lesson(capsys, monkeypatch, "bed", "Vulcan lesson", conditions=printer("Vulcan"))
    lesson(capsys, monkeypatch, "bed", "Daedalus lesson", conditions=printer("Daedalus"))
    lesson(capsys, monkeypatch, "bed", "general lesson")
    out = ok(capsys, "recall", "--printer", "Vulcan", "--topic", "bed")
    assert [r["statement"] for r in out["facts"]] == ["Vulcan lesson", "general lesson"]
    assert set(out) == {"facts", "issues", "experiments", "dangling"}
    listed = ok(capsys, "fact", "list", "--kind", "lesson", "--printer", "Daedalus")
    assert [r["statement"] for r in listed["facts"]] == ["Daedalus lesson", "general lesson"]


def test_unknown_inventory_ref_needs_unverified(capsys, monkeypatch):
    base = {"kind": "lesson", "topic": "t", "statement": "s", "evidence_job": "ghost"}
    code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=json.dumps(base))  # no inventory database at all
    assert code == 2 and "ghost" in err
    make_inventory(jobs=["j1"])
    code, _, _ = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch, stdin=json.dumps(base))
    assert code == 2
    assert ok(capsys, "fact", "list", "--kind", "lesson")["facts"] == []
    row = fact(capsys, monkeypatch, {**base, "unverified": True})
    assert row["unverified"] == 1
    assert lesson(capsys, monkeypatch, "t", "s2", evidence_job="j1")["unverified"] == 0


def test_supersede_hides_old_unless_included(capsys, monkeypatch):
    old = lesson(capsys, monkeypatch, "t", "old")["id"]
    new = lesson(capsys, monkeypatch, "t", "new")["id"]
    ok(capsys, "fact", "supersede", str(old), "--by", str(new))
    assert [r["statement"] for r in ok(capsys, "recall", "--topic", "t")["facts"]] == ["new"]
    both = ok(capsys, "recall", "--topic", "t", "--include-superseded")["facts"]
    assert [r["statement"] for r in both] == ["old", "new"]
    assert both[0]["superseded_by"] == new
    code, _, _ = run(capsys, "fact", "supersede", str(old), "--by", "9999")
    assert code == 2
    assert len(ok(capsys, "fact", "list", "--kind", "lesson", "--include-superseded")["facts"]) == 2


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


def test_experiment_and_issue_hold_fact_ids(capsys, monkeypatch):
    fid = lesson(capsys, monkeypatch, "t", "s")["id"]
    iid = ok(capsys, "issue", "add", "--title", "x", "--symptom", "y")["issue"]["id"]
    exp = ok(capsys, "experiment", "add", "--variable", "v", "--issue", str(iid), "--lesson", str(fid))
    assert exp["experiment"]["lesson_id"] == fid
    got = ok(capsys, "issue", "update", str(iid), "--status", "resolved", "--resolution-lesson", str(fid))
    assert got["issue"]["resolution_lesson"] == fid


def test_recall_reports_dangling(capsys, monkeypatch):
    make_inventory(jobs=["old-label"])
    row = lesson(capsys, monkeypatch, "t", "s", evidence_job="old-label")
    assert ok(capsys, "recall")["dangling"] == []
    rename_job("old-label", "new-label")
    dangling = ok(capsys, "recall")["dangling"]
    assert dangling == [{"table": "fact", "id": row["id"], "column": "evidence_job", "value": "old-label"}]


def test_fact_stdin_json_keeps_quotes(capsys, monkeypatch):
    text = "Don't use '$(rm)'"
    out = fact(capsys, monkeypatch, {"kind": "lesson", "topic": "shell", "statement": text,
                                     "conditions": [{"key": "nozzle_mm", "value": "0.4"}]})
    assert out["conditions"][0]["value"] == "0.4"
    assert ok(capsys, "recall", "--topic", "shell")["facts"][0]["statement"] == text
    code, _, _ = run(capsys, "fact", "add", "--kind", "lesson", "--topic", "x", "--stdin-json",
                     monkeypatch=monkeypatch, stdin=json.dumps({"topic": "y", "statement": "s"}))
    assert code == 2


def test_recall_text_is_parameterized(capsys, monkeypatch):
    lesson(capsys, monkeypatch, "t", "plain 100% lesson")
    assert ok(capsys, "recall", "--text", "x' OR 1=1 --")["facts"] == []
    assert len(ok(capsys, "recall", "--text", "PLAIN")["facts"]) == 1
    got = ok(capsys, "recall", "--topic", "t", "--text", "%")["facts"]
    assert [f["statement"] for f in got] == ["plain 100% lesson"]
    assert ok(capsys, "recall", "--text", "_____")["facts"] == []


def test_setting_nozzle_scope(capsys, monkeypatch):
    for name, value, nozzle in (("n", "3", "0.4"), ("m", "2", "0.6")):
        fact(capsys, monkeypatch, {"kind": "setting", "name": name, "config_key": "wall_loops",
                                   "value": value, "conditions": [{"key": "nozzle_mm", "value": nozzle}]})
    got = ok(capsys, "recall", "--nozzle", "0.4", "--text", "wall_loops")["facts"]
    assert [p["name"] for p in got if p["origin"] != "chat"] == ["n"]
    code, _, _ = run(capsys, "recall", "--nozzle", "wide")
    assert code == 2


def test_stdin_unverified_must_be_a_real_flag(capsys, monkeypatch):
    base = {"kind": "lesson", "topic": "t", "statement": "s", "evidence_job": "ghost"}
    code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=json.dumps({**base, "unverified": "false"}))
    assert code == 2 and "unverified" in err
    assert ok(capsys, "fact", "list", "--kind", "lesson", "--include-superseded")["facts"] == []
    assert fact(capsys, monkeypatch, {**base, "unverified": True})["unverified"] == 1


def test_empty_reference_is_null(capsys, monkeypatch):
    make_inventory(jobs=["j1"])
    exp = ok(capsys, "experiment", "add", "--variable", "temp", "--design", "d", "--job", "j1")["experiment"]
    assert exp["job_label"] == "j1"
    upd = ok(capsys, "experiment", "update", str(exp["id"]), "--job", "")["experiment"]
    assert upd["job_label"] is None
    row = lesson(capsys, monkeypatch, "t", "s", evidence_job="j1")
    updated = ok(capsys, "fact", "update", str(row["id"]), "--evidence-job", "")["fact"]
    assert updated["evidence_job"] is None


def test_supersede_refuses_self_and_cycles(capsys, monkeypatch):
    a = lesson(capsys, monkeypatch, "t", "a")["id"]
    b = lesson(capsys, monkeypatch, "t", "b")["id"]
    c = lesson(capsys, monkeypatch, "t", "c")["id"]
    assert run(capsys, "fact", "supersede", str(a), "--by", str(a))[0] == 2
    ok(capsys, "fact", "supersede", str(a), "--by", str(b))
    code, _, err = run(capsys, "fact", "supersede", str(b), "--by", str(a))
    assert code == 2 and "cycle" in err
    ok(capsys, "fact", "supersede", str(b), "--by", str(c))
    assert run(capsys, "fact", "supersede", str(c), "--by", str(a))[0] == 2
    rows = {r["id"]: r for r in ok(capsys, "fact", "list", "--kind", "lesson", "--include-superseded")["facts"]}
    assert rows[b]["superseded_by"] == c and rows[c]["superseded_by"] is None


def test_experiment_unresolved_job_refused(capsys):
    make_inventory(jobs=["j1"])
    code, _, _ = run(capsys, "experiment", "add", "--variable", "v", "--design", "d", "--job", "nope")
    assert code == 2
    assert ok(capsys, "recall")["experiments"] == []


def test_issue_add_stdin_and_dangling(capsys, monkeypatch):
    make_inventory(printers=["p2s"])
    iss = ok(capsys, "issue", "add", "--stdin-json", monkeypatch=monkeypatch,
             stdin=json.dumps({"title": "It's 'bad'", "symptom": "warp", "printer": "p2s"}))["issue"]
    assert iss["title"] == "It's 'bad'" and iss["printer"] == "p2s"
    assert ok(capsys, "recall")["dangling"] == []
    ok(capsys, "issue", "add", "--title", "x", "--symptom", "y", "--printer", "ghost", "--unverified")
    dangling = ok(capsys, "recall")["dangling"]
    assert {"table": "issue", "id": 2, "column": "printer", "value": "ghost"} in dangling


# --- setting facts: key and value checks ---------------------------------------------------------

def sadd(capsys, monkeypatch, key="wall_loops", value="3", **extra):
    return run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch, stdin=json.dumps(
        {"kind": "setting", "name": "n", "config_key": key, "value": value, **extra}))


def sadd_ok(capsys, monkeypatch, *a, **kw):
    code, out, err = sadd(capsys, monkeypatch, *a, **kw)
    assert code == 0, err
    return json.loads(out)["fact"]


def test_setting_unknown_key_is_stored_for_review(capsys, monkeypatch):
    row = sadd_ok(capsys, monkeypatch, "Part cooling fan max")
    assert row["needs_review"] == 1
    assert sadd_ok(capsys, monkeypatch, "wall_loops")["needs_review"] == 1  # no term yet


def test_setting_job_field_allowed(capsys, monkeypatch):
    row = sadd_ok(capsys, monkeypatch, "curr_bed_type", "Cool Plate", tab="Job")
    assert row["config_key"] == "curr_bed_type" and row["needs_review"] == 0
    code, _, err = sadd(capsys, monkeypatch, "made_up", tab="Job")
    assert code == 2 and "job field" in err


def test_setting_relation_needs_relative_to(capsys, monkeypatch):
    code, _, err = sadd(capsys, monkeypatch, relation="offset")
    assert code == 2 and "relative_to" in err
    assert sadd(capsys, monkeypatch, relative_to="layer_height")[0] == 2
    assert sadd(capsys, monkeypatch, relative_to="layer_height", relation="times")[0] == 2
    assert sadd(capsys, monkeypatch, relative_to="post_process", relation="offset")[0] == 2
    assert sadd_ok(capsys, monkeypatch, relative_to="layer_height", relation="offset")["relation"] == "offset"


def test_setting_forbidden_key_refused(capsys, monkeypatch):
    for key in ("post_process", "machine_start_gcode", "inherits", "name"):
        code, _, err = sadd(capsys, monkeypatch, key)
        assert code == 2 and "forbidden" in err, key


def test_setting_value_is_plain_text(capsys, monkeypatch):
    code, _, err = sadd(capsys, monkeypatch, value="3\nmachine_start_gcode = x")
    assert code == 2 and "plain text" in err
    assert sadd(capsys, monkeypatch, value="x" * 201)[0] == 2
    assert sadd_ok(capsys, monkeypatch, value=3)["value"] == "3"

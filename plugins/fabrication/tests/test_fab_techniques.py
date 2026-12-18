import io
import json
import sys

import fab
import fab_db
import fab_slice
from test_fab_facts_match import project


def run(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = run(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 0, err
    return json.loads(out)


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute(statement, params)]
    finally:
        conn.close()


TECHNIQUE = {"name": "interface-swap", "description": "PETG interface under PLA", "caveats": "slow",
             "conditions": [{"key": "toolheads", "value": "one"},
                            {"key": "material", "role": "model", "value": "PLA"},
                            {"key": "material", "role": "support_interface", "value": "PETG"}]}


def add_technique(capsys, monkeypatch, data=None):
    return ok(capsys, monkeypatch, "technique", "add", "--stdin-json", stdin=data or TECHNIQUE)


def test_technique_detected_from_context(capsys, monkeypatch):
    add_technique(capsys, monkeypatch)
    conn = fab_db.connect()
    try:
        techniques = [dict(r) for r in conn.execute("SELECT * FROM technique")]
        conds = {}
        for r in conn.execute("SELECT * FROM technique_condition"):
            conds.setdefault(r["technique_id"], []).append(dict(r))
    finally:
        conn.close()
    vulcan = fab_slice.job_context(project(), "Vulcan", set(), set())
    daedalus = fab_slice.job_context(project("Bambu Lab H3C"), "Daedalus", set(), set())
    assert [t["name"] for t in fab_slice.candidate_techniques(techniques, conds, vulcan)] == ["interface-swap"]
    assert fab_slice.candidate_techniques(techniques, conds, daedalus) == []


def test_technique_add_refuses_unknown_key_and_is_one_undo(capsys, monkeypatch):
    bad = {**TECHNIQUE, "conditions": [{"key": "colour", "value": "red"}]}
    code, _, err = run(capsys, monkeypatch, "technique", "add", "--stdin-json", stdin=bad)
    assert code == 2 and "colour" in err
    assert sql("SELECT id FROM technique") == []
    add_technique(capsys, monkeypatch)
    assert len(sql("SELECT id FROM technique_condition")) == 3
    ok(capsys, monkeypatch, "undo")
    assert sql("SELECT id FROM technique") == [] and sql("SELECT id FROM technique_condition") == []


def test_technique_show_lists_facts(capsys, monkeypatch):
    add_technique(capsys, monkeypatch)
    tech = [{"key": "technique", "value": "interface-swap"}]
    ok(capsys, monkeypatch, "fact", "add", "--stdin-json", stdin={
        "kind": "setting", "name": "n", "config_key": "wall_loops", "value": "3", "conditions": tech})
    ok(capsys, monkeypatch, "fact", "add", "--stdin-json", stdin={
        "kind": "lesson", "topic": "adhesion", "statement": "stays put", "conditions": tech})
    ok(capsys, monkeypatch, "fact", "add", "--stdin-json", stdin={
        "kind": "lesson", "topic": "other", "statement": "unrelated"})
    got = ok(capsys, monkeypatch, "technique", "show", "interface-swap")["technique"]
    assert got["name"] == "interface-swap" and got["caveats"] == "slow"
    assert len(got["conditions"]) == 3
    assert [f["config_key"] for f in got["settings"]] == ["wall_loops"]
    assert [f["topic"] for f in got["lessons"]] == ["adhesion"]
    code, _, err = run(capsys, monkeypatch, "technique", "show", "nope")
    assert code == 2 and "nope" in err


def test_technique_list(capsys, monkeypatch):
    add_technique(capsys, monkeypatch)
    got = ok(capsys, monkeypatch, "technique", "list")["techniques"]
    assert [t["name"] for t in got] == ["interface-swap"]

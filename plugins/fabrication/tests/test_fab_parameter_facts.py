"""Parameter facts: the assembly condition, the picker and the keeps-out-of-slices rules."""
import io
import json
import sys

import pytest

import fab
import fab_db
import fab_slice


def run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv, **kw):
    code, out, err = run(capsys, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def param(name="gap", value="0.3", unit="mm", assembly="snap-hinge", extra=(), **more):
    conds = [{"key": "assembly", "value": assembly}] if assembly else []
    conds += list(extra)
    return {"kind": "parameter", "config_key": name, "value": value, "unit": unit,
            "conditions": conds, **more}


def add(capsys, monkeypatch, data):
    return ok(capsys, "fact", "add", "--stdin-json", stdin=data, monkeypatch=monkeypatch)["fact"]


def printer(name):
    return {"key": "printer", "value": name}


def material(name):
    return {"key": "material", "value": name}


@pytest.fixture
def conn():
    c = fab_db.connect()
    yield c
    c.close()


def test_add_parameter_fact(capsys, monkeypatch):
    row = add(capsys, monkeypatch, param())
    assert row["kind"] == "parameter" and row["needs_review"] == 0 and row["value"] == "0.3"
    assert [(c["key"], c["value"]) for c in row["conditions"]] == [("assembly", "snap-hinge")]
    for bad in (param(value="abc"), param(value="nan"), param(assembly=None),
                param(unit="furlong"), param(name="Bad Name"), param(assembly="Not A Slug"),
                param(extra=[{"key": "assembly", "value": "other-one"}]),
                param(name="post_process")):
        code, _, _ = run(capsys, "fact", "add", "--stdin-json", stdin=bad, monkeypatch=monkeypatch)
        assert code == 2, bad
    code, _, _ = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=param(extra=[]) | {"conditions": [
                         {"key": "assembly", "role": "body", "value": "snap-hinge"}]})
    assert code == 2


def test_parameter_never_in_slice_rows(capsys, monkeypatch, conn):
    add(capsys, monkeypatch, param(when_set="before_slice", tab="Quality"))
    facts, conds = fab._fact_rows(conn)
    assert all(f["kind"] == "setting" for f in facts)
    row = dict(conn.execute("SELECT * FROM fact WHERE kind = 'parameter'").fetchone())
    row["when_set"] = "before_slice"
    matched, skipped = fab_slice.match_facts([row], {}, {})
    assert matched == [] and skipped == []


def test_feedback_excludes_parameters(capsys, monkeypatch):
    add(capsys, monkeypatch, param())
    add(capsys, monkeypatch, {"kind": "lesson", "topic": "adhesion", "statement": "clean it"})
    out = ok(capsys, "feedback", "--since", "2000-01-01")
    text = json.dumps(out)
    assert "snap-hinge" not in text and "gap" not in text.replace("adhesion", "")
    assert "adhesion" in text


def test_recall_assembly_filter(capsys, monkeypatch):
    add(capsys, monkeypatch, param(value="0.3", extra=[printer("Vulcan"), material("PLA")]))
    add(capsys, monkeypatch, param(value="0.5", extra=[printer("Daedalus"), material("PLA")]))
    add(capsys, monkeypatch, param(value="0.9", assembly="other-part", extra=[printer("Vulcan")]))
    ok(capsys, "issue", "add", "--title", "gap too tight", "--symptom", "snap-hinge binds")
    out = ok(capsys, "recall", "--assembly", "snap-hinge", "--printer", "P2S", "--material", "PLA")
    assert [f["value"] for f in out["facts"]] == ["0.3"]
    assert out["issues"] == [] and out["experiments"] == []
    listed = ok(capsys, "fact", "list", "--assembly", "snap-hinge", "--kind", "parameter")
    assert sorted(f["value"] for f in listed["facts"]) == ["0.3", "0.5"]
    by_kind = ok(capsys, "recall", "--kind", "parameter")
    assert by_kind["issues"] == [] and len(by_kind["facts"]) == 3
    code, _, _ = run(capsys, "recall", "--kind", "bogus")
    assert code == 2


def test_parameter_values_specific_wins(capsys, monkeypatch, conn):
    plain = add(capsys, monkeypatch, param(value="0.3", extra=[printer("Vulcan")]))
    best = add(capsys, monkeypatch, param(value="0.25", extra=[printer("Vulcan"), material("PLA")]))
    add(capsys, monkeypatch, param(name="angle", value="45", unit="deg"))
    conn.execute("INSERT INTO job_context (id, design_id, job_label) VALUES (1, NULL, 'a')")
    conn.execute("INSERT INTO evidence (job_context_id, fact_id, direction) VALUES (1, ?, 'supports')",
                 (best["id"],))
    conn.execute("INSERT INTO job_context (id, design_id, job_label) VALUES (2, NULL, 'b')")
    conn.execute("INSERT INTO evidence (job_context_id, fact_id, direction) VALUES (2, ?, 'contradicts')",
                 (best["id"],))
    conn.commit()
    got = fab.parameter_values(conn, "snap-hinge", "P2S", "PLA", None)
    assert got["gap"] == {"value": "0.25", "fact": best["id"], "maturity": "observation", "jobs": 1}
    assert got["angle"]["value"] == "45"
    petg = fab.parameter_values(conn, "snap-hinge", "Vulcan", "PETG", 0.4)
    assert petg["gap"]["fact"] == plain["id"] and petg["gap"]["jobs"] == 0


def test_parameter_values_conflict(capsys, monkeypatch, conn):
    a = add(capsys, monkeypatch, param(value="0.3", extra=[printer("Vulcan")]))
    b = add(capsys, monkeypatch, param(value="0.4", extra=[printer("Vulcan")]))
    with pytest.raises(fab.FabError) as exc:
        fab.parameter_values(conn, "snap-hinge", "Vulcan", None, None)
    msg = str(exc.value)
    assert "parameter gap" in msg and str(a["id"]) in msg and str(b["id"]) in msg


def test_parameter_values_unmatched_printer(capsys, monkeypatch, conn):
    add(capsys, monkeypatch, param(extra=[printer("Daedalus")]))
    assert fab.parameter_values(conn, "snap-hinge", "Vulcan", None, None) == {}
    assert fab.parameter_values(conn, "snap-hinge", None, None, None) == {}
    assert fab.parameter_values(conn, "other-part", "Daedalus", None, None) == {}

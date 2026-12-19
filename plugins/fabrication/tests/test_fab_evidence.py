"""Job outcome, the after-print check, evidence and promotion (task 8)."""
import io
import json
import sys

import pytest

import fab
import fab_db

DID = "2026-12-17-test-grinch"


def cli(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(
            stdin if isinstance(stdin, str) else json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = cli(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 0, err
    return json.loads(out)


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute(statement, params)]
    finally:
        conn.close()


def run(statement, params=()):
    conn = fab_db.connect()
    cur = conn.execute(statement, params)
    conn.commit()
    last = cur.lastrowid
    conn.close()
    return last


def add_fact(maturity="observation", key="support_top_z_distance", level_changed_at=None):
    fid = run("INSERT INTO fact (kind, config_key, value, maturity, level_changed_at) "
              "VALUES ('setting', ?, '0.16', ?, ?)", (key, maturity, level_changed_at or "2000-01-01T00:00:00"))
    return fid


def add_job(job, printer="Vulcan", status="sent", facts=()):
    ctx = run("INSERT INTO job_context (design_id, job_label, printer, status, source) "
              "VALUES (?,?,?,?, 'file')", (DID, job, printer, status))
    for f in facts:
        run("INSERT INTO job_fact (job_context_id, fact_id, value_applied) VALUES (?,?,'0.16')", (ctx, f))
    return ctx


def evidence(capsys, monkeypatch, job, fact, direction="supports", note="held"):
    return cli(capsys, monkeypatch, "evidence", "add", "--stdin-json", stdin=[
        {"job": job, "design": DID, "fact": fact, "direction": direction, "note": note}])


def support(capsys, monkeypatch, job, fact, printer="Vulcan"):
    add_job(job, printer, facts=[fact])
    code, out, err = evidence(capsys, monkeypatch, job, fact)
    assert code == 0, err
    return json.loads(out)


def maturity(fact):
    return sql("SELECT maturity FROM fact WHERE id=?", (fact,))[0]["maturity"]


def test_outcome_is_recorded(capsys, monkeypatch):
    add_job("J1")
    ok(capsys, monkeypatch, "job", "outcome", "--design", DID, "--job", "J1",
       "--outcome", "succeeded_with_fixes", "--note", "needed a brim")
    row = sql("SELECT outcome, outcome_note FROM job_context WHERE job_label='J1'")[0]
    assert row == {"outcome": "succeeded_with_fixes", "outcome_note": "needed a brim"}
    code, _, err = cli(capsys, monkeypatch, "job", "outcome", "--design", DID, "--job", "J1",
                       "--outcome", "great", "--note", "x")
    assert code == 2 and "outcome" in err


def test_check_returns_three_least_mature(capsys, monkeypatch):
    f_best = add_fact("best_practice")
    f_val = add_fact("validated")
    f_obs_a = add_fact("observation")
    f_obs_b = add_fact("observation")
    f_hyp = add_fact("hypothesis")
    add_job("J0", facts=[f_obs_a])
    run("INSERT INTO evidence (job_context_id, fact_id, direction, printer) "
        "SELECT id, ?, 'supports', 'Vulcan' FROM job_context", (f_obs_a,))
    add_job("J1", facts=[f_best, f_val, f_obs_a, f_obs_b, f_hyp])
    got = ok(capsys, monkeypatch, "job", "check", "--design", DID, "--job", "J1")
    assert [f["fact"] for f in got["facts"]] == [f_obs_b, f_obs_a, f_hyp]
    assert len(got["facts"]) == 3


def test_three_supports_promote(capsys, monkeypatch):
    fact = add_fact("observation")
    assert "promoted" not in support(capsys, monkeypatch, "J1", fact)
    assert "promoted" not in support(capsys, monkeypatch, "J2", fact)
    out = support(capsys, monkeypatch, "J3", fact)
    assert out["results"][0]["promoted"] == {"fact": fact, "from": "observation", "to": "hypothesis"}
    assert maturity(fact) == "hypothesis"
    assert sql("SELECT level_changed_at FROM fact WHERE id=?", (fact,))[0]["level_changed_at"] > "2001"


def test_supports_on_two_printers_do_not_promote(capsys, monkeypatch):
    fact = add_fact("observation")
    support(capsys, monkeypatch, "J1", fact, "Vulcan")
    support(capsys, monkeypatch, "J2", fact, "Vulcan")
    out = support(capsys, monkeypatch, "J3", fact, "Daedalus")
    assert "promoted" not in out["results"][0]
    assert maturity(fact) == "observation"


def test_count_restarts_after_promotion(capsys, monkeypatch):
    fact = add_fact("observation")
    for j in ("J1", "J2", "J3"):
        support(capsys, monkeypatch, j, fact)
    assert maturity(fact) == "hypothesis"
    assert "promoted" not in support(capsys, monkeypatch, "J4", fact)["results"][0]
    assert "promoted" not in support(capsys, monkeypatch, "J5", fact)["results"][0]
    assert maturity(fact) == "hypothesis"
    out = support(capsys, monkeypatch, "J6", fact)
    assert out["results"][0]["promoted"]["to"] == "correlation"


def test_best_practice_is_never_raised(capsys, monkeypatch):
    fact = add_fact("best_practice")
    for j in ("J1", "J2", "J3", "J4"):
        out = support(capsys, monkeypatch, j, fact)
        assert "promoted" not in out["results"][0]
    assert maturity(fact) == "best_practice"


def test_contradiction_opens_issue_and_keeps_level(capsys, monkeypatch):
    fact = add_fact("validated")
    add_job("J1", facts=[fact])
    code, out, err = evidence(capsys, monkeypatch, "J1", fact, "contradicts", "stringing returned")
    assert code == 0, err
    res = json.loads(out)["results"][0]
    issue = sql("SELECT * FROM issue WHERE id=?", (res["issue"],))[0]
    assert issue["status"] == "open"
    assert issue["title"] == f"Fact {fact} contradicted by J1"
    assert maturity(fact) == "validated"
    assert sql("SELECT direction FROM evidence")[0]["direction"] == "contradicts"


def test_promotion_and_issue_undo_with_the_evidence(capsys, monkeypatch):
    fact = add_fact("observation")
    support(capsys, monkeypatch, "J1", fact)
    support(capsys, monkeypatch, "J2", fact)
    support(capsys, monkeypatch, "J3", fact)
    ok(capsys, monkeypatch, "undo")
    assert maturity(fact) == "observation"
    assert len(sql("SELECT id FROM evidence")) == 2
    add_job("J9", facts=[fact])
    evidence(capsys, monkeypatch, "J9", fact, "contradicts")
    assert len(sql("SELECT id FROM issue")) == 1
    ok(capsys, monkeypatch, "undo")
    assert sql("SELECT id FROM issue") == []
    assert len(sql("SELECT id FROM evidence")) == 2


def test_one_evidence_per_job_and_fact(capsys, monkeypatch):
    fact = add_fact("observation")
    support(capsys, monkeypatch, "J1", fact)
    code, _, err = evidence(capsys, monkeypatch, "J1", fact)
    assert code == 2 and "already" in err
    assert len(sql("SELECT id FROM evidence")) == 1


def test_evidence_refused_for_unapplied_fact(capsys, monkeypatch):
    fact = add_fact("observation")
    other = add_fact("observation", key="top_shell_layers")
    add_job("J1", facts=[other])
    code, _, err = evidence(capsys, monkeypatch, "J1", fact)
    assert code == 2 and "not applied" in err
    assert sql("SELECT id FROM evidence") == []


def test_evidence_refused_before_sent(capsys, monkeypatch):
    fact = add_fact("observation")
    add_job("J1", status="opened", facts=[fact])
    code, _, err = evidence(capsys, monkeypatch, "J1", fact)
    assert code == 2 and "sent" in err
    assert sql("SELECT id FROM evidence") == []


def test_bad_batch_writes_nothing(capsys, monkeypatch):
    fact = add_fact("observation")
    add_job("J1", facts=[fact])
    code, _, err = cli(capsys, monkeypatch, "evidence", "add", "--stdin-json", stdin=[
        {"job": "J1", "design": DID, "fact": fact, "direction": "supports"},
        {"job": "J1", "design": DID, "fact": fact, "direction": "sideways"}])
    assert code == 2
    assert sql("SELECT id FROM evidence") == []

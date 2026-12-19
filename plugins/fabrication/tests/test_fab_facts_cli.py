import io
import json
import sys

import pytest

import fab
import fab_db


def run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin if isinstance(stdin, str) else json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv, **kw):
    code, out, err = run(capsys, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def add(capsys, monkeypatch, data):
    return ok(capsys, "fact", "add", "--stdin-json", stdin=data, monkeypatch=monkeypatch)


def setting(key="wall_loops", value="3", **extra):
    return {"kind": "setting", "name": "n", "config_key": key, "value": value, **extra}


def lesson(topic="adhesion", statement="stays put", **extra):
    return {"kind": "lesson", "topic": topic, "statement": statement, **extra}


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute(statement, params)]
    finally:
        conn.close()


def confirm_term(capsys, monkeypatch, key, label="Walls"):
    ok(capsys, "term", "add", "--stdin-json", monkeypatch=monkeypatch,
       stdin={"config_key": key, "label": label, "tab": "Strength", "section": "Walls",
              "confirmed_by": "matt"})


# --- add --------------------------------------------------------------------------------------

def test_fact_add_refuses_forbidden_key(capsys, monkeypatch):
    for key in ("machine_start_gcode", "post_process", "filename_format"):
        code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                           stdin=setting(key))
        assert code == 2 and "forbidden" in err
    code, _, _ = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=setting(relative_to="post_process", relation="offset"))
    assert code == 2
    code, _, _ = run(capsys, "fact", "add", "--kind", "setting", "--config-key", "print_host", "--value", "x")
    assert code == 2
    assert sql("SELECT COUNT(*) AS n FROM fact WHERE config_key LIKE '%gcode%'")[0]["n"] == 0


def test_fact_add_allowlist(capsys, monkeypatch):
    for bad in ({"needs_review": 0}, {"level_changed_at": "x"}, {"legacy_id": 1}, {"superseded_by": 2},
                {"label": "x"}, {"maturity": "validated"}, {"maturity": "best_practice"}):
        code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                           stdin=lesson(**bad))
        assert code == 2, bad
        assert next(iter(bad)) in err or "maturity" in err
    row = add(capsys, monkeypatch, lesson(maturity="hypothesis", evidence_text="saw it",
                                          unverified=True))["fact"]
    assert row["maturity"] == "hypothesis" and row["evidence_text"] == "saw it"
    assert add(capsys, monkeypatch, lesson("t", "s2"))["fact"]["maturity"] == "observation"


def test_fact_add_with_conditions_round_trip(capsys, monkeypatch):
    conds = [{"key": "printer", "value": "Vulcan"}, {"key": "nozzle_mm", "value": "0.4"},
             {"key": "material", "role": "support_interface", "value": "PETG"}]
    out = add(capsys, monkeypatch, lesson(conditions=conds))["fact"]
    assert [(c["key"], c["role"], c["value"]) for c in out["conditions"]] == [
        ("printer", None, "Vulcan"), ("nozzle_mm", None, "0.4"), ("material", "support_interface", "PETG")]
    shown = ok(capsys, "fact", "show", str(out["id"]))["fact"]
    assert shown["conditions"] == out["conditions"]
    assert shown["evidence"] == {"supports": 0, "contradicts": 0}
    assert ok(capsys, "undo")
    assert sql("SELECT COUNT(*) AS n FROM fact_condition WHERE fact_id=?", (out["id"],))[0]["n"] == 0
    assert sql("SELECT COUNT(*) AS n FROM fact WHERE id=?", (out["id"],))[0]["n"] == 0


def test_fact_add_refuses_bad_conditions(capsys, monkeypatch):
    for bad in ([{"key": "colour", "value": "red"}], [{"key": "printer", "value": "Ghost"}],
                [{"key": "material", "role": "wheel", "value": "PETG"}], [{"key": "job", "value": "sometimes"}],
                [{"key": "nozzle_mm", "value": "wide"}], ["printer"], [{"key": "printer"}]):
        code, _, _ = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                         stdin=lesson(conditions=bad))
        assert code == 2, bad


def test_unknown_term_needs_review(capsys, monkeypatch):
    out = add(capsys, monkeypatch, setting("wall_loops"))
    assert out["term"] == "unconfirmed" and out["fact"]["needs_review"] == 1
    confirm_term(capsys, monkeypatch, "sparse_infill_density", "Sparse infill density")
    out = add(capsys, monkeypatch, setting("sparse_infill_density", "20%"))
    assert out["fact"]["needs_review"] == 0 and "term" not in out
    out = add(capsys, monkeypatch, setting("Walls"))  # a screen label is not a key
    assert out["fact"]["needs_review"] == 1 and out["term"] == "unconfirmed"
    assert add(capsys, monkeypatch, lesson())["fact"]["needs_review"] == 0


def test_fact_add_cli_options(capsys):
    row = ok(capsys, "fact", "add", "--kind", "lesson", "--topic", "t", "--statement", "s",
             "--origin", "personal_test")["fact"]
    assert row["origin"] == "personal_test" and row["kind"] == "lesson" and row["level_changed_at"]
    code, _, err = run(capsys, "fact", "add", "--kind", "lesson", "--topic", "t")
    assert code == 2 and "statement" in err
    code, _, _ = run(capsys, "fact", "add", "--kind", "lesson", "--topic", "t", "--statement", "s",
                     "--origin", "made_up")
    assert code == 2


# --- update -----------------------------------------------------------------------------------

def test_update_refuses_maturity_and_review_flag(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, lesson())["fact"]["id"]
    for bad in ({"maturity": "validated"}, {"needs_review": 0}, {"kind": "setting"},
                {"superseded_by": 1}, {"level_changed_at": "2020-01-01"}, {"legacy_table": "preset"}):
        code, _, err = run(capsys, "fact", "update", str(fid), "--stdin-json", monkeypatch=monkeypatch,
                           stdin=bad)
        assert code == 2 and next(iter(bad)) in err
    code, _, _ = run(capsys, "fact", "update", str(fid), "--maturity", "validated")
    assert code == 2
    got = ok(capsys, "fact", "update", str(fid), "--stdin-json", monkeypatch=monkeypatch,
             stdin={"statement": "better", "conditions": [{"key": "printer", "value": "Daedalus"}]})["fact"]
    assert got["statement"] == "better" and got["conditions"][0]["value"] == "Daedalus"
    assert run(capsys, "fact", "update", str(fid))[0] == 2
    assert run(capsys, "fact", "update", "999", "--notes", "x")[0] == 2


def test_update_key_recomputes_review(capsys, monkeypatch):
    confirm_term(capsys, monkeypatch, "wall_loops")
    fid = add(capsys, monkeypatch, setting("wall_loops"))["fact"]["id"]
    assert ok(capsys, "fact", "show", str(fid))["fact"]["needs_review"] == 0
    got = ok(capsys, "fact", "update", str(fid), "--config-key", "sparse_infill_density")["fact"]
    assert got["needs_review"] == 1
    got = ok(capsys, "fact", "update", str(fid), "--value", "4")["fact"]
    assert got["needs_review"] == 1  # only `fact review --apply` clears it
    code, _, _ = run(capsys, "fact", "update", str(fid), "--config-key", "machine_end_gcode")
    assert code == 2
    assert sql("SELECT config_key FROM fact WHERE id=?", (fid,))[0]["config_key"] == "sparse_infill_density"


# --- review, terms ----------------------------------------------------------------------------

def test_review_apply_clears_flag(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, setting("Walls"))["fact"]["id"]
    other = add(capsys, monkeypatch, lesson())["fact"]["id"]
    listed = ok(capsys, "fact", "review")["facts"]
    assert [f["id"] for f in listed] == [fid]
    code, _, _ = run(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=[{"id": fid, "config_key": "post_process"}])
    assert code == 2
    code, _, _ = run(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=[{"id": other}])
    assert code == 2  # not flagged
    code, _, _ = run(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
                     stdin=[{"id": fid, "config_key": "Still A Label"}])
    assert code == 2  # a bad key cannot clear the flag
    assert ok(capsys, "fact", "review")["facts"][0]["id"] == fid
    out = ok(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch, stdin=[
        {"id": fid, "config_key": "wall_loops",
         "conditions": [{"key": "material", "role": "model", "value": "PLA"}]}])
    assert out["facts"][0]["needs_review"] == 0 and out["facts"][0]["config_key"] == "wall_loops"
    assert out["facts"][0]["conditions"][0]["value"] == "PLA"
    assert ok(capsys, "fact", "review")["facts"] == []


def test_review_apply_writes_term(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, setting("Walls"))["fact"]["id"]
    ok(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch, stdin=[
        {"id": fid, "config_key": "wall_loops", "label": "Wall loops", "tab": "Strength",
         "section": "Walls"}])
    term = sql("SELECT * FROM term WHERE config_key='wall_loops'")[0]
    assert (term["label"], term["tab"], term["section"], term["confirmed_by"]) == (
        "Wall loops", "Strength", "Walls", "matt")
    shown = ok(capsys, "fact", "show", str(fid))["fact"]
    assert shown["label"] == "Wall loops" and shown["needs_review"] == 0
    assert add(capsys, monkeypatch, setting("wall_loops", "2"))["fact"]["needs_review"] == 0


def test_review_apply_technique(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, setting("Walls"))["fact"]["id"]
    code, _, err = run(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=[{"id": fid, "config_key": "wall_loops", "technique": "no-such"}])
    assert code == 2 and "no-such" in err
    sql_conn = fab_db.connect()
    fab_db.write(sql_conn, "technique", "insert", {"name": "multicolor-flush"})
    sql_conn.commit()
    sql_conn.close()
    got = ok(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
             stdin=[{"id": fid, "config_key": "wall_loops", "technique": "multicolor-flush"}])
    assert [(c["key"], c["value"]) for c in got["facts"][0]["conditions"]] == [("technique", "multicolor-flush")]


def test_term_commands(capsys, monkeypatch):
    out = ok(capsys, "term", "add", "--stdin-json", monkeypatch=monkeypatch, stdin={
        "config_key": "sparse_infill_density", "label": "Sparse infill density", "tab": "Strength",
        "section": "Infill", "confirmed_by": "matt"})["term"]
    assert out["label"] == "Sparse infill density"
    assert ok(capsys, "term", "lookup", "SPARSE INFILL DENSITY")["terms"][0]["config_key"] == "sparse_infill_density"
    assert ok(capsys, "term", "lookup", "sparse_infill_density")["terms"][0]["label"] == "Sparse infill density"
    assert ok(capsys, "term", "lookup", "nothing")["terms"] == []
    assert [t["config_key"] for t in ok(capsys, "term", "list")["terms"]] == ["sparse_infill_density"]
    for bad in ({"config_key": "machine_start_gcode", "label": "x", "confirmed_by": "matt"},
                {"config_key": "post_process", "label": "x", "confirmed_by": "matt"},
                {"config_key": "Not A Key", "label": "x", "confirmed_by": "matt"},
                {"config_key": "k", "label": "x", "confirmed_by": "me"},
                {"config_key": "k", "confirmed_by": "matt"},
                {"config_key": "k", "label": "x", "confirmed_by": "matt", "extra": 1}):
        assert run(capsys, "term", "add", "--stdin-json", monkeypatch=monkeypatch, stdin=bad)[0] == 2, bad


# --- list, recall, supersede, demote, legacy --------------------------------------------------

def test_list_text_filter_is_literal(capsys, monkeypatch):
    add(capsys, monkeypatch, lesson("a", "plain 100% lesson"))
    add(capsys, monkeypatch, lesson("b", "no percent here"))
    got = ok(capsys, "fact", "list", "--kind", "lesson", "--text", "%")["facts"]
    assert [f["statement"] for f in got] == ["plain 100% lesson"]
    assert ok(capsys, "fact", "list", "--text", "_____")["facts"] == []
    assert ok(capsys, "fact", "list", "--text", "x' OR 1=1 --")["facts"] == []
    assert len(ok(capsys, "fact", "list", "--text", "PLAIN")["facts"]) == 1
    seeded = ok(capsys, "fact", "list", "--text", "%")["facts"]  # seed settings carry a % too
    assert len(seeded) > 1 and all("%" in json.dumps(f) for f in seeded)


def test_list_filters(capsys, monkeypatch):
    a = add(capsys, monkeypatch, lesson("a", "A", conditions=[{"key": "printer", "value": "Vulcan"},
                                                              {"key": "nozzle_mm", "value": "0.4"}]))["fact"]
    b = add(capsys, monkeypatch, lesson("b", "B", conditions=[{"key": "printer", "value": "Daedalus"}]))["fact"]
    c = add(capsys, monkeypatch, lesson("c", "C"))["fact"]
    ids = lambda *argv: {f["id"] for f in ok(capsys, "fact", "list", "--kind", "lesson", *argv)["facts"]}
    assert ids("--printer", "Vulcan") == {a["id"], c["id"]}
    assert ids("--printer", "p2s") == {a["id"], c["id"]}
    assert ids("--nozzle", "0.6") == {b["id"], c["id"]}
    assert ids("--topic", "B") == {b["id"]}
    assert ids("--maturity", "observation") == {a["id"], b["id"], c["id"]}
    assert ids("--maturity", "validated") == set()
    assert ids("--needs-review") == set()
    assert run(capsys, "fact", "list", "--maturity", "gold")[0] == 2
    assert run(capsys, "fact", "list", "--nozzle", "wide")[0] == 2
    assert run(capsys, "fact", "list", "--role", "wheel")[0] == 2


def test_filament_filter_keeps_general_facts(capsys, monkeypatch):
    general = add(capsys, monkeypatch, lesson("g", "general"))["fact"]["id"]
    mine = add(capsys, monkeypatch, lesson("m", "mine", conditions=[
        {"key": "filament", "value": "pla-basic"}]))["fact"]["id"]
    other = add(capsys, monkeypatch, lesson("o", "other", conditions=[
        {"key": "filament", "value": "petg-hf"}]))["fact"]["id"]
    for argv in (("fact", "list", "--kind", "lesson"), ("recall",)):
        got = {f["id"] for f in ok(capsys, *argv, "--filament", "pla-basic")["facts"]}
        assert general in got and mine in got and other not in got


def test_recall_by_role(capsys, monkeypatch):
    sup = add(capsys, monkeypatch, lesson("support", "PETG interface", conditions=[
        {"key": "material", "role": "support_interface", "value": "PETG"}]))["fact"]["id"]
    model = add(capsys, monkeypatch, lesson("model", "PETG model", conditions=[
        {"key": "material", "role": "model", "value": "PETG"}]))["fact"]["id"]
    out = ok(capsys, "recall", "--material", "PETG", "--role", "support_interface")
    assert [f["id"] for f in out["facts"]] == [sup]
    petg = {f["id"] for f in ok(capsys, "recall", "--material", "petg")["facts"]}
    assert {sup, model} <= petg  # general facts (no material condition) are kept too
    assert [f["id"] for f in ok(capsys, "recall", "--role", "model")["facts"]] == [model]
    other = add(capsys, monkeypatch, lesson("pla", "PLA only", conditions=[
        {"key": "material", "role": "model", "value": "PLA"}]))["fact"]["id"]
    assert other not in {f["id"] for f in ok(capsys, "recall", "--material", "petg")["facts"]}
    fact = out["facts"][0]
    assert fact["maturity"] == "observation" and "origin" in fact
    assert fact["evidence"] == {"supports": 0, "contradicts": 0}
    assert set(out) == {"facts", "issues", "experiments", "dangling"}


def test_fact_supersede_and_demote(capsys, monkeypatch):
    old = add(capsys, monkeypatch, lesson("t", "old"))["fact"]["id"]
    new = add(capsys, monkeypatch, lesson("t", "new"))["fact"]["id"]
    assert run(capsys, "fact", "supersede", str(old), "--by", str(old))[0] == 2
    ok(capsys, "fact", "supersede", str(old), "--by", str(new))
    code, _, err = run(capsys, "fact", "supersede", str(new), "--by", str(old))
    assert code == 2 and "cycle" in err
    assert [f["id"] for f in ok(capsys, "fact", "list", "--topic", "t")["facts"]] == [new]
    both = ok(capsys, "fact", "list", "--topic", "t", "--include-superseded")["facts"]
    assert [f["id"] for f in both] == [old, new]


def test_demote_only_down(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, lesson())["fact"]["id"]
    sql_conn = fab_db.connect()
    fab_db.write(sql_conn, "fact", "update", {"maturity": "correlation"}, fid)
    sql_conn.commit()
    sql_conn.close()
    for level in ("validated", "correlation", "best_practice"):
        code, _, err = run(capsys, "fact", "demote", str(fid), "--to", level, "--note", "n")
        assert code == 2 and "lower" in err
    assert run(capsys, "fact", "demote", str(fid), "--to", "nonsense", "--note", "n")[0] == 2
    assert run(capsys, "fact", "demote", str(fid), "--to", "hypothesis")[0] == 2
    got = ok(capsys, "fact", "demote", str(fid), "--to", "hypothesis", "--note", "failed twice")["fact"]
    assert got["maturity"] == "hypothesis" and "failed twice" in got["notes"]
    assert got["level_changed_at"]


def test_legacy_lookup(capsys):
    conn = fab_db.connect()
    conn.close()
    seeded = sql("SELECT id, legacy_id FROM fact WHERE legacy_table='preset' ORDER BY id LIMIT 1")[0]
    got = ok(capsys, "fact", "legacy", "preset", str(seeded["legacy_id"]))
    assert got["fact_id"] == seeded["id"]
    assert run(capsys, "fact", "legacy", "preset", "99999")[0] == 2
    assert run(capsys, "fact", "legacy", "widget", "1")[0] == 2


def test_inventory_refs(capsys, monkeypatch):
    code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=lesson(evidence_job="ghost-job"))
    assert code == 2 and "ghost-job" in err
    row = add(capsys, monkeypatch, lesson(evidence_job="ghost-job", unverified=True))["fact"]
    assert row["unverified"] == 1
    code, _, err = run(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=lesson(unverified="false"))
    assert code == 2 and "unverified" in err


# --- aliases, export, recall dangling ---------------------------------------------------------

def test_preset_alias_notice(capsys):
    code, out, err = run(capsys, "preset", "add", "--name", "n", "--field", "wall_loops", "--value", "3",
                         "--printer", "p2s")
    assert code == 0, err
    assert json.loads(err.splitlines()[0]) == {"notice": "renamed: use fact add --kind setting"}
    row = json.loads(out)["fact"]
    assert row["kind"] == "setting" and row["config_key"] == "wall_loops"
    assert row["conditions"] == [{"key": "printer", "role": None, "value": "Vulcan"}]
    code, out, err = run(capsys, "lesson", "add", "--topic", "t", "--statement", "s", "--nozzle", "0.4")
    assert code == 0, err
    assert json.loads(err.splitlines()[0])["notice"].startswith("renamed: use fact")
    assert json.loads(out)["fact"]["kind"] == "lesson"
    code, out, err = run(capsys, "lesson", "list")
    assert code == 0 and "renamed" in err and [f["kind"] for f in json.loads(out)["facts"]] == ["lesson"]


def test_export_fact_table(capsys, monkeypatch):
    add(capsys, monkeypatch, lesson("t", "=SUM(1)"))
    code, out, err = run(capsys, "export", "--table", "fact")
    assert code == 0, err
    assert "'=SUM(1)" in out


# --- feedback ---------------------------------------------------------------------------------

def test_feedback_version_2(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, lesson("t", "fresh"))["fact"]["id"]
    out = ok(capsys, "feedback", "--since", "2000-01-01")
    assert out["schema"] == "cta.fabrication.feedback" and out["version"] == 2
    assert "lessons" not in out and "presets" not in out
    assert fid in [f["id"] for f in out["facts"]]
    assert out["counts"]["facts"] >= 1 and "lessons" not in out["counts"]
    assert {"id", "kind", "topic", "statement", "maturity", "origin", "needs_review",
            "updated_at"} <= set(next(f for f in out["facts"] if f["id"] == fid))


@pytest.mark.parametrize("argv", [("fact",), ("term",), ("fact", "legacy")])
def test_groups_need_a_subcommand(capsys, argv):
    assert run(capsys, *argv)[0] == 2


# --- fix round 1 -------------------------------------------------------------------------------

def test_update_evidence_keys(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, lesson())["fact"]["id"]
    code, _, err = run(capsys, "fact", "update", str(fid), "--stdin-json", monkeypatch=monkeypatch,
                       stdin={"evidence_job": "ghost-job"})
    assert code == 2 and "ghost-job" in err
    got = ok(capsys, "fact", "update", str(fid), "--stdin-json", monkeypatch=monkeypatch,
             stdin={"evidence_job": "ghost-job", "unverified": True})["fact"]
    assert got["unverified"] == 1 and got["evidence_job"] == "ghost-job"
    got = ok(capsys, "fact", "update", str(fid), "--stdin-json", monkeypatch=monkeypatch,
             stdin={"evidence_text": "saw it twice"})["fact"]
    assert got["evidence_text"] == "saw it twice"


def test_update_unverified_alone(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, lesson())["fact"]["id"]
    got = ok(capsys, "fact", "update", str(fid), "--unverified")["fact"]
    assert got["unverified"] == 1


def test_review_apply_tab_without_label_needs_term(capsys, monkeypatch):
    fid = add(capsys, monkeypatch, setting("Walls"))["fact"]["id"]
    code, _, err = run(capsys, "fact", "review", "--apply", "--stdin-json", monkeypatch=monkeypatch,
                       stdin=[{"id": fid, "config_key": "wall_loops", "tab": "Strength"}])
    assert code == 2 and "a label is needed to write the term" in err
    assert ok(capsys, "fact", "review")["facts"][0]["id"] == fid

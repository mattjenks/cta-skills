import io
import json

import pytest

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


def add_rule(capsys, slug="glue-cured", **over):
    args = {"slug": slug, "title": "Glue cured", "check_text": "The glue is fully cured",
            "stage": "prep", "max-age": "12", "source": "Owner note"}
    args.update(over)
    argv = ["toy", "rule", "add"]
    for k, v in args.items():
        if v is not None:
            argv += ["--" + k.replace("_", "-"), v]
    return run(capsys, *argv)


def slugs(capsys, *extra):
    return [r["slug"] for r in ok(capsys, "toy", "rule", "list", *extra)["rules"]]


def test_rule_list_shows_11_active_seed_rules(capsys):
    assert len(ok(capsys, "toy", "rule", "list")["rules"]) == 11


def test_rule_add_then_list(capsys):
    code, out, err = add_rule(capsys)
    assert code == 0, err
    rule = json.loads(out)["rule"]
    assert rule["slug"] == "glue-cured" and rule["max_age"] == 12 and rule["stage"] == "prep"
    assert "glue-cured" in slugs(capsys)


@pytest.mark.parametrize("over", [
    {"slug": "points-edges"},
    {"slug": "Glue Cured"},
    {"stage": "other"},
    {"max-age": "18"},
    {"max-age": "x"},
    {"title": None},
    {"title": "   "},
    {"check_text": " "},
    {"source": None},
    {"source": "  "},
])
def test_rule_add_refuses_bad_input(capsys, over):
    code, out, err = add_rule(capsys, **over)
    assert code == 2
    assert len(slugs(capsys)) == 11


def test_rule_retire_hides_from_list_but_not_all(capsys):
    ok(capsys, "toy", "rule", "retire", "tracking-record")
    assert len(slugs(capsys)) == 10
    rules = ok(capsys, "toy", "rule", "list", "--all")["rules"]
    assert len(rules) == 11
    row = next(r for r in rules if r["slug"] == "tracking-record")
    assert row["status"] == "retired" and row["retired_at"]


def test_rule_retire_twice_refused(capsys):
    ok(capsys, "toy", "rule", "retire", "tracking-record")
    assert run(capsys, "toy", "rule", "retire", "tracking-record")[0] == 2
    assert run(capsys, "toy", "rule", "retire", "no-such-rule")[0] == 2


def test_rule_add_is_undoable(capsys):
    add_rule(capsys)
    ok(capsys, "undo")
    assert "glue-cured" not in slugs(capsys)


@pytest.mark.parametrize("key", ["title", "check_text", "source"])
def test_text_keys_must_be_text(capsys, monkeypatch, key):
    data = {"slug": "glue-cured", "title": "Glue cured", "check_text": "Cured", "stage": "prep",
            "max_age": 12, key: 1}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    code, out, err = run(capsys, "toy", "rule", "add", "--stdin-json")
    assert code == 2
    assert "glue-cured" not in slugs(capsys)


# ---- toy check and record

TID = "2026-12-19-test-rattle"


def add_design(capsys, kind="toy", audience=None, age_min=None):
    argv = ["design", "add", "--id", TID, "--title", "Test Rattle", "--kind", kind]
    if audience:
        argv += ["--audience", audience]
    if age_min is not None:
        argv += ["--age-min", str(age_min)]
    ok(capsys, *argv)


def check(capsys, *extra):
    return ok(capsys, "toy", "check", TID, *extra)


def rule_slugs(status):
    return [r["slug"] for r in status["rules"]]


def record(capsys, rule, result, *extra):
    return run(capsys, "toy", "record", TID, rule, "--result", result, *extra)


def test_adult_design_has_no_rules(capsys):
    add_design(capsys, audience="adult")
    st = check(capsys)
    assert st["applies"] is False and st["rules"] == [] and st["open"] == []


def test_toy_without_audience_has_only_age_intent_open(capsys):
    add_design(capsys)
    st = check(capsys)
    assert st["applies"] is True and rule_slugs(st) == ["age-intent"]
    assert st["rules"][0]["result"] == "unanswered" and st["open"] == ["age-intent"]


def test_child_age_5_gets_rules_up_to_its_age(capsys):
    add_design(capsys, audience="child", age_min=5)
    got = rule_slugs(check(capsys))
    assert len(got) == 10 and "small-parts-banned" not in got
    ok(capsys, "design", "update", TID, "--age-min", "9")
    got = rule_slugs(check(capsys))
    for gone in ("small-parts-banned", "small-parts-warning", "points-edges", "printed-edges"):
        assert gone not in got
    assert len(got) == 7


def test_child_without_age_min_gets_every_rule(capsys):
    add_design(capsys, audience="child")
    st = check(capsys)
    assert len(st["rules"]) == 11 and "age-intent" in st["open"]


def test_record_pass_closes_rule(capsys):
    add_design(capsys, audience="child", age_min=5)
    code, out, err = record(capsys, "points-edges", "pass")
    assert code == 0, err
    body = json.loads(out)
    assert body["check"]["result"] == "pass"
    assert "points-edges" not in body["status"]["open"]
    assert "points-edges" not in check(capsys)["open"]


def test_newest_row_wins(capsys):
    add_design(capsys, audience="child", age_min=5)

    def result():
        return next(r for r in check(capsys)["rules"] if r["slug"] == "points-edges")["result"]

    def same_second():
        conn = fab_db.connect()
        conn.execute("UPDATE design_toy_check SET created_at=?", ("2026-12-19T10:00:00",))
        conn.commit()
        conn.close()

    record(capsys, "points-edges", "fail")
    record(capsys, "points-edges", "pass")
    same_second()
    assert result() == "pass"
    record(capsys, "points-edges", "fail")
    same_second()
    assert result() == "fail"


def test_override_needs_a_note(capsys):
    add_design(capsys, audience="child", age_min=5)
    assert record(capsys, "points-edges", "override")[0] == 2
    assert record(capsys, "points-edges", "override", "--note", "   ")[0] == 2
    assert "points-edges" in check(capsys)["open"]
    assert record(capsys, "points-edges", "override", "--note", "Edges are rounded by hand")[0] == 0
    assert "points-edges" not in check(capsys)["open"]


def test_record_refuses_retired_rule_and_rule_that_does_not_apply(capsys):
    add_design(capsys, audience="child", age_min=9)
    assert record(capsys, "points-edges", "pass")[0] == 2
    ok(capsys, "toy", "rule", "retire", "tracking-record")
    assert record(capsys, "tracking-record", "pass")[0] == 2
    assert record(capsys, "no-such-rule", "pass")[0] == 2


def test_record_refuses_unknown_result_and_unknown_design(capsys):
    add_design(capsys, audience="child", age_min=5)
    assert record(capsys, "points-edges", "maybe")[0] == 2
    assert run(capsys, "toy", "record", TID, "points-edges")[0] == 2
    assert run(capsys, "toy", "record", "2026-01-01-nothing", "points-edges", "--result", "pass")[0] == 2
    assert run(capsys, "toy", "check", "2026-01-01-nothing")[0] == 2


def test_age_change_recomputes_open_rules(capsys):
    add_design(capsys, audience="child", age_min=5)
    record(capsys, "points-edges", "fail")
    assert "points-edges" in check(capsys)["open"]
    ok(capsys, "design", "update", TID, "--age-min", "9")
    st = check(capsys)
    assert "points-edges" not in rule_slugs(st) and "points-edges" not in st["open"]


def test_stage_filter(capsys):
    add_design(capsys, audience="child", age_min=5)
    st = check(capsys, "--stage", "closeout")
    assert rule_slugs(st) == ["printed-edges", "tracking-record"]
    assert set(st["open"]) == {"printed-edges", "tracking-record"}
    assert run(capsys, "toy", "check", TID, "--stage", "other")[0] == 2


def test_age_intent_is_computed(capsys):
    add_design(capsys)
    assert "age-intent" in check(capsys)["open"]
    ok(capsys, "design", "update", TID, "--audience", "child")
    assert "age-intent" in check(capsys)["open"]
    ok(capsys, "design", "update", TID, "--age-min", "5")
    st = check(capsys)
    row = next(r for r in st["rules"] if r["slug"] == "age-intent")
    assert row["result"] == "pass" and "age-intent" not in st["open"]
    code, out, err = record(capsys, "age-intent", "pass")
    assert code == 2 and "design update" in err


def test_record_job_must_be_linked(capsys):
    add_design(capsys, audience="child", age_min=5)
    assert record(capsys, "points-edges", "pass", "--job", "job-9")[0] == 2
    ok(capsys, "job", "link", "--design", TID, "--job", "job-9", "--role", "final", "--unverified")
    code, out, err = record(capsys, "points-edges", "pass", "--job", "job-9")
    assert code == 0, err
    row = next(r for r in check(capsys)["rules"] if r["slug"] == "points-edges")
    assert row["job_label"] == "job-9" and row["recorded_at"]


def test_note_must_be_text(capsys, monkeypatch):
    add_design(capsys, audience="child", age_min=5)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"note": 1})))
    assert record(capsys, "points-edges", "pass", "--stdin-json")[0] == 2
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"job": 1})))
    assert record(capsys, "points-edges", "pass", "--stdin-json")[0] == 2
    assert "points-edges" in check(capsys)["open"]


def test_record_is_undoable(capsys):
    add_design(capsys, audience="child", age_min=5)
    record(capsys, "points-edges", "pass")
    ok(capsys, "undo")
    assert "points-edges" in check(capsys)["open"]

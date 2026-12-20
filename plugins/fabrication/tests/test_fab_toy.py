import io
import json

import pytest

import fab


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
            "stage": "prep", "max-age": "12"}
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

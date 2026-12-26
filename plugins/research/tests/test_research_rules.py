"""The suggested rule that travels with an article."""

import json
import sqlite3
from pathlib import Path

import pytest

import research_db
from test_research_add import add, article, rows, run, set_column  # noqa: F401  (fixtures)

NOW = "2026-12-21T06:00:00"
COLUMNS = ("rule_action", "rule_file", "rule_id", "rule_text", "rule_status")
ADD = {"action": "add", "file": "widgets", "id": None, "text": "Name each widget after the job it does."}
CHANGE = {"action": "change", "file": "gadgets", "id": "W4", "text": "Label every gadget before it ships."}


def entry(n, rule=None, **over):
    base = {"title": f"Story {n}", "url": f"https://example.com/p/{n}", **over}
    if rule is not None:
        base["rule"] = rule
    return article(**base)


def stored(row_id=1):
    row = rows()[row_id - 1]
    return tuple(row[name] for name in COLUMNS)


def ok(result):
    code, out, err = result
    assert code == 0, err
    return out


def read_out(run, tmp_path, *argv):  # noqa: F811
    path = tmp_path / "out.json"
    assert ok(run(*argv, "--out", path)) == {"ok": True, "out": str(path)}
    return json.loads(path.read_text())


# ---------------------------------------------------------------- the database

def test_version_two_database_upgrades_and_keeps_its_rows():
    path = research_db.db_path()
    path.parent.mkdir(parents=True)
    old = sqlite3.connect(path)
    folder = Path(research_db.__file__).parent / "migrations"
    old.executescript((folder / "001-initial.sql").read_text() + (folder / "002-mail-search.sql").read_text()
                      + "PRAGMA user_version = 2;")
    with old:
        old.execute("INSERT INTO article(article_key, title, url, source_type, added_at) "
                    "VALUES ('k', 't', 'u', 's', 'a')")
    old.close()
    conn = research_db.connect()
    row = conn.execute("SELECT * FROM article").fetchone()
    assert row["article_key"] == "k"
    assert [row[name] for name in COLUMNS] == [None] * 5
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    conn.close()


@pytest.mark.parametrize("statement", ["UPDATE article SET rule_action = 'other'",
                                       "UPDATE article SET rule_status = 'other'"])
def test_action_and_status_are_checked(add, statement):  # noqa: F811
    add(entry(1))
    conn = research_db.connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)
    conn.close()


# ---------------------------------------------------------------- add

def test_add_stores_a_rule_as_open(add):  # noqa: F811
    ok(add(entry(1, ADD), entry(2, CHANGE), entry(3)))
    assert stored(1) == ("add", "widgets", None, ADD["text"], "open")
    assert stored(2) == ("change", "gadgets", "W4", CHANGE["text"], "open")
    assert stored(3) == (None,) * 5


@pytest.mark.parametrize("rule", [{**CHANGE, "id": "WIDGET-12"}, {**ADD, "text": "x" * 240},
                                  {**ADD, "file": "a" * 40}])
def test_add_keeps_the_widest_good_shapes(add, rule):  # noqa: F811
    ok(add(entry(1, rule)))
    assert stored()[4] == "open"


@pytest.mark.parametrize("rule", [
    "add a rule",
    [ADD],
    {**ADD, "action": "remove"},
    {**ADD, "file": "Widgets"},
    {**ADD, "file": "../widgets"},
    {**ADD, "file": "widgets.md"},
    {**ADD, "file": "readme"},
    {**ADD, "file": "a" * 41},
    {**ADD, "file": None},
    {**ADD, "id": "W4"},
    {**CHANGE, "id": None},
    {**CHANGE, "id": "w4"},
    {**CHANGE, "id": "W12345"},
    {**CHANGE, "id": "W4\n"},
    {**ADD, "text": "   "},
    {**ADD, "text": "x" * 241},
    {**ADD, "text": 5},
    {**ADD, "text": "bad \ud800 character"},
])
def test_a_bad_rule_is_stored_as_none_and_the_article_is_stored(add, rule):  # noqa: F811
    assert ok(add(entry(1, rule)))["ids"] == [1]
    assert rows()[0]["title"] == "Story 1"
    assert stored() == (None,) * 5


def test_a_stored_article_takes_no_new_rule(add):  # noqa: F811
    add(entry(1), entry(2, ADD))
    assert ok(add(entry(1, ADD), entry(2, CHANGE)))["ids"] == [1, 2]
    assert stored(1) == (None,) * 5
    assert stored(2) == ("add", "widgets", None, ADD["text"], "open")


# ---------------------------------------------------------------- rules

def test_rules_lists_newest_first_without_deleted(add, run):  # noqa: F811
    add(entry(1, ADD), entry(2), entry(3, CHANGE, source_type="feed", source="Example Feed"), entry(4, ADD))
    set_column("status", "deleted", 4)
    assert ok(run("rules")) == {"rules": [
        {"id": 3, "title": "Story 3", "url": "https://example.com/p/3", "source": "Example Feed",
         "source_type": "feed", "action": "change", "file": "gadgets", "rule_id": "W4",
         "text": CHANGE["text"], "status": "open"},
        {"id": 1, "title": "Story 1", "url": "https://example.com/p/1", "source": "Example Letter",
         "source_type": "newsletter", "action": "add", "file": "widgets", "rule_id": None,
         "text": ADD["text"], "status": "open"}]}


def test_rules_filters_by_status(add, run):  # noqa: F811
    add(entry(1, ADD), entry(2, CHANGE))
    ok(run("decide", "declined", "1"))
    for status, expected in (("open", [2]), ("declined", [1]), ("accepted", []), ("all", [2, 1])):
        assert [r["id"] for r in ok(run("rules", "--status", status))["rules"]] == expected, status


def test_rules_file_keeps_deleted_articles_and_no_titles(add, run, tmp_path):  # noqa: F811
    add(entry(1, ADD), entry(2))
    ok(run("decide", "declined", "1"))
    set_column("status", "deleted", 1)
    assert read_out(run, tmp_path, "rules") == {
        "schema": "cta.research.rules", "version": 1, "ok": True,
        "rules": [{"action": "add", "file": "widgets", "rule_id": None, "text": ADD["text"],
                   "status": "declined"}]}


def test_rules_without_database(run, tmp_path):  # noqa: F811
    assert ok(run("rules")) == {"rules": []}
    assert read_out(run, tmp_path, "rules")["rules"] == []
    assert not research_db.db_path().parent.exists()


@pytest.mark.parametrize("argv", [("rules",), ("rule", "1")])
def test_a_failed_read_removes_an_older_out_file(run, tmp_path, argv):  # noqa: F811
    path = tmp_path / "out.json"
    path.write_text('{"ok": true}')
    database = research_db.db_path()
    database.parent.mkdir(parents=True)
    database.write_bytes(b"not a database" * 100)
    assert run(*argv, "--out", path)[0] == 1
    assert not path.exists()


# ---------------------------------------------------------------- rule

def test_rule_writes_one_request(add, run, tmp_path):  # noqa: F811
    add(entry(1, CHANGE))
    assert read_out(run, tmp_path, "rule", "1") == {
        "schema": "cta.research.rule", "version": 1, "action": "change", "file": "gadgets", "rule_id": "W4",
        "text": CHANGE["text"], "source": "Example Letter", "source_type": "newsletter",
        "url": "https://example.com/p/1"}


def test_rule_of_a_deleted_article_is_still_written(add, run, tmp_path):  # noqa: F811
    add(entry(1, ADD))
    set_column("status", "deleted")
    assert read_out(run, tmp_path, "rule", "1")["text"] == ADD["text"]


@pytest.mark.parametrize("row_id", ["1", "9"])
def test_rule_without_a_suggestion_exits_2(add, run, tmp_path, row_id):  # noqa: F811
    add(entry(1))
    path = tmp_path / "out.json"
    path.write_text('{"ok": true}')
    code, out, err = run("rule", row_id, "--out", path)
    assert (code, out) == (2, None) and err["error"]
    assert not path.exists()


# ---------------------------------------------------------------- decide

@pytest.mark.parametrize("status", ["accepted", "declined", "open"])
def test_decide_sets_the_status_and_twice_is_fine(add, run, status):  # noqa: F811
    add(entry(1, ADD))
    expected = {"id": 1, "title": "Story 1", "rule_status": status}
    assert ok(run("decide", status, "1")) == expected
    assert ok(run("decide", status, "1")) == expected
    assert stored()[4] == status
    assert rows()[0]["status"] == "unread"


def test_decide_works_on_a_deleted_article(add, run):  # noqa: F811
    add(entry(1, ADD))
    set_column("status", "deleted")
    assert ok(run("decide", "accepted", "1"))["rule_status"] == "accepted"


@pytest.mark.parametrize("row_id", ["1", "9"])
def test_decide_without_a_suggestion_exits_2(add, run, row_id):  # noqa: F811
    add(entry(1))
    code, out, err = run("decide", "accepted", row_id)
    assert (code, out) == (2, None) and err["error"]
    assert stored() == (None,) * 5


# ---------------------------------------------------------------- digest and search

def test_digest_carries_an_open_rule_only(add, run, tmp_path):  # noqa: F811
    add(entry(1, ADD), entry(2, CHANGE), entry(3, ADD), entry(4))
    ok(run("decide", "declined", "3"))
    entries = {e["id"]: e for e in read_out(run, tmp_path, "digest", "--now", NOW)["today"]}
    assert entries[1]["rule"] == {"action": "add", "file": "widgets", "id": None, "text": ADD["text"]}
    assert entries[2]["rule"] == {"action": "change", "file": "gadgets", "id": "W4", "text": CHANGE["text"]}
    for plain in (3, 4):
        assert set(entries[plain]) == {"id", "title", "url", "source"}


def test_text_search_does_not_look_at_rule_text(add, run):  # noqa: F811
    add(entry(1, ADD))
    assert ok(run("list", "--text=widget")) == {"articles": []}

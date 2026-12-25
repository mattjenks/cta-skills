import json

import pytest

import research_db
from test_research_add import add, article, rows, run, set_column  # noqa: F401  (fixtures)

NOW = "2026-12-21T06:00:00"


def entry(n, **over):
    return article(**{"title": f"Story {n}", "url": f"https://example.com/p/{n}", **over})


@pytest.fixture
def shown(run, tmp_path):  # noqa: F811
    def call(*ids, now=NOW, today=None):
        path = tmp_path / "research.json"
        items = [{"id": i, "title": "x", "url": "https://example.com/x"} for i in ids]
        doc = {"schema": "cta.research.digest", "version": 1, "ok": True, "errors": [],
               "today": items if today is None else today, "previous": []}
        path.write_text(json.dumps(doc), encoding="utf-8")
        return run("shown", "--file", path, "--now", now)
    return call


def test_shown_keeps_status(add, shown):  # noqa: F811
    add(entry(1), entry(2), entry(3))
    set_column("status", "read", 2)  # marked read after the digest was rendered
    before = rows()
    assert shown(1, 2)[:2] == (0, {"ok": True, "shown": 2})
    after = rows()
    assert [r["first_shown_on"] for r in after] == ["2026-12-21", "2026-12-21", None]
    assert [{**r, "first_shown_on": None} for r in after] == before


def test_shown_twice_keeps_first_date(add, shown):  # noqa: F811
    add(entry(1))
    shown(1)
    assert shown(1, now="2026-12-22T06:00:00")[1] == {"ok": True, "shown": 0}
    assert rows()[0]["first_shown_on"] == "2026-12-21"


@pytest.mark.parametrize("content", [
    "not json", "[]", '{"schema": "cta.research.other", "version": 1, "today": [], "previous": []}',
    '{"schema": "cta.research.digest", "version": 2, "today": [], "previous": []}',
    '{"schema": "cta.research.digest", "version": 1, "today": []}',
    '{"schema": "cta.research.digest", "version": 1, "today": [1], "previous": []}',
    '{"schema": "cta.research.digest", "version": 1, "today": [{"id": 1}, {"id": "2"}], "previous": []}',
    '{"schema": "cta.research.digest", "version": 1, "today": [{"id": 1}, {"id": 1e30}], "previous": []}',
    '{"schema": "cta.research.digest", "version": 1, "today": [{"id": 100000000000000000000}], "previous": []}',
    None,
])
def test_shown_rejects_a_bad_file(add, run, tmp_path, content):  # noqa: F811
    add(entry(1))
    path = tmp_path / "bad.json"
    if content is not None:
        path.write_text(content)
    code, out, err = run("shown", "--file", path)
    assert (code, out) == (2, None)
    assert err["error"]
    assert rows()[0]["first_shown_on"] is None


def test_shown_without_database_creates_none(shown):
    assert shown(1)[1] == {"ok": True, "shown": 0}
    assert not research_db.db_path().parent.exists()


# ---- mark and delete

def statuses():
    return [r["status"] for r in rows()]


def test_mark_read_prints_the_changed_rows(add, run):  # noqa: F811
    add(entry(1), entry(2), entry(3))
    code, out, _ = run("mark", "read", 3, 1)
    assert code == 0
    assert out == {"articles": [{"id": 3, "title": "Story 3", "status": "read"},
                                {"id": 1, "title": "Story 1", "status": "read"}]}
    assert statuses() == ["read", "unread", "read"]
    assert rows()[0]["status_at"] and rows()[1]["status_at"] is None


@pytest.mark.parametrize("bad", [99, 0, -1, 10**30, "two"])
@pytest.mark.parametrize("command", [("mark", "read"), ("mark", "unread"), ("delete",)])
def test_mark_unknown_id_changes_nothing(add, run, command, bad):  # noqa: F811
    add(entry(1), entry(2))
    before = rows()
    code, out, err = run(*command, 1, bad, 2)
    assert (code, out) == (2, None)
    assert err["error"]
    assert rows() == before


def test_unread_restores_deleted(add, run):  # noqa: F811
    add(entry(1))
    code, out, _ = run("delete", 1)
    assert (code, out) == (0, {"articles": [{"id": 1, "title": "Story 1", "status": "deleted"}]})
    assert statuses() == ["deleted"]
    assert run("mark", "unread", 1)[1]["articles"][0]["status"] == "unread"
    assert statuses() == ["unread"]


def test_mark_read_leaves_a_deleted_row_deleted(add, run):  # noqa: F811
    add(entry(1), entry(2))
    run("delete", 1)
    before = rows()[0]
    code, out, _ = run("mark", "read", 1, 2)
    assert code == 0
    assert out == {"articles": [{"id": 1, "title": "Story 1", "status": "deleted"},
                                {"id": 2, "title": "Story 2", "status": "read"}]}
    assert rows()[0] == before
    assert statuses() == ["deleted", "read"]


# ---- edit

@pytest.fixture
def edit(run, tmp_path):  # noqa: F811
    def call(row_id, field, value):
        path = tmp_path / "value.txt"
        path.write_text(value, encoding="utf-8")
        return run("edit", row_id, "--field", field, "--value-file", path)
    return call


@pytest.mark.parametrize("field, value, stored", [
    ("title", "  A better title \n", "A better title"),
    ("url", "https://example.com/moved\n", "https://example.com/moved"),
    ("need_text", "Agents lose context\n", "Agents lose context"),
    ("project", "other-project", "other-project"),
    ("reason", "Line one.\nLine two.\n", "Line one.\nLine two."),
    ("score", "7.25\n", 7.25),
    ("source", "Another Letter", "Another Letter"),
])
def test_edit_changes_one_field(add, edit, field, value, stored):  # noqa: F811
    add(entry(1))
    before = rows()[0]
    code, out, _ = edit(1, field, value)
    assert code == 0
    after = rows()[0]
    assert out == {**after, "suggestions": article()["suggestions"]}
    assert after == {**before, field: stored}


@pytest.mark.parametrize("field, value", [
    ("url", "http://example.com/a"), ("url", "https://user@example.com/a"), ("url", ""),
    ("title", ""), ("title", "  \n"), ("score", "abc"), ("score", "nan"), ("score", ""),
])
def test_edit_rejects_bad_values(add, edit, field, value):  # noqa: F811
    add(entry(1))
    before = rows()
    code, out, err = edit(1, field, value)
    assert (code, out) == (2, None)
    assert err["error"]
    assert rows() == before


@pytest.mark.parametrize("content", [b"\xff\xfe\xfa", None])
def test_edit_with_an_unreadable_value_file_is_bad_input(add, run, tmp_path, content):  # noqa: F811
    add(entry(1))
    path = tmp_path / "value.bin"
    if content is not None:
        path.write_bytes(content)
    code, _, err = run("edit", 1, "--field", "title", "--value-file", path)
    assert code == 2 and err["error"]


def test_edit_unknown_id_or_field_is_bad_input(add, edit):  # noqa: F811
    add(entry(1))
    before = rows()
    assert edit(99, "title", "x")[0] == 2
    assert edit(1, "status", "read")[0] == 2
    assert rows() == before


def test_edit_url_keeps_the_old_key_known(add, edit):  # noqa: F811
    add(entry(1))
    old_key = rows()[0]["article_key"]
    assert edit(1, "url", "https://example.com/moved")[0] == 0
    assert rows()[0]["article_key"] == old_key
    assert add(entry(1))[1]["ids"] == [1]
    assert add(entry(1, url="https://example.com/moved"))[1]["ids"] == [1]
    assert len(rows()) == 1


@pytest.mark.parametrize("taken", ["https://example.com/p/2", "https://example.com/moved"])
def test_edit_to_another_rows_key_is_bad_input(add, edit, taken):  # noqa: F811
    """Both the stored key and the current key of the other row are taken."""
    add(entry(1), entry(2))
    set_column("url", "https://example.com/moved", 2)
    before = rows()
    code, _, err = edit(1, "url", taken)
    assert code == 2 and "2" in err["error"]
    assert rows() == before


# ---- list and show

@pytest.fixture
def listed(run):  # noqa: F811
    def call(*argv):
        code, out, err = run("list", *argv)
        assert code == 0, err
        return [a["id"] for a in out["articles"]]
    return call


def set_added(row_id, moment):
    conn = research_db.connect()
    with conn:
        conn.execute("UPDATE article SET added_at = ? WHERE id = ?", (moment, row_id))
    conn.close()


def test_list_filters(add, listed):  # noqa: F811
    add(entry(1, title="Agent memory", need_text="Agents forget facts", project="alpha-project",
              source="Example Letter", reason="Helps recall.", suggestions=["Try a schema."]),
        entry(2, title="Model routing", need_text="Costs grow", project="beta-project",
              source="Other Weekly", reason="Saves money.", suggestions=["Measure first."]),
        entry(3, title="Deleted story"))
    set_added(1, "2026-12-01T06:00:00")
    set_added(2, "2026-12-10T23:59:00")
    set_column("status", "read", 2)
    set_column("status", "deleted", 3)
    assert listed() == listed("--status", "all") == [2, 1]  # newest first, never deleted
    assert listed("--status", "unread") == [1]
    assert listed("--status", "read") == [2]
    assert listed("--text", "MEMORY schema recall forget") == [1]  # title, suggestions, reason, need
    assert listed("--text", "memory money") == []
    assert listed("--need", "costs") == [2]
    assert listed("--project", "Alpha") == [1]
    assert listed("--source", "weekly") == [2]
    assert listed("--since", "2026-12-10") == [2]
    assert listed("--until", "2026-12-10") == [2, 1]
    assert listed("--until", "2026-12-09") == [1]
    assert listed("--text", "money", "--status", "unread") == []


def test_show_prints_the_full_row(add, run):  # noqa: F811
    add(entry(1))
    code, out, _ = run("show", 1)
    assert code == 0
    assert out == {**rows()[0], "suggestions": article()["suggestions"]}


def test_sql_characters_are_text(add, listed):  # noqa: F811
    add(entry(1, title="100% of a_b isn't ' enough"), entry(2, title="Plain story"))
    for text in ("%", "_", "'", "a_b", "isn't"):
        assert listed("--text", text) == [1], text
    assert listed("--text", "' OR 1=1 --") == []


@pytest.mark.parametrize("name", ["--text", "--need", "--project", "--source"])
def test_an_empty_filter_lists_nothing(add, listed, name):  # noqa: F811
    add(entry(1))
    assert listed(name, "  ") == []


@pytest.mark.parametrize("argv", [("--since", "yesterday"), ("--until", "2026-13-01"), ("--status", "deleted")])
def test_list_rejects_bad_filters(add, run, argv):  # noqa: F811
    add(entry(1))
    code, _, err = run("list", *argv)
    assert code == 2 and err["error"]


def test_reads_without_a_database(run, listed):  # noqa: F811
    assert listed() == []
    code, _, err = run("show", 1)
    assert code == 2 and err["error"]
    assert not research_db.db_path().parent.exists()


@pytest.mark.parametrize("field, value, stored", [
    ("mail_from", "news@example.com\n", "news@example.com"),
    ("mail_subject", "Jev explained\n", "Jev explained"),
])
def test_edit_changes_a_mail_field(add, edit, field, value, stored):  # noqa: F811
    add(entry(1))
    before = rows()[0]
    assert edit(1, field, value)[0] == 0
    assert rows()[0] == {**before, field: stored}

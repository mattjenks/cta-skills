import json
import time

import pytest

import research_db
from test_research_add import add, article, rows, run, set_column  # noqa: F401  (fixtures)

NOW = "2026-12-21T06:00:00"
YESTERDAY = "2026-12-20T06:00:00"


def entry(n, **over):
    return article(**{"title": f"Story {n}", "url": f"https://example.com/p/{n}", **over})


@pytest.fixture
def digest(run, tmp_path):  # noqa: F811
    def call(now=NOW):
        path = tmp_path / "research.json"
        code, out, err = run("digest", "--out", path, "--now", now)
        assert code == 0, err
        assert out == {"ok": True, "out": str(path)}
        return json.loads(path.read_text())
    return call


def ids(doc):
    return [a["id"] for a in doc["today"]], [a["id"] for a in doc["previous"]]


def test_never_shown_is_today(add, digest):  # noqa: F811
    add(entry(1))
    assert digest() == {"schema": "cta.research.digest", "version": 1, "ok": True, "errors": [],
                        "today": [{"id": 1, "title": "Story 1", "url": "https://example.com/p/1",
                                   "source": "Example Letter"}],
                        "previous": []}


def test_digest_entry_has_source(add, digest):  # noqa: F811
    add(entry(1, source="Example Weekly"), entry(2, source=None))
    assert [a["source"] for a in digest()["today"]] == ["Example Weekly", None]


def test_post_is_listed_under_its_person(add, digest):  # noqa: F811
    add(entry(1, source_type="post", source="Alex Example", url="https://x.com/alexexample/status/1"))
    assert digest()["today"] == [{"id": 1, "title": "Story 1", "url": "https://x.com/alexexample/status/1",
                                  "source": "Alex Example"}]


def set_shown(row_id, day):
    conn = research_db.connect()
    with conn:
        conn.execute("UPDATE article SET first_shown_on = ? WHERE id = ?", (day, row_id))
    conn.close()


def test_shown_today_is_still_today(add, digest):  # noqa: F811
    add(entry(1))
    set_shown(1, "2026-12-21")
    assert ids(digest()) == ([1], [])


def test_shown_yesterday_is_previous(add, digest):  # noqa: F811
    add(entry(1))
    set_shown(1, "2026-12-20")
    assert ids(digest()) == ([], [1])


def test_read_and_deleted_are_absent(add, digest):  # noqa: F811
    add(entry(1), entry(2), entry(3), entry(4))
    set_column("status", "read", 1)
    set_column("status", "deleted", 2)
    set_column("status", "read", 3)
    set_shown(3, "2026-12-20")
    assert ids(digest()) == ([4], [])


def test_order_today_by_score_previous_by_date(add, digest):  # noqa: F811
    add(entry(1, score=2), entry(2, score=None), entry(3, score=9), entry(4, score=2))
    add(entry(5, score=1), entry(6, score=None), entry(7, score=8), entry(8, score=10))
    conn = research_db.connect()
    with conn:
        conn.execute("UPDATE article SET first_shown_on = '2026-12-20' WHERE id > 4")
        conn.execute("UPDATE article SET added_at = '2026-12-18T06:00:00' WHERE id IN (7, 8)")
        conn.execute("UPDATE article SET added_at = '2026-12-19T06:00:00' WHERE id IN (5, 6)")
    conn.close()
    assert ids(digest()) == ([3, 1, 4, 2], [5, 6, 8, 7])


def test_no_cap(add, digest):  # noqa: F811
    add(*[entry(n) for n in range(300)])
    assert len(digest()["today"]) == 300


def test_known_and_digest_print_no_titles(add, run, tmp_path):  # noqa: F811
    add(entry(1, title="Secret title"))
    for argv in (("known", "--out", tmp_path / "known.json"), ("digest", "--out", tmp_path / "research.json")):
        code, out, err = run(*argv)
        assert (code, out, err) == (0, {"ok": True, "out": str(argv[2])}, None)


def test_now_with_an_offset_uses_the_local_date(add, digest, monkeypatch):  # noqa: F811
    add(entry(1))
    set_shown(1, "2026-12-21")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        assert ids(digest("2026-12-20T23:00:00-05:00")) == ([1], [])  # 04:00 on the 21st, local
    finally:
        monkeypatch.undo()
        time.tzset()


def test_bad_now_is_bad_input(run, tmp_path):  # noqa: F811
    code, _, err = run("digest", "--out", tmp_path / "research.json", "--now", "tomorrow")
    assert code == 2 and "--now" in err["error"]


def test_digest_without_database(digest):
    assert ids(digest()) == ([], [])
    assert not research_db.db_path().parent.exists()


def test_failed_digest_removes_an_older_out_file(run, tmp_path):  # noqa: F811
    """A stale list must not reach the digest as if it were current."""
    path = tmp_path / "research.json"
    path.write_text('{"ok": true}')
    database = research_db.db_path()
    database.parent.mkdir(parents=True)
    database.write_bytes(b"not a database" * 100)
    assert run("digest", "--out", path)[0] == 1
    assert not path.exists()


@pytest.mark.parametrize("command", ["known", "digest", "list", "show", "match"])
def test_empty_database_file_is_migrated_on_read(run, tmp_path, command):  # noqa: F811
    """A first write that died before its migration leaves a 0-byte file."""
    database = research_db.db_path()
    database.parent.mkdir(parents=True)
    database.touch()
    argv = {"known": ("known", "--out", tmp_path / "known.json"),
            "digest": ("digest", "--out", tmp_path / "research.json"),
            "list": ("list",), "show": ("show", "1"), "match": ("match", "anything")}[command]
    code, _, err = run(*argv)
    if command == "show":
        assert (code, err) == (2, {"error": "no article with id 1"})
    else:
        assert code == 0, err
    assert rows() == []


def test_previous_on_one_day_ranks_by_score(add, digest):  # noqa: F811
    add(entry(1, score=9), entry(2, score=2), entry(3, score=10))
    conn = research_db.connect()
    with conn:
        conn.execute("UPDATE article SET first_shown_on = '2026-12-20'")
        conn.execute("UPDATE article SET added_at = '2026-12-19T06:00:00' WHERE id = 1")
        conn.execute("UPDATE article SET added_at = '2026-12-19T12:45:00' WHERE id = 2")
        conn.execute("UPDATE article SET added_at = '2026-12-18T23:00:00' WHERE id = 3")
    conn.close()
    assert ids(digest()) == ([], [1, 2, 3])


MAIL = "https://mail.google.com/mail/u/0/#all/abc"


def test_mail_article_carries_sender_and_subject(add, digest):  # noqa: F811
    add(entry(1, url=MAIL, mail_from="news@example.com", mail_subject="Jev explained"))
    assert digest()["today"] == [{"id": 1, "title": "Story 1", "url": MAIL, "source": "Example Letter",
                                  "mail_from": "news@example.com", "mail_subject": "Jev explained"}]


@pytest.mark.parametrize("over", [
    {"url": "https://example.com/p/1", "mail_from": "news@example.com", "mail_subject": "s"},
    {"url": MAIL}, {"url": MAIL, "mail_from": "news@example.com"}, {"url": MAIL, "mail_subject": "s"},
    {"url": MAIL, "mail_from": " ", "mail_subject": "s"}, {"url": MAIL, "mail_from": "a@example.com", "mail_subject": " "},
])
def test_no_mail_keys_without_a_mail_link_and_both_values(add, digest, over):  # noqa: F811
    add(entry(1, **over))
    assert set(digest()["today"][0]) == {"id", "title", "url", "source"}

import json
import subprocess
import sys

import pytest

import research
import research_db

MAIL = "https://mail.google.com/mail/u/0/#all/18f0abc123"
MAIL_KEY = "https://mail.google.com/mail/u/0#all/18f0abc123"  # no slash before the fragment
TITLE = "Five Guardrails That Limit the Damage an AI Agent Can Do"
NEAR_TITLE = "Five Guardrails That Limit Damage an AI Agent Can Do"


def article(**over):
    base = {"title": "Schema-guided agent memory", "url": "https://example.com/p/agent-memory",
            "repo_url": "https://github.com/example/memory", "source_type": "newsletter",
            "source": "Example Letter", "score": 8.5, "need_id": "need-1", "need_text": "Agents forget facts",
            "project": "example-project", "reason": "It fits the open need.",
            "suggestions": ["Try a schema.", "Compare with notes."]}
    return {**base, **over}


@pytest.fixture
def run(tmp_path, capsys):
    """Run the CLI in process. Returns (exit code, stdout document, stderr document)."""
    def call(*argv):
        code = research.main([str(a) for a in argv])
        out, err = capsys.readouterr()
        return code, json.loads(out) if out else None, json.loads(err) if err else None
    return call


@pytest.fixture
def add(run, tmp_path):
    def call(*articles, doc=None, extra=()):
        path = tmp_path / "articles.json"
        doc = doc if doc is not None else {"schema": "cta.research.articles", "version": 1,
                                           "articles": list(articles)}
        path.write_text(json.dumps(doc), encoding="utf-8")
        return run("add", "--file", path, *extra)
    return call


def rows():
    if not research_db.db_path().exists():
        return []
    conn = research_db.connect(readonly=True)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM article ORDER BY id")]
    finally:
        conn.close()


UPDATES = {"status": "UPDATE article SET status = ? WHERE id = ?",
           "url": "UPDATE article SET url = ? WHERE id = ?"}


def set_column(column, value, row_id=1):
    conn = research_db.connect()
    with conn:
        conn.execute(UPDATES[column], (value, row_id))
    conn.close()


# ---- add

def test_add_stores_every_field(add):
    code, out, _ = add(article())
    assert code == 0
    assert out == {"schema": "cta.research.added", "version": 1, "ok": True, "ids": [1]}
    row = rows()[0]
    for key, value in article().items():
        assert (json.loads(row[key]) if key == "suggestions" else row[key]) == value, key
    assert row["article_key"] == "https://example.com/p/agent-memory"
    assert row["status"] == "unread" and row["added_at"]
    assert row["first_shown_on"] is None and row["status_at"] is None


def test_add_accepts_missing_optional_fields(add):
    assert add({"title": "A title", "url": "https://example.com/a", "source_type": "newsletter"})[0] == 0
    row = rows()[0]
    assert row["suggestions"] == "[]"
    assert [row[k] for k in ("repo_url", "source", "score", "need_id", "need_text", "project", "reason",
                                "mail_from", "mail_subject")] == [None] * 9


def test_add_stores_the_mail_fields(add):
    assert add(article(mail_from="news@example.com", mail_subject="Jev explained"))[0] == 0
    row = rows()[0]
    assert (row["mail_from"], row["mail_subject"]) == ("news@example.com", "Jev explained")


def test_add_rejects_a_mail_field_that_is_not_text(add):
    assert add(article(mail_subject=5))[0] == 2
    assert rows() == []


def test_failed_add_removes_an_older_out_file(add, tmp_path):
    out_path = tmp_path / "added.json"
    out_path.write_text('{"ok": true, "ids": [1]}')
    code, _, _ = add(article(title=""), extra=("--out", out_path))
    assert code == 2
    assert not out_path.exists()


def test_out_path_that_cannot_be_removed_is_bad_input(add, tmp_path):
    out_path = tmp_path / "added.json"
    out_path.mkdir()
    code, _, err = add(article(), extra=("--out", out_path))
    assert code == 2 and err["error"]
    assert rows() == []


def test_add_keeps_a_blank_suggestion(add):
    assert add(article(suggestions=["Try it.", ""]))[0] == 0
    assert json.loads(rows()[0]["suggestions"]) == ["Try it.", ""]


def test_add_writes_the_out_file(add, tmp_path):
    out_path = tmp_path / "added.json"
    code, out, _ = add(article(), extra=("--out", out_path))
    assert code == 0
    assert json.loads(out_path.read_text()) == out


def test_add_twice_keeps_one_row(add):
    add(article())
    code, out, _ = add(article(url="https://EXAMPLE.com/p/agent-memory/?utm_source=x"))
    assert (code, out["ids"]) == (0, [1])
    assert len(rows()) == 1


def test_add_returns_an_id_for_every_article(add):
    add(article())
    other = article(title="Another one", url="https://example.com/p/other")
    assert add(other, article(), other)[1]["ids"] == [2, 1, 2]


@pytest.mark.parametrize("status", ["read", "deleted"])
def test_add_never_changes_a_read_row(add, status):
    add(article())
    set_column("status", status)
    before = rows()
    assert add(article(title="Changed", score=1, reason="other"))[1]["ids"] == [1]
    assert rows() == before


def test_two_articles_share_one_mail_link(add):
    code, out, _ = add(article(title="Agent memory in practice", url=MAIL),
                       article(title="How model routing works", url=MAIL))
    assert (code, out["ids"]) == (0, [1, 2])
    assert len(rows()) == 2


def test_same_mail_link_and_near_title_is_one_article(add):
    assert add(article(title=TITLE, url=MAIL))[1]["ids"] == [1]
    assert add(article(title=NEAR_TITLE, url=MAIL))[1]["ids"] == [1]
    assert len(rows()) == 1


def test_near_title_on_another_link_is_a_new_article(add):
    add(article(title=TITLE, url=MAIL))
    add(article(title=NEAR_TITLE, url="https://mail.google.com/mail/u/0/#all/18f0zzz999"))
    add(article(title=TITLE, url="https://example.com/one"))
    add(article(title=TITLE, url="https://example.com/two"))
    assert len(rows()) == 4


def test_current_link_and_title_are_known_after_a_change(add):
    """The row's current key counts as well as its stored key."""
    add(article())
    set_column("url", "https://example.com/moved")
    assert add(article(url="https://example.com/moved"))[1]["ids"] == [1]
    assert add(article())[1]["ids"] == [1]
    assert len(rows()) == 1


def test_old_mail_link_stays_known_with_a_near_title(add):
    add(article(title=TITLE, url=MAIL))
    set_column("url", "https://example.com/real-page")
    assert add(article(title=NEAR_TITLE, url=MAIL))[1]["ids"] == [1]
    assert len(rows()) == 1


# ---- titles and keys

def test_article_key():
    assert research.article_key("https://Example.com/a/?utm_medium=x&b=1#frag", "T") == "https://example.com/a?b=1"
    assert research.article_key(MAIL, "  Agent   MEMORY\tnow ") == MAIL_KEY + "\nagent memory now"


def test_title_words_keep_accents_and_other_scripts():
    assert research.title_words("Café’s Über-guide: don't stop") == ["cafes", "uber", "guide", "dont", "stop"]
    assert research.title_words("Память агентов") == ["память", "агентов"]
    assert research.title_words("記憶 の 設計") == ["記憶", "の", "設計"]


def test_title_words_leave_out_conjunctions():
    words = ("and or but nor so yet for as because if than though although unless until when whenever where "
             "whereas whether while since after before once")
    assert research.title_words(words.upper()) == []


@pytest.mark.parametrize("a, b, same", [
    ("Agent memory", "agent MEMORY!", True),
    ("alpha beta gamma delta epsilon", "alpha beta gamma delta zeta", True),   # 4 of 5
    ("alpha beta gamma delta", "alpha beta gamma zeta", False),                # 3 of 4
    ("go go go go go", "go", False),                                           # counted with multiplicity
    ("and or but", "and or but", False),
    ("!!!", "!!!", False),
    ("", "", False),
])
def test_titles_match(a, b, same):
    assert research.titles_match(a, b) is same


# ---- bad input

@pytest.mark.parametrize("bad", [
    {"title": None}, {"title": "   "}, {"title": 7}, {"title": "lone \ud800 surrogate"},
    {"url": None}, {"url": "http://example.com/a"}, {"url": "https://user@example.com/a"},
    {"url": "https://example.com:8443/a"}, {"url": "https:///a"}, {"url": "https://[example.com/a"},
    {"url": "https://example.com/\ud800"}, {"url": "https://example.com/a\nb"},
    {"repo_url": "http://github.com/example/memory"}, {"source_type": ""}, {"reason": ["x"]},
    {"source": "\udfff"}, {"score": "abc"}, {"score": True}, {"score": float("nan")}, {"score": 10**400},
    {"suggestions": "one"}, {"suggestions": [1]}, {"suggestions": ["\ud800"]},
])
def test_bad_article_rejects_the_whole_file(add, bad):
    good = article(title="A good one", url="https://example.com/good")
    code, out, err = add(good, article(**bad))
    assert (code, out) == (2, None)
    assert err["error"]
    assert rows() == []


@pytest.mark.parametrize("doc", [
    {"schema": "cta.research.other", "version": 1, "articles": []},
    {"schema": "cta.research.articles", "version": 2, "articles": []},
    {"schema": "cta.research.articles", "version": 1},
    {"schema": "cta.research.articles", "version": 1, "articles": ["text"]},
    [],
])
def test_unknown_document_is_rejected(add, doc):
    code, out, err = add(doc=doc)
    assert (code, out) == (2, None)
    assert err["error"]
    assert rows() == []


@pytest.mark.parametrize("content", [b"not json", b"\xff\xfe", b"[" * 100000, None])
def test_unreadable_file_is_bad_input(run, tmp_path, content):
    path = tmp_path / "bad.json"
    if content is not None:
        path.write_bytes(content)
    code, out, err = run("add", "--file", path)
    assert (code, out) == (2, None)
    assert err["error"]


def test_usage_error_is_json(run):
    code, _, err = run("add")
    assert code == 2 and "--file" in err["error"]


def test_add_is_one_transaction(add):
    add(article())
    conn = research_db.connect()
    with conn:
        conn.execute("CREATE TRIGGER stop BEFORE INSERT ON article WHEN NEW.title = 'stop' "
                     "BEGIN SELECT RAISE(ABORT, 'stopped'); END")
    conn.close()
    code, _, err = add(article(title="first", url="https://example.com/1"),
                       article(title="stop", url="https://example.com/2"))
    assert code == 1 and err["error"]
    assert len(rows()) == 1


def test_corrupt_database_is_exit_1(add):
    path = research_db.db_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database" * 100)
    code, _, err = add(article())
    assert code == 1 and err["error"]


def test_sql_characters_are_stored_as_text(add):
    title = "Robert'); DROP TABLE article;-- 100% _"
    assert add(article(title=title))[0] == 0
    assert rows()[0]["title"] == title


# ---- known

@pytest.fixture
def known(run, tmp_path):
    def call():
        path = tmp_path / "known.json"
        code, out, _ = run("known", "--out", path)
        assert code == 0 and out == {"ok": True, "out": str(path)}
        return json.loads(path.read_text())
    return call


def test_known_lists_all_statuses(add, known):
    add(article(title="One", url="https://example.com/1"), article(title="Two", url="https://example.com/2"),
        article(title="Mail  Story", url=MAIL))
    set_column("status", "read", 1)
    set_column("status", "deleted", 2)
    assert known() == {"schema": "cta.research.known", "version": 1, "ok": True,
                       "keys": sorted(["https://example.com/1", "https://example.com/2", MAIL_KEY + "\nmail story"])}


def test_known_holds_the_stored_and_the_current_key(add, known):
    add(article())
    set_column("url", "https://example.com/moved")
    assert known()["keys"] == ["https://example.com/moved", "https://example.com/p/agent-memory"]


def test_known_without_database(known):
    assert known()["keys"] == []
    assert not research_db.db_path().parent.exists()


def test_failed_known_removes_an_older_out_file(run, tmp_path):
    folder = research_db.db_path().parent
    folder.mkdir(parents=True)
    research_db.db_path().write_text("this is not a database")
    out_path = tmp_path / "known.json"
    out_path.write_text('{"ok": true, "keys": []}')
    code, _, err = run("known", "--out", out_path)
    assert code == 1 and err["error"]
    assert not out_path.exists()


def test_known_with_a_bad_out_path_is_bad_input(run, tmp_path):
    code, _, err = run("known", "--out", tmp_path / "missing" / "known.json")
    assert code == 2 and err["error"]


def test_script_runs_from_the_command_line(tmp_path):
    out = tmp_path / "known.json"
    done = subprocess.run([sys.executable, research.__file__, "known", "--out", str(out)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert json.loads(out.read_text())["keys"] == []

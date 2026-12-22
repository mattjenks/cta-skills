import pytest

import research_db
from test_research_add import add, article, run, set_column  # noqa: F401  (fixtures)


@pytest.fixture
def stored(add):  # noqa: F811
    """Store one article for each title, each on its own link. Ids start at 1."""
    def call(*titles):
        entries = [article(title=t, url=f"https://example.com/p/{n}") for n, t in enumerate(titles)]
        assert add(*entries)[0] == 0
    return call


@pytest.fixture
def match(run):  # noqa: F811
    def call(*argv):
        code, out, err = run("match", *argv)
        assert code == 0, err
        return out["kind"], [[row["id"] for row in group] for group in out["groups"]]
    return call


def test_match_exact(stored, run):  # noqa: F811
    stored("Agent memory", "Model routing")
    code, out, _ = run("match", "agent MEMORY!")
    assert code == 0
    assert out == {"kind": "title", "groups": [[{"id": 1, "title": "Agent memory", "status": "unread"}]]}


def test_words_match_one(stored, match):
    stored("How model routing works in production", "Agent memory")
    assert match("routing production") == ("words", [[1]])


def test_words_match_two_different_articles_gives_two_groups(stored, match):
    stored("Agent memory with schemas", "Agent evaluation in practice")
    assert match("agent") == ("words", [[2], [1]])


def test_near_identical_titles_share_a_group(stored, match):
    stored("alpha beta gamma delta epsilon", "Agent beta", "alpha beta gamma delta zeta")
    assert match("beta") == ("words", [[3, 1], [2]])


@pytest.mark.parametrize("text", ["", "   ", "and or but", "!!!", "%"])
def test_empty_or_conjunction_only_text_matches_nothing(stored, run, text):  # noqa: F811
    stored("Agent memory", "!!!")
    assert run("match", text)[1] == {"kind": "none", "groups": []}


def test_match_leaves_out_deleted_rows_unless_asked(stored, match):
    stored("Agent memory", "Agent memory")
    set_column("status", "deleted", 1)
    assert match("agent memory") == ("title", [[2]])
    assert match("agent memory", "--deleted") == ("title", [[2, 1]])


def test_match_eighty_percent(stored, match):
    stored("alpha beta gamma delta epsilon", "one two three four")
    assert match("alpha beta gamma delta zeta") == ("title", [[1]])   # 4 of 5
    assert match("one two three five") == ("none", [])                # 3 of 4


def test_conjunctions_do_not_count(stored, match):
    stored("Plan the work and then work the plan")
    assert match("Plan the work, then work the plan") == ("title", [[1]])


def test_match_without_database(match):
    assert match("Agent memory") == ("none", [])
    assert not research_db.db_path().parent.exists()

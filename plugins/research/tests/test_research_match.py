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
    stored("alpha and beta or gamma")
    assert match("alpha beta gamma") == ("title", [[1]])


def test_match_without_database(match):
    assert match("Agent memory") == ("none", [])
    assert not research_db.db_path().parent.exists()


# ---- filler words

LOOPS = ("The Agent Loop", "Agent Loop Patterns for Production")


@pytest.mark.parametrize("text", [
    "the Agent Loop article", "The Agent Loop one", "The Agent Loop", "the Agent Loop one article."])
def test_filler_around_a_title_still_matches_it(stored, match, text):
    stored(*LOOPS)
    assert match(text) == ("title", [[1]])


def test_no_shorter_phrase_matches_so_the_other_words_search(stored, match):
    """`that Agent Loop` and `Agent Loop` each share 2 of 3 words with `The Agent Loop`: under 80%."""
    stored(*LOOPS)
    assert match("that Agent Loop article") == ("words", [[2], [1]])


@pytest.mark.parametrize("text", ["about model routing", "about the model routing article"])
def test_leading_filler_is_removed_too(stored, match, text):
    stored("Model routing", "Model routing costs in production")
    assert match(text) == ("title", [[1]])


def test_filler_is_left_out_of_the_words_search(stored, match):
    stored("How model routing works in production", "Agent memory")
    assert match("the routing one") == ("words", [[1]])


@pytest.mark.parametrize("text", ["the article", "the one", "about", "the"])
def test_only_filler_matches_nothing(stored, match, text):
    stored(*LOOPS, "About the one article")
    assert match(text) == ("none", [])


@pytest.mark.parametrize("title", ["Agent Loop one", "Agent Loop article"])
def test_a_title_ending_in_filler_matches_as_given(stored, match, title):
    stored(title, "Agent memory")
    assert match(title) == ("title", [[1]])

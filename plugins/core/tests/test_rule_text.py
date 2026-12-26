"""The text check for a suggested rule, and the reader of numbered rules."""

import importlib.util
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parents[2]
MODULE = PLUGINS / "core" / "skills" / "update-principles" / "scripts" / "rule_text.py"
COPY = PLUGINS / "monitor" / "scripts" / "rule_text.py"

GOOD = "Label every blue jar before it goes on the shelf."


def load():
    spec = importlib.util.spec_from_file_location("rule_text", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rt():
    return load()


def test_constants(rt):
    assert rt.MAX_CHARS == 240
    assert rt.FILE_RE.fullmatch("blue-jars")
    assert rt.FILE_RE.fullmatch("a" * 40)
    assert not rt.FILE_RE.fullmatch("a" * 41)
    assert not rt.FILE_RE.fullmatch("../jars")
    assert rt.ID_RE.fullmatch("V9").groups() == ("V", "9")
    assert rt.ID_RE.fullmatch("VALIDATION-12").groups() == ("VALIDATION-", "12")
    assert not rt.ID_RE.fullmatch("v9")


@pytest.mark.parametrize(
    "text",
    [
        GOOD,
        "Keep it under 90% of the size (or less); ask: \"is it +1/-1 =0?\" first.",
        "Read validation.md and config.toml before the first change.",
        "Name the jar, e.g. red or blue, and don't guess!",
        "A" + "a" * 13 + ".",
        "A" * 39 + ". " + " ".join(["a" * 39] * 4) + ".",
    ],
)
def test_good_text(rt, text):
    assert rt.problem(text) is None


def test_length_bounds(rt):
    assert rt.problem("A" + "a" * 13 + ".") is None
    assert rt.problem("A" + "a" * 12 + ".") is not None
    longest = " ".join(["Aaaaaaaaa"] * 24)[:239] + "."
    assert len(longest) == 240
    assert rt.problem(longest) is None
    assert rt.problem("A" + longest) is not None


BAD = {
    "not a string": None,
    "bytes": GOOD.encode(),
    "number": 12,
    "too short": "Label jars.",
    "too long": "Label " + "the jar " * 40 + "now.",
    "leading space": " " + GOOD,
    "trailing space": GOOD + " ",
    "two spaces": GOOD.replace("blue jar", "blue  jar"),
    "lower case start": "label every blue jar before shelving.",
    "digit start": "2 labels go on every blue jar.",
    "no end mark": GOOD[:-1],
    "word without letter or digit": "Label every blue jar - then shelve it.",
    "word too long": "Label the " + "x" * 41 + " jar today.",
    "scheme": "Read ftp://files before you label.",
    "www": "Read WWW.example before you label.",
    "domain": "Read example.com before you label.",
    "domain upper case": "Read Example.IO before you label.",
    "domain with path": "Read example.org/jars before you label.",
    "domain in brackets": "Read the page (docs.example.dev) first.",
    "domain last": "Always read the notes at example.xyz.",
    "rule id first": "V9. Label every blue jar first.",
    "long prefix rule id first": "VALIDATION-12. Label every blue jar first.",
    "markdown": "Label every **blue** jar first.",
    "html": "Label every <b>blue</b> jar first.",
    "at sign": "Ask @someone to label the jar.",
    "underscore": "Label every blue_jar before shelving.",
}


@pytest.mark.parametrize("text", BAD.values(), ids=BAD.keys())
def test_bad_text(rt, text):
    reason = rt.problem(text)
    assert isinstance(reason, str) and reason.endswith(".")
    assert "\n" not in reason
    if isinstance(text, str):
        assert text not in reason


@pytest.mark.parametrize(
    "char",
    ["\u200b", "\u202e", "\u2066", "\ufeff", "\u00ad", "\u0430", "\U000e0041", "\t", "\n", "\x00"],
    ids=lambda char: f"U+{ord(char):04X}",
)
def test_hidden_or_foreign_character(rt, char):
    text = GOOD.replace("blue", f"bl{char}ue")
    reason = rt.problem(text)
    assert reason is not None
    assert reason == rt.problem(GOOD.replace("blue", "bl_ue"))


def test_rule_of_three_lines(rt):
    text = (
        "# Jars\n"
        "\n"
        "## Rules\n"
        "\n"
        "- **V1. Label every jar.** Use the blue\n"
        "  pen for this, and write the month\n"
        "  on the lid. *(yours, 2026-01-02)*\n"
        "- **V2. Shelve by month.**\n"
    )
    first, second = rt.rules_in(text)
    assert first == rt.Rule(
        "V1",
        4,
        7,
        "- **V1. Label every jar.** Use the blue pen for this, and write the month on the lid. *(yours, 2026-01-02)*",
        "Label every jar. Use the blue pen for this, and write the month on the lid.",
    )
    assert (second.id, second.start, second.end, second.body) == ("V2", 7, 8, "Shelve by month.")


def test_only_a_last_note_is_stripped(rt):
    (rule,) = rt.rules_in("## Rules\n- **V1. Label jars** *(blue)* then shelve them.\n")
    assert rule.body == "Label jars *(blue)* then shelve them."
    (rule,) = rt.rules_in("## Rules\n- **V1. Label jars** *(blue)* then shelve. *(yours)*\n")
    assert rule.body == "Label jars *(blue)* then shelve."


def test_two_prefixes(rt):
    rules = rt.rules_in("## Rules\n- **V7. Label jars.**\n- **VALIDATION-2. Count lids.**\n")
    assert [(rule.id, rule.body) for rule in rules] == [("V7", "Label jars."), ("VALIDATION-2", "Count lids.")]


@pytest.mark.parametrize(
    "after",
    ["\nMore text.\n", "### Lids\n", "- a plain item\n", "* a plain item\n", "3. a numbered item\n", "```\ncode\n```\n"],
)
def test_rule_ends_before(rt, after):
    (rule,) = rt.rules_in("## Rules\n- **V1. Label jars.**\n" + after)
    assert (rule.start, rule.end) == (1, 2)


def test_indented_list_item_is_part_of_the_rule(rt):
    (rule,) = rt.rules_in("## Rules\n- **V1. Label jars.**\n  - with a pen\n")
    assert (rule.start, rule.end) == (1, 3)


@pytest.mark.parametrize("heading", ["## Notes", "# Notes"])
def test_only_under_rules(rt, heading):
    text = f"- **V1. Before.**\n## Rules\n- **V2. Inside.**\n{heading}\n- **V3. After.**\n"
    assert [rule.id for rule in rt.rules_in(text)] == ["V2"]


def test_a_third_level_heading_stays_in_the_section(rt):
    text = "## Rules\n### Jars\n- **V1. Label jars.**\n### Lids\n- **V2. Count lids.**\n"
    assert [rule.id for rule in rt.rules_in(text)] == ["V1", "V2"]


def test_fenced_code_is_skipped(rt):
    text = (
        "```\n## Rules\n- **V1. Example only.**\n```\n"
        "## Rules\n"
        "~~~~\n## Not a heading\n~~~\n- **V2. Example only.**\n~~~~\n"
        "- **V3. Real rule.**\n"
    )
    (rule,) = rt.rules_in(text)
    assert (rule.id, rule.start, rule.end) == ("V3", 10, 11)


def test_inline_backticks_do_not_open_a_fence(rt):
    text = "## Rules\n```jar``` is a word here.\n- **V1. Label jars.**\n"
    assert [rule.id for rule in rt.rules_in(text)] == ["V1"]


def test_crlf_and_byte_order_mark(rt):
    text = "\ufeff## Rules\r\n- **V1. Label jars.** Use a\r\n  pen. *(yours)*\r\n\r\nEnd.\r\n"
    (rule,) = rt.rules_in(text)
    assert (rule.start, rule.end, rule.body) == (1, 3, "Label jars. Use a pen.")
    assert "\r" not in rule.text


@pytest.mark.parametrize(
    "text",
    ["", "# Jars\n\nNo rules here.\n", "## Rules\n\n- a plain item\n- **Bold** item\n", "- **V1. No section.**\n"],
)
def test_no_rules(rt, text):
    assert rt.rules_in(text) == []


def test_same_words(rt):
    assert rt.same_words("Label every jar.", "label EVERY-jar!")
    assert rt.same_words("Stra\u00dfe 9", "STRASSE9.")
    assert not rt.same_words("Label every jar.", "Label every lid.")
    assert not rt.same_words("Label 1 jar.", "Label 2 jar.")
    assert not rt.same_words("...", "!!")
    assert not rt.same_words("", "")


def test_rule_text_copies_identical():
    assert COPY.read_bytes() == MODULE.read_bytes()

"""Commit-gate waivers: parsing, matching, loading from git, and the CLI."""

import pytest

from findings import Finding
from waivers import WaiverError, match, parse, template, waivable

RULE = "example.iac.storage-default-key.storage-default-key"
GOOD = f'[[waiver]]\nrule = "{RULE}"\npaths = ["stacks/**/reports/*.tf"]\nreason = "Provider keys are the decision."\n'


def f(rule=RULE, path="stacks/dev/reports/main.tf", line=3, tool="semgrep"):
    return Finding.create(tool, rule, path, line, "medium", "m")


def entry(rule=f'"{RULE}"', paths='["stacks/a.tf"]', reason='"A decision."', extra=""):
    lines = ["[[waiver]]"]
    for key, value in (("rule", rule), ("paths", paths), ("reason", reason)):
        if value is not None:
            lines.append(f"{key} = {value}")
    return "\n".join(lines) + "\n" + extra


# --- matching -----------------------------------------------------------------------------------

def test_match_needs_exact_rule_and_path():
    ws = parse(GOOD)
    assert match(f(), ws) == ws[0]
    assert match(f(path="stacks/reports/main.tf"), ws)          # ** spans zero folders
    assert match(f(path="stacks/a/b/reports/main.tf"), ws)
    assert match(f(rule="example.iac.storage-default-key"), ws) is None
    assert match(f(rule=RULE.upper()), ws) is None
    assert match(f(path="stacks/dev/reports/sub/main.tf"), ws) is None
    assert match(f(path="other/stacks/dev/reports/main.tf"), ws) is None


def test_match_treats_other_characters_literally_and_case_sensitively():
    ws = parse(entry(paths='["stacks/[ab]?.tf"]'))
    assert match(f(path="stacks/[ab]?.tf"), ws)
    assert match(f(path="stacks/a1.tf"), ws) is None
    assert match(f(path="stacks/[AB]?.tf"), ws) is None


def test_match_tries_every_path_of_a_waiver():
    ws = parse(entry(paths='["stacks/a.tf", "modules/**"]'))
    assert match(f(path="modules/x/y.tf"), ws) == ws[0]


def test_only_semgrep_rule_findings_are_waivable():
    assert waivable(f())
    assert not waivable(f(tool="gitleaks"))
    assert not waivable(f(tool="osv-scanner"))
    assert not waivable(f(rule="semgrep.skipped-target", line=0))
    assert not waivable(f(rule="semgrep.skipped-target", line=3))
    assert not waivable(f(rule="unknown"))
    assert not waivable(f(line=0))


@pytest.mark.parametrize("finding", [
    f(tool="gitleaks"), f(rule="semgrep.skipped-target"), f(rule="unknown"), f(line=0),
])
def test_match_refuses_an_unwaivable_finding_even_when_named(finding):
    ws = parse(entry(rule=f'"{finding.rule}"', paths=f'["{finding.path}"]'))
    assert ws
    assert match(finding, ws) is None


# --- parsing ------------------------------------------------------------------------------------

BAD_PATHS = ["**/*.tf", "*.tf", "*/a.tf", "/abs/a.tf", "../a.tf", "stacks/../a.tf",
             "stacks\\a.tf", "stacks/a**/b.tf", "./a.tf", "", "stacks/", "stacks//a.tf",
             "C:/abs/a.tf"]

INVALID = {
    "broken toml": "[[waiver]\n",
    "byte order mark": "\ufeff" + GOOD,
    "unknown top-level key": "other = 1\n" + GOOD,
    "unknown entry key": entry(extra='expires = "never"\n'),
    "waiver as a table": GOOD.replace("[[waiver]]", "[waiver]"),
    "waiver as strings": 'waiver = ["a"]\n',
    "missing rule": entry(rule=None),
    "missing paths": entry(paths=None),
    "missing reason": entry(reason=None),
    "empty reason": entry(reason='""'),
    "blank reason": entry(reason='"  "'),
    "number reason": entry(reason="1"),
    "empty rule": entry(rule='""'),
    "wildcard rule": entry(rule='"example.*"'),
    "number rule": entry(rule="1"),
    "empty paths": entry(paths="[]"),
    "paths as string": entry(paths='"stacks/a.tf"'),
    "number path": entry(paths="[1]"),
    **{f"path {p!r}": entry(paths="['" + p + "']") for p in BAD_PATHS},
    "escape in rule": entry(rule='"example.\\u001b"'),
    "escape in paths": entry(paths='["stacks/\\u001b.tf"]'),
    "escape in reason": entry(reason='"A \\u001b decision."'),
    "deep nesting": "a = " + "[" * 5000,
    "huge number": "a = " + "9" * 5000,
    "one bad beside a good one": GOOD + entry(reason='""'),
}


@pytest.mark.parametrize("text", INVALID.values(), ids=INVALID.keys())
def test_invalid_files_raise(text):
    with pytest.raises(WaiverError):
        parse(text)


def test_byte_order_mark_is_named():
    with pytest.raises(WaiverError, match="byte order mark"):
        parse("\ufeff" + GOOD)


def test_empty_file_waives_nothing():
    assert parse("") == []


def test_crlf_text_parses():
    assert parse(GOOD.replace("\n", "\r\n")) == parse(GOOD)


def test_reason_may_span_lines_and_hold_tabs():
    ws = parse(entry(reason='"""One\ttab,\ntwo lines."""'))
    assert ws[0].reason == "One\ttab,\ntwo lines."


def test_template_names_rule_and_path_and_is_invalid_until_filled():
    text = template(f())
    assert RULE in text
    assert "stacks/dev/reports/main.tf" in text
    with pytest.raises(WaiverError, match="reason"):
        parse(text)
    filled = parse(text.replace('reason = ""', 'reason = "Decided."'))
    assert match(f(), filled) == filled[0]

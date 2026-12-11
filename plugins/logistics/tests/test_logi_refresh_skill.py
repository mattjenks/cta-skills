"""Text contract for the logistics:refresh skill."""

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ROOT = SKILLS / "refresh"
BUILTIN = {"preview_start", "navigate", "read_page", "get_page_text", "computer", "tabs_context", "tabs_create",
           "tabs_close"}
CHROME = {"navigate", "get_page_text", "read_page", "computer", "tabs_context_mcp", "tabs_create_mcp",
          "tabs_close_mcp"}
EVALS = ["blocked-page-keeps-status", "no-browser-says-none", "destination-filled-once",
         "collector-never-requests-access", "slow-page-is-not-blocked"]


def text() -> str:
    parts = [(ROOT / "SKILL.md").read_text()]
    parts += [p.read_text() for p in sorted((ROOT / "references").glob("*.md"))]
    return "\n".join(parts)


def norm(s: str) -> str:
    return " ".join(s.split())


def test_frontmatter():
    head = (ROOT / "SKILL.md").read_text().split("---")[1]
    assert re.search(r"^name: refresh$", head, re.M)
    desc = re.search(r"^description: (.*)$", head, re.M).group(1)
    assert len(desc) <= 400 and "Use when" in desc


def test_browser_order_and_tool_names():
    body = text()
    assert body.index("mcp__Claude_Browser__") < body.index("mcp__claude-in-chrome__")
    assert set(re.findall(r"mcp__Claude_Browser__(\w+)", body)) <= BUILTIN
    assert set(re.findall(r"mcp__claude-in-chrome__(\w+)", body)) <= CHROME


def test_forbidden_tools_are_named_only_with_never():
    flat = norm(text())
    for name in ("javascript_tool", "form_input"):
        assert name in flat, name
        for sentence in flat.split(". "):
            if name in sentence:
                assert "never" in sentence.lower(), (name, sentence)


def test_phrases():
    flat = norm(text())
    for phrase in ("--source 'carrier_page'", "refresh report", "--browser", "--blocked", "--since",
                   '"screenshot"', "read_page", "never a street address", "a delivery PIN", "`browser` is `none`",
                   "request_access", "attestation", "City, ST", "the `now` value", '"wait"',
                   "wait before you read", "one try in Chrome", "Powered and protected by"):
        assert phrase in flat, phrase
    assert "never mark a row refreshed when its page was not read" in flat.lower()
    assert "a block, never a status" in flat


def test_close_section_precedes_collector_section():
    body = (ROOT / "SKILL.md").read_text()
    close = re.search(r"^## .*Close the tabs.*$", body, re.M)
    coll = re.search(r"^## [^\n]*Collector mode.*?(?=^## )", body, re.M | re.S)
    assert close and coll and close.start() < coll.start()
    c = norm(coll.group(0)).lower()
    assert "refresh report" in c and "close the tabs" in c
    assert c.index("close the tabs") < c.index("refresh report")


def test_evals_exist():
    for name in EVALS:
        case = ROOT / "evals" / name
        assert (case / "case.yaml").is_file(), case
        assert (case / "prompt.md").is_file(), case
        assert list((case / "graders").glob("01-*.md")), case

"""Text contracts for the four inventory skills: the phrases and behaviors that must exist."""

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ALL_SKILLS = ["add", "log", "update", "check"]
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]
EVALS = {
    "add": ["order-with-spools", "refuses-printer-login"],
    "log": ["ambiguous-spool", "print-with-usage", "log-by-filament"],
    "update": ["undo-wrong-weigh", "note-is-data"],
    "check": ["remaining-question", "write-request-handed-off"],
}
SCRIPT = '"${CLAUDE_PLUGIN_ROOT}/scripts/inv.py"'


def text(skill: str) -> str:
    """SKILL.md plus its references, the whole instruction text of one skill."""
    root = SKILLS / skill
    parts = [(root / "SKILL.md").read_text()]
    parts += [p.read_text() for p in sorted((root / "references").glob("*.md"))]
    return "\n".join(parts)


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_skill_contract(skill):
    body = text(skill)
    head = (SKILLS / skill / "SKILL.md").read_text().split("---")[1]
    assert re.search(rf"^name: {skill}$", head, re.M)
    for phrase in ("inv.py", "access code", "more than five", "single quotes"):
        assert phrase in body.lower(), f"{skill}: missing {phrase!r}"
    lowered = body.lower()
    for term in FORBIDDEN:
        assert term not in lowered, f"{skill}: forbidden {term!r}"
    assert not re.search(r"\bfable\b", lowered)


def test_check_runs_no_write_command():
    body = text("check")
    for line in body.splitlines():
        if "inv.py" in line:
            assert not re.search(r"\b(add|edit|delete|import|undo|weigh)\b", line), line
    assert "inventory:update" in body


def test_check_runs_only_read_commands():
    body = text("check")
    for line in body.splitlines():
        if line.startswith("uv run"):
            after = line.split("inv.py\"", 1)[1].split()
            assert after[0] in {"report", "list", "show", "query", "export"} or after[1] == "list", line


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_commands_md_is_linked_and_single_quoted(skill):
    assert "references/commands.md" in (SKILLS / skill / "SKILL.md").read_text()
    ref = (SKILLS / skill / "references" / "commands.md").read_text()
    runs = [ln for ln in ref.splitlines() if ln.startswith("uv run")]
    assert runs, f"{skill}: no examples"
    for ln in runs:
        assert ln.startswith(f"uv run --script {SCRIPT} "), ln
        assert '"' not in ln.replace(SCRIPT, ""), f"double quote in argument: {ln}"


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_evals_exist(skill):
    for name in EVALS[skill]:
        case = SKILLS / skill / "evals" / name
        assert (case / "case.yaml").is_file(), case
        assert (case / "prompt.md").is_file(), case
        assert list((case / "graders").glob("01-*.md")), case


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_description_names_its_sentence(skill):
    head = (SKILLS / skill / "SKILL.md").read_text().split("---")[1]
    desc = re.search(r"^description: (.*)$", head, re.M).group(1)
    assert len(desc) <= 400
    assert "Use when" in desc

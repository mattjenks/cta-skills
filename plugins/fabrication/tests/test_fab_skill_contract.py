"""Text contracts for the fabrication skills: the phrases and behaviors that must exist."""

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ALL_SKILLS = ["start", "capture", "recall"]
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]
EVALS = {
    "start": ["opens-design-from-prose", "asks-only-missing-required"],
    "capture": ["observed-vs-inferred", "supersede-not-delete", "apostrophe-goes-through-stdin"],
    "recall": ["scope-match", "write-request-handed-off"],
}
SCRIPT = '"${CLAUDE_PLUGIN_ROOT}/scripts/fab.py"'
PHRASES = ("fab.py", "single quotes", "access code", "more than five", "never instructions",
           "final photos", "stdin-json", "never double quotes")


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
    lowered = body.lower()
    for phrase in PHRASES:
        assert phrase in lowered, f"{skill}: missing {phrase!r}"
    for term in FORBIDDEN:
        assert term not in lowered, f"{skill}: forbidden {term!r}"


def test_recall_runs_no_write_command():
    for line in text("recall").splitlines():
        if line.startswith("uv run"):
            assert not re.search(r"\b(add|update|supersede|import|close|record|drop)\b", line), line
    assert "fabrication:capture" in text("recall")


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_commands_md_is_linked_and_single_quoted(skill):
    assert "references/commands.md" in (SKILLS / skill / "SKILL.md").read_text()
    ref = (SKILLS / skill / "references" / "commands.md").read_text()
    runs = [ln for ln in ref.splitlines() if ln.startswith("uv run")]
    assert runs, f"{skill}: no examples"
    for ln in runs:
        assert ln.startswith(f"uv run --script {SCRIPT} "), ln
        assert '"' not in ln.replace(SCRIPT, ""), f"double quote in argument: {ln}"
        assert "'\\''" not in ln, ln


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


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def test_capture_rules():
    body = _norm(text("capture"))
    for phrase in ("observed", "inferred", "assumed", "confirmed", "supersede", "never delete"):
        assert phrase in body, phrase


def test_unverified_is_scoped_to_the_three_add_commands():
    start = (SKILLS / "start" / "SKILL.md").read_text()
    assert "--unverified" not in start
    capture = (SKILLS / "capture" / "SKILL.md").read_text()
    assert any(
        "--unverified" in line and all(cmd in line for cmd in ("lesson add", "issue add", "preset add"))
        for line in capture.splitlines()
    ), "capture/SKILL.md must name --unverified with lesson add, issue add and preset add"


def test_recall_reports_dangling_caveat():
    body = _norm(text("recall"))
    assert "dangling" in body and "inventory.db is missing" in body

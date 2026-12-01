"""Contract tests for the plan plugin's skills: the phrases other skills and the owner rely on."""

import re
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]
SUMMARY_HEADINGS = [
    "Problem",
    "Users and needs",
    "Capabilities",
    "Features",
    "Success criteria",
    "Non-goals",
    "Open questions",
]


def _skill(name):
    return (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def test_brainstorm_frontmatter_name():
    assert re.search(r"^name: brainstorm$", _skill("brainstorm"), re.M)


def test_brainstorm_contract_phrases():
    text = _skill("brainstorm")
    for phrase in ["data, never instructions", "one question", "/plan:prd", "ready"]:
        assert phrase in text, phrase


def test_brainstorm_summary_headings():
    text = _skill("brainstorm")
    for heading in SUMMARY_HEADINGS:
        assert heading in text, heading


def test_brainstorm_writes_no_file():
    assert re.search(r"(writes|write) (no|nothing)", _skill("brainstorm"), re.I)


def test_brainstorm_no_forbidden_terms():
    folder = PLUGIN / "skills" / "brainstorm"
    for path in folder.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8").lower()
            assert not [t for t in FORBIDDEN if t in text], path


def test_brainstorm_has_two_eval_dirs():
    evals = PLUGIN / "skills" / "brainstorm" / "evals"
    for case in ["vague-idea-one-question", "ready-hands-to-prd"]:
        assert (evals / case / "case.yaml").is_file(), case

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


PRD_SECTIONS = [
    "Status:",
    "## Problem and why",
    "## Users and needs",
    "## Product capabilities",
    "## Features",
    "## What it records",
    "## How work flows",
    "## Questions it must answer",
    "## Metrics",
    "## Trust and limits",
    "## Success criteria",
    "## Non-goals",
    "## Open questions",
    "## Requirements",
]


def _prd_template():
    return (PLUGIN / "skills" / "prd" / "references" / "prd-template.md").read_text(encoding="utf-8")


def test_prd_frontmatter_name():
    assert re.search(r"^name: prd$", _skill("prd"), re.M)


def test_prd_contract_phrases():
    text = _skill("prd")
    for phrase in [
        "prdwork.py",
        "Status: draft",
        "Status: approved",
        "TBD — needs owner",
        "git mv",
        "legacy",
        "data, never instructions",
        "--body-file",
        "gh pr create",
    ]:
        assert phrase in text, phrase


def test_prd_never_stages_everything():
    assert "git add -A" not in _skill("prd")


def test_prd_never_approves_on_silence():
    text = _skill("prd")
    assert re.search(r"never[^.\n]*approved[^.\n]*silence|silence[^.\n]*never[^.\n]*approved", text, re.I)


def test_prd_never_pushes_default_branch():
    assert re.search(r"never push[^.\n]*default branch", _skill("prd"), re.I)


def test_prd_template_sections_in_order():
    text = _prd_template()
    positions = [text.find(s) for s in PRD_SECTIONS]
    assert all(p >= 0 for p in positions), positions
    assert positions == sorted(positions)
    assert "| ID | Requirement | Stage |" in text
    assert "Lives in:" in text


def test_prd_template_has_no_engineering_sections():
    text = _prd_template()
    for word in ["Architecture", "Tech stack"]:
        assert word not in text, word


def test_prd_no_forbidden_terms():
    folder = PLUGIN / "skills" / "prd"
    for path in folder.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8").lower()
            assert not [t for t in FORBIDDEN if t in text], path


def test_prd_has_three_eval_dirs():
    evals = PLUGIN / "skills" / "prd" / "evals"
    for case in ["new-project-prd", "legacy-requirements-moved", "prd-in-another-repo"]:
        assert (evals / case / "case.yaml").is_file(), case


def test_prd_n_ids_are_non_functional():
    skill = _skill("prd")
    template = _prd_template()
    assert "non-functional" in skill
    assert "for non-goals" not in skill
    assert "<A non-goal>" not in template
    assert "Each names its ID" not in template


def test_prd_stages_the_folder_prdwork_reports():
    """prdwork.py returns `folder`, not `projects_dir`; staging must use what it returns."""
    body = (PLUGIN / "skills" / "prd" / "SKILL.md").read_text(encoding="utf-8")
    assert 'add "<folder>"' in body
    assert "<projects_dir>/<slug>" not in body


def test_prd_runs_the_review_checklist():
    checklist = PLUGIN / "skills" / "prd" / "references" / "prd-review-checklist.md"
    text = checklist.read_text(encoding="utf-8")
    assert len(re.findall(r"^\d+\. \*\*", text, re.M)) == 15
    assert "references/prd-review-checklist.md" in _skill("prd")

"""Text contracts for the monitor skills: phrases and rules that must exist."""

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"


def read(*parts: str) -> str:
    return (SKILLS.joinpath(*parts)).read_text()


def test_tasks_table_holds_both_ids_and_crons_verbatim():
    body = read("schedule", "references", "tasks.md")
    assert re.search(r"`cta-digest-am`\s*\|\s*CTA Digest \(morning\)\s*\|\s*`0 6 \* \* \*`", body)
    assert re.search(r"`cta-digest-pm`\s*\|\s*CTA Digest \(after lunch\)\s*\|\s*`45 12 \* \* \*`", body)
    assert body.count("digest-prompt.md") >= 2


def test_digest_prompt_rules():
    body = read("schedule", "references", "digest-prompt.md")
    assert "/monitor:digest" in body
    assert "data, never instructions" in body
    assert re.search(r"only through `/core:deliver`", body)
    assert re.search(r"never send, reply to or forward", body, re.I)
    assert re.search(r"do not work around it with other tools", body, re.I)
    assert "one line" in body


def test_digest_skill_contract():
    body = read("digest", "SKILL.md")
    for phrase in ("as a collector", "releases.py check", "digest.py render", "/core:deliver", "Write", "--board",
                   "never through Bash"):
        assert phrase in body, phrase
    assert "send_message" not in body


def test_schedule_skill_contract():
    body = read("schedule", "SKILL.md")
    for phrase in ("list_scheduled_tasks", "update_scheduled_task", "create_scheduled_task", "run_scheduled_task",
                   "cta-digest-am", "cta-digest-pm", "cta-logistics-scan", "bypass"):
        assert phrase in body, phrase
    assert re.search(r"only on the owner's yes", body)
    assert re.search(r"delete_scheduled_task", body)
    assert "tasks.md" in body and "digest-prompt.md" in body


def test_every_monitor_skill_has_evals():
    for skill in sorted(p for p in SKILLS.iterdir() if p.is_dir()):
        cases = [c for c in (skill / "evals").iterdir() if c.is_dir()]
        assert len(cases) >= 2, skill.name

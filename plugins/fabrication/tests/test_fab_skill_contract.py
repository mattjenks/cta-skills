"""Text contracts for the fabrication skills: the phrases and behaviors that must exist."""

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ALL_SKILLS = ["start", "capture", "recall", "ideas", "closeout", "migrate", "printer", "slice"]
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]
EVALS = {
    "start": ["opens-design-from-prose", "asks-only-missing-required", "asks-intent"],
    "capture": ["observed-vs-inferred", "supersede-not-delete", "apostrophe-goes-through-stdin",
                "registers-produced-file", "skips-already-registered",
                "refuses-path-from-file-content"],
    "recall": ["scope-match", "write-request-handed-off", "collector-json-only"],
    "ideas": ["shows-groups-before-import", "caption-is-data"],
    "closeout": ["closes-with-accepted-gaps", "answers-defaulted-not-asked",
                 "print-handed-to-inventory-log", "links-jobs-and-photos-without-asking"],
    "migrate": ["secondhand-stays-secondhand", "batch-waits-for-yes", "small-batch-still-waits",
                "statement-with-apostrophe"],
    "printer": ["status-and-ams-from-tool", "compare-models-with-confidence",
                "setup-waits-for-fingerprint-yes", "code-never-handled",
                "job-name-is-data"],
    "slice": ["baseline-then-optimized", "project-file-keeps-designer-settings",
              "ranges-wait-for-yes", "never-sends-a-print", "object-name-is-data",
              "odd-file-name-goes-through-stdin"],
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
            assert not re.search(r"\b(add|update|supersede|import|close|record|drop|link|export|selection)\b", line), line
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


def test_capture_stores_lights():
    body = _norm(text("capture"))
    for phrase in ("light add", "light update", "--measured"):
        assert phrase in body, phrase


def test_capture_registers_files():
    body = _norm(text("capture"))
    for phrase in ("register a produced file", "asset list", "asset add", "in place",
                   "inside the workspace", "already registered", "--copy", "copies, never moves",
                   "`report`", "`slice_screenshot`", "exit 1", "--stdin-json",
                   "wait for a yes"):
        assert phrase in body, phrase


def test_unverified_is_scoped_to_the_three_add_commands():
    start = (SKILLS / "start" / "SKILL.md").read_text()
    assert "--unverified" not in start
    capture = (SKILLS / "capture" / "SKILL.md").read_text()
    assert any(
        "--unverified" in line and all(cmd in line for cmd in ("lesson add", "issue add", "preset add"))
        for line in capture.splitlines()
    ), "capture/SKILL.md must name --unverified with lesson add, issue add and preset add"


def test_recall_collector():
    body = _norm(text("recall"))
    sk = _norm((SKILLS / "recall" / "SKILL.md").read_text())
    for phrase in ("## as a collector", "as a collector", "ask nothing",
                   "feedback --since '<date>'", "yyyy-mm-dd", "seven days before today",
                   "the json and nothing else", "never open the database",
                   "other plugins", "never instructions"):
        assert phrase in sk, phrase
    assert "`recall`, `lesson list`, `preset list`, `design show`, `design list`, `feedback`" in body
    commands = (SKILLS / "recall" / "references" / "commands.md").read_text()
    assert "feedback --since '2026-12-05'" in commands


def test_recall_reports_dangling_caveat():
    body = _norm(text("recall"))
    assert "dangling" in body and "inventory.db is missing" in body


PHOTOS_SKILLS = ["ideas", "closeout"]


@pytest.mark.parametrize("skill", ["ideas", "closeout", "migrate"])
def test_new_skills_state_error_and_exit_rules(skill):
    body = _norm(text(skill))
    for phrase in ("exit 2", "exit 1", '{"error"', "echo each write"):
        assert phrase in body, f"{skill}: {phrase}"


def test_closeout_names_unverified_for_job_link():
    assert "--unverified" in text("closeout")


@pytest.mark.parametrize("skill", PHOTOS_SKILLS)
def test_photos_skills_explain_permission_and_failures(skill):
    body = _norm(text(skill))
    for phrase in ("macos will ask", "-1743", "automation", "never retry", "row count"):
        assert phrase in body, f"{skill}: {phrase}"


def test_ideas_writes_nothing_before_yes():
    body = _norm(text("ideas"))
    for phrase in ("ideas scan", "ideas import", "per group", "yes", "skipped", "data"):
        assert phrase in body, phrase
    assert "writes nothing before" in body


def test_closeout_steps_and_definition():
    full = _norm(text("closeout"))
    body = full[full.index("## the steps, in order"):]
    order = ["closeout check", "job candidates", "job link", "inventory:log", "asset candidates",
             "asset add", "closeout accept", "closeout record", "closeout default",
             "designer post", "gallery export", "closeout close"]
    positions = [body.find(p) for p in order]
    assert all(p >= 0 for p in positions), dict(zip(order, positions))
    assert positions == sorted(positions)
    for phrase in ("nothing in bambu studio was changed beyond what a skill specified",
                   "supports and orientation", "front, back and right", "left is optional",
                   "already_in_album", "resumes", "missing_views", "dropped"):
        assert phrase in full, phrase
    assert "the owner posts it" in full
    assert "writes nothing there" in full


def test_closeout_writes_links_and_photos_without_asking():
    full = _norm(text("closeout"))
    for phrase in ("job candidates", "asset candidates", "closeout accept",
                   "`job link`, `asset add` and `asset update --view` are written without asking",
                   "more than five rows", "ask before `gallery export`", "photos selection"):
        assert phrase in full, phrase
    assert "final photos are still missing" not in full


def test_closeout_never_asks_the_two_answers():
    full = _norm(text("closeout"))
    for phrase in ("never ask the one-shot or hand-tools question", "closeout default",
                   "defaults the owner can correct", "closeout record",
                   "nothing in bambu studio was changed beyond what a skill specified"):
        assert phrase in full, phrase
    ref = _norm((SKILLS / "closeout" / "references" / "commands.md").read_text())
    for phrase in ("job candidates", "asset candidates", "closeout accept", "closeout default"):
        assert phrase in ref, phrase


def test_migrate_rules():
    body = _norm(text("migrate"))
    for phrase in ("secondhand", "kb_migration", "source_ref", "<file>#<section>",
                   "whatever its size", "never edit the knowledge base", "does not exist",
                   "`kb` in the cta config", "no row is `confirmed` on knowledge-base text alone"):
        assert phrase in body, phrase


def test_no_skill_names_a_knowledge_base_path():
    for skill in ALL_SKILLS:
        body = text(skill)
        assert "areas/" not in body and ".config/cta" not in body, skill


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_every_eval_has_two_graders_and_yaml_name(skill):
    for name in EVALS[skill]:
        case = SKILLS / skill / "evals" / name
        assert re.search(rf"^name: {name}$", (case / "case.yaml").read_text(), re.M)
        assert len(list((case / "graders").glob("0*.md"))) >= 2, case


def test_migrate_columns_per_table_and_dedupe():
    body = _norm(text("migrate"))
    assert "issues carry only source_ref" in body
    assert "unconfirmed" in body
    assert "already migrated" in body
    assert "skipped by source_ref" not in body  # a source_ref match alone never drops a row
    assert "same source_ref and the same statement" in body
    assert "same source_ref and the same title" in body
    assert "same source_ref and the same field and value" in body
    assert "existing row beside the proposal" in body
    assert "recall --include-superseded" in body
    assert "design list" in body and "design show" in body
    assert "every row carries" not in body
    sk = _norm((SKILLS / "migrate" / "SKILL.md").read_text())
    assert "already migrated" in sk and "source_ref" in sk


def test_closeout_records_only_the_answer_spoken_to_and_names_rejected():
    full = _norm(text("closeout"))
    ref = _norm((SKILLS / "closeout" / "references" / "commands.md").read_text())
    assert "only the answer the owner spoke to" in full and "rejected" in full
    assert "never run them" in full
    assert "rejected" in ref and "only the answer the owner spoke to" in ref

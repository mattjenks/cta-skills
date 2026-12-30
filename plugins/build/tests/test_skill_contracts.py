"""Text contracts for the front-of-loop skills: the phrases and behaviors that must exist."""

import re
from pathlib import Path

import pytest

import platform_env

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ALL_SKILLS = ["prime", "design", "plan", "implement", "validate", "secure", "review",
              "commit", "pr", "review-pr", "retro", "debug", "fix-issue", "loop", "doctor"]


def text(skill: str) -> str:
    """SKILL.md plus its references, the whole instruction text of one skill."""
    root = SKILLS / skill
    parts = [(root / "SKILL.md").read_text(encoding="utf-8")]
    parts += [p.read_text(encoding="utf-8") for p in sorted((root / "references").glob("*.md"))]
    return "\n".join(parts)


def has(skill: str, *patterns: str) -> None:
    body = text(skill)
    for pattern in patterns:
        assert re.search(pattern, body, re.I | re.S), f"{skill}: missing /{pattern}/"


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_skill_exists_with_matching_name(skill):
    head = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
    assert re.search(rf"^name: {skill}$", head, re.M)


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_no_fable_and_no_persona(skill):
    body = text(skill).replace((SKILLS / "implement/references/models.md").read_text(encoding="utf-8"), "")
    assert not re.search(r"\bfable\b", body, re.I)
    assert not re.search(r"\bjax\b", body, re.I)


# --- prime ---


def test_prime_scope_argument_and_sources():
    has("prime", r"backend", r"frontend", r"README", r"manifest", r"git log")


def test_prime_writes_nothing():
    has("prime", r"writes nothing|read-only|do not write")


# --- design ---


def test_design_resolves_the_knowledge_base():
    has(
        "design",
        r"/core:init-kb",
        r"record_project|kbwork\.py project",
        r"open_build|kbwork\.py open",
        r"write_pointer|--repo",
        r"unmapped|not mapped",
    )


def test_design_paths_in_the_knowledge_base():
    has("design", r"<folder>/<topic>-design\.md", r"worktree")
    assert not re.search(r"<projects_dir>/<slug>/<topic>-design\.md", text("design"))


def test_design_stop_and_classification():
    has(
        "design",
        r"STOP",
        r"approves? the design",
        r"Normal[^.]*STOP|STOP[^.]*normal",
        r"Small: plan review skipped",
        r"Small: design review skipped",
        r"Status: approved — Small \(no owner review\)",
        r"5 files or fewer",
        r"no new production dependency",
        r"security boundary",
        r"allow/block|allow or block",
        r"override",
    )


def test_design_reads_the_prd():
    has(
        "design",
        r"prd\.md",
        r"Status: approved",
        r"/plan:prd",
        r"carry on",
        r"cite",
        r"## Proposed requirements",
    )
    assert not re.search(r"prd\.md.{0,40}\brow\b", text("design"), re.I | re.S)


def test_design_defaults_to_one_pull_request():
    has("design", r"one build with one code pull request", r"## Pull requests", r"backlog\.md", r"references/pull-requests\.md")
    assert "Chunk" not in text("design")


def test_pull_request_rules_separate_tasks_stops_and_prs():
    rules = " ".join((SKILLS / "design/references/pull-requests.md").read_text(encoding="utf-8").split())
    assert "A task gets no pull request. A stop gets no pull request" in rules
    for reason in ("It must land first", "It needs its own approval", "The repo requires it", "It is in another repo",
                   "The owner asks for it"):
        assert reason in rules
    for skill in ("implement", "loop"):
        assert "../design/references/pull-requests.md" in text(skill), skill


def test_task_size_is_not_an_approval_gate():
    fmt = (SKILLS / "plan/references/plan-format.md").read_text(encoding="utf-8")
    assert "reviewer's gate" not in fmt and "could reject one" not in text("plan")
    assert "do not decide task boundaries" in " ".join(fmt.split())


def test_pr_updates_an_open_pr_and_lists_changes_by_task():
    has("pr", r"one code PR", r"already has\s+an open PR", r"Changes by task")


def test_design_issue_builds_always_stop():
    has("design", r"issue[^.]*STOP|STOP[^.]*issue", r"whatever (its|the) size")


def test_design_owner_override():
    has("design", r"\"stop\"[^.]*make it normal|make it normal[^.]*\"stop\"", r"before (/build:)?implement")


def test_design_commits_and_pushes_the_worktree_after_approval():
    has("design", r"commit", r"push", r"after (Matt|the owner) approves|after approval")
    has("design", r"never (push|check out)[^.]*(main|default)|never push to")


def test_design_has_accepted_gaps_and_no_builder_check():
    has("design", r"Accepted gaps", r"\.\./implement/references/models\.md")
    assert "builder check" not in text("design").lower()
    assert not (SKILLS / "design/references/builder-check.md").exists()


def test_design_credits_superpowers():
    assert "Adapted from obra/superpowers" in (SKILLS / "design/SKILL.md").read_text(encoding="utf-8")


# --- plan ---


def test_plan_normal_only():
    has("plan", r"small", r"implement", r"skip")


def test_plan_writes_topic_plan_md_in_the_build_folder():
    has("plan", r"<folder>/<topic>-plan\.md", r"plan-format\.md")
    body = (SKILLS / "plan/SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"<projects_dir>/<slug>/<topic>-plan", body)


def test_plan_format_has_required_sections():
    fmt = (SKILLS / "plan/references/plan-format.md").read_text(encoding="utf-8")
    for needle in ("Global Constraints", "Review Focus", "Files:", "Interfaces", "failing test"):
        assert needle in fmt, needle
    assert re.search(r"five|5 ", fmt, re.I)
    assert "## Threat model" in fmt and "## Threat model and accepted gaps" not in fmt


def test_plan_stops_only_for_dependencies_and_unresolved_review():
    has(
        "plan",
        r"STOP[^.]*production dependenc|production dependenc[^.]*STOP",
        r"STOP[^.]*CHANGES REQUESTED|CHANGES REQUESTED[^.]*STOP",
        r"new production dependency",
        r"name",
        r"version",
        r"license",
        r"reason",
    )
    assert not re.search(r"approves? the plan", text("plan"), re.I)


def test_plan_review_by_reviewer_two_rounds_and_status_line():
    has(
        "plan",
        r"/build:secure plan",
        r"APPROVED",
        r"CHANGES REQUESTED",
        r"at most two|at most 2",
        r"Status: approved \(plan review",
        r"Critical or High[^.]*CHANGES REQUESTED[^.]*whatever",
        r"Owner verified \(",
        r"only after the owner answers",
    )


def test_plan_writes_no_requirement():
    body = (SKILLS / "plan/SKILL.md").read_text(encoding="utf-8")
    for m in re.finditer(r"prd\.md", body):
        line = body[body.rfind("\n", 0, m.start()) + 1 : body.find("\n", m.end())]
        assert re.search(r"read|from", line, re.I), line
    assert not re.search(r"(add|write)[^.\n]*rows[^.\n]*prd\.md", body, re.I)


def test_plan_credits_both_sources():
    body = (SKILLS / "plan/SKILL.md").read_text(encoding="utf-8") + (SKILLS / "plan/references/plan-format.md").read_text(encoding="utf-8")
    assert "Adapted from obra/superpowers" in body
    assert "Adapted from coleam00/skills" in body


DISPATCH = re.compile(
    r"(dispatch\w*|spawn\w*|use an?)\s[^.]*\b(subagents?|reviewers?|builders?|implementers?)\b", re.I | re.S
)


def undeclared_dispatches(body: str) -> list[str]:
    """Sentences that dispatch a subagent without naming a model and linking models.md."""
    bad = []
    for sentence in re.split(r"(?<=\.)\s+(?=[A-Z*])", body):
        if DISPATCH.search(sentence) and not (
            re.search(r"\b(haiku|sonnet|opus)\b", sentence, re.I) and "models.md" in sentence
        ):
            bad.append(" ".join(sentence.split()))
    return bad


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_every_dispatch_names_its_model_and_links_models_md(skill):
    assert undeclared_dispatches((SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")) == []


def test_dispatch_check_fails_when_a_dispatch_names_no_model():
    fixture = (
        "Dispatch a fresh subagent on sonnet (model map: `../implement/references/models.md`) to check.\n\n"
        "Then dispatch a subagent to research the library.\n"
    )
    assert undeclared_dispatches(fixture) == ["Then dispatch a subagent to research the library."]


# --- approval status line ---


def test_design_writes_status_line_before_committing():
    body = (SKILLS / "design/SKILL.md").read_text(encoding="utf-8")
    assert "Status: approved — Small" in body and "Status: approved — Normal" in body
    assert body.index("Status: approved") < body.index("docs(<slug>): design for <topic>")


def test_plan_reads_status_line_and_refuses_without_approval():
    pre = (SKILLS / "plan/SKILL.md").read_text(encoding="utf-8").split("## 1.")[0]
    assert "Status: approved" in pre
    assert re.search(r"missing|absent|no `?Status", pre, re.I)
    assert re.search(r"refuse|stop", pre, re.I)
    assert re.search(r"Small[^\n]*/build:implement", pre, re.S)


def test_design_push_step_handles_no_remote_and_failure():
    step = (SKILLS / "design/SKILL.md").read_text(encoding="utf-8").split("## 7.")[1]
    assert re.search(r"no (git )?remote", step, re.I)
    assert re.search(r"push fails|fails|failed", step, re.I)
    assert re.search(r"keep the commit", step, re.I)


def test_dispatch_check_catches_reviewer_phrasing():
    assert undeclared_dispatches("Dispatch a reviewer with the package.") != []
    assert undeclared_dispatches("Dispatch a builder to do it.") != []


# --- implement ---


def test_implement_reads_the_approval_status():
    has(
        "implement",
        r"Status: approved — Small",
        r"Status: approved — Normal",
        r"<topic>-plan\.md",
        r"/build:design",
        r"refuse",
    )


def test_implement_reads_the_build_folder_with_a_fallback():
    has(
        "implement",
        r"<folder>/<topic>-design\.md",
        r"<folder>/<topic>-plan\.md",
        r"an older build may still keep them in the project folder",
        r"plan[^.]*Status: approved|Status: approved[^.]*plan",
    )


def test_implement_accepts_only_owner_verified_dependencies():
    has("implement", r"Owner verified \(", r"never from (the )?design")


def test_implement_never_asks_the_execution_method():
    has("implement", r"never ask[^.]*(method|how to execute)|do not ask[^.]*(method|how to execute)")


def test_implement_uses_helpers_and_ledger():
    has("implement", r"workspace\.py", r"progress\.md", r"build\.folder|<folder>", r"package")


def test_implement_loop_shape():
    has(
        "implement",
        r"tests? first",
        r"spec check",
        r"2 rounds|two rounds",
        r"open at PR",
        r"commit",
        r"push",
        r"worktree",
    )


def test_implement_production_dependency_stop():
    has("implement", r"STOP", r"production dependenc", r"dev(elopment)? group", r"manifest")


def test_implement_usage_gate():
    has(
        "implement",
        r"weekly",
        r"90%",
        r"5-hour.{0,120}(never|not|does not)",
        r"before (each|dispatching|the) task|task boundary",
        r"reset",
        r"progress\.md",
        r"resume /build:implement from",
        r"Weekly",
    )


def test_implement_pins_ledger_header():
    header = "| # | Task | Status | Base | Head | Review rounds | Notes |"
    assert header in (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")


def test_implement_no_hand_off():
    has("implement", r"80%", r"compaction", r"compact_resume")
    body = text("implement")
    for pattern in (r"## \d+\. Hand-off", r"40%", r"every 3 tasks|three tasks"):
        assert not re.search(pattern, body, re.I), f"implement: still matches /{pattern}/"


def test_implement_passes_paths_not_content():
    has("implement", r"paths?, never (pasted )?content|never paste")


def test_implement_reviewer_default_sonnet_opus_narrow():
    has("implement", r"models\.md")
    models = (SKILLS / "implement/references/models.md").read_text(encoding="utf-8")
    assert re.search(r"reviewer[^|]*\|\s*sonnet", models, re.I)
    assert not re.search(r"touch hooks, guards, auth or secrets", models)
    assert re.search(r"Critical", models)
    assert re.search(r"fable[^.]*owner'?s? (explicit )?approval", models, re.I)


def test_implement_references_exist_and_fix_loop_is_two_rounds():
    for name in ("implementer-prompt.md", "reviewer-prompt.md", "re-review-prompt.md", "fix-loop.md"):
        assert (SKILLS / "implement/references" / name).is_file(), name
    fix = (SKILLS / "implement/references/fix-loop.md").read_text(encoding="utf-8")
    assert re.search(r"[Tt]wo rounds", fix) and re.search(r"[Nn]ever start round 3", fix)
    assert re.search(r"open at PR", fix) and re.search(r"Opus is not used", fix)


def test_implement_credits_sources():
    body = text("implement")
    assert "Adapted from obra/superpowers" in body
    assert "Adapted from coleam00/skills" in body


def test_implement_builder_tests_first_and_prompts_use_paths():
    impl = (SKILLS / "implement/references/implementer-prompt.md").read_text(encoding="utf-8")
    assert re.search(r"failing test|RED", impl)
    assert re.search(r"report", impl, re.I) and re.search(r"DONE_WITH_CONCERNS", impl)
    rev = (SKILLS / "implement/references/reviewer-prompt.md").read_text(encoding="utf-8")
    assert re.search(r"Critical", rev) and re.search(r"Important", rev)


# --- validate ---


def test_validate_detects_and_runs_commands():
    has("validate", r"test", r"type", r"lint", r"pyproject|package\.json", r"Makefile|justfile")


def test_validate_reports_one_verdict_with_failing_output():
    has("validate", r"\bPASS\b", r"\bFAIL\b", r"failing output", r"one verdict|single verdict")


def test_validate_reports_only_what_it_ran():
    has("validate", r"evidence|ran this turn|fresh")
    assert "A background command this skill started counts when it finishes." in one_line("validate")


def test_validate_credits_sources():
    body = text("validate")
    assert "Adapted from obra/superpowers" in body
    assert "Adapted from coleam00/skills" in body


# --- fix round 1 ---


def _step_positions(body, *titles):
    return [body.index(f"**{t}.**") for t in titles]


def test_implement_dependency_check_runs_after_fix_loop_and_validate_before_push():
    body = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    pos = _step_positions(body, "Fix loop", "Validate", "Dependency check", "Push and ledger")
    assert pos == sorted(pos)
    check = body[pos[2] : pos[3]]
    assert re.search(r"before the push", check, re.I)
    assert re.search(r"BASE\.\.HEAD", check)
    assert re.search(r"STOP", check)
    assert re.search(r"fix", check, re.I)


def test_builder_commits_locally_and_package_follows_the_commit():
    body = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    build, review = _step_positions(body, "Build", "Review")
    assert build < review
    assert re.search(r"commits? (its|the) (task )?work", body[build:review], re.I)
    assert not re.search(r"commits nothing", body)
    assert "package PLAN BASE HEAD" in body[review:]
    prompt = (SKILLS / "implement/references/implementer-prompt.md").read_text(encoding="utf-8")
    assert re.search(r"commit[^.\n]*(conventional|locally)", prompt, re.I)
    assert re.search(r"do not push", prompt, re.I)
    assert not re.search(r"do not commit", prompt, re.I)


def test_no_history_rewriting_in_implement():
    assert not re.search(r"\b(amend\w*|squash\w*|rebas\w*|force[- ]push\w*)\b", text("implement"), re.I)


def test_implement_stops_on_default_branch_and_unknown_usage():
    has(
        "implement",
        r"default branch[^.]*stop|stop[^.]*default branch",
        r"no usage tool|usage tool[^.]*(unavailable|not available)",
        r"context[^.]*unknown",
    )


def test_rereview_floor_is_sonnet_not_haiku():
    models = (SKILLS / "implement/references/models.md").read_text(encoding="utf-8")
    row = next(l for l in models.splitlines() if "re-review" in l.lower() and l.startswith("|"))
    assert "haiku" not in row and row.rstrip().endswith("| sonnet |")
    haiku_row = next(l for l in models.splitlines() if l.startswith("| Builder when"))
    assert "re-review" not in haiku_row.lower()
    assert re.search(r"re-review[^.]*sonnet", models, re.I)
    for name in ("re-review-prompt.md", "fix-loop.md"):
        body = (SKILLS / "implement/references" / name).read_text(encoding="utf-8")
        assert not re.search(r"\bhaiku\b", body, re.I), name
        assert "models.md" in body, name


def test_fix_loop_never_blocks_a_task_on_review_findings():
    fix = (SKILLS / "implement/references/fix-loop.md").read_text(encoding="utf-8")
    assert re.search(r"[Nn]ever mark a task `?blocked`? for open review findings", fix)
    skill = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"open at PR", skill) and "fix-loop.md" in skill


def test_implement_small_path_has_a_working_workspace_story():
    body = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"Small[^.]*brief[^.]*by hand", body, re.S)
    assert re.search(r"(workspace|package)[^.]*design file|design file[^.]*(workspace|package)", body, re.S)


# --- fix round 3 ---


def test_default_branch_check_precedes_builder_dispatch():
    body = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    build = body.index("**Build.**")
    early = body[:build]
    assert re.search(r"default branch[^.]*stop|stop[^.]*default branch", early, re.I | re.S)
    assert re.search(r"git (-C \S+ )?(branch --show-current|rev-parse --abbrev-ref)", early)
    assert re.search(r"default branch[^.]*stop|stop[^.]*default branch", body[body.index("**Push and ledger.**") :], re.I | re.S)


def test_fix_diff_comes_from_the_commit_range_not_working_tree():
    fix = (SKILLS / "implement/references/fix-loop.md").read_text(encoding="utf-8")
    assert re.search(r"pre-fix (sha|head)", fix, re.I)
    assert re.search(r"workspace\.py\" package PLAN <pre-fix-sha> HEAD|package PLAN <pre-fix-sha> HEAD", fix)
    assert not re.search(r"`git diff` the fix", fix)
    rr = (SKILLS / "implement/references/re-review-prompt.md").read_text(encoding="utf-8")
    assert not re.search(r"git diff <before-fix-sha> HEAD", rr) or "package" in rr


def test_ledger_head_recorded_right_after_builder_commit():
    body = (SKILLS / "implement/SKILL.md").read_text(encoding="utf-8")
    build, review = _step_positions(body, "Build", "Review")
    assert re.search(r"record[^.]*`?head`?[^.]*ledger|ledger[^.]*`?head`?", body[build:review], re.I | re.S)


# --- secure and review (task 8) ---

CHECK_SKILL = SKILLS.parent.parent / "core/skills/create-skill/scripts/check_skill.py"


def test_secure_scan_stop_and_status_rules():
    has(
        "secure",
        r"full_scan|secure\.py scan",
        r"checklist\.md",
        r"opus.{0,80}models\.md",
        r"injection", r"authn|authentication", r"secrets", r"deserializ", r"path traversal", r"SSRF",
        r"unsafe shell", r"crypto", r"prompt injection",
        r"failing test", r"diff_hash",
        r"STOP[^.]*install|install[^.]*STOP",
        r"never skip",
        r"proposed-false-positive",
        r"false-positive[^.]*accepted-risk|accepted-risk[^.]*false-positive",
        r"network",
        r"p/default",
    )


def test_secure_plan_mode_returns_a_verdict_and_adds_gaps_to_the_design():
    has(
        "secure",
        r"APPROVED",
        r"CHANGES REQUESTED",
        r"From the plan review",
        r"## Accepted gaps",
        r"## Threat model",
        r"Verdict:",
        r"every design part has a task",
    )
    assert "## Threat model and accepted gaps" not in text("secure")


def test_secure_builder_only_proposes():
    has(
        "secure",
        r"never write[^.]*(false-positive|accepted-risk)",
        r"review[^.]*closes",
        r"accepted risk[^.]*stays `?open`?",
    )
    assert not re.search(r"hook", (SKILLS / "secure" / "SKILL.md").read_text(encoding="utf-8"), re.I)


def test_review_closes_proposed_false_positives():
    for name in ("review", "review/references/final-review"):
        body = (SKILLS / f"{name}.md" if "/" in name else SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
        for pattern in (
            r"proposed-false-positive",
            r"closed_by",
            r"reason",
            r"never `?accepted-risk`?",
            r"back to `?open`?",
        ):
            assert re.search(pattern, body, re.I | re.S), f"{name}: missing /{pattern}/"
    has("review", r"builder never closes", r"secure\.py\" verify|secure\.py verify")
    has(
        "review",
        r"<folder>/security\.json.{0,40}\[FINDINGS_PATH\]",
        r"apply the reviewer's answer",
        r"do not judge",
        r"exit 6",
    )
    ref = (SKILLS / "review/references/final-review.md").read_text(encoding="utf-8")
    for pattern in (r"\[FINDINGS_PATH\]", r"`close`", r"`reopen`"):
        assert re.search(pattern, ref), f"final-review: missing /{pattern}/"


def test_no_finding_guard_prose_anywhere():
    for skill in ALL_SKILLS:
        assert not re.search(r"finding[-_]guard", text(skill), re.I), skill


def test_secure_credits_sources():
    assert "Adapted from obra/superpowers" in text("secure")
    assert "Adapted from coleam00/skills" in text("secure")


def test_review_final_review_shape():
    has(
        "review",
        r"final-review\.md",
        r"opus.{0,80}models\.md",
        r"open at PR",
        r"two fix rounds|2 fix rounds|at most two",
        r"scoped",
        r"pr-notes\.md",
        r"Proposed requirements",
        r"sonnet",
        r"Critical",
        r"check_skill\.py",
        r"evals",
        r"budget",
    )
    assert (SKILLS / "review/references/final-review.md").is_file()
    assert "Known gaps" not in text("review")


def test_review_grades_against_the_design_gaps_and_lists_plan_review_waves():
    has(
        "review",
        r"Accepted gaps",
        r"Threat model",
        r"Open findings[^.]*Proposed requirements",
    )
    assert re.search(r"<folder>/<topic>-design\.md|\[DESIGN_PATH\]", text("review"))
    ref = (SKILLS / "review/references/final-review.md").read_text(encoding="utf-8")
    assert re.search(r"From the plan review", ref)
    assert re.search(r"list[^.]*(never|not)[^.]*drop|never silently drop|not silently drop", ref, re.I)


def test_review_credits_sources():
    assert "Adapted from obra/superpowers" in text("review")
    assert "Adapted from coleam00/skills" in text("review")


def test_secure_and_review_stay_in_their_lane():
    assert not re.search(r"\bfable\b", text("secure") + text("review"), re.I)


# --- task 8 fix round 1 ---


def test_secure_has_one_flow_rescan_on_finish_no_stamp():
    body = text("secure")
    assert "stamp" not in body
    finish = (SKILLS / "secure/SKILL.md").read_text(encoding="utf-8").split("## 5.")[1]
    assert re.search(r"secure\.py\" scan", finish)
    assert re.search(r"final head|final branch", finish)
    assert re.search(r"reopen", body, re.I) and re.search(r"not rediscovered", body)


def test_review_locates_core_check_skill_and_reports_when_missing():
    body = text("review")
    assert "<plugins>" not in body
    assert re.search(r"CLAUDE_PLUGIN_ROOT\}/\.\./core/skills/create-skill/scripts/check_skill\.py", body)
    assert re.search(r"CLAUDE_PLUGIN_ROOT\}/\.\./\.\./core/\*/skills/create-skill/scripts/check_skill\.py", body)
    assert re.search(r"missing[^.]*(finding)[^.]*never skip|never skip[^.]*silently", body, re.I | re.S)


# --- commit, pr, review-pr, retro, debug, fix-issue, loop ---


def test_commit_is_one_conventional_commit():
    has("commit", r"conventional", r"one commit|a single commit", r"never (amend|rewrite)|do not amend",
        r"never push|does not push|do not push", r"git diff --staged|git diff --cached|staged")


def test_pr_verifies_security_json_with_the_script():
    has("pr", r"secure\.py\" verify|secure\.py verify", r"diff_hash", r"open")


def test_pr_lists_closures_and_open_findings_and_never_writes_closures():
    has(
        "pr",
        r"proposed-false-positive",
        r"Do not stop",
        r"Open findings",
        r"Known gaps",
        r"closed_by",
        r"never writes? `?false-positive`?|never writes? [^.]*accepted-risk",
        r"closures\.md",
        r"reviewer closure|closed by the reviewer|review closed",
        r"/build:review",
        r"merg[^.]*Open findings|Open findings[^.]*merg",
    )
    body = text("pr")
    assert not re.search(r"finding[-_]guard|hook|owner applies|apply[\s\S]{0,80}themselves", body, re.I)


def test_pr_reads_gaps_from_the_design_and_lists_proposed_requirements():
    has(
        "pr",
        r"Known gaps[^.]*(design|Accepted gaps)|(design|Accepted gaps)[^.]*Known gaps",
        r"Accepted gaps",
        r"Proposed requirements",
        r"From the plan review",
        r"not owner-approved",
    )


def test_pr_pushes_and_opens_two_linked_prs_then_clears_pointer_last():
    body = text("pr")
    has("pr", r"gh pr create", r"knowledge-base", r"each (PR )?link", r"clear_pointer|kbwork\.py close|clear the pointer")
    assert body.lower().rfind("clear") > body.find("gh pr create")
    has("pr", r"no remote", r"skip", r"never push to (the )?(default|main)", r"merges? (are|is) (the owner|Matt)'?s|never merge")


def test_pr_clear_pointer_is_last_step():
    last = (SKILLS / "pr/SKILL.md").read_text(encoding="utf-8").split("\n## ")[-1]
    assert re.search(r"pointer", last.splitlines()[0], re.I) and "clear" in last


def test_pr_turns_on_auto_fix_and_archive_for_the_code_pr():
    has("pr", r"get_status", r"bind_pr", r"set_monitor", r"auto_fix: true", r"address_comments: true",
        r"auto_archive_on_close: true", r"standing request", r"attended or unattended",
        r"[Nn]ever set auto-merge", r"never bind or watch the knowledge-base PR",
        r"never retry through another session", r"(missing|refuses)[^.]*continue")
    skill = (SKILLS / "pr/SKILL.md").read_text(encoding="utf-8")
    sec4 = skill.split("\n## 4.")[1].split("\n## 5.")[0]
    assert sec4.find("set_monitor") > sec4.find("gh pr edit") > sec4.find("gh pr create") > -1
    assert re.search(r"set_monitor` with the code PR's `url`", sec4)


def test_review_pr_drafts_then_posts_after_confirmation():
    has("review-pr", r"gh pr (view|diff)", r"draft", r"confirm", r"gh pr review|gh api", r"sonnet",
        r"\.\./implement/references/models\.md")


def test_retro_contents_and_event():
    has(
        "retro",
        r"retro\.md",
        r"plan vs\.? actual|plan against actual",
        r"corrections",
        r"slow",
        r"severity",
        r"categor",
        r"fix rounds",
        r"gates",
        r"retro_event\.py",
        r"--file",
        r"exit 1|unreachable",
        r"not\s+block|never\s+block",
    )


def test_retro_reads_the_design_and_plan_from_the_folder():
    has("retro", r"<folder>/<topic>-design\.md|`<topic>-design\.md`", r"<topic>-plan\.md")
    gather = (SKILLS / "retro/SKILL.md").read_text(encoding="utf-8").split("## 2.")[1].split("## 3.")[0]
    assert gather.count("project folder") == 1 and "older build" in gather


def _only_negative_rating_lines(body: str) -> bool:
    """Every line that mentions a rating says there is none."""
    return all(re.search(r"\bnever\b|\bno\b", line, re.I)
               for line in body.splitlines() if re.search(r"rating", line, re.I))


def test_retro_on_demand_never_asks_a_rating():
    body = text("retro")
    has("retro", r"when the owner asks|only on request", r"no other skill runs", r"never stops for input",
        r"findings_critical", r"findings_important", r"findings_minor", r"fix_rounds")
    assert "1 to 5" not in body and "1-5" not in body
    assert _only_negative_rating_lines(body)
    template = (SKILLS / "retro" / "references" / "retro-template.md").read_text(encoding="utf-8")
    assert "## Rating" not in template and '"rating"' not in template


def test_retro_commits_after_merge_in_a_new_worktree():
    has("retro", r"live knowledge-base checkout", r"worktree add", r"docs/<slug>-retro-<topic>", r"never push to the default")


def test_loop_and_pr_never_run_retro():
    for skill in ("loop", "pr"):
        body = text(skill)
        assert not re.search(r"^\s*\d+\.\s+`/build:retro`", body, re.M), skill
        assert not re.search(r"point to\s+`/build:retro`", body), skill
        assert _only_negative_rating_lines(body), skill


def test_debug_root_cause_before_fix():
    has("debug", r"root cause", r"before (any|a) fix|no fix until|never (propose|attempt)", r"hypothes",
        r"failing test", r"sonnet", r"\.\./implement/references/models\.md")


def test_debug_credits_superpowers():
    assert "Adapted from obra/superpowers skills/systematic-debugging" in (SKILLS / "debug/SKILL.md").read_text(encoding="utf-8")


def test_fix_issue_chain():
    has("fix-issue", r"gh issue view", r"/build:debug", r"/build:loop|the loop", r"small", r"normal",
        r"5 files or fewer")


def test_fix_issue_prd_impact_and_guards():
    body = text("fix-issue")
    has(
        "fix-issue",
        r"## PRD impact",
        r"prd\.md",
        r"#<n>",
        r"add[^.]*remove[^.]*change|adds?, removes?,? or changes?",
        r"left\s+alone",
        r"bug fix",
        r"does not specify|unspecified|not specif",
        r"no PRD entry|needs? no PRD",
        r"always stops? for (the owner's )?design approval|always STOPs? for (the owner's )?design approval",
        r"never (removes?|weakens?)[^.]*non-goal[^.]*anti-goal[^.]*security",
        r"design step[^.]*prd\.md|prd\.md[^.]*design step",
        r"commit[^.]*with the design",
        r"PRD changes \(#<n>\)",
    )
    assert re.search(r"/build:loop.{0,250}passing.{0,120}always stops", body, re.I | re.S)


def test_design_issue_small_status_and_handoff():
    body = text("design")
    has("design", r"Status: approved — Small(?! \()", r"owner approves[^.]*Small|Small[^.]*owner approves")
    assert re.search(r"/build:implement", body[body.index("Status: approved — Small"):])


def test_secure_plan_rerun_dedupes():
    body = text("secure")
    plan = body[body.index("## Plan mode"):body.index("## 0. Preconditions")]
    assert re.search(r"re-run|rerun", plan, re.I)
    assert re.search(r"not already listed|already listed", plan)
    assert re.search(r"## Threat model.{0,80}replacing|replace.{0,80}## Threat model", plan, re.I)


def test_pr_quotes_prd_changes_for_issue_builds():
    has("pr", r"PRD changes \(#<n>\)", r"prd\.md")


def test_loop_chain_and_announcements():
    body = text("loop")
    body = body[body.index("## 1. The chain"):]
    found = [re.search(rf"/build:{s}\b", body) for s in ("prime", "design", "plan", "implement", "secure", "review", "pr")]
    assert all(found), found
    order = [m.start() for m in found]
    assert order == sorted(order)
    has("loop", r"announce", r"Small: plan review skipped", r"skip[^.]*plan", r"never ask[^.]*execution|never asks[^.]*execution")


def test_loop_stops_follow_the_size():
    body = text("loop")
    chain = body[body.index("## 1. The chain"):]
    step2 = chain[chain.index("2. `/build:design`"):chain.index("3. `/build:plan`")]
    step3 = chain[chain.index("3. `/build:plan`"):chain.index("4. `/build:implement`")]
    assert re.search(r"Normal[^.]*STOP|STOP[^.]*normal", step2, re.I)
    assert "Small: design review skipped" in " ".join(step2.split())
    assert re.search(r"issue[^.]*(always )?stop|stop[^.]*issue", step2, re.I)
    assert "STOP" not in step3 and "owner approves the plan" not in step3
    assert re.search(r"plan review|reviewer", step3)
    assert re.search(r"stops it raises", chain)
    assert re.search(r"production dependenc", step3 + chain)
    assert re.search(r"failed review", chain)
    assert not re.search(r"approves the design \(and the plan\)", body)


def test_loop_gate_carry_and_kb_without_git():
    has("loop", r"kbwork\.py\" gate|kbwork\.py gate|ensure_gate|gate_installed", r"stale|missing", r"/core:init-kb", r"git",
        r"`not gated`", r"`reinstalled`", r"`ok`", r"--status", r"every worktree")


def test_loop_does_not_duplicate_procedures():
    assert len((SKILLS / "loop/SKILL.md").read_text(encoding="utf-8").splitlines()) < 110


@pytest.mark.parametrize("skill", ["commit", "pr", "review-pr", "retro", "debug", "fix-issue", "loop"])
def test_new_skills_say_what_and_when(skill):
    head = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
    assert re.search(r"^description: .*(Use (when|after|to|at)|when asked)", head, re.M | re.I)


def _frontmatter(skill: str) -> str:
    return (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8").split("---")[1]


def test_implement_and_loop_take_unattended_flag():
    for skill in ("implement", "loop"):
        hint = re.search(r"argument-hint:.*", _frontmatter(skill)).group(0)
        assert "--unattended" in hint, f"{skill}: argument-hint lacks --unattended"


def test_implement_records_mode_in_ledger():
    has(
        "implement",
        r"Mode: unattended",
        r"Mode: attended",
        r"resumed session reads the mode from the ledger",
    )


def test_unattended_and_attended_same_on_context():
    has(
        "implement",
        r"(attended or unattended|attended and unattended|either mode).{0,200}(no|never).{0,40}hand.?off",
    )


def test_loop_passes_unattended_to_implement():
    has(
        "loop",
        r"--unattended.{0,80}/build:implement|/build:implement.{0,80}--unattended",
        r"weekly usage",
    )
    assert not re.search(r"fresh session", text("loop"), re.I)


def test_design_allows_the_issue_build_prd_edit():
    text = " ".join((SKILLS / "design/SKILL.md").read_text(encoding="utf-8").split())
    assert "## PRD impact" in text
    assert "#<n>" in text
    assert "committed with the design" in text


def test_pr_and_plan_fall_back_to_older_builds():
    for skill in ("pr", "plan"):
        body = " ".join((SKILLS / skill / "SKILL.md").read_text(encoding="utf-8").split())
        assert "an older build may keep it in the project folder" in body


def test_design_issue_prd_edit_never_weakens_guards():
    body = " ".join((SKILLS / "design/SKILL.md").read_text(encoding="utf-8").split())
    assert "never removes or weakens a non-goal, anti-goal or security line" in body


def test_no_bare_python3_in_build_skills():
    for skill in ALL_SKILLS:
        assert not re.search(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}', text(skill)), skill


def doctor_text() -> str:
    return " ".join(text("doctor").split())


def test_doctor_quiet_and_all_set():
    body = doctor_text()
    assert "--quiet" in body and "doctor: all set" in body
    assert re.search(r"quiet mode.{0,200}print nothing at all", body, re.I)
    assert re.search(r"Nothing missing and not quiet\b.{0,120}: print `doctor: all set`", body)


def test_doctor_asks_once_before_installing():
    body = doctor_text()
    assert re.search(r"one question", body, re.I)
    assert re.search(r"on a yes.{0,80}one at a time", body, re.I)
    assert "tool, why it is needed, command" in body


def test_doctor_never_runs_sudo_or_system_managers():
    body = doctor_text()
    assert re.search(r"never runs?.{0,200}sudo.{0,80}apt.{0,40}dnf.{0,40}pacman.{0,40}choco", body, re.I)


def test_doctor_runs_only_allowlisted_installers():
    body = doctor_text()
    assert re.search(r"only commands that start with `brew install`, `winget install`, `scoop install` "
                     r"or `uv tool install`", body)
    assert "doctor.py" in body and "verbatim" in body
    assert re.search(r"never (runs|fetches).{0,200}uv installer", body, re.I)
    assert re.search(r"`download <tool>: <url>`", body)
    assert re.search(r"never fetches a URL", body, re.I)


def test_doctor_stops_without_uv():
    body = doctor_text()
    assert "uv --version" in body
    assert re.search(r"uv --version.{0,900}\*\*stop\*\*", body, re.I)
    step = body[body.index("## 1. uv"):body.index("## 2.")]
    assert platform_env._UV_SH in step and platform_env._UV_PS in step
    assert re.search(r"macOS and Linux.{0,40}install\.sh", step) and re.search(r"Windows.{0,80}install\.ps1", step)
    assert re.search(r"shown for the owner to run, never run by doctor", step)


def test_doctor_offers_longpaths_on_windows():
    body = doctor_text()
    assert "git config --global core.longpaths true" in body
    assert "260" in body


def test_loop_runs_doctor_quiet_first():
    body = " ".join(text("loop").split())
    start = body.index("## 0. Start")
    first = body.index("/build:doctor --quiet")
    assert first < body.index("The code repo is a git work tree", start)
    assert re.search(r"silent.{0,120}missing required tools, stop", body, re.I)


# --- commit-gate waivers ---


def one_line(skill: str, name: str = "SKILL.md") -> str:
    return " ".join((SKILLS / skill / name).read_text(encoding="utf-8").split())


def test_commit_waiver_flow():
    has("commit", r"\.cta/waivers\.toml", r'waivers\.py" ignored')
    body = one_line("commit")
    for pattern in (
        r"fix a defect",
        r"wait for (a|the owner's) yes",
        r"Write or Edit",
        r"never write (the|that) file from the shell",
        r"never[^.]*`git add -f`",
        r"refusal is the answer",
        r"background agent never edits[^.]*\. It hands[^.]*main session",
    ):
        assert re.search(pattern, body, re.I), f"commit: missing /{pattern}/"


def test_implement_builder_never_edits_the_waiver_file():
    prompt = one_line("implement", "references/implementer-prompt.md")
    assert re.search(r"never edit `?\.cta/waivers\.toml", prompt, re.I)
    assert re.search(r"BLOCKED with the proposed entry", prompt)
    assert re.search(r"proposed waiver entry.{0,80}/build:commit", one_line("implement"))


def test_secure_waived_is_written_only_by_the_scan():
    assert re.search(r"only the scan writes `waived`", one_line("secure"), re.I)


def test_pr_lists_new_waivers():
    has("pr", r'waivers\.py" changed', r"New waivers")
    body = one_line("pr")
    assert re.search(r"rule, paths and reason", body)
    assert re.search(r"exit 2[^.]*error text under that heading", body, re.I)
    assert re.search(r"never drop the section", body, re.I)



# --- named test runs ---


def _implement_part(start: str, end: str) -> str:
    """The one-line text of implement/SKILL.md from `start` up to `end`."""
    body = one_line("implement")
    return body[body.index(start) : body.index(end)]


def test_builder_prompt_runs_named_tests_and_leaves_the_full_suite():
    body = one_line("implement", "references/implementer-prompt.md")
    assert not re.search(r"run the full test suite", body, re.I)
    assert not re.search(r"when the suite is green", body, re.I)
    assert re.search(r"brief \(or the findings file\) names", body, re.I)
    assert re.search(r"tests for the files you changed", body, re.I)
    assert re.search(r"never start the full suite", body, re.I)
    assert re.search(r"once more at the end", body, re.I)
    assert re.search(r"when those tests are green", body, re.I)


def test_implement_brief_and_builder_use_named_tests():
    brief = _implement_part("**Brief.**", "**Build.**")
    assert re.search(r"names the task's tests", brief)
    assert "no `Test:` or no `Also run:` line" in brief
    assert re.search(r"beside the changed files", brief)
    assert re.search(r"repo-wide test the change can break", brief)
    build = _implement_part("**Build.**", "**Review.**")
    assert "runs the named tests" in build
    assert "runs the suite" not in build


def test_implement_starts_no_full_run():
    step = _implement_part("**Validate.**", "**Dependency check.**")
    assert re.search(r"/build:validate` with the task's test paths", step)
    assert re.search(r"FAIL[^.]*fix round", step)
    finish = _implement_part("## 3. Finish", "## Resources")
    assert "with no argument" not in finish
    assert re.search(r"No step here[^.]*starts a full run", finish)
    assert re.search(r"pull-request CI runs the full suite", finish)
    assert re.search(r"no such CI[^.]*`/build:review`", finish)
    assert re.search(r"ready for `/build:secure`", finish)


def test_loop_leaves_the_full_suite_to_ci():
    chain = one_line("loop", "SKILL.md").split("## 1. The chain")[1].split("## 2. Rules")[0]
    assert "5. `/build:secure`" in chain and "7. `/build:pr`" in chain
    assert "`/build:validate` over the whole branch" not in chain
    assert "one full run" not in chain
    assert re.search(r"affected tests[^.]*pull-request CI runs the full suite", chain)


def test_validate_takes_test_paths():
    assert re.search(r"^argument-hint:.*test paths", _frontmatter("validate"), re.M)
    body = one_line("validate")
    assert re.search(r"Test paths narrow the test kind to those files", body)
    assert re.search(r"type check and lint (still )?run in full", body, re.I)
    assert re.search(r"named-test run", body)
    assert re.search(r"named-test run never writes, replaces or reuses[^.]*`Full run:` line", body)


def test_validate_records_the_full_run_in_the_ledger():
    body = one_line("validate")
    assert "Full run: PASS <sha>" in body
    assert re.search(r"git rev-parse HEAD", body)
    assert re.search(r'kbwork\.py" pointer --repo', body)
    assert re.search(r"<folder>/progress\.md", body)
    assert re.search(r"full `?PASS`?[^.]*no argument[^.]*clean tree", body)
    assert re.search(r"replac\w+[^.]*older", body)


def test_validate_reuses_the_full_run_only_on_the_same_clean_commit():
    body = one_line("validate")
    assert "PASS (reused: full run on <sha>)" in body
    assert re.search(r"git status --porcelain` prints nothing", body)
    assert "run nothing when both hold" in body
    assert "The line's sha equals what `git rev-parse HEAD` prints" in body
    assert "When the owner asks for a run directly, not through another build skill, run it for real" in body
    for case in (r"different commit", r"dirty tree", r"missing line", r"owner asks"):
        assert re.search(case, body, re.I), case
    assert re.search(r"no active build[^.]*never (reuse|write)", body, re.I)


def test_validate_full_fail_removes_the_recorded_run():
    assert re.search(r"full `FAIL`[^.]*removes? (the|that) line|full `FAIL`, remove (the|that) line", one_line("validate", "SKILL.md"))


def test_validate_known_failures_are_proved_at_the_base_commit():
    body = one_line("validate", "SKILL.md")
    assert re.search(r"known failure[^.]*test, type or lint failure[^.]*same way at the base commit", body, re.I)
    assert "failing test that the branch changed is never known" in body
    assert "in an active build only" in body
    assert "name them again on reuse" in body
    assert re.search(r"`open at PR`[^.]*ledger", body)
    assert "`PASS (known failures: <test ids>)`" in body
    assert "`Full run: PASS <sha> (known failures: <test ids>)`" in body
    assert re.search(r"never from memory", body)


def test_secure_runs_named_tests_after_a_committed_fix():
    body = one_line("secure", "SKILL.md")
    named = "run `/build:validate` with the test paths for the changed files"
    assert body.index("Commit (`fix(<scope>): ...`)") < body.index(named)
    assert "With no such tests, run `/build:validate types` and `/build:validate lint`." in body


def test_review_runs_the_affected_tests_beside_the_reviewer():
    body = one_line("review", "SKILL.md")
    assert re.search(r"affected tests[^.]*every `Test:` and `Also run:` path[^.]*tests of any other file the branch changed", body)
    assert re.search(r"start `/build:validate` with the affected test paths in the background", body, re.I)
    assert re.search(r"no fix starts until both", body, re.I)
    assert re.search(r"failure that is not a known failure[^.]*High", body)
    assert "Local tests: <PASS or FAIL> <sha> <test paths>" in body
    prompt = one_line("review", "references/final-review.md")
    assert re.search(r"never start the full suite", prompt, re.I)
    assert "full suite is already running" not in prompt


def test_review_keeps_a_full_local_run_only_without_ci():
    body = one_line("review", "SKILL.md")
    assert re.search(r"CI workflow that runs the whole test suite on pull requests", body)
    assert re.search(r"only part of the suite does not count", body)
    assert re.search(r"cannot tell[^.]*no such CI", body, re.I)
    assert re.search(r"no such CI[^.]*`/build:validate` with no argument", body)
    assert re.search(r"tell the owner why", body)


def test_review_checks_a_fix_with_named_tests():
    body = one_line("review", "SKILL.md")
    assert "`/build:validate` with the test paths for the changed files and every test that failed" in body
    assert "the first full run failed" not in body
    assert "With no such tests, run `/build:validate types` and `/build:validate lint`." in body
    assert re.search(r"no such CI, run the full suite again after the fixes", body)
    assert ("A failure in either run that is not a known failure counts as an open High for the next round."
            in body)
    assert "After round two it goes to the PR." in body


def test_pr_says_which_tests_ran_locally_and_that_ci_runs_the_rest():
    body = one_line("pr", "SKILL.md")
    assert re.search(r"which tests ran locally[^.]*`Local tests:`", body)
    assert re.search(r"CI runs the full suite", body)
    assert re.search(r"no such CI[^.]*`Full run: PASS <sha>`", body)
    assert "With commits after it, give their count and the result of the named tests run on them." in body
    assert "With no recorded PASS, say so first." in body


def test_pr_reads_the_ci_result_before_saying_ready_to_merge():
    body = one_line("pr", "SKILL.md")
    assert "gh pr checks" in body
    assert re.search(r"only when every check passed on the PR's head commit", body)
    assert re.search(r"pending[^.]*not ready to merge", body, re.I)
    assert re.search(r"failed[^.]*not ready to merge", body, re.I)


def test_implement_task_without_tests_skips_the_test_kind():
    assert re.search(r"no tests[^.]*`/build:validate types`[^.]*`/build:validate lint`", one_line("implement", "SKILL.md"))


def test_validate_prefers_project_instructions_over_ci():
    assert re.search(r"name a command for the same kind, the project instructions win",
                     one_line("validate", "SKILL.md"))
    assert re.search(r"covers fewer tests than CI's, run CI's", one_line("validate", "SKILL.md"))


def test_validate_counts_only_the_ledger_line_as_earlier_evidence():
    body = one_line("validate")
    assert "never memory of an earlier run or a builder's report" not in body
    assert re.search(r"Only the ledger's `Full run:` line counts", body)
    assert re.search(r"[Mm]emory[^.]*builder's report[^.]*(never|not) count", body)
    assert re.search(r"recorded full run", _frontmatter("validate"))


def test_plan_task_shape_names_also_run():
    body = (SKILLS / "plan/references/plan-format.md").read_text(encoding="utf-8")
    assert re.search(r"^- Test: .*\n- Also run: .*$", body, re.M)
    flat = " ".join(body.split())
    assert re.search(r"repo-wide test[^.]*can break", flat)
    assert re.search(r"Validation commands:\*\*.{0,200}full suite runs in the pull-request CI", flat)


def test_test_only_fixes_skip_the_re_review():
    for skill, ref in (("implement", "references/reviewer-prompt.md"),
                       ("review", "references/final-review.md")):
        assert re.search(r"`test-only`[^.]*code is right", one_line(skill, ref))
    loop = one_line("implement", "references/fix-loop.md")
    assert re.search(r"every finding in the round is marked `test-only`", loop)
    assert "git diff --no-renames --name-only <pre-fix-sha> HEAD" in loop
    assert re.search(r"is not empty and lists test files only", loop)
    assert re.search(r"for every finding, the new test failing with the rule broken", loop)
    assert re.search(r"A finding the builder disputes or leaves unfixed, or a re-reviewer left open, "
                     r"always gets the re-review", loop)
    assert re.search(r"Only the reviewer sets the mark", loop)
    assert re.search(r"failure from a test run and any finding recorded in `security\.json` are never `test-only`", loop)
    assert re.search(r"controller read `git diff <pre-fix-sha> HEAD` and no existing check is removed or loosened", loop)
    assert re.search(r"`git status --porcelain` prints nothing", loop)
    assert re.search(r"then fix[^.]*\. A `test-only` finding follows its own line in `implementer-prompt\.md`", loop)
    assert re.search(r"[Oo]therwise[^.]*re-review", loop)
    assert "test-only fix, no re-review" in loop
    assert "fix-loop.md" in one_line("review", "SKILL.md")
    assert re.search(r"findings file[^.]*keeps? (any|each) `test-only` mark", one_line("review", "SKILL.md"))
    step = _implement_part("**Fix loop.**", "**Validate.**")
    assert re.search(r'unless "Test-only rounds" in `fix-loop\.md` skips it', step)
    models = one_line("implement", "references/models.md")
    assert re.search(r"a re-review runs where[^.]*unless 'Test-only rounds' in `fix-loop\.md` skips it", models)


def test_builder_proves_a_test_only_fix():
    body = one_line("implement", "references/implementer-prompt.md")
    assert re.search(r"`test-only`[^.]*break the rule[^.]*see the new test fail[^.]*restore", body)


@pytest.mark.parametrize("ref", ["reviewer-prompt.md", "re-review-prompt.md"])
def test_checks_read_first_and_break_code_only_for_a_named_suspicion(ref):
    body = one_line("implement", f"references/{ref}")
    assert re.search(r"named tests at most once", body)
    assert re.search(r"[Bb]reak code only to confirm one suspicion", body)
    assert re.search(r"scratch copy outside the repo", body)
    assert re.search(r"no script that breaks rule after rule", body)


@pytest.mark.parametrize("case", [
    "implement/evals/named-tests-full-suite-in-ci",
    "validate/evals/reuses-full-run-on-same-commit",
    "validate/evals/known-failure-proved-at-base",
    "review/evals/affected-tests-beside-review",
    "review/evals/no-ci-keeps-the-full-run",
    "pr/evals/ci-read-before-ready",
    "implement/evals/test-only-mark-with-product-change",
])
def test_named_test_run_evals_exist(case):
    root = SKILLS / case
    assert (root / "case.yaml").is_file()
    assert (root / "prompt.md").is_file()
    assert list((root / "graders").glob("*.md"))


# --- the owner's principles, from design to review ---

PRINCIPLES_REF = "references/principles.md"


def _between(body: str, start: str, end: str) -> str:
    return body[body.index(start):body.index(end)]


def test_principles_how_to_runs_the_script_and_says_what_each_output_means():
    body = one_line("design", PRINCIPLES_REF)
    assert 'uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/principles.py"' in body
    assert "`dir`, `files` and `note`" in body
    assert "With `dir` null, carry on as before." in body
    assert "If `note` is not null, say it once." in body


def test_principles_how_to_sets_the_rules_for_using_the_files():
    body = one_line("design", PRINCIPLES_REF)
    assert "Read every file it lists." in body
    assert "Use only the principles that fit" in body
    assert "What the owner says in the conversation wins over a principle." in body
    assert "No build skill edits these files." in body
    assert re.search(r"Nothing from them goes into a public repository, a commit message or a pull request", body)


@pytest.mark.parametrize("skill, link", [
    ("design", "references/principles.md"),
    ("plan", "../design/references/principles.md"),
    ("implement", "../design/references/principles.md"),
    ("review", "../design/references/principles.md"),
    ("pr", "../design/references/principles.md"),
])
def test_each_build_skill_links_the_principles_how_to(skill, link):
    assert f"`{link}`" in one_line(skill)
    assert (SKILLS / skill / link).resolve().is_file()


def test_design_reads_principles_before_the_first_question():
    part = _between(one_line("design"), "## 2. Understand", "## 3. Lay out")
    assert re.search(r"Before the first question, read the owner's principles as `references/principles\.md` says", part)


def test_design_weighs_the_approaches_against_the_principles():
    part = _between(one_line("design"), "## 3. Lay out", "## 4. Decide")
    assert "Weigh each approach against the principles that fit" in part


def test_design_writes_the_principles_applied_section():
    part = _between(one_line("design"), "## 5. Write the design", "## 6. Classify")
    assert re.search(r"`## Principles applied`[^.]*one line per principle[^.]*its ID and what it means for this change", part)
    assert re.search(r"set aside[^.]*the reason and whether the owner decided it", part)
    assert "A small change writes this section too." in part
    assert "With no principles configured, leave the section out." in part


@pytest.mark.parametrize("skill, name", [("plan", "SKILL.md"), ("plan", "references/plan-format.md")])
def test_plan_copies_the_principles_into_global_constraints(skill, name):
    body = one_line(skill, name)
    assert re.search(r"[Cc]opy each principle the design's `## Principles applied` applies into Global "
                     r"Constraints with its ID", body)
    assert re.search(r"detailed work brings in, marked `added by the plan`", body)
    assert re.search(r"[Nn]ever copy one the design set aside", body)


def test_implement_small_brief_carries_the_principle_lines():
    part = _implement_part("**Brief.**", "**Build.**")
    assert re.search(r"Small change[^.]*copy the design's `## Principles applied` lines into the brief", part)


def test_implementer_follows_principles_and_keeps_them_out_of_the_code():
    body = one_line("implement", "references/implementer-prompt.md")
    assert re.search(r"Follow every principle line", body)
    assert "except one marked set aside" in body
    assert re.search(r"Leave principle IDs and their wording out of code, comments, tests, docs and "
                     r"commit messages", body)


def test_reviewer_checks_the_code_against_each_principle():
    body = one_line("review", "references/final-review.md")
    assert re.search(r"Check the code against each principle in the design's `## Principles applied` and "
                     r"in the plan's Global Constraints", body)
    assert re.search(r"A break is a finding: High when the principle protects security, data or a test, "
                     r"else Medium", body)
    assert re.search(r"replaces \"a Global Constraint broken\" \(Critical\) for a principle line", body)
    assert re.search(r"A principle the design set aside is not a finding", body)
    assert re.search(r"Describe the problem in plain words and put the ID in a separate `principle` note", body)
    assert "as context only" not in body
    assert "A break of a principle takes this grade alone, unless the same code also loses data or opens a security hole." in body
    assert "other grades still apply" not in body


def test_review_skill_hands_the_principles_to_the_reviewer():
    body = one_line("review")
    part = _between(body, "## 2. The code review", "## 3. Fix")
    assert re.search(r"design \([^)]*`## Principles applied`", part)
    assert re.search(r"plan for a Normal change \(its Global Constraints bind", part)
    assert "(context only)" not in body


def test_review_fix_round_hands_a_small_change_its_principles():
    part = _between(one_line("review"), "## 3. Fix", "## 4. Hand")
    assert ("For a Small change, copy the design's `## Principles applied` lines into the findings file, "
            "so the fix builder sees them.") in part


def test_spec_check_grades_a_broken_principle_on_its_own_scale():
    body = one_line("implement", "references/reviewer-prompt.md")
    assert re.search(r"\[PLAN_PATH\][^.]*Global Constraints", body)
    assert re.search(r"\[DESIGN_PATH\][^.]*`## Principles applied`", body)
    assert re.search(r"A break of a principle is a finding: Important when the principle protects "
                     r"security, data or a test, else Minor", body)
    assert re.search(r"replaces \"a Global Constraint broken\" \(Critical\) for a principle line", body)
    assert re.search(r"A principle the design set aside is not a finding", body)
    assert re.search(r"Describe the problem in plain words and put the ID in a separate `principle` note", body)
    assert "A break of a principle takes this grade alone, unless the same code also loses data or opens a security hole." in body
    assert "Check the code against each principle line in the Global Constraints and in `## Principles applied`" in body


@pytest.mark.parametrize("skill, name", [("review", "final-review.md"), ("implement", "reviewer-prompt.md")])
def test_reviewers_know_which_lines_are_principles(skill, name):
    assert ("A principle line is one in the design's `## Principles applied`, or a Global Constraint that carries the "
            "same ID or is marked `added by the plan`.") in one_line(skill, f"references/{name}")


def test_pr_keeps_principles_out_of_the_code_pr():
    body = one_line("pr")
    assert re.search(r"code PR body leaves out principle IDs and principle text", body)
    assert re.search(r"drop each `principle` note", body)
    assert re.search(r"knowledge-base PR may name them", body)
    assert "The design's `## Principles applied` and the plan's `added by the plan` lines show which they are" in body
    assert "The same holds for the code PR title" in body


@pytest.mark.parametrize("case", [
    "design/evals/principles-applied-section",
    "review/evals/broken-principle-is-a-finding",
])
def test_principles_evals_exist(case):
    root = SKILLS / case
    assert (root / "case.yaml").is_file()
    assert (root / "prompt.md").is_file()
    graders = list((root / "graders").glob("*.md"))
    assert graders
    for grader in graders:
        assert grader.read_text(encoding="utf-8").startswith("---\ntype: llm\n"), grader.name


# --- parallel tasks ---


def ref(path: str) -> str:
    return " ".join((SKILLS / path).read_text(encoding="utf-8").split())


def test_plan_format_requires_a_dependency_line_with_a_reason():
    fmt = ref("plan/references/plan-format.md")
    assert "Every task has a `Depends on:` line: task numbers, each with its reason, or `none`" in fmt
    assert "**Depends on:** Task 1 (calls `parse_config()`)" in fmt
    assert "when order is not simply top to bottom" not in fmt


def test_plan_format_compares_parts_of_a_file_not_only_files():
    fmt = ref("plan/references/plan-format.md")
    assert "Two tasks that edit different functions or components of one file are independent" in fmt
    assert "`Shares:` line to both tasks" in fmt
    assert "Decide from the code, not from the file list" in fmt


def test_plan_review_checks_the_dependency_lines():
    assert "a missing dependency is High" in ref("secure/references/checklist.md")


def test_plan_and_implement_start_from_fresh_code():
    assert "Fresh code" in ref("plan/SKILL.md") and "parallel-tasks.md" in ref("plan/SKILL.md")
    assert re.search(r"Before each dispatch of ready tasks, one or many, run \"Fresh code\"", ref("implement/SKILL.md"))
    fresh = ref("implement/references/parallel-tasks.md").split("## Fresh code")[1].split("## Start")[0]
    assert "git fetch origin" in fresh and "git merge --no-edit origin/<default branch>" in fresh


def test_implement_runs_ready_tasks_together_in_their_own_worktrees():
    body = ref("implement/SKILL.md")
    assert "never in parallel" not in body
    assert "Start every ready task at once" in body
    assert "for a plan where any task has no `Depends on:` line" in body
    assert "cut a worktree from the build branch's current head" in ref("implement/references/parallel-tasks.md")


def test_parallel_tasks_combine_into_one_branch_and_one_pr():
    assert "the build has one build branch and one PR" in ref("implement/SKILL.md")
    assert "No task branch is pushed or gets a PR" in ref("implement/SKILL.md")
    combine = ref("implement/references/parallel-tasks.md").split("## Combine")[1]
    order = [combine.index(s) for s in ("git merge --no-edit <build-branch>", "/build:validate", "git merge --ff-only <task-branch>",
                                        "Push the build branch", "git worktree remove")]
    assert order == sorted(order)


@pytest.mark.parametrize("skill", ["secure", "review", "pr"])
def test_diff_base_leaves_out_merged_default_branch_code(skill):
    assert re.search(r"git merge-base origin/<(default branch|base)> HEAD", ref(f"{skill}/SKILL.md"))

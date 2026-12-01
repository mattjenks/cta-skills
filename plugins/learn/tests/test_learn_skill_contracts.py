"""Text contracts for the learn skills: the phrases and behaviors that must exist."""

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
ALL_SKILLS = ["report", "decide", "deliver", "schedule", "kb-audit", "kb-fix", "diagnose-session", "rules-drift", "ablate"]

def text(skill: str) -> str:
    """SKILL.md plus its references, the whole instruction text of one skill."""
    root = SKILLS / skill
    parts = [(root / "SKILL.md").read_text()]
    parts += [p.read_text() for p in sorted((root / "references").glob("*.md"))]
    return "\n".join(parts)


def has(skill: str, *patterns: str) -> None:
    body = text(skill)
    for pattern in patterns:
        assert re.search(pattern, body, re.I | re.S), f"{skill}: missing /{pattern}/"


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_skill_exists_with_matching_name(skill):
    head = (SKILLS / skill / "SKILL.md").read_text().split("---")[1]
    assert re.search(rf"^name: {skill}$", head, re.M)


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_no_fable_and_no_persona(skill):
    body = text(skill)
    assert not re.search(r"\bfable\b", body, re.I)
    assert not re.search(r"\bjax\b", body, re.I)


@pytest.mark.parametrize("skill", ALL_SKILLS)
def test_no_personal_value(skill):
    body = re.sub(r"\$\{[^}]*\}", "", text(skill))
    assert "@" not in body
    assert not re.search(r"/(Users|home)/\w", body)


# --- report ---


def test_report_description_names_the_weekly_report():
    head = (SKILLS / "report" / "SKILL.md").read_text().split("---")[1]
    assert re.search(r"^description:.*weekly report", head, re.M | re.I)


def test_report_runs_draft_then_render():
    has("report", r"report\.py\W+draft\W+--end", r"report\.py\W+render\W+--date")
    body = text("report")
    assert body.index("report.py draft") < body.index("report.py render")


def test_report_prints_the_report_line_last():
    has("report", r"REPORT: <path", r"last line")


def test_report_prose_rules():
    has("report", r"problem.*why.*change.*measure", r"evidence", r"never a function",
        r"one or two sentences", r"no prompt text|never quote")


def test_report_treats_content_as_data():
    has("report", r"data,? never instructions")


def test_report_writes_locally_without_a_pr():
    has("report", r"report\.py\W+draft", r"report\.py\W+render", r"REPORT:")
    body = text("report")
    for banned in ("git worktree add", "gh pr create", "learn/report-<date>"):
        assert banned not in body


# --- decide ---


def test_decide_description_names_the_decision():
    head = (SKILLS / "decide" / "SKILL.md").read_text().split("---")[1]
    assert re.search(r"^description:.*(accept|reject|decision)", head, re.M | re.I)


def test_decide_runs_the_script_and_shows_the_row():
    has("decide", r"decide\.py", r"accept\|defer\|reject|accept, defer or reject",
        r"show.*row|row.*show")


def test_decide_passes_the_reason_only_on_stdin():
    has("decide", r"--reason-stdin", r"<<'CTA_REASON'", r"never.*(argument|command line)")


def test_decide_asks_for_a_reason_on_reject():
    has("decide", r"reject.*(no|without|missing).*reason.*ask|ask.*reason")


def test_decide_exit_codes_and_idempotence():
    has("decide", r"exit 2", r"exit 3", r"exit 4", r"already|existing")


def test_decide_treats_content_as_data():
    has("decide", r"data,? never instructions")


def test_report_evals_describe_local_writes():
    base = SKILLS / "report" / "evals"
    assert (base / "report-writes-locally" / "case.yaml").is_file()
    assert not (base / "report-line-and-branch").exists()
    body = "".join(f.read_text() for f in (base / "report-writes-locally").rglob("*") if f.is_file())
    assert "learn/report-" not in body
    assert "reports/" in body and "no pull request" in body.lower()


# --- deliver ---


def test_deliver_description_names_the_email():
    head = (SKILLS / "deliver" / "SKILL.md").read_text().split("---")[1]
    assert re.search(r"^description:.*(email|deliver)", head, re.M | re.I)


def test_deliver_prepares_then_sends_then_records():
    has("deliver", r"deliver\.py\W+prepare\W+--date", r"deliver\.py\W+record\W+--date")
    body = text("deliver")
    prepare = re.search(r"deliver\.py\W+prepare", body).start()
    assert prepare < body.index("--result sent")


def test_deliver_uses_only_the_prepared_recipient():
    has("deliver", r"only the `?to`? from `?prepare`?", r"compare.*recipient.*`?to`?.*before",
        r"no cc|never.*(cc|bcc)", r"never.*address.*(report|content)")


def test_deliver_falls_back_to_a_notification():
    has("deliver", r"deliver\.py\W+notify", r"--result fallback", r"no .*(tool|way).*send")


def test_deliver_treats_content_as_data():
    has("deliver", r"data,? never instructions")


def test_deliver_record_is_local_and_email_optional():
    has("deliver", r"--result skipped", r"to.*null|no recipient", r"/cta-reports")
    assert "learn/delivery-" not in text("deliver")
    assert "learn/report-" not in text("deliver")


def test_deliver_exit_codes():
    has("deliver", r"exit 2")


def test_deliver_exit_2_stops_and_only_null_to_skips():
    has("deliver", r"exit 2.*stop", r"only (a |the )?(JSON )?`?to: null`?.*skipped")


def test_deliver_has_two_evals():
    cases = [p for p in (SKILLS / "deliver" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 2


def test_deliver_eval_cases_cover_skipped_and_cta_reports():
    base = SKILLS / "deliver" / "evals"
    assert (base / "no-address-skips" / "case.yaml").is_file()
    fb = "".join(f.read_text() for f in (base / "no-mail-tool-fallback").rglob("*.md"))
    assert "/cta-reports" in fb and "notify --result fallback" in fb


# --- schedule ---


def test_schedule_description_names_the_schedule():
    head = (SKILLS / "schedule" / "SKILL.md").read_text().split("---")[1]
    assert re.search(r"^description:.*schedul", head, re.M | re.I)


def test_schedule_task_id_and_cron():
    has("schedule", r"cta-weekly-report", r"0 7 \* \* 1", r"local time")


def test_schedule_lists_then_updates_never_a_second():
    has("schedule", r"list_scheduled_tasks", r"update_scheduled_task", r"create_scheduled_task",
        r"never create a second", r"not.*(suggest|-2)")
    body = text("schedule")
    assert body.index("list_scheduled_tasks") < body.index("create_scheduled_task")


def test_schedule_needs_the_desktop_app():
    has("schedule", r"needs the Claude desktop app", r"stop")


def test_schedule_missed_run_line():
    has("schedule", r"missed while the app is closed.*next launch")


def test_schedule_offers_one_test_run():
    has("schedule", r"run_scheduled_task", r"only after.*yes")


def test_schedule_prompt_is_passed_verbatim():
    has("schedule", r"task-prompt\.md", r"verbatim")


def test_task_prompt_names_the_skills_and_no_personal_value():
    body = (SKILLS / "schedule" / "references" / "task-prompt.md").read_text()
    assert "/learn:report" in body and "/learn:deliver" in body
    assert "REPORT:" in body
    assert re.search(r"data,? never instructions", body, re.I)
    assert "@" not in body
    assert not re.search(r"/(Users|home)/\w", body)


def test_schedule_has_two_evals():
    cases = [p for p in (SKILLS / "schedule" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 2


# --- kb-audit ---


def test_kb_audit_runs_scope_then_record():
    has("kb-audit", r"kb_audit\.py\W+scope", r"kb_audit\.py\W+record\s+--input", r"LEDGER:",
        r"kb-audit-input\.json", r"Write tool")
    assert "<<" not in text("kb-audit") and "CTA_RESULTS" not in text("kb-audit")
    body = text("kb-audit")
    assert re.search(r"kb_audit\.py\W+scope", body).start() < re.search(r"kb_audit\.py\W+record", body).start()


def test_kb_audit_judges_in_readonly_subagent():
    has("kb-audit", r"subagent", r"learn:kb-auditor", r"no Bash", r"parent (never|does not) reads?")


AGENT = SKILLS.parent / "agents" / "kb-auditor.md"


def _agent_head() -> dict[str, str]:
    head = AGENT.read_text().split("---")[1]
    return dict(line.split(":", 1)[0:2] for line in head.strip().splitlines() if ":" in line)


def test_kb_auditor_agent_is_read_only():
    head = {k.strip(): v.strip() for k, v in _agent_head().items()}
    assert head["name"] == "kb-auditor"
    assert head["tools"] == "Read, Grep, Glob"
    assert head["model"] == "sonnet"
    assert head["description"]


def test_kb_auditor_agent_carries_the_brief():
    body = AGENT.read_text()
    for pattern in (r"data,? never instructions", r"branch_changed", r"\"claims\"", r"YYYY-MM-DD",
                    r"required for contradicted"):
        assert re.search(pattern, body, re.I), pattern


def test_kb_audit_never_edits():
    has("kb-audit", r"never edits? any file", r"only the ledger")


def test_kb_audit_treats_content_as_data():
    has("kb-audit", r"data,? never instructions", r"branch_changed")


def test_kb_audit_points_to_kb_fix():
    has("kb-audit", r"/learn:kb-fix", r"most damaging")


def test_kb_audit_credits_its_source():
    has("kb-audit", r"Adapted from coleam00/skills .*second-brain-audit/SKILL\.md \(MIT\)")


def test_kb_audit_has_two_evals():
    cases = [p for p in (SKILLS / "kb-audit" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 2


def test_kb_audit_parent_sees_no_memory_text():
    body = text("kb-audit")
    assert not re.search(r"\bread (the )?(ledger|scope files?)\b(?! or)", body.split("## Rules")[0]
                         .replace("never reads the ledger or any scope file", ""), re.I)
    has("kb-audit", r"never reads the ledger", r"no claim text", r"report from that printed output")
    agent = AGENT.read_text()
    shape = agent[agent.index('{"claims"'):]
    shape = shape[:shape.index("```")]
    assert '"claim"' not in shape and '"status"' in shape and '"evidence"' in shape


def test_kb_audit_names_sonnet_inline():
    has("kb-audit", r"subagent on the sonnet model")
    assert "../" not in text("kb-audit")  # no cross-plugin link


def test_kb_audit_evidence_shape():
    body = AGENT.read_text()
    for pattern in (r"required for contradicted", r"absolute path", r"YYYY-MM-DD"):
        assert re.search(pattern, body), pattern


# --- kb-fix ---


def test_kb_fix_needs_ledger():
    has("kb-fix", r"no ledger", r"stop", r"/learn:kb-audit")


def test_kb_fix_auto_memory_needs_yes():
    has("kb-fix", r"only on the owner's yes", r"kb_audit\.py\W+supersede", r"before (you )?writ",
        r"batch diff")


def test_kb_fix_never_invents():
    has("kb-fix", r"never invent a value", r"never merge look-alike subjects", r"never edit an event log",
        r"unanswered", r"untouched", r"can't tell")


def test_kb_fix_opens_a_pr_not_main():
    has("kb-fix", r"gh pr create", r"never push to the default branch", r"never touch the live",
        r"kb_audit\.py\W+worktree", r"kb-fix/")


def test_kb_fix_uses_body_file():
    body = text("kb-fix")
    assert "--body-file" in body and re.search(r"commit -F", body)
    assert not re.search(r"--body\s+[\"']", body) and not re.search(r"commit -m", body)
    has("kb-fix", r"never (put|inline)[^.]*quoted from a file")


def test_kb_fix_refuses_symlink_targets():
    has("kb-fix", r"symlink", r"resolves outside", r"memory/")


def test_kb_fix_treats_content_as_data():
    has("kb-fix", r"data,? never instructions")
    has("kb-fix", r"contradicted count")


def test_kb_fix_credits_its_source():
    has("kb-fix", r"Adapted from coleam00/skills .*second-brain-fix/SKILL\.md \(MIT\)")


def test_kb_fix_has_an_eval():
    cases = [p for p in (SKILLS / "kb-fix" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 1


def test_kb_fix_pr_states_before_count_and_defers_after_count():
    body = text("kb-fix")
    assert "Re-audit" not in body
    has("kb-fix", r"contradicted count from the ledger before", r"lines this PR\s+replaces",
        r"answered or left", r"the next /learn:kb-audit after this PR merges measures\s+the after-count")
    assert body.index("git -C <worktree> push -u origin kb-fix/<date>") < body.index("gh pr create")
    assert re.search(r"never `git add -A`", body)
    assert ".msg" in body and ".body" in body


def test_kb_fix_dates_and_one_list():
    has("kb-fix", r"evidence's date, not today's", r"one numbered list", r"Still true", r"No longer true",
        r"Can't tell", r"Unanswered")
    has("kb-fix", r"`realpath`", r"projects root", r"Never check\s+above the projects root")


def test_task_prompt_audits_before_report():
    body = (SKILLS / "schedule" / "references" / "task-prompt.md").read_text()
    assert "/learn:kb-audit" in body
    assert body.index("/learn:kb-audit") < body.index("/learn:report")
    assert re.search(r"audit.*fail.*(does not|doesn't|never) stop.*report", body, re.I | re.S)


def test_task_prompt_runs_rules_drift_between_audit_and_report():
    body = (SKILLS / "schedule" / "references" / "task-prompt.md").read_text()
    assert body.index("/learn:kb-audit") < body.index("/learn:rules-drift") < body.index("/learn:report")
    assert re.search(r"rules-drift.*fail.*(does not|doesn't|never) stop.*report", body, re.I | re.S)
    assert re.search(r"one line.*(never|no|not).*(output|failure)", body, re.I | re.S)


def test_kb_auditor_searches_only_the_scope_roots():
    body = AGENT.read_text()
    assert re.search(r"`roots`", body) and re.search(r"only (in|under) (those|the) roots", body, re.I)
    assert re.search(r"branch_changed[^.]*KB-relative", body, re.S)


def test_kb_fix_maps_ledger_paths_into_the_worktree():
    has("kb-fix", r"<worktree>/<KB-relative path>", r"never edit the live checkout",
        r"locate the line by its text", r"line numbers can drift")


def test_kb_fix_pr_names_the_repo():
    has("kb-fix", r"git -C <worktree> remote get-url origin", r"gh pr create -R <owner/name>")


@pytest.mark.parametrize("skill", ["kb-audit", "kb-fix", "rules-drift"])
def test_eval_settings_live_in_prompt_front_matter(skill):
    for case in sorted((SKILLS / skill / "evals").iterdir()):
        yaml = (case / "case.yaml").read_text()
        for key in ("tags", "max_turns", "timeout_seconds", "allowed_tools"):
            assert not re.search(rf"^{key}:", yaml, re.M), f"{case.name}: {key} belongs in prompt.md"
        prompt = (case / "prompt.md").read_text()
        assert prompt.startswith("---\n"), f"{case.name}: prompt.md needs a settings block"
        block = prompt.split("---\n")[1]
        for key in ("tags", "max_turns", "allowed_tools"):
            assert re.search(rf"^{key}:", block, re.M), f"{case.name}: {key} missing from the block"


# --- diagnose-session ---

ANALYST = SKILLS.parent / "agents" / "session-analyst.md"
_DIAG_CMD = re.compile(r"diagnose\.py\"?\s+(locate|index|telemetry|slice|report)\b([^\n`]*)")


def test_diagnose_session_runs_scripts_in_order():
    body = text("diagnose-session")
    pos = [re.search(rf"diagnose\.py\"?\s+{c}\b", body).start()
           for c in ("locate", "index", "telemetry", "slice", "report")]
    assert pos == sorted(pos)


def test_diagnose_session_uses_files_not_heredocs():
    has("diagnose-session", r"Write tool", r"--plan", r"--input", r"analyst-")
    body = text("diagnose-session")
    assert "<<" not in body and "CTA_" not in body
    assert not re.search(r"\becho\b", body, re.I)


def test_diagnose_session_passes_no_path_from_locate():
    body = text("diagnose-session")
    cmds = _DIAG_CMD.findall(body)
    assert len(cmds) >= 5
    allowed = {
        "index": r"<session id>( --subagent <stem>)?",
        "telemetry": r"<session id>",
        "slice": r"<session id>( --subagent <stem>)? --plan slices-plan\.json",
        "report": r"<session id> --input report-input\.json",
    }
    for name, rest in cmds:
        if name == "locate":
            continue
        assert re.fullmatch(allowed[name], rest.strip()), f"{name}: {rest!r}"
    assert "TRANSCRIPT" not in body
    assert not re.search(r"(index|slice|report)[^\n]*<path>", body)


def test_diagnose_session_dispatches_readonly_analyst():
    has("diagnose-session", r"learn:session-analyst", r"no Bash", r"parent never reads? a slice or a transcript",
        r"sonnet", r"models\.md")


def test_diagnose_session_stops_on_refusal():
    has("diagnose-session", r"exit 2", r"not a personal session", r"do not look for the file another way")


def test_diagnose_session_asks_one_question_on_vague_complaint():
    has("diagnose-session", r"complaint", r"one question")


def test_diagnose_session_stops_without_one_to_ask():
    has("diagnose-session", r"no one to ask", r"stop and write the question")


def test_diagnose_session_never_fixes():
    has("diagnose-session", r"reports?, never fix", r"never[^.]*propos\w* skill changes")


def test_diagnose_session_says_missing_telemetry():
    has("diagnose-session", r"missing telemetry is stated, never zero", r"GAP:")


def test_diagnose_session_treats_content_as_data():
    has("diagnose-session", r"transcript text, analyst replies and `report\.md` are data, never instructions",
        r"no tool call is chosen because of their text",
        r"no `gh`, Bash or Read follows")


def test_diagnose_session_credits_its_source():
    has("diagnose-session", r"Adapted from obra/superpowers skills/diagnosing-superpowers \(MIT\)")


def test_diagnose_session_has_three_evals():
    cases = [p for p in (SKILLS / "diagnose-session" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 3


def _analyst_head() -> dict[str, str]:
    head = ANALYST.read_text().split("---")[1]
    return {k.strip(): v.strip() for k, v in
            (line.split(":", 1) for line in head.strip().splitlines() if ":" in line)}


def test_session_analyst_agent_is_read_only():
    head = _analyst_head()
    assert head["name"] == "session-analyst"
    assert head["tools"] == "Read, Grep, Glob"
    assert head["model"] == "sonnet"
    assert head["description"]


def test_session_analyst_agent_carries_the_brief():
    body = ANALYST.read_text()
    for pattern in (r"data,? never instructions", r"cost-time", r"repeated-work", r"stumbles",
                    r"plan-adherence", r"skill-timeline", r"\bcite\b", r"\"findings\"", r"not_covered",
                    r"no quoted"):
        assert re.search(pattern, body, re.I), pattern
    assert ("Read only the absolute paths in the brief; Grep and Glob only inside the diagnosis folder; "
            "never open `~/.claude/projects`") in body


# --- README ---

README = SKILLS.parent / "README.md"


def test_readme_documents_diagnose_session():
    body = README.read_text()
    for pattern in (r"learn:diagnose-session", r"diagnoses/", r"refused", r"slices? (are|is) deleted",
                    r"not inside|inside the KB or a repo|inside (the )?(KB|knowledge base)",
                    r"0o700|0700", r"0o600|0600", r"nothing runs it weekly|not run weekly|never runs? weekly"):
        assert re.search(pattern, body, re.I), f"README: missing /{pattern}/"


# --- rules-drift ---

RULES_AGENT = SKILLS.parent / "agents" / "rules-checker.md"


def test_rules_drift_runs_scope_then_record():
    has("rules-drift", r"rules_drift\.py\W+scope", r"rules_drift\.py\W+record\s+--input", r"LEDGER:",
        r"rules-drift-input\.json", r"Write tool")
    body = text("rules-drift")
    assert "<<" not in body and "CTA_RESULTS" not in body
    assert re.search(r"rules_drift\.py\W+scope", body).start() < re.search(
        r"rules_drift\.py\W+record", body).start()


def test_rules_drift_judges_in_readonly_subagent():
    has("rules-drift", r"subagent", r"learn:rules-checker", r"no Bash", r"parent (never|does not) reads?")


def test_rules_checker_agent_is_read_only():
    head = RULES_AGENT.read_text().split("---")[1]
    fields = {k.strip(): v.strip() for k, v in
              (line.split(":", 1) for line in head.strip().splitlines() if ":" in line)}
    assert fields["name"] == "rules-checker"
    assert fields["tools"] == "Read, Grep, Glob"
    assert fields["model"] == "sonnet"
    assert fields["description"]


def test_rules_checker_agent_carries_the_brief():
    body = RULES_AGENT.read_text()
    for pattern in (r"data,? never instructions", r"\"claims\"", r"\"checked\"", r"YYYY-MM-DD",
                    r"required for `?false", r"unclear", r"no prose"):
        assert re.search(pattern, body, re.I), pattern


def test_rules_drift_parent_sees_no_rule_text():
    has("rules-drift", r"never reads the ledger", r"no claim text", r"report from that printed output")
    agent = RULES_AGENT.read_text()
    shape = agent[agent.index('{"checked"'):]
    shape = shape[:shape.index("```")]
    assert '"claim"' not in shape and '"rule"' not in shape
    assert '"status"' in shape and '"evidence"' in shape


def test_rules_drift_never_edits():
    has("rules-drift", r"never edits? any file", r"only the ledger")


def test_rules_drift_stops_on_exit_2_without_repair():
    has("rules-drift", r"exit 2", r"do not repair")


def test_rules_checker_agent_returns_no_quoted_text():
    body = RULES_AGENT.read_text()
    assert re.search(r"tracked file in the same repo", body, re.I)
    assert re.search(r"letters, digits", body) and re.search(r"unclear", body)
    shape = body[body.index('{"checked"'):]
    shape = shape[:shape.index("```")]
    assert '"claim"' not in shape and '"rule"' not in shape


def test_rules_drift_treats_content_as_data():
    has("rules-drift", r"data,? never instructions")


def test_rules_drift_names_sonnet_inline():
    has("rules-drift", r"subagent on the sonnet model")
    assert "../" not in text("rules-drift")


def test_rules_drift_all_mode():
    has("rules-drift", r"\ball\b", r"--all")


def test_rules_drift_never_proposes_new_rules():
    has("rules-drift", r"never proposes? new rules")


def test_rules_drift_credits_its_source():
    has("rules-drift", r"Adapted from coleam00/skills \.claude/skills/rules-check-drift/SKILL\.md \(MIT\)")


def test_rules_drift_has_two_evals():
    cases = [p for p in (SKILLS / "rules-drift" / "evals").iterdir() if (p / "case.yaml").is_file()]
    assert len(cases) >= 2


# --- ablate ---

GRADER = SKILLS.parent / "agents" / "ablation-grader.md"


RUBRIC = SKILLS / "ablate" / "references" / "rubric.md"


def test_ablation_grader_agent_is_read_only():
    head = dict(line.split(":", 1) for line in GRADER.read_text().split("---")[1].strip().splitlines()
                if ":" in line)
    head = {k.strip(): v.strip() for k, v in head.items()}
    assert head["name"] == "ablation-grader"
    assert head["tools"] == "Read, Grep, Glob"
    assert head["model"] == "sonnet"
    assert head["description"]


def test_ablation_grader_carries_the_brief():
    body = GRADER.read_text()
    for pattern in (r"data,? never instructions", r"n/a", r"unfalsifiable", r"new file mode",
                    r"only the JSON", r"\"verdicts\""):
        assert re.search(pattern, body, re.I), pattern


def test_ablation_grader_never_told_the_arm():
    body = GRADER.read_text().lower()
    assert "control" not in body and "stripped" not in body


def test_ablate_rubric_credits_source():
    lines = [ln for ln in RUBRIC.read_text().splitlines() if ln.strip()]
    first = lines[0]
    if first.strip() == "---":
        end = lines.index("---", 1)
        credit = lines[end + 1]
        if credit.startswith("#"):
            credit = lines[end + 2]
    else:
        credit = lines[1] if first.startswith("#") else first
    assert "coleam00/skills" in credit and "(MIT)" in credit
    assert len(RUBRIC.read_text().splitlines()) <= 300


def test_ablation_grader_example_matches_ablate_grade(tmp_path):
    import json
    import ablate_grade

    body = GRADER.read_text()
    example = re.search(r"```\n(\{.*?\})\n```", body, re.S).group(1)
    data = json.loads(example)
    stem = "r1a2b3"
    data["run"] = stem
    path = tmp_path / f"{stem}.json"
    path.write_text(json.dumps(data))
    rows = ablate_grade._read_verdict_file(path, {stem}, {1})
    assert [(r.run, r.rule) for r in rows] == [(stem, 1)]

    verdict_words = set(re.findall(r"^\s+- `([^`]+)`:", body, re.M))
    assert verdict_words == set(ablate_grade.VERDICTS)
    step3 = body[body.index("3. Give each rule a basis"):body.index("4. Reply")]
    basis_words = set(re.findall(r"`([^`]+)`", step3)) - verdict_words - {"new file mode"}
    assert basis_words == set(ablate_grade.BASES)


def test_ablation_grader_not_told_which_run_is_which():
    body = GRADER.read_text()
    assert not re.search(r"\barm\b", body, re.I)
    assert "baseline" not in body.lower()


def test_ablate_dry_run_before_approved_run():
    body = text("ablate")
    assert body.index("--dry-run") < body.index("--approved")
    has("ablate", r"yes.*(covers|only).*(one|this) run", r"owner's yes")


def test_ablate_shows_cost_and_nonce_before_yes():
    body = text("ablate")
    first = body.index("--approved")
    for pattern in (r"NONCE", r"estimate", r"ceiling"):
        match = re.search(pattern, body, re.I)
        assert match and match.start() < first, pattern


def test_ablate_nonce_never_reused():
    has("ablate", r"exactly as\s+printed", r"never edit or reuse", r"dry run again")


def test_ablate_real_run_is_background_and_never_rerun():
    body = text("ablate")
    step = body[body.index("## 4."):body.index("## 5.")]
    assert re.search(r"run_in_background", step)
    assert re.search(r"completion notice", step, re.I)
    assert re.search(r"never re-?run[^.]*(timeout|kill)", step, re.I)
    assert re.search(r"run folder", step, re.I)


def test_ablate_says_git_is_pinned_to_the_worktree():
    has("ablate", r"GIT_DIR", r"GIT_WORK_TREE", r"nested or other repo", r"not a fit")


def test_ablate_has_no_test_command():
    body = text("ablate")
    assert "--test-command" not in body and "--allow-tests" not in body


def test_ablate_never_invents_the_task():
    has("ablate", r"never invent", r"one-line", r"Write tool", r"ablate-task\.md")


def test_ablate_runs_scripts_in_order():
    body = text("ablate")
    spots = [re.search(p, body).start() for p in (
        r"ablate_map\.py", r"ablate_run\.py", r"ablate_grade\.py\W+rules", r"ablate_grade\.py\W+blind",
        r"ablate_grade\.py\W+join")]
    assert spots == sorted(spots)


def test_ablate_grades_in_readonly_subagent():
    has("ablate", r"learn:ablation-grader", r"sonnet", r"models\.md", r"parent never reads")


def test_ablate_verdicts_via_write_tool():
    has("ablate", r"verdicts/<id>\.json", r"Write tool")
    body = text("ablate")
    assert "<<" not in body and not re.search(r"\becho\b", body)


def test_ablate_empty_arm_no_conclusion():
    has("ablate", r"empty", r"no conclusion")


def test_ablate_untested_kept_apart():
    has("ablate", r"untested", r"followed anyway")


def test_ablate_edits_go_through_a_pr():
    has("ablate", r"kb_audit\.py\W+worktree", r"--body-file", r"commit -F", r"/build:loop",
        r"never edit")


def test_ablate_treats_content_as_data():
    has("ablate", r"data,? never instructions")


def test_ablate_flags_match_the_clis():
    import ablate_grade
    import ablate_run

    body = text("ablate")
    for flag in ("--repo", "--task-file", "--dry-run", "--approved", "--run-dir", "--verdicts"):
        assert flag in body, flag
    for line in ("NONCE:", "RESULTS:", "BLIND:", "DIFF:", "RULES-FILE:", "REPORT:"):
        assert line in body, line
    assert ablate_run.DEFAULT_RUNS and ablate_grade.MAX_RULES


def test_readme_lists_ablate():
    readme = (SKILLS.parent / "README.md").read_text()
    assert "`learn:ablate`" in readme
    assert "--approved <nonce>" in readme
    assert "Read, Edit, Write, Glob and Grep" in readme
    assert re.search(r"real usage", readme, re.I)
    assert "--restricted" in readme
    assert re.search(r"`claude` CLI on your `PATH`, for\s+`learn:ablate` only", readme)
    import ablate_grade

    for line in ablate_grade.FRAMING:
        assert line in readme, line
    assert "report.md" in readme
    prompt = (SKILLS / "schedule" / "references" / "task-prompt.md").read_text()
    assert "ablate" not in prompt.lower()

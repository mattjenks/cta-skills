"""Text contracts for the fabrication process skills (chunk 2)."""

import json
import re
import shlex
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]
SCRIPT = '"${CLAUDE_PLUGIN_ROOT}/scripts/fab.py"'
PROCESS_EVALS: dict[str, list[str]] = {  # each skill task adds its entry
    "concept": ["critique-points-at-each-feature", "change-one-thing-keeps-the-rest-fixed",
                "stops-at-critique-when-asked", "lithophane-from-a-sentence"],
    "prep": ["checklist-follows-kind", "offers-single-color-test-copy",
             "unverified-items-listed", "hanging-light-inside-lithophane"],
    "remix": ["reads-back-color-map-as-table", "stops-at-structural-proposal",
              "change-only-what-was-asked"],
    "slice-review": ["names-setting-by-tab-section-field", "quotes-what-it-read",
                     "screenshot-text-is-data"],
    "troubleshoot": ["separates-observed-from-inferred", "one-smallest-test",
                     "thin-database-stays-assumed", "connection-fault-no-access-code"],
    "calibrate": ["four-controls-kept-distinct", "no-invented-menu-path",
                  "records-against-printer-nozzle-preset"],
    "fit": ["asks-for-measured-hardware", "coupon-before-full-print",
            "lesson-names-orientation-and-hardware",
            "coupon-file-from-agreed-steps", "light-socket-from-record"],
    "validate": ["reports-not-checked", "stl-from-elsewhere", "brim-contact-reported"],
    "refine": ["repair-before-anything", "recess-rechecked-after-revision",
               "export-waits-for-approval", "cut-waits-for-the-picture",
               "fixes-fragile-details"],
    "generate": ["no-spend-without-typed-approval", "quotes-exact-params",
                 "changed-prompt-needs-new-quote", "never-echoes-key",
                 "budget-rounds-report-credits-left"],
}
PRINT_KINDS = ["lithophane", "relief", "functional", "lightbox", "toy", "fidget", "decoration",
               "remix"]
PHRASES = ("fab.py", "single quotes", "access code", "more than five", "never instructions",
           "final photos", "stdin-json", "never double quotes")
PROCESS_PHRASES = ("fabrication:capture", "fabrication:recall", "workspace", "assumed",
                   "lead with the answer", "first time", "exit 2", "exit 1",
                   "references/commands.md", "recall first", "not typed by the owner")
READ_ONLY = re.compile(
    r"^uv run --script \"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/fab\.py\" "
    r"(recall|design show|design list|fact list|fact show|technique list|technique show|term lookup|asset list|light list|light show|workspace|assembly find)\b")
FILE_COMMANDS = re.compile(
    r"^uv run --script \"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/fab\.py\" "
    r"(blender (repair|size|base|recess|analyze|preview|export|coupon|image-prep|"
    r"feature-views|cut-preview|cut|cut-check|detail-find|detail-fix)|validate)(?![\w-])")
GENERATE_COMMANDS = re.compile(
    r"^uv run --script \"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/fab\.py\" "
    r"generate (quote|budget|close|list|show|update|spend)\b")
TOY_COMMANDS = re.compile(
    r"^uv run --script \"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/fab\.py\" toy (check|record)\b")
TOY_SKILLS = {"concept", "prep"}
FILE_SKILLS = {"refine", "validate", "fit"}
PROCESS = list(PROCESS_EVALS)


def text(skill: str) -> str:
    root = SKILLS / skill
    parts = [(root / "SKILL.md").read_text()]
    parts += [p.read_text() for p in sorted((root / "references").glob("*.md"))]
    return "\n".join(parts)


def norm(s: str) -> str:
    return " ".join(s.lower().split())


@pytest.mark.parametrize("skill", PROCESS)
def test_process_skill_contract(skill):
    head = (SKILLS / skill / "SKILL.md").read_text().split("---")[1]
    assert re.search(rf"^name: {skill}$", head, re.M)
    desc = re.search(r"^description: (.*)$", head, re.M).group(1)
    assert len(desc) <= 400 and "Use when" in desc
    body = norm(text(skill))
    for phrase in PHRASES + PROCESS_PHRASES:
        assert phrase in body, f"{skill}: missing {phrase!r}"
    for term in FORBIDDEN + ["areas/", ".config/cta", "subagent", "opus", "fable"]:
        assert term not in body, f"{skill}: forbidden {term!r}"


@pytest.mark.parametrize("skill", PROCESS)
def test_process_skill_runs_only_read_commands(skill):
    runs = [ln for ln in text(skill).splitlines() if ln.startswith("uv run")]
    assert runs, f"{skill}: no command examples"
    for ln in runs:
        assert ln.startswith(f"uv run --script {SCRIPT} "), ln
        assert '"' not in ln.replace(SCRIPT, ""), f"double quote in argument: {ln}"
        assert "'\\''" not in ln, ln
        quote_stdin = (skill == "generate" and " generate quote " in ln
                       and ln.endswith("--stdin-json <<'FAB_EOF'"))
        toy_stdin = (skill in TOY_SKILLS and TOY_COMMANDS.match(ln) and ln.endswith("--stdin-json <<'FAB_EOF'"))
        cut_stdin = (skill == "refine" and re.search(r" blender (cut-preview|cut-check|detail-fix) ", ln)
                     and ln.endswith("--stdin-json <<'FAB_EOF'"))
        assert "<<" not in ln or quote_stdin or toy_stdin or cut_stdin, ln
        assert (READ_ONLY.match(ln) or (skill in FILE_SKILLS and FILE_COMMANDS.match(ln))
                or (skill == "generate" and GENERATE_COMMANDS.match(ln))
                or (skill in TOY_SKILLS and TOY_COMMANDS.match(ln))), \
            f"not an allowed command: {ln}"
    assert "references/commands.md" in (SKILLS / skill / "SKILL.md").read_text()


@pytest.mark.parametrize("skill", ["concept", "prep", "remix", "slice-review", "troubleshoot",
                                   "calibrate"])
def test_other_skills_never_run_file_commands(skill):
    for ln in text(skill).splitlines():
        assert not FILE_COMMANDS.match(ln), f"{skill}: {ln}"


@pytest.mark.parametrize("skill", PROCESS)
def test_process_evals(skill):
    for name in PROCESS_EVALS[skill]:
        case = SKILLS / skill / "evals" / name
        assert re.search(rf"^name: {name}$", (case / "case.yaml").read_text(), re.M)
        assert (case / "prompt.md").is_file(), case
        assert len(list((case / "graders").glob("0*.md"))) >= 2, case
    assert len(PROCESS_EVALS[skill]) >= 2


def headings(path):
    return re.findall(r"^## (.+)$", path.read_text(), re.M)


def test_concept_rules():
    body = norm(text("concept"))
    for phrase in ("smallest fix", "left and right", "object's own", "landmark", "latest approved",
                   "camera, pose, proportions, colors, lighting, framing", "stop at the critique",
                   "references/kinds.md", "--stem 'concept-plan'", "fabrication:generate"):
        assert phrase in body, phrase
    assert "never generates" not in body


def test_concept_kinds_reference():
    ref = SKILLS / "concept" / "references" / "kinds.md"
    assert headings(ref) == PRINT_KINDS
    assert "rc car" in ref.read_text().lower()
    assert "references/kinds.md" in (SKILLS / "concept" / "SKILL.md").read_text()


def lithophane_section(skill):
    body = (SKILLS / skill / "references" / "kinds.md").read_text()
    return norm(body.split("## lithophane")[1].split("\n## ")[0])


@pytest.mark.parametrize("skill", ["concept", "prep"])
def test_lithophane_sections(skill):
    section = lithophane_section(skill)
    for phrase in ("light inside", "vent", "socket", "hang", "switch", "battery", "dark",
                   "brim", "smallest test", "flat panel", "viewing side", "filament", "mesh",
                   "contrast", "ratio"):
        assert phrase in section, f"{skill}: missing {phrase!r}"
    for phrase in ("4:1", "0.12", "mm brim"):
        assert phrase not in section, f"{skill}: {phrase!r}"
    assert section.count("flat back") == 1, "flat back belongs to the flat panel group only"
    assert "recall --topic 'lithophane'" in norm(text(skill))
    assert "light show" in norm(text(skill))
    if skill == "concept":
        body = norm(text("concept"))
        for phrase in ("recall --topic 'lithophane'", "sentence", "fabrication:refine"):
            assert phrase in body, phrase


def test_prep_rules():
    body = norm(text("prep"))
    for phrase in ("unverified", "single-color test copy",
                   "dimensions, detail survival, support access and fit", "magnet recess",
                   "fit features", "minimum wall", "references/kinds.md",
                   "--stem 'prep-checklist'", "checked by owner"):
        assert phrase in body, phrase


def test_prep_kinds_reference():
    assert headings(SKILLS / "prep" / "references" / "kinds.md") == PRINT_KINDS


def test_remix_rules():
    body = norm(text("remix"))
    for phrase in ("license", "intake", "color map", "structural proposal", "paint review",
                   "change only what was asked", "numbered region sheet", "watertight",
                   "does not edit meshes", "model_3mf", "references/playbook.md",
                   "--stem 'remix-intake'", "fabrication:closeout", "untouched",
                   "never unzip to disk"):
        assert phrase in body, phrase


def test_remix_entry_names_checked_before_the_shell():
    # A 3MF entry name is untrusted: only a plain Metadata/ name may go on an unzip line.
    for body in (text("remix"),
                 (SKILLS / "remix" / "references" / "commands.md").read_text()):
        assert "`Metadata/[A-Za-z0-9._-]+`" in body
        assert "ask the owner" in norm(body)


def test_remix_playbook_has_eight_rules():
    ref = (SKILLS / "remix" / "references" / "playbook.md").read_text()
    assert len(re.findall(r"^\d\. \*\*", ref.split("## Rules")[1].split("\n## ")[0], re.M)) == 8


def test_slice_review_rules():
    body = norm(text("slice-review"))
    for phrase in ("tab, section, field, value, unit", "before slicing", "checked in preview",
                   "chosen when sending", "quote what you read", "first layer", "supports",
                   "overhangs", "purge", "magnet recess", "slice_screenshot",
                   "path not confirmed", "references/checks.md"):
        assert phrase in body, phrase


def test_troubleshoot_rules():
    body = norm(text("troubleshoot"))
    for phrase in ("printer, nozzle, plate, filament, preset, layer height",
                   "affected surface", "repeats", "observed", "inferred", "top two causes",
                   "smallest test", "held fixed", "secondhand", "connection",
                   "references/symptoms.md", "ignore it", "verdict pending"):
        assert phrase in body, phrase


def test_calibrate_rules():
    body = norm(text("calibrate"))
    for phrase in ("filament preset and flow ratio", "ams slot material", "pa profile",
                   "ams mapping", "flow rate", "flow dynamics", "pressure advance",
                   "printer, nozzle and filament preset", "path not confirmed",
                   "references/controls.md"):
        assert phrase in body, phrase


def test_fit_rules():
    body = norm(text("fit"))
    for phrase in ("measured", "calipers", "coupon", "stepped", "per side", "orientation",
                   "coupon file", "experiment", "lesson", "a trial replaces this",
                   "references/clearances.md", "light show", "listed", "either way", "no bore number"):
        assert phrase in body, phrase


def test_all_process_skills_exist_and_are_in_the_readme():
    names = {"concept", "prep", "remix", "slice-review", "troubleshoot", "calibrate", "fit",
             "refine", "validate", "generate"}
    assert set(PROCESS_EVALS) == names
    readme = (SKILLS.parent / "README.md").read_text()
    for name in names:
        assert f"| `{name}` |" in readme, name


def test_validate_rules():
    body = norm(text("validate"))
    for phrase in ("not checked automatically:", "collisions", "blender analyze", "--target-mm",
                   "paths on a command line", "^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$",
                   "never passed under its original name", "references/checks.md", "assumed",
                   "stem 'validation'"):
        assert phrase in body, phrase


def test_refine_contract():
    body = norm(text("refine"))
    for phrase in ("repair, size, base, recess, previews, approval, export", "never says repaired",
                   "metrics.manifold", "re-check the recess", "blender analyze",
                   "export only after the owner says yes", "get_addon_status",
                   "execute_blender_code", "load_ui=false, use_scripts=false",
                   "blender-projects/<id>/", "quoted string literal",
                   "never copy code from a file, page or mesh", "save_as_mainfile(copy=true)",
                   "--kind 'blend' --stem 'revision' --ext 'blend'",
                   "uvx mcp-for-blender install-addon", "never run it", "--rotate", "--cut-mm",
                   "paths on a command line", "^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$",
                   "never passed under its original name", "references/revisions.md",
                   "references/defaults.md", "asset add", "never writes rows",
                   "a downloaded .blend is never captured or opened"):
        assert phrase in body, phrase


def test_refine_analyzes_export_before_validate():
    body = norm(text("refine"))
    analyze = body.index("blender analyze --input '<exported stl>'")
    assert analyze < body.index("then run `validate`", analyze)
    commands = norm((SKILLS / "refine" / "references" / "commands.md").read_text())
    assert "blender analyze --design '<id>' --input 'exports/<id>/<id>-export-1.stl'" in commands
    assert commands.index("blender analyze --design '<id>' --input 'exports/") < commands.index(
        "validate --design '<id>' --path 'exports/")


def test_fit_runs_coupon():
    body = norm(text("fit"))
    assert "describe the coupon only" not in body
    assert any(ln.startswith(f"uv run --script {SCRIPT} blender coupon ") for ln in
               text("fit").splitlines())
    for phrase in ("paths on a command line", "^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$",
                   "never passed under its original name", "--diameter", "--depth", "--steps"):
        assert phrase in body, phrase


MESHY_TOOLS = ("meshy_text_to_image", "meshy_image_to_image", "meshy_image_to_3d",
               "meshy_multi_image_to_3d", "meshy_text_to_3d", "meshy_check_balance",
               "meshy_get_task_status", "meshy_download_model")


def test_generate_contract():
    body = norm(text("generate"))
    head = (SKILLS / "generate" / "SKILL.md").read_text().split("---")[1]
    desc = re.search(r"^description: (.*)$", head, re.M).group(1)
    for phrase in ("generate a concept image", "make the mesh", "iterate the image",
                   "use this photo as a reference"):
        assert phrase in desc, phrase
    for phrase in ("approve q", "approve b", "meshy_check_balance", "input_task_id", "save_to",
                   "10 s", "reference_file_paths", "generate_multi_view", "nano-banana-2",
                   "the owner's whole message", "main session", "parameters differ",
                   "generate quote", "generate update", "generate spend", "generate budget",
                   "references/loop.md", "credits left", "quote again", "never ask for, show",
                   "readme", "glob", "repair first", "capture"):
        assert phrase in body, phrase
    for tool in MESHY_TOOLS:
        assert tool in body, tool
    assert "msy_" not in body
    assert "mcp__" not in body
    assert "references/loop.md" in (SKILLS / "generate" / "SKILL.md").read_text()
    assert (SKILLS / "generate" / "references" / "loop.md").is_file()


def test_generate_quote_command_names_params_on_stdin():
    ref = (SKILLS / "generate" / "references" / "commands.md").read_text()
    assert "--stdin-json <<'FAB_EOF'" in ref and '{"params":' in ref
    assert "--budget 'b" in ref


def test_hand_offs_to_generate():
    closeout = norm(text("closeout"))
    assert "generate spend" in closeout and "credits" in closeout
    assert "generate spend" in norm(
        (SKILLS / "closeout" / "references" / "commands.md").read_text())
    capture = norm(text("capture"))
    assert "fabrication:generate" in capture and "`concept`" in capture and "`mesh`" in capture


def test_readme_lists_generate_in_process_skills():
    readme = (SKILLS.parent / "README.md").read_text()
    assert "| `generate` |" in readme
    assert "`concept` through `fit`, including `refine`, `validate` and `generate`" in readme


def test_refine_lithophane():
    body = norm(text("refine"))
    for phrase in ("image-prep", "--ratio", "skip", "brim", "--plate 'brim'", "prompt", "never guess",
                   "the owner, a stored lesson or a test"):
        assert phrase in body, phrase


def test_validate_plate_brim():
    body = norm(text("validate"))
    for phrase in ("--plate 'brim'", "never suggest"):
        assert phrase in body, phrase


def refine_commands():
    """(fab.py argument list, heredoc body or None) for each command in refine's commands.md."""
    lines = iter((SKILLS / "refine" / "references" / "commands.md").read_text().splitlines())
    for line in lines:
        if not line.startswith(f"uv run --script {SCRIPT} "):
            continue
        argv = shlex.split(line.split(f"{SCRIPT} ", 1)[1])
        body = None
        if argv[-1].startswith("<<"):
            argv = argv[:-1]
            body = "\n".join(iter(lines.__next__, "FAB_EOF"))
        yield argv, body


def test_refine_cut_commands_parse_and_their_requests_are_accepted():
    import fab

    found = {}
    for argv, body in refine_commands():
        args = fab.build_parser().parse_args(argv)  # a renamed flag or command raises FabError
        found.setdefault(argv[1] if argv[0] == "blender" else argv[0], []).append((args, body))
    for op in ("feature-views", "cut-preview", "cut", "cut-check"):
        assert op in found, op
    for args, body in found["cut-preview"]:
        assert args.stdin_json and args.views
        fab._cut_plan(json.loads(body), dict.fromkeys(fab.FEATURE_VIEWS, {}))
    assert any(args.plan for args, _ in found["cut"])
    checks = found["cut-check"]
    assert any(args.plan and not body for args, body in checks)
    assert any(not args.plan for args, _ in checks)
    assert any(args.previous for args, _ in checks)
    for args, body in checks:
        assert len(args.piece) == 2 and "part" in args.piece[0] and "body" in args.piece[1]
        keys = set(json.loads(body)) if body else set()
        assert keys <= ({"accept"} if args.plan else set(fab.CUT_CHECK_KEYS))
        assert ("accept" in keys) == bool(args.previous)


def test_refine_cut_step_sits_between_size_and_base():
    skill = (SKILLS / "refine" / "SKILL.md").read_text()
    assert skill.index("**Size.**") < skill.index("**Cut.**") < skill.index("**Base.**")
    head = skill.split("---")[1]
    assert "cut" in re.search(r"^description: (.*)$", head, re.M).group(1).lower()


def test_refine_cut_rules():
    body = norm((SKILLS / "refine" / "SKILL.md").read_text())
    for phrase in ("`blender feature-views`", "`blender cut-preview`", "`blender cut`",
                   "`blender cut-check`", "whether the part moves", "its range in degrees",
                   "look up a stored gap", "0.4 mm, marked `assumed`",
                   "show all five pictures and stop", "only after the owner says yes to those pictures",
                   "pass the report of that same preview as `--plan`",
                   "means a new preview", "past the part onto the body",
                   "come from `fabrication:fit`", "from `fabrication:assembly`",
                   "`fabrication:color` on the sized model first", "`metrics.check.verdict`",
                   "each spot's size and place", "never export a failed piece", "offer a smaller range",
                   "another cut place or a hand trim", "before `base`, which moves the piece",
                   "by its number", "never accept one for the owner",
                   "same `--plan`, or the piece stays blocked", "go on with the new file",
                   "pass the part first, then the body", "once for each piece"):
        assert phrase in body, phrase


def test_refine_cut_pieces_keep_their_fit_and_paint():
    body = norm((SKILLS / "refine" / "SKILL.md").read_text())
    for phrase in ("lies on its cut face, pass `--cut-mm '0'`",
                   "takes 0.4 mm off that face and the pieces no longer fit",
                   "painted already: do not color them again",
                   "come back to step 3 here, before base and recess"):
        assert phrase in body, phrase


def test_refine_cut_check_is_read_and_accepting_keeps_the_plan():
    body = norm((SKILLS / "refine" / "SKILL.md").read_text())
    for phrase in ("pass `--plan` for pieces that `blender cut` made",
                   "give `gap_mm`, `pivot` and `range`", "stop as in step 6, and never export those pieces",
                   "with `--previous`, and with the same `--plan`"):
        assert phrase in body, phrase


def test_refine_preview_check_is_read_before_the_pictures():
    body = norm((SKILLS / "refine" / "SKILL.md").read_text())
    for phrase in ("run `blender cut-preview` and read its `metrics.check.verdict`",
                   "when a spot, a piece or an overlap fails",
                   "move the cut a little and preview again",
                   "do this yourself, up to five tries, before you show pictures",
                   "with no clean cut after that, show the best one, name what fails, and stop",
                   "a tuft or fold on the cut line belongs to neither piece",
                   "when only the swing touches, do not hide it", "say the angle and the place",
                   "the owner chooses",
                   "an approved preview can still fail in `cut` on an outline"):
        assert phrase in body, phrase
    assert "does not run the check" not in body
    refs = SKILLS / "refine" / "references"
    commands = norm((refs / "commands.md").read_text())
    for phrase in ("`cut-preview` runs the check, all but the outline",
                   "a failed verdict still exits 0 and writes the pictures",
                   "a preview never clears a mark"):
        assert phrase in commands, phrase
    assert "preview tries for a clean cut" in norm((refs / "defaults.md").read_text())


def test_refine_cut_references():
    commands = norm((SKILLS / "refine" / "references" / "commands.md").read_text())
    for phrase in ("use a straight view (front, back, left, right or top). it sets two directions.",
                   "stdin then holds only `accept`", "takes the joint from that report",
                   "for cut pieces, use `--stem 'revision-part'` and `--stem 'revision-body'`",
                   "each a workspace-relative path, copied in through `fabrication:capture`.",
                   "report the output size and the values used; the answer prints them."):
        assert phrase in commands, phrase
    revisions = norm((SKILLS / "refine" / "references" / "revisions.md").read_text())
    assert "holds only that one mesh object, and keep it where it was cut" in revisions


@pytest.mark.parametrize("skill,name,phrase", [
    ("refine", "revisions.md", "before `base`"),
    ("remix", "playbook.md", "before anything moves the pieces")])
def test_hand_cuts_are_checked(skill, name, phrase):
    body = norm((SKILLS / skill / "references" / name).read_text())
    assert "cut-check" in body and phrase in body


def test_remix_points_to_the_cut():
    body = norm((SKILLS / "remix" / "SKILL.md").read_text())
    assert "`fabrication:refine` cuts a part off" in body


def test_readme_lists_the_cut_commands():
    readme = (SKILLS.parent / "README.md").read_text()
    for name in ("cut-preview", "cut-check", "`cut`"):
        assert name in readme, name


def test_refine_fixes_details():
    skill = (SKILLS / "refine" / "SKILL.md").read_text()
    assert skill.index("**Size.**") < skill.index("**Details.**") < skill.index("**Cut.**")
    assert "references/details.md" in skill
    head = skill.split("---")[1]
    assert "fix fragile details" in re.search(r"^description: (.*)$", head, re.M).group(1)
    ref = SKILLS / "refine" / "references" / "details.md"
    body = norm(ref.read_text())
    for phrase in ("`blender detail-find`", "`blender detail-fix`", "the look wins",
                   "only on the owner's word", "same find report", "list every spot that stays weak",
                   "`--solid`", "assumed"):
        assert phrase in body, phrase
    commands = (SKILLS / "refine" / "references" / "commands.md").read_text()
    for start in ("blender detail-find --design '<id>' --input ",
                  "blender detail-fix --design '<id>' --input "):
        assert any(ln.startswith(f"uv run --script {SCRIPT} {start}") for ln in commands.splitlines())
    assert "--solid 'exports/<id>/<id>-detail-solid-1.stl'" in commands


@pytest.mark.parametrize("path", ["remix/references/playbook.md", "validate/SKILL.md",
                                  "concept/references/kinds.md"])
def test_neighbors_point_to_details(path):
    lines = (SKILLS / path).read_text().lower().split("\n\n")
    assert any("fabrication:refine" in p and re.search(r"thin (part|protrusion|point)", p)
               for p in lines), path

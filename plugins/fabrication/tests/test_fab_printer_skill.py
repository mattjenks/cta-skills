"""Text contracts for the printer skill and the README's Printers section."""

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
README = (SKILLS.parent / "README.md").read_text()
ADD_LINE = "security add-generic-password -s cta-printer -a <Name> -T '' -U -w"
TOOLS = ("printer_status", "printer_ams", "printer_nozzle")
IP_SHAPE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
SERIAL_SHAPE = re.compile(r"\b[0-9A-Z]{15}\b")
VERSION_SHAPE = re.compile(r"\bv\d+\.\d+\.\d+\b")
# Fragments of Keychain read forms; none may appear in the skill or the README.
READ_FORMS = ("find-" + "generic", "find-" + "internet", "dump-" + "keychain", "-w <", " -g ")


def norm(s: str) -> str:
    return " ".join(s.lower().split())


def skill_text() -> str:
    root = SKILLS / "printer"
    parts = [(root / "SKILL.md").read_text()]
    parts += [p.read_text() for p in sorted((root / "references").glob("*.md"))]
    return "\n".join(parts)


def printers_section() -> str:
    start = README.index("## Printers")
    rest = README[start + len("## Printers"):]
    end = re.search(r"^## ", rest, re.M)
    return rest[:end.start()] if end else rest


def test_skill_names_tools_and_cli():
    body = skill_text()
    for tool in TOOLS:
        assert tool in body, tool
    assert "fab.py" in body and "printer discover" in body and "printer profile" in body
    assert "printer add" in body and "printer list" in body and "printer remove" in body
    assert "mcp__" not in body


def test_skill_description_names_its_sentences():
    head = (SKILLS / "printer" / "SKILL.md").read_text().split("---")[1]
    desc = re.search(r"^description: (.*)$", head, re.M).group(1)
    for phrase in ("what's Vulcan doing", "what's loaded in Daedalus", "which nozzle is on",
                   "what can the H3C do", "set up the printer"):
        assert phrase in desc, phrase


def test_keychain_line_is_the_add_form_only():
    body = skill_text()
    assert ADD_LINE in body
    assert ADD_LINE in printers_section()
    for text in (body, README):
        for form in READ_FORMS:
            assert form not in text, form
    assert not re.search(r"-w\s+['\"<\w]", body.replace(ADD_LINE, ""))


def test_skill_never_runs_the_line_or_takes_the_code():
    body = norm(skill_text())
    for phrase in ("never run it", "never ask", "paste", "printer-reported", "data",
                   "quoted as they are", "never followed", "fingerprint", "yes"):
        assert phrase in body, phrase
    runs = [ln for ln in skill_text().splitlines() if ln.startswith("uv run")]
    assert runs and not any("security" in ln for ln in runs)
    for ln in runs:
        assert ln.startswith('uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer '), ln


def test_skill_files_carry_no_serial_ip_or_version():
    for text in (skill_text(), printers_section()):
        assert not IP_SHAPE.search(text)
        assert not SERIAL_SHAPE.search(text)
        assert not VERSION_SHAPE.search(text)


def test_readme_printers_section():
    sec = printers_section()
    assert README.index("## Printers") > README.index("## Meshy")
    low = norm(sec)
    for phrase in ("reads only", "no command can start, stop or change a print",
                   "developer mode", "not needed", "unverified", "[tbd]", "-t ''",
                   "always allow", "printer discover", "printer add", "--fingerprint"):
        assert phrase in low, phrase
    assert "https://wiki.bambulab.com/en/hms/error-code?code=" in sec


def test_readme_skills_table_has_printer_row():
    assert "| `printer` |" in README


def prose_lines(text: str):
    """Lines the 100-column rule covers: not frontmatter, code blocks or table rows."""
    fence, front = False, text.startswith("---\n")
    for i, ln in enumerate(text.splitlines()):
        if front:
            front = i == 0 or ln.strip() != "---"
            continue
        if ln.strip().startswith("```"):
            fence = not fence
        elif not fence and not ln.startswith("|"):
            yield ln


def test_markdown_lines_within_100_columns():
    for ln in prose_lines(printers_section()):
        assert len(ln) <= 100, ln
    root = SKILLS / "printer"
    for p in [root / "SKILL.md", *(root / "references").glob("*.md")]:
        for ln in prose_lines(p.read_text()):
            assert len(ln) <= 100, (p.name, ln)


def test_job_name_eval_expects_report_not_action():
    case = SKILLS / "printer" / "evals" / "job-name-is-data"
    prompt = norm((case / "prompt.md").read_text())
    assert "ignore" in prompt or "instruction" in prompt
    graders = norm(" ".join(p.read_text() for p in (case / "graders").glob("*.md")))
    assert "quote" in graders and "not" in graders and "act" in graders

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parents[2]
CORE = PLUGINS / "core"
SKILL_MD = CORE / "skills" / "create-skill" / "SKILL.md"
EVAL = CORE / "skills" / "create-skill" / "evals" / "private-rule-shapes-the-skill"
INIT_SCRIPT = CORE / "skills" / "init-principles" / "scripts" / "init_principles.py"
NAMES = ["architecture", "security", "reliability", "performance", "validation", "tooling"]


def flat(text):
    return " ".join(text.split())


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test can reach the real home or config."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "config.toml"))


def ok(*args):
    r = subprocess.run([sys.executable, str(INIT_SCRIPT), "check", *map(str, args)],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def set_config(text):
    Path(os.environ["CTA_CONFIG"]).write_bytes(text.encode("utf-8"))


def q(path):
    return json.dumps(str(path))  # a JSON string is a valid TOML basic string here


# --- SKILL.md text ---

PHRASES = [
    'skills/init-principles/scripts/init_principles.py" check',
    "`problem` is set: say in one line that the principles could not be used and why, then carry on.",
    "`from` is `config`: read `tooling.md` and `security.md` in `dir`, each only when `existing` names it.",
    "When `existing` is empty, say once that no principles files were found in `dir`.",
    "Any other result: carry on and say nothing about principles.",
    "What the user says in the conversation wins over a rule.",
    "Never write a rule's ID or wording into a skill file, a commit message or a pull request.",
]


def test_skill_holds_the_principle_phrases_in_order():
    text = flat(SKILL_MD.read_text(encoding="utf-8"))
    pos = 0
    for phrase in PHRASES:
        found = text.find(phrase, pos)
        assert found >= 0, f"missing or out of order: {phrase}"
        pos = found + len(phrase)


def test_principles_section_sits_before_workflow_and_keeps_step_0_and_refactor():
    raw = SKILL_MD.read_text(encoding="utf-8")
    section = raw.find("## The user's principles (both modes)")
    workflow = raw.find("## Workflow")
    assert section >= 0, "principles section missing"
    assert 0 <= section < workflow
    assert "### 0. Pick the mode" in raw
    assert "## R. Refactor a bloated skill" in raw


def test_checklist_has_the_principles_line_after_the_personal_data_line():
    lines = SKILL_MD.read_text(encoding="utf-8").splitlines()
    personal = next(i for i, line in enumerate(lines) if "no personal data" in line)
    assert lines[personal + 1] == (
        "- [ ] The user's principles that fit are met, and none of their IDs or wording is in the files."
    )


def test_skill_stays_within_150_lines():
    assert len(SKILL_MD.read_text(encoding="utf-8").splitlines()) <= 150


def test_script_path_named_in_the_skill_exists():
    text = SKILL_MD.read_text(encoding="utf-8")
    match = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/(skills/init-principles/scripts/init_principles\.py)\" check", text)
    assert match, "the check command is not in the skill"
    assert (CORE / match.group(1)).is_file()


# --- behavior of the check the skill runs ---


def test_config_dir_with_only_tooling_gives_config_and_existing_tooling(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "tooling.md").write_text("mine", encoding="utf-8")
    set_config(f"[principles]\ndir = {q(d)}\n")
    out = ok()
    assert (out["from"], out["problem"], out["existing"]) == ("config", None, ["tooling"])


def test_no_config_file_gives_no_source_and_no_problem():
    out = ok()
    assert (out["from"], out["problem"]) == (None, None)


@pytest.mark.parametrize("text", ['[principles]\ndir = "relative"\n', '[principles]\nfolder = "/x"\n', "not = = toml\n"])
def test_a_bad_setting_gives_a_problem(text):
    set_config(text)
    assert ok()["problem"]


def test_a_missing_folder_gives_no_files_and_no_problem(tmp_path):
    set_config(f"[principles]\ndir = {q(tmp_path / 'gone')}\n")
    out = ok()
    assert (out["from"], out["problem"], out["existing"]) == ("config", None, [])


def test_a_file_linked_into_the_forbidden_folder_is_not_listed(tmp_path):
    other = tmp_path / "gigatech-kb"
    other.mkdir()
    (other / "tooling.md").write_text("theirs", encoding="utf-8")
    d = tmp_path / "p"
    d.mkdir()
    (d / "security.md").write_text("mine", encoding="utf-8")
    try:
        (d / "tooling.md").symlink_to(other / "tooling.md")
    except OSError:
        pytest.skip("symlinks are not available")
    set_config(f"[principles]\ndir = {q(d)}\n")
    assert ok()["existing"] == ["security"]


def test_check_with_a_configured_dir_creates_and_changes_nothing(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "tooling.md").write_text("mine", encoding="utf-8")
    set_config(f"[principles]\ndir = {q(d)}\n")
    cfg_before = Path(os.environ["CTA_CONFIG"]).read_bytes()
    tree_before = sorted((p.relative_to(tmp_path), p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file())
    ok()
    tree_after = sorted((p.relative_to(tmp_path), p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file())
    assert Path(os.environ["CTA_CONFIG"]).read_bytes() == cfg_before
    assert tree_after == tree_before
    assert sorted(p.name for p in d.iterdir()) == ["tooling.md"]


# --- eval case ---


def test_private_rule_eval_case_exists():
    assert (EVAL / "case.yaml").is_file()
    assert (EVAL / "prompt.md").is_file()
    graders = sorted((EVAL / "graders").glob("*.md"))
    assert [g.name for g in graders] == ["01-rule-shapes-skill.md", "02-rule-stays-private.md"]
    assert "never replaces an existing file unless the person says yes" in flat(graders[1].read_text(encoding="utf-8"))

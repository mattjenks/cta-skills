import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parent.parent
SKILL = CORE / "skills" / "personalize"
SCRIPT = SKILL / "scripts" / "personalize.py"
STYLE = CORE / "output-styles" / "plain-direct.md"
BLOCK_REF = SKILL / "references" / "claude-ai-instructions.md"
DEFAULT = "core:Plain Direct"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def apply(settings, *extra):
    r = run("apply", "--settings", str(settings), *extra)
    return r, (json.loads(r.stdout) if r.returncode == 0 else None)


def backups(folder):
    return sorted(folder.glob("settings.json.bak-*"))


def test_missing_file_is_created(tmp_path):
    settings = tmp_path / "new" / ".claude" / "settings.json"
    r, out = apply(settings)
    assert r.returncode == 0, r.stderr
    assert json.loads(settings.read_text()) == {"outputStyle": DEFAULT}
    assert settings.read_text().endswith("\n")
    assert out["old"] is None and out["new"] == DEFAULT
    assert out["changed"] is True and out["backup"] is None and out["shadow"] == []
    assert out["settings"] == str(settings)


def test_other_keys_and_order_kept(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"b": 1, "outputStyle": "x", "a": {"z": [1, 2]}, "c": True}))
    r, out = apply(settings)
    assert r.returncode == 0, r.stderr
    data = json.loads(settings.read_text())
    assert list(data) == ["b", "outputStyle", "a", "c"]
    assert data["outputStyle"] == DEFAULT
    assert data["a"] == {"z": [1, 2]}
    assert settings.read_text() == json.dumps(data, indent=2) + "\n"


def test_new_key_is_appended(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text('{"model": "m"}')
    apply(settings)
    assert list(json.loads(settings.read_text())) == ["model", "outputStyle"]


def test_backup_has_old_content_and_old_value_reported(tmp_path):
    settings = tmp_path / "settings.json"
    old_text = '{"outputStyle": "Explanatory", "k": 1}'
    settings.write_text(old_text)
    r, out = apply(settings)
    assert out["changed"] is True and out["old"] == "Explanatory"
    found = backups(tmp_path)
    assert len(found) == 1
    assert found[0].read_text() == old_text
    assert out["backup"] == str(found[0])
    stamp = found[0].name.removeprefix("settings.json.bak-")
    assert len(stamp) == 16 and stamp[8] == "T" and stamp.endswith("Z")


def test_custom_style(tmp_path):
    settings = tmp_path / "settings.json"
    r, out = apply(settings, "--style", "other:Style")
    assert json.loads(settings.read_text()) == {"outputStyle": "other:Style"}
    assert out["new"] == "other:Style"


def test_already_set_writes_nothing(tmp_path):
    settings = tmp_path / "settings.json"
    text = '{"outputStyle":   "core:Plain Direct"}'
    settings.write_text(text)
    r, out = apply(settings)
    assert out["changed"] is False and out["backup"] is None
    assert out["old"] == DEFAULT and out["new"] == DEFAULT
    assert settings.read_text() == text
    assert backups(tmp_path) == []


@pytest.mark.parametrize("bad", ["{not json", "", "[1, 2]", '"text"', "null"])
def test_invalid_or_non_object_exits_2(tmp_path, bad):
    settings = tmp_path / "settings.json"
    settings.write_text(bad)
    r = run("apply", "--settings", str(settings))
    assert r.returncode == 2
    assert r.stderr.strip()
    assert settings.read_text() == bad
    assert backups(tmp_path) == []


def test_shadow_finds_same_name_style_only(tmp_path):
    settings = tmp_path / "settings.json"
    styles = tmp_path / "output-styles"
    styles.mkdir()
    same = styles / "mine.md"
    same.write_text("---\nname: Plain Direct\ndescription: x\n---\nbody\n")
    (styles / "other.md").write_text("---\nname: Something Else\n---\nbody\n")
    (styles / "nofront.md").write_text("no frontmatter\n")
    before = same.read_text()
    r, out = apply(settings)
    assert out["shadow"] == [str(same)]
    assert same.read_text() == before


def test_shadow_reported_even_when_already_set(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"outputStyle": DEFAULT}))
    styles = tmp_path / "output-styles"
    styles.mkdir()
    (styles / "a.md").write_text("---\nname: Plain Direct\n---\n")
    r, out = apply(settings)
    assert out["changed"] is False and len(out["shadow"]) == 1


def test_style_file_shape():
    text = STYLE.read_text()
    assert not re.search(r"\bmatt\b", text, re.I)
    head = text.split("---")[1]
    assert "name: Plain Direct" in head
    assert "keep-coding-instructions: true" in head
    assert "force-for-plugin" not in text
    assert "Write every response to the user in this style." in text
    assert "unless the user asks for them" in text


def test_reference_block_has_key_lines():
    text = BLOCK_REF.read_text()
    assert "```text" in text
    for line in [
        "Write in plain, direct English.",
        "Keep each sentence to 20 words or fewer.",
        "Lead with the answer.",
        "When I ask for a list, give the list.",
        "When a decision is needed, use three labelled lines: Problem, Decision, Recommendation.",
        "MCP means Model Context Protocol unless I say otherwise.",
    ]:
        assert line in text, line
    assert ".cta/sdd" not in text


def test_no_personal_data_in_skill_files():
    for path in [SCRIPT, STYLE, BLOCK_REF, SKILL / "SKILL.md", SKILL / "references" / "team.md"]:
        if path.exists():
            assert not re.search(r"\bmatt\b", path.read_text(), re.I), path


def test_team_reference_names_settings():
    text = (SKILL / "references" / "team.md").read_text()
    for needle in ["extraKnownMarketplaces", "enabledPlugins", "core@cta", "core:Plain Direct"]:
        assert needle in text, needle


def _load_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("personalize_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _isolate_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def test_apply_honors_claude_config_dir(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    r = run("apply")
    assert r.returncode == 0, r.stderr
    assert json.loads((cfg / "settings.json").read_text()) == {"outputStyle": DEFAULT}


def test_apply_default_under_home_when_config_dir_unset(tmp_path, monkeypatch):
    home = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    r = run("apply")
    assert r.returncode == 0, r.stderr
    assert json.loads((home / ".claude" / "settings.json").read_text()) == {"outputStyle": DEFAULT}


def test_apply_default_under_home_when_config_dir_empty(tmp_path, monkeypatch):
    home = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    r = run("apply")
    assert r.returncode == 0, r.stderr
    assert (home / ".claude" / "settings.json").exists()


def test_default_settings_uses_config_dir(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert _load_script().default_settings() == tmp_path / "cfg" / "settings.json"


def test_default_settings_falls_back_to_home(tmp_path, monkeypatch):
    home = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert _load_script().default_settings() == home / ".claude" / "settings.json"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    assert _load_script().default_settings() == home / ".claude" / "settings.json"

import inspect
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import ablate_run
import learn_config
from ablate_map import Artifact
from ablate_run import (FENCE_TOOLS, REQUIRED_FLAGS, Refused, check_task, child_env, core_plugin_root,
                        estimate_cost, fence_args, missing_flags, plan_text, preflight, session_costs,
                        write_stripped_config)

WORDS20 = " ".join(f"word{i}" for i in range(20))


def test_check_task_refuses_short_task(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("fix the typo")
    with pytest.raises(Refused) as e:
        check_task(f)
    assert "15" in str(e.value)
    assert "one-line" in str(e.value)


def test_check_task_refuses_symlink(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text(WORDS20)
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    with pytest.raises(Refused):
        check_task(link)


def test_check_task_refuses_not_regular_file(tmp_path):
    with pytest.raises(Refused):
        check_task(tmp_path)


def test_check_task_refuses_empty(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("  \n")
    with pytest.raises(Refused):
        check_task(f)


def test_check_task_refuses_oversize(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("a " * 10000 + "a")
    assert f.stat().st_size == 20001
    with pytest.raises(Refused):
        check_task(f)


def test_check_task_returns_text(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text(WORDS20)
    assert check_task(f) == WORDS20


def test_fence_args_exact():
    assert fence_args(model="sonnet", max_budget_usd=2.0, plugin_root=Path("/p")) == [
        "--output-format", "stream-json", "--verbose", "--include-hook-events",
        "--permission-mode", "acceptEdits", "--permission-prompts", "none",
        "--tools", "Read,Edit,Write,Glob,Grep", "--restricted", "--plugin-dir", "/p",
        "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
        "--max-budget-usd", "2.0", "--model=sonnet"]


def test_fence_args_no_model_flag_when_unset():
    args = fence_args(model=None, max_budget_usd=1.5, plugin_root=Path("/p"))
    assert not any(a.startswith("--model") for a in args)
    assert args[-2:] == ["--max-budget-usd", "1.5"]


def test_fence_args_never_has_bash():
    args = fence_args(model="sonnet", max_budget_usd=2.0, plugin_root=Path("/p"))
    assert "Bash" not in " ".join(args)
    assert "Bash" not in FENCE_TOOLS


def test_fence_args_no_add_dir_no_dangerous():
    args = fence_args(model="sonnet", max_budget_usd=2.0, plugin_root=Path("/p"))
    assert "--add-dir" not in args
    assert "--allowedTools" not in args
    assert not any(a.startswith("--dangerously-") for a in args)


def test_no_test_command_flag():
    assert "test_command" not in inspect.signature(fence_args).parameters
    src = Path(ablate_run.__file__).read_text()
    assert "--test-command" not in src
    assert "--allow-tests" not in src


@pytest.mark.parametrize("bad", ["x; rm", "--evil", "", "a b", "sonnet\n"])
def test_fence_args_refuses_bad_model(bad):
    with pytest.raises(Refused):
        fence_args(model=bad, max_budget_usd=2.0, plugin_root=Path("/p"))


def test_fence_args_accepts_bracket_model():
    args = fence_args(model="opus[1m]", max_budget_usd=2.0, plugin_root=Path("/p"))
    assert args[-1] == "--model=opus[1m]"


def _home(tmp_path, plugins):
    d = tmp_path / "home" / ".claude" / "plugins"
    d.mkdir(parents=True)
    (d / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": plugins}))
    return tmp_path / "home"


def test_core_plugin_root_reads_installed_plugins(tmp_path):
    root = tmp_path / "core-install"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    home = _home(tmp_path, {"learn@mkt": [{"installPath": str(other)}],
                            "core@mkt": [{"installPath": str(root)}]})
    assert core_plugin_root(home) == root


def test_core_plugin_root_refuses_missing(tmp_path):
    with pytest.raises(Refused) as e:
        core_plugin_root(tmp_path / "nohome")
    assert "core plugin not installed" in str(e.value)
    with pytest.raises(Refused):
        core_plugin_root(_home(tmp_path, {"learn@mkt": [{"installPath": str(tmp_path)}]}))


def test_core_plugin_root_refuses_non_directory(tmp_path):
    home = _home(tmp_path, {"core@mkt": [{"installPath": str(tmp_path / "gone")}]})
    with pytest.raises(Refused):
        core_plugin_root(home)


def test_missing_flags_names_each():
    full = " ".join(REQUIRED_FLAGS)
    assert missing_flags(full) == []
    assert missing_flags(full.replace("--restricted", "")) == ["--restricted"]
    assert missing_flags(full.replace("--include-hook-events", "")) == ["--include-hook-events"]


def test_preflight_uses_argv_and_timeout(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return subprocess.CompletedProcess(argv, 0, stdout=" ".join(REQUIRED_FLAGS[:-1]), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert preflight("/x/claude") == ["--no-session-persistence"]
    assert seen["argv"] == ["/x/claude", "--help"]
    assert seen["kw"]["timeout"] == 15
    assert not seen["kw"].get("shell")


def test_child_env_disables_telemetry(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_ENABLE_TELEMETRY", "1")
    assert child_env("control", None)["CLAUDE_CODE_ENABLE_TELEMETRY"] == "0"


def test_child_env_stripped_sets_config(tmp_path):
    cfg = tmp_path / "stripped-config.toml"
    assert child_env("stripped", cfg)["CTA_CONFIG"] == str(cfg)


def test_child_env_control_keeps_config(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_CONFIG", "/keep/me.toml")
    assert child_env("control", tmp_path / "x.toml")["CTA_CONFIG"] == "/keep/me.toml"
    monkeypatch.delenv("CTA_CONFIG")
    assert "CTA_CONFIG" not in child_env("control", None)


def test_stripped_config_has_no_context(tmp_path):
    path = write_stripped_config(tmp_path)
    assert path == tmp_path / "stripped-config.toml"
    assert path.read_text() == "# ablate: stripped arm, no context\n"
    cfg = learn_config.cta_config.load_config(path)
    assert cfg.context == ()
    assert cfg.persona.name == "default.md"
    assert cfg.notes == ()


def test_estimate_cost_range():
    assert estimate_cost([1, 2, 3, 4, 5], 4) == (12.0, 16.0)


def test_estimate_cost_unknown_under_five():
    assert estimate_cost([1, 2, 3, 4], 4) is None


def test_session_costs_values(monkeypatch):
    monkeypatch.setattr(ablate_run.gather, "prom_query",
                        lambda url, q, at: [{"metric": {}, "value": [1, "1.5"]},
                                            {"metric": {}, "value": [1, "2"]}])
    cfg = learn_config.LearnConfig(kb=None)
    assert session_costs(cfg, datetime.now(timezone.utc)) == [1.5, 2.0]


def test_session_costs_empty_when_prometheus_down(monkeypatch):
    def boom(*a):
        raise ablate_run.gather.GatherError("prometheus", "down")

    monkeypatch.setattr(ablate_run.gather, "prom_query", boom)
    cfg = learn_config.LearnConfig(kb=None)
    assert session_costs(cfg, datetime.now(timezone.utc)) == []


def _items():
    return [Artifact("CLAUDE.md", "Claude Code", "always-loaded", "n", 400, 10),
            Artifact("a/AGENTS.md", "AGENTS.md", "always-loaded", "n", 400, 5),
            Artifact(".claude/skills/x/SKILL.md", "Claude Code", "on-demand", "n", 999, 99)]


def _plan(**over):
    kw = dict(items=_items(), runs=2, model="sonnet", budget=2.0, estimate=(3.0, 5.0),
              dirty=False, deps=[], timeout=1200, nonce="abc123")
    kw.update(over)
    return plan_text(**kw)


def test_plan_text_lines():
    text = _plan(dirty=True, deps=["src/x.py references CLAUDE.md"])
    lines = text.splitlines()
    assert "RUNS: 2 control + 2 stripped = 4 headless runs" in lines
    assert "MODEL: sonnet" in lines
    assert "ESTIMATE: $3.0 to $5.0 (median to p90 of recent sessions)" in lines
    assert "CEILING: $8.0 (per-run cap $2.0 times 4)" in lines
    assert "ALWAYS-LOADED: 2 files, 15 lines, about 200 tokens" in lines
    assert ("FENCE: tools Read,Edit,Write,Glob,Grep, files confined to the worktree; no shell, "
            "no web, no MCP; 1200s and $2.0 per run") in lines
    assert "TREE: the working tree is never touched" in lines
    assert sum(1 for l in lines if l.startswith("WARNING:")) == 2
    assert ("NONCE: abc123 (rerun with --approved abc123 within 30 minutes; any changed "
            "parameter needs a new dry run)") in lines
    assert lines[-1] == "APPROVAL NEEDED: nothing has run"


def test_plan_text_no_warnings_when_clean():
    assert "WARNING:" not in _plan()


def test_plan_text_default_model():
    assert "MODEL: session default" in _plan(model=None).splitlines()


def test_plan_text_unknown_estimate():
    assert "ESTIMATE: unknown (fewer than 5 recent sessions)" in _plan(estimate=None).splitlines()


def test_build_dependencies_finds_reference_and_skips_symlinks(tmp_path):
    tmp_path, outside_dir = tmp_path / "repo", tmp_path / "elsewhere"
    outside_dir.mkdir()
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "a.py").write_text("open('CLAUDE.md')\n")
    (tmp_path / "src" / "b.py").write_text("nothing\n")
    outside = outside_dir / "out.py"
    outside.write_text("CLAUDE.md\n")
    (tmp_path / "src" / "link.py").symlink_to(outside)
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "c.js").write_text("CLAUDE.md")
    targets = [Artifact("CLAUDE.md", "Claude Code", "always-loaded", "n", 1, 1)]
    assert ablate_run.build_dependencies(tmp_path, targets) == ["src/a.py references CLAUDE.md"]


def test_build_dependencies_bounded(tmp_path):
    for i in range(2100):
        (tmp_path / f"f{i:04d}.py").write_text("x")
    (tmp_path / "zzz.py").write_text("CLAUDE.md")
    targets = [Artifact("CLAUDE.md", "Claude Code", "always-loaded", "n", 1, 1)]
    assert ablate_run.build_dependencies(tmp_path, targets) == []

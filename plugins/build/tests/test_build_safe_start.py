"""No build hook or commit gate start runs the Python that the open project brings."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_project import OLD_HOOK, ROUTES, PlantedProject, hook_commands  # noqa: E402
from test_gitgate import FAKE_GITLEAKS, FAKE_SEMGREP, HOOK_NAMES, MARK  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
COMMANDS = hook_commands(PLUGIN)
GUARD = next(command for event, command in COMMANDS if event == "PreToolUse")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the launcher tests use a POSIX PATH")


@pytest.fixture
def planted(tmp_path):
    return PlantedProject(tmp_path, PLUGIN)


def _git(planted, *arguments):
    subprocess.run([shutil.which("git"), *arguments], cwd=planted.project, env=planted.env(),
                   capture_output=True, check=True, timeout=60)


def _gated(planted):
    """Make the planted project a repository that the gate guard and the commit gate judge."""
    _git(planted, "init", "-q")
    (planted.project / ".cta").mkdir()
    (planted.project / ".cta" / "active-build").write_text("{}\n", encoding="utf-8")


def _skip_commit(planted, cwd=True):
    data = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "git commit --no-verify -m x"}}
    if cwd:
        data["cwd"] = str(planted.project)
    return json.dumps(data)


def _assert_refused(done):
    assert done.returncode == 2, done.stderr
    assert "--no-verify" in done.stderr


def test_every_start_is_covered():
    assert len(COMMANDS) == 3


def test_the_fixture_catches_the_old_start(planted):
    script = planted.installed / "hooks" / "gate_session.py"
    for route in ROUTES:
        planted.reset()
        planted.shell(OLD_HOOK.format(script=script), "{}", route)
        assert planted.ran(), route


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("event,command", COMMANDS)
def test_no_start_runs_the_projects_python(planted, event, command, route):
    done = planted.shell(command, json.dumps({"hook_event_name": event, "cwd": str(planted.project)}), route)
    assert done.returncode == 0, done.stderr
    assert not planted.ran()


@pytest.mark.parametrize("route", ROUTES)
def test_the_gate_guard_still_refuses_there(planted, route):
    _gated(planted)
    _assert_refused(planted.shell(GUARD, _skip_commit(planted), route))
    # With no "cwd" in the input, the guard judges the current folder, which is still the project.
    _assert_refused(planted.shell(GUARD, _skip_commit(planted, cwd=False), route))
    assert not planted.ran()


@posix_only
@pytest.mark.parametrize("name", HOOK_NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_a_git_hook_launcher_does_not_run_the_projects_python(planted, name, route):
    _git(planted, "init", "-q")
    done = planted.argv(["sh", str(planted.installed / "hooks" / "git" / name)], route=route)
    assert done.returncode == 0, done.stderr
    assert not planted.ran()


@posix_only
@pytest.mark.parametrize("route", ROUTES)
def test_the_commit_gate_still_stops_a_commit_there(planted, route):
    _gated(planted)
    for key, value in (("user.name", "Ada"), ("user.email", "ada@example.invalid"), ("commit.gpgsign", "false"),
                       ("core.hooksPath", (planted.installed / "hooks" / "git").as_posix())):
        _git(planted, "config", key, value)
    (planted.project / "a.py").write_text(f"x = '{MARK}'\n", encoding="utf-8")
    _git(planted, "add", "a.py")
    fake = planted.base / "fakebin"
    fake.mkdir()
    for name, body in (("semgrep", FAKE_SEMGREP), ("gitleaks", FAKE_GITLEAKS)):
        (fake / name).write_text(body, encoding="utf-8")
        (fake / name).chmod(0o755)

    path = f"{fake}{os.pathsep}{planted.env(route)['PATH']}"
    done = planted.argv(["git", "commit", "-m", "x"], route=route, extra={"PATH": path})

    assert done.returncode != 0, done.stdout
    assert "cta commit gate" in done.stderr
    assert "r.danger" in done.stderr, done.stderr  # the scan ran and blocked, not a broken start
    head = planted.argv(["git", "rev-parse", "--verify", "-q", "HEAD"], route=route)
    assert head.returncode != 0, head.stdout
    assert not planted.ran()


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runs hooks only on Windows")
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("event,command", COMMANDS)
def test_hook_starts_work_in_powershell(planted, event, command, route):
    _gated(planted)
    stdin = (_skip_commit(planted) if command == GUARD
             else json.dumps({"hook_event_name": event, "cwd": str(planted.project)}))
    # A real session has PATHEXT. Without it PowerShell does not wait for a program's exit code.
    done = planted.argv([shutil.which("powershell"), "-NoProfile", "-NonInteractive", "-Command",
                         f"{command}; exit $LASTEXITCODE"],
                        stdin, route, extra={"PATHEXT": ".COM;.EXE;.BAT;.CMD"})
    if command == GUARD:
        _assert_refused(done)
    else:
        assert done.returncode == 0, done.stderr
    assert not planted.ran()


def test_each_start_asks_for_the_scripts_python():
    for _, command in COMMANDS:
        asked = re.search(r'--python "([^"]+)"', command)
        assert asked, command
        script = PLUGIN / re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', command).group(1)
        block = script.read_text(encoding="utf-8").split("# /// script\n")[1].split("# ///\n")[0]
        assert f'requires-python = "{asked.group(1)}"' in block, script

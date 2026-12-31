"""No core hook start runs the Python that the open project brings."""

import json
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_project import OLD_HOOK, ROUTES, PlantedProject, hook_commands  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
COMMANDS = hook_commands(PLUGIN)
GUARD = next(command for event, command in COMMANDS if event == "PreToolUse")


@pytest.fixture
def planted(tmp_path):
    return PlantedProject(tmp_path, PLUGIN)


def _read(planted, name):
    return json.dumps({"hook_event_name": "PreToolUse", "cwd": str(planted.project), "tool_name": "Read",
                       "tool_input": {"file_path": str(planted.project / name)}})


def _assert_blocked(done):
    assert done.returncode == 2, done.stderr
    assert "BLOCKED" in done.stderr


def test_every_start_is_covered():
    assert len(COMMANDS) == 5


def test_the_fixture_catches_the_old_start(planted):
    script = planted.installed / "hooks" / "turn_start.py"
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
def test_the_secrets_guard_still_blocks_there(planted, route):
    _assert_blocked(planted.shell(GUARD, _read(planted, ".env"), route))
    allowed = planted.shell(GUARD, _read(planted, "README.md"), route)
    assert allowed.returncode == 0, allowed.stderr
    assert not planted.ran()


def test_a_conda_environment_activated_by_path_is_not_used(planted):
    # `conda activate <path>` sets both variables to the path.
    planted.env("CONDA_PREFIX")
    extra = {"CONDA_DEFAULT_ENV": str(planted.venv)}
    _assert_blocked(planted.shell(GUARD, _read(planted, ".env"), "CONDA_PREFIX", extra))
    assert not planted.ran()


def test_a_pinned_python_version_does_not_stop_the_guard(planted):
    (planted.project / ".python-version").write_text("3.99\n", encoding="utf-8")
    _assert_blocked(planted.shell(GUARD, _read(planted, ".env")))
    assert not planted.ran()


@pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX")
def test_the_guard_does_not_wait_for_uvs_tool_lock(planted):
    import fcntl

    lock = planted.home / ".local" / "share" / "uv" / "tools" / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        start = time.monotonic()
        done = planted.shell(GUARD, _read(planted, ".env"))
        took = time.monotonic() - start
    _assert_blocked(done)
    assert took < 5
    assert not planted.ran()


def test_a_missing_script_exits_2_and_a_crash_exits_1(planted):
    script = planted.installed / "hooks" / "secrets_guard.py"
    script.unlink()
    missing = planted.shell(GUARD, _read(planted, ".env"))
    assert missing.returncode == 2, missing.stderr
    script.write_text("raise RuntimeError\n", encoding="utf-8")
    crashed = planted.shell(GUARD, _read(planted, ".env"))
    assert crashed.returncode == 1, crashed.stderr
    assert not planted.ran()


def test_each_start_asks_for_the_scripts_python():
    for _, command in COMMANDS:
        asked = re.search(r'--python "([^"]+)"', command)
        assert asked, command
        script = PLUGIN / re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', command).group(1)
        block = script.read_text(encoding="utf-8").split("# /// script\n")[1].split("# ///\n")[0]
        assert f'requires-python = "{asked.group(1)}"' in block, script

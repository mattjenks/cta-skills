"""No fabrication hook or server start runs the Python that the open project brings."""

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_project import OLD_HOOK, ROUTES, PlantedProject, hook_commands  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
COMMANDS = hook_commands(PLUGIN)
GATE = next(command for event, command in COMMANDS if event == "PreToolUse")
SERVERS = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]


@pytest.fixture
def planted(tmp_path):
    return PlantedProject(tmp_path, PLUGIN)


def _argv(name):
    return [SERVERS[name]["command"], *SERVERS[name]["args"]]


def _paid_call(planted):
    return json.dumps({"hook_event_name": "PreToolUse", "cwd": str(planted.project), "session_id": "planted",
                       "tool_name": "mcp__plugin_fabrication_meshy__meshy_image_to_3d",
                       "tool_input": {"image_url": "https://example.com/toy.png"}})


def _stub(folder, name, marker, code):
    """A program that records that it ran, then exits with `code`."""
    stub = folder / name
    stub.write_text(f"#!/bin/sh\n: > '{marker.as_posix()}'\nexit {code}\n", encoding="utf-8", newline="\n")
    stub.chmod(0o755)


def test_every_start_is_covered():
    assert len(COMMANDS) == 3
    assert sorted(SERVERS) == ["meshy", "printer"]


def test_the_fixture_catches_the_old_start(planted):
    script = planted.installed / "hooks" / "meshy_record.py"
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
def test_the_meshy_gate_still_blocks_there(planted, route):
    done = planted.shell(GATE, _paid_call(planted), route)
    assert done.returncode == 2, done.stderr
    assert "Meshy gate" in done.stderr
    assert not planted.ran()


def test_the_meshy_gate_still_blocks_when_its_script_is_missing(planted):
    (planted.installed / "hooks" / "meshy_gate.py").unlink()
    done = planted.shell(GATE, _paid_call(planted))
    assert done.returncode == 2, done.stderr
    assert not planted.ran()


def test_the_meshy_gate_still_blocks_when_its_script_crashes(planted):
    (planted.installed / "hooks" / "meshy_gate.py").write_text("raise RuntimeError\n", encoding="utf-8")
    done = planted.shell(GATE, _paid_call(planted))
    assert done.returncode == 2, done.stderr
    assert not planted.ran()


@pytest.mark.parametrize("route", ROUTES)
def test_the_printer_server_answers_there(planted, route):
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {}}})
    done = planted.argv(_argv("printer"), request + "\n", route)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["result"]["serverInfo"]["name"] == "cta-printer"
    assert not planted.ran()


@pytest.mark.skipif(sys.platform == "win32", reason="the stubs are sh scripts, and the Keychain is macOS")
@pytest.mark.parametrize("route", ROUTES)
def test_the_meshy_launcher_stops_without_a_key_there(planted, route):
    stubs = planted.base / "stubs"
    stubs.mkdir()
    security_ran, npx_ran = planted.base / "security-ran", planted.base / "npx-ran"
    _stub(stubs, "security", security_ran, 44)
    _stub(stubs, "npx", npx_ran, 0)
    path = f"{stubs}:{planted.env(route)['PATH']}"
    done = planted.argv(_argv("meshy"), route=route, extra={"PATH": path})
    assert security_ran.exists(), done.stderr
    assert done.returncode == 1, done.stderr
    assert "not in Keychain" in done.stderr
    assert not npx_ran.exists()
    assert not planted.ran()


def test_each_start_asks_for_the_scripts_python():
    starts = [command for _, command in COMMANDS]
    starts += [" ".join(f'"{argument}"' for argument in _argv(name)) for name in SERVERS]
    for start in starts:
        asked = re.search(r'--python"? "([^"]+)"', start)
        assert asked, start
        script = PLUGIN / re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', start).group(1)
        block = script.read_text(encoding="utf-8").split("# /// script\n")[1].split("# ///\n")[0]
        assert f'requires-python = "{asked.group(1)}"' in block, script

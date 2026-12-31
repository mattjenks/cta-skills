import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ACTIVATED

from contacts_core import WRITE_TOOLS, check_write, prompt_text

PLUGIN = Path(__file__).resolve().parent.parent
HOOKS = PLUGIN / "hooks"
PREFIX = "mcp__plugin_contacts_contacts__"
PREFIXES = (PREFIX, "mcp__contacts__")
PERSON = {"name": "Dana Example", "phone": "555 010 0100", "email": "dana@example.com",
          "address": "1 Sample Street, Exampleville", "label": "Customer"}
WRITES = {
    "contact_add": PERSON,
    "contact_number": {"contact_id": "people/c1", "name": "Dana Example", "customer_number": "C-7K3QF9XM"},
    "contact_label": {"contact_id": "people/c1", "name": "Dana Example", "label": "Customer"},
}


def call(tool, arguments, *, prefix=PREFIX, mode="default"):
    return json.dumps({"session_id": "sess-1", "hook_event_name": "PreToolUse", "permission_mode": mode,
                       "tool_name": prefix + tool, "tool_input": arguments, "tool_use_id": "toolu_1"})


def run(payload, env=None):
    return subprocess.run([sys.executable, str(HOOKS / "contacts_gate.py")], input=payload.encode("utf-8"),
                          capture_output=True, env={**os.environ, **(env or {})}, timeout=60)


def decision(result):
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    return json.loads(result.stdout)["hookSpecificOutput"]


def assert_blocked(result):
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)
    assert result.stdout == b""
    assert result.stderr.startswith(b"Contacts gate: blocked")
    for value in (b"Dana", b"example.com", b"555 010", b"people/c1", b"Traceback"):
        assert value not in result.stderr


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_a_write_asks_and_shows_the_values(tool, prefix):
    out = decision(run(call(tool, WRITES[tool], prefix=prefix)))
    assert out == {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                   "permissionDecisionReason": prompt_text(check_write(tool, WRITES[tool]))}
    for value in WRITES[tool].values():
        assert value in out["permissionDecisionReason"]


@pytest.mark.parametrize("mode", ["default", "auto", "acceptEdits", "plan"])
def test_a_mode_with_prompts_still_asks(mode):
    assert decision(run(call("contact_add", PERSON, mode=mode)))["permissionDecision"] == "ask"


def test_a_name_outside_ascii_reaches_the_prompt_unchanged():
    raw = json.dumps(json.loads(call("contact_add", {"name": "Zoë Exämple"})), ensure_ascii=False)
    out = decision(run(raw, env={"PYTHONIOENCODING": "latin-1"}))
    assert "Name: Zoë Exämple" in out["permissionDecisionReason"]


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("tool", ["contact_find", "contact_get", "contact_status"])
def test_a_read_passes_silently(tool, prefix):
    result = run(call(tool, {"name": "Dana Example"}, prefix=prefix))
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")


@pytest.mark.parametrize("payload", [
    call("contact_add", {"name": "Dana\u202eExample"}),
    call("contact_add", {"name": "Dana Example", "phone": "555 010 0100\nName: Sam Sample"}),
    call("contact_add", {"name": "Dana Example", "note": "x"}),
    call("contact_add", {}),
    call("contact_add", None),
    call("contact_delete", {"contact_id": "people/c1"}),
    call("contact_Add", PERSON),
    call("delete", {"contact_id": "people/c1"}),
    call("contact_add\n", PERSON),
    '{"tool_name": "mcp__plugin_contacts_contacts__contact_add"',
    '{"tool_name": "mcp__contacts__contact_add", "tool_input": {"name": "Dana Example"',
    json.dumps(["mcp__plugin_contacts_contacts__contact_add"]),
    json.dumps({"tool_name": None, "was": "mcp__plugin_contacts_contacts__contact_add"}),
    "[" * 100_000 + '"mcp__plugin_contacts_contacts__contact_add"',
])
def test_anything_unclear_blocks(payload):
    assert_blocked(run(payload))


def hook_entry():
    hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
    assert list(hooks) == ["PreToolUse"]
    [entry] = hooks["PreToolUse"]
    [command] = entry["hooks"]
    return entry["matcher"], command


def test_the_hook_is_wired_for_every_server_tool():
    matcher, command = hook_entry()
    assert matcher == "mcp__.*contacts.*"
    for prefix in PREFIXES:
        assert re.search(matcher, prefix + "contact_add")
    assert command["type"] == "command"
    assert command["command"] == ('VIRTUAL_ENV= uv run --directory "${CLAUDE_PLUGIN_ROOT}/hooks" '
                                  '--script "${CLAUDE_PLUGIN_ROOT}/hooks/contacts_gate.py" || exit 2')
    assert command["timeout"] == 15


def test_a_hook_that_times_out_blocks_the_call():
    # Claude Code lets a timed-out PreToolUse hook's call go ahead unless this is set.
    assert hook_entry()[1]["onFailure"] == "block"


def wired(root):
    """The wired command as (variables it sets, argument list). `|| exit 2` is checked as text."""
    command = hook_entry()[1]["command"]
    assert command.endswith(" || exit 2")
    assignment, *arguments = [part.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                              for part in shlex.split(command.removesuffix(" || exit 2"))]
    assert (assignment, arguments[0]) == ("VIRTUAL_ENV=", "uv")
    return {"VIRTUAL_ENV": ""}, arguments


def run_wired(root):
    settings, arguments = wired(root)
    return subprocess.run(arguments, input=call("contact_add", PERSON).encode(), capture_output=True,
                          env={**os.environ, **settings, "CLAUDE_PLUGIN_ROOT": str(root)}, timeout=120)


@ACTIVATED
def test_a_project_folder_cannot_run_its_code_in_the_hook(planted, activated):
    settings, (_, *arguments) = wired(planted.installed)
    result = planted.run(arguments, stdin=call("contact_add", PERSON).encode(), activated=activated,
                         settings=settings)
    assert decision(result)["permissionDecision"] == "ask"
    assert not planted.marker.exists()


def test_the_wired_command_asks():
    assert decision(run_wired(PLUGIN))["permissionDecision"] == "ask"


def test_the_wired_command_blocks_when_the_script_fails(tmp_path):
    assert run_wired(tmp_path / "nothing").returncode != 0


def test_a_hook_without_its_rules_blocks(tmp_path):
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "contacts_gate.py").write_bytes((HOOKS / "contacts_gate.py").read_bytes())
    assert_blocked(run_wired(tmp_path))


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk"])
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_a_mode_without_prompts_blocks_writes(tool, mode):
    result = run(call(tool, WRITES[tool], mode=mode))
    assert_blocked(result)
    assert b"permission mode" in result.stderr


@pytest.mark.parametrize("payload", [
    call("contact_add", PERSON, prefix="mcp__icloud-contacts__"),
    call("contact_add", PERSON, prefix="mcp__plugin_other_contacts__"),
    call("search_contacts", {}, prefix="mcp__contacts__"),
    '{"tool_name": "mcp__icloud-contacts__contact_add"',
])
def test_another_contacts_server_is_left_alone(payload):
    result = run(payload)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")

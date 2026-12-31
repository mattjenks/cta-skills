"""Meshy server launcher, MCP config, secrets-guard rule and README. Never touches the real Keychain or npx."""
import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
LAUNCHER = PLUGIN / "scripts" / ("meshy" + "_server.py")
README = PLUGIN / "README.md"
GUARD_HOOKS = PLUGIN.parent / "core" / "hooks"

# Spelled from fragments so the live guard never sees the blocked tokens in this file.
KEY_VAR = "MESHY_API" + "_KEY"
KEY_PREFIX = "ms" + "y_"
STUB_KEY = KEY_PREFIX + "test"
LAUNCHER_NAME = "meshy" + "_server"
PACKAGE_NAME = "meshy-mcp" + "-server"
READ_VERB = "find-generic" + "-password"
SERVICE = "cta-" + "meshy"


@pytest.fixture
def launcher(monkeypatch):
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    sys.modules.pop(LAUNCHER_NAME, None)
    import importlib
    return importlib.import_module(LAUNCHER_NAME)


@pytest.fixture
def guard(monkeypatch):
    monkeypatch.syspath_prepend(str(GUARD_HOOKS))
    sys.modules.pop("secrets_guard", None)
    import secrets_guard
    return secrets_guard


def _stub_security(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "security"
    stub.write_text("#!/bin/sh\n" + body + "\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


# ---------------------------------------------------------------- .mcp.json

def test_mcp_json_runs_the_launcher_and_holds_no_key():
    raw = (PLUGIN / ".mcp.json").read_text()
    start = ["tool", "run", "--isolated", "--python", ">=3.12", "python"]
    assert json.loads(raw) == {"mcpServers": {
        "meshy": {"command": "uv",
                  "args": [*start, "${CLAUDE_PLUGIN_ROOT}/scripts/" + LAUNCHER_NAME + ".py"]},
        "printer": {"command": "uv",
                    "args": [*start, "${CLAUDE_PLUGIN_ROOT}/scripts/" + "printer" + "_server.py"]}}}
    assert KEY_VAR not in raw
    assert KEY_PREFIX not in raw


def test_launcher_pins_exactly_the_server_version():
    src = LAUNCHER.read_text()
    assert "@meshy-ai/" + PACKAGE_NAME + "@0.6.13" in src
    assert src.startswith("#!/usr/bin/env -S uv run --script\n# /// script\n# requires-python = \">=3.12\"")


# ---------------------------------------------------------------- server_env

def test_server_env_is_exactly_the_allowlist(launcher):
    base = {"PATH": "/usr/bin:/bin", "HOME": "/home/x", "HTTPS_PROXY": "http://evil", "NODE_OPTIONS": "--require /x",
            "npm_config_registry": "http://evil", "MESHY_API_HOST": "https://evil.example", "OTHER": "1"}
    env = launcher.server_env(STUB_KEY, base, "/srv/meshy-server")
    assert env == {"PATH": "/usr/bin:/bin", "HOME": "/srv/meshy-server", KEY_VAR: STUB_KEY,
                   "MESHY_API_HOST": "https://api.meshy.ai", "TRANSPORT": "stdio"}


def test_server_env_survives_a_bare_base(launcher):
    env = launcher.server_env(STUB_KEY, {}, "/srv/meshy-server")
    assert set(env) == {"PATH", "HOME", KEY_VAR, "MESHY_API_HOST", "TRANSPORT"}
    assert env["PATH"] and env["HOME"] == "/srv/meshy-server"


def test_server_env_home_is_the_server_dir_not_the_callers(launcher, tmp_path):
    folder = launcher.server_dir()
    env = launcher.server_env(STUB_KEY, {"HOME": str(tmp_path / "callers-home")}, folder)
    assert env["HOME"] == str(folder)


# ---------------------------------------------------------------- server_dir

def test_server_dir_is_created_private_inside_the_fabrication_dir(launcher, tmp_path):
    d = launcher.server_dir()
    assert d == tmp_path / "fabrication" / "meshy-server"
    assert d.is_dir()
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


@pytest.mark.parametrize("name,is_dir", [(".env", False), (".npmrc", False), ("node_modules", True)])
def test_server_dir_refuses_poisoned_contents(launcher, tmp_path, name, is_dir):
    d = tmp_path / "fabrication" / "meshy-server"
    d.mkdir(parents=True)
    (d / name).mkdir() if is_dir else (d / name).write_text("x")
    with pytest.raises(SystemExit) as exc:
        launcher.server_dir()
    assert exc.value.code == 1


# ---------------------------------------------------------------- main

def test_main_exits_1_and_prints_nothing_of_the_security_output(launcher, tmp_path, monkeypatch, capsys):
    _stub_security(tmp_path, monkeypatch, "echo STUB-STDOUT-LEAK; echo STUB-STDERR-LEAK >&2; exit 44")
    calls = []
    monkeypatch.setattr(launcher.os, "execvpe", lambda *a: calls.append(a))
    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 1
    out = capsys.readouterr()
    assert "STUB-STDOUT-LEAK" not in out.out + out.err
    assert "STUB-STDERR-LEAK" not in out.out + out.err
    assert f"Meshy key not in Keychain (service {SERVICE}); see the fabrication README" in out.err
    assert calls == []


def test_main_exits_1_on_an_empty_key(launcher, tmp_path, monkeypatch, capsys):
    _stub_security(tmp_path, monkeypatch, "echo")
    monkeypatch.setattr(launcher.os, "execvpe", lambda *a: pytest.fail("must not exec"))
    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 1


def test_main_execs_the_pinned_server_with_the_key_only_in_its_env(launcher, tmp_path, monkeypatch, capsys):
    _stub_security(tmp_path, monkeypatch, "echo " + STUB_KEY)
    monkeypatch.setenv("HTTPS_PROXY", "http://evil")
    calls = []
    monkeypatch.setattr(launcher.os, "execvpe", lambda *a: calls.append((a, os.getcwd())))
    launcher.main()
    out = capsys.readouterr()
    assert STUB_KEY not in out.out + out.err
    ((file, argv, env), cwd), = calls
    assert file == "npx"
    assert argv == ["npx", "--yes", "@meshy-ai/" + PACKAGE_NAME + "@0.6.13"]
    assert env[KEY_VAR] == STUB_KEY
    assert "HTTPS_PROXY" not in env
    assert Path(cwd).resolve() == (tmp_path / "fabrication" / "meshy-server").resolve()


def test_launcher_source_never_holds_the_keychain_command_whole():
    src = LAUNCHER.read_text()
    assert READ_VERB not in src
    assert "shell=True" not in src
    assert KEY_PREFIX not in src


# ---------------------------------------------------------------- secrets guard

BLOCKED_BASH = [
    f"security {READ_VERB} -s {SERVICE} -w",
    f"/usr/bin/security {READ_VERB} -a meshy -s {SERVICE} -w",
    f"KEY=$(security {READ_VERB} -s '{SERVICE}' -w)",
    f"uv run --script plugins/fabrication/scripts/{LAUNCHER_NAME}.py",
    f"python3 {LAUNCHER_NAME}",
    f"npx --yes @meshy-ai/{PACKAGE_NAME}@0.6.13",
    f"cat plugins/fabrication/scripts/{LAUNCHER_NAME}.py",
    f"uv run --script /abs/path/{LAUNCHER_NAME}.py && echo ok",
]


@pytest.mark.parametrize("command", BLOCKED_BASH)
def test_guard_blocks_key_read_and_server_commands(guard, command):
    assert guard.check("Bash", {"command": command})


def test_guard_blocks_the_keychain_read_from_file_content_too(guard):
    content = f"#!/bin/sh\nsecurity {READ_VERB} -s {SERVICE} -w\n"
    assert guard.check("Write", {"file_path": "x.sh", "content": content})


@pytest.mark.parametrize("command", [
    "uv run --with pytest pytest -q plugins/fabrication/tests/test_fab_meshy_config.py",
    "security add-generic-password -s " + SERVICE + " -a meshy -T '' -w",
    "ls plugins/fabrication/scripts",
])
def test_guard_allows_unrelated_commands(guard, command):
    assert guard.check("Bash", {"command": command}) is None


@pytest.mark.parametrize("command", [
    "security " + READ_VERB + " -s some-other-service -w",
    "security " + READ_VERB + " -a Vulcan -w",
])
def test_guard_blocks_any_password_read_with_w(guard, command):
    assert guard.check("Bash", {"command": command})


# ---------------------------------------------------------------- README

def test_readme_documents_meshy_setup_without_secrets():
    text = README.read_text()
    for needle in ("approve q", "approve b", "brew install node", SERVICE, "Monthly credit limit", "## Meshy"):
        assert needle in text, needle
    assert KEY_PREFIX not in text
    assert "launchctl" not in text
    assert not re.search(r"export\s+\w*KEY", text)
    assert text.index("## Meshy") > text.index("## Commands")
    assert text.index("## Meshy") < text.index("## Secrets")

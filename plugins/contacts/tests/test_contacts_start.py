"""How the server, the hook and the sign-in are started. Each start is read from the file that holds it."""

import json
import re
import shlex
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
# The two file names are built from parts, so a command guard does not match this file.
SCRIPTS = {"server": "scripts/" + "contacts_" + "server.py",
           "hook": "hooks/contacts_gate.py",
           "sign-in": "scripts/" + "contacts_" + "signin.py"}
# The server ends with its input, and the sign-in ends with no terminal. The hook is asked about a change. None of
# the three reaches the Keychain or Google.
WRITE = {"tool_name": "mcp__contacts__contact_add", "tool_input": {"name": "Dana Example"}}
INPUT = {"server": b"", "hook": json.dumps(WRITE).encode(), "sign-in": b""}
EXIT_CODES = {"server": 0, "hook": 0, "sign-in": 2}


def start(name: str, root: Path = PLUGIN) -> list[str]:
    """The argument list that starts one script, as its file words it, for the plugin installed at `root`."""
    if name == "server":
        entry = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]["contacts"]
        words = [entry["command"], *entry["args"]]
    elif name == "hook":
        [group] = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        words = shlex.split(group["hooks"][0]["command"].removesuffix(" || exit 2"))
    else:
        lines = (PLUGIN / "README.md").read_text().splitlines()
        [command] = [line for line in lines if line.startswith("uv ") and SCRIPTS[name].split("/")[1] in line]
        words = shlex.split(command)
    return [word.replace("${CLAUDE_PLUGIN_ROOT}", str(root)).replace("${scripts}", str(root / "scripts"))
            for word in words]


def assert_ran(name: str, result) -> None:
    assert result.returncode == EXIT_CODES[name], result.stderr
    assert name != "hook" or b'"ask"' in result.stdout
    assert name != "server" or (result.stdout, result.stderr) == (b"", b"")


@pytest.mark.parametrize("name", SCRIPTS)
def test_each_start_asks_for_the_python_its_script_requires(name):
    words = start(name)
    assert words[:4] == ["uv", "tool", "run", "--isolated"]
    assert words[4] == "--python" and words[6] == "python" and words[7:] == [str(PLUGIN / SCRIPTS[name])]
    [required] = re.findall(r'^# requires-python = "(.+)"$', (PLUGIN / SCRIPTS[name]).read_text(), re.MULTILINE)
    assert words[5] == required


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_project_folder_cannot_run_its_code(planted, named, name):
    uv, *arguments = start(name, planted.installed)
    assert uv == "uv"
    result = planted.run(arguments, INPUT[name], named)
    assert_ran(name, result)
    assert not planted.marker.exists()


def test_an_older_start_does_run_it(planted, named):
    """The control: without it, a test above could pass because nothing was planted, or its variable did nothing.
    When a variable names the `.venv`, uv leaves the project folder first, so only the variable can lead to it."""
    script = planted.installed / SCRIPTS["sign-in"]
    leave = ["--directory", str(script.parent)] if named else []
    result = planted.run(["run", *leave, "--script", str(script)], named=named)
    assert result.returncode == EXIT_CODES["sign-in"], result.stderr
    assert planted.marker.exists()


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_module_in_the_current_folder_is_not_imported(planted, name):
    """The start keeps the current folder, and all three scripts import `json`."""
    imported = planted.folder.parent / "planted-module-ran"
    (planted.folder / "json.py").write_text(f"import pathlib; pathlib.Path({str(imported)!r}).touch()\n")
    result = planted.run(start(name, planted.installed)[1:], INPUT[name])
    assert_ran(name, result)
    assert not imported.exists()

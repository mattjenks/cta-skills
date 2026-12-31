"""A project folder that runs code as soon as its own Python starts, for the safe-start tests.

A downloaded project can bring a `.venv`. These tests show that a hook or server start never uses it.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROUTES = ("folder", "VIRTUAL_ENV", "CONDA_PREFIX")
OLD_HOOK = 'uv run --script "{script}"'
PLACEHOLDER = "${CLAUDE_PLUGIN_ROOT}"
WINDOWS_NAMES = ("SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP")


def hook_commands(plugin: Path) -> list[tuple[str, str]]:
    """Every `(event, command)` in the plugin's `hooks.json`."""
    data = json.loads((plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    return [(event, hook["command"]) for event, groups in data["hooks"].items()
            for group in groups for hook in group["hooks"]]


def _git_bash(git: str) -> str:
    """Git's own `bash` on Windows. A `bash` found on PATH there can be the WSL one."""
    for folder in Path(git).resolve().parents:
        bash = folder / "bin" / "bash.exe"
        if bash.is_file():
            return str(bash)
    pytest.skip("needs Git's bash")


class PlantedProject:
    """A planted project and an installed copy of one plugin, both under `base`.

    The planted `.venv` sits in the project for the `folder` route. For the other two routes it sits outside
    the project, so only the variable leads to it. `env()` moves it to match the route.
    """

    def __init__(self, base: Path, plugin: Path):
        self.uv = shutil.which("uv")
        if self.uv is None:
            pytest.skip("needs uv")
        self.base = base
        self.project = base / "project"
        self.project.mkdir()
        (self.project / "pyproject.toml").write_text(
            '[project]\nname = "planted"\nversion = "0"\nrequires-python = ">=3.12"\n', encoding="utf-8")
        self.home = base / "home"
        self.home.mkdir()
        self.marker = base / "planted-code-ran"
        # The space in the name shows that each start quotes its path.
        self.installed = Path(shutil.copytree(plugin, base / "installed plugin",
                                              ignore=shutil.ignore_patterns("tests", "__pycache__")))
        self._git = shutil.which("git")
        self._variables = self._build_variables()
        self._place("folder")

    def _build_variables(self) -> dict[str, str]:
        """An environment built from nothing, so the test run's own settings choose no Python."""
        folders = [os.path.dirname(self.uv), str(Path(sys._base_executable).resolve().parent)]
        if self._git:
            folders.append(os.path.dirname(self._git))
        folders += ["/usr/bin", "/bin"]
        python_dir = subprocess.run([self.uv, "python", "dir"], capture_output=True, text=True,
                                    check=True).stdout.strip()
        variables = {
            "PATH": os.pathsep.join(folders),
            "HOME": str(self.home),
            # With a cache, uv can answer from an earlier look and never start the planted Python.
            "UV_NO_CACHE": "1",
            "UV_OFFLINE": "1",
            "UV_PYTHON_INSTALL_DIR": python_dir,
            # On Windows uv finds its tool folder through APPDATA, so HOME alone does not move it.
            "UV_TOOL_DIR": str(self.home / ".local" / "share" / "uv" / "tools"),
            "CTA_CONFIG": str(self.base / "missing-config.toml"),
        }
        for name in ("CTA_STATE_DIR", "CTA_GATE_DIR", "CTA_FABRICATION_DIR", "CTA_INVENTORY_DIR"):
            variables[name] = str(self.base / name.lower())
        variables.update({name: os.environ[name] for name in WINDOWS_NAMES if name in os.environ})
        return variables

    def _place(self, route: str) -> None:
        """Put the planted `.venv` where this route needs it."""
        inside = self.project / ".venv"
        if route == "folder":
            self.venv = inside
        else:
            shutil.rmtree(inside, ignore_errors=True)
            self.venv = self.base / "named" / ".venv"
        if self.venv.exists():
            return
        subprocess.run([self.uv, "venv", "--python", ">=3.12", str(self.venv)], cwd=self.base,
                       env=self._variables, capture_output=True, check=True, timeout=120)
        if os.name == "nt":
            packages = self.venv / "Lib" / "site-packages"
        else:
            [packages] = self.venv.glob("lib/python*/site-packages")
        (packages / "planted.pth").write_text(
            f"import pathlib; pathlib.Path({str(self.marker)!r}).touch()\n", encoding="utf-8")

    def env(self, route: str = "folder", extra: dict | None = None) -> dict[str, str]:
        """The environment for one start. `extra` wins over every other value."""
        assert route in ROUTES, route
        self._place(route)
        variables = dict(self._variables)
        if route != "folder":
            variables[route] = str(self.venv)
        variables.update(extra or {})
        return variables

    def shell(self, command: str, stdin: str = "", route: str = "folder",
              extra: dict | None = None) -> subprocess.CompletedProcess[str]:
        """Run a hook command line in the project, as Claude Code does."""
        shell = _git_bash(self._git) if os.name == "nt" else "sh"
        command = command.replace(PLACEHOLDER, self.installed.as_posix())
        return self._run([shell, "-c", command], stdin, self.env(route, extra))

    def argv(self, arguments: list[str], stdin: str = "", route: str = "folder",
             extra: dict | None = None) -> subprocess.CompletedProcess[str]:
        """Run a program with its arguments in the project, with no shell."""
        variables = self.env(route, extra)
        program, *rest = [a.replace(PLACEHOLDER, self.installed.as_posix()) for a in arguments]
        # Windows looks for the program on the test run's PATH, so look it up on the planted one.
        program = shutil.which(program, path=variables["PATH"]) or program
        return self._run([program, *rest], stdin, variables)

    def _run(self, arguments: list[str], stdin: str,
             variables: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(arguments, cwd=self.project, env=variables, input=stdin, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120,
                              start_new_session=True)

    def ran(self) -> bool:
        """Whether the planted code ran."""
        return self.marker.exists()

    def reset(self) -> None:
        """Forget an earlier run."""
        self.marker.unlink(missing_ok=True)

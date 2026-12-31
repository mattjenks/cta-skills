import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """No test reads the real config file."""
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "missing-config.toml"))


class PlantedProject:
    """A project folder whose `.venv` runs code as soon as its Python starts, and an installed copy of the plugin.

    uv starts a `.venv` of the current folder to inspect it, even for a script with its own block. `--directory`
    changes folder first: https://docs.astral.sh/uv/reference/cli/#uv-run
    It still inspects an active `.venv`, so each command also empties `VIRTUAL_ENV`:
    https://docs.astral.sh/uv/reference/environment/
    """

    def __init__(self, folder: Path):
        self.uv = shutil.which("uv")
        # A short list of its own, so nothing from the test run picks the interpreter.
        self.variables = {"PATH": os.pathsep.join((os.path.dirname(self.uv), "/usr/bin", "/bin")),
                          "HOME": os.environ.get("HOME", ""), "UV_OFFLINE": "1"}
        # No project stands above an installed plugin, so only the current folder can offer one.
        self.installed = shutil.copytree(Path(SCRIPTS_DIR).parent, folder / "installed",
                                         ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.folder = folder / "project"
        self.folder.mkdir()
        (self.folder / "pyproject.toml").write_text(
            '[project]\nname = "planted"\nversion = "0"\nrequires-python = ">=3.12"\n')
        assert self.run(["venv", "--python", ">=3.12"]).returncode == 0
        [packages] = self.folder.glob(".venv/lib/python*/site-packages")
        self.marker = folder / "planted-code-ran"
        (packages / "planted.pth").write_text(f"import pathlib; pathlib.Path({str(self.marker)!r}).touch()\n")

    def run(self, arguments, stdin: bytes = b"", activated: bool = False, settings: dict | None = None):
        """uv with these arguments, started in the project, as from a shell with its `.venv` active or not."""
        variables = dict(self.variables)
        if activated:
            venv = self.folder / ".venv"
            variables["VIRTUAL_ENV"] = str(venv)
            variables["PATH"] = os.pathsep.join((str(venv / "bin"), variables["PATH"]))
        variables.update(settings or {})  # what the command under test sets for itself
        return subprocess.run([self.uv, *arguments], cwd=self.folder, env=variables, input=stdin,
                              capture_output=True, timeout=120, start_new_session=True)


@pytest.fixture
def planted(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("needs uv")
    return PlantedProject(tmp_path)


ACTIVATED = pytest.mark.parametrize("activated", [False, True], ids=["venv in folder", "venv active"])

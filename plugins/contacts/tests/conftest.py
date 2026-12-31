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

    The tests show that code in a `.venv` of the current folder, or in the one that `VIRTUAL_ENV` names, does not
    run. uv starts such a Python to inspect it, even for a script with its own block. `--directory` changes folder
    first (https://docs.astral.sh/uv/reference/cli/#uv-run), and an empty `VIRTUAL_ENV` names no environment
    (https://docs.astral.sh/uv/reference/environment/). An activated environment whose programs come first on PATH
    is outside this: its owner already ran the project's code.
    """

    def __init__(self, folder: Path):
        self.uv = shutil.which("uv")
        # A short list of its own, so nothing from the test run picks the interpreter. The last entry is the real
        # Python that runs the tests, for a machine where uv has none of its own.
        path = (os.path.dirname(self.uv), "/usr/bin", "/bin", str(Path(sys.executable).resolve().parent))
        # With a cache, uv can answer from an earlier look and never start the planted Python.
        self.variables = {"PATH": os.pathsep.join(path), "HOME": os.environ.get("HOME", ""), "UV_OFFLINE": "1",
                          "UV_NO_CACHE": "1"}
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

    def run(self, arguments, stdin: bytes = b"", named: bool = False, settings: dict | None = None):
        """uv with these arguments, started in the project. `named` sets `VIRTUAL_ENV` to its `.venv`."""
        variables = dict(self.variables)
        if named:
            variables["VIRTUAL_ENV"] = str(self.folder / ".venv")
        variables.update(settings or {})  # what the command under test sets for itself
        return subprocess.run([self.uv, *arguments], cwd=self.folder, env=variables, input=stdin,
                              capture_output=True, timeout=120, start_new_session=True)


@pytest.fixture
def planted(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("needs uv")
    return PlantedProject(tmp_path)


@pytest.fixture(params=[False, True], ids=["venv in folder", "VIRTUAL_ENV names it"])
def named(request):
    """Whether `VIRTUAL_ENV` names the planted `.venv`. A fixture, because every plugin has a module named conftest."""
    return request.param

"""CI runs plain `pytest`, which reads only the folders in `testpaths`. A folder left out is never tested."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_every_test_folder_is_in_testpaths():
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text())
    listed = settings["tool"]["pytest"]["ini_options"]["testpaths"]
    folders = {folder.relative_to(ROOT).as_posix() for folder in ROOT.glob("plugins/*/tests")}
    assert sorted({"tests", "telemetry/tests", *folders} - set(listed)) == []

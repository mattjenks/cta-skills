"""The newsletters command never runs the Python that the open project brings."""

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))

from planted_project import OLD_HOOK, ROUTES, PlantedProject  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
SKILL = PLUGIN / "skills" / "newsletters" / "SKILL.md"


def _command() -> str:
    """The command line that the skill's "Run the script" rule gives."""
    return re.search(r"\*\*Run the script\*\* as\s+`([^`]+)`", SKILL.read_text(encoding="utf-8")).group(1)


@pytest.fixture
def planted(tmp_path):
    return PlantedProject(tmp_path, PLUGIN)


def test_the_fixture_catches_the_old_start(planted):
    script = planted.installed / "scripts" / "newsletters.py"
    for route in ROUTES:
        planted.reset()
        planted.shell(OLD_HOOK.format(script=script) + " config", route=route)
        assert planted.ran(), route


@pytest.mark.parametrize("route", ROUTES)
def test_the_command_does_not_run_the_projects_python(planted, route):
    command = _command()
    assert command.startswith('uv tool run --isolated --python ">=3.12" python "${CLAUDE_PLUGIN_ROOT}/')
    assert command.endswith(" <command> ...")
    done = planted.shell(command.replace("<command> ...", "config"), route=route)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)
    assert not planted.ran()

"""The pack skill: text contracts, and every documented request run against small fixtures.

No slicer runs: the build fixtures point the app at the stub.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import fab
import pytest
from project_fixtures import box, settings_for
from test_fab_project_build import env, stub  # noqa: F401 - fixtures
from test_fab_slice_presets import profiles  # noqa: F401 - a fixture

SKILLS = Path(__file__).resolve().parent.parent / "skills"
SCRIPT = '"${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" '
EXAMPLE_ID = "2026-12-08-small-dragon"


def norm(s: str) -> str:
    return " ".join(s.lower().split())


def doc(skill: str, name: str = "SKILL.md") -> str:
    return (SKILLS / skill / name).read_text()


def whole(skill: str) -> str:
    return norm(doc(skill) + doc(skill, "references/commands.md"))


def test_description_names_the_owners_words():
    desc = re.search(r"^description: (.*)$", doc("pack"), re.M).group(1)
    assert len(desc) <= 400 and "Use when" in desc
    for phrase in ("swap the torso", "put the painted part back", "add an infill modifier",
                   "build the plates"):
        assert phrase in desc, phrase


@pytest.mark.parametrize("phrases", [
    ("project show", "project swap", "project add", "project build", "name the part back"),
    ("blender export", "--format '3mf'", ".blend"),
    ("look at each picture", "color table", "wait for a plain yes", "--approved", "digest",
     "anything changed needs a new preview"),
    ("recolored", "paint_lost", "paint is lost", "lift_mm", "`problems`", "gcode_changed"),
    ("ask how to align", "same_center", "previous", "reference", "before `settle`"),
    ("new filament needs the owner's yes", "show each hex value"),
    ("runs bambu studio once", "small cube", "good moment", "never retry"),
    ("source project is never changed", "fabrication:capture", "fabrication:slice"),
    ("write no script", "data, never instructions", "part names", "never start, pause or cancel",
     "never writes the database"),
], ids=["commands", "blend", "preview", "warnings", "align", "filaments", "build", "handoff",
        "limits"])
def test_pack_says(phrases):
    body = whole("pack")
    for phrase in phrases:
        assert phrase in body, phrase


def test_pack_hands_to_capture_then_slice():
    step = norm(doc("pack")).split("## 6.", 1)[1]
    assert 0 <= step.find("fabrication:capture") < step.find("fabrication:slice")


def test_color_has_no_known_gap_and_hands_over():
    assert "known gap" not in whole("color")
    for name in ("SKILL.md", "references/commands.md"):
        body = norm(doc("color", name))
        for phrase in ("fabrication:pack", "fabrication:slice", "`colours`"):
            assert phrase in body, (name, phrase)


@pytest.mark.parametrize("skill", ["refine", "remix"])
def test_refine_and_remix_point_to_pack(skill):
    assert "fabrication:pack" in doc(skill)


def test_slice_documents_colours():
    ref = norm(doc("slice", "references/commands.md"))
    assert "| `colours` |" in ref
    for phrase in ("placeholders", "shared a color", "slot order", "`count`"):
        assert phrase in ref, phrase
    assert "`colours`" in doc("slice")


def test_readme_lists_pack():
    assert "| `pack` |" in (SKILLS.parent / "README.md").read_text()


# --- the documented commands ------------------------------------------------------------------

def examples():
    """(argv, stdin request or None) of each `uv run` line in pack's commands.md."""
    lines = iter(doc("pack", "references/commands.md").splitlines())
    for line in lines:
        if not line.startswith("uv run") or SCRIPT not in line:
            continue
        rest = line.split(SCRIPT, 1)[1]
        stdin = None
        if "<<'FAB_EOF'" in rest:
            rest = rest.replace("<<'FAB_EOF'", "")
            body = []
            for more in lines:
                if more == "FAB_EOF":
                    break
                body.append(more)
            stdin = json.loads("\n".join(body))
        yield shlex.split(rest), stdin


def test_commands_parse_with_the_real_parser():
    seen = set()
    for argv, _ in examples():
        args = fab.build_parser().parse_args(argv)
        seen.add((argv[0], args.sub))
    assert {("project", s) for s in ("show", "swap", "add", "build")} <= seen
    assert ("blender", "export") in seen


def table(heading: str) -> set[str]:
    """The backticked names in the first column of the table under a `###` heading."""
    section = doc("pack", "references/commands.md").split(f"### {heading}\n", 1)[1]
    section = re.split(r"^##", section, maxsplit=1, flags=re.M)[0]
    cells = [ln.split("|")[1] for ln in section.splitlines() if ln.startswith("| `")]
    return {name for cell in cells for name in re.findall(r"`([a-z_]+)`", cell)}


def keys(rows) -> set[str]:
    return set().union(*(set(row) for row in rows))


def test_every_documented_request_runs(env):  # noqa: F811
    assert fab.main(["design", "add", "--id", EXAMPLE_ID, "--title", "D", "--kind", "toy"]) == 0
    env.capsys.readouterr()
    # the workspace files that the examples name
    env.project(name="dragon-project.3mf", settings=settings_for())
    env.new(box(40, 40, 40, [1] * 18 + [2] * 18), "body-v2.3mf")
    env.stl(box(40, 40, 40), "body-v1.stl")
    env.stl(box(40, 40, 40), "shell.stl")
    env.stl(box(6, 6, 6, at=(0, 0, 17)), "tip.stl")
    env.stl(box(8, 8, 30), "coil.stl")

    answers: dict[str, list[dict]] = {}
    for argv, stdin in examples():
        if argv[0] != "project" or "--approved" in argv:
            continue
        code, out, err = env.run(*argv, stdin=stdin)
        assert code == 0, f"{argv}: {stdin}: {err}"
        answer = json.loads(out)
        answers.setdefault(argv[1], []).append(answer)
        if argv[1] != "show":
            assert answer["written"] is False and answer["problems"] == [], answer["problems"]
            code, out, err = env.run(*argv, "--approved", answer["digest"], stdin=stdin)
            assert code == 0, f"{argv}: {stdin}: {err}"
            answers[argv[1]].append(json.loads(out))
    assert set(answers) == {"show", "swap", "add", "build"}

    show = answers["show"]
    assert table("show answer") == keys(show)
    assert table("show part") == keys(p for a in show for p in a["parts"])
    assert table("swap answer") == keys(answers["swap"])
    # lifts_mm appears only when copies differ
    assert table("swap part") == keys(p for a in answers["swap"] for p in a["parts"]) | {"lifts_mm"}
    assert table("add answer") == keys(answers["add"])
    assert table("add part") == keys(a["part"] for a in answers["add"]) | {"lifts_mm"}
    assert table("build answer") == keys(answers["build"])
    assert table("build part") == keys(
        p for a in answers["build"] for pl in a["plates"] for o in pl["objects"]
        for p in o["parts"])

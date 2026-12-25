"""The cut check: blender_check_rules.py holds the checks and runs in headless Blender.

The checks run in three processes at once, so the file stays under a minute.
"""
import json
import subprocess
from pathlib import Path

import pytest

import fab_blender
from test_fab_blender_ops import no_blender

GROUPS = (
    ("good_fixed", "good_gap", "good_thinned", "good_figure", "good_far_from_the_origin",
     "good_without_faces"),
    ("ledge", "front_flare", "side_flare", "two_flares", "coarse_faces", "dense_ledge", "wide_gap",
     "past_corner", "lost_hip", "folded_model", "lost_surface", "spots"),
    ("outline_rules", "huge_triangles", "crumb", "overlapping", "swing_clear", "swing_hits",
     "swing_middle", "swing_end", "fold_limits", "step_floor", "pinched_pieces",
     "pinched_shell_is_one_body",
     "pinched_edge_inside_the_gap", "many_small_triangles"),
)
CHECKS = tuple(name for group in GROUPS for name in group)


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    if no_blender():
        pytest.skip("Blender is not installed")
    folder = tmp_path_factory.mktemp("check-rules")
    script = str(Path(__file__).parent / "blender_check_rules.py")
    running = []
    for number, group in enumerate(GROUPS):
        out, log = folder / f"{number}.json", folder / f"{number}.log"
        with log.open("w") as sink:
            running.append((subprocess.Popen(
                [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
                 "--python-exit-code", "1", "--python", script, "--", str(out), *group],
                stdout=sink, stderr=subprocess.STDOUT), out, log))
    results = {}
    try:
        for proc, out, log in running:
            assert proc.wait(timeout=300) == 0, log.read_text()[-3000:]
            results.update(json.loads(out.read_text()))
    finally:
        for proc, _, _ in running:
            proc.kill()
    return results


@pytest.mark.parametrize("name", CHECKS)
def test_check_rule(rules, name):
    assert set(rules) == set(CHECKS)
    assert rules[name] == "ok", rules[name]

"""The check of a detail fix: blender_detail_check_rules.py holds the checks and runs in
headless Blender.
"""
import json
import subprocess
from pathlib import Path

import fab_blender
import pytest
from test_fab_blender_ops import no_blender

CHECKS = ("good", "moved_vertex_fails", "small_move_passes", "bump_on_large_face_fails",
          "change_between_samples_fails",
          "deleted_face_fails", "empty_result_fails", "lost_coordinate_fails",
          "drilled_ridge_fails",
          "loop_trimmed",
          "lost_cavity_fails", "resized_cavity_fails",
          "cut_neck_fails",
          "speck_may_disappear", "speck_outside_regions_stays", "larger_bit_stays",
          "new_speck_fails", "small_void_may_not_disappear", "swapped_specks_fail",
          "two_fingers",
          "weak_after_flatten", "weak_after_thicken",
          "thickened_but_still_thin_is_listed", "new_spot_was_nothing",
          "stray_point_is_no_surface")


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    if no_blender():
        pytest.skip("Blender is not installed")
    folder = tmp_path_factory.mktemp("detail-check-rules")
    script = str(Path(__file__).parent / "blender_detail_check_rules.py")
    out = folder / "out.json"
    run = subprocess.run(
        [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
         "--python-exit-code", "1", "--python", script, "--", str(out)],
        capture_output=True, text=True, timeout=600, check=False)
    assert run.returncode == 0, (run.stdout + run.stderr)[-3000:]
    return json.loads(out.read_text())


@pytest.mark.parametrize("name", CHECKS)
def test_detail_check_rule(rules, name):
    assert set(rules) == set(CHECKS)
    assert rules[name] == "ok", rules[name]

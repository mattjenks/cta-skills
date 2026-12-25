"""The cut: blender_cut_rules.py holds the checks and runs once, in headless Blender."""
import json
import subprocess
from pathlib import Path

import pytest

import fab_blender
from test_fab_blender_ops import no_blender

CHECKS = ("aims_at_the_pick", "one_face", "two_faces", "three_faces", "random_cuts",
          "random_cuts_far_from_the_origin", "hollow", "gap", "keeps_attributes",
          "cuts_a_piece_again", "folded", "nudged", "overlapping_shells",
          "crossing_shells_are_not_nested", "a_face_that_does_not_touch_the_part",
          "a_lump_in_a_cavity_goes_with_the_part", "winding", "refusals",
          "hole_pair", "hole_left_out", "hole_default_place", "hole_refused", "paint_strip",
          "paint_kept", "paint_two_thin_strips", "cap_color",
          "paint_strip_on_coarse_triangles", "paint_patch_reaching_past_the_band",
          "paint_largest_patch_stays", "pinched_part", "pinched_body",
          "pinched_edge_across_the_cut", "pinched_edge_in_the_cut",
          "pinched_cavity_goes_with_the_part", "three_faces_on_an_edge", "two_holes_in_one_face",
          "holes_on_two_faces", "hole_in_a_ring", "hole_beside_crossing_folds",
          "hole_far_from_the_origin", "hole_over_a_void_at_the_mouth", "hole_around_a_bubble",
          "hole_across_a_thin_hollow", "hole_clear_of_a_void")


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    if no_blender():
        pytest.skip("Blender is not installed")
    out = tmp_path_factory.mktemp("cut-rules") / "rules.json"
    proc = subprocess.run(
        [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
         "--python-exit-code", "1", "--python",
         str(Path(__file__).parent / "blender_cut_rules.py"), "--", str(out)],
        capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-3000:]
    return json.loads(out.read_text())


@pytest.mark.parametrize("name", CHECKS)
def test_cut_rule(rules, name):
    assert set(rules) == set(CHECKS)
    assert rules[name] == "ok", rules[name]

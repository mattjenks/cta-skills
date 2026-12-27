"""Finding weak details: blender_detail_rules.py holds the checks and runs in headless Blender.

The checks run in a few processes at once, so the file stays under a minute.
"""
import json
import subprocess
from pathlib import Path

import pytest

import fab_blender
from test_fab_blender_ops import no_blender

GROUPS = (
    ("toy_kinds", "measures", "coarse", "same_twice", "bead", "small_bead", "bead_beside_tuft",
     "speck_is_no_neck", "specks_make_no_neck", "slender_under_tip", "large", "open_mesh",
     "measuring_mesh", "row_shape",
     "boolean_that_did_not_run_raises"),
    ("corners", "plain", "too_thin", "thin_body", "shortcut_as_full", "coarser_grid",
     "added_faces", "hanging_needs_air", "hanging_needs_area", "hanging_needs_width"),
    ("fur_by_neck", "long_fur", "span_limit", "thin_ledge", "ledge", "hollow_box", "cup", "many",
     "walls_stay_apart", "order_by_stands",
     "nearest_join_first", "thin_places_stay_two"),
    ("join_as_plain", "join_many_fast", "gap_stops_when_near"),
    ("not_allowed", "flatten_tufts", "flatten_spares_finger", "flatten_on_thin_model", "flatten_spares_ridge", "flatten_on_fin", "face_keeps_more_on_fin", "no_fix_is_ignored", "face_keeps_more", "keep_ball", "remove_finger", "solid_tip", "thicken_finger", "taper", "hollow_trim", "hollow_thicken", "fill_ledge", "hollow_fill", "touching", "regions_hold_every_change", "regions_reach_past_the_tool", "specks_are_deleted", "larger_loose_pieces_stay", "a_speck_that_was_there_stays", "keep_ball_stops_additions", "keep_ball_stops_fill", "additions_leave_no_pinholes", "pinched_sliver_is_deleted", "cut_speck_has_a_region", "deleted_slivers_have_a_region", "speck_in_keep_ball_is_deleted", "deleted_bits_go_to_their_spot", "fill_grid_is_bounded", "tool_volume_is_bounded", "remove_tufts", "remove_hanging", "bead_is_not_cut", "open_result_is_refused", "region_grids_are_bounded", "wider_grid_is_bounded"),
    ("fill_is_smooth", "flatten_spares_joint_face", "flat_sided_bar_thickens",
     "flatten_takes_thin_fin", "flatten_takes_spike_end", "flatten_spares_small_joint_face"),
)
CHECKS = tuple(name for group in GROUPS for name in group)


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    if no_blender():
        pytest.skip("Blender is not installed")
    folder = tmp_path_factory.mktemp("detail-rules")
    script = str(Path(__file__).parent / "blender_detail_rules.py")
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
def test_detail_rule(rules, name):
    assert set(rules) == set(CHECKS)
    assert rules[name] == "ok", rules[name]

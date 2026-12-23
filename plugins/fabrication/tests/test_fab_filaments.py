import copy
import xml.etree.ElementTree as ET

import pytest

from fab_db import FabError
from fab_filaments import add_filaments, distinct, grow_plate_maps, propose
from test_fab_slice_presets import profiles, write_json  # noqa: F401 - `profiles` is a fixture

PLA = "Bambu PLA Basic @BBL P2S"
PETG = "Generic PETG @BBL P2S"
NEW_PETG = {"preset": PETG, "colour": "#00FF00"}


def settings(n=2, **over):
    base = {
        "printer_settings_id": "Bambu Lab P2S 0.4 nozzle", "printer_model": "Bambu Lab P2S",
        "filament_settings_id": [PLA] * n, "filament_colour": ["#000000"] * n,
        "filament_type": ["PLA"] * n,
    }
    base.update(over)
    return base


def add(project, *new):
    return add_filaments(project, list(new) or [NEW_PETG])


# --- colors --------------------------------------------------------------------------------

def test_distinct_moves_the_later_duplicate():
    assert distinct(["#000000", "#FFFFFF", "#000000"]) == (
        ["#000000", "#FFFFFF", "#010101"], [{"filament": 3, "from": "#000000", "to": "#010101"}])


def test_distinct_ignores_case_and_alpha():
    colours, moved = distinct(["#ff0000", "#FF0000FF"])
    assert colours[0] == "#ff0000" and [m["filament"] for m in moved] == [2]
    assert colours[1][:7] == "#FE0101"


def test_distinct_white_goes_down():
    assert distinct(["#FFFFFF", "#FFFFFF"])[0] == ["#FFFFFF", "#FEFEFE"]


def test_distinct_three_blacks_are_three_values():
    assert distinct(["#000000"] * 3)[0] == ["#000000", "#010101", "#020202"]


def test_distinct_never_takes_a_later_filaments_colour():
    colours, moved = distinct(["#000000", "#000000", "#010101"])
    assert colours == ["#000000", "#020202", "#010101"] and [m["filament"] for m in moved] == [2]


def test_propose_takes_the_nearest_and_never_one_filament_twice():
    wanted = {1: "#FF0000", 2: "#F00000", 3: "#0000F0"}
    assert propose(wanted, ["#0000FF", "#F50000"]) == {1: None, 2: 2, 3: 1}


def test_propose_far_color_is_none():
    assert propose({1: "#00FF00", 2: "not a color"}, ["#000000"]) == {1: None, 2: None}


# --- add_filaments -------------------------------------------------------------------------

def test_add_grows_one_value_keys(profiles):
    project = settings()
    before = copy.deepcopy(project)
    out, _ = add(project)
    assert out["filament_type"] == ["PLA", "PLA", "PETG"]
    assert out["filament_settings_id"] == [PLA, PLA, PETG]
    assert project == before


def test_add_repeats_a_preset_value_per_variant(profiles):
    out, _ = add(settings(nozzle_temperature=["200"] * 6))
    assert out["nozzle_temperature"] == ["200"] * 6 + ["220"] * 3


def test_add_keeps_preset_blocks_of_m(profiles):
    write_json(profiles / "filament" / "three.json", {
        "name": "Three @BBL P2S", "inherits": "fdm_filament_common",
        "nozzle_temperature": ["1", "2", "3"]})
    out, _ = add(settings(nozzle_temperature=["200"] * 6),
                 {"preset": "Three @BBL P2S", "colour": "#00FF00"})
    assert out["nozzle_temperature"][6:] == ["1", "2", "3"]


def test_add_picks_the_preset_values_of_the_projects_variants(profiles):
    write_json(profiles / "filament" / "var.json", {
        "name": "Var @BBL P2S", "inherits": "fdm_filament_common",
        "filament_extruder_variant": ["Standard", "High Flow", "E3D"],
        "nozzle_temperature": ["1", "2", "3"],
        "filament_dev_drying_time": ["7", "8", "9"]})
    out, _ = add(settings(nozzle_temperature=["200"] * 2, filament_dev_drying_time=["5"] * 2,
                          filament_extruder_variant=["High Flow"] * 2),
                 {"preset": "Var @BBL P2S", "colour": "#00FF00"})
    assert out["nozzle_temperature"][2:] == ["2"]
    assert out["filament_extruder_variant"][2:] == ["High Flow"]
    assert out["filament_dev_drying_time"][2:] == ["7"]  # not a per-variant key


def test_add_grows_from_one_filament(profiles):
    out, _ = add(settings(1, nozzle_temperature=["200"] * 3, filament_self_index=["1"] * 3))
    assert out["nozzle_temperature"] == ["200"] * 3 + ["220"] * 3
    assert out["filament_self_index"] == ["1"] * 3 + ["2"] * 3


@pytest.mark.parametrize("nozzles", [1, 2])
def test_add_self_index_matrix_vector_and_markers(profiles, nozzles):
    old = [["0", str(10 + i), str(20 + i), "0"] for i in range(nozzles)]
    out, _ = add(settings(
        filament_self_index=["1", "1", "1", "2", "2", "2"],
        flush_volumes_matrix=[v for table in old for v in table],
        flush_volumes_vector=["100"] * 4,
        different_settings_to_system=["p", "a", "b", "m"]))
    assert out["filament_self_index"][-3:] == ["3", "3", "3"]
    assert len(out["flush_volumes_matrix"]) == 9 * nozzles
    for i, table in enumerate(old):
        assert out["flush_volumes_matrix"][9 * i:9 * i + 9] == [
            "0", table[1], "280", table[2], "0", "280", "280", "280", "0"]
    assert out["flush_volumes_vector"] == ["100"] * 4 + ["140", "140"]
    assert out["different_settings_to_system"] == ["p", "a", "b", "", "m"]


def test_add_leaves_a_long_enough_vector_alone(profiles):
    # the slicer writes 8 values for 3 filaments and still 8 for 5
    out, _ = add(settings(3, flush_volumes_vector=["140"] * 8))
    assert out["flush_volumes_vector"] == ["140"] * 8


def test_add_inherits_group_gains_one_entry(profiles):
    out, _ = add(settings(inherits_group=["p", "a", "b", "m"]))
    assert out["inherits_group"] == ["p", "a", "b", "", "m"]
    assert add(settings(inherits_group=None))[0]["inherits_group"] is None
    assert "inherits_group" not in add(settings())[0]


@pytest.mark.parametrize("over", [
    {"filament_settings_id": [PLA, PLA]},
    {"filament_colour": [], "filament_settings_id": [], "filament_type": []},
    {"filament_settings_id": None},
])
def test_add_refuses_zero_filaments_or_lists_that_disagree(profiles, over):
    with pytest.raises(FabError):
        add(settings(3, **over))


def test_add_dev_value_count_gains_one_number(profiles):
    out, _ = add(settings(filament_dev_value_count=["k:4,4"]))
    assert out["filament_dev_value_count"] == ["k:4,4,4"]
    out, _ = add(settings(6, filament_dev_value_count=["k:4,4"]))
    assert out["filament_dev_value_count"] == ["k:4,4,4"]


def test_add_takes_m_from_the_length_not_the_count_text(profiles):
    write_json(profiles / "filament" / "dry.json", {
        "name": "Dry @BBL P2S", "inherits": "fdm_filament_common",
        "filament_dev_drying_time": ["1"]})
    dry = {"preset": "Dry @BBL P2S", "colour": "#00FF00"}
    out, _ = add(settings(6, filament_dev_drying_time=["9"] * 24,
                          filament_dev_value_count=["filament_dev_drying_time:4,4"]), dry)
    assert out["filament_dev_drying_time"] == ["9"] * 24 + ["1"] * 4
    with pytest.raises(FabError, match="does not fit"):
        add(settings(3, filament_dev_drying_time=["9"] * 4,
                     filament_dev_value_count=["filament_dev_drying_time:2,2"]), dry)


def test_add_colour_lists_and_ids(profiles):
    write_json(profiles / "filament" / "ided.json", {
        "name": "Ided @BBL P2S", "inherits": "fdm_filament_common", "filament_id": "GFX01"})
    out, _ = add(settings(filament_multi_colour=["#000000"] * 2, filament_ids=["A", "B"],
                          filament_colour_type=["0", "0"]),
                 {"preset": "Ided @BBL P2S", "colour": "#00ff00"})
    assert out["filament_colour"][-1] == "#00FF00" == out["filament_multi_colour"][-1]
    assert out["filament_ids"] == ["A", "B", "GFX01"]
    assert out["filament_colour_type"][-1] == "1"


def test_add_bad_colour_is_refused(profiles):
    with pytest.raises(FabError, match="color"):
        add(settings(), {"preset": PETG, "colour": "green"})


def test_add_maps(profiles):
    out, _ = add(settings(filament_map=["2"] * 2, filament_volume_map=["1"] * 2,
                          filament_nozzle_map=["1"] * 2))
    assert out["filament_map"] == ["2", "2", "1"]
    assert out["filament_volume_map"] == ["1", "1", "0"]
    assert out["filament_nozzle_map"] == ["1", "1", "0"]
    # as the slicer writes them: one value for several filaments
    out, _ = add(settings(filament_map=["1"], filament_volume_map=["0"],
                          filament_nozzle_map=["1"]))
    assert out["filament_map"] == ["1", "1", "1"]
    assert out["filament_volume_map"] == ["0"] and out["filament_nozzle_map"] == ["1"]


def test_add_copies_fixed_and_gcode_keys_from_the_last_filament(profiles):
    keys = ["close_optional_fan_first_x_layers", "filament_diameter_map",
            "filament_idle_travel_cooling_enabled", "first_x_layer_optional_fan_speed",
            "optional_cooling_fan_speed", "optional_fan_full_speed_layer",
            "fins_extrude_safe_temp", "filament_end_gcode"]
    out, copied = add(settings(**{k: ["x", "y"] for k in keys}))
    assert [out[k] for k in keys] == [["x", "y", "y"]] * len(keys)
    assert sorted(copied) == sorted(keys)


@pytest.mark.parametrize("size", [1, 4])
def test_add_fins_grows_only_with_n_values(profiles, size):
    out, _ = add(settings(fins_extrude_safe_temp=["57"] * size))
    assert out["fins_extrude_safe_temp"] == ["57"] * size


def test_add_never_grows_printer_lists(profiles):
    printer = {"printable_area": ["0x0", "1x1"], "wipe_tower_x": ["1", "2"],
               "extruder_colour": ["#000000", "#000000"], "compatible_printers": ["a", "b"]}
    write_json(profiles / "filament" / "compat.json", {
        "name": "Compat @BBL P2S", "inherits": "fdm_filament_common",
        "compatible_printers": ["Bambu Lab P2S 0.4 nozzle"]})
    out, _ = add(settings(**printer), {"preset": "Compat @BBL P2S", "colour": "#00FF00"})
    assert {k: out[k] for k in printer} == printer


def test_add_over_16_is_refused(profiles):
    assert len(add(settings(15))[0]["filament_colour"]) == 16
    with pytest.raises(FabError, match="16"):
        add(settings(16))


def test_add_unknown_preset_is_refused(profiles):
    with pytest.raises(FabError, match="no filament preset"):
        add(settings(), {"preset": "Nope", "colour": "#00FF00"})


def test_add_preset_of_another_printer_is_refused(profiles):
    with pytest.raises(FabError, match="printer"):
        add(settings(), {"preset": "Generic PETG @BBL H3C", "colour": "#00FF00"})
    write_json(profiles / "filament" / "other.json", {
        "name": "Other", "inherits": "fdm_filament_common",
        "compatible_printers": ["Bambu Lab H3C 0.4 nozzle"]})
    with pytest.raises(FabError, match="printer"):
        add(settings(), {"preset": "Other", "colour": "#00FF00"})


@pytest.mark.parametrize("over", [
    {"nozzle_temperature": ["200"] * 5},
    {"flush_volumes_matrix": ["0"] * 5},
])
def test_add_length_that_does_not_fit_is_refused(profiles, over):
    with pytest.raises(FabError, match="does not fit"):
        add(settings(**over))


def test_grow_plate_maps():
    config = ET.fromstring(
        '<config><plate><metadata key="filament_maps" value="1 1"/>'
        '<metadata key="filament_volume_maps" value="0 0"/></plate>'
        '<plate><metadata key="plater_name" value="B"/></plate></config>')
    grow_plate_maps(config, 2)
    values = [m.get("value") for m in config.iter("metadata")]
    assert values == ["1 1 1 1", "0 0 0 0", "B"]


@pytest.mark.parametrize("target, source", [
    ("optional_cooling_fan_speed", "additional_cooling_fan_speed"),
    ("first_x_layer_optional_fan_speed", "first_x_layer_fan_speed"),
    ("close_optional_fan_first_x_layers", "close_additional_fan_first_x_layers"),
    ("optional_fan_full_speed_layer", "additional_fan_full_speed_layer"),
])
def test_add_takes_an_optional_fan_key_from_the_presets_source_key(profiles, target, source):
    write_json(profiles / "filament" / "fan.json", {
        "name": "Fan @BBL P2S", "inherits": "fdm_filament_common", source: ["3"]})
    out, copied = add(settings(**{target: ["70", "70"]}),
                      {"preset": "Fan @BBL P2S", "colour": "#00FF00"})
    assert out[target] == ["70", "70", "3"] and target not in copied


def test_add_copies_from_the_last_filament_of_the_same_type(profiles):
    # the PETG preset has no source key for the fan, so that key follows the copy rule too
    keys = ["filament_diameter_map", "fins_extrude_safe_temp",
            "filament_idle_travel_cooling_enabled", "optional_cooling_fan_speed",
            "filament_end_gcode"]
    out, _ = add(settings(3, filament_type=["PETG", "PETG", "PLA"],
                          **{k: ["a", "b", "c"] for k in keys}))
    assert [out[k] for k in keys] == [["a", "b", "c", "b"]] * len(keys)


def test_add_copies_from_the_last_filament_without_a_type_match(profiles):
    out, _ = add(settings(filament_diameter_map=["a", "a2", "b", "b2"]))
    assert out["filament_diameter_map"][4:] == ["b", "b2"]


@pytest.mark.parametrize("held, m, added", [
    (["1", "2", "3"], 1, ["2"]),             # more than m: the project's variant
    (["1", "2", "3"], 3, ["1", "2", "3"]),   # exactly m: as is, whatever the variant order
    (["1", "2"], 3, ["a", "b", "c"]),        # between 1 and m: the copy rule
])
def test_add_picks_by_variant_only_from_more_than_m_values(profiles, held, m, added):
    names = ["Standard", "High Flow", "E3D"]
    write_json(profiles / "filament" / "var.json", {
        "name": "Var @BBL P2S", "inherits": "fdm_filament_common",
        "filament_extruder_variant": names[:len(held)], "nozzle_temperature": held})
    wanted = ["High Flow"] if m == 1 else ["E3D", "High Flow", "Standard"]
    old = ["a", "b", "c"][:m]
    out, _ = add(settings(nozzle_temperature=old * 2, filament_extruder_variant=wanted * 2),
                 {"preset": "Var @BBL P2S", "colour": "#00FF00"})
    assert out["nozzle_temperature"][2 * m:] == added


def test_add_never_grows_compatible_prints(profiles):
    write_json(profiles / "filament" / "prints.json", {
        "name": "Prints @BBL P2S", "inherits": "fdm_filament_common",
        "compatible_prints": ["x"]})
    out, _ = add(settings(compatible_prints=["a", "b"]),
                 {"preset": "Prints @BBL P2S", "colour": "#00FF00"})
    assert out["compatible_prints"] == ["a", "b"]


def test_add_short_purge_vector_is_refused(profiles):
    with pytest.raises(FabError, match="flush_volumes_vector"):
        add(settings(flush_volumes_vector=["140"] * 3))

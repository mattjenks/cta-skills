import copy
import json
import zipfile
from pathlib import Path

import pytest

import fab_printer
import fab_slice
from test_fab_slice_presets import build_3mf, custom_xml, layer

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "printer"

REFERENCE = {
    "machine": {"machine_start_gcode": "; start", "change_filament_gcode": "M620 S[next]",
                "machine_pause_gcode": "M400 U1", "gcode_flavor": "marlin"},
    "process": {"layer_change_gcode": "; layer"},
    "filaments": [{"filament_start_gcode": ["; f0"]}, {"filament_start_gcode": ["; owner"]}],
}


def settings(**over):
    out = {
        "machine_start_gcode": "; start", "change_filament_gcode": "M620 S[next]",
        "machine_pause_gcode": "M400 U1", "gcode_flavor": "marlin",
        "layer_change_gcode": "; layer", "filament_start_gcode": ["; f0"],
        "post_process": [], "filament_type": ["PLA"], "nozzle_temperature": ["220"],
        "brim_type": "auto_brim", "skirt_loops": "0",
    }
    out.update(over)
    return out


def sliced(tmp_path, name="out.3mf", **kwargs):
    kwargs.setdefault("settings", settings())
    return str(build_3mf(tmp_path / name, **kwargs))


def plate(**over):
    out = {"seconds": 3600.0, "grams": [10.0], "filament_changes": 0, "layers": 100,
           "flush_seconds": 0.0, "tower_seconds": 0.0, "support_seconds": 0.0,
           "support_used": False, "outside": False, "warning": ""}
    out.update(over)
    return out


def result_for(output, plates=None, types=("PLA",), **over):
    out = {"plates": plates or [plate()], "filament_types": list(types),
           "filament_colours": [], "output": output, "source": "slicer", "warnings": []}
    out.update(over)
    return out


def expected_for(**over):
    out = {"types": ["PLA"], "reference": copy.deepcopy(REFERENCE)}
    out.update(over)
    return out


def run(tmp_path, result_over=None, expected_over=None, presets=None, **file):
    output = sliced(tmp_path, **file)
    return fab_slice.check(result_for(output, **(result_over or {})),
                           expected_for(**(expected_over or {})), presets)


def verdict(answer, name):
    return answer["checks"][name]["verdict"]


# --- overall -------------------------------------------------------------------------------

def test_clean_slice_passes_every_check(tmp_path):
    answer = run(tmp_path)
    assert answer["verdict"] == "pass"
    assert set(answer["checks"]) == {
        "material", "first_layer", "supports", "estimate", "gcode_safety", "purge_share",
        "mixed_temps", "outside", "slicer_warning", "drift"}
    assert all(c["verdict"] == "pass" and isinstance(c["detail"], str)
               for c in answer["checks"].values())


def test_verdict_is_worst_check(tmp_path):
    assert run(tmp_path, {"plates": [plate(flush_seconds=2000.0)]})["verdict"] == "warn"
    assert run(tmp_path, {"plates": [plate(outside=True)]})["verdict"] == "fail"


# --- material ------------------------------------------------------------------------------

def test_material_fails_when_petg_sliced_as_pla(tmp_path):
    answer = run(tmp_path, expected_over={"types": ["PETG"]})
    check = answer["checks"]["material"]
    assert check["verdict"] == "fail"
    assert "PETG" in check["detail"] and "PLA" in check["detail"]
    assert answer["verdict"] == "fail"


def test_material_fails_when_fewer_filaments_sliced(tmp_path):
    answer = run(tmp_path, expected_over={"types": ["PLA", "PETG"]})
    assert verdict(answer, "material") == "fail"


# --- first layer ---------------------------------------------------------------------------

def test_first_layer_warns_without_brim_or_skirt(tmp_path):
    answer = run(tmp_path, settings=settings(brim_type="no_brim", skirt_loops="0"))
    assert verdict(answer, "first_layer") == "warn"


def test_first_layer_skirt_passes(tmp_path):
    answer = run(tmp_path, settings=settings(brim_type="no_brim", skirt_loops="2"))
    assert verdict(answer, "first_layer") == "pass"


# --- supports ------------------------------------------------------------------------------

def test_supports_used_but_not_expected_warns(tmp_path):
    answer = run(tmp_path, {"plates": [plate(support_used=True)]}, {"supports": False})
    check = answer["checks"]["supports"]
    assert check["verdict"] == "warn" and "support" in check["detail"].lower()


def test_supports_expected_but_not_used_warns(tmp_path):
    assert verdict(run(tmp_path, expected_over={"supports": True}), "supports") == "warn"


def test_supports_match_passes(tmp_path):
    answer = run(tmp_path, {"plates": [plate(support_used=True)]}, {"supports": True})
    assert verdict(answer, "supports") == "pass"


def test_supports_with_magnet_recess_says_look_at_recess(tmp_path):
    answer = run(tmp_path, {"plates": [plate(support_used=True)]},
                 {"supports": True, "magnet_recess": True})
    check = answer["checks"]["supports"]
    assert check["verdict"] == "warn"
    assert "look at the recess in Preview" in check["detail"]


# --- estimate ------------------------------------------------------------------------------

def test_estimate_fails_without_time_or_grams(tmp_path):
    assert verdict(run(tmp_path, {"plates": [plate(seconds=0.0)]}), "estimate") == "fail"
    assert verdict(run(tmp_path, {"plates": [plate(grams=[])]}), "estimate") == "fail"


def test_estimate_speed_not_faster_warns(tmp_path):
    baseline = result_for("x", [plate(seconds=3600.0)])
    answer = run(tmp_path, {"plates": [plate(seconds=3600.0)]},
                 {"priority": "speed", "baseline": baseline})
    check = answer["checks"]["estimate"]
    assert check["verdict"] == "warn" and "faster" in check["detail"]
    faster = run(tmp_path, {"plates": [plate(seconds=3000.0)]},
                 {"priority": "speed", "baseline": baseline})
    assert verdict(faster, "estimate") == "pass"


def test_estimate_time_not_compared_without_speed_priority(tmp_path):
    baseline = result_for("x", [plate(seconds=1000.0)])
    answer = run(tmp_path, expected_over={"priority": "balanced", "baseline": baseline})
    assert verdict(answer, "estimate") == "pass"


def test_estimate_grams_over_25_percent_warns_any_priority(tmp_path):
    baseline = result_for("x", [plate(grams=[10.0])])
    over = run(tmp_path, {"plates": [plate(grams=[12.6])]},
               {"priority": "quality", "baseline": baseline})
    assert verdict(over, "estimate") == "warn"
    assert "grams" in over["checks"]["estimate"]["detail"]
    at = run(tmp_path, {"plates": [plate(grams=[12.5])]},
             {"priority": "quality", "baseline": baseline})
    assert verdict(at, "estimate") == "pass"


# --- purge, temperatures, outside, warnings ------------------------------------------------

def test_purge_share_warns_over_25_percent(tmp_path):
    over = run(tmp_path, {"plates": [plate(flush_seconds=500.0, tower_seconds=401.0)]})
    assert verdict(over, "purge_share") == "warn"
    at = run(tmp_path, {"plates": [plate(flush_seconds=500.0, tower_seconds=400.0)]})
    assert verdict(at, "purge_share") == "pass"


def test_mixed_temps_warns_over_30(tmp_path):
    hot = run(tmp_path, settings=settings(nozzle_temperature=["200", "231"]))
    assert verdict(hot, "mixed_temps") == "warn"
    assert "200" in hot["checks"]["mixed_temps"]["detail"]
    ok = run(tmp_path, settings=settings(nozzle_temperature=["200", "230"]))
    assert verdict(ok, "mixed_temps") == "pass"


def test_outside_fails(tmp_path):
    answer = run(tmp_path, {"plates": [plate(outside=True)]})
    assert verdict(answer, "outside") == "fail"


def test_slicer_warning_warns_with_text(tmp_path):
    answer = run(tmp_path, {"plates": [plate(warning="thin wall")],
                            "warnings": ["slicer version 1 is untested (tested: 2)"]})
    check = answer["checks"]["slicer_warning"]
    assert check["verdict"] == "warn"
    assert "thin wall" in check["detail"] and "untested" in check["detail"]


# --- drift ---------------------------------------------------------------------------------

def test_drift_warns_when_stored_value_differs(tmp_path):
    presets = [{"config_key": "sparse_infill_density", "value": "15%", "printer": "Vulcan",
                "filament": "PLA", "superseded_by": None}]
    answer = run(tmp_path, settings=settings(sparse_infill_density="20%"), presets=presets)
    check = answer["checks"]["drift"]
    assert check["verdict"] == "warn"
    for part in ("sparse_infill_density", "15%", "20%"):
        assert part in check["detail"]


def test_drift_normalises_numbers_lists_and_percent(tmp_path):
    presets = [
        {"config_key": "wall_loops", "value": "4", "superseded_by": None},
        {"config_key": "sparse_infill_density", "value": "15%", "superseded_by": None},
        {"config_key": "nozzle_temperature_initial_layer", "value": "220.0", "superseded_by": None},
        {"config_key": "not_a_setting", "value": "9", "superseded_by": None},
        {"config_key": "wall_loops", "value": "9", "superseded_by": 7},
    ]
    answer = run(tmp_path, settings=settings(
        wall_loops=["4"], sparse_infill_density="15%", nozzle_temperature_initial_layer="220"),
        presets=presets)
    assert verdict(answer, "drift") == "pass"


# --- gcode safety --------------------------------------------------------------------------

def test_gcode_safety_passes_with_reference(tmp_path):
    answer = run(tmp_path)
    assert verdict(answer, "gcode_safety") == "pass"


def test_gcode_safety_fails_on_changed_start_gcode(tmp_path):
    answer = run(tmp_path, settings=settings(machine_start_gcode="G28\nM104 S300"))
    check = answer["checks"]["gcode_safety"]
    assert check["verdict"] == "fail" and "machine_start_gcode" in check["detail"]
    assert answer["verdict"] == "fail"


def test_gcode_safety_fails_on_merged_back_start_gcode(tmp_path):
    """The output holds the input 3MF's machine_start_gcode, not the reference's."""
    answer = run(tmp_path, settings=settings(machine_start_gcode="; designer start\nG1 Z-5"))
    assert verdict(answer, "gcode_safety") == "fail"


def test_gcode_safety_fails_on_key_missing_from_reference_unless_empty(tmp_path):
    bad = run(tmp_path, settings=settings(time_lapse_gcode="G28"))
    assert verdict(bad, "gcode_safety") == "fail"
    assert "time_lapse_gcode" in bad["checks"]["gcode_safety"]["detail"]
    for empty in ("", [], [""], None):
        ok = run(tmp_path, name="e.3mf", settings=settings(time_lapse_gcode=empty))
        assert verdict(ok, "gcode_safety") == "pass"


def test_gcode_safety_fails_on_post_process(tmp_path):
    answer = run(tmp_path, settings=settings(post_process=["/bin/sh evil.sh"]))
    check = answer["checks"]["gcode_safety"]
    assert check["verdict"] == "fail" and "post_process" in check["detail"]


def test_gcode_safety_fails_on_custom_entry(tmp_path):
    custom = custom_xml(layer(z="1.2", type="4", gcode="M104 S0"))
    answer = run(tmp_path, custom=custom)
    check = answer["checks"]["gcode_safety"]
    assert check["verdict"] == "fail" and "1.2" in check["detail"]


def test_gcode_safety_allows_pause_with_machine_pause_gcode(tmp_path):
    custom = custom_xml(layer(z="1", type="1", gcode="M400 U1"))
    assert verdict(run(tmp_path, custom=custom), "gcode_safety") == "pass"
    other = custom_xml(layer(z="1", type="1", gcode="M104 S0"))
    assert verdict(run(tmp_path, name="o.3mf", custom=other), "gcode_safety") == "fail"


def test_gcode_safety_fails_on_forbidden_key_in_model_settings_and_ranges(tmp_path):
    model = ('<config><object id="1"><metadata key="name" value="A"/>'
             '<metadata key="layer_change_gcode" value="G28"/></object></config>')
    assert verdict(run(tmp_path, model_settings=model), "gcode_safety") == "fail"
    ranges = ('<objects><object id="1"><range min_z="0" max_z="1">'
              '<option opt_key="before_layer_gcode">G28</option></range></object></objects>')
    assert verdict(run(tmp_path, name="r.3mf", ranges=ranges), "gcode_safety") == "fail"


def test_gcode_safety_user_filament_preset_passes(tmp_path):
    """An owner preset's own filament_start_gcode equals the reference for its index."""
    answer = run(tmp_path, {"types": ("PLA", "PLA")}, {"types": ["PLA", "PLA"]},
                 settings=settings(filament_start_gcode=["; f0", "; owner"],
                                   filament_type=["PLA", "PLA"]))
    assert verdict(answer, "gcode_safety") == "pass"


def test_gcode_safety_fails_when_filament_index_differs(tmp_path):
    answer = run(tmp_path, settings=settings(filament_start_gcode=["; f0", "; designer"]))
    assert verdict(answer, "gcode_safety") == "fail"


def test_gcode_safety_fails_without_reference_or_readable_output(tmp_path):
    output = sliced(tmp_path)
    answer = fab_slice.check(result_for(output), {"types": ["PLA"]}, None)
    assert verdict(answer, "gcode_safety") == "fail"
    missing = fab_slice.check(result_for(str(tmp_path / "none.3mf")), expected_for(), None)
    assert verdict(missing, "gcode_safety") == "fail"


# --- AMS match -----------------------------------------------------------------------------

@pytest.fixture
def p2s_ams():
    return fab_printer.ams(json.loads((FIXTURES / "p2s_state.json").read_text()))


def test_match_ams_rfid_and_user_slots(p2s_ams):
    job = [{"id": 1, "type": "PETG", "colour": "#000000"},
           {"id": 2, "type": "PLA", "colour": "#FFFFFF"},
           {"id": 3, "type": "PLA", "colour": "#00AE42"}]
    got = fab_slice.match_ams(job, p2s_ams)
    unit = p2s_ams["units"][0]
    petg = unit["slots"][0]
    assert petg["status"] == "user" and petg["material"] == "PETG"
    assert got[0]["slot"] == f"0-{petg['slot']}"
    assert got[0]["status"] == "loaded" and got[0]["confidence"] == "medium"
    assert got[1]["slot"] == "0-3" and got[1]["confidence"] == "high"
    assert got[2]["slot"] == "0-4" and got[2]["status"] == "loaded"
    assert all(set(g) >= {"slot", "status", "confidence", "detail"} for g in got)


def ams_of(*slots, unit=0):
    return {"units": [{"id": unit, "slots": [
        {"slot": n, "status": s, "material": m, "color": c, "confidence": conf}
        for n, (s, m, c, conf) in enumerate(slots, start=1)]}], "external": []}


def test_match_ams_empty_slot_never_matches():
    ams = ams_of(("empty", None, None, None), ("user", None, "#FF0000", "low"),
                 ("empty", "PLA", "#FF0000", None))
    got = fab_slice.match_ams([{"id": 1, "type": "PLA", "colour": "#FF0000"}], ams)
    assert got[0]["status"] == "load"
    assert got[0]["slot"] == "0-1"
    assert "load PLA #FF0000" in got[0]["detail"]


def test_match_ams_more_than_loaded():
    ams = ams_of(("rfid", "PLA", "#FF0000", "high"), ("rfid", "PETG", "#0000FF", "high"))
    job = [{"id": 1, "type": "PLA", "colour": "#FF0000"},
           {"id": 2, "type": "PLA", "colour": "#00FF00"},
           {"id": 3, "type": "ABS", "colour": "#101010"}]
    got = fab_slice.match_ams(job, ams)
    assert got[0]["slot"] == "0-1" and got[0]["status"] == "loaded"
    for extra in got[1:]:
        assert extra["status"] == "load" and extra["slot"] is None
    assert got[1]["detail"] == "load PLA #00FF00 into a free slot"
    assert got[2]["detail"] == "load ABS #101010 into a free slot"


def test_match_ams_picks_nearest_colour_under_60():
    ams = ams_of(("rfid", "PLA", "#F00000", "high"), ("rfid", "PLA", "#E00000", "high"))
    near = fab_slice.match_ams([{"id": 1, "type": "pla", "colour": "#E40000"}], ams)
    assert near[0]["slot"] == "0-2"
    far = fab_slice.match_ams([{"id": 1, "type": "PLA", "colour": "#808080"}], ams)
    assert far[0]["status"] == "load" and far[0]["slot"] is None


def test_ams_colour_strict_hex():
    ams = ams_of(("rfid", "PLA", "#E00000", "high"))
    bad = fab_slice.match_ams([{"id": 1, "type": "PLA", "colour": "red"}], ams)
    assert bad[0]["colour"] is None and bad[0]["status"] == "load"
    kept = fab_slice.match_ams([{"id": 1, "type": "PLA", "colour": "#E00000FF"}], ams)
    assert kept[0]["colour"] == "#E00000FF"
    assert kept[0]["status"] == "loaded" and kept[0]["slot"] == "0-1"


def test_match_ams_never_reuses_a_slot():
    ams = ams_of(("rfid", "PLA", "#FF0000", "high"))
    job = [{"id": 1, "type": "PLA", "colour": "#FF0000"},
           {"id": 2, "type": "PLA", "colour": "#FF0000"}]
    got = fab_slice.match_ams(job, ams)
    assert [g["status"] for g in got] == ["loaded", "load"]


# --- printer choice ------------------------------------------------------------------------

JOB = {"printer_default": "Vulcan", "printer_alternate": "Daedalus", "printer_max_filaments": "4",
       "printer_max_axis_mm": "256", "printer_alternate_materials": "TPU"}


def needs(**over):
    out = {"filaments": 1, "types": ["PLA"], "size_mm": [50, 50, 50]}
    out.update(over)
    return out


def test_choose_printer_five_filaments_is_daedalus():
    got = fab_slice.choose_printer(needs(filaments=5), JOB)
    assert got["printer"] == "Daedalus" and got["model"] == "N10"
    assert got["reasons"] and "5" in got["reasons"][0]


def test_choose_printer_tpu_is_daedalus():
    got = fab_slice.choose_printer(needs(types=["PLA", "tpu"]), JOB)
    assert got["printer"] == "Daedalus"
    assert any("TPU" in r for r in got["reasons"])


def test_choose_printer_large_part_is_daedalus():
    assert fab_slice.choose_printer(needs(size_mm=[100, 257, 10]), JOB)["printer"] == "Daedalus"
    assert fab_slice.choose_printer(needs(size_mm=[256, 256, 256]), JOB)["printer"] == "Vulcan"


def test_choose_printer_default_vulcan():
    got = fab_slice.choose_printer(needs(filaments=4), JOB)
    assert got == {"printer": "Vulcan", "model": "N7", "reasons": got["reasons"]}
    assert got["reasons"]


# --- compare and alternation ---------------------------------------------------------------

def test_compare_rows():
    a = result_for("a", [plate(seconds=1000.0, grams=[5.0, 5.0], filament_changes=3,
                               flush_seconds=100.0, tower_seconds=150.0, layers=50),
                         plate(seconds=1000.0, grams=[2.0], filament_changes=1, layers=30)])
    b = result_for("b", [plate(seconds=500.0, grams=[4.0], layers=None)])
    rows = fab_slice.compare({"as-is": a, "tuned": b})
    assert [r["label"] for r in rows] == ["as-is", "tuned"]
    first, second = rows
    assert first["seconds"] == 2000.0 and first["grams"] == 12.0
    assert first["filament_changes"] == 4 and first["layers"] == 80
    assert first["purge_share"] == pytest.approx(0.125)
    assert second["seconds"] == 500.0 and second["grams"] == 4.0
    assert second["purge_share"] == 0.0 and second["layers"] is None


def test_alternation_reads_layer_lists():
    result = result_for("x", [plate(layer_filament_lists=[
        {"filaments": [0, 1, 3], "layers": [[0, 0], [3, 3]]},
        {"filaments": [0], "layers": [[1, 2]]}])])
    assert fab_slice.alternation(result) == [
        {"layers": [[0, 0], [3, 3]], "filaments": [0, 1, 3]},
        {"layers": [[1, 2]], "filaments": [0]}]
    assert fab_slice.alternation(result_for("x")) == []


def test_parse_result_carries_layer_filament_lists(tmp_path):
    info = ('<config><plate><metadata key="index" value="1"/>'
            '<layer_filament_lists><layer_filament_list filament_list="0 1 3" '
            'layer_ranges="0 0,3 3"/><layer_filament_list filament_list="x" layer_ranges="a b"/>'
            '</layer_filament_lists></plate></config>')
    with zipfile.ZipFile(tmp_path / "s.3mf", "w") as zf:
        zf.writestr("Metadata/slice_info.config", info)
        zf.writestr("Metadata/project_settings.config", json.dumps(settings()))
    (tmp_path / "result.json").write_text(json.dumps({
        "error_string": "Success.", "return_code": 0,
        "sliced_plates": [{"id": 1, "total_predication": 10.0, "filaments": []}]}))
    parsed = fab_slice.parse_result(tmp_path, "s.3mf")
    assert fab_slice.alternation(parsed) == [
        {"layers": [[0, 0], [3, 3]], "filaments": [0, 1, 3]}]


# --- real-shaped exports -------------------------------------------------------------------

PLATE_GCODE = ('<config><object id="1"><metadata key="name" value="Cube"/></object>'
               '<plate><metadata key="plater_id" value="1"/>'
               '<metadata key="gcode_file" value="%s"/></plate></config>')
FLAG_DEFAULTS = {"gcode_add_line_number": "0", "gcode_comments": "0",
                 "gcode_label_objects": "1", "gcode_flavor": "marlin"}


def test_gcode_safety_passes_on_a_plate_gcode_file_export(tmp_path):
    answer = run(tmp_path, model_settings=PLATE_GCODE % "Metadata/plate_1.gcode")
    assert verdict(answer, "gcode_safety") == "pass", answer["checks"]["gcode_safety"]
    empty = run(tmp_path, name="e.3mf", model_settings=PLATE_GCODE % "")
    assert verdict(empty, "gcode_safety") == "pass"


@pytest.mark.parametrize("value", ["G28", "Metadata/plate_1.gcode\nG28", "../plate_1.gcode",
                                   "Metadata/other/plate_1.gcode", "Metadata/plate_x.gcode",
                                   "/etc/plate_1.gcode", "Metadata/plate_1.gcode.sh"])
def test_gcode_safety_fails_on_a_foreign_gcode_file(tmp_path, value):
    answer = run(tmp_path, model_settings=PLATE_GCODE % value.replace("\n", "&#10;"))
    assert verdict(answer, "gcode_safety") == "fail"
    assert "gcode_file" in answer["checks"]["gcode_safety"]["detail"]


def test_gcode_safety_fails_on_gcode_file_outside_a_plate_value_rule(tmp_path):
    other = '<config><object id="1"><metadata key="gcode_file_x" value="Metadata/plate_1.gcode"/></object></config>'
    assert verdict(run(tmp_path, model_settings=other), "gcode_safety") == "fail"


@pytest.mark.parametrize("key", ["gcode_add_line_number", "gcode_flavor", "gcode_comments"])
def test_gcode_safety_fails_on_a_flag_key_holding_gcode(tmp_path, key):
    for value in ("G28\nG1 Z0", ["G28\nG1 Z0"], "x" * 33, "a b", {"a": "b"}):
        answer = run(tmp_path, name="f.3mf", settings=settings(**{key: value}))
        assert verdict(answer, "gcode_safety") == "fail", value
        assert key in answer["checks"]["gcode_safety"]["detail"]


def test_gcode_safety_flag_keys_accept_short_scalars_and_lists(tmp_path):
    answer = run(tmp_path, settings=settings(gcode_flavor=["marlin2"], gcode_comments="0",
                                             gcode_label_objects=""))
    assert verdict(answer, "gcode_safety") == "pass"


@pytest.mark.parametrize("key", ["Template_Custom_GCode", "time_lapse_gcode"])
def test_gcode_safety_text_keys_stay_exact(tmp_path, key):
    assert verdict(run(tmp_path, settings=settings(**{key: "G28"})), "gcode_safety") == "fail"
    assert verdict(run(tmp_path, name="e.3mf", settings=settings(**{key: ""})),
                   "gcode_safety") == "pass"


def test_gcode_safety_passes_on_a_real_shaped_export(tmp_path):
    answer = run(tmp_path, settings=settings(**FLAG_DEFAULTS),
                 model_settings=PLATE_GCODE % "Metadata/plate_1.gcode")
    assert verdict(answer, "gcode_safety") == "pass", answer["checks"]["gcode_safety"]
    empty = run(tmp_path, name="e.3mf", model_settings=PLATE_GCODE % "")
    assert verdict(empty, "gcode_safety") == "pass"



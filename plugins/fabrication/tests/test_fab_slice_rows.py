"""Matching and applying preset rows (slice settings from the database)."""
import json
from pathlib import Path

import pytest

import fab_slice
from fab_slice import PresetConflict, SliceError


def row(id_, field, value, *, tab="Strength", when=(), nozzle=None, filament=None, printer=None,
        relative_to=None, relation=None, when_set="before_slice", superseded_by=None,
        confidence="assumed", notes=None, name=None):
    return {"id": id_, "tab": tab, "field": field, "value": value, "name": name or f"row {id_}",
            "notes": notes, "printer": printer, "nozzle_mm": nozzle, "filament": filament,
            "applies_when": when if isinstance(when, str) else json.dumps(list(when)),
            "relative_to": relative_to, "relation": relation, "when_set": when_set,
            "superseded_by": superseded_by, "confidence": confidence}


def ctx(**over):
    base = {"names": {"vulcan", "p2s", "n7"}, "nozzle_mm": 0.4, "filaments": ["PLA"], "tokens": set()}
    base.update(over)
    return base


def apply(process, rows, *, tokens=(), kept=(), keep_designer=False, **cx):
    matched, skipped = fab_slice.match_presets(rows, ctx(tokens=set(tokens), **cx))
    out, applied, skipped2 = fab_slice.apply_presets(
        process, matched, kept=list(kept), keep_designer=keep_designer, tokens=set(tokens))
    return out, applied, skipped + skipped2


def reasons(skipped):
    return {s["id"]: s["reason"] for s in skipped}


def test_match_skips_other_nozzle():
    matched, skipped = fab_slice.match_presets([row(1, "wall_loops", "3", nozzle=0.2)], ctx())
    assert matched == [] and "nozzle 0.2" in skipped[0]["reason"]
    assert set(skipped[0]) == {"id", "field", "reason"}


def test_match_needs_all_tokens():
    r = row(1, "wall_loops", "3", when=["quality", "visible_top"])
    matched, skipped = fab_slice.match_presets([r], ctx(tokens={"quality"}))
    assert matched == [] and [s["id"] for s in skipped] == [1]
    matched, _ = fab_slice.match_presets([r], ctx(tokens={"quality", "visible_top"}))
    assert [m["id"] for m in matched] == [1]


def test_match_drops_unwanted_rows_silently():
    rows = [row(1, "wall_loops", "3", when_set="after_slice"),
            row(2, "wall_loops", "3", superseded_by=9),
            row(3, "wall_loops", "3", confidence="contradicted")]
    assert fab_slice.match_presets(rows, ctx()) == ([], [])


def test_match_drops_other_printer_silently():
    r = row(1, "wall_loops", "3", printer="Daedalus")
    assert fab_slice.match_presets([r], ctx()) == ([], [])
    matched, _ = fab_slice.match_presets([row(2, "wall_loops", "3", printer="P2S")], ctx())
    assert len(matched) == 1


def test_relative_offset_from_layer_height():
    process = {"layer_height": "0.2", "enable_support": "1", "support_top_z_distance": "0.2"}
    r = row(1, "support_top_z_distance", "-0.04", tab="Support", when=["supports_on"],
            relative_to="layer_height", relation="offset")
    out, applied, _ = apply(process, [r])
    assert out["support_top_z_distance"] == "0.16"
    assert applied[0]["source"] == "preset #1"


def test_relative_factor_scales_lists():
    r = row(1, "outer_wall_speed", "0.8", tab="Speed", relative_to="outer_wall_speed",
            relation="factor")
    out, _, _ = apply({"outer_wall_speed": ["200", "200"]}, [r])
    assert out["outer_wall_speed"] == ["160", "160"]


@pytest.mark.parametrize("process", [
    {"support_top_z_distance": "0.2"},
    {"layer_height": "thick", "support_top_z_distance": "0.2"},
    {"layer_height": ["0.2", "0.3"], "support_top_z_distance": "0.2"},
])
def test_relative_bad_base_is_skipped(process):
    r = row(1, "support_top_z_distance", "-0.04", relative_to="layer_height", relation="offset")
    out, applied, skipped = apply(process, [r])
    assert out == process and applied == [] and [s["id"] for s in skipped] == [1]


def test_supports_on_after_designer_enables():
    r = row(1, "support_speed", "60", tab="Support", when=["supports_on"])
    out, applied, _ = apply({"enable_support": "1", "support_speed": "80"}, [r])
    assert out["support_speed"] == "60" and applied
    out, applied, skipped = apply({"enable_support": "0", "support_speed": "80"}, [r])
    assert out["support_speed"] == "80" and [s["id"] for s in skipped] == [1]


def test_figure_turns_supports_on_then_support_rows_apply():
    rows = [row(1, "enable_support", "1", tab="Support", when=["figure"]),
            row(2, "support_speed", "60", tab="Support", when=["supports_on"])]
    out, _, _ = apply({"enable_support": "0", "support_speed": "80"}, rows, tokens={"figure"})
    assert out["enable_support"] == "1" and out["support_speed"] == "60"


def test_rows_override_designer_unless_keep_designer():
    r = row(1, "wall_loops", "3")
    out, _, _ = apply({"wall_loops": "2"}, [r], kept=["wall_loops"])
    assert out["wall_loops"] == "3"
    out, _, skipped = apply({"wall_loops": "2"}, [r], kept=["wall_loops"], keep_designer=True)
    assert out["wall_loops"] == "2" and reasons(skipped) == {1: "designer value kept"}


def test_never_lower_for_load_bearing():
    r = row(1, "wall_loops", "4", when=["load_bearing"])
    out, _, skipped = apply({"wall_loops": "6"}, [r], tokens={"load_bearing"})
    assert out["wall_loops"] == "6" and [s["id"] for s in skipped] == [1]
    out, _, _ = apply({"wall_loops": "2"}, [r], tokens={"load_bearing"})
    assert out["wall_loops"] == "4"


def test_specific_row_wins():
    generic = row(1, "wall_loops", "2")
    filament = row(2, "wall_loops", "3", filament="PLA")
    out, applied, _ = apply({"wall_loops": "1"}, [generic, filament])
    assert out["wall_loops"] == "3" and applied[0]["source"] == "preset #2"
    none = row(3, "wall_loops", "2")
    two = row(4, "wall_loops", "5", when=["quality", "functional"])
    out, _, _ = apply({"wall_loops": "1"}, [none, two], tokens={"quality", "functional"})
    assert out["wall_loops"] == "5"


def test_equal_rows_conflict():
    rows = [row(7, "wall_loops", "2"), row(8, "wall_loops", "3")]
    with pytest.raises(PresetConflict, match=r"7.*8|8.*7"):
        apply({"wall_loops": "1"}, rows)
    out, _, _ = apply({"wall_loops": "1"}, [row(7, "wall_loops", "2"), row(8, "wall_loops", "2")])
    assert out["wall_loops"] == "2"


def test_ui_label_field_is_skipped():
    out, applied, skipped = apply({"wall_loops": "2"}, [row(1, "Part cooling fan max", "100")])
    assert applied == [] and reasons(skipped) == {1: "not a process key"}


def test_brim_type_added_when_absent():
    out, _, _ = apply({"wall_loops": "2"}, [row(1, "brim_type", "auto_brim", tab="Others")])
    assert out["brim_type"] == "auto_brim"


def test_other_absent_key_is_skipped():
    out, _, skipped = apply({"wall_loops": "2"}, [row(1, "support_speed", "60")])
    assert "support_speed" not in out and [s["id"] for s in skipped] == [1]


def test_applied_entry_shape():
    out, applied, _ = apply({"wall_loops": "2"}, [row(5, "wall_loops", "3", notes="why", name="n")])
    assert applied == [{"key": "wall_loops", "value": "3", "reason": "why",
                        "source": "preset #5", "name": "n"}]
    _, applied, _ = apply({"wall_loops": "2"}, [row(6, "wall_loops", "3")])
    assert applied[0]["reason"] == "row 6"


JOB = {"printer_default": "Vulcan", "printer_alternate": "Daedalus", "printer_max_filaments": "4",
       "printer_max_axis_mm": "256", "printer_alternate_materials": "TPU"}


def test_choose_printer_values():
    needs = {"filaments": 1, "types": ["PLA"], "size_mm": [50, 50, 50]}
    got = fab_slice.choose_printer({**needs, "filaments": 5}, JOB)
    assert got["printer"] == "Daedalus" and got["model"] == "N10" and "5" in got["reasons"][0]
    assert fab_slice.choose_printer({**needs, "types": ["PLA", "tpu"]}, JOB)["printer"] == "Daedalus"
    assert fab_slice.choose_printer({**needs, "size_mm": [300, 1, 1]}, JOB)["printer"] == "Daedalus"
    got = fab_slice.choose_printer({**needs, "filaments": 4, "size_mm": [256, 1, 1]}, JOB)
    assert got["printer"] == "Vulcan" and got["model"] == "N7" and got["reasons"]


def test_choose_printer_missing_job_field_exits():
    with pytest.raises(SliceError, match="printer_max_axis_mm"):
        fab_slice.choose_printer({"filaments": 1}, {k: v for k, v in JOB.items()
                                                              if k != "printer_max_axis_mm"})


def test_forbidden_field_row_is_skipped():
    process = {"wall_loops": "2", "post_process": "x", "name": "n", "machine_start_gcode": "g"}
    rows = [row(1, "post_process", "evil"), row(2, "machine_start_gcode", "G1"),
            row(3, "name", "other"), row(4, "wall_loops", "3", relative_to="post_process",
                                          relation="factor")]
    out, applied, skipped = apply(process, rows)
    assert out == process and applied == []
    assert reasons(skipped) == {i: "forbidden key" for i in (1, 2, 3, 4)}


def test_apply_presets_refuses_forbidden_directly():
    out, applied, skipped = fab_slice.apply_presets(
        {"post_process": "x"}, [row(1, "post_process", "evil")], kept=[], keep_designer=False,
        tokens=set())
    assert out == {"post_process": "x"} and reasons(skipped) == {1: "forbidden key"}


def test_control_character_value_is_skipped():
    out, _, skipped = apply({"wall_loops": "2"}, [row(1, "wall_loops", "3\nG1 X0")])
    assert out["wall_loops"] == "2" and [s["id"] for s in skipped] == [1]


@pytest.mark.parametrize("bad", ["not json", "{}", '["sometimes"]'])
def test_bad_applies_when_fails_closed(bad):
    matched, skipped = fab_slice.match_presets([row(1, "wall_loops", "3", when=bad)], ctx())
    assert matched == [] and reasons(skipped) == {1: "bad applies_when"}


def jobrow(id_, field, value, **kw):
    return row(id_, field, value, tab="Job", **kw)


def test_job_values_picks_winner_and_ignores_process_rows():
    rows = [jobrow(1, "process_preset", "0.20mm Standard", when=["balanced"]),
            jobrow(2, "curr_bed_type", "Cool Plate"), jobrow(3, "printer_default", "Vulcan"),
            row(4, "wall_loops", "3")]
    matched, _ = fab_slice.match_presets(rows, ctx(tokens={"balanced"}))
    assert fab_slice.job_values(matched) == {
        "process_preset": "0.20mm Standard", "curr_bed_type": "Cool Plate",
        "printer_default": "Vulcan"}
    out, applied, _ = fab_slice.apply_presets({"wall_loops": "2"}, matched, kept=[],
                                              keep_designer=False, tokens={"balanced"})
    assert list(out) == ["wall_loops"] and len(applied) == 1


def test_job_values_conflict():
    matched, _ = fab_slice.match_presets(
        [jobrow(1, "curr_bed_type", "Cool Plate"), jobrow(2, "curr_bed_type", "Supertack Plate")],
        ctx())
    with pytest.raises(PresetConflict):
        fab_slice.job_values(matched)


@pytest.mark.parametrize("field,value", [("printer_default", "Hermes"),
                                         ("printer_max_filaments", "four"),
                                         ("printer_max_filaments", "\u00b2"),
                                         ("printer_max_axis_mm", "\u0662\u0665\u0666"),
                                         ("printer_max_axis_mm", "-3"),
                                         ("curr_bed_type", "Glass")])
def test_bad_job_values_exit(field, value):
    matched, _ = fab_slice.match_presets([jobrow(41, field, value)], ctx())
    with pytest.raises(SliceError, match="41"):
        fab_slice.job_values(matched)


def test_process_name():
    assert fab_slice.process_name({"process_preset": "0.16mm Standard"}, "P2S") == \
        "0.16mm Standard @BBL P2S"
    with pytest.raises(SliceError, match="process_preset"):
        fab_slice.process_name({}, "P2S")


def test_constants():
    assert fab_slice.PRINTERS["Vulcan"] == {
        "preset": "P2S", "model": "N7", "slots": 4, "external": 1,
        "reason": "The P2S: four AMS slots and one external spool; the default printer."}
    assert fab_slice.PRINTERS["Daedalus"]["model"] == "N10"
    assert fab_slice.BEDS == ("Textured PEI Plate", "Cool Plate", "Engineering Plate",
                              "High Temp Plate", "Supertack Plate")
    assert "supports_on" in fab_slice.CONDITION_TOKENS and len(fab_slice.CONDITION_TOKENS) == 10
    assert len(fab_slice.JOB_FIELDS) == 7


def test_offset_never_uses_exponent():
    r = row(1, "support_top_z_distance", "-0.19999", relative_to="layer_height", relation="offset")
    out, _, _ = apply({"layer_height": "0.2", "support_top_z_distance": "0.2"}, [r])
    assert out["support_top_z_distance"] == "0"
    r = row(1, "support_top_z_distance", "-0.1995", relative_to="layer_height", relation="offset")
    out, _, _ = apply({"layer_height": "0.2", "support_top_z_distance": "0.2"}, [r])
    assert "e" not in out["support_top_z_distance"] and out["support_top_z_distance"] == "0.001"


def test_supports_on_row_wins_over_plain_row_in_later_pass():
    rows = [row(1, "support_speed", "80", tab="Support"),
            row(2, "support_speed", "60", tab="Support", when=["supports_on"])]
    out, applied, _ = apply({"enable_support": "1", "support_speed": "100"}, rows)
    assert out["support_speed"] == "60" and applied[0]["source"] == "preset #2"
    out, _, _ = apply({"enable_support": "0", "support_speed": "100"}, rows)
    assert out["support_speed"] == "80"


def test_duplicate_tokens_count_once():
    dup = row(1, "wall_loops", "3", when=["quality", "quality"])
    one = row(2, "wall_loops", "4", when=["quality", "balanced"])
    out, _, _ = apply({"wall_loops": "1"}, [dup, one], tokens={"quality", "balanced"})
    assert out["wall_loops"] == "4"


def test_no_rules_file():
    root = Path(fab_slice.__file__).resolve().parent.parent
    assert not (root / "slice-rules.json").exists()
    for gone in ("load_rules", "apply_intent", "RULES_PATH", "process_name_for",
                 "choose_printer_from_job"):
        assert not hasattr(fab_slice, gone), gone


def test_job_winners_returns_the_rows():
    rows = [jobrow(1, "curr_bed_type", "Cool Plate"), row(2, "wall_loops", "3"),
            jobrow(3, "process_preset", "0.20mm Standard", when=["balanced"])]
    matched, _ = fab_slice.match_presets(rows, ctx(tokens={"balanced"}))
    got = fab_slice.job_winners(matched)
    assert {k: v["id"] for k, v in got.items()} == {"curr_bed_type": 1, "process_preset": 3}


def test_factor_keeps_three_decimals():
    r = row(1, "support_top_z_distance", "0.8", relative_to="layer_height", relation="factor")
    out, _, _ = apply({"layer_height": "0.2", "support_top_z_distance": "0.2"}, [r])
    assert out["support_top_z_distance"] == "0.16"


def test_self_factor_keeps_three_decimals():
    r = row(1, "outer_wall_speed", "0.8", tab="Speed", relative_to="outer_wall_speed",
            relation="factor")
    out, _, _ = apply({"outer_wall_speed": ["0.2", "0.25"]}, [r])
    assert out["outer_wall_speed"] == ["0.16", "0.2"]


@pytest.mark.parametrize("relation, value", [("offset", "-0.3"), ("factor", "-1")])
def test_negative_relative_result_is_skipped(relation, value):
    r = row(1, "support_top_z_distance", value, relative_to="layer_height", relation=relation)
    process = {"layer_height": "0.2", "support_top_z_distance": "0.2"}
    out, applied, skipped = apply(process, [r])
    assert out == process and applied == []
    assert "below 0" in reasons(skipped)[1]


def test_self_factor_negative_result_is_skipped():
    r = row(1, "outer_wall_speed", "-1", tab="Speed", relative_to="outer_wall_speed",
            relation="factor")
    process = {"outer_wall_speed": ["200", "200"]}
    out, applied, skipped = apply(process, [r])
    assert out == process and applied == [] and "below 0" in reasons(skipped)[1]


def test_zero_result_is_written_as_zero():
    r = row(1, "support_top_z_distance", "0", relative_to="layer_height", relation="factor")
    out, _, _ = apply({"layer_height": "0.2", "support_top_z_distance": "0.2"}, [r])
    assert out["support_top_z_distance"] == "0"


def test_outranked_row_is_skipped_with_the_winner_id():
    rows = [row(1, "wall_loops", "3"), row(2, "wall_loops", "4", when=["quality"])]
    out, applied, skipped = apply({"wall_loops": "2"}, rows, tokens=["quality"])
    assert out["wall_loops"] == "4" and applied[0]["source"] == "preset #2"
    assert reasons(skipped) == {1: "outranked by preset #2"}


def test_row_replaced_by_supports_on_row_is_skipped():
    rows = [row(1, "support_speed", "80", tab="Support"),
            row(2, "support_speed", "60", tab="Support", when=["supports_on"])]
    out, applied, skipped = apply({"enable_support": "1", "support_speed": "100"}, rows)
    assert out["support_speed"] == "60" and [a["source"] for a in applied] == ["preset #2"]
    assert reasons(skipped) == {1: "replaced by supports_on preset #2"}

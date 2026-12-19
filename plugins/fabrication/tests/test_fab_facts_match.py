"""Job context and the fact matcher (knowledge conditions)."""
import xml.etree.ElementTree as ET

import pytest

import fab_slice
from fab_slice import FactConflict, PresetConflict


def project(printer="Bambu Lab P2S", filaments=("Bambu PLA Basic @BBL P2S", "Generic PETG @BBL P2S"),
            types=("PLA", "PETG"), support="0", interface="2", extruders=(1,), nozzle="0.4",
            tower="0"):
    settings = {"printer_model": printer, "nozzle_diameter": [nozzle],
                "filament_settings_id": list(filaments), "filament_type": list(types),
                "filament_vendor": ["Bambu Lab"] * len(filaments),
                "support_filament": support, "support_interface_filament": interface,
                "enable_prime_tower": tower, "filament_map": ["1"] * len(filaments)}
    objects = [{"id": i + 1, "name": f"part{i}", "extruder": e} for i, e in enumerate(extruders)]
    return {"settings": settings, "objects": objects}


def vulcan(**over):
    return fab_slice.job_context(project(**over), "Vulcan", set(), set())


def slot(ctx, n):
    return next(m for m in ctx["materials"] if m["slot"] == n)


def fact(id_, key="wall_loops", value="3", **over):
    row = {"id": id_, "kind": "setting", "config_key": key, "value": value, "relative_to": None,
           "relation": None, "tab": "Strength", "when_set": "before_slice", "maturity": "observation",
           "needs_review": 0, "superseded_by": None}
    row.update(over)
    return row


def cond(key, value, role=None):
    return {"key": key, "role": role, "value": value}


def test_vulcan_shares_nozzle():
    ctx = vulcan()
    assert ctx["printer"] == "Vulcan" and ctx["toolheads"] == "one" and ctx["nozzle_mm"] == 0.4
    assert set(slot(ctx, 1)["roles"]) == {"model", "support"}
    assert slot(ctx, 2)["roles"] == ["support_interface"]
    assert slot(ctx, 1)["head"] == 1 and slot(ctx, 2)["head"] == 1
    assert ctx["shared"] == {"model+support_interface", "support+support_interface"}


def test_daedalus_heads_per_slot():
    p = project("Bambu Lab H3C", ("Bambu PLA Silk+ @BBL H3C", "Generic PETG @BBL H3C"),
                ("PLA", "PETG"), support="1", interface="2", extruders=(4,))
    p["settings"]["filament_settings_id"] = ["a", "b", "c", "Bambu PLA Silk+ @BBL H3C",
                                             "Generic PETG @BBL H3C"]
    p["settings"]["filament_type"] = ["PLA"] * 3 + ["PLA", "PETG"]
    p["settings"]["support_filament"] = "4"
    p["settings"]["support_interface_filament"] = "5"
    ctx = fab_slice.job_context(p, "Daedalus", set(), set())
    assert ctx["toolheads"] == "per_slot"
    assert slot(ctx, 4)["head"] == 4 and slot(ctx, 5)["head"] == 5
    assert "support" in slot(ctx, 4)["roles"] and slot(ctx, 5)["roles"] == ["support_interface"]
    assert "model+support_interface" not in ctx["shared"]


def test_support_filament_zero_means_the_models_own():
    ctx = vulcan(support="0", interface="0")
    assert set(slot(ctx, 1)["roles"]) == {"model", "support", "support_interface"}
    assert ctx["shared"] == set()


def test_prime_tower_role_when_enabled():
    ctx = vulcan(tower="1")
    assert "prime_tower" in slot(ctx, 1)["roles"]


def test_role_material_match():
    facts = [fact(1)]
    conds = {1: [cond("material", "PETG", "support_interface")]}
    matched, _ = fab_slice.match_facts(facts, conds, vulcan())
    assert [f["id"] for f in matched] == [1]
    other = vulcan(filaments=("Generic PETG @BBL P2S", "Bambu PLA Basic @BBL P2S"),
                   types=("PETG", "PLA"), interface="2")
    matched, skipped = fab_slice.match_facts(facts, conds, other)
    assert matched == [] and skipped[0]["id"] == 1


def test_filament_beats_material():
    facts = [fact(1, value="2"), fact(2, value="4")]
    conds = {1: [cond("material", "PLA", "model")],
             2: [cond("filament", "Bambu PLA Basic @BBL P2S", "model")]}
    matched, _ = fab_slice.match_facts(facts, conds, vulcan())
    assert fab_slice.winners(matched, conds)["wall_loops"]["id"] == 2


def test_technique_wins():
    facts = [fact(1, value="2"), fact(2, value="4")]
    conds = {1: [cond("technique", "tree"), ],
             2: [cond("printer", "Vulcan"), cond("toolheads", "one"), cond("nozzle_mm", "0.4")]}
    ctx = fab_slice.job_context(project(), "Vulcan", set(), {"tree"})
    matched, _ = fab_slice.match_facts(facts, conds, ctx)
    assert fab_slice.winners(matched, conds)["wall_loops"]["id"] == 1


def test_general_supports_on_fact_does_not_beat_technique_fact():
    facts = [fact(1, key="support_top_z_distance", value="0"),
             fact(2, key="support_top_z_distance", value="0.2")]
    conds = {1: [cond("technique", "tree")], 2: [cond("job", "supports_on")]}
    ctx = fab_slice.job_context(project(), "Vulcan", set(), {"tree"})
    matched, _ = fab_slice.match_facts(facts, conds, ctx)
    chosen = fab_slice.slice_winners(matched, conds)
    process = {"support_top_z_distance": "0.1", "enable_support": "1"}
    out, applied, skipped = fab_slice.apply_facts(process, chosen, kept=[], keep_designer=False)
    assert out["support_top_z_distance"] == "0"
    assert [a["fact"] for a in applied] == [1]
    assert not any("replaced by supports_on" in s["reason"] for s in skipped)


def test_technique_tie_conflicts():
    facts = [fact(7, value="2"), fact(8, value="4")]
    conds = {7: [cond("technique", "tree")], 8: [cond("technique", "tree")]}
    ctx = fab_slice.job_context(project(), "Vulcan", set(), {"tree"})
    matched, _ = fab_slice.match_facts(facts, conds, ctx)
    with pytest.raises(FactConflict, match=r"7.*8"):
        fab_slice.winners(matched, conds)
    assert PresetConflict is FactConflict


def test_equal_agreeing_facts_do_not_conflict():
    facts = [fact(1), fact(2)]
    matched, _ = fab_slice.match_facts(facts, {}, vulcan())
    assert fab_slice.winners(matched, {})["wall_loops"]["id"] == 1


def test_needs_review_never_applies():
    matched, skipped = fab_slice.match_facts([fact(1, needs_review=1)], {}, vulcan())
    assert matched == [] and skipped[0]["reason"] == "needs review"


@pytest.mark.parametrize("key", ["post_process", "machine_start_gcode"])
def test_forbidden_key_never_applies(key):
    matched, skipped = fab_slice.match_facts([fact(1, key=key)], {}, vulcan())
    assert matched == [] and skipped[0]["reason"] == "forbidden key"


def test_forbidden_relative_to_and_control_value_skipped():
    rows = [fact(1, relative_to="machine_end_gcode", relation="offset"), fact(2, value="a\nb")]
    matched, skipped = fab_slice.match_facts(rows, {}, vulcan())
    assert matched == [] and {s["id"] for s in skipped} == {1, 2}


def test_injected_filament_name_cleaned():
    name = "Evil\nPLA " + "x" * 200
    ctx = fab_slice.job_context(project(filaments=(name,), types=("rm -rf",), interface="0"),
                                "Vulcan", set(), set())
    m = ctx["materials"][0]
    assert "\n" not in m["preset"] and len(m["preset"]) == 80 and m["filament"] == m["preset"]
    assert m["material"] == "unknown"


def test_known_material_kept():
    assert vulcan()["materials"][0]["material"] == "PLA"
    assert "PLA-CF" in fab_slice.KNOWN_MATERIALS


def test_superseded_skipped():
    matched, skipped = fab_slice.match_facts([fact(1, superseded_by=9)], {}, vulcan())
    assert matched == [] and skipped == []


def test_nozzle_mismatch_reason():
    matched, skipped = fab_slice.match_facts([fact(1)], {1: [cond("nozzle_mm", "0.2")]}, vulcan())
    assert matched == []
    assert skipped[0]["reason"] == "nozzle 0.2 mm is not the loaded nozzle (0.4 mm)"


def test_job_and_printer_conditions():
    ctx = fab_slice.job_context(project(), "Vulcan", {"quality"}, set())
    conds = {1: [cond("job", "quality"), cond("printer", "Vulcan")],
             2: [cond("job", "speed")], 3: [cond("printer", "Daedalus")]}
    matched, skipped = fab_slice.match_facts([fact(1), fact(2), fact(3)], conds, ctx)
    assert [f["id"] for f in matched] == [1]
    assert {s["id"]: s["reason"] for s in skipped}[2] == "needs job speed"


def test_shared_nozzle_condition():
    conds = {1: [cond("shared_nozzle", "model+support_interface")]}
    matched, _ = fab_slice.match_facts([fact(1)], conds, vulcan())
    assert len(matched) == 1
    matched, _ = fab_slice.match_facts([fact(1)], conds, vulcan(interface="0"))
    assert matched == []


def test_candidate_techniques():
    techs = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}]
    conds = {1: [cond("material", "PETG", "support_interface")],
             2: [cond("material", "ABS", "support_interface")], 3: []}
    got = fab_slice.candidate_techniques(techs, conds, vulcan())
    assert [t["id"] for t in got] == [1, 3]


def test_model_settings_keeps_extruder():
    root = ET.fromstring('<config><object id="3"><metadata key="name" value="Cube"/>'
                         '<metadata key="extruder" value="2"/></object>'
                         '<object id="4"><metadata key="extruder" value="x"/></object></config>')
    objects, _ = fab_slice._check_model_settings(root)
    assert objects[0] == {"id": 3, "name": "Cube", "extruder": 2}
    assert objects[1]["extruder"] is None


def test_missing_extruder_means_slot_one():
    p = project(extruders=(2,))
    p["objects"].append({"id": 9, "name": "bare", "extruder": None})
    ctx = fab_slice.job_context(p, "Vulcan", set(), set())
    assert "model" in slot(ctx, 1)["roles"] and "model" in slot(ctx, 2)["roles"]
    only = project()
    only["objects"] = [{"id": 1, "name": "bare", "extruder": None}]
    ctx = fab_slice.job_context(only, "Vulcan", set(), set())
    assert "model" in slot(ctx, 1)["roles"]


def test_supports_on_condition_is_left_to_the_process():
    conds = {1: [cond("job", "supports_on")]}
    matched, _ = fab_slice.match_facts([fact(1)], conds, vulcan())
    assert [f["id"] for f in matched] == [1]

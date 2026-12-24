import json
import warnings
import zipfile
from pathlib import Path

import pytest

import fab_slice
from fab_slice import SliceError


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("CTA_BAMBU_PROFILES", str(root))
    monkeypatch.setenv("CTA_BAMBU_USER", str(user))
    write_json(root / "machine" / "fdm_machine_common.json", {
        "name": "fdm_machine_common", "machine_start_gcode": "; common start",
        "machine_pause_gcode": "M400 U1", "nozzle_diameter": ["0.4"]})
    write_json(root / "machine" / "fdm_bbl_3dp_001_common.json", {
        "name": "fdm_bbl_3dp_001_common", "inherits": "fdm_machine_common",
        "retraction_length": ["0.8"]})
    write_json(root / "process" / "fdm_process_common.json", {
        "name": "fdm_process_common", "wall_loops": "2", "sparse_infill_density": "15%",
        "sparse_infill_pattern": "crosshatch", "outer_wall_speed": ["200", "200", "200"],
        "inner_wall_speed": ["300", "300", "300"], "ironing_type": "no ironing", "enable_support": "0",
        "support_type": "normal(auto)", "support_on_build_plate_only": "0",
        "seam_position": "aligned", "wall_generator": "classic", "layer_height": "0.2",
        "filename_format": "{input_filename_base}.gcode"})
    write_json(root / "filament" / "fdm_filament_common.json", {
        "name": "fdm_filament_common", "filament_type": ["PLA"],
        "nozzle_temperature": ["220"], "filament_colour": ["#FFFFFF"],
        "filament_end_gcode": ["; end"]})
    for printer in ("P2S", "H3C"):
        write_json(root / "machine" / f"{printer}.json", {
            "name": f"Bambu Lab {printer} 0.4 nozzle", "inherits": "fdm_bbl_3dp_001_common",
            "printer_model": f"Bambu Lab {printer}"})
        for layer, height in (("0.16mm", "0.16"), ("0.20mm", "0.2"), ("0.24mm", "0.24")):
            write_json(root / "process" / f"{layer}-{printer}.json", {
                "name": f"{layer} Standard @BBL {printer}", "inherits": "fdm_process_common",
                "layer_height": height})
        write_json(root / "filament" / f"basic-{printer}.json", {
            "name": f"Bambu PLA Basic @BBL {printer}", "inherits": "fdm_filament_common"})
        write_json(root / "filament" / f"gpla-{printer}.json", {
            "name": f"Generic PLA @BBL {printer}", "inherits": "fdm_filament_common"})
        write_json(root / "filament" / f"gpetg-{printer}.json", {
            "name": f"Generic PETG @BBL {printer}", "inherits": "fdm_filament_common",
            "filament_type": ["PETG"]})
        write_json(root / "filament" / f"petg-{printer}.json", {
            "name": f"Bambu PETG Basic @BBL {printer} 0.4 nozzle",
            "inherits": "fdm_filament_common", "filament_type": ["PETG"],
            "nozzle_temperature": ["250"]})
    write_json(root / "filament" / "matte-P2S.json", {
        "name": "Bambu PLA Matte @BBL P2S", "inherits": "fdm_filament_common"})
    return root


def project_settings(**over):
    settings = {
        "printer_settings_id": "Bambu Lab P2S 0.4 nozzle", "printer_model": "Bambu Lab P2S",
        "print_settings_id": "0.20mm Standard @BBL P2S",
        "filament_settings_id": ["Bambu PETG Basic @BBL P2S 0.4 nozzle"],
        "filament_colour": ["#F72323"], "filament_type": ["PETG"],
        "sparse_infill_density": "8%", "sparse_infill_pattern": "gyroid",
        "post_process": [],
        "different_settings_to_system": ["sparse_infill_density;sparse_infill_pattern", "", ""],
    }
    settings.update(over)
    return settings


MODEL_SETTINGS = (
    '<config><object id="1"><metadata key="name" value="Cube"/>'
    '<part id="1"><metadata key="extruder" value="1"/></part></object>'
    '<plate><metadata key="plater_name" value="Plate A"/></plate></config>')


def build_3mf(path, settings=None, model_settings=MODEL_SETTINGS, custom=None, ranges=None,
              extra=None, raw=None, model=b"<model/>"):
    """Write a test 3MF. `raw` is a list of (name, bytes) written as given, after the rest."""
    entries = [("3D/3dmodel.model", model)]
    if settings is not None:
        entries.append(("Metadata/project_settings.config", json.dumps(settings).encode()))
    if model_settings is not None:
        entries.append(("Metadata/model_settings.config", model_settings.encode()))
    if custom is not None:
        entries.append(("Metadata/custom_gcode_per_layer.xml", custom.encode()))
    if ranges is not None:
        entries.append(("Metadata/layer_config_ranges.xml", ranges.encode()))
    entries += list(extra or [])
    entries += list(raw or [])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in entries:
                zf.writestr(name, data)
    return path


def custom_xml(*layers):
    return ("<custom_gcodes_per_layer><plate><plate_info id=\"1\"/>" + "".join(layers)
            + "<mode value=\"SingleExtruder\"/></plate></custom_gcodes_per_layer>")


def layer(z="0.8", type="1", color="", extra="", gcode=None):
    attrs = f'top_z="{z}"'
    if type is not None:
        attrs += f' type="{type}"'
    attrs += f' extruder="1" color="{color}" extra="{extra}"'
    if gcode is not None:
        attrs += f' gcode="{gcode}"'
    return f"<layer {attrs}/>"


def test_project_triangle_limit():
    assert fab_slice.MAX_PROJECT_TRIANGLES == 6_000_000


# --- presets -------------------------------------------------------------------------------

def test_resolve_reads_include_files_over_the_parent_and_under_its_own_keys(profiles):
    write_json(profiles / "machine" / "start.json", {
        "name": "P2S template start", "instantiation": "false",
        "machine_start_gcode": "; the real start", "nozzle_diameter": ["9"]})
    write_json(profiles / "machine" / "pause.json", {
        "name": "P2S template pause", "machine_pause_gcode": "M400 U2"})
    write_json(profiles / "machine" / "P2S.json", {
        "name": "Bambu Lab P2S 0.4 nozzle", "inherits": "fdm_bbl_3dp_001_common",
        "include": ["P2S template start", "P2S template pause"], "nozzle_diameter": ["0.4"]})
    machine = fab_slice.resolve_preset("machine", "Bambu Lab P2S 0.4 nozzle")
    assert machine["machine_start_gcode"] == "; the real start"
    assert machine["machine_pause_gcode"] == "M400 U2"
    assert machine["nozzle_diameter"] == ["0.4"] and machine["retraction_length"] == ["0.8"]
    assert machine["name"] == "Bambu Lab P2S 0.4 nozzle"
    assert "include" not in machine and "instantiation" not in machine


def test_resolve_reads_the_include_files_of_a_parent(profiles):
    write_json(profiles / "machine" / "start.json", {
        "name": "template start", "machine_start_gcode": "; from the parent's include"})
    write_json(profiles / "machine" / "fdm_bbl_3dp_001_common.json", {
        "name": "fdm_bbl_3dp_001_common", "inherits": "fdm_machine_common",
        "include": ["template start"]})
    machine = fab_slice.resolve_preset("machine", "Bambu Lab P2S 0.4 nozzle")
    assert machine["machine_start_gcode"] == "; from the parent's include"


@pytest.mark.parametrize("include", [["not there"], "not a list", [7], ["../x"]])
def test_an_include_that_cannot_be_read_is_an_error(profiles, include):
    write_json(profiles / "machine" / "P2S.json", {
        "name": "Bambu Lab P2S 0.4 nozzle", "inherits": "fdm_bbl_3dp_001_common",
        "include": include})
    with pytest.raises(SliceError, match="no machine preset named|not a preset name|include"):
        fab_slice.resolve_preset("machine", "Bambu Lab P2S 0.4 nozzle")


@pytest.mark.parametrize("include", ["template", "Bambu Lab P2S 0.4 nozzle"])
def test_an_include_with_a_parent_or_include_of_its_own_is_an_error(profiles, include):
    write_json(profiles / "machine" / "t.json", {
        "name": "template", "inherits": "fdm_machine_common"})
    write_json(profiles / "machine" / "P2S.json", {
        "name": "Bambu Lab P2S 0.4 nozzle", "include": [include]})
    with pytest.raises(SliceError, match="include"):
        fab_slice.resolve_preset("machine", "Bambu Lab P2S 0.4 nozzle")


@pytest.mark.skipif(not (Path(fab_slice.DEFAULT_APP) / "Contents/Resources/profiles/BBL").is_dir(),
                    reason="needs the presets of an installed Bambu Studio; it is never started")
@pytest.mark.parametrize("printer", ["P2S", "H3C"])
def test_the_installed_printer_presets_load_their_real_start_gcode(monkeypatch, printer):
    monkeypatch.setenv("CTA_BAMBU_PROFILES",
                       str(Path(fab_slice.DEFAULT_APP) / "Contents/Resources/profiles/BBL"))
    machine = fab_slice.resolve_preset("machine", f"Bambu Lab {printer} 0.4 nozzle")
    assert "M620" in machine["machine_start_gcode"]  # loads the first filament from the AMS


def test_resolve_follows_inherits(profiles):
    machine = fab_slice.resolve_preset("machine", "Bambu Lab P2S 0.4 nozzle")
    assert "inherits" not in machine
    assert machine["name"] == "Bambu Lab P2S 0.4 nozzle"
    assert machine["machine_start_gcode"] == "; common start"
    assert machine["retraction_length"] == ["0.8"]
    assert machine["printer_model"] == "Bambu Lab P2S"
    process = fab_slice.resolve_preset("process", "0.16mm Standard @BBL P2S")
    assert process["layer_height"] == "0.16"  # child overrides parent
    assert process["wall_loops"] == "2"


def test_resolve_loop_errors(profiles):
    write_json(profiles / "process" / "a.json", {"name": "loop a", "inherits": "loop b"})
    write_json(profiles / "process" / "b.json", {"name": "loop b", "inherits": "loop a"})
    with pytest.raises(SliceError, match="preset inherit loop at loop"):
        fab_slice.resolve_preset("process", "loop a")


def test_unknown_preset_errors(profiles):
    with pytest.raises(SliceError, match="no process preset named nope"):
        fab_slice.resolve_preset("process", "nope")


def test_user_preset_wins(profiles, tmp_path):
    user = tmp_path / "user"
    write_json(user / "process" / "mine.json", {
        "name": "0.20mm Standard @BBL P2S", "inherits": "fdm_process_common",
        "wall_loops": "5"})
    assert fab_slice.user_preset_dirs() == [user]
    assert fab_slice.resolve_preset("process", "0.20mm Standard @BBL P2S")["wall_loops"] == "5"


def test_preset_name_never_a_path(profiles, tmp_path):
    write_json(tmp_path / "x.json", {"name": "../../x"})
    for name in ("../../x", "/etc/x", ".hidden", "a\\b", "a\x00b"):
        with pytest.raises(SliceError):
            fab_slice.resolve_preset("process", name)


# --- reading a project ----------------------------------------------------------------------

def test_read_project_model_only_is_none(tmp_path):
    path = build_3mf(tmp_path / "m.3mf")
    assert fab_slice.read_project(path) is None


def test_read_project_lists_changed_keys(tmp_path):
    path = build_3mf(tmp_path / "p.3mf", project_settings())
    project = fab_slice.read_project(path)
    assert project["changed"] == ["sparse_infill_density", "sparse_infill_pattern"]
    assert project["objects"] == [{"id": 1, "name": "Cube"}]
    assert project["plates"] == 1
    assert project["printer"] == "P2S"
    assert project["process"] == "0.20mm Standard @BBL P2S"
    assert project["custom_gcode"] == [] and project["ranges"] is False
    assert project["settings"]["sparse_infill_density"] == "8%"


def test_read_project_accepts_plate_gcode_file_metadata(tmp_path):
    plate = ('<config><object id="1"><metadata key="name" value="Cube"/></object><plate>'
             '<metadata key="gcode_file" value="%s"/></plate></config>')
    for value in ("Metadata/plate_1.gcode", ""):
        path = build_3mf(tmp_path / "p.3mf", project_settings(), model_settings=plate % value)
        assert fab_slice.read_project(path)["plates"] == 1
    for value in ("G28", "Metadata/x/plate_1.gcode", "elsewhere.gcode"):
        path = build_3mf(tmp_path / "q.3mf", project_settings(), model_settings=plate % value)
        with pytest.raises(fab_slice.SliceError, match="gcode_file"):
            fab_slice.read_project(path)


def test_read_project_printer_variants(tmp_path):
    h3c = build_3mf(tmp_path / "h.3mf", project_settings(printer_model="Bambu Lab H3C"))
    a1 = build_3mf(tmp_path / "a.3mf", project_settings(printer_model="Bambu Lab A1 mini"))
    assert fab_slice.read_project(h3c)["printer"] == "H3C"
    assert fab_slice.read_project(a1)["printer"] is None


def test_read_project_caps(tmp_path):
    big = b" " * (16 * 1024 * 1024 + 1)
    path = build_3mf(tmp_path / "big.3mf", model_settings=None,
                     raw=[("Metadata/project_settings.config", big)])
    with pytest.raises(SliceError, match="Metadata/project_settings.config is too large"):
        fab_slice.read_project(path)


def test_read_project_triangle_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(fab_slice, "MAX_PROJECT_TRIANGLES", 3)
    tri = "<triangle v1='0' v2='1' v3='2'/>"
    model = f"<model><resources><object id='1'><mesh><triangles>{tri * 4}</triangles></mesh>" \
            "</object></resources></model>"
    path = build_3mf(tmp_path / "t.3mf", project_settings(),
                     model=model.encode())
    with pytest.raises(SliceError, match="too large to read"):
        fab_slice.read_project(path)


def test_duplicate_or_traversal_entry_refused(tmp_path):
    cfg = json.dumps(project_settings()).encode()
    cases = {
        "dup": [("Metadata/project_settings.config", cfg),
                ("Metadata/project_settings.config", cfg)],
        "trav": [("../x", b"x")],
        "case": [("Metadata/project_settings.config", cfg),
                 ("metadata/Project_Settings.config", cfg)],
        "abs": [("/abs/x", b"x")],
        "back": [("a\\b", b"x")],
    }
    for label, raw in cases.items():
        path = build_3mf(tmp_path / f"{label}.3mf", model_settings=None, raw=raw)
        with pytest.raises(SliceError):
            fab_slice.read_project(path)


def test_doctype_refused(tmp_path):
    bad = '<!DOCTYPE config [<!ENTITY a "b">]><config/>'
    path = build_3mf(tmp_path / "d.3mf", project_settings(), model_settings=bad)
    with pytest.raises(SliceError, match="DOCTYPE|ENTITY"):
        fab_slice.read_project(path)


def test_project_post_process_refused_before_slicer(tmp_path):
    path = build_3mf(tmp_path / "pp.3mf", project_settings(post_process=["rm -rf ~"]))
    with pytest.raises(SliceError, match="post_process"):
        fab_slice.read_project(path)


def test_model_settings_forbidden_key_refused(tmp_path):
    bad = ('<config><object id="1"><metadata key="name" value="Cube"/>'
           '<metadata key="machine_start_gcode" value="G28"/></object></config>')
    path = build_3mf(tmp_path / "m.3mf", project_settings(), model_settings=bad)
    with pytest.raises(SliceError, match="machine_start_gcode"):
        fab_slice.read_project(path)


def test_layer_ranges_forbidden_key_refused(tmp_path):
    bad = ('<objects><object id="1"><range min_z="0" max_z="1">'
           '<option opt_key="layer_height">0.08</option>'
           '<option opt_key="filament_start_gcode">G28</option></range></object></objects>')
    path = build_3mf(tmp_path / "r.3mf", project_settings(), ranges=bad)
    with pytest.raises(SliceError, match="filament_start_gcode"):
        fab_slice.read_project(path)
    ok = ('<objects><object id="1"><range min_z="0" max_z="1">'
          '<option opt_key="layer_height">0.08</option></range></object></objects>')
    path = build_3mf(tmp_path / "r2.3mf", project_settings(), ranges=ok)
    assert fab_slice.read_project(path)["ranges"] is True


def test_object_name_control_char_refused(tmp_path):
    for bad_name in ("Cu&#10;be", "Cu\u202ebe", "Cu\u2028be"):
        bad = (f'<config><object id="1"><metadata key="name" value="{bad_name}"/></object>'
               '</config>')
        path = build_3mf(tmp_path / "n.3mf", project_settings(), model_settings=bad)
        with pytest.raises(SliceError, match="control"):
            fab_slice.read_project(path)
    bad = '<config><plate><metadata key="plater_name" value="P&#10;1"/></plate></config>'
    path = build_3mf(tmp_path / "pn.3mf", project_settings(), model_settings=bad)
    with pytest.raises(SliceError, match="control"):
        fab_slice.read_project(path)


# --- custom per-layer G-code ----------------------------------------------------------------

MACHINE = {"machine_pause_gcode": "M400 U1"}


def read_custom(tmp_path, *layers):
    path = build_3mf(tmp_path / "c.3mf", project_settings(), custom=custom_xml(*layers))
    return fab_slice.read_project(path)


def test_custom_gcode_entry_refused(tmp_path):
    project = read_custom(tmp_path, layer(z="4.2", type="4"))
    assert project["custom_gcode"] == [{"z": 4.2, "type": "custom", "gcode": ""}]
    with pytest.raises(SliceError, match="4.2"):
        fab_slice.refuse_custom_gcode(project, MACHINE)
    project = read_custom(tmp_path, layer(z="1", type="3"))
    with pytest.raises(SliceError, match="1"):
        fab_slice.refuse_custom_gcode(project, MACHINE)


def test_pause_entry_allowed(tmp_path):
    project = read_custom(tmp_path, layer(z="0.8", type="1"), layer(z="2", type="0"),
                          layer(z="3", type="2", color="#00FF00"))
    assert [e["type"] for e in project["custom_gcode"]] == ["pause", "color_change",
                                                           "tool_change"]
    fab_slice.refuse_custom_gcode(project, MACHINE)


def test_pause_with_machine_pause_gcode_allowed(tmp_path):
    project = read_custom(tmp_path, layer(z="1", type="1", gcode="M400 U1"))
    fab_slice.refuse_custom_gcode(project, MACHINE)
    project = read_custom(tmp_path, layer(z="1", type="1", gcode=" M400 U1 "))
    fab_slice.refuse_custom_gcode(project, MACHINE)


def test_pause_with_other_gcode_refused(tmp_path):
    project = read_custom(tmp_path, layer(z="1", type="1", gcode="G28"))
    with pytest.raises(SliceError, match="1"):
        fab_slice.refuse_custom_gcode(project, MACHINE)
    # a machine with no pause G-code does not let a non-empty one through
    with pytest.raises(SliceError):
        fab_slice.refuse_custom_gcode(project, {})


def test_colour_change_with_gcode_refused(tmp_path):
    for type_ in ("0", "2"):
        project = read_custom(tmp_path, layer(z="5", type=type_, gcode="M400 U1"))
        with pytest.raises(SliceError, match="5"):
            fab_slice.refuse_custom_gcode(project, MACHINE)


def test_legacy_gcode_attr_is_custom(tmp_path):
    project = read_custom(tmp_path, layer(z="3", type=None, gcode="M600"))
    assert project["custom_gcode"][0]["type"] == "custom"
    with pytest.raises(SliceError, match="3"):
        fab_slice.refuse_custom_gcode(project, MACHINE)
    project = read_custom(tmp_path, layer(z="3", type="9"))
    with pytest.raises(SliceError):
        fab_slice.refuse_custom_gcode(project, MACHINE)


def test_pause_extra_newline_refused(tmp_path):
    project = read_custom(tmp_path, layer(z="6", type="1", extra="hi&#10;G1 Z-20"))
    assert project["custom_gcode"][0]["type"] == "custom"
    with pytest.raises(SliceError, match="6"):
        fab_slice.refuse_custom_gcode(project, MACHINE)


def test_colour_attr_injection_refused(tmp_path):
    for colour in ("#12345&#10;G28", "red", "#12345", "#GGGGGG", "#1234567"):
        project = read_custom(tmp_path, layer(z="7", type="0", color=colour))
        with pytest.raises(SliceError, match="7"):
            fab_slice.refuse_custom_gcode(project, MACHINE)
    project = read_custom(tmp_path, layer(z="7", type="0", color="#F72323FF"))
    fab_slice.refuse_custom_gcode(project, MACHINE)


def test_model_only_with_custom_entry_refused(tmp_path):
    path = build_3mf(tmp_path / "mo.3mf", custom=custom_xml(layer(z="4.2", type="4")))
    with pytest.raises(SliceError, match="4.2"):
        fab_slice.read_project(path)


# --- retarget -------------------------------------------------------------------------------

def make_project(tmp_path, name="p.3mf", **over):
    return fab_slice.read_project(build_3mf(tmp_path / name, project_settings(**over)))


def test_retarget_keeps_designer_changes(profiles, tmp_path):
    project = make_project(tmp_path)
    out = fab_slice.retarget(project, "P2S", "0.24mm Standard @BBL P2S")
    assert out["process"]["layer_height"] == "0.24"
    assert out["process"]["sparse_infill_density"] == "8%"
    assert out["process"]["sparse_infill_pattern"] == "gyroid"
    assert out["kept"] == {"sparse_infill_density": "8%", "sparse_infill_pattern": "gyroid"}
    assert out["machine"]["name"] == "Bambu Lab P2S 0.4 nozzle"
    assert out["dropped"] == [] and out["substituted"] == []


VARIANTS = ["Direct Drive Standard", "Direct Drive High Flow", "Direct Drive TPU High Flow"]


def with_variants(profiles):
    """Give the P2S filament three values per setting through an include, as the real ones do."""
    write_json(profiles / "filament" / "template.json", {
        "name": "template", "filament_extruder_variant": VARIANTS,
        "filament_retraction_length": ["nil"] * 3, "nozzle_temperature": ["1", "1", "1"]})
    write_json(profiles / "filament" / "basic-P2S.json", {
        "name": "Bambu PLA Basic @BBL P2S", "inherits": "fdm_filament_common",
        "include": ["template"], "nozzle_temperature": ["220", "220", "220"]})


def test_a_filament_include_gives_its_values_under_the_presets_own(profiles):
    with_variants(profiles)
    flat = fab_slice.resolve_preset("filament", "Bambu PLA Basic @BBL P2S")
    assert flat["filament_retraction_length"] == ["nil"] * 3
    assert flat["nozzle_temperature"] == ["220"] * 3 and flat["filament_type"] == ["PLA"]


@pytest.mark.parametrize("values, variants, wanted", [
    (["1.1", "1.2", "1.3", "2.1", "2.2", "2.3"], VARIANTS * 2, ["2.1", "2.2", "2.3"]),
    (["1.1", "1.2", "2.1", "2.2"], [VARIANTS[1], VARIANTS[0]] * 2, ["2.2", "2.1", "2.1"]),
    (["1", "2"], ["Direct Drive Standard"] * 2, ["2", "2", "2"]),
    (["1", "2"], None, ["2", "2", "2"])])
def test_a_kept_filament_setting_is_the_filaments_own(profiles, tmp_path, values, variants,
                                                      wanted):
    with_variants(profiles)
    over = {} if variants is None else {"filament_extruder_variant": variants}
    project = make_project(
        tmp_path, filament_settings_id=["Bambu PLA Basic @BBL P2S"] * 2,
        filament_type=["PLA"] * 2, filament_colour=["#111111", "#222222"],
        filament_retraction_length=values,
        different_settings_to_system=["", "", "filament_retraction_length", ""], **over)
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["filaments"][0]["filament_retraction_length"] == ["nil"] * 3
    assert out["filaments"][1]["filament_retraction_length"] == wanted
    assert out["kept"] == {"filament_retraction_length@2": wanted}


@pytest.mark.parametrize("i, wanted", [(1, ["1a", "1b", "1c"]), (2, ["2a", "2a", "2a"])])
def test_filaments_with_unlike_variant_counts_keep_their_own_values(profiles, tmp_path, i,
                                                                    wanted):
    with_variants(profiles)
    diffs = ["", "", "", ""]
    diffs[i] = "filament_retraction_length"
    project = make_project(
        tmp_path, filament_settings_id=["Bambu PLA Basic @BBL P2S"] * 2,
        filament_type=["PLA"] * 2, filament_colour=["#111111", "#222222"],
        filament_retraction_length=["1a", "1b", "1c", "2a"],
        filament_self_index=["1", "1", "1", "2"],
        filament_extruder_variant=[*VARIANTS, VARIANTS[0]], different_settings_to_system=diffs)
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["filaments"][i - 1]["filament_retraction_length"] == wanted


def test_a_project_cannot_change_the_variants_of_a_preset(profiles, tmp_path):
    with_variants(profiles)
    project = make_project(
        tmp_path, filament_settings_id=["Bambu PLA Basic @BBL P2S"], filament_type=["PLA"],
        filament_colour=["#111111"], filament_extruder_variant=["x"],
        different_settings_to_system=["", "filament_extruder_variant", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["filaments"][0]["filament_extruder_variant"] == VARIANTS
    assert out["dropped"] == ["filament_extruder_variant"]


def test_retarget_drops_gcode_keys(profiles, tmp_path):
    evil = "G1 Z-50 ; evil"
    project = make_project(
        tmp_path, machine_start_gcode=evil, filament_end_gcode=evil,
        different_settings_to_system=["sparse_infill_density;filament_end_gcode", "",
                                      "machine_start_gcode"])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert "machine_start_gcode" in out["dropped"] and "filament_end_gcode" in out["dropped"]
    assert evil not in json.dumps(out)
    assert out["machine"]["machine_start_gcode"] == "; common start"


def test_retarget_substitutes_missing_filament(profiles, tmp_path):
    project = make_project(
        tmp_path, filament_settings_id=["Bambu PLA Matte @BBL H3C"], filament_type=["PLA"],
        different_settings_to_system=["", "", ""])
    out = fab_slice.retarget(project, "H3C", "0.20mm Standard @BBL H3C")
    assert out["filaments"][0]["name"] == "Generic PLA @BBL H3C"
    assert out["substituted"] == [{"from": "Bambu PLA Matte @BBL H3C",
                                   "to": "Generic PLA @BBL H3C"}]
    # a name that exists for the printer is mapped, not substituted
    project = make_project(
        tmp_path, "m.3mf", filament_settings_id=["Bambu PLA Matte @BBL A1M"],
        different_settings_to_system=["", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["filaments"][0]["name"] == "Bambu PLA Matte @BBL P2S"
    assert out["substituted"] == []


def test_retarget_keeps_colours(profiles, tmp_path):
    project = make_project(
        tmp_path, filament_settings_id=["Bambu PLA Basic @BBL P2S", "Generic PLA @BBL P2S"],
        filament_colour=["#F72323", "#000000FF"], filament_type=["PLA", "PLA"],
        different_settings_to_system=["", "", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert [f["filament_colour"] for f in out["filaments"]] == [["#F72323"], ["#000000FF"]]
    project = make_project(tmp_path, "bad.3mf", filament_colour=["red;evil"],
                           different_settings_to_system=["", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["filaments"][0]["filament_colour"] == ["#FFFFFF"]  # preset's own


def test_retarget_drops_post_process_and_forbidden(profiles, tmp_path):
    keys = ["post_process", "filename_format", "print_host", "bed_custom_texture"]
    project = make_project(
        tmp_path, filename_format="x", print_host="1.2.3.4", bed_custom_texture="t.png",
        different_settings_to_system=[";".join(keys), "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert set(keys) <= set(out["dropped"])
    assert out["kept"] == {}
    assert out["process"]["filename_format"] == "{input_filename_base}.gcode"  # the preset's
    assert "print_host" not in out["process"]


def test_retarget_allowlist(profiles, tmp_path):
    project = make_project(
        tmp_path, brand_new_key="1", different_settings_to_system=["brand_new_key", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["dropped"] == ["brand_new_key"]
    assert "brand_new_key" not in out["process"] and out["kept"] == {}


def test_retarget_model_only_needs_filaments(profiles):
    with pytest.raises(SliceError, match="no filament"):
        fab_slice.retarget(None, "H3C", "0.20mm Standard @BBL H3C")
    out = fab_slice.retarget(None, "H3C", "0.20mm Standard @BBL H3C",
                             ["Bambu PLA Basic @BBL H3C"])
    assert out["machine"]["name"] == "Bambu Lab H3C 0.4 nozzle"
    assert [f["name"] for f in out["filaments"]] == ["Bambu PLA Basic @BBL H3C"]
    assert out["kept"] == {} and out["dropped"] == [] and out["substituted"] == []
    out = fab_slice.retarget(None, "P2S", "0.20mm Standard @BBL P2S",
                             ["Generic PETG @BBL P2S"])
    assert [f["name"] for f in out["filaments"]] == ["Generic PETG @BBL P2S"]


def test_baseline_foreign_printer_uses_chosen(profiles, tmp_path):
    project = make_project(
        tmp_path, printer_model="Bambu Lab A1 mini", print_settings_id="0.20mm Standard @BBL A1M",
        filament_settings_id=["Bambu PLA Basic @BBL A1M"])
    assert project["printer"] is None
    printer = fab_slice.baseline_printer(project, "H3C")
    assert printer == "H3C"
    assert fab_slice.baseline_printer(make_project(tmp_path, "own.3mf"), "H3C") == "P2S"
    assert fab_slice.baseline_printer(None, "H3C") == "H3C"
    out = fab_slice.retarget(project, printer, "0.20mm Standard @BBL H3C")
    assert out["machine"]["name"] == "Bambu Lab H3C 0.4 nozzle"
    assert out["kept"]["sparse_infill_pattern"] == "gyroid"
    assert out["filaments"][0]["name"] == "Bambu PLA Basic @BBL H3C"


# --- the seeded rows on a real process preset --------------------------------------------

@pytest.fixture
def base_process(profiles):
    return fab_slice.resolve_preset("process", "0.20mm Standard @BBL P2S")


def run_seed(process, tokens, *, kept=(), keep_designer=False):
    import fab
    import fab_db
    conn = fab_db.connect()
    try:
        facts, conds = fab._fact_rows(conn)
    finally:
        conn.close()
    project = {"settings": {"nozzle_diameter": ["0.4"], "filament_type": ["PLA"],
                            "filament_settings_id": ["Bambu PLA Basic @BBL P2S"]}, "objects": []}
    ctx = fab_slice.job_context(project, "Vulcan", set(tokens), set())
    matched, skipped = fab_slice.match_facts(facts, conds, ctx)
    chosen = fab_slice.slice_winners(matched, conds)
    out, applied, more = fab_slice.apply_facts(
        process, chosen, kept=list(kept), keep_designer=keep_designer, tokens=set(tokens))
    return out, {e["key"]: e for e in applied}, skipped + more


def test_seed_decorative_quality(base_process):
    out, by_key, _ = run_seed(base_process, {"quality", "decorative"})
    assert (out["wall_loops"], out["sparse_infill_pattern"], out["sparse_infill_density"]) == (
        "2", "gyroid", "15%")
    assert all(by_key[k]["reason"] and by_key[k]["source"].startswith("fact #")
               for k in ("wall_loops", "sparse_infill_pattern", "sparse_infill_density"))
    assert base_process["sparse_infill_pattern"] == "crosshatch"  # input untouched


def test_seed_load_bearing_never_lowers(base_process):
    base_process["wall_loops"], base_process["sparse_infill_density"] = "6", "40%"
    out, by_key, _ = run_seed(base_process, {"balanced", "load_bearing"})
    assert out["wall_loops"] == "6" and out["sparse_infill_density"] == "40%"
    assert "wall_loops" not in by_key
    base_process["wall_loops"], base_process["sparse_infill_density"] = "2", "15%"
    out, by_key, _ = run_seed(base_process, {"balanced", "load_bearing"})
    assert (out["wall_loops"], out["sparse_infill_density"]) == ("4", "25%")
    assert by_key["wall_loops"]["reason"]


def test_seed_quality_slows_outer_wall_only(base_process):
    out, by_key, _ = run_seed(base_process, {"quality"})
    assert out["outer_wall_speed"] == ["160", "160", "160"]
    assert out["inner_wall_speed"] == ["300", "300", "300"]
    out, by_key, _ = run_seed(base_process, {"speed"})
    assert out["outer_wall_speed"] == ["200", "200", "200"] and "outer_wall_speed" not in by_key


def test_seed_figure_gets_tree_supports(base_process):
    out, by_key, _ = run_seed(base_process, {"balanced", "figure"})
    assert (out["enable_support"], out["support_type"], out["support_on_build_plate_only"]) == (
        "1", "tree(auto)", "1")
    assert all(by_key[k]["reason"] for k in ("enable_support", "support_type"))
    out, by_key, _ = run_seed(base_process, {"balanced"})
    assert out["enable_support"] == "0" and "enable_support" not in by_key


def test_seed_keeps_designer_supports_without_figure(base_process):
    base_process["enable_support"] = "1"
    out, _, _ = run_seed(base_process, {"balanced"}, kept=["enable_support"])
    assert out["enable_support"] == "1"


def test_seed_never_adds_a_key_the_preset_lacks(base_process):
    del base_process["support_type"]
    out, by_key, _ = run_seed(base_process, {"balanced", "figure"})
    assert "support_type" not in out and "support_type" not in by_key


def test_seed_ironing_stays_off(base_process):
    out, _, _ = run_seed(base_process, {"quality", "visible_top"})
    assert out["ironing_type"] == "no ironing"


# --- namespaces and entry-name case (review round 1, H1) ------------------------------------

def test_namespaced_custom_entry_refused(tmp_path):
    xml = custom_xml(layer(z="4.2", type="4")).replace(
        "<custom_gcodes_per_layer>", '<custom_gcodes_per_layer xmlns="urn:x">', 1)
    path = build_3mf(tmp_path / "ns.3mf", project_settings(), custom=xml)
    project = fab_slice.read_project(path)
    with pytest.raises(SliceError, match="4.2"):
        fab_slice.refuse_custom_gcode(project, MACHINE)


def test_namespaced_model_settings_forbidden_key_refused(tmp_path):
    bad = ('<config xmlns="urn:x"><object id="1"><metadata key="name" value="Cube"/>'
           '<metadata key="machine_start_gcode" value="G28"/></object></config>')
    path = build_3mf(tmp_path / "nm.3mf", project_settings(), model_settings=bad)
    with pytest.raises(SliceError, match="machine_start_gcode"):
        fab_slice.read_project(path)


def test_namespaced_ranges_forbidden_key_refused(tmp_path):
    bad = ('<objects xmlns="urn:x"><object id="1"><range min_z="0" max_z="1">'
           '<option opt_key="filament_start_gcode">G28</option></range></object></objects>')
    path = build_3mf(tmp_path / "nr.3mf", project_settings(), ranges=bad)
    with pytest.raises(SliceError, match="filament_start_gcode"):
        fab_slice.read_project(path)


def test_case_variant_metadata_names_are_found(tmp_path):
    custom = custom_xml(layer(z="4.2", type="4"))
    path = build_3mf(tmp_path / "cv.3mf", project_settings(), model_settings=None,
                     raw=[("Metadata/Custom_Gcode_Per_Layer.xml", custom.encode())])
    project = fab_slice.read_project(path)
    with pytest.raises(SliceError, match="4.2"):
        fab_slice.refuse_custom_gcode(project, MACHINE)
    bad = ('<config><object id="1"><metadata key="machine_start_gcode" value="G28"/>'
           '</object></config>')
    path = build_3mf(tmp_path / "cv2.3mf", project_settings(), model_settings=None,
                     raw=[("Metadata/Model_Settings.config", bad.encode())])
    with pytest.raises(SliceError, match="machine_start_gcode"):
        fab_slice.read_project(path)


def test_case_variant_project_settings_post_process_refused(tmp_path):
    cfg = json.dumps(project_settings(post_process=["rm -rf ~"])).encode()
    path = build_3mf(tmp_path / "cp.3mf", model_settings=None,
                     raw=[("Metadata/Project_Settings.config", cfg)])
    with pytest.raises(SliceError, match="post_process"):
        fab_slice.read_project(path)


def test_case_variant_ranges_reported(tmp_path):
    ok = ('<objects><object id="1"><range min_z="0" max_z="1">'
          '<option opt_key="layer_height">0.08</option></range></object></objects>')
    path = build_3mf(tmp_path / "cr.3mf", project_settings(), model_settings=None,
                     raw=[("Metadata/Layer_Config_Ranges.xml", ok.encode())])
    assert fab_slice.read_project(path)["ranges"] is True


# --- list-valued settings (review round 1, H2) ----------------------------------------------





# --- bed and brim defaults on real preset shapes (review round 1, M1) -----------------------

def test_process_fixture_has_the_real_shape(base_process):
    assert "curr_bed_type" not in base_process and "brim_type" not in base_process






def test_retarget_keeps_designer_brim_the_preset_lacks(profiles, tmp_path):
    project = make_project(tmp_path, brim_type="outer_only", different_settings_to_system=[
        "sparse_infill_density;brim_type", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert out["process"]["brim_type"] == "outer_only"
    assert out["kept"]["brim_type"] == "outer_only" and "brim_type" not in out["dropped"]


def test_retarget_drops_an_unknown_brim_value(profiles, tmp_path):
    project = make_project(tmp_path, brim_type="G28", different_settings_to_system=[
        "sparse_infill_density;brim_type", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.20mm Standard @BBL P2S")
    assert "brim_type" not in out["process"] and "brim_type" in out["dropped"]






# --- untrusted key names are cleaned (review round 1, M3) ------------------------------------

def test_dropped_and_kept_names_are_cleaned_and_capped(profiles, tmp_path):
    bad = "evil\u202ekey" + "x" * 200
    project = make_project(tmp_path, **{bad: "1"}, different_settings_to_system=[
        f"sparse_infill_density;{bad}", "", ""])
    out = fab_slice.retarget(project, "P2S", "0.24mm Standard @BBL P2S")
    (name,) = out["dropped"]
    assert "\u202e" not in name and name.startswith("evilkey") and len(name) <= 80
    project = make_project(tmp_path, sparse_infill_density="8\u202e%" + "9" * 300)
    out = fab_slice.retarget(project, "P2S", "0.24mm Standard @BBL P2S")
    value = out["kept"]["sparse_infill_density"]
    assert "\u202e" not in value and len(value) <= 200
    # the slicer still gets the designer's exact value
    assert out["process"]["sparse_infill_density"].startswith("8\u202e%")

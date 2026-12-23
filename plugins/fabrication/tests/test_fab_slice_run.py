import json
import math
import os
import plistlib
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

import fab_mesh
import fab_slice
from fab_slice import SliceError
from test_fab_slice_presets import build_3mf, project_settings

TESTED = "02.09.02.65"

STUB = '''#!%(python)s
import json, os, sys, time, zipfile

argv = sys.argv[1:]
def after(flag):
    return argv[argv.index(flag) + 1]

outdir = after("--outputdir")
datadir = after("--datadir")
home = os.environ.get("CFFIXED_USER_HOME", "")
with open(os.environ["STUB_ARGV_FILE"], "w") as fh:
    json.dump({"home": home, "home_exists": os.path.isdir(home),
               "home_mode": os.stat(home).st_mode & 0o777 if os.path.isdir(home) else None,
               "home_entries": sorted(os.listdir(home)) if os.path.isdir(home) else [],
               "argv": sys.argv, "datadir_exists": os.path.isdir(datadir),
               "datadir_mode": os.stat(datadir).st_mode & 0o777 if os.path.isdir(datadir) else None,
               "datadir_entries": sorted(os.listdir(datadir)) if os.path.isdir(datadir) else []},
              fh)
mode = os.environ.get("STUB_MODE", "ok")
if mode == "sleep":
    time.sleep(30)
if mode == "fail":
    json.dump({"error_string": os.environ.get("STUB_ERROR", "Failed exporting 3mf files."),
               "return_code": 243}, open(os.path.join(outdir, "result.json"), "w"))
    sys.exit(243)
if mode == "noresult":
    print("something broke")
    sys.exit(1)
bare = after("--export-3mf")
if "/" in bare:
    print("Unable to open the file " + bare + ".tmp")
    sys.exit(243)
result = {"error_string": "Success.", "return_code": 0, "layer_height": 0.16,
          "plate_index": 0, "sliced_plates": [{
    "id": 1, "total_predication": 49116.0, "main_predication": 30000.0,
    "filament_change_times": 2, "layer_filament_change": 0,
    "warning_message": os.environ.get("STUB_WARNING", ""),
    "feature_type_times": {"Flush": 3151.0, "Prime tower": 8149.8, "Support": 2949.5,
                           "Support interface": 301.3, "Support transition": 456.4,
                           "Outer wall": 10115.3},
    "filaments": [{"id": 1, "filament_id": "GFA00", "main_used_g": 63.7, "total_used_g": 96.89},
                  {"id": 2, "filament_id": "GFG00", "main_used_g": 50.0, "total_used_g": 79.63}],
    "objects": [{"id": 9, "name": "Assembly", "bbox": {}}]}]}
with open(os.path.join(outdir, "result.json"), "w") as fh:
    json.dump(result, fh)
with open(os.path.join(outdir, "plate_1.gcode"), "w") as fh:
    fh.write("; HEADER_BLOCK_START\\n; total layer number: 504\\n; HEADER_BLOCK_END\\nG1 X1\\n")
slice_info = ('<?xml version="1.0" encoding="UTF-8"?><config><plate>'
              '<metadata key="index" value="1"/><metadata key="prediction" value="49116"/>'
              '<metadata key="weight" value="176.52"/><metadata key="support_used" value="true"/>'
              '<metadata key="outside" value="false"/>'
              '<filament id="1" type="PLA" color="#000000FF" used_g="96.89"/>'
              '<layer_filament_lists><layer_filament_list filament_list="0 1 3" '
              'layer_ranges="0 0,3 3"/></layer_filament_lists></plate></config>')
project = {"printer_settings_id": "Bambu Lab P2S 0.4 nozzle" + os.environ.get("STUB_SUFFIX", ""),
           "print_settings_id": "0.16mm Optimal @BBL P2S",
           "filament_type": ["PLA", "PETG"], "filament_colour": ["#000000", "red"],
           "gcode_add_line_number": "0", "gcode_comments": "0", "gcode_label_objects": "1",
           "gcode_flavor": "marlin"}
plate_meta = ('<config><plate><metadata key="plater_id" value="1"/>'
              '<metadata key="gcode_file" value="Metadata/plate_1.gcode"/></plate></config>')
with zipfile.ZipFile(os.path.join(outdir, bare), "w") as zf:
    zf.writestr("3D/3dmodel.model", '<model><resources><object id="1"/></resources>'
                '<build><item objectid="1"/></build></model>')
    zf.writestr("Metadata/slice_info.config", slice_info)
    zf.writestr("Metadata/project_settings.config", json.dumps(project))
    zf.writestr("Metadata/plate_1.gcode", "G1 X1\\n")
    zf.writestr("Metadata/model_settings.config",
                os.environ.get("STUB_MODEL_SETTINGS", plate_meta))
'''


class Slicer:
    def __init__(self, app, argv_file):
        self.app, self.argv_file = app, argv_file

    def recorded(self):
        return json.loads(self.argv_file.read_text())


def make_app(root, version=TESTED):
    app = root / "Fake.app"
    exe = app / "Contents" / "MacOS" / "BambuStudio"
    exe.parent.mkdir(parents=True)
    exe.write_text(STUB % {"python": sys.executable})
    exe.chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleShortVersionString": version}))
    return app


@pytest.fixture
def slicer(tmp_path, monkeypatch):
    app = make_app(tmp_path / "bin")
    argv_file = tmp_path / "argv.json"
    monkeypatch.setenv("CTA_BAMBU_STUDIO", str(app))
    monkeypatch.setenv("STUB_ARGV_FILE", str(argv_file))
    return Slicer(app, argv_file)


@pytest.fixture
def run(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    flat = {}
    for n in ("machine", "process", "filament-1", "filament-2"):
        (folder / f"{n}.json").write_text("{}")
        flat[n] = folder / f"{n}.json"
    model = build_3mf(tmp_path / "input.3mf")
    out = folder / "out"
    out.mkdir()
    return {"folder": folder, "flat": flat, "model": model, "out": out}


def go(run, bed="Textured PEI Plate", name="sliced.3mf"):
    flat = run["flat"]
    return fab_slice.run_slicer(
        run["model"], run["out"], settings=[flat["machine"], flat["process"]],
        filaments=[flat["filament-1"], flat["filament-2"]], bed=bed, name=name)


# --- run ------------------------------------------------------------------------------------

def test_argv_has_datadir_absolute_outdir_bare_name(slicer, run):
    go(run)
    rec = slicer.recorded()
    argv = rec["argv"]

    def after(flag):
        return argv[argv.index(flag) + 1]

    assert argv[0] == str(slicer.app / "Contents" / "MacOS" / "BambuStudio")
    datadir = after("--datadir")
    assert os.path.isabs(datadir) and datadir.startswith(str(run["folder"]))
    assert rec["datadir_exists"] and rec["datadir_mode"] == 0o700
    assert rec["datadir_entries"] == []  # fresh
    assert not os.path.exists(datadir)  # removed with the run
    assert after("--outputdir") == str(run["out"])
    assert after("--export-3mf") == "sliced.3mf"
    assert after("--slice") == "0"
    assert after("--curr-bed-type") == "Textured PEI Plate"
    assert argv[-1] == str(run["model"])
    assert after("--load-settings") == f"{run['flat']['machine']};{run['flat']['process']}"
    assert after("--load-filaments") == (
        f"{run['flat']['filament-1']};{run['flat']['filament-2']}")


def test_bed_omitted_when_none(slicer, run):
    go(run, bed=None)
    assert "--curr-bed-type" not in slicer.recorded()["argv"]


def test_datadir_is_fresh_each_run(slicer, run):
    stale = run["folder"] / "datadir"
    stale.mkdir()
    (stale / "old.txt").write_text("left over")
    go(run)
    assert slicer.recorded()["datadir_entries"] == []


def test_run_slicer_always_loads_settings(slicer, run):
    go(run)
    argv = slicer.recorded()["argv"]
    assert "--load-settings" in argv and "--load-filaments" in argv
    flat = run["flat"]
    for empty in ({"settings": [], "filaments": [flat["filament-1"]]},
                  {"settings": [flat["machine"]], "filaments": []}):
        with pytest.raises(SliceError, match="settings and filaments"):
            fab_slice.run_slicer(run["model"], run["out"], bed=None, name="x.3mf", **empty)


def test_name_must_be_bare(slicer, run):
    with pytest.raises(SliceError, match="bare file name"):
        go(run, name="../x.3mf")
    with pytest.raises(SliceError, match="bare file name"):
        go(run, name="sub/x.3mf")


MARKED = (b'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
          b'<metadata name="Application">BambuStudio-02.09.02.65</metadata>'
          b"<resources/><build/></model>")


def full_settings(**over):
    return {**project_settings(), "printable_area": ["0x0", "256x256"],
            "flush_volumes_matrix": ["0"], **over}


@pytest.mark.parametrize("change", ["missing", {}, {"printer_settings_id": ""},
                                    {"filament_colour": []}, {"filament_type": ["PLA", "PLA"]}])
def test_a_file_that_would_crash_the_slicer_never_reaches_it(slicer, run, change):
    settings = None if change == "missing" else change and full_settings(**change)
    build_3mf(run["model"], settings=settings, model=MARKED)
    with pytest.raises(SliceError, match="says Bambu Studio made it"):
        go(run)
    assert not slicer.argv_file.exists()


@pytest.mark.parametrize("change", [{"printable_area": None}, {"flush_volumes_matrix": None},
                                    {"flush_volumes_matrix": []},
                                    {"filament_colour": ["#111111", "#222222"],
                                     "filament_type": ["PLA"] * 2,
                                     "filament_settings_id": ["a", "b"],
                                     "flush_volumes_matrix": ["0"] * 3}])
def test_a_marked_file_without_the_bed_or_purge_table_is_refused(slicer, run, change):
    build_3mf(run["model"], settings=full_settings(**change), model=MARKED)
    with pytest.raises(SliceError, match="says Bambu Studio made it"):
        go(run)
    assert not slicer.argv_file.exists()


@pytest.mark.parametrize("entry, model", [
    ("3D/3dmodel.model", b'<model><resources/><build/>'
                         b'<metadata name="Application">BambuStudio-02.09</metadata></model>'),
    ("3D/other.model", MARKED)])
def test_the_mark_is_found_anywhere_in_any_model_file(slicer, run, entry, model):
    with zipfile.ZipFile(run["model"], "w") as zf:
        zf.writestr("3D/3dmodel.model", b"<model/>") if entry != "3D/3dmodel.model" else None
        zf.writestr(entry, model)
    with pytest.raises(SliceError, match="says Bambu Studio made it"):
        go(run)
    assert not slicer.argv_file.exists()


@pytest.mark.parametrize("settings, model", [
    (full_settings(), MARKED), (None, MARKED.replace(b"BambuStudio-", b"Other-")),
    ({"filament_colour": ["#112233"]}, b"<model/>")])
def test_a_file_the_slicer_can_read_is_sliced(slicer, run, settings, model):
    build_3mf(run["model"], settings=settings, model=model)
    go(run)
    assert slicer.argv_file.exists()


def test_the_crash_check_has_one_size_limit_for_all_model_files(slicer, run, monkeypatch):
    monkeypatch.setattr(fab_slice, "MAX_MODELS_TOTAL", 1500)
    with zipfile.ZipFile(run["model"], "w") as zf:
        for name in ("3D/a.MODEL", "3D/b.MODEL"):
            zf.writestr(name, b"<model>" + b" " * 1000 + b"</model>")
    with pytest.raises(SliceError, match="too large"):
        go(run)
    assert not slicer.argv_file.exists()


def test_a_3mf_that_is_not_a_zip_never_reaches_the_slicer(slicer, run):
    run["model"].write_bytes(b"x")
    with pytest.raises(SliceError, match="not a readable 3MF"):
        go(run)
    assert not slicer.argv_file.exists()


def test_semicolon_in_path_refused(slicer, run, tmp_path):
    odd = tmp_path / "a;b.json"
    odd.write_text("{}")
    with pytest.raises(SliceError, match="semicolon"):
        fab_slice.run_slicer(run["model"], run["out"], settings=[odd, run["flat"]["process"]],
                             filaments=[run["flat"]["filament-1"]], bed=None, name="x.3mf")


def test_parse_result_reads_times_grams_layers(slicer, run):
    result = go(run)
    assert result["source"] == "slicer"
    assert result["output"] == str(run["out"] / "sliced.3mf")
    (plate,) = result["plates"]
    assert plate["seconds"] == 49116
    assert plate["grams"] == [96.89, 79.63]
    assert plate["layers"] == 504
    assert plate["filament_changes"] == 2
    assert plate["flush_seconds"] == pytest.approx(3151.0)
    assert plate["tower_seconds"] == pytest.approx(8149.8)
    assert plate["support_seconds"] == pytest.approx(2949.5 + 301.3 + 456.4)
    assert plate["support_used"] is True and plate["outside"] is False
    assert plate["warning"] == ""
    assert result["filament_types"] == ["PLA", "PETG"]
    assert result["filament_colours"] == ["#000000", None]  # strict colours only
    assert result["printer_settings_id"] == "Bambu Lab P2S 0.4 nozzle"
    assert result["print_settings_id"] == "0.16mm Optimal @BBL P2S"
    assert result["warnings"] == []


def test_parse_result_matches_run(slicer, run):
    go(run)
    assert fab_slice.parse_result(run["out"], "sliced.3mf")["plates"][0]["seconds"] == 49116


def test_failure_raises_with_error_string(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "fail")
    with pytest.raises(SliceError, match="Failed exporting 3mf files"):
        go(run)


def test_failure_without_result_json_raises(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "noresult")
    with pytest.raises(SliceError, match="exit 1"):
        go(run)


def test_success_with_error_string_not_success_raises(slicer, run, monkeypatch):
    go(run)
    path = run["out"] / "result.json"
    data = json.loads(path.read_text())
    data["error_string"] = "Slicing failed."
    path.write_text(json.dumps(data))
    with pytest.raises(SliceError, match="Slicing failed"):
        fab_slice.parse_result(run["out"], "sliced.3mf")


def test_missing_export_raises(slicer, run):
    go(run)
    (run["out"] / "sliced.3mf").unlink()
    with pytest.raises(SliceError, match="no exported 3MF"):
        fab_slice.parse_result(run["out"], "sliced.3mf")


def test_timeout_raises(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "sleep")
    monkeypatch.setattr(fab_slice, "TIMEOUT_S", 1)
    with pytest.raises(SliceError, match="slicer timed out after 1 s"):
        go(run)
    assert not (run["folder"] / "datadir").exists()


def test_log_file_written_in_outdir(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "noresult")
    with pytest.raises(SliceError):
        go(run)
    assert "something broke" in (run["out"] / "slicer.log").read_text()


def test_untested_version_warns(tmp_path, run, monkeypatch):
    app = make_app(tmp_path / "other", version="02.10.00.01")
    monkeypatch.setenv("CTA_BAMBU_STUDIO", str(app))
    monkeypatch.setenv("STUB_ARGV_FILE", str(tmp_path / "argv.json"))
    assert fab_slice.slicer_version() == "02.10.00.01"
    result = go(run)
    assert result["warnings"] == [
        "slicer version 02.10.00.01 is untested (tested: 02.09.02.65)"]


def test_slicer_version_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_BAMBU_STUDIO", str(tmp_path / "nope.app"))
    assert fab_slice.slicer_version() is None


def test_slicer_missing_raises(tmp_path, run, monkeypatch):
    monkeypatch.setenv("CTA_BAMBU_STUDIO", str(tmp_path / "nope.app"))
    with pytest.raises(SliceError, match="Bambu Studio is not installed"):
        go(run)


def test_error_string_cleaned(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "fail")
    monkeypatch.setenv("STUB_ERROR", "Failed\u202e exporting\x07 files")
    with pytest.raises(SliceError) as info:
        go(run)
    assert "\u202e" not in str(info.value) and "\x07" not in str(info.value)
    assert "Failed exporting files" in str(info.value)


def test_warning_and_ids_cleaned(slicer, run, monkeypatch):
    monkeypatch.setenv("STUB_WARNING", "careful\u202e now")
    monkeypatch.setenv("STUB_SUFFIX", "\u202e!")
    result = go(run)
    assert result["plates"][0]["warning"] == "careful now"
    assert result["printer_settings_id"] == "Bambu Lab P2S 0.4 nozzle!"


@pytest.mark.parametrize("mode", ["ok", "fail", "sleep"])
def test_each_run_gets_its_own_home(slicer, run, monkeypatch, mode):
    stale = run["folder"] / "home"
    stale.mkdir()
    (stale / "old.txt").write_text("left over")
    monkeypatch.setenv("STUB_MODE", mode)
    if mode == "sleep":
        monkeypatch.setattr(fab_slice, "TIMEOUT_S", 1)
    if mode == "ok":
        go(run)
    else:
        with pytest.raises(SliceError):
            go(run)
    rec = slicer.recorded()
    assert rec["home"] == str((run["folder"] / "home").resolve())
    assert not Path(rec["home"]).is_relative_to(Path.home())
    assert rec["home_exists"] and rec["home_mode"] == 0o700
    assert rec["home_entries"] == []  # fresh
    assert not os.path.exists(rec["home"])  # removed with the run


# --- propose_ranges -------------------------------------------------------------------------

def frustum(radius=10.0, slope_deg=20.0, steps=16):
    """A cone section whose side is `slope_deg` above horizontal, with a vertical box on top."""
    rise = (radius - 4.0) * math.tan(math.radians(slope_deg))
    verts, faces = [], []
    for z, r in ((0.0, radius), (rise, 4.0)):
        for i in range(steps):
            a = 2 * math.pi * i / steps
            verts.append((r * math.cos(a), r * math.sin(a), z))
    for i in range(steps):
        j = (i + 1) % steps
        faces += [(i, j, steps + j), (i, steps + j, steps + i)]
    return verts, faces, rise


def box_faces(verts, x0, x1, z0, z1):
    base = len(verts)
    for z in (z0, z1):
        verts += [(x0, x0, z), (x1, x0, z), (x1, x1, z), (x0, x1, z)]
    side = [(0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4),
            (3, 4, 7)]
    cap = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7)]
    return [tuple(base + i for i in f) for f in side + cap]


def write_part(path, with_cone=True):
    verts, faces = [], []
    rise = 0.0
    if with_cone:
        verts, faces, rise = frustum()
    faces += box_faces(verts, -3.0, 3.0, rise, rise + 10.0)
    fab_mesh.write_stl(path, fab_mesh.Mesh(verts, faces))
    return rise


def test_propose_ranges_thin_where_shallow(tmp_path):
    part = tmp_path / "part.stl"
    rise = write_part(part)
    ranges = fab_slice.propose_ranges(part, layer=0.12, base=0.2)
    assert len(ranges) == 1
    (band,) = ranges
    assert band["layer_height"] == 0.12
    assert band["min_z"] == pytest.approx(0.0, abs=0.01)
    assert band["max_z"] == pytest.approx(rise, abs=0.01)
    assert band["reason"]


def test_propose_ranges_none_for_vertical_box(tmp_path):
    part = tmp_path / "box.stl"
    write_part(part, with_cone=False)
    assert fab_slice.propose_ranges(part, layer=0.12, base=0.2) == []


def test_propose_ranges_none_when_layer_not_thinner(tmp_path):
    part = tmp_path / "part.stl"
    write_part(part)
    assert fab_slice.propose_ranges(part, layer=0.2, base=0.2) == []


def test_propose_ranges_merges_short_bands(tmp_path):
    # two thin slopes 0.4 mm apart in z become one band, and a 0.2 mm band grows to 1 mm
    verts = [(0, 0, 0), (10, 0, 0), (10, 10, 0.5)]
    faces = [(0, 1, 2)]
    verts += [(0, 0, 10.5), (10, 0, 10.5), (10, 10, 11.0)]
    faces += [(3, 4, 5)]
    path = tmp_path / "slopes.stl"
    fab_mesh.write_stl(path, fab_mesh.Mesh(verts, faces))
    ranges = fab_slice.propose_ranges(path, layer=0.12, base=0.2)
    assert [r["layer_height"] for r in ranges] == [0.12, 0.12]
    for band in ranges:
        assert band["max_z"] - band["min_z"] >= 1.0 - 1e-9
    assert ranges[0]["max_z"] <= ranges[1]["min_z"]


def test_propose_ranges_reads_3mf_objects(tmp_path):
    verts, faces, rise = frustum()
    faces += box_faces(verts, -3.0, 3.0, rise, rise + 10.0)
    vtx = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts)
    tri = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
    model = (f'<?xml version="1.0"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/'
             f'core/2015/02"><resources><object id="1" type="model"><mesh><vertices>{vtx}'
             f'</vertices><triangles>{tri}</triangles></mesh></object></resources>'
             f'<build><item objectid="1"/></build></model>').encode()
    path = build_3mf(tmp_path / "m.3mf", model=model)
    ranges = fab_slice.propose_ranges(path, layer=0.12, base=0.2)
    assert len(ranges) == 1 and ranges[0]["max_z"] == pytest.approx(rise, abs=0.01)


# --- write_ranges ---------------------------------------------------------------------------

TWO_OBJECTS = (
    '<config><object id="1"><metadata key="name" value="A"/></object>'
    '<object id="7"><metadata key="name" value="B"/></object>'
    '<plate><metadata key="plater_name" value="P"/></plate></config>')


def model_xml(build, resources=None):
    """A `3D/3dmodel.model` listing `resources` (default: `build`) and then the `build` items."""
    objects = "".join(f'<object id="{i}"/>' for i in resources or build)
    items = "".join(f'<item objectid="{i}"/>' for i in build)
    return (f'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            f'<resources>{objects}</resources><build>{items}</build></model>').encode()


TWO_MODEL = model_xml([1, 7])
BANDS = [{"min_z": 0.0, "max_z": 3.0, "layer_height": 0.12, "reason": "slope"},
         {"min_z": 5.0, "max_z": 9.5, "layer_height": 0.12, "reason": "slope"}]


def entry_names(path):
    with zipfile.ZipFile(path) as zf:
        return zf.namelist()


def test_write_ranges_copy_only(tmp_path):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS, model=TWO_MODEL)
    before = src.read_bytes()
    dst = fab_slice.write_ranges(src, tmp_path / "dst.3mf", BANDS)
    assert dst == tmp_path / "dst.3mf"
    assert src.read_bytes() == before
    with zipfile.ZipFile(dst) as zf, zipfile.ZipFile(src) as orig:
        root = ET.fromstring(zf.read("Metadata/layer_config_ranges.xml"))
        for name in orig.namelist():
            assert zf.read(name) == orig.read(name)
    objects = root.findall("object")
    assert [o.get("id") for o in objects] == ["1", "2"]
    for obj in objects:
        found = obj.findall("range")
        assert len(found) == 2
        assert (found[0].get("min_z"), found[0].get("max_z")) == ("0", "3")
        assert (found[1].get("min_z"), found[1].get("max_z")) == ("5", "9.5")
        opts = {o.get("opt_key"): o.text for o in found[0].findall("option")}
        assert opts == {"extruder": "0", "layer_height": "0.12"}


def test_write_ranges_replaces_not_duplicates(tmp_path):
    old = ('<?xml version="1.0" encoding="utf-8"?><objects><object id="1">'
           '<range min_z="0" max_z="2"><option opt_key="layer_height">0.3</option></range>'
           '</object></objects>')
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS, ranges=old,
                    model=TWO_MODEL)
    dst = fab_slice.write_ranges(src, tmp_path / "dst.3mf", BANDS)
    names = entry_names(dst)
    assert names.count("Metadata/layer_config_ranges.xml") == 1
    with zipfile.ZipFile(dst) as zf:
        text = zf.read("Metadata/layer_config_ranges.xml").decode()
    assert "0.3<" not in text and "0.12" in text
    # the source keeps its own old ranges
    with zipfile.ZipFile(src) as zf:
        assert b"0.3<" in zf.read("Metadata/layer_config_ranges.xml")


def test_write_ranges_never_overwrites(tmp_path):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS, model=TWO_MODEL)
    dst = tmp_path / "dst.3mf"
    dst.write_bytes(b"mine")
    with pytest.raises(SliceError, match="already exists"):
        fab_slice.write_ranges(src, dst, BANDS)
    assert dst.read_bytes() == b"mine"
    with pytest.raises(SliceError, match="same file"):
        fab_slice.write_ranges(src, src, BANDS)


def test_write_ranges_declared_size_cap(tmp_path, monkeypatch):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS,
                    model=TWO_MODEL, extra=[("3D/Objects/big.bin", b"0" * 5000)])
    monkeypatch.setattr(fab_slice, "MAX_COPY_BYTES", 1000)
    dst = tmp_path / "dst.3mf"
    with pytest.raises(SliceError, match="too large"):
        fab_slice.write_ranges(src, dst, BANDS)
    assert not dst.exists()


def test_write_ranges_needs_objects(tmp_path):
    src = build_3mf(tmp_path / "src.3mf", model_settings=None)
    with pytest.raises(SliceError, match="no objects"):
        fab_slice.write_ranges(src, tmp_path / "dst.3mf", BANDS)


def range_ids(tmp_path, model, model_settings):
    src = build_3mf(tmp_path / "src.3mf", model_settings=model_settings, model=model)
    dst = fab_slice.write_ranges(src, tmp_path / "dst.3mf", BANDS)
    with zipfile.ZipFile(dst) as zf:
        root = ET.fromstring(zf.read("Metadata/layer_config_ranges.xml"))
    return [o.get("id") for o in root.findall("object")]


def settings_xml(*ids):
    return "<config>" + "".join(f'<object id="{i}"/>' for i in ids) + "</config>"


def test_write_ranges_numbers_objects_by_position(tmp_path):
    model = model_xml([5, 9, 12], resources=[12, 5, 9])
    assert range_ids(tmp_path, model, settings_xml(9, 12, 5)) == ["1", "2", "3"]


def test_write_ranges_single_object_is_number_one(tmp_path):
    assert range_ids(tmp_path, model_xml([2]), settings_xml(2)) == ["1"]


def test_write_ranges_counts_copies_once(tmp_path):
    model = model_xml([4, 4, 2], resources=[2, 4])
    assert range_ids(tmp_path, model, settings_xml(2, 4)) == ["1", "2"]


def test_write_ranges_count_comes_from_the_build_list(tmp_path):
    assert range_ids(tmp_path, model_xml([2, 4, 6]), settings_xml(2)) == ["1", "2", "3"]


def test_write_ranges_caps_objects_times_ranges(tmp_path, monkeypatch):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS, model=TWO_MODEL)
    dst = tmp_path / "dst.3mf"
    monkeypatch.setattr(fab_slice, "MAX_RANGE_ENTRIES", 3)
    with pytest.raises(SliceError, match="too large"):
        fab_slice.write_ranges(src, dst, BANDS)
    assert not dst.exists()
    monkeypatch.setattr(fab_slice, "MAX_RANGE_ENTRIES", 4)
    assert fab_slice.write_ranges(src, dst, BANDS) == dst


def test_write_ranges_needs_build_items(tmp_path):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS,
                    model=model_xml([], resources=[1, 7]))
    dst = tmp_path / "dst.3mf"
    with pytest.raises(SliceError, match="no objects"):
        fab_slice.write_ranges(src, dst, BANDS)
    assert not dst.exists()


def build_order(path):
    with zipfile.ZipFile(path) as zf:
        return fab_slice._build_order(zf, fab_slice._check_archive(zf))


@pytest.mark.parametrize("model, message", [
    (b"<model><build>", "not valid XML"),
    (b'<model><build><item objectid="two"/></build></model>', "without a numeric objectid"),
    (b'<model><build><item/></build></model>', "without a numeric objectid"),
    (b"<!DOCTYPE model><model/>", "DOCTYPE"),
])
def test_build_order_refuses_a_bad_model(tmp_path, model, message):
    path = build_3mf(tmp_path / "bad.3mf", model=model)
    with pytest.raises(SliceError, match=message):
        build_order(path)


def test_build_order_ignores_items_outside_the_build(tmp_path):
    model = (b'<model><resources><item objectid="9"/></resources>'
             b'<build><item objectid="2"/></build></model>')
    assert build_order(build_3mf(tmp_path / "m.3mf", model=model)) == [2]


def test_build_order_refuses_a_large_model_before_reading(tmp_path, monkeypatch):
    path = build_3mf(tmp_path / "m.3mf", model=TWO_MODEL)
    monkeypatch.setattr(fab_slice, "MAX_MODEL_BYTES", 10)
    monkeypatch.setattr(fab_slice, "_GuardedReader", None)
    with pytest.raises(SliceError, match="too large"):
        build_order(path)


def test_build_order_is_empty_without_a_model(tmp_path):
    path = tmp_path / "bare.3mf"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/model_settings.config", TWO_OBJECTS)
    assert build_order(path) == []


@pytest.mark.parametrize("band", [
    {"min_z": -1.0, "max_z": 3.0, "layer_height": 0.12},
    {"min_z": 3.0, "max_z": 3.0, "layer_height": 0.12},
    {"min_z": 4.0, "max_z": 3.0, "layer_height": 0.12},
    {"min_z": 0.0, "max_z": 1000.5, "layer_height": 0.12},
    {"min_z": 0.0, "max_z": 3.0, "layer_height": 0.03},
    {"min_z": 0.0, "max_z": 3.0, "layer_height": 0.41},
    {"min_z": 0.0, "max_z": float("nan"), "layer_height": 0.12},
    {"min_z": 0.0, "max_z": True, "layer_height": 0.12},
    {"min_z": 0.0, "max_z": 3.0},
    {"min_z": "0", "max_z": 3.0, "layer_height": 0.12},
])
def test_write_ranges_validates(tmp_path, band):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS)
    dst = tmp_path / "dst.3mf"
    with pytest.raises(SliceError, match="range"):
        fab_slice.write_ranges(src, dst, [band])
    assert not dst.exists()


def test_write_ranges_empty_list_refused(tmp_path):
    src = build_3mf(tmp_path / "src.3mf", model_settings=TWO_OBJECTS)
    with pytest.raises(SliceError, match="range"):
        fab_slice.write_ranges(src, tmp_path / "dst.3mf", [])

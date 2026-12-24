"""`project build`: a project from part files. The slicer is always the stub."""

from __future__ import annotations

import json
import plistlib
import sys
import xml.etree.ElementTree as ET
import zipfile

import fab
import fab_db
import fab_project
import pytest
from fab_db import FabError
from project_fixtures import box, settings_for
from test_fab_project_cli import CONFIG, DID, PLA, ROOT, SETTINGS, Env, entries
from test_fab_slice_cli import STUB_CLI
from test_fab_slice_presets import profiles, write_json  # noqa: F401 - a fixture
from test_fab_slice_run import TESTED

# Unless STUB_PARTIAL is set, the stub answers with settings made from the presets it was given,
# as a real slice does: one value of filament_map, and an n x n purge table.
_FULL = '''if copy_dir:
    shutil.copy(argv[-1], os.path.join(copy_dir, "input.3mf"))
if not os.environ.get("STUB_PARTIAL"):
    flats = [json.load(open(p)) for p in after("--load-filaments").split(";")]
    machine, process = [json.load(open(p)) for p in after("--load-settings").split(";")]
    n = len(flats)
    project = {"version": "02.09.02.65", "printer_settings_id": machine["name"],
               "print_settings_id": process["name"],
               "printer_model": machine["printer_model"],
               "printable_area": machine["printable_area"], "nozzle_diameter": ["0.4"],
               "filament_settings_id": [f["name"] for f in flats],
               "filament_colour": [f["filament_colour"][0] for f in flats],
               "filament_type": [f["filament_type"][0] for f in flats],
               "filament_map": ["1"], "curr_bed_type": "Cool Plate", "post_process": [],
               "flush_volumes_matrix": ["0" if i == j else "280"
                                        for i in range(n) for j in range(n)],
               "wipe_tower_x": ["15"], "wipe_tower_y": ["220"]}
    project.update(json.loads(os.environ.get("STUB_EXTRA", "{}")))
'''
STUB_BUILD = STUB_CLI.replace("plate_meta = (", _FULL + "plate_meta = (")
assert _FULL in STUB_BUILD

PETG = "Generic PETG @BBL P2S"
BED = "Textured PEI Plate"
BLACK, WHITE, RED = "#000000", "#FFFFFF", "#C12E1F"


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """Every test of this file points the app at the stub, so none can start the real one."""
    app = tmp_path / "bin" / "Fake.app"
    exe = app / "Contents" / "MacOS" / "BambuStudio"
    exe.parent.mkdir(parents=True)
    exe.write_text(STUB_BUILD % {"python": sys.executable})
    exe.chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleShortVersionString": TESTED}))
    copies = tmp_path / "copies"
    copies.mkdir()
    monkeypatch.setenv("CTA_BAMBU_STUDIO", str(app))
    monkeypatch.setenv("STUB_ARGV_FILE", str(tmp_path / "argv.json"))
    monkeypatch.setenv("STUB_COPY_DIR", str(copies))
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "log.txt"))
    return {"copies": copies, "log": tmp_path / "log.txt"}


class Build(Env):
    def build(self, request, approved=None):
        extra = ["--approved", approved] if approved else []
        return self.run("project", "build", "--design", DID, "--stdin-json", *extra,
                        stdin=request)

    def preview(self, request):
        code, out, err = self.build(request)
        assert code == 0, err
        return json.loads(out)

    def write(self, request):
        digest = self.preview(request)["digest"]
        code, out, err = self.build(request, digest)
        assert code == 0, err
        return json.loads(out)

    def refused(self, request, words, approved=None):
        code, out, err = self.build(request, approved)
        assert code == 2, out + err
        assert words in json.loads(err)["error"], err

    def slices(self):
        log = self.stub["log"]
        return log.read_text().splitlines() if log.exists() else []


@pytest.fixture
def env(profiles, stub, capsys, monkeypatch):  # noqa: F811
    for printer, x, y, z in (("P2S", 256, 256, 256), ("H3C", 330, 320, 325)):
        write_json(profiles / "machine" / f"{printer}.json", {
            "name": f"Bambu Lab {printer} 0.4 nozzle", "inherits": "fdm_bbl_3dp_001_common",
            "printer_model": f"Bambu Lab {printer}", "printable_height": str(z),
            "printable_area": ["0x0", f"{x}x0", f"{x}x{y}", f"0x{y}"]})
    ws = fab_db.workspace()
    (ws / "exports").mkdir()
    assert fab.main(["design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy"]) == 0
    capsys.readouterr()
    env = Build(ws, capsys, monkeypatch)
    env.stub = stub
    return env


def part(env, mesh, name="shell", role="part", file=None, **more):
    return {"file": file or env.stl(mesh, f"{name}.stl"), "name": name, "role": role, **more}


def request(plates, filaments=((PLA, BLACK), (PLA, WHITE)), **more):
    return {"printer": "Vulcan", "process": "0.20mm Standard @BBL P2S", "bed": BED,
            "filaments": [{"preset": p, "colour": c} for p, c in filaments],
            "plates": plates, **more}


def plate(*objects, name="Plate"):
    return {"name": name, "objects": list(objects)}


def obj(*parts, name="Body"):
    return {"name": name, "parts": list(parts)}


def bounds(env, answer):
    """(low, high) on the plate of every part of the written project, by (object, part) name."""
    project = fab_project.load(env.ws / answer["output"])
    meshes = fab_project.read_meshes(project.path, {(p.entry, p.mesh_id) for p in project.parts})
    names = {o["id"]: o["name"] for o in project.objects}
    return {(names[p.object_id], p.name): fab_project.bounds(meshes[(p.entry, p.mesh_id)], p.world)
            for p in project.parts}


# --- layout ---------------------------------------------------------------------------------

def test_plate_origin():
    assert fab_project.plate_origin(1, 3, (256, 256)) == pytest.approx((0, 0))
    assert fab_project.plate_origin(2, 3, (256, 256)) == pytest.approx((307.2, 0))
    assert fab_project.plate_origin(3, 3, (256, 256)) == pytest.approx((0, -307.2))


def test_layout_one_object_is_centered():
    assert fab_project.layout([(40, 20)], (256, 256), None) == [(128, 128)]
    assert fab_project.layout([(40, 20)], (256, 256), (51, 60)) == [(128, 128)]


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@pytest.mark.parametrize("sizes", [[(90, 90)] * 4, [(200, 240)], [(80, 40)] * 8,
                                   [(30, 30), (240, 100), (90, 90)]])
def test_layout_keeps_the_gap_and_the_tower_corner(sizes):
    at = fab_project.layout(sizes, (256, 256), (51, 60))
    assert len(at) == len(sizes)
    boxes = [(x - w / 2, y - d / 2, x + w / 2, y + d / 2) for (x, y), (w, d) in zip(at, sizes)]
    for n, one in enumerate(boxes):
        assert one[0] >= 5 - 1e-6 and one[1] >= 5 - 1e-6
        assert one[2] <= 251 + 1e-6 and one[3] <= 251 + 1e-6
        assert not _overlap(one, (256 - 51, 256 - 60, 256, 256))
        for other in boxes[n + 1:]:
            grown = (other[0] - 10 + 1e-6, other[1] - 10 + 1e-6, other[2] + 10 - 1e-6,
                     other[3] + 10 - 1e-6)
            assert not _overlap(one, grown)


def test_layout_too_big_names_the_size():
    with pytest.raises(FabError, match=r"300\.0 x 40\.0 mm"):
        fab_project.layout([(300, 40)], (256, 256), None)
    with pytest.raises(FabError, match=r"200\.0 x 200\.0 mm"):
        fab_project.layout([(200, 200), (200, 200)], (256, 256), None)


# --- the request and the preview ------------------------------------------------------------

def test_part_taller_than_the_printer_is_refused(env):
    req = request([plate(obj(part(env, box(20, 20, 260))))])
    env.refused(req, "260")
    req.update(printer="Daedalus", process="0.20mm Standard @BBL H3C",
               filaments=[{"preset": "Bambu PLA Basic @BBL H3C", "colour": BLACK}])
    env.preview(req)
    assert env.slices() == []


def test_preview_never_runs_the_slicer(env):
    req = request([plate(obj(part(env, box(20, 20, 20))), name="One")])
    answer = env.preview(req)
    assert env.slices() == [] and answer["written"] is False and env.outputs() == []
    assert "small cube" in answer["slicer"]
    assert (env.ws / answer["pictures"][0]).is_file()
    row = answer["plates"][0]["objects"][0]
    assert row["size_mm"] == [20, 20, 20] and row["at_mm"] == [128, 128]
    assert row["parts"][0]["filament"] == 1 and row["parts"][0]["colours"][0]["filament"] == 1
    assert answer["filaments"][1] == {"number": 2, "preset": PLA, "colour": WHITE}
    env.refused(req, "preview it again", approved="0" * 64)
    assert env.slices() == []
    env.write(req)
    assert len(env.slices()) == 1


def test_unknown_bed_is_refused_in_the_preview(env):
    one = [plate(obj(part(env, box(20, 20, 20))))]
    env.refused(request(one, bed="Glass"), "bed must be one of")
    env.refused(request(one, process="0.20mm Nothing"), "no process preset")
    env.refused(request(one, process="0.20mm Standard @BBL H3C"), "not a preset for")
    env.refused(request(one, filaments=[("No Such @BBL P2S", BLACK)]), "no filament preset")
    env.refused(request(one, filaments=[("Bambu PLA Basic @BBL H3C", BLACK)]),
                "not a preset for")
    assert env.slices() == []


def test_a_filament_that_refuses_the_plate_is_refused(env, profiles):  # noqa: F811
    write_json(profiles / "filament" / "gpetg-P2S.json", {
        "name": PETG, "inherits": "fdm_filament_common", "filament_type": ["PETG"],
        "cool_plate_temp": ["0"]})
    req = request([plate(obj(part(env, box(20, 20, 20))))], filaments=[(PETG, BLACK)],
                  bed="Cool Plate")
    env.refused(req, "Cool Plate")


def test_limits(env):
    piece = part(env, box(10, 10, 10))
    env.refused(request([plate(obj(piece))] * 37), "plates")
    env.refused(request([plate(obj(*[piece] * 201))]), "200 parts")
    env.refused(request([plate(obj(piece))], filaments=[(PLA, BLACK)] * 17), "filaments")
    env.refused(request([plate()]), "objects")
    env.refused(request([plate(obj(part(env, box(10, 10, 10), "cut", "negative")))]),
                "printable part")
    env.refused(request([plate(obj(piece | {"filament": 3}))]), "filament")
    env.refused(request([plate(obj(piece | {"walls": 2}))]), "modifier")


def test_names_with_markup_and_control_characters(env):
    bad = "a\u0007b"
    piece = part(env, box(10, 10, 10))
    env.refused(request([plate(obj(piece | {"name": bad}))]), "name")
    env.refused(request([plate(obj(piece, name=bad))]), "name")
    env.refused(request([plate(obj(piece), name=bad)]), "name")
    mark = '<b a="&">'
    answer = env.write(request([plate(obj(piece | {"name": mark}, name=mark), name=mark)]))
    project = fab_project.load(env.ws / answer["output"])
    assert [project.plates[0]["name"], project.objects[0]["name"], project.parts[0].name] \
        == [mark] * 3


def test_duplicate_colors_are_made_distinct(env):
    req = request([plate(obj(part(env, box(10, 10, 10))))],
                  filaments=[(PLA, BLACK), (PLA, BLACK)])
    answer = env.write(req)
    assert answer["recoloured"] == [{"filament": 2, "from": BLACK, "to": "#010101"}]
    project = fab_project.load(env.ws / answer["output"])
    assert project.colours == [BLACK, "#010101"]


# --- the written project --------------------------------------------------------------------

def test_parts_keep_their_shared_coordinates(env):
    answer = env.write(request([plate(obj(
        part(env, box(40, 40, 20), "shell"),
        part(env, box(10, 10, 10, at=(30, 5, 12)), "arm")))]))
    at = bounds(env, answer)
    shell, arm = at[("Body", "shell")], at[("Body", "arm")]
    centre = [[(a + b) / 2 for a, b in zip(*one)] for one in (shell, arm)]
    assert [b - a for a, b in zip(*centre)] == pytest.approx([30, 5, 12], abs=1e-5)


def test_object_sits_on_the_plate_by_its_parts(env):
    answer = env.write(request([plate(obj(
        part(env, box(20, 20, 20, at=(0, 0, 100)), "shell"),
        part(env, box(10, 10, 10, at=(0, 0, 80)), "stop", "blocker"),
        part(env, box(400, 400, 4, at=(0, 0, 100)), "zone", "modifier", infill="40%",
             walls=4)))]))
    at = bounds(env, answer)
    assert at[("Body", "shell")][0] == pytest.approx([118, 118, 0], abs=1e-5)
    assert at[("Body", "stop")][0][2] == pytest.approx(-15, abs=1e-5)
    config = ET.fromstring(entries(env.ws / answer["output"])[CONFIG])
    zone = config.findall("object/part")[2]
    meta = {m.get("key"): m.get("value") for m in zone.findall("metadata")}
    assert zone.get("subtype") == "modifier_part"
    assert meta["sparse_infill_density"] == "40%" and meta["wall_loops"] == "4"


def _two_plates(env):
    painted = box(30, 30, 30, slots=[1] * 18 + [2] * 18)
    env.new(painted, "paint.3mf", settings=settings_for((WHITE, RED)))
    return request([
        plate(obj(part(env, painted, "skin", file="exports/paint.3mf"),
                  part(env, box(5, 5, 5), "zone", "modifier", infill="30%")), name="Skins"),
        plate(obj(part(env, box(20, 20, 20), "block", filament=2), name="Block"),
              obj(part(env, box(20, 20, 20), "cube"), name="Cube"), name="Blocks")],
        filaments=[(PLA, BLACK), (PLA, WHITE), (PLA, RED)])


def test_built_project_loads_and_shows(env):
    answer = env.write(_two_plates(env))
    shown = fab_project.show(env.ws / answer["output"])
    assert shown["plates"] == [{"number": 1, "name": "Skins", "objects": [1]},
                               {"number": 2, "name": "Blocks", "objects": [2, 3]}]
    assert [o["name"] for o in shown["objects"]] == ["Body", "Block", "Cube"]
    assert [(p["name"], p["role"], p["filament"]) for p in shown["parts"]] == [
        ("skin", "part", 2), ("zone", "modifier", 2), ("block", "part", 2), ("cube", "part", 1)]
    project = fab_project.load(env.ws / answer["output"])
    skin = project.parts[0]
    mesh = fab_project.read_meshes(project.path, {(skin.entry, skin.mesh_id)})[
        (skin.entry, skin.mesh_id)]
    assert mesh.slots.tolist() == [0] * 18 + [3] * 18   # white is the part's own, red is painted
    rows = answer["plates"][0]["objects"][0]["parts"][0]["colours"]
    assert [(r["paint"], r["wanted"], r["filament"]) for r in rows] == [(1, WHITE, 2), (2, RED, 3)]
    assert answer["check"]["parts"] == 4

    data = entries(env.ws / answer["output"])
    root = data[ROOT].decode()
    assert f"BambuStudio-{TESTED}" in root and "p:UUID" in root
    assert b"object_3.model" in data["3D/_rels/3dmodel.model.rels"]
    config = ET.fromstring(data[CONFIG])
    assert len(config.findall("assemble/assemble_item")) == 3
    ids = [m.get("value") for m in config.iter("metadata") if m.get("key") == "identify_id"]
    assert len(set(ids)) == 3
    low, high = bounds(env, answer)[("Block", "block")]
    assert 307.2 < low[0] and high[0] < 307.2 + 256


def test_same_request_gives_the_same_bytes(env):
    req = _two_plates(env)
    first, second = env.write(req), env.write(req)
    assert first["output"] != second["output"]
    assert (env.ws / first["output"]).read_bytes() == (env.ws / second["output"]).read_bytes()


def test_built_project_can_be_swapped(env):
    src = env.write(_two_plates(env))["output"]
    swap = {"input": src, "parts": [{"part": 3, "file": env.stl(box(20, 20, 20), "new.stl")}]}
    code, out, err = env.swap(swap)
    assert code == 0, err
    code, out, err = env.swap(swap, json.loads(out)["digest"])
    assert code == 0, err
    added = {"input": src, "object": 2, "file": env.stl(box(4, 4, 4), "peg.stl"), "name": "peg",
             "role": "blocker", "align": "same_center"}
    command = ("project", "add", "--design", DID, "--stdin-json")
    code, out, err = env.run(*command, stdin=added)
    assert code == 0, err
    code, out, err = env.run(*command, "--approved", json.loads(out)["digest"], stdin=added)
    assert code == 0, err


def test_no_project_without_full_settings(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    digest = env.preview(req)["digest"]
    for name in ("STUB_MODE", "STUB_PARTIAL"):
        env.monkeypatch.setenv(name, "fail")
        env.refused(req, "no project was written", approved=digest)
        env.monkeypatch.delenv(name)
    assert env.outputs() == [] and len(env.slices()) == 2   # never retried
    assert list((fab_db.fab_dir() / "slice-runs").iterdir()) == []


def test_settings_come_from_a_cube_without_the_marker(env):
    answer = env.write(request([plate(obj(part(env, box(20, 20, 20))))]))
    with zipfile.ZipFile(env.stub["copies"] / "input.3mf") as zf:
        assert SETTINGS not in zf.namelist()
        model = zf.read(ROOT).decode()
        mesh = zf.read("3D/Objects/object_1.model").decode()
    assert "Application" not in model + mesh
    assert 'transform="1 0 0 0 1 0 0 0 1 128 128 5"' in model   # in the middle of the plate
    assert mesh.count("<triangle ") == 12 and 'x="-5.000000"' in mesh and "paint" not in mesh
    settings = json.loads(entries(env.ws / answer["output"])[SETTINGS])
    assert settings["curr_bed_type"] == BED


def test_filament_map_has_one_value_per_filament(env):
    two = plate(obj(part(env, box(20, 20, 20), "a"), part(env, box(5, 5, 30), "b", filament=2)))
    answer = env.write(request([two, two], filaments=[(PLA, BLACK), (PLA, WHITE), (PLA, RED)]))
    settings = json.loads(entries(env.ws / answer["output"])[SETTINGS])
    assert settings["filament_map"] == ["1", "1", "1"]
    assert settings["filament_colour"] == [BLACK, WHITE, RED]
    assert len(settings["flush_volumes_matrix"]) == 9
    assert settings["wipe_tower_x"] == ["213", "213"]
    assert settings["wipe_tower_y"] == ["204", "204"]


def test_a_color_with_no_filament_stops_the_write(env):
    env.new(box(10, 10, 10), "green.3mf", settings=settings_for(("#00AE42",)))
    req = request([plate(obj(part(env, None, file="exports/green.3mf")))])
    answer = env.preview(req)
    assert "has no filament" in answer["problems"][0]
    assert answer["plates"][0]["objects"][0]["parts"][0]["colours"][0]["filament"] is None
    env.refused(req, "has no filament", approved=answer["digest"])
    assert env.slices() == []
    req["plates"][0]["objects"][0]["parts"][0]["filament"] = 2
    assert env.write(req)["written"]


def test_build_reports_paint_its_files_lose(env):
    mesh = box(20, 20, 20)
    env.new(mesh, "split.3mf", attrs={0: 'paint_color="11C3"', 1: 'paint_supports="4"'})
    painted = box(20, 20, 20, slots=[1] * 30 + [2] * 6)
    env.new(painted, "zone.3mf")
    answer = env.preview(request([plate(obj(
        part(env, mesh, "skin", file="exports/split.3mf"),
        part(env, mesh, "stop", "blocker", file="exports/zone.3mf")))]))
    rows = answer["plates"][0]["objects"][0]["parts"]
    assert rows[0]["paint_lost"]["split"] == 1
    assert rows[0]["paint_lost"]["paint_supports"] == 1
    assert rows[1]["paint_lost"]["color"] == 6


def test_a_changed_file_is_not_written(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    digest = env.preview(req)["digest"]
    env.stl(box(21, 21, 21), "shell.stl")
    env.refused(req, "preview it again", approved=digest)
    assert env.slices() == [] and env.outputs() == []


# --- the tower corner -----------------------------------------------------------------------

def _wide(env, *more, **keys):
    return request([plate(obj(part(env, box(240, 240, 10), "slab", **keys), *more))])


def test_one_filament_keeps_no_tower_corner(env):
    answer = env.preview(_wide(env))
    assert answer["plates"][0]["objects"][0]["at_mm"] == [128, 128]


def test_a_modifier_on_another_filament_keeps_the_tower_corner(env):
    zone = part(env, box(10, 10, 10), "zone", "modifier", filament=2)
    env.refused(_wide(env, zone), "does not fit")


def test_painted_faces_keep_the_tower_corner(env):
    env.new(box(240, 240, 10, slots=[1] * 30 + [2] * 6), "wide.3mf",
            settings=settings_for((BLACK, WHITE)))
    env.refused(_wide(env, file="exports/wide.3mf"), "does not fit")


# --- no output after the slice --------------------------------------------------------------

def test_a_project_that_does_not_read_back_is_removed(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    digest = env.preview(req)["digest"]

    def broken(*args):
        raise fab_project.SliceError("mesh 1 does not read back as written")

    env.monkeypatch.setattr(fab_project, "_check_meshes", broken)
    env.refused(req, "does not read back", approved=digest)
    assert env.outputs() == [] and len(env.slices()) == 1


def test_a_file_changed_during_the_slice_leaves_no_output(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    digest = env.preview(req)["digest"]
    real = fab_project.full_settings

    def while_slicing(*args):
        settings = real(*args)
        env.stl(box(21, 21, 21), "shell.stl")
        return settings

    env.monkeypatch.setattr(fab_project, "full_settings", while_slicing)
    env.refused(req, "preview it again", approved=digest)
    assert env.outputs() == [] and len(env.slices()) == 1


# --- refusals -------------------------------------------------------------------------------

def test_too_many_triangles(env):
    req = request([plate(obj(part(env, box(10, 10, 10), "a"), part(env, box(10, 10, 10), "b")))])
    env.monkeypatch.setattr(fab_project.fab_slice, "MAX_PROJECT_TRIANGLES", 50)
    env.refused(req, "too many triangles")


@pytest.mark.parametrize("keys, words", [
    ({"infill": "900%"}, "infill must be"), ({"walls": 99}, "walls must be")])
def test_modifier_settings_out_of_range(env, keys, words):
    zone = part(env, box(5, 5, 5), "zone", "modifier", **keys)
    env.refused(request([plate(obj(part(env, box(20, 20, 20)), zone))]), words)


def test_a_printer_model_is_not_a_printer_name(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))], printer="P2S")
    env.refused(req, "printer must be one of")


@pytest.mark.parametrize("level", ["request", "filament", "plate", "object", "part"])
def test_an_unknown_key_is_refused(env, level):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    first = req["plates"][0]
    {"request": req, "filament": req["filaments"][0], "plate": first,
     "object": first["objects"][0], "part": first["objects"][0]["parts"][0]}[level]["extra"] = 1
    env.refused(req, "the only keys are")


def test_a_new_filament_object_in_filaments_is_refused(env):
    piece = part(env, box(20, 20, 20), filaments={"1": {"preset": PLA, "colour": RED}})
    env.refused(request([plate(obj(piece))]), "a filament must be a number")


# --- paint numbers with no color ------------------------------------------------------------

@pytest.mark.parametrize("slots", [[1] * 30 + [2] * 6, [2] * 36])
def test_a_painted_number_with_no_color_stops_the_write(env, slots):
    env.new(box(20, 20, 20), "bare.3mf")
    env.new(box(20, 20, 20, slots=slots), "bare.3mf")
    req = request([plate(obj(part(env, None, file="exports/bare.3mf")))])
    answer = env.preview(req)
    assert any("paint number 2 " in p for p in answer["problems"])
    env.refused(req, "paint number 2 ", approved=answer["digest"])
    assert env.slices() == [] and env.outputs() == []
    req["plates"][0]["objects"][0]["parts"][0]["filaments"] = {
        str(n): n for n in set(slots)}
    assert env.write(req)["written"]


# --- the archive and the settings -----------------------------------------------------------

def test_the_archive_is_complete_and_dated_alike(env):
    answer = env.write(_two_plates(env))
    with zipfile.ZipFile(env.ws / answer["output"]) as zf:
        assert {i.date_time for i in zf.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        types = ET.fromstring(zf.read("[Content_Types].xml"))
        rels = ET.fromstring(zf.read("_rels/.rels"))
        uuids = [value for name in zf.namelist() if name.endswith(".model")
                 for element in ET.fromstring(zf.read(name)).iter()
                 for key, value in element.attrib.items() if key.endswith("}UUID")]
    # The slicer's own files leave .config out, and so did the cube that sliced by hand.
    assert [e.get("Extension") for e in types] == ["rels", "model"]
    assert [e.get("Target") for e in rels] == ["/3D/3dmodel.model"]
    assert len(uuids) > 10 and len(set(uuids)) == len(uuids)


def test_the_request_overrides_the_slicers_colors_and_bed(env):
    env.monkeypatch.setenv("STUB_EXTRA", json.dumps(
        {"filament_colour": ["#111111", "#222222"],
         "filament_multi_colour": ["#111111", "#222222"], "curr_bed_type": "Cool Plate"}))
    answer = env.write(request([plate(obj(part(env, box(20, 20, 20))))]))
    settings = json.loads(entries(env.ws / answer["output"])[SETTINGS])
    assert settings["filament_colour"] == settings["filament_multi_colour"] == [BLACK, WHITE]
    assert settings["curr_bed_type"] == BED


def test_settings_with_post_process_are_refused(env):
    req = request([plate(obj(part(env, box(20, 20, 20))))])
    digest = env.preview(req)["digest"]
    env.monkeypatch.setenv("STUB_EXTRA", json.dumps({"post_process": ["/tmp/x.sh"]}))
    env.refused(req, "no project was written", approved=digest)
    assert env.outputs() == []


def test_a_blockers_paint_is_cleared_and_reported(env):
    env.new(box(5, 5, 5, slots=[1] * 30 + [2] * 6), "zone.3mf")
    req = request([plate(obj(part(env, box(20, 20, 20)),
                             part(env, None, "stop", "blocker", file="exports/zone.3mf")))])
    answer = env.write(req)
    assert answer["plates"][0]["objects"][0]["parts"][1]["paint_lost"]["color"] == 6
    project = fab_project.load(env.ws / answer["output"])
    stop = project.parts[1]
    mesh = fab_project.read_meshes(project.path, {(stop.entry, stop.mesh_id)})[
        (stop.entry, stop.mesh_id)]
    assert set(mesh.slots) == {0}


def test_every_plate_has_a_picture(env):
    answer = env.preview(_two_plates(env))
    assert len(answer["pictures"]) == len(answer["plates"]) == 2
    assert len(set(answer["pictures"])) == 2


# --- colours in a build ---------------------------------------------------------------------

GREEN = "#00AE42"
MIXED = [1] * 30 + [2] * 6


def _painted(env, settings=None, **keys):
    """A request for one painted part."""
    env.new(box(20, 20, 20, slots=MIXED), "paint.3mf", settings=settings)
    return request([plate(obj(part(env, None, file="exports/paint.3mf", **keys)))])


def _used(env, answer):
    """(the part's filament, the filament of each face) of the first part written."""
    project = fab_project.load(env.ws / answer["output"])
    piece = project.parts[0]
    mesh = fab_project.read_meshes(project.path, {(piece.entry, piece.mesh_id)})[
        (piece.entry, piece.mesh_id)]
    return piece.filament, [s or piece.filament for s in mesh.slots]


def _table(answer):
    return answer["plates"][0]["objects"][0]["parts"][0]["colours"]


def test_colours_map_a_painted_file_that_has_none(env):
    answer = env.write(_painted(env, colours={"1": WHITE, "2": BLACK}))
    assert [(r["paint"], r["wanted"], r["filament"], r["choice"]) for r in _table(answer)] == [
        (1, WHITE, 2, "proposed"), (2, BLACK, 1, "proposed")]
    assert _used(env, answer)[1] == [2] * 30 + [1] * 6


def test_colours_beat_the_files_own_colors(env):
    req = _painted(env, settings_for((BLACK, WHITE)), colours={"1": WHITE, "2": BLACK})
    assert _used(env, env.write(req))[1] == [2] * 30 + [1] * 6


def test_filaments_beat_colours(env):
    req = _painted(env, colours={"1": WHITE, "2": WHITE}, filaments={"2": 1})
    assert [(r["filament"], r["choice"]) for r in _table(env.preview(req))] == [
        (2, "proposed"), (1, "chosen")]


def test_a_color_with_no_close_filament_stops_the_write(env):
    req = _painted(env, colours={"1": BLACK, "2": GREEN}, filament=1)
    answer = env.preview(req)
    assert answer["problems"] == [
        "paint number 2 of part shell has no filament; give it in filaments"]
    assert _table(answer)[1]["filament"] is None
    env.refused(req, "paint number 2 ", approved=answer["digest"])
    assert env.slices() == [] and env.outputs() == []


def test_colours_keep_mapping_beside_the_parts_own_filament(env):
    answer = env.write(_painted(env, colours={"1": BLACK, "2": WHITE}, filament=2))
    assert _used(env, answer) == (2, MIXED)


def test_colours_map_a_plain_file_on_a_chosen_filament(env):
    req = request([plate(obj(part(env, box(20, 20, 20), colours={"1": BLACK}, filament=2)))])
    assert _used(env, env.write(req)) == (2, [1] * 36)


def test_changed_colours_need_a_new_preview(env):
    req = _painted(env, colours={"1": BLACK, "2": WHITE})
    digest = env.preview(req)["digest"]
    req["plates"][0]["objects"][0]["parts"][0]["colours"]["2"] = BLACK
    env.refused(req, "changed since the preview", approved=digest)


def test_colours_are_only_for_a_printable_part(env):
    zone = part(env, box(5, 5, 5), "zone", "modifier", colours={"1": BLACK})
    env.refused(request([plate(obj(part(env, box(20, 20, 20)), zone))]),
                "only for a printable part")


@pytest.mark.parametrize("colours, words", [
    ({"3": BLACK}, "no paint number 3"), ([BLACK], "keyed by paint number"),
    ({"1": "black"}, "not a color")])
def test_bad_colours_are_refused(env, colours, words):
    env.refused(_painted(env, colours=colours), words)


# --- a shape that misses its object ---------------------------------------------------------

OFF = "the shape does not touch the object; check its position or align"


@pytest.mark.parametrize("role, x, off", [
    ("modifier", 11, False), ("modifier", 12, False), ("modifier", 13, True),
    ("negative", 13, True), ("blocker", 40, False), ("enforcer", 40, False)])
def test_a_build_shape_off_its_object_stops_the_write(env, role, x, off):
    zone = part(env, box(4, 4, 4, at=(x, 0, 0)), "zone", role)
    req = request([plate(obj(part(env, box(20, 20, 20)), zone))])
    answer = env.preview(req)
    assert answer["problems"] == ([f"part zone: {OFF}"] if off else [])
    if off:
        env.refused(req, OFF, approved=answer["digest"])
        assert env.slices() == [] and env.outputs() == []

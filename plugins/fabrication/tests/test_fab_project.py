import io
import json
import sys
import zipfile

import pytest

import fab
import fab_db
import fab_project
import fab_slice
from fab_db import FabError
from fab_slice import SliceError
from project_fixtures import box, build_project, settings_for

ROOT = "3D/3dmodel.model"
CONFIG = "Metadata/model_settings.config"
FIRST = "3D/Objects/object_1.model"
# read_project skips this spelling, so only fab_project reads it
UPPER = "3D/Objects/object_1.MODEL"
TRIANGLE_MESH = ('<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="3" y="0" z="0"/>'
                 '<vertex x="0" y="4" z="0"/></vertices><triangles>'
                 '<triangle v1="0" v2="1" v3="2"/></triangles></mesh>')


def two_plates(folder, name="two.3mf"):
    return build_project(folder / name, [
        {"name": "Body", "parts": [
            {"mesh": box(40, 40, 40), "name": "shell"},
            {"mesh": box(10, 10, 10), "name": "infill", "subtype": "modifier_part"},
            {"mesh": box(5, 5, 5), "name": "stop", "subtype": "support_blocker"}]},
        {"name": "Spring", "extruder": 4, "parts": [{"mesh": box(8, 8, 30), "name": "coil"}]},
    ], plates=[{"name": "Body", "objects": [1]}, {"name": "Spring", "objects": [2]}],
        settings=settings_for())


def one(folder, part=None, **obj):
    """A project with one object; `part` updates its only part."""
    piece = {"mesh": box(10, 10, 10), **(part or {})}
    return build_project(folder / "one.3mf", [{"name": "Thing", "parts": [piece], **obj}],
                         plates=[{"name": "Only", "objects": [1]}], settings=settings_for())


def rewrite_entries(path, edit):
    with zipfile.ZipFile(path) as zf:
        entries = {i.filename: zf.read(i) for i in zf.infolist()}
    edit(entries)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def change(path, entry, old, new):
    """Replace text once in one entry of a built project."""
    def edit(entries):
        assert old.encode() in entries[entry], old
        entries[entry] = entries[entry].replace(old.encode(), new.encode(), 1)
    return rewrite_entries(path, edit)


def upper(path):
    def edit(entries):
        entries[UPPER] = entries.pop(FIRST)
        entries[ROOT] = entries[ROOT].replace(("/" + FIRST).encode(), ("/" + UPPER).encode())
    return rewrite_entries(path, edit)


def meshes_of(path):
    project = fab_project.load(path)
    return fab_project.read_meshes(path, {(p.entry, p.mesh_id) for p in project.parts})


# --- what a project holds -------------------------------------------------------------------

def test_show_lists_plates_objects_and_parts(tmp_path):
    out = fab_project.show(two_plates(tmp_path))
    assert [p["name"] for p in out["plates"]] == ["Body", "Spring"]
    assert [p["objects"] for p in out["plates"]] == [[1], [2]]
    assert [(o["number"], o["name"], o["plate"], o["copies"]) for o in out["objects"]] == [
        (1, "Body", 1, 1), (2, "Spring", 2, 1)]
    assert [(p["number"], p["role"], p["filament"]) for p in out["parts"]] == [
        (1, "part", 1), (2, "modifier", 1), (3, "blocker", 1), (4, "part", 4)]
    assert (out["parts"][0]["name"], out["parts"][0]["object"]) == ("shell", 1)
    assert out["parts"][0]["size_mm"] == [40.0, 40.0, 40.0] and out["parts"][0]["faces"] == 36
    assert out["filaments"][1] == {"number": 2, "colour": "#FFFFFF", "type": "PLA",
                                   "preset": "Bambu PLA Basic @BBL P2S"}
    assert out["ranges"] is False


@pytest.mark.parametrize("subtype,role", [("support_enforcer", "enforcer"),
                                          ("negative_part", "negative")])
def test_enforcer_and_negative_roles(tmp_path, subtype, role):
    assert fab_project.show(one(tmp_path, {"subtype": subtype}))["parts"][0]["role"] == role


def test_unknown_part_type_is_refused(tmp_path):
    with pytest.raises(FabError, match="unknown part type"):
        fab_project.load(one(tmp_path, {"subtype": "mystery_part"}))


def test_world_is_component_then_item(tmp_path):
    path = one(tmp_path, {"transform": "2 0 0 0 2 0 0 0 2 1 2 3"}, at=(100, 100, 10))
    (part,) = fab_project.load(path).parts
    assert part.local == (2, 0, 0, 0, 2, 0, 0, 0, 2, 1, 2, 3)
    assert part.world == (2, 0, 0, 0, 2, 0, 0, 0, 2, 101, 102, 13)
    mesh = meshes_of(path)[(part.entry, part.mesh_id)]
    assert fab_project.bounds(mesh) == ([-5, -5, -5], [5, 5, 5])
    assert fab_project.bounds(mesh, part.world) == ([91, 92, 3], [111, 112, 23])


@pytest.mark.parametrize("own,expected", [("3", 3), ("0", 2), ("", 2), (None, 2)])
def test_part_filament_beats_object_filament(tmp_path, own, expected):
    path = one(tmp_path, {"extruder": own}, extruder=2)
    assert fab_project.load(path).parts[0].filament == expected


def test_filament_over_16_is_refused(tmp_path):
    with pytest.raises(FabError, match="filament"):
        fab_project.load(one(tmp_path, {"extruder": "17"}))


def test_over_16_filaments_is_refused(tmp_path):
    path = build_project(tmp_path / "many.3mf",
                         [{"name": "Thing", "parts": [{"mesh": box(1, 1, 1)}]}],
                         plates=[], settings=settings_for(["#000000"] * 17))
    with pytest.raises(FabError, match="16 filaments"):
        fab_project.load(path)


def test_mesh_shared_by_two_parts_has_uses_2(tmp_path):
    shared = box(10, 10, 10)
    path = build_project(tmp_path / "s.3mf", [
        {"name": "A", "parts": [{"mesh": shared}]}, {"name": "B", "parts": [{"mesh": shared}]},
    ], plates=[], settings=settings_for())
    project = fab_project.load(path)
    assert [p.uses for p in project.parts] == [2, 2]
    assert len({(p.entry, p.mesh_id) for p in project.parts}) == 1


def test_uses_counts_objects_with_no_build_item(tmp_path):
    shared = box(10, 10, 10)
    path = build_project(tmp_path / "s.3mf", [
        {"name": "A", "parts": [{"mesh": shared}]}, {"name": "B", "parts": [{"mesh": shared}]},
    ], plates=[], settings=settings_for())
    with zipfile.ZipFile(path) as zf:
        root = zf.read(ROOT).decode()
    change(path, ROOT, root[root.rindex("<item "):root.index("</build>")], "")
    (part,) = fab_project.load(path).parts
    assert part.uses == 2


def test_object_printed_twice_has_copies_2(tmp_path):
    project = fab_project.load(one(tmp_path, copies=2))
    assert [o["copies"] for o in project.objects] == [2]
    assert project.parts[0].world[9] == 128  # the first copy


def test_mesh_inside_the_root_model_is_read(tmp_path):
    path = one(tmp_path)
    change(path, ROOT, "<resources>",
           f'<resources><object id="1" type="model">{TRIANGLE_MESH}</object>')
    change(path, ROOT, f' p:path="/{FIRST}"', "")
    (part,) = fab_project.load(path).parts
    assert (part.entry, part.uses) == (ROOT, 1)  # the mesh object itself is not a use
    assert fab_project.show(path)["parts"][0]["size_mm"] == [3.0, 4.0, 0.0]


def test_item_that_names_a_mesh_object_is_one_part(tmp_path):
    path = one(tmp_path)
    change(path, ROOT, f'<components><component p:path="/{FIRST}" objectid="1" '
           'transform="1 0 0 0 1 0 0 0 1 0 0 0"/></components>', TRIANGLE_MESH)
    change(path, CONFIG, '<part id="1"', '<part id="2"')
    (part,) = fab_project.load(path).parts
    assert (part.entry, part.mesh_id, part.object_id) == (ROOT, 2, 2)
    assert fab_project.show(path)["parts"][0]["faces"] == 1


def test_object_with_no_build_item_is_left_out(tmp_path):
    path = two_plates(tmp_path)
    with zipfile.ZipFile(path) as zf:
        root = zf.read(ROOT).decode()
    item = root[root.rindex("<item "):root.index("</build>")]
    change(path, ROOT, item, "")
    out = fab_project.show(path)
    assert [o["name"] for o in out["objects"]] == ["Body"]
    assert len(out["parts"]) == 3 and out["plates"][1]["objects"] == []


def test_names_are_cleaned_and_cut(tmp_path):
    out = fab_project.show(one(tmp_path, {"name": "n" * 100}))
    assert out["parts"][0]["name"] == "n" * 64


# --- paint ----------------------------------------------------------------------------------

def test_whole_face_paint_is_read(tmp_path):
    slots = [1, 2, 3, 16] + [0] * 32
    (mesh,) = meshes_of(one(tmp_path, {"mesh": box(10, 10, 10, slots=slots)})).values()
    assert list(mesh.slots) == slots and mesh.split == 0 and mesh.other_paint == {}


def test_split_paint_is_counted(tmp_path):
    path = one(tmp_path, {"attrs": {0: 'paint_color="8C4C0"'}})
    (mesh,) = meshes_of(path).values()
    assert mesh.split == 1 and mesh.slots[0] == 0
    assert fab_project.show(path)["parts"][0]["split"] == 1


def test_support_paint_is_counted(tmp_path):
    path = one(tmp_path, {"attrs": {0: 'paint_supports="4"', 5: 'paint_supports="8"'}})
    (mesh,) = meshes_of(path).values()
    assert mesh.other_paint == {"paint_supports": 2}
    assert fab_project.show(path)["parts"][0]["other_paint"] == {"paint_supports": 2}


@pytest.mark.parametrize("code", ["zz", "3"])
def test_unknown_paint_code_is_refused(tmp_path, code):
    with pytest.raises(FabError, match="paint_color"):
        fab_project.show(one(tmp_path, {"attrs": {0: f'paint_color="{code}"'}}))


# --- refusals -------------------------------------------------------------------------------

def test_model_only_file_is_refused(tmp_path):
    path = build_project(tmp_path / "bare.3mf", [{"name": "A", "parts": [{"mesh": box(1, 1, 1)}]}],
                         plates=[], settings=None)
    with pytest.raises(FabError, match="holds no project settings"):
        fab_project.load(path)


def test_part_without_a_mesh_is_refused(tmp_path):
    path = change(one(tmp_path), CONFIG, '<part id="1"', '<part id="9"')
    with pytest.raises(FabError, match="no mesh"):
        fab_project.load(path)


def test_component_that_names_a_missing_mesh_is_refused(tmp_path):
    path = change(one(tmp_path), FIRST, '<object id="1"', '<object id="7"')
    with pytest.raises(FabError, match="no mesh"):
        fab_project.show(path)


@pytest.mark.parametrize("transform", [
    "1 0 0 0 1 0 0 0 1 0 0", "1 0 0 0 1 0 0 0 1 0 0 nan", "1 0 0 0 1 0 0 0 1 0 0 1e999",
    "1 0 0 0 1 0 0 0 0 0 0 0", "1 0 0 0 1 0 0 0 1 0 0 x"])
def test_bad_transform_is_refused(tmp_path, transform):
    with pytest.raises(FabError, match="transform"):
        fab_project.load(one(tmp_path, {"transform": transform}))


@pytest.mark.parametrize("value", ["nan", "1e999", "1000001", "x"])
def test_vertex_not_finite_or_past_1e6_mm_is_refused(tmp_path, value):
    path = change(one(tmp_path), FIRST, '<vertex x="-5.000000"', f'<vertex x="{value}"')
    with pytest.raises(FabError, match="vertex"):
        meshes_of(path)


@pytest.mark.parametrize("index", ["99", "-1", "99999999999"])
def test_triangle_index_out_of_range_is_refused(tmp_path, index):
    path = change(one(tmp_path), FIRST, '<triangle v1="', f'<triangle v1="{index}" was="')
    with pytest.raises(FabError, match="triangle"):
        meshes_of(path)


@pytest.mark.parametrize("entry,old,new", [
    (ROOT, "<resources>", '<resources><object id="2" type="model"/>'),
    (FIRST, "<resources>", '<resources><object id="1" type="model"/>'),
    (CONFIG, "<config>", '<config><object id="2"/>'),
    (CONFIG, "</part>", '</part><part id="1"/>'),
])
def test_two_objects_with_one_id_are_refused(tmp_path, entry, old, new):
    path = change(one(tmp_path), entry, old, new)
    with pytest.raises(FabError, match="one id"):
        fab_project.show(path)


def test_component_of_a_component_in_a_mesh_entry_is_refused(tmp_path):
    path = change(one(tmp_path), FIRST, "<mesh>",
                  '<components><component objectid="1"/></components><mesh>')
    with pytest.raises(FabError, match="component of a component"):
        fab_project.show(path)


def test_component_of_a_component_is_refused(tmp_path):
    path = build_project(tmp_path / "two.3mf", [
        {"name": "A", "parts": [{"mesh": box(1, 1, 1)}]},
        {"name": "B", "parts": [{"mesh": box(1, 1, 1)}]},
    ], plates=[], settings=settings_for())
    change(path, ROOT, 'p:path="/3D/Objects/object_2.model" objectid="3"', 'objectid="2"')
    change(path, CONFIG, '<part id="3"', '<part id="2"')
    with pytest.raises(FabError, match="component of a component"):
        fab_project.load(path)


@pytest.mark.parametrize("copies", [1, 200])
def test_200_parts_are_read(tmp_path, copies):
    assert fab_project.load(one(tmp_path, copies=copies)).objects[0]["copies"] == copies


def test_too_many_parts_or_plates_are_refused(tmp_path):
    with pytest.raises(FabError, match="200 parts"):
        fab_project.load(one(tmp_path, copies=201))
    mesh = box(1, 1, 1)
    pair = build_project(tmp_path / "p.3mf", [{"name": "A", "parts": [{"mesh": mesh}] * 2,
                                               "copies": 101}],
                         plates=[], settings=settings_for())
    change(pair, CONFIG, '<part id="1" subtype="normal_part">'
           '<metadata key="name" value="piece"/></part>', "")
    with pytest.raises(FabError, match="200 parts"):
        fab_project.load(pair)
    plates = build_project(tmp_path / "q.3mf", [{"name": "A", "parts": [{"mesh": mesh}]}],
                           plates=[{"name": str(n), "objects": []} for n in range(37)],
                           settings=settings_for())
    with pytest.raises(FabError, match="36 plates"):
        fab_project.load(plates)


def test_entry_named_MODEL_still_counts_triangles(tmp_path, monkeypatch):
    path = upper(one(tmp_path))
    monkeypatch.setattr(fab_slice, "MAX_PROJECT_TRIANGLES", 35)
    with pytest.raises(FabError, match="too large"):
        meshes_of(path)


def test_project_past_the_stl_triangle_limit_still_loads(tmp_path, monkeypatch):
    path = one(tmp_path)
    monkeypatch.setattr(fab_slice, "MAX_TRIANGLES", 35)
    assert fab_project.show(path)["parts"][0]["faces"] == 36


def test_too_many_objects_are_refused(tmp_path):
    extra = "".join(f'<object id="{n}" type="model"/>' for n in range(100, 1100))
    path = change(one(tmp_path), ROOT, "<resources>", "<resources>" + extra)
    with pytest.raises(FabError, match="too many objects"):
        fab_project.load(path)


def test_too_many_vertices_are_refused(tmp_path, monkeypatch):
    path = change(one(tmp_path), FIRST, "<vertices>",
                  "<vertices>" + '<vertex x="0" y="0" z="0"/>' * 100)
    monkeypatch.setattr(fab_slice, "MAX_PROJECT_TRIANGLES", 36)
    with pytest.raises(FabError, match="too large"):
        meshes_of(path)


def test_each_entry_is_parsed_once(tmp_path, monkeypatch):
    path = two_plates(tmp_path)
    project = fab_project.load(path)
    seen, real = [], fab_project._parse

    def counting(zf, info, *args):
        seen.append(info.filename)
        return real(zf, info, *args)

    monkeypatch.setattr(fab_project, "_parse", counting)
    meshes = fab_project.read_meshes(path, {(p.entry, p.mesh_id) for p in project.parts})
    assert len(meshes) == 4
    assert sorted(seen) == [FIRST, "3D/Objects/object_2.model"]


def test_doctype_in_a_model_is_refused(tmp_path):
    path = change(upper(one(tmp_path)), UPPER, "?>", '?><!DOCTYPE model [<!ENTITY a "a">]>')
    with pytest.raises(SliceError, match="DOCTYPE"):
        fab_project.show(path)


def test_broken_model_xml_is_refused(tmp_path):
    path = change(upper(one(tmp_path)), UPPER, "</model>", "")
    with pytest.raises(FabError, match="not valid XML"):
        fab_project.show(path)


# --- command line ---------------------------------------------------------------------------

def database():
    """Every row of the database, as SQL text."""
    conn = fab_db.connect()
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@pytest.fixture
def env(capsys, monkeypatch):
    before = database()

    def run(*argv, stdin=None):
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin)))
        code = fab.main(list(argv))
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return fab_db.workspace(), run, before


def test_cli_show(env):
    folder, run, before = env
    two_plates(folder)
    code, out, err = run("project", "show", "--input", "two.3mf")
    assert code == 0, err
    assert len(json.loads(out)["parts"]) == 4
    assert database() == before


def test_cli_show_takes_an_odd_path_on_stdin(env):
    folder, run, _ = env
    two_plates(folder, "it's two.3mf")
    code, _, err = run("project", "show", "--stdin-json", stdin={"input": "it's two.3mf"})
    assert code == 0, err


def test_cli_show_refuses_an_stl(env):
    folder, run, _ = env
    (folder / "a.stl").write_bytes(b"solid x\nendsolid x\n")
    code, _, err = run("project", "show", "--input", "a.stl")
    assert code == 2 and ".3mf" in err

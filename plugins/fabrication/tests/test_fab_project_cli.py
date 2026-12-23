"""`project swap`: preview, approval, and the written project. No slicer is involved."""

from __future__ import annotations

import io
import json
import sys
import xml.etree.ElementTree as ET
import zipfile

import fab
import fab_3mf
import fab_db
import fab_mesh
import fab_plates
import fab_project
import pytest
from project_fixtures import box, build_project, settings_for
from test_fab_slice_presets import profiles  # noqa: F401 - a fixture

DID = "2026-12-07-test-dragon"
OTHER = "2026-12-08-other-dragon"
PLA = "Bambu PLA Basic @BBL P2S"
SETTINGS = "Metadata/project_settings.config"
CONFIG = "Metadata/model_settings.config"
ROOT = "3D/3dmodel.model"
TURNED = "1 0 0 0 0 1 0 -1 0 0 0 0"   # a quarter turn about x


class Env:
    def __init__(self, ws, capsys, monkeypatch):
        self.ws, self.capsys, self.monkeypatch = ws, capsys, monkeypatch

    def run(self, *argv, stdin=None):
        if stdin is not None:
            self.monkeypatch.setattr(sys, "stdin", io.StringIO(
                stdin if isinstance(stdin, str) else json.dumps(stdin)))
        code = fab.main(list(argv))
        cap = self.capsys.readouterr()
        return code, cap.out, cap.err

    def swap(self, request, approved=None, design=DID):
        extra = ["--approved", approved] if approved else []
        return self.run("project", "swap", "--design", design, "--stdin-json", *extra,
                        stdin=request)

    def preview(self, request):
        code, out, err = self.swap(request)
        assert code == 0, err
        return json.loads(out)

    def write(self, request):
        digest = self.preview(request)["digest"]
        code, out, err = self.swap(request, digest)
        assert code == 0, err
        return json.loads(out)

    def refused(self, request, words, approved=None):
        code, out, err = self.swap(request, approved)
        assert code == 2, out + err
        assert words in json.loads(err)["error"], err

    def outputs(self):
        return sorted((self.ws / "exports" / DID).glob("*.3mf"))

    def project(self, objects=None, *, plates=None, settings=None, name="x.3mf"):
        objects = objects or [
            {"name": "Body", "parts": [
                {"mesh": box(40, 40, 40), "name": "shell"},
                {"mesh": box(10, 10, 10), "name": "infill", "subtype": "modifier_part"}]},
            {"name": "Spring", "extruder": 4, "at": (435.2, 128, 20),
             "parts": [{"mesh": box(8, 8, 30), "name": "coil"}]}]
        plates = plates or [{"name": f"P{i}", "objects": [i]}
                            for i in range(1, len(objects) + 1)]
        build_project(self.ws / "exports" / name, objects, plates=plates,
                      settings=settings or settings_for())
        return f"exports/{name}"

    def one(self, mesh, name="x.3mf", settings=None, extruder=1, **part):
        """A project of one object with one part, resting on the plate."""
        return self.project([{"name": "Body", "extruder": extruder, "parts": [
            {"mesh": mesh, "name": "shell", **part}]}], name=name, settings=settings)

    def new(self, mesh, name="y.3mf", settings=None, extruder=1, at=(0, 0, 0), **part):
        """A file with one mesh, as a 3MF."""
        build_project(self.ws / "exports" / name, [
            {"name": "n", "at": at, "extruder": extruder, "parts": [{"mesh": mesh, **part}]}],
            plates=[], settings=settings)
        return f"exports/{name}"

    def stl(self, mesh, name="y.stl"):
        v, t = mesh.vertices, mesh.triangles
        fab_mesh.write_stl(self.ws / "exports" / name, fab_mesh.Mesh(
            [tuple(v[i:i + 3]) for i in range(0, len(v), 3)],
            [tuple(t[i:i + 3]) for i in range(0, len(t), 3)]))
        return f"exports/{name}"


@pytest.fixture
def env(profiles, capsys, monkeypatch):  # noqa: F811
    ws = fab_db.workspace()
    (ws / "exports").mkdir()
    for did in (DID, OTHER):
        assert fab.main(["design", "add", "--id", did, "--title", "Dragon", "--kind", "toy"]) == 0
    capsys.readouterr()
    return Env(ws, capsys, monkeypatch)


def request(src, file, number=1, settle=None, **part):
    out = {"input": src, "parts": [{"part": number, "file": file, **part}]}
    if settle is not None:
        out["settle"] = settle
    return out


def entries(path):
    with zipfile.ZipFile(path) as zf:
        return {i.filename: zf.read(i) for i in zf.infolist()}


def update(path, changed):
    data = {**entries(path), **changed}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, raw in data.items():
            zf.writestr(name, raw)


def written(env, answer, number=1):
    """(part, mesh, world bounds) of one part of the written project."""
    project = fab_project.load(env.ws / answer["output"])
    part = project.parts[number - 1]
    mesh = fab_project.read_meshes(project.path, {(part.entry, part.mesh_id)})[
        (part.entry, part.mesh_id)]
    return part, mesh, fab_project.bounds(mesh, part.world)


def world(env, src, number=1):
    return written(env, {"output": src}, number)[2]


def near(got, want, tol=1e-4):
    assert [v for side in got for v in side] == pytest.approx(
        [v for side in want for v in side], abs=tol)


def settings_of(env, answer):
    return json.loads(entries(env.ws / answer["output"])[SETTINGS])


def volume(mesh):
    v, t = mesh.vertices, mesh.triangles
    total = 0.0
    for f in range(0, len(t), 3):
        a, b, c = (v[3 * i:3 * i + 3] for i in t[f:f + 3])
        total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                  + a[2] * (b[0] * c[1] - b[1] * c[0]))
    return total / 6


# --- preview, approval and digest -----------------------------------------------------------

def test_preview_writes_no_project(env):
    answer = env.preview(request(env.project(), env.new(box(40, 40, 40))))
    assert answer["written"] is False and env.outputs() == []
    assert len(answer["digest"]) == 64
    assert answer["pictures"] and all((env.ws / p).is_file() for p in answer["pictures"])
    part = answer["parts"][0]
    assert part["old_size_mm"] == part["new_size_mm"] == [40, 40, 40]
    assert part["placement"]["align"] == "same_size" and part["copies"] == 1


def test_approved_digest_writes(env):
    src = env.project()
    before = (env.ws / src).read_bytes()
    painted = env.new(box(40, 40, 40, [2] * 5 + [0] * 31))
    answer = env.write(request(src, painted, filaments={"1": 1, "2": 2}))
    assert answer["written"] is True
    assert answer["output"] == f"exports/{DID}/{DID}-project-1.3mf"
    assert (env.ws / answer["output"]).is_file() and (env.ws / src).read_bytes() == before
    assert "3D/Objects/object_1.model" in answer["check"]["changed"]


def test_changed_file_after_preview_is_refused(env):
    req = request(env.project(), env.new(box(40, 40, 40)))
    digest = env.preview(req)["digest"]
    env.new(box(40, 40, 41))
    env.refused(req, "changed since the preview", digest)
    assert env.outputs() == []


def test_changed_previous_file_after_preview_is_refused(env):
    req = request(env.one(box(20, 20, 20)), env.new(box(20, 20, 30)), align="file",
                  previous=env.new(box(20, 20, 20), "old.3mf"))
    digest = env.preview(req)["digest"]
    env.new(box(20, 20, 20), "old.3mf", at=(1, 0, 0))
    env.refused(req, "changed since the preview", digest)
    assert env.outputs() == []


def test_file_changed_while_it_is_written_leaves_no_output(env, monkeypatch):
    req = request(env.project(), env.new(box(40, 40, 40)))
    digest = env.preview(req)["digest"]
    real = fab_project.verify

    def verify(*args):
        result = real(*args)
        env.new(box(40, 40, 41))
        return result

    monkeypatch.setattr(fab_project, "verify", verify)
    env.refused(req, "changed since the preview", digest)
    assert env.outputs() == []


def test_digest_of_another_command_or_design_is_refused(env):
    src, new = env.project(), env.new(box(40, 40, 40))
    req = request(src, new)
    digest = env.preview(req)["digest"]
    code, _, err = env.swap(req, digest, design=OTHER)
    assert code == 2 and "changed since the preview" in err
    files = [env.ws / src, env.ws / new]
    assert fab_project.digest("swap", DID, req, files) == digest
    env.refused(req, "changed since the preview",
                fab_project.digest("add", DID, req, files))


# --- placement ------------------------------------------------------------------------------

def test_same_size_lands_on_the_old_place(env):
    src = env.project()
    answer = env.write(request(src, env.new(box(40, 40, 40, at=(-7, 300, 55)))))
    near(written(env, answer)[2], world(env, src))


def test_other_size_needs_align(env):
    req = request(env.project(), env.new(box(40, 40, 50)))
    answer = env.preview(req)
    part = answer["parts"][0]
    assert part["placement"]["needs_align"] is True
    assert part["old_size_mm"] == [40, 40, 40] and part["new_size_mm"] == [40, 40, 50]
    code, _, err = env.swap(req, answer["digest"])
    assert code == 2 and "align" in err and "40 x 40 x 50" in err and "40 x 40 x 40" in err
    assert env.outputs() == []


def test_align_same_center_keeps_center_and_bottom(env):
    src = env.project()
    answer = env.write(request(src, env.new(box(20, 30, 50, at=(9, 9, 9))), align="same_center"))
    near(written(env, answer)[2], [(118, 113, 0), (138, 143, 50)])


def test_align_file_uses_the_previous_file(env):
    src = env.one(box(20, 20, 20))
    previous = env.new(box(20, 20, 20, at=(10, 20, 30)), "old.3mf")
    # the same base and left side as the old file, 10 mm more to the right and 20 mm more up
    new = env.stl(box(30, 20, 40, at=(15, 20, 40)))
    answer = env.write(request(src, new, align="file", previous=previous))
    mesh = written(env, answer)[1]
    near(fab_project.bounds(mesh), [(-10, -10, -10), (20, 10, 30)])


def test_align_file_without_previous_is_refused(env):
    env.refused(request(env.project(), env.new(box(40, 40, 50)), align="file"), "previous")


def test_previous_of_another_size_is_refused(env):
    req = request(env.project(), env.new(box(40, 40, 50)), align="file",
                  previous=env.new(box(40, 40, 41), "old.3mf"))
    env.refused(req, "not the part in the project")


def test_turned_part_same_center_uses_the_plate_down(env):
    src = env.one(box(10, 20, 40), transform=TURNED)
    old = world(env, src)
    answer = env.write(request(src, env.new(box(10, 20, 60, at=(3, 4, 5))), align="same_center"))
    low, high = written(env, answer)[2]
    assert low[2] == pytest.approx(old[0][2], abs=1e-4)
    for axis in (0, 1):
        assert low[axis] + high[axis] == pytest.approx(old[0][axis] + old[1][axis], abs=1e-4)
    assert [h - l for l, h in zip(low, high)] == pytest.approx([10, 60, 20], abs=1e-4)


def test_new_file_transform_is_applied(env):
    src = env.one(box(40, 20, 60))
    new = env.new(box(10, 20, 30), transform="0 2 0 -2 0 0 0 0 2 5 6 7")
    answer = env.preview(request(src, new))
    assert answer["parts"][0]["new_size_mm"] == [40, 20, 60]
    near(written(env, env.write(request(src, new)))[2], world(env, src))


def test_mirrored_new_file_keeps_its_faces_outward(env):
    src = env.one(box(20, 20, 20))
    answer = env.write(request(src, env.new(box(20, 20, 20),
                                            transform="-1 0 0 0 1 0 0 0 1 0 0 0")))
    assert volume(written(env, answer)[1]) == pytest.approx(8000, abs=0.1)


def test_flat_new_file_transform_is_refused(env):
    src = env.one(box(20, 20, 20))
    flat = env.new(box(20, 20, 20), transform="1 0 0 0 1 0 0 0 0 0 0 0")
    env.refused(request(src, flat), "flat")
    # each transform alone is usable, both together are not
    tiny = "0.001 0 0 0 0.001 0 0 0 0.001 0 0 0"
    path = env.ws / env.new(box(20, 20, 20), "z.3mf", transform=tiny)
    root = entries(path)[ROOT].decode().replace("1 0 0 0 1 0 0 0 1 0 0 0", tiny)
    update(path, {ROOT: root.encode()})
    env.refused(request(src, "exports/z.3mf"), "flat")


def test_new_file_vertex_not_finite_or_huge_is_refused(env):
    src = env.one(box(20, 20, 20))
    new = env.new(box(20, 20, 20))
    name = "3D/Objects/object_1.model"
    text = entries(env.ws / new)[name].decode().replace('x="-10.000000"', 'x="nan"', 1)
    update(env.ws / new, {name: text.encode()})
    env.refused(request(src, new), "1e6")
    env.refused(request(src, env.stl(box(1e38, 20, 20))), "1e6")


def test_new_file_with_two_meshes_is_refused(env):
    build_project(env.ws / "exports" / "two.3mf", [
        {"name": "n", "parts": [{"mesh": box(1, 1, 1)}, {"mesh": box(2, 2, 2)}]}],
        plates=[], settings=None)
    env.refused(request(env.project(), "exports/two.3mf"), "one mesh")


# --- paint that is lost ---------------------------------------------------------------------

def lost(env, old_part=None, new_part=None):
    old = dict(old_part or {})
    src = env.one(old.pop("mesh", box(20, 20, 20)), **old)
    given = dict(new_part or {})
    new = env.new(given.pop("mesh", box(20, 20, 20)), **given)
    return env.preview(request(src, new))["parts"][0]["paint_lost"]


def test_unpainted_file_over_a_painted_part_says_paint_lost(env):
    got = lost(env, {"mesh": box(20, 20, 20, [2] * 5 + [0] * 31)})
    assert got["old"]["color"] == 5 and got["new"]["color"] == 0


def test_painted_file_over_a_painted_part_loses_no_color(env):
    painted = box(20, 20, 20, [2] * 5 + [0] * 31)
    src = env.one(painted)
    new = env.new(painted, settings=settings_for())
    assert env.preview(request(src, new))["parts"][0]["paint_lost"]["old"]["color"] == 0


def test_split_paint_on_the_old_part_says_paint_lost(env):
    got = lost(env, {"attrs": {0: 'paint_color="0C"', 1: 'paint_color="4444"'}})
    assert got["old"]["split"] == 1 and got["new"]["split"] == 0


def test_support_paint_on_the_old_part_says_paint_lost(env):
    got = lost(env, {"attrs": {0: 'paint_supports="4"', 1: 'paint_seam="4"'}})
    assert got["old"]["paint_supports"] == 1 and got["old"]["paint_seam"] == 1


def test_split_paint_in_the_new_file_is_reported(env):
    got = lost(env, new_part={"attrs": {0: 'paint_color="4444"'}})
    assert got["new"]["split"] == 1 and got["old"]["split"] == 0


def test_support_paint_in_both_files_is_still_reported(env):
    got = lost(env, {"attrs": {0: 'paint_supports="4"'}},
               {"attrs": {0: 'paint_supports="4"', 1: 'paint_supports="4"'}})
    assert got["old"]["paint_supports"] == 1 and got["new"]["paint_supports"] == 2


# --- G-code ---------------------------------------------------------------------------------

def add_layer(path, kind, gcode=""):
    update(path, {"Metadata/custom_gcode_per_layer.xml": (
        '<?xml version="1.0" encoding="UTF-8"?><custom_gcodes_per_layer><plate>'
        f'<layer top_z="5" type="{kind}" extruder="1" color="" extra="" gcode="{gcode}"/>'
        "</plate></custom_gcodes_per_layer>").encode()})


def test_custom_layer_gcode_is_refused(env):
    src = env.project()
    req = request(src, env.new(box(40, 40, 40)))
    add_layer(env.ws / src, "1", "M400 U1")  # the printer's own pause
    env.preview(req)
    add_layer(env.ws / src, "1")
    env.preview(req)
    add_layer(env.ws / src, "4", "M104 S300")
    env.refused(req, "custom G-code")


def test_changed_start_gcode_is_named_in_the_preview(env):
    src = env.project(settings={**settings_for(), "machine_start_gcode": "M104 S300"})
    answer = env.preview(request(src, env.new(box(40, 40, 40))))
    assert any("machine_start_gcode" in note for note in answer["gcode_changed"])
    same = env.project(settings={**settings_for(), "machine_start_gcode": "; common start"},
                       name="same.3mf")
    assert env.preview(request(same, env.new(box(40, 40, 40))))["gcode_changed"] == []


def test_printer_preset_not_found_adds_a_note(env):
    src = env.project(settings={**settings_for(), "printer_model": "Bambu Lab X9"})
    req = request(src, env.new(box(40, 40, 40)))
    assert env.preview(req)["gcode_changed"] == ["G-code could not be compared"]
    add_layer(env.ws / src, "4", "M104 S300")
    env.refused(req, "custom G-code")


# --- colors and filaments -------------------------------------------------------------------

def test_new_file_part_on_filament_2_keeps_color_2(env):
    src = env.one(box(20, 20, 20))
    new = env.new(box(20, 20, 20), extruder=2, settings=settings_for())
    answer = env.write(request(src, new))
    assert answer["parts"][0]["colours"] == [
        {"paint": 2, "faces": 36, "wanted": "#FFFFFF", "filament": 2, "choice": "proposed"}]
    part, mesh, _ = written(env, answer)
    assert part.filament == 1 and set(mesh.slots) == {2}


def test_own_filament_3_paints_filament_1(env):
    src = env.one(box(20, 20, 20), extruder=3)
    new = env.new(box(20, 20, 20, [2] * 5 + [0] * 31))
    answer = env.write(request(src, new, filaments={"1": 1, "2": 3}))
    part, mesh, _ = written(env, answer)
    assert part.filament == 3
    assert list(mesh.slots).count(1) == 31 and list(mesh.slots).count(0) == 5


def test_plain_file_without_colors_keeps_the_parts_filament(env):
    src = env.one(box(20, 20, 20), extruder=3)
    answer = env.write(request(src, env.stl(box(20, 20, 20))))
    assert answer["parts"][0]["colours"][0]["filament"] == 3
    assert set(written(env, answer)[1].slots) == {0}


def test_bad_color_in_a_file_counts_as_missing(env):
    src = env.one(box(20, 20, 20))
    new = env.new(box(20, 20, 20, [2] * 5 + [0] * 31),
                  settings=settings_for(("#000000", "red; M104")))
    table = env.preview(request(src, new))["parts"][0]["colours"]
    assert [(c["paint"], c["wanted"], c["filament"]) for c in table] == [
        (1, "#000000", 1), (2, None, None)]
    env.refused(request(src, new, colours={"2": "red"}), "color")


def test_color_without_a_filament_is_refused_when_approved(env):
    src = env.one(box(20, 20, 20))
    req = request(src, env.new(box(20, 20, 20)), colours={"1": "#123456"})
    answer = env.preview(req)
    assert answer["parts"][0]["colours"][0]["filament"] is None
    env.refused(req, "paint number 1", answer["digest"])
    assert env.outputs() == []


def test_new_filament_is_added_once_for_two_parts(env):
    wanted = {"1": {"preset": PLA, "colour": "#123456"}}
    src = env.project()
    req = {"input": src, "parts": [
        {"part": 1, "file": env.new(box(40, 40, 40)), "filaments": wanted},
        {"part": 3, "file": env.new(box(8, 8, 30), "z.3mf"), "filaments": wanted}]}
    answer = env.write(req)
    assert [f["number"] for f in answer["filaments_added"]] == [5]
    assert settings_of(env, answer)["filament_colour"][4:] == ["#123456"]
    assert set(written(env, answer, 1)[1].slots) == {5}
    assert set(written(env, answer, 3)[1].slots) == {5}
    assert answer["parts"][1]["colours"][0]["filament"] == 5


def test_existing_duplicate_colors_are_made_distinct(env):
    src = env.one(box(20, 20, 20), settings=settings_for(("#000000", "#000000")))
    answer = env.write(request(src, env.new(box(20, 20, 20))))
    assert answer["recoloured"] == [{"filament": 2, "from": "#000000", "to": "#010101"}]
    assert settings_of(env, answer)["filament_colour"] == ["#000000", "#010101"]


def test_mesh_used_by_two_parts_is_refused(env):
    shared = box(10, 10, 10)
    src = env.project([{"name": "A", "parts": [{"mesh": shared}]},
                       {"name": "B", "parts": [{"mesh": shared}]}])
    env.refused(request(src, env.new(box(10, 10, 10))), "used by 2 parts")


# --- lift, settle and several parts ---------------------------------------------------------

def with_assemble(path):
    config = entries(path)[CONFIG].decode()
    ids = [o.get("id") for o in ET.fromstring(config).findall("object")]
    items = "".join(f'<assemble_item object_id="{i}" instance_id="0" '
                    'transform="1 0 0 0 1 0 0 0 1 0 0 20" offset="0 0 0"/>' for i in ids)
    update(path, {CONFIG: config.replace("</config>", f"<assemble>{items}</assemble></config>")
                  .encode()})


def heights(path):
    root = ET.fromstring(entries(path)[ROOT])
    items = [e for e in root.iter() if e.tag.endswith("}item")]
    assemble = ET.fromstring(entries(path)[CONFIG]).iter("assemble_item")
    return ([float(e.get("transform").split()[-1]) for e in items],
            [float(e.get("transform").split()[-1]) for e in assemble])


def test_lift_is_reported_and_settle_moves_only_that_object_in_z(env):
    src = env.project()
    with_assemble(env.ws / src)
    new = env.new(box(8, 8, 30))
    kept = env.write(request(src, new, 3))
    assert kept["parts"][0]["lift_mm"] == 5 and kept["settle"] is False
    assert heights(env.ws / kept["output"]) == ([20, 20], [20, 20])
    moved = env.write(request(src, new, 3, settle=True))
    assert heights(env.ws / moved["output"]) == ([20, 15], [20, 15])
    assert written(env, moved, 3)[2][0][2] == pytest.approx(0, abs=1e-4)


def test_copies_are_counted(env):
    src = env.project([{"name": "A", "copies": 2, "parts": [{"mesh": box(10, 10, 10)}]}])
    answer = env.preview(request(src, env.new(box(10, 10, 10))))
    assert answer["parts"][0]["copies"] == 2


def two_copies(env, second="1 0 0 0 0 1 0 -1 0 188 128 20"):
    """A part 40 mm high in two copies; the second is turned, so it floats 10 mm up."""
    src = env.project([{"name": "A", "copies": 2, "parts": [{"mesh": box(10, 20, 40)}]}])
    root = entries(env.ws / src)[ROOT].decode()
    old = 'transform="1 0 0 0 1 0 0 0 1 188 128 20"'
    assert root.count(old) == 1
    update(env.ws / src, {ROOT: root.replace(old, f'transform="{second}"').encode()})
    return src


def drawn(env, monkeypatch, req):
    """The preview, and the lowest point of every shape on the plate pictures."""
    lows = []

    def plate_picture(shapes, bed, out):
        lows.extend(round(fab_project.bounds(s["mesh"], s["transform"])[0][2], 3) + 0.0
                    for s in shapes)
        out.write_bytes(b"")

    monkeypatch.setattr(fab_plates, "plate_picture", plate_picture)
    return env.preview(req), lows


@pytest.mark.parametrize("settle, pictured", [(False, [0, 10]), (True, [0, 0])])
def test_every_copy_has_its_own_lift(env, monkeypatch, settle, pictured):
    req = request(two_copies(env), env.new(box(10, 20, 40)), settle=settle)
    answer, lows = drawn(env, monkeypatch, req)
    row = answer["parts"][0]
    assert row["lift_mm"] == 10 and row["lifts_mm"] == [0, 10]
    assert lows == pictured
    done = env.write(req)
    project = fab_project.load(env.ws / done["output"])
    assert [m[11] for m in project.objects[0]["items"]] == ([20, 10] if settle else [20, 20])


def test_sunk_copy_counts_by_its_size(env):
    src = two_copies(env, "1 0 0 0 1 0 0 0 1 188 128 8")  # 12 mm under the plate
    row = env.preview(request(src, env.new(box(10, 20, 40))))["parts"][0]
    assert row["lift_mm"] == -12 and row["lifts_mm"] == [0, -12]


def test_copy_off_the_plate_is_still_pictured(env, monkeypatch):
    src = two_copies(env, "1 0 0 0 1 0 0 0 1 900 128 20")
    answer, lows = drawn(env, monkeypatch, request(src, env.new(box(10, 20, 40))))
    assert lows == [0, 0] and "lifts_mm" not in answer["parts"][0]


def test_new_filament_the_project_has_is_used(env):
    src = env.one(box(20, 20, 20))
    req = request(src, env.new(box(20, 20, 20)),
                  filaments={"1": {"preset": PLA, "colour": "#ffffffff"}})
    answer = env.write(req)
    assert answer["filaments_added"] == []
    assert answer["parts"][0]["colours"] == [
        {"paint": 1, "faces": 36, "wanted": None, "filament": 2, "choice": "chosen"}]
    assert len(settings_of(env, answer)["filament_colour"]) == 4
    assert set(written(env, answer)[1].slots) == {2}


def test_another_preset_with_the_same_color_is_added_and_shaded(env):
    src = env.one(box(20, 20, 20))
    req = request(src, env.new(box(20, 20, 20)), filaments={
        "1": {"preset": "Generic PETG @BBL P2S", "colour": "#FFFFFF"}})
    answer = env.write(req)
    assert [(f["number"], f["colour"]) for f in answer["filaments_added"]] == [(5, "#FEFEFE")]
    assert [c["filament"] for c in answer["recoloured"]] == [5]


def test_mesh_entry_that_cannot_be_rewritten_is_refused_at_the_preview(env):
    src = env.project()
    name = "3D/Objects/object_1.model"
    text = entries(env.ws / src)[name].replace(b'encoding="UTF-8"', b'encoding="ISO-8859-1"')
    assert b"ISO-8859-1" in text
    update(env.ws / src, {name: text})
    env.refused(request(src, env.new(box(40, 40, 40))), "not UTF-8")


def test_two_parts_in_one_request(env):
    src = env.project()
    req = {"input": src, "parts": [
        {"part": 3, "file": env.new(box(8, 8, 36), "z.3mf"), "align": "same_center"},
        {"part": 1, "file": env.new(box(40, 40, 42)), "align": "same_center"}]}
    answer = env.write(req)
    assert [p["part"] for p in answer["parts"]] == [3, 1]
    low, high = written(env, answer, 3)[2]
    assert high[2] - low[2] == pytest.approx(36)
    assert {"3D/Objects/object_1.model", "3D/Objects/object_2.model"} <= set(
        answer["check"]["changed"])


def test_same_part_twice_is_refused(env):
    new = env.new(box(40, 40, 40))
    env.refused({"input": env.project(), "parts": [
        {"part": 1, "file": new}, {"part": 1, "file": new}]}, "twice")


# --- the request ----------------------------------------------------------------------------

def test_file_outside_the_workspace_is_refused(env, tmp_path):
    src, new = env.project(), env.new(box(40, 40, 40))
    outside = tmp_path / "outside.3mf"
    outside.write_bytes((env.ws / new).read_bytes())
    env.refused(request(src, str(outside)), "outside the workspace")
    (env.ws / "exports" / "link.3mf").symlink_to(outside)
    env.refused(request(src, "exports/link.3mf"), "outside the workspace")
    env.refused(request(src, new, previous="../outside.3mf", align="file"),
                "outside the workspace")


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"parts": []}, {"parts": "1"}, {"settle": "yes"}, {"input": 3},
    {"input": "exports/y.stl"}])
def test_unknown_key_and_wrong_type_are_refused(env, change):
    env.stl(box(1, 1, 1))
    req = {**request(env.project(), env.new(box(40, 40, 40))), **change}
    code, _, err = env.swap(req)
    assert code == 2 and "not built" not in err, err


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"part": "1"}, {"part": True}, {"part": 9}, {"file": None},
    {"align": "left"}, {"colours": []}, {"colours": {"0": "#000000"}},
    {"colours": {"7": "#000000"}},
    {"filaments": {"1": 9}}, {"filaments": {"1": True}}, {"filaments": {"1": {"preset": PLA}}},
    {"filaments": {"1": {"preset": "No Such", "colour": "#000000"}}}])
def test_unknown_key_and_wrong_type_in_a_part_are_refused(env, change):
    req = request(env.project(), env.new(box(40, 40, 40)))
    req["parts"][0].update(change)
    code, _, err = env.swap(req)
    assert code == 2 and "not built" not in err, err


def test_no_database_row_is_written(env):
    def dump():
        conn = fab_db.connect()
        try:
            return list(conn.iterdump())
        finally:
            conn.close()

    before = dump()
    env.write(request(env.project(), env.new(box(40, 40, 40))))
    assert dump() == before


def test_painted_file_from_the_color_skill_is_read(env):
    mesh = box(20, 20, 20, [2] * 5 + [1] * 31)
    v, t = mesh.vertices, mesh.triangles
    fab_3mf.write_painted(str(env.ws / "exports" / "c.3mf"),
                          [tuple(v[i:i + 3]) for i in range(0, len(v), 3)],
                          [tuple(t[i:i + 3]) for i in range(0, len(t), 3)], list(mesh.slots))
    answer = env.write(request(env.one(box(20, 20, 20)), "exports/c.3mf",
                               filaments={"1": 1, "2": 4}))
    got = written(env, answer)[1]
    assert list(got.slots).count(4) == 5 and list(got.slots).count(0) == 31


# --- face counts ----------------------------------------------------------------------------

def config_object(path, name="Body"):
    root = ET.fromstring(entries(path)[CONFIG])
    return next(o for o in root.findall("object")
                if o.find("metadata[@key='name']").get("value") == name)


def with_stats(path, faces=36):
    """Face counts as Bambu Studio writes them, on each object and part."""
    root = ET.fromstring(entries(path)[CONFIG])
    for obj in root.findall("object"):
        parts = obj.findall("part")
        normal = sum(p.get("subtype") == "normal_part" for p in parts)
        ET.SubElement(obj, "metadata", face_count=str(faces * normal))
        for part in parts:
            ET.SubElement(part, "mesh_stat", face_count=str(faces), edges_fixed="0")
    update(path, {CONFIG: ET.tostring(root)})


def face_counts(obj):
    """([the object's count], [the count of each part])."""
    return ([m.get("face_count") for m in obj.findall("metadata") if m.get("face_count")],
            [p.find("mesh_stat").get("face_count") for p in obj.findall("part")])


def test_swap_updates_the_face_counts(env):
    src = env.project()
    with_stats(env.ws / src)
    mesh = box(40, 40, 40)
    mesh.triangles, mesh.slots = mesh.triangles[:-3], mesh.slots[:-1]
    answer = env.write(request(src, env.new(mesh)))
    assert face_counts(config_object(env.ws / answer["output"])) == (["35"], ["35", "36"])

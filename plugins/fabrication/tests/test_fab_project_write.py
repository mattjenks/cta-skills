"""Writing a changed project: only the named bytes change, and a failed check leaves no file."""

from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from array import array

import fab_project
import fab_slice
import pytest
from fab_project import Edits, paint_attr, rewrite, verify
from fab_slice import SliceError
from project_fixtures import box, build_project, settings_for

ROOT = "3D/3dmodel.model"
CONFIG = "Metadata/model_settings.config"
SETTINGS = "Metadata/project_settings.config"
FIRST = "3D/Objects/object_1.model"
KEPT = ("Metadata/layer_config_ranges.xml", "Metadata/cut_information.xml",
        "Metadata/filament_sequence.json")
DROPPED = ("Metadata/plate_1.gcode", "Metadata/plate_1.gcode.md5", "Metadata/plate_1.json",
           "Metadata/plate_1.png", "Metadata/top_1.png", "Metadata/pick_1.PNG",
           "Metadata/slice_info.config")


def two_plates(folder):
    return build_project(folder / "two.3mf", [
        {"name": "Body", "parts": [
            {"mesh": box(40, 40, 40), "name": "shell"},
            {"mesh": box(10, 10, 10), "name": "infill", "subtype": "modifier_part"}]},
        {"name": "Spring", "extruder": 4, "parts": [{"mesh": box(8, 8, 30), "name": "coil"}]},
    ], plates=[{"name": "Body", "objects": [1]}, {"name": "Spring", "objects": [2]}],
        settings=settings_for())


def entries(path):
    with zipfile.ZipFile(path) as zf:
        return {i.filename: zf.read(i) for i in zf.infolist()}


def store(path, data):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, raw in data.items():
            zf.writestr(name, raw)
    return path


def update(path, **changed):
    return store(path, {**entries(path), **changed})


def sha(data):
    return hashlib.sha256(data).hexdigest()


def edits(**kw):
    return Edits(**{"meshes": {}, "new_meshes": {}, "root": [], "config": None,
                    "settings": None, **kw})


def swap(mesh=None, own=1, key=(FIRST, 1)):
    return edits(meshes={key: (mesh or box(20, 20, 20), own)})


def written(tmp_path, src, change, count=4):
    dst = tmp_path / "out.3mf"
    rewrite(src, dst, change)
    return dst, verify(src, dst, change, count)


def around(data, oid):
    """The bytes before and after one object's mesh element."""
    at = data.index(f'<object id="{oid}"'.encode())
    start = data.index(b"<mesh>", at)
    end = data.index(b"</mesh>", start) + len(b"</mesh>")
    return data[:start], data[end:]


def test_only_the_named_mesh_changes(tmp_path):
    src = two_plates(tmp_path)
    before = src.read_bytes()
    dst, check = written(tmp_path, src, swap())
    old, new = entries(src), entries(dst)
    assert list(old) == list(new)
    assert [n for n in old if sha(old[n]) != sha(new[n])] == [FIRST]
    assert check == {"unchanged": len(old) - 1, "changed": [FIRST]}
    assert around(old[FIRST], 1) == around(new[FIRST], 1) and old[FIRST] != new[FIRST]
    assert src.read_bytes() == before


def test_paint_attr():
    assert [paint_attr(s, 3) for s in (0, 3, 1, 2, 4, 16)] == [
        "", "", ' paint_color="4"', ' paint_color="8"', ' paint_color="1C"', ' paint_color="DC"']


def test_a_paint_slot_over_16_is_refused():
    with pytest.raises(SliceError):
        paint_attr(17, 1)


def test_written_mesh_reads_back_the_same(tmp_path):
    mesh = box(12.3456789, 7, 9, slots=[0, 1, 2, 3, 4, 2] * 6, at=(1.25, -3, 4))
    dst, _ = written(tmp_path, two_plates(tmp_path), swap(mesh, own=3))
    got = fab_project.read_meshes(dst, {(FIRST, 1)})[(FIRST, 1)]
    assert list(got.vertices) == pytest.approx(list(mesh.vertices), abs=1e-6)
    assert got.triangles == mesh.triangles
    assert list(got.slots) == [0 if s == 3 else s for s in mesh.slots]


def test_a_mesh_longer_than_one_read_is_replaced_whole(tmp_path):
    big = box(1, 1, 1)
    big.triangles = array("i", list(big.triangles) * 200)
    big.slots = array("B", [0]) * (36 * 200)
    src = build_project(tmp_path / "big.3mf", [
        {"name": "A", "parts": [{"mesh": big}, {"mesh": box(2, 2, 2)}]}],
        plates=[{"name": "Only", "objects": [1]}], settings=settings_for())
    dst, _ = written(tmp_path, src, swap(big))
    assert around(entries(src)[FIRST], 1) == around(entries(dst)[FIRST], 1)


def test_old_slices_and_pictures_are_dropped(tmp_path):
    src = two_plates(tmp_path)
    ranges = b'<?xml version="1.0"?><objects></objects>'
    update(src, **{n: b"x" for n in DROPPED}, **{KEPT[0]: ranges, KEPT[1]: b"<c/>",
                                                 KEPT[2]: b"{}"})
    dst, check = written(tmp_path, src, edits())
    assert not set(DROPPED) & set(entries(dst))
    assert set(KEPT) <= set(entries(dst))
    assert check["changed"] == []


def test_config_keeps_every_other_field(tmp_path):
    src = two_plates(tmp_path)
    extra = "".join(f'<metadata key="{k}" value="{v}"/>' for k, v in (
        ("gcode_file", "Metadata/plate_1.gcode"), ("thumbnail_file", "Metadata/plate_1.png"),
        ("pattern_bbox_file", "Metadata/plate_1.json"), ("gcode_file", ""), ("locked", "false")))
    text = entries(src)[CONFIG].decode().replace("<plate>", "<plate>" + extra, 1)
    update(src, **{CONFIG: text.encode()})
    config = ET.fromstring(text)
    fab_project.tidy_config(config)
    dst, check = written(tmp_path, src, edits(config=ET.tostring(config)))
    expected = ET.fromstring(text)
    plate = expected.find("plate")
    for meta in list(plate)[:3]:
        plate.remove(meta)

    def tree(elem):
        return elem.tag, elem.attrib, [tree(child) for child in elem]

    assert tree(ET.fromstring(entries(dst)[CONFIG])) == tree(expected)
    assert check["changed"] == [CONFIG]


def test_new_settings_replace_the_old(tmp_path):
    src = two_plates(tmp_path)
    new = entries(src)[SETTINGS].replace(b'"PLA"', b'"PETG"')
    dst, check = written(tmp_path, src, edits(settings=new))
    assert entries(dst)[SETTINGS] == new and check["changed"] == [SETTINGS]


def test_a_comment_holding_mesh_text_is_not_matched(tmp_path):
    src = two_plates(tmp_path)
    note = b'<!-- <object id="1"><mesh></mesh></object> </resources> -->'
    old = entries(src)[FIRST].replace(b"<resources>", b"<resources>" + note)
    old = old.replace(b'type="model"><mesh>', b'type="model"><mesh>' + note, 1)
    update(src, **{FIRST: old})
    dst, _ = written(tmp_path, src, swap())
    new = entries(dst)[FIRST]
    head = old.index(b"<mesh>", old.index(note) + len(note))
    tail = old.index(b"</mesh></object>", head + len(note) + 6) + len(b"</mesh>")
    assert new.startswith(old[:head]) and new.endswith(old[tail:])
    assert new.count(note) == 1


def test_namespace_prefix_other_than_p(tmp_path):
    src = two_plates(tmp_path)
    data = entries(src)
    data[ROOT] = data[ROOT].replace(b"xmlns:p=", b"xmlns:prod=").replace(b"p:path", b"prod:path")
    data[FIRST] = re.sub(rb"<(/?)(?=[a-z])", rb"<\1m:", data[FIRST]).replace(
        b"xmlns=", b"xmlns:m=").replace(b"<m:?xml", b"<?xml")
    store(src, data)
    extra = edits(meshes={(FIRST, 1): (box(20, 20, 20), 1)},
                  new_meshes={FIRST: [(90, box(1, 1, 1), 1)]})
    dst, _ = written(tmp_path, src, extra)
    new = entries(dst)[FIRST]
    assert b'<m:object id="90"' in new and not re.search(rb"<(mesh|vertex|triangle|object)\b", new)
    assert len(fab_project.read_meshes(dst, {(FIRST, 90)})[(FIRST, 90)].slots) == 36


def inline_project(tmp_path):
    """One object whose mesh sits in the root model."""
    src = build_project(tmp_path / "in.3mf", [{"name": "A", "parts": [{"mesh": box(4, 4, 4)}]}],
                        plates=[{"name": "Only", "objects": [1]}], settings=settings_for())
    data = entries(src)
    mesh = data.pop(FIRST)
    mesh = mesh[mesh.index(b"<object"):mesh.index(b"</resources>")]
    data[ROOT] = data[ROOT].replace(b"<resources>", b"<resources>" + mesh).replace(
        b' p:path="/3D/Objects/object_1.model"', b"")
    del data["3D/_rels/3dmodel.model.rels"]
    return store(src, data)


def test_mesh_inside_the_root_model(tmp_path):
    src = inline_project(tmp_path)
    old = entries(src)[ROOT]
    at = old.index(b'printable="1"')
    change = edits(meshes={(ROOT, 1): (box(6, 6, 6), 1)},
                   new_meshes={ROOT: [(50, box(1, 1, 1), 1)]},
                   root=[(at, at + len(b'printable="1"'), b'printable="0"')])
    dst, _ = written(tmp_path, src, change)
    new = entries(dst)[ROOT]
    assert b'printable="0"' in new
    assert new.index(b'<object id="50"') < new.index(b'<object id="1"')
    meshes = fab_project.read_meshes(dst, {(ROOT, 1), (ROOT, 50)})
    assert fab_project.bounds(meshes[(ROOT, 1)])[1] == pytest.approx([3, 3, 3])


def test_root_text_outside_the_splices_is_the_same(tmp_path):
    src = two_plates(tmp_path)
    old = entries(src)[ROOT].replace(b"\n", b"\r\n  <!-- kept -->", 1)
    old = b"\xef\xbb\xbf" + old
    update(src, **{ROOT: old})
    a = old.index(b"<build>") + len(b"<build>")
    b = old.index(b"</build>")
    change = edits(root=[(b, b, b"<!--2-->"), (a, a, b"<!--1-->")])
    dst, _ = written(tmp_path, src, change)
    assert entries(dst)[ROOT] == old[:a] + b"<!--1-->" + old[a:b] + b"<!--2-->" + old[b:]


@pytest.mark.parametrize("splices", [[(10, 20, b""), (15, 25, b"")], [(10, 20, b""), (12, 12, b"")],
                                     [(5, 4, b"")], [(-1, 3, b"")], [(0, 10 ** 9, b"")]])
def test_bad_splices_are_refused(tmp_path, splices):
    src = two_plates(tmp_path)
    with pytest.raises(SliceError, match="splice"):
        rewrite(src, tmp_path / "out.3mf", edits(root=splices))
    assert not (tmp_path / "out.3mf").exists()


def test_new_meshes_join_an_object_entry(tmp_path):
    src = two_plates(tmp_path)
    change = edits(new_meshes={FIRST: [(90, box(1, 2, 3, slots=[2] * 36), 2),
                                       (91, box(1, 1, 1), 1)]})
    dst, _ = written(tmp_path, src, change)
    old, new = entries(src)[FIRST], entries(dst)[FIRST]
    at = old.index(b"</resources>")
    assert new.startswith(old[:at]) and new.endswith(old[at:])
    got = fab_project.read_meshes(dst, {(FIRST, 90), (FIRST, 91)})
    assert set(got[(FIRST, 90)].slots) == {0}  # its own filament needs no attribute


@pytest.mark.parametrize("change", [
    edits(new_meshes={FIRST: [(1, box(1, 1, 1), 1)]}),
    edits(new_meshes={FIRST: [(90, box(1, 1, 1), 1), (90, box(1, 1, 1), 1)]}),
    edits(meshes={(FIRST, 77): (box(1, 1, 1), 1)}),
    edits(meshes={("3D/Objects/none.model", 1): (box(1, 1, 1), 1)}),
])
def test_a_mesh_that_does_not_fit_the_entry_is_refused(tmp_path, change):
    src = two_plates(tmp_path)
    with pytest.raises(SliceError):
        rewrite(src, tmp_path / "out.3mf", change)
    assert not (tmp_path / "out.3mf").exists()


def test_an_entry_in_another_encoding_is_refused(tmp_path):
    src = two_plates(tmp_path)
    old = entries(src)[FIRST].replace(b'encoding="UTF-8"', b'encoding="ISO-8859-1"')
    update(src, **{FIRST: old})
    with pytest.raises(SliceError, match="UTF-8"):
        rewrite(src, tmp_path / "out.3mf", swap())
    assert not (tmp_path / "out.3mf").exists()


def test_relationships_to_dropped_entries_go(tmp_path):
    src = two_plates(tmp_path)
    link = b'<Relationship Target="%s" Id="%s" Type="t"/>'
    rels = entries(src)["_rels/.rels"].replace(
        b"</Relationships>", link % (b"/Metadata/plate_1.png", b"rel-2") + b"</Relationships>")
    near = (b'<?xml version="1.0"?>\n<Relationships>'
            + link % (b"plate_1.gcode", b"rel-1") + b"</Relationships>")
    update(src, **{"_rels/.rels": rels, "Metadata/plate_1.png": b"p",
                   "Metadata/plate_1.gcode": b"g",
                   "Metadata/_rels/model_settings.config.rels": near})
    dst, check = written(tmp_path, src, edits())
    old, new = entries(src), entries(dst)
    assert new["_rels/.rels"] == old["_rels/.rels"].replace(
        link % (b"/Metadata/plate_1.png", b"rel-2"), b"")
    assert b"/3D/3dmodel.model" in new["_rels/.rels"]
    assert b"gcode" not in new["Metadata/_rels/model_settings.config.rels"]
    assert new["3D/_rels/3dmodel.model.rels"] == old["3D/_rels/3dmodel.model.rels"]
    assert check["changed"] == ["Metadata/_rels/model_settings.config.rels", "_rels/.rels"]


@pytest.mark.parametrize("entry", [FIRST, CONFIG, "[Content_Types].xml"])
def test_verify_catches_a_changed_neighbor(tmp_path, entry):
    src = two_plates(tmp_path)
    dst = tmp_path / "out.3mf"
    change = swap()
    rewrite(src, dst, change)
    data = entries(dst)
    if entry == FIRST:  # the other object in the changed entry
        at = data[entry].index(b'<object id="2"')
        data[entry] = data[entry][:at] + data[entry][at:].replace(b'x="', b'x="1', 1)
    else:
        data[entry] += b" "
    store(dst, data)
    with pytest.raises(SliceError):
        verify(src, dst, change, 4)
    assert not dst.exists()


def test_verify_refuses_paint_above_the_count(tmp_path):
    src = two_plates(tmp_path)
    dst = tmp_path / "out.3mf"
    change = swap(box(2, 2, 2, slots=[5] * 36))
    rewrite(src, dst, change)
    with pytest.raises(SliceError, match="filament 5"):
        verify(src, dst, change, 4)
    assert not dst.exists()


def test_verify_never_removes_the_source(tmp_path):
    src = two_plates(tmp_path)
    with pytest.raises(SliceError):
        verify(src, src, swap(), 4)
    assert src.exists()


def test_failed_check_or_error_removes_the_output(tmp_path):
    src = two_plates(tmp_path)
    before = src.read_bytes()
    dst = tmp_path / "out.3mf"
    bad = box(1, 1, 1)
    bad.slots = bad.slots[:3]  # fails part of the way through the write
    with pytest.raises(IndexError):
        rewrite(src, dst, swap(bad))
    assert not dst.exists()
    holes = box(1, 1, 1)
    holes.triangles[0] = 999  # written, then the read back fails
    change = swap(holes)
    rewrite(src, dst, change)
    with pytest.raises(fab_project.FabError):
        verify(src, dst, change, 4)
    assert not dst.exists() and src.read_bytes() == before


def test_existing_output_is_refused(tmp_path):
    src = two_plates(tmp_path)
    dst = tmp_path / "out.3mf"
    dst.write_bytes(b"mine")
    before = src.read_bytes()
    for target in (dst, src):
        with pytest.raises(SliceError, match="already exists"):
            rewrite(src, target, swap())
    assert dst.read_bytes() == b"mine" and src.read_bytes() == before


def test_result_over_the_model_limit_is_refused(tmp_path, monkeypatch):
    src = two_plates(tmp_path)
    big = box(1, 1, 1)
    big.triangles = array("i", list(big.triangles) * 100)
    big.slots = array("B", [0]) * 3600
    monkeypatch.setattr(fab_slice, "MAX_MODEL_BYTES", 50_000)
    with pytest.raises(SliceError, match="too large"):
        rewrite(src, tmp_path / "out.3mf", swap(big))
    assert not (tmp_path / "out.3mf").exists()


def test_an_output_that_cannot_be_written_is_a_tool_failure(tmp_path):
    with pytest.raises(fab_project.FabDbError, match="cannot write"):
        rewrite(two_plates(tmp_path), tmp_path / "none" / "out.3mf", swap())


def test_a_self_closing_mesh_is_replaced(tmp_path):
    src = two_plates(tmp_path)
    old = entries(src)[FIRST]
    old = old.replace(b"</resources>",
                      b'<object id="7" type="model"><mesh/></object></resources>')
    update(src, **{FIRST: old})
    dst, _ = written(tmp_path, src, swap(key=(FIRST, 7)))
    new = entries(dst)[FIRST]
    at = old.index(b"<mesh/>")
    assert new.startswith(old[:at]) and new.endswith(old[at + len(b"<mesh/>"):])


# --- the check does not trust the writer ----------------------------------------------------


def test_verify_without_the_source_still_removes_the_output(tmp_path):
    src = two_plates(tmp_path)
    dst = tmp_path / "out.3mf"
    rewrite(src, dst, swap())
    src.unlink()
    with pytest.raises(SliceError):
        verify(src, dst, swap(), 4)
    assert not dst.exists()


def refused(tmp_path, src, change, match="differs|expected|relationship"):
    dst = tmp_path / "out.3mf"
    rewrite(src, dst, change)
    with pytest.raises(SliceError, match=match):
        verify(src, dst, change, 4)
    assert not dst.exists()


def bad_splicer(monkeypatch, damage):
    """A writer that also damages the first object entry."""
    real = fab_project._spliced

    def spliced(fh, splices, name):
        if name != FIRST or not splices:  # damage the write only
            return real(fh, splices, name)
        return iter([damage(b"".join(real(fh, splices, name)))])

    monkeypatch.setattr(fab_project, "_spliced", spliced)


def neighbor_vertex(data):
    at = data.index(b'<object id="2"')
    return data[:at] + data[at:].replace(b'x="', b'x="1', 1)


@pytest.mark.parametrize("damage", [
    neighbor_vertex,
    lambda data: data.replace(b'unit="millimeter"', b'unit="inch"'),
    lambda data: data.replace(b'<object id="1" type="model">', b'<object id="1" type="other">'),
    lambda data: data + b"<!-- more -->",
])
def test_verify_catches_a_writer_that_changes_bytes_outside_the_edit(tmp_path, monkeypatch,
                                                                     damage):
    bad_splicer(monkeypatch, damage)
    refused(tmp_path, two_plates(tmp_path), swap())


def test_verify_catches_a_writer_that_drops_too_much(tmp_path, monkeypatch):
    src = two_plates(tmp_path)
    update(src, **{KEPT[1]: b"<c/>"})
    monkeypatch.setattr(fab_project, "_DROPPED", re.compile(r"Metadata/cut_information\.xml"))
    refused(tmp_path, src, swap())


def test_verify_catches_a_writer_that_drops_too_little(tmp_path, monkeypatch):
    src = two_plates(tmp_path)
    update(src, **{DROPPED[3]: b"p"})
    monkeypatch.setattr(fab_project, "_DROPPED", re.compile("nothing"))
    refused(tmp_path, src, swap())


@pytest.mark.parametrize("picture", [False, True])
def test_verify_catches_a_writer_that_drops_a_live_relationship(tmp_path, monkeypatch, picture):
    src = two_plates(tmp_path)
    if picture:
        update(src, **{DROPPED[3]: b"p"})
    real = fab_project._plan

    def plan(zf, by_name, change):
        out = real(zf, by_name, change)
        data = zf.read("_rels/.rels")
        start = data.index(b"<Relationship ")
        cut = (start, data.index(b"/>", start) + 2, lambda: iter(()))
        return [(n, i, d, [cut] if n == "_rels/.rels" else s) for n, i, d, s in out]

    monkeypatch.setattr(fab_project, "_plan", plan)
    refused(tmp_path, src, swap())


@pytest.mark.parametrize("damage", [
    lambda data: data.replace(b"<!--1-->", b"<!--x-->"),
    lambda data: data.replace(b"<!--1-->", b"") + b"<!--1-->",
])
def test_verify_wants_each_root_splice_at_its_place(tmp_path, monkeypatch, damage):
    src = two_plates(tmp_path)
    at = entries(src)[ROOT].index(b"<build>")
    real = fab_project._spliced

    def spliced(fh, splices, name):
        if name != ROOT or not splices:  # damage the write only
            return real(fh, splices, name)
        return iter([damage(b"".join(real(fh, splices, name)))])

    monkeypatch.setattr(fab_project, "_spliced", spliced)
    refused(tmp_path, src, edits(root=[(at, at, b"<!--1-->")]))


def test_verify_wants_a_new_object_among_the_resources(tmp_path, monkeypatch):
    def move(data):
        start = data.index(b'<object id="90"')
        end = data.index(b"</object>", start) + len(b"</object>")
        block, rest = data[start:end], data[:start] + data[end:]
        at = rest.index(b"<build>")
        return rest[:at] + block + rest[at:]

    bad_splicer(monkeypatch, move)
    refused(tmp_path, two_plates(tmp_path), edits(new_meshes={FIRST: [(90, box(1, 1, 1), 1)]}),
            match="resources|differs")


def test_verify_compares_new_config_and_settings_exactly(tmp_path, monkeypatch):
    src = two_plates(tmp_path)
    real = fab_project._plan

    def plan(zf, by_name, change):
        return [(n, i, d + b" " if d is not None else d, s)
                for n, i, d, s in real(zf, by_name, change)]

    monkeypatch.setattr(fab_project, "_plan", plan)
    refused(tmp_path, src, edits(settings=entries(src)[SETTINGS]))


def test_verify_accepts_a_config_that_the_source_lacks(tmp_path):
    src = two_plates(tmp_path)
    data = entries(src)
    config = data.pop(CONFIG)
    store(src, data)
    dst = tmp_path / "out.3mf"
    rewrite(src, dst, edits(config=config))
    assert fab_project._compare(src, dst, edits(config=config))["changed"] == [CONFIG]


def test_pictures_outside_the_metadata_folder_stay(tmp_path):
    src = two_plates(tmp_path)
    stay = ("3D/Textures/a.png", "Auxiliaries/x.png", "Metadata/sub/x.png")
    update(src, **{n: b"p" for n in stay})
    dst, check = written(tmp_path, src, swap())
    assert set(stay) <= set(entries(dst)) and check["changed"] == [FIRST]


def retag(old, new):
    return lambda xml: xml.replace(old, new, 1)


@pytest.mark.parametrize("damage", [
    retag(b'p:UUID="aaa"', b'p:UUID="bbb"'),
    retag(b' type="model"', b' type="model" name="x"'),
    retag(b'type="model"', b'type="other"'),
    retag(b"<mesh>", b'<metadata name="x">1</metadata><mesh>'),
    retag(b"</mesh>", b'</mesh><metadata name="x">1</metadata>'),
])
def test_verify_checks_a_new_object_outside_its_mesh(tmp_path, monkeypatch, damage):
    real = fab_project._object_xml

    def object_xml(*args):
        return iter([damage(b"".join(real(*args)))])

    monkeypatch.setattr(fab_project, "_object_xml", object_xml)
    refused(tmp_path, two_plates(tmp_path),
            edits(new_meshes={FIRST: [(90, box(1, 1, 1), 1)]}, new_attrs={90: ' p:UUID="aaa"'}))


@pytest.mark.parametrize("make, entry", [(two_plates, FIRST), (inline_project, ROOT)])
def test_verify_accepts_a_new_object_with_its_attributes(tmp_path, make, entry):
    written(tmp_path, make(tmp_path), edits(new_meshes={entry: [(90, box(1, 1, 1), 1)]},
                                            new_attrs={90: ' p:UUID="aaa"'}))


@pytest.mark.parametrize("data, want", [
    (b'<item objectid="1"/>', b'<item objectid="1"'),
    (b'<item objectid="1" />x', b'<item objectid="1"'),
    (b'<m:item a=">/" b=\'/>\' \t\r\n/>', b'<m:item a=">/" b=\'/>\''),
    (b'<item a="1"   b="2"  >', b'<item a="1"   b="2"'),
    (b"<item/>", b"<item"), (b"<item >", b"<item"),
    (b'<items a="1"/>', None), (b'<item a="1"', None)])
def test_a_build_item_tag_ends_before_its_close(data, want):
    assert fab_project._item_tag(b"  " + data, 2) == want


def test_a_long_run_of_spaces_in_a_build_item_is_quick():
    spaces = b" " * 1_000_000
    start = time.perf_counter()
    assert fab_project._item_tag(b"<item a='1'" + spaces + b"/>", 0) == b"<item a='1'"
    assert fab_project._item_tag(b"<item" + spaces + b"a='1'>", 0) == (
        b"<item" + spaces + b"a='1'")
    assert time.perf_counter() - start < 2

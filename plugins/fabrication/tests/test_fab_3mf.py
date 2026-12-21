import ast
import zipfile
from pathlib import Path

import pytest

import fab_3mf
import fab_slice

SCRIPT = Path(fab_3mf.__file__)


def two_boxes():
    cube = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
            (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    verts = [(float(x), float(y), float(z)) for x, y, z in cube]
    verts += [(x + 5.0, y, z) for x, y, z in verts]
    return verts, tris + [(a + 8, b + 8, c + 8) for a, b, c in tris]


def write_model(path, body):
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             '<object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/>'
             '<vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices><triangles>'
             f'{body}</triangles></mesh></object></resources></model>')
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("3D/3dmodel.model", model)


def test_slot_codes():
    assert fab_3mf.slot_code(1) is None
    assert fab_3mf.slot_code(2) == "8"
    assert fab_3mf.slot_code(3) == "0C"
    assert fab_3mf.slot_code(4) == "1C"
    assert fab_3mf.slot_code(5) == "2C"
    assert fab_3mf.slot_code(16) == "DC"
    for bad in (0, 17):
        with pytest.raises(ValueError):
            fab_3mf.slot_code(bad)


def test_round_trip(tmp_path):
    verts, tris = two_boxes()
    path = tmp_path / "out.3mf"
    fab_3mf.write_painted(str(path), verts, tris, [1] * 12 + [3] * 12)
    assert fab_slice.painted_slots(path) == {1: 12, 3: 12}
    with zipfile.ZipFile(path) as zf:
        assert set(zf.namelist()) == {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"}
        model = zf.read("3D/3dmodel.model").decode()
    assert 'unit="millimeter"' in model and 'name="Model"' in model
    assert model.count('paint_color="0C"') == 12 and "paint_color=\"4\"" not in model


def test_writer_rejects_mismatch(tmp_path):
    verts, tris = two_boxes()
    with pytest.raises(ValueError):
        fab_3mf.write_painted(str(tmp_path / "a.3mf"), verts, tris, [1])


def test_reader_accepts_bambu_slot_one_code(tmp_path):
    path = tmp_path / "b.3mf"
    write_model(path, '<triangle v1="0" v2="1" v3="2" paint_color="4"/>'
                      '<triangle v1="0" v2="1" v3="2"/>'
                      '<triangle v1="0" v2="1" v3="2" paint_color="8"/>')
    assert fab_slice.painted_slots(path) == {1: 2, 2: 1}


def test_reader_refuses_bomb(tmp_path, monkeypatch):
    path = tmp_path / "bomb.3mf"
    write_model(path, '<triangle v1="0" v2="1" v3="2"/>' * 50)
    monkeypatch.setattr(fab_slice, "MAX_MODEL_BYTES", 200)
    with pytest.raises(fab_slice.SliceError):
        fab_slice.painted_slots(path)


def test_reader_refuses_unknown_code(tmp_path):
    path = tmp_path / "zz.3mf"
    write_model(path, '<triangle v1="0" v2="1" v3="2" paint_color="ZZ"/>')
    with pytest.raises(fab_slice.SliceError):
        fab_slice.painted_slots(path)


def test_reader_refuses_bad_file(tmp_path):
    path = tmp_path / "x.3mf"
    path.write_bytes(b"not a zip")
    with pytest.raises(fab_slice.SliceError):
        fab_slice.painted_slots(path)


def test_writer_is_stdlib_only():
    tree = ast.parse(SCRIPT.read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module)
    assert names <= {"zipfile", "xml.sax.saxutils", "__future__"}

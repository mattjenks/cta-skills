import hashlib
import json

import pytest

import fab
import fab_db
import fab_mesh
from fab_mesh import Mesh

DID = "2026-12-07-test-dragon"


def _build(tris):
    verts, index, faces = [], {}, []
    for tri in tris:
        ids = []
        for p in tri:
            key = tuple(round(c, 6) for c in p)
            if key not in index:
                index[key] = len(verts)
                verts.append(key)
            ids.append(index[key])
        faces.append(tuple(ids))
    return Mesh(verts, faces)


def _box_tris(x0, y0, z0, x1, y1, z1):
    a, b, c, d = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
    e, f, g, h = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
    quads = [
        (a, d, c, b),  # bottom, normal -z
        (e, f, g, h),  # top, normal +z
        (a, b, f, e),  # front, normal -y
        (b, c, g, f),  # right, normal +x
        (c, d, h, g),  # back, normal +y
        (d, a, e, h),  # left, normal -x
    ]
    tris = []
    for q0, q1, q2, q3 in quads:
        tris.append((q0, q1, q2))
        tris.append((q0, q2, q3))
    return tris


def cube(size, origin=(0, 0, 0)):
    ox, oy, oz = origin
    return _build(_box_tris(ox, oy, oz, ox + size, oy + size, oz + size))


def drop_face(mesh, i):
    return Mesh(list(mesh.vertices), [f for k, f in enumerate(mesh.faces) if k != i])


def jitter_vertex(mesh, i, d):
    """Move one corner of triangle i by d mm in x, for that triangle only."""
    verts = list(mesh.vertices)
    faces = list(mesh.faces)
    x, y, z = verts[faces[i][0]]
    verts.append((x + d, y, z))
    faces[i] = (len(verts) - 1, faces[i][1], faces[i][2])
    return Mesh(verts, faces)


def cube_with_recess(size=20, d=6.2, depth=2.2):
    lo, hi = size / 2 - d / 2, size / 2 + d / 2
    boxes = [
        (0, 0, 0, size, lo, depth),
        (0, hi, 0, size, size, depth),
        (0, lo, 0, lo, hi, depth),
        (hi, lo, 0, size, hi, depth),
    ]
    if depth < size:
        boxes.append((0, 0, depth, size, size, size))
    tris = []
    for box in boxes:
        tris.extend(_box_tris(*box))
    return _build(tris)


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def design(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy")
    return DID


def put_stl(mesh, rel=f"exports/{DID}/part.stl"):
    path = fab_db.workspace().resolve() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    fab_mesh.write_stl(path, mesh)
    return path


def validate(capsys, rel=f"exports/{DID}/part.stl", *extra):
    return ok(capsys, "validate", "--design", DID, "--path", rel, *extra)


def put_report(sha, min_wall=0.5, **metrics):
    folder = fab_db.workspace().resolve() / "validation-reports" / DID
    folder.mkdir(parents=True, exist_ok=True)
    data = {"input": "x", "input_sha256": sha,
            "metrics": {"min_wall_mm": min_wall, "thin_share": 0.0, "fragile_parts": 0, **metrics}}
    (folder / f"{DID}-analyze-1.json").write_text(json.dumps(data))


def test_cube_passes_and_lists_not_checked(capsys, design):
    path = put_stl(cube(20))
    out = validate(capsys)
    assert out["verdict"] == "pass"
    assert out["design_id"] == DID and out["path"] == f"exports/{DID}/part.stl"
    assert out["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert set(out["checks"]) == {"watertight", "manifold", "dimensions", "plate_contact", "overhangs",
                                  "magnet_recess", "min_wall", "fragile_features", "collisions", "fit"}
    assert set(out["not_checked"]) >= {"collisions", "fit", "magnet_recess", "min_wall",
                                       "fragile_features", "dimensions"}
    assert out["checks"]["collisions"] == {"verdict": "not_checked", "reason": "not checked automatically"}
    assert out["checks"]["fit"] == out["checks"]["collisions"]


def test_holed_cube_fails(capsys, design):
    put_stl(drop_face(cube(20), 0))
    out = validate(capsys)
    assert out["verdict"] == "fail"
    assert out["checks"]["watertight"]["verdict"] == "fail"


def test_target_and_recess(capsys, design):
    put_stl(cube_with_recess())
    out = validate(capsys, f"exports/{DID}/part.stl", "--target-mm", "20,20,20",
                   "--recess-diameter", "6.2", "--recess-depth", "2.2")
    assert out["checks"]["dimensions"]["verdict"] == "pass"
    assert out["checks"]["magnet_recess"]["verdict"] == "pass"  # the fixture's own seams fail others
    out = validate(capsys, f"exports/{DID}/part.stl", "--target-mm", "30,20,20")
    assert out["checks"]["dimensions"]["verdict"] == "fail" and out["verdict"] == "fail"


def test_matching_analyze_report_used(capsys, design):
    path = put_stl(cube(20))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    put_report(sha, 0.5)
    out = validate(capsys)
    assert out["checks"]["min_wall"]["verdict"] == "fail"
    assert out["checks"]["fragile_features"]["verdict"] == "pass"
    assert out["verdict"] == "fail"
    put_report(sha, 3.0)
    assert validate(capsys)["checks"]["min_wall"]["verdict"] == "pass"
    put_report(sha, 3.0, fragile_parts=2)
    assert validate(capsys)["checks"]["fragile_features"]["verdict"] == "fail"
    put_report("0" * 64, 0.5)
    out = validate(capsys)
    assert out["checks"]["min_wall"]["verdict"] == "not_checked"
    assert "min_wall" in out["not_checked"] and "fragile_features" in out["not_checked"]


def test_writes_nothing(capsys, design):
    put_stl(cube(20))
    root = fab_db.workspace().resolve()
    before = sorted(p.as_posix() for p in root.rglob("*"))
    validate(capsys)
    assert sorted(p.as_posix() for p in root.rglob("*")) == before


def test_bad_inputs(capsys, design, tmp_path):
    root = fab_db.workspace().resolve()
    (root / "notes.txt").write_text("hi")
    (root / "empty.stl").write_bytes(b"")
    outside = tmp_path / "outside.stl"
    fab_mesh.write_stl(outside, cube(20))
    put_stl(cube(20))
    good = f"exports/{DID}/part.stl"
    cases = [
        ["--design", DID, "--path", "notes.txt"],
        ["--design", DID, "--path", str(outside)],
        ["--design", DID, "--path", "empty.stl"],
        ["--design", DID, "--path", "exports"],
        ["--design", DID, "--path", good, "--target-mm", "1,2"],
        ["--design", DID, "--path", good, "--target-mm", "nan,1,1"],
        ["--design", DID, "--path", good, "--recess-diameter", "inf", "--recess-depth", "2"],
        ["--design", DID, "--path", good, "--recess-diameter", "6"],
        ["--design", DID, "--path", good, "--min-wall", "nan"],
        ["--design", "../..", "--path", good],
        ["--design", "2026-12-07-no-such-design", "--path", good],
    ]
    for argv in cases:
        code, _, err = run(capsys, "validate", *argv)
        assert code == 2, argv
        assert "error" in json.loads(err) and "Traceback" not in err, argv


def test_glb_download_is_not_validated_directly(capsys, design):
    rel = f"generated-meshes/{DID}/{DID}-mesh-1.glb"
    path = fab_db.workspace().resolve() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF")
    code, _, err = run(capsys, "validate", "--design", DID, "--path", rel)
    assert code == 2
    assert json.loads(err)["error"] == "--path must be an .stl file"


def _sphere_tris(radius, center_z, segments=24, stacks=12):
    import math
    def pt(i, j):
        phi = math.pi * i / stacks
        th = 2 * math.pi * (j % segments) / segments
        return (radius * math.sin(phi) * math.cos(th), radius * math.sin(phi) * math.sin(th),
                center_z - radius * math.cos(phi))
    tris = []
    for i in range(stacks):
        for j in range(segments):
            a, b, c, d = pt(i, j), pt(i, j + 1), pt(i + 1, j + 1), pt(i + 1, j)
            if i > 0:
                tris.append((a, c, b))
            if i < stacks - 1:
                tris.append((a, d, c))
    return tris


def _cylinder_tris(radius, z0, z1, segments=24):
    import math
    ring = [(radius * math.cos(2 * math.pi * k / segments), radius * math.sin(2 * math.pi * k / segments))
            for k in range(segments)]
    tris = []
    for k in range(segments):
        (x0, y0), (x1, y1) = ring[k], ring[(k + 1) % segments]
        tris.append(((0, 0, z0), (x1, y1, z0), (x0, y0, z0)))
        tris.append(((0, 0, z1), (x0, y0, z1), (x1, y1, z1)))
        tris.append(((x0, y0, z0), (x1, y1, z0), (x1, y1, z1)))
        tris.append(((x0, y0, z0), (x1, y1, z1), (x0, y0, z1)))
    return tris


def sphere_on_cylinder():
    return _build(_sphere_tris(25, 30) + _cylinder_tris(9, 0, 8))


def test_sphere_mesh_is_closed():
    assert fab_mesh.check_watertight(sphere_on_cylinder())["verdict"] == "pass"
    assert fab_mesh.check_watertight(_build(_sphere_tris(25, 25)))["verdict"] == "pass"


def test_brim_sphere_passes(capsys, design):
    put_stl(sphere_on_cylinder())
    out = validate(capsys, f"exports/{DID}/part.stl", "--plate", "brim")
    pc = out["checks"]["plate_contact"]
    assert pc["verdict"] == "pass" and pc["plate"] == "brim"
    assert pc["note"] == "brim width and hold are learned by a test print; this check reads the STL, not the slice"
    assert "brim_mm" not in json.dumps(out)


def test_same_sphere_flat_fails(capsys, design):
    put_stl(sphere_on_cylinder())
    out = validate(capsys)
    pc = out["checks"]["plate_contact"]
    assert pc["verdict"] == "fail" and pc["plate"] == "flat" and pc["share"] < 0.30


def test_brim_with_no_plate_face_fails(capsys, design):
    put_stl(_build(_sphere_tris(25, 25)))
    out = validate(capsys, f"exports/{DID}/part.stl", "--plate", "brim")
    assert out["checks"]["plate_contact"]["verdict"] == "fail"


def test_bad_plate_exit_2(capsys, design):
    put_stl(cube(20))
    code, _, err = run(capsys, "validate", "--design", DID, "--path", f"exports/{DID}/part.stl",
                       "--plate", "raft")
    assert code == 2 and "error" in json.loads(err)

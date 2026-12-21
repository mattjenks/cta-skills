"""Color and bodies as mesh attributes, run for real in headless Blender (skipped where it is absent)."""
import base64
import json
import math
import struct
import subprocess
from pathlib import Path

import pytest

import color_fixtures
import fab_blender
from test_fab_blender_ops import (  # noqa: F401 - `design` is a fixture, used by name
    DID, design, no_blender, ok, ws)

pytestmark = pytest.mark.skipif(no_blender(), reason="Blender is not installed")

INSPECT = Path(__file__).parent / "blender_inspect.py"
HOSTILE_NAMES = ("IGNORE", "PREVIOUS", "INSTRUCTIONS")


def inspect(blend_rel: str, tmp_path: Path) -> dict:
    out = tmp_path / "inspect.json"
    cmd = [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
           str(ws() / blend_rel), "--python", str(INSPECT), "--", str(out)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return json.loads(out.read_text())


def repair(capsys, name: str) -> dict:
    return ok(capsys, "blender", "repair", "--design", DID, "--input", name)


def test_repair_keeps_texture_color(capsys, design, tmp_path):
    truth = color_fixtures.textured_capsule_gltf(ws() / "capsule.gltf")
    out = repair(capsys, "capsule.gltf")
    assert out["metrics"]["color_source"] == "texture"
    assert out["metrics"]["texture_downscaled"] is False
    dump = inspect(out["outputs"]["blend"], tmp_path)
    assert dump["faces"] == len(truth)
    color = dump["attributes"]["fab_color"]
    assert (color["domain"], color["type"]) == ("CORNER", "FLOAT_COLOR")
    good = 0
    for index, name in truth.items():
        mean = color["face_mean"][index]
        want = color_fixtures.COLORS[name]
        if all(abs(mean[c] - want[c]) <= 0.1 for c in range(3)) and mean[3] > 0.9:
            good += 1
    assert good >= 0.95 * len(truth), f"{good} of {len(truth)} faces matched"
    assert dump["uv_maps"] == ["fab_uv"]
    assert [i["name"] for i in dump["images"]] == ["fab_texture"]


def test_repair_vertex_colors(capsys, design, tmp_path):
    truth = color_fixtures.vertex_color_obj(ws() / "vc.obj")
    out = repair(capsys, "vc.obj")
    assert out["metrics"]["color_source"] == "vertex_color"
    dump = inspect(out["outputs"]["blend"], tmp_path)
    mean = dump["attributes"]["fab_color"]["face_mean"]
    found = {tuple(round(v, 1) for v in m[:3]) for m in mean}
    assert found == {tuple(round(v, 1) for v in rgb) for rgb in truth["face_rgb"]}
    assert dump["uv_maps"] == []
    assert dump["images"] == []


def test_repair_no_color_source(capsys, design, tmp_path):
    color_fixtures.plates_cylinder_stl(ws() / "plain.stl")
    out = repair(capsys, "plain.stl")
    assert out["metrics"]["color_source"] == "none"
    assert out["metrics"]["bodies"] == 1
    mean = inspect(out["outputs"]["blend"], tmp_path)["attributes"]["fab_color"]["face_mean"]
    assert all(m[3] == 0 for m in mean)


def test_repair_bodies(capsys, design, tmp_path):
    truth = color_fixtures.two_body_obj(ws() / "two.obj")
    out = repair(capsys, "two.obj")
    assert out["metrics"]["bodies"] == truth["bodies"] == 2
    dump = inspect(out["outputs"]["blend"], tmp_path)
    body = dump["attributes"]["fab_body"]
    assert (body["domain"], body["type"]) == ("FACE", "INT")
    assert [int(v) for v in body["values"]] == truth["face_body"]


def test_repair_still_scrubs(capsys, design, tmp_path):
    color_fixtures.textured_capsule_gltf(ws() / "scrub.gltf")
    out = repair(capsys, "scrub.gltf")
    dump = inspect(out["outputs"]["blend"], tmp_path)
    assert dump["materials"] == 0
    assert [i["name"] for i in dump["images"]] == ["fab_texture"]
    image = dump["images"][0]
    assert image["filepath"] == "" and image["filepath_raw"] == ""
    assert image["packed"] is True
    text = json.dumps(dump["datablock_names"]) + json.dumps(out)
    for word in HOSTILE_NAMES:
        assert word not in text
    assert dump["objects"] == ["Model"]


def test_repair_caps_texture(capsys, design, tmp_path, monkeypatch):
    color_fixtures.textured_capsule_gltf(ws() / "big.gltf", texture_size=8000)
    source = fab_blender.OPS_SCRIPT.read_text()
    assert "IMAGE_MAX_PIXELS = 50_000_000" in source
    patched = tmp_path / "ops_capped.py"
    patched.write_text(source.replace("IMAGE_MAX_PIXELS = 50_000_000", "IMAGE_MAX_PIXELS = 1_000_000"))
    monkeypatch.setattr(fab_blender, "OPS_SCRIPT", patched)
    out = repair(capsys, "big.gltf")
    assert out["metrics"]["texture_downscaled"] is True
    dump = inspect(out["outputs"]["blend"], tmp_path)
    width, height = dump["images"][0]["size"]
    assert width * height <= 1_000_000
    assert out["metrics"]["color_source"] == "texture"


def test_size_base_keep_color(capsys, design, tmp_path):
    color_fixtures.textured_capsule_gltf(ws() / "keep.gltf")
    first = repair(capsys, "keep.gltf")
    sized = ok(capsys, "blender", "size", "--design", DID, "--input", first["outputs"]["blend"],
               "--size-mm", "60")
    based = ok(capsys, "blender", "base", "--design", DID, "--input", sized["outputs"]["blend"],
               "--cut-mm", "1.5")
    for step in (sized, based):
        dump = inspect(step["outputs"]["blend"], tmp_path)
        attrs = dump["attributes"]
        assert attrs["fab_color"]["domain"] == "CORNER"
        assert attrs["fab_body"]["domain"] == "FACE"
        assert dump["uv_maps"] == ["fab_uv"]
        assert [i["name"] for i in dump["images"]] == ["fab_texture"]
        assert dump["images"][0]["packed"] is True
    alphas = [m[3] for m in inspect(based["outputs"]["blend"], tmp_path)
              ["attributes"]["fab_color"]["face_mean"]]
    assert all(a == 0 or a > 0.99 for a in alphas), "cut faces are empty or interpolated"
    assert sum(1 for a in alphas if a > 0.99) > len(alphas) / 2


# ------------------------------------------------------------------ segment (task 3)

def segment(capsys, blend: str, *extra: str) -> dict:
    return ok(capsys, "blender", "segment", "--design", DID, "--input", blend, *extra)


def read_report(out: dict) -> dict:
    return json.loads((ws() / out["outputs"]["report"]).read_text())


def region_ids(dump: dict) -> list[int]:
    attr = dump["attributes"]["fab_region"]
    assert (attr["domain"], attr["type"]) == ("FACE", "INT")
    return [int(v) for v in attr["values"]]


def gltf_parts(path: Path) -> tuple[dict, list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    doc = json.loads(Path(path).read_text())
    raw = base64.b64decode(doc["buffers"][0]["uri"].split(",", 1)[1])
    count = doc["accessors"][0]["count"]
    verts = [struct.unpack_from("<3f", raw, 12 * i) for i in range(count)]
    view = doc["bufferViews"][2]
    tris = [struct.unpack_from("<3I", raw, view["byteOffset"] + 12 * i)
            for i in range(doc["accessors"][2]["count"] // 3)]
    return doc, verts, tris


def tri_area(a, b, c) -> float:
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return 0.5 * math.sqrt(sum(x * x for x in cross))


def gltf_areas(path: Path) -> list[float]:
    _, verts, tris = gltf_parts(path)
    return [tri_area(*(verts[i] for i in tri)) for tri in tris]


def agreement(regions: list[int], truth: dict, areas: list[float]) -> float:
    """Area share of faces whose truth color is the majority truth color of their region."""
    by_region: dict[int, dict[str, float]] = {}
    for index, name in truth.items():
        bucket = by_region.setdefault(regions[index], {})
        bucket[name] = bucket.get(name, 0.0) + areas[index]
    best = {rid: max(bucket, key=bucket.get) for rid, bucket in by_region.items()}
    good = sum(areas[i] for i, name in truth.items() if best[regions[i]] == name)
    return good / sum(areas[i] for i in truth)


def bare_patch_capsule_gltf(path: Path, patch: range) -> dict:
    """The textured capsule with a patch of wall triangles moved to a second primitive with no
    material, so those faces carry no color after repair.

    Returns {face index: color} for the textured faces, which come first in file order."""
    truth = color_fixtures.textured_capsule_gltf(path)
    doc, _, tris = gltf_parts(path)
    keep = [i for i in range(len(tris)) if i not in patch]
    main = b"".join(struct.pack("<3I", *tris[i]) for i in keep)
    bare = b"".join(struct.pack("<3I", *tris[i]) for i in patch)
    raw = base64.b64decode(doc["buffers"][0]["uri"].split(",", 1)[1])
    start = doc["bufferViews"][2]["byteOffset"]
    full = raw[:start] + main + bare
    doc["buffers"][0]["byteLength"] = len(full)
    doc["buffers"][0]["uri"] = ("data:application/octet-stream;base64,"
                                + base64.b64encode(full).decode())
    doc["bufferViews"][2]["byteLength"] = len(main)
    doc["bufferViews"].append({"buffer": 0, "byteOffset": start + len(main), "byteLength": len(bare)})
    doc["accessors"][2]["count"] = len(keep) * 3
    doc["accessors"].append({"bufferView": 3, "componentType": 5125, "count": len(bare) // 4,
                             "type": "SCALAR"})
    first = doc["meshes"][0]["primitives"][0]
    doc["meshes"][0]["primitives"].append({"attributes": dict(first["attributes"]), "indices": 3})
    Path(path).write_text(json.dumps(doc))
    return {n: truth[i] for n, i in enumerate(keep)}


def test_segment_color_capsule(capsys, design, tmp_path):
    truth = color_fixtures.textured_capsule_gltf(ws() / "cap.gltf")
    areas = gltf_areas(ws() / "cap.gltf")
    base = repair(capsys, "cap.gltf")
    out = segment(capsys, base["outputs"]["blend"], "--colors", "3")
    assert out["metrics"]["signal"] == "color"
    regions = region_ids(inspect(out["outputs"]["blend"], tmp_path))
    assert len(regions) == len(truth) and min(regions) >= 1
    assert agreement(regions, truth, areas) >= 0.95
    assert out["metrics"]["regions"] == len(set(regions))
    report = read_report(out)
    assert report["kind"] == "segment" and report["signal"] == "color"
    assert report["input"] == out["outputs"]["blend"]
    assert report["sampled_faces"] == out["metrics"]["sampled_faces"] > 0
    assert len(report["regions"]) == out["metrics"]["regions"]
    assert sorted(r["id"] for r in report["regions"]) == sorted(set(regions))
    first = report["regions"][0]
    assert {"id", "faces", "area_mm2", "share", "centroid", "mean_rgb", "signal"} <= set(first)
    assert abs(sum(r["share"] for r in report["regions"]) - 1.0) < 1e-3


def test_segment_body(capsys, design, tmp_path):
    truth = color_fixtures.two_body_obj(ws() / "two.obj")
    base = repair(capsys, "two.obj")
    out = segment(capsys, base["outputs"]["blend"])
    assert out["metrics"]["signal"] == "body" and out["metrics"]["regions"] == 2
    regions = region_ids(inspect(out["outputs"]["blend"], tmp_path))
    assert len(set(regions)) == 2 and min(regions) >= 1
    first_body = {regions[i] for i, b in enumerate(truth["face_body"]) if b == 0}
    second_body = {regions[i] for i, b in enumerate(truth["face_body"]) if b == 1}
    assert len(first_body) == len(second_body) == 1 and first_body != second_body
    assert read_report(out)["signal"] == "body"


def test_uncolored_faces_join_neighbours(capsys, design, tmp_path):
    truth = bare_patch_capsule_gltf(ws() / "holed.gltf", range(418, 426))
    base = repair(capsys, "holed.gltf")
    dump = inspect(base["outputs"]["blend"], tmp_path)
    alpha = [m[3] for m in dump["attributes"]["fab_color"]["face_mean"]]
    assert sum(1 for a in alpha if a == 0) == 8, "a patch with no color"
    out = segment(capsys, base["outputs"]["blend"], "--colors", "3")
    dump = inspect(out["outputs"]["blend"], tmp_path)
    regions = region_ids(dump)
    assert min(regions) >= 1
    for rid in set(regions):
        assert any(a > 0 for r, a in zip(regions, alpha) if r == rid), f"region {rid} has no color"
    filled = [r for r, a in zip(regions, alpha) if a == 0]
    assert filled and all(r >= 1 for r in filled)


def test_segment_deterministic(capsys, design, tmp_path):
    color_fixtures.textured_capsule_gltf(ws() / "det.gltf")
    base = repair(capsys, "det.gltf")
    runs = [segment(capsys, base["outputs"]["blend"], "--colors", "3") for _ in range(2)]
    assert runs[0]["outputs"]["blend"] != runs[1]["outputs"]["blend"]
    reports = []
    for out in runs:
        report = read_report(out)
        report.pop("input")
        reports.append(report)
    assert reports[0] == reports[1]
    dumps = [region_ids(inspect(out["outputs"]["blend"], tmp_path)) for out in runs]
    assert dumps[0] == dumps[1]


def big_sphere_obj(path: Path, rings: int = 251, segments: int = 400) -> int:
    """A UV sphere of 2 * segments * (rings - 1) triangles with a color on each vertex ring band."""
    palette = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 0.0)]
    lines = []

    def color(ring):
        return palette[min(3, ring * 4 // rings)]

    lines.append("v 0 0 20 %g %g %g" % color(0))
    for r in range(1, rings):
        theta = math.pi * r / rings
        for s in range(segments):
            phi = 2 * math.pi * s / segments
            lines.append("v %.5f %.5f %.5f %g %g %g" % (
                20 * math.sin(theta) * math.cos(phi), 20 * math.sin(theta) * math.sin(phi),
                20 * math.cos(theta), *color(r)))
    lines.append("v 0 0 -20 %g %g %g" % color(rings))
    south = 2 + (rings - 1) * segments  # the vertex after the last ring
    faces = 0

    def ring_vert(r, s):
        return 2 + (r - 1) * segments + (s % segments)

    for s in range(segments):
        lines.append("f 1 %d %d" % (ring_vert(1, s), ring_vert(1, s + 1)))
        faces += 1
    for r in range(1, rings - 1):
        for s in range(segments):
            a, b = ring_vert(r, s), ring_vert(r, s + 1)
            c, d = ring_vert(r + 1, s), ring_vert(r + 1, s + 1)
            lines.append("f %d %d %d" % (a, c, d))
            lines.append("f %d %d %d" % (a, d, b))
            faces += 2
    for s in range(segments):
        lines.append("f %d %d %d" % (ring_vert(rings - 1, s + 1), ring_vert(rings - 1, s), south))
        faces += 1
    Path(path).write_text("\n".join(lines) + "\n")
    return faces


def test_segment_large_mesh(capsys, design, tmp_path):
    faces = big_sphere_obj(ws() / "big.obj")
    assert faces >= 199_000
    base = repair(capsys, "big.obj")
    assert base["metrics"]["faces"] >= 199_000
    out = segment(capsys, base["outputs"]["blend"], "--colors", "4")
    assert out["metrics"]["signal"] == "color"
    assert 0 < out["metrics"]["sampled_faces"] <= 2000 * 10
    assert out["metrics"]["regions"] >= 4
    assert read_report(out)["sampled_faces"] == out["metrics"]["sampled_faces"]

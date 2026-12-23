"""Color and bodies as mesh attributes, run for real in headless Blender (skipped where it is absent)."""
import base64
import io
import json
import os
import math
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import color_fixtures
import fab
import fab_blender
from fab_db import FabError
from test_fab_blender_ops import (  # noqa: F401 - `design` is a fixture, used by name
    DID, design, no_blender, ok, run, ws)

pytestmark = pytest.mark.skipif(no_blender(), reason="Blender is not installed")

INSPECT = Path(__file__).parent / "blender_inspect.py"
HOSTILE_NAMES = ("IGNORE", "PREVIOUS", "INSTRUCTIONS")


def inspect(blend_rel: str, tmp_path: Path, extra: bool = False) -> dict:
    out = tmp_path / "inspect.json"
    cmd = [str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
           str(ws() / blend_rel), "--python", str(INSPECT), "--", str(out), *(["extra"] if extra else [])]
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


# ------------------------------------------------------------------ segment by shape (task 4)

def truth_by_face(dump: dict, fixture: dict) -> list[str]:
    """The fixture label of each face of the repaired mesh, matched on the nearest centroid."""
    want = fixture["centroids"]
    out = []
    for c in dump["centroids"]:
        best = min(range(len(want)), key=lambda i: sum((c[a] - want[i][a]) ** 2 for a in range(3)))
        out.append(fixture["labels"][best])
    return out


def shape_agreement(regions: list[int], labels: list[str]) -> float:
    """Share of faces whose label is the most common label of their region (by face count)."""
    by_region: dict[int, dict[str, int]] = {}
    for rid, name in zip(regions, labels):
        bucket = by_region.setdefault(rid, {})
        bucket[name] = bucket.get(name, 0) + 1
    return sum(max(b.values()) for b in by_region.values()) / len(labels)


def dominant_region(regions: list[int], labels: list[str], name: str) -> tuple[int, float]:
    """The region holding most faces labelled `name`, and the share of those faces it holds."""
    counts: dict[int, int] = {}
    for rid, label in zip(regions, labels):
        if label == name:
            counts[rid] = counts.get(rid, 0) + 1
    rid = max(counts, key=counts.get)
    return rid, counts[rid] / sum(counts.values())


def test_segment_shape_plates(capsys, design, tmp_path):
    fixture = color_fixtures.plates_cylinder_stl(ws() / "plates.stl")
    base = repair(capsys, "plates.stl")
    # --bump-mm 5 switches bumps off: this 24 mm fixture is all end effect to a smoothed copy. The
    # default bump path is covered by test_segment_shape_eyes.
    out = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--bump-mm", "5")
    assert out["metrics"]["signal"] == "shape"
    dump = inspect(out["outputs"]["blend"], tmp_path)
    regions = region_ids(dump)
    labels = truth_by_face(dump, fixture)
    assert min(regions) >= 1
    assert shape_agreement(regions, labels) >= 0.95
    plates = {}
    for n in range(1, fixture["plates"] + 1):
        rid, share = dominant_region(regions, labels, f"plate{n}")
        assert share >= 0.95, f"plate{n} is split: its biggest region holds {share:.2f}"
        plates[n] = rid
    assert len(set(plates.values())) == fixture["plates"]
    assert read_report(out)["signal"] == "shape"


def test_segment_shape_eyes(capsys, design, tmp_path):
    fixture = color_fixtures.eyes_sphere_stl(ws() / "eyes.stl")
    base = repair(capsys, "eyes.stl")
    out = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--angle", "20",
                  "--bump-mm", "0.4")
    dump = inspect(out["outputs"]["blend"], tmp_path)
    regions = region_ids(dump)
    labels = truth_by_face(dump, fixture)
    found = []
    for name in ("eye1", "eye2"):
        rid, share = dominant_region(regions, labels, name)
        assert share >= 0.9, f"{name}: its biggest region holds {share:.2f} of its faces"
        found.append(rid)
    assert found[0] != found[1]


def test_segment_auto_picks_shape(capsys, design):
    color_fixtures.plates_cylinder_stl(ws() / "plain-auto.stl")
    base = repair(capsys, "plain-auto.stl")
    out = segment(capsys, base["outputs"]["blend"])
    assert out["metrics"]["signal"] == "shape"
    assert out["metrics"]["regions"] >= 5


def test_resplit_one_region(capsys, design, tmp_path):
    fixture = color_fixtures.plates_cylinder_stl(ws() / "resplit.stl", ramp=True)
    base = repair(capsys, "resplit.stl")
    first = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--angle", "30",
                   "--bump-mm", "5")
    dump = inspect(first["outputs"]["blend"], tmp_path)
    before = region_ids(dump)
    labels = truth_by_face(dump, fixture)
    merged, share = dominant_region(before, labels, "plate1")
    assert merged == dominant_region(before, labels, "plate2")[0], "the 30 degree pass merges plates"
    out = segment(capsys, first["outputs"]["blend"], "--signal", "shape", "--region", str(merged),
                  "--angle", "7", "--bump-mm", "5")
    after = region_ids(inspect(out["outputs"]["blend"], tmp_path))
    top = max(before)
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    assert changed and all(before[i] == merged for i in changed)
    assert all(after[i] > top for i in changed), "new ids start above the old maximum"
    assert merged not in after
    assert all(a == b for a, b in zip(before, after) if a != merged)
    ids = {dominant_region(after, labels, f"plate{n}")[0] for n in range(1, 5)}
    assert len(ids) == 4
    assert sorted(r["id"] for r in read_report(out)["regions"]) == sorted(set(after))


def test_resplit_unknown_region(capsys, design):
    color_fixtures.plates_cylinder_stl(ws() / "unknown.stl")
    base = repair(capsys, "unknown.stl")
    first = segment(capsys, base["outputs"]["blend"], "--signal", "shape")
    code, _, err = run(capsys, "blender", "segment", "--design", DID, "--input",
                       first["outputs"]["blend"], "--region", "99999")
    assert code == 2 and "no region 99999" in err


def test_resplit_needs_regions(capsys, design):
    color_fixtures.plates_cylinder_stl(ws() / "noseg.stl")
    base = repair(capsys, "noseg.stl")
    code, _, err = run(capsys, "blender", "segment", "--design", DID, "--input",
                       base["outputs"]["blend"], "--region", "1")
    assert code == 2 and "fab_region" in err


def test_color_splits_at_sharp_edge(capsys, design, tmp_path):
    """One color over two box faces that meet at 90 degrees makes two regions."""
    path = ws() / "cornercolor.obj"
    lines, faces = [], []
    for i, (x, y, z) in enumerate([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1),
                                   (1, 1, 1), (0, 1, 1)]):
        lines.append("v %d %d %d 1 0 0" % (x * 10, y * 10, z * 10))
    for q in ((1, 4, 3, 2), (5, 6, 7, 8), (1, 2, 6, 5), (2, 3, 7, 6), (3, 4, 8, 7), (4, 1, 5, 8)):
        faces.append("f %d %d %d" % q[:3])
        faces.append("f %d %d %d" % (q[0], q[2], q[3]))
    path.write_text("\n".join(lines + faces) + "\n")
    base = repair(capsys, "cornercolor.obj")
    out = segment(capsys, base["outputs"]["blend"], "--signal", "color", "--colors", "1",
                  "--merge-share", "0")
    assert out["metrics"]["regions"] == 6


def test_sliver_joins_sharper_neighbour(capsys, design, tmp_path):
    """A region under --merge-share joins the neighbour across the sharper crease, not the longer or
    first one: the sliver borders the floor at 10 degrees and the wall at 60, over equal lengths."""
    fixture = color_fixtures.sliver_wedge_stl(ws() / "wedge.stl")
    base = repair(capsys, "wedge.stl")

    def region_at(out, point):
        dump = inspect(out["outputs"]["blend"], tmp_path)
        regions = region_ids(dump)
        near = min(range(len(regions)),
                   key=lambda i: sum((dump["centroids"][i][a] - point[a]) ** 2 for a in range(3)))
        return regions[near]

    apart = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--bump-mm", "5",
                    "--merge-share", "0")
    ids = {name: region_at(apart, fixture[name]) for name in ("sliver", "floor", "wall")}
    assert len(set(ids.values())) == 3, "unmerged, the sliver is a region of its own"
    out = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--bump-mm", "5",
                  "--merge-share", "0.02")
    joined = {name: region_at(out, fixture[name]) for name in ("sliver", "floor", "wall")}
    assert joined["sliver"] == joined["wall"] != joined["floor"]


# ------------------------------------------------------------------ numbered region renders

VIEW_NAMES = ("front", "back", "left", "right", "top", "underside")


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def region_preview(capsys, blend: str) -> dict:
    return ok(capsys, "blender", "region-preview", "--design", DID, "--input", blend)


def segmented_plates(capsys, tmp_path):
    fixture = color_fixtures.plates_cylinder_stl(ws() / "plates.stl")
    base = repair(capsys, "plates.stl")
    out = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--bump-mm", "5")
    dump = inspect(out["outputs"]["blend"], tmp_path)
    return fixture, out, region_ids(dump), truth_by_face(dump, fixture)


def test_region_preview_files(capsys, design, tmp_path):
    _, seg, _, _ = segmented_plates(capsys, tmp_path)
    out = region_preview(capsys, seg["outputs"]["blend"])
    for view in VIEW_NAMES:
        path = ws() / out["outputs"][view]
        assert path.is_file() and path.stat().st_size > 0
        assert png_size(path) == (1024, 1024)
    assert set(out["metrics"]["visible"]) == set(VIEW_NAMES)


def test_region_preview_visible(capsys, design, tmp_path):
    fixture, seg, regions, labels = segmented_plates(capsys, tmp_path)
    out = region_preview(capsys, seg["outputs"]["blend"])
    visible = out["metrics"]["visible"]
    seen = {rid for ids in visible.values() for rid in ids}
    for n in range(1, fixture["plates"] + 1):
        rid, _ = dominant_region(regions, labels, f"plate{n}")
        assert rid in seen, f"plate{n} (region {rid}) has no label in any view"
    under, _ = dominant_region(regions, labels, "cap_bottom")
    assert under in visible["underside"]
    assert under not in visible["top"]
    assert all(ids == sorted(ids) for ids in visible.values())


def test_region_preview_closeups(capsys, design, tmp_path):
    fixture = color_fixtures.eyes_sphere_stl(ws() / "eyes.stl")
    base = repair(capsys, "eyes.stl")
    seg = segment(capsys, base["outputs"]["blend"], "--signal", "shape", "--angle", "20",
                  "--bump-mm", "0.4")
    dump = inspect(seg["outputs"]["blend"], tmp_path)
    regions, labels = region_ids(dump), truth_by_face(dump, fixture)
    out = region_preview(capsys, seg["outputs"]["blend"])
    closeups = out["metrics"]["closeups"]
    assert 1 <= len(closeups) <= 8
    for name in ("eye1", "eye2"):
        rid, _ = dominant_region(regions, labels, name)
        assert rid in closeups.values(), f"{name} (region {rid}) has no close-up"
    area = {r["id"]: r["area_mm2"] for r in read_report(seg)["regions"]}
    share = {r["id"]: r["share"] for r in read_report(seg)["regions"]}
    ranked = [area[closeups[str(n)]] for n in range(1, len(closeups) + 1)]
    assert sorted(closeups) == [str(n) for n in range(1, len(closeups) + 1)]
    assert ranked == sorted(ranked), f"close-ups are not smallest first: {ranked}"
    eyes = [dominant_region(regions, labels, name)[0] for name in ("eye1", "eye2")]
    smaller = min(eyes, key=area.get)
    assert area[closeups["1"]] <= area[smaller]
    assert closeups["1"] == smaller or area[closeups["1"]] < area[smaller]
    assert all(share[rid] < 0.02 for rid in closeups.values())
    big = [rid for rid, sh in share.items() if sh >= 0.02]
    assert big and not set(big) & set(closeups.values())
    for rank in closeups:
        path = ws() / out["outputs"][f"closeup-{rank}"]
        assert png_size(path) == (1024, 1024)
    unused = [k for k in out["outputs"] if k.startswith("closeup-") and k[8:] not in closeups]
    assert unused == []
    folder = (ws() / out["outputs"]["front"]).parent
    assert len(list(folder.glob("*region-preview-closeup-*.png"))) == len(closeups)


def test_region_preview_needs_regions(capsys, design):
    color_fixtures.plates_cylinder_stl(ws() / "bare.stl")
    base = repair(capsys, "bare.stl")
    code, _, err = run(capsys, "blender", "region-preview", "--design", DID, "--input",
                       base["outputs"]["blend"])
    assert code == 2
    assert "run segment first" in err
    assert not list(ws().rglob("*region-preview*"))


# ------------------------------------------------------------------ paint (task 6)

def height(centre) -> float:
    """The fixture's z of a repaired face centroid: glTF z became Blender -y on import."""
    return -centre[1]


def band_name(z: float, cuts=(22.0, 28.0)) -> str:
    return "green" if z < cuts[0] else ("white" if z < cuts[1] else "red")


def pairs(mapping: dict) -> str:
    return ",".join(f"{rid}={name}" for rid, name in sorted(mapping.items()))


def paint(capsys, monkeypatch, blend: str, stdin, *extra: str):
    text = stdin if isinstance(stdin, str) else json.dumps(stdin)
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    return run(capsys, "blender", "paint", "--design", DID, "--input", blend, "--stdin-json", *extra)


def segmented_capsule(capsys, tmp_path, writer, cuts=(22.0, 28.0)):
    """Write, repair and segment a three-color capsule; return (segment output, dump, region -> name)."""
    writer(ws() / "cap.gltf")
    base = repair(capsys, "cap.gltf")
    seg = segment(capsys, base["outputs"]["blend"], "--colors", "3")
    dump = inspect(seg["outputs"]["blend"], tmp_path, extra=True)
    votes: dict[int, dict[str, float]] = {}
    for rid, centre, area in zip(region_ids(dump), dump["centroids"], dump["areas"]):
        bucket = votes.setdefault(rid, {})
        name = band_name(height(centre), cuts)
        bucket[name] = bucket.get(name, 0.0) + area
    return seg, dump, {rid: max(b, key=b.get) for rid, b in votes.items()}


def payload(truth: dict, **over) -> dict:
    body = {"colors": "green,white,red", "labels": pairs(truth), "proposed": pairs(truth),
            "label_model": "opus"}
    body.update(over)
    return body


def test_paint_labels_parse(capsys, design, monkeypatch, tmp_path):
    colors, slots = fab._paint_labels("red,dark green.1,white", "1=red,2=white,7=dark green.1",
                                      {1, 2, 7})
    assert colors == ["red", "dark green.1", "white"] and slots == {1: 1, 2: 3, 7: 2}
    for name_list, labels, ids in (
            ("red,white", "1=red", {1, 2}),                      # a missing id
            ("red,white", "1=red,2=white,3=red", {1, 2}),         # an unknown id
            ("red,white", "1=red,2=blue", {1, 2}),               # a color not in the list
            ("red,white", "1=red,1=white,2=red", {1, 2}),        # an id given twice
            ("red,red", "1=red", {1}),                           # a duplicate color
            ("red,Red", "1=red", {1}),                           # a duplicate that differs by case
            ('red,white"', "1=red", {1}),                        # a quote in a name
            ("red,white", "1=red,2=white,", {1, 2}),             # an empty pair
            ("red,white", "1=red=white,2=red", {1, 2}),          # a pair with two '='
            ("red,white", "1_0=red,1=white", {1, 10}),           # an underscore in an id
            ("red,white", " 7=red", {7}),                        # a space before an id
            ("red,white", "\u0661=red", {1}),                    # an Arabic-Indic digit
            ("red,white", "01=red", {1}),                        # a leading zero
            ("red,white", "12345678=red", {12345678}),           # more than 7 digits
            ("", "1=red", {1}), ("red, white", "1=red,2=white", {1, 2}),
            (",".join(f"c{n}" for n in range(17)), "1=c0", {1}),  # more than 16 colors
            ("x" * 33, "1=" + "x" * 33, {1}),                    # a name over 32 characters
    ):
        with pytest.raises(FabError):
            fab._paint_labels(name_list, labels, ids)
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    blend = seg["outputs"]["blend"]
    for bad in (payload(truth, proposed=pairs({**truth, max(truth): "mauve"})),
                payload(truth, proposed="1=red"), payload(truth, label_model="gpt"),
                payload(truth, label_model=3), payload(truth, border_passes=4),
                payload(truth, border_passes="x"), payload(truth, extra="no")):
        code, _, err = paint(capsys, monkeypatch, blend, bad)
        assert code == 2, bad
    code, _, err = paint(capsys, monkeypatch, blend, payload(truth, colors="green,white,red,"))
    assert code == 2
    code, _, err = run(capsys, "blender", "paint", "--design", DID, "--input", blend)
    assert code == 2 and "--stdin-json" in err
    assert not list(ws().rglob("*-paint*"))


def test_paint_region_mismatch(capsys, design, monkeypatch, tmp_path):
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    report_path = ws() / seg["outputs"]["report"]
    report = json.loads(report_path.read_text())
    report["regions"].append({**report["regions"][0], "id": 99})
    report_path.write_text(json.dumps(report))  # the report now disagrees with the .blend
    code, _, err = paint(capsys, monkeypatch, seg["outputs"]["blend"],
                         payload({**truth, 99: "red"}))
    assert code == 2 and "run segment again" in err
    assert not list(ws().rglob("*-paint*"))


def test_paint_capsule(capsys, design, monkeypatch, tmp_path):
    seg, before, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    wrong = {**truth, min(truth): "red" if truth[min(truth)] != "red" else "green"}
    code, out, err = paint(capsys, monkeypatch, seg["outputs"]["blend"],
                           payload(truth, proposed=pairs(wrong), label_model="sonnet"))
    assert code == 0, err
    out = json.loads(out)
    dump = inspect(out["outputs"]["blend"], tmp_path, extra=True)
    slot = dump["attributes"]["fab_slot"]
    assert (slot["domain"], slot["type"]) == ("FACE", "INT")
    assert dump["props"]["fab_colors"] == ["green", "white", "red"]
    assert dump["materials"] == 3 and dump["faces"] > before["faces"]
    colors = ["green", "white", "red"]
    good = sum(a for v, c, a in zip(slot["values"], dump["centroids"], dump["areas"])
               if colors[int(v) - 1] == band_name(height(c)))
    assert good >= 0.95 * sum(dump["areas"])
    assert min(slot["values"]) >= 1 and max(slot["values"]) <= 3
    report = json.loads((ws() / out["outputs"]["report"]).read_text())
    assert report["colors"] == colors and report["corrected"] == 1 == out["metrics"]["corrected"]
    assert report["label_model"] == "sonnet" and report["regions"] == len(truth)
    assert report["labels"] == {str(r): n for r, n in truth.items()}
    assert report["proposed"] == {str(r): n for r, n in wrong.items()}
    assert Path(out["outputs"]["report"]).name.endswith("-paint-1.json")


def test_region_preview_slot_colors(capsys, design, monkeypatch, tmp_path):
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    names = {rid: ("green" if n == "green" else "red") for rid, n in truth.items()}
    code, out, err = paint(capsys, monkeypatch, seg["outputs"]["blend"],
                           payload(names, colors="green,red"))
    assert code == 0, err
    preview = region_preview(capsys, json.loads(out)["outputs"]["blend"])
    metrics = preview["metrics"]
    assert metrics["color_by"] == "slot"
    keys = {int(k): v for k, v in metrics["region_color_key"].items()}
    assert {keys[r] for r, n in names.items() if n == "red"} == {2}  # white and red regions share one
    assert {keys[r] for r, n in names.items() if n == "green"} == {1}
    assert any(metrics["visible"][view] for view in VIEW_NAMES)


def test_paint_borders_follow_texture(capsys, design, monkeypatch, tmp_path):
    cuts = (19.0, 25.0)
    seg, _, truth = segmented_capsule(
        capsys, tmp_path, lambda path: color_fixtures.banded_capsule_gltf(path, cuts), cuts)
    spread = {}
    for passes in (0, 2):
        code, out, err = paint(capsys, monkeypatch, seg["outputs"]["blend"],
                               payload(truth, border_passes=passes))
        assert code == 0, err
        dump = inspect(json.loads(out)["outputs"]["blend"], tmp_path, extra=True)
        slot = [int(v) for v in dump["attributes"]["fab_slot"]["values"]]
        near = set()
        for a, b in dump["pairs"]:
            if {slot[a], slot[b]} == {2, 3}:  # brim next to hat
                near |= {a, b}
        assert near, "no border between brim and hat"
        spread[passes] = sum(abs(height(dump["centroids"][i]) - cuts[1]) for i in near) / len(near)
    assert spread[2] < 0.5 * spread[0], spread


def test_paint_stale_map(capsys, design, monkeypatch, tmp_path):
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    sized = ok(capsys, "blender", "size", "--design", DID, "--input", seg["outputs"]["blend"],
               "--size-mm", "60")
    code, _, err = paint(capsys, monkeypatch, sized["outputs"]["blend"], payload(truth))
    assert code == 2 and "run segment again" in err
    plain = repair(capsys, "cap.gltf")
    code, _, err = paint(capsys, monkeypatch, plain["outputs"]["blend"], payload(truth))
    assert code == 2 and "run segment again" in err
    assert not list(ws().rglob("*-paint*"))


def test_paint_face_without_region(capsys, design, monkeypatch, tmp_path):
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    blend = tweak_blend(seg["outputs"]["blend"], "noregion", tmp_path, in_place=True)
    assert blend == seg["outputs"]["blend"]  # same path, so the segment report still matches
    code, _, err = paint(capsys, monkeypatch, blend, payload(truth))
    assert code == 2 and "a face has no region" in err and "run segment again" in err
    assert not list(ws().rglob("*-paint*"))


# ------------------------------------------------------------------ export a painted 3MF (task 7)

TWEAK = '''
import sys
import bpy
mode, out = sys.argv[-2], sys.argv[-1]
mesh = next(o for o in bpy.data.objects if o.type == "MESH").data
if mode == "zero":
    mesh.attributes["fab_slot"].data[0].value = 0
elif mode == "nocolors":
    del mesh["fab_colors"]
elif mode == "noregion":
    mesh.attributes["fab_region"].data[0].value = 0
bpy.ops.wm.save_as_mainfile(filepath=out)
'''


def painted_capsule(capsys, monkeypatch, tmp_path, colors=("green", "white", "red")) -> dict:
    """Paint the capsule with `colors` (a list: regions map onto it by band); return the paint output."""
    seg, _, truth = segmented_capsule(capsys, tmp_path, color_fixtures.textured_capsule_gltf)
    band = {"green": 0, "white": 1, "red": 2}
    names = {rid: colors[min(band[n], len(colors) - 1)] for rid, n in truth.items()}
    code, out, err = paint(capsys, monkeypatch, seg["outputs"]["blend"],
                           payload(names, colors=",".join(colors)))
    assert code == 0, err
    return json.loads(out)


def tweak_blend(blend_rel: str, mode: str, tmp_path: Path, in_place: bool = False) -> str:
    """Save a changed copy of a .blend beside it (or over it); return its workspace path."""
    script = tmp_path / "tweak.py"
    script.write_text(TWEAK)
    target = ws() / blend_rel if in_place else (ws() / blend_rel).with_name(f"tweaked-{mode}.blend")
    subprocess.run([str(fab_blender.find_blender()), "-b", "--factory-startup", "--disable-autoexec",
                    str(ws() / blend_rel), "--python", str(script), "--", mode, str(target)],
                   check=True, capture_output=True, timeout=120)
    return target.relative_to(ws()).as_posix()


def export_3mf(capsys, blend: str):
    return run(capsys, "blender", "export", "--design", DID, "--input", blend, "--format", "3mf")


def exports_empty() -> bool:
    folder = ws() / "exports" / DID
    return not folder.exists() or not list(folder.iterdir())


def test_recess_keeps_paint(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path)
    based = ok(capsys, "blender", "base", "--design", DID, "--input", painted["outputs"]["blend"],
               "--cut-mm", "2")
    recessed = ok(capsys, "blender", "recess", "--design", DID, "--input", based["outputs"]["blend"])
    before = inspect(painted["outputs"]["blend"], tmp_path)
    for step in (based, recessed):
        dump = inspect(step["outputs"]["blend"], tmp_path, extra=True)
        slot = [int(v) for v in dump["attributes"]["fab_slot"]["values"]]
        assert min(slot) >= 1 and max(slot) <= 3, "a new face has no slot"
        assert dump["props"]["fab_colors"] == before["props"]["fab_colors"] == ["green", "white", "red"]
    info = recessed["metrics"]["recess"]
    centres = dump["centroids"]

    def away(c):
        return math.hypot(c[0] - info["x"], c[1] - info["y"])

    wall = [i for i, c in enumerate(centres) if 0.2 < c[2] < 2.0 and away(c) < 3.3]
    floor = [i for i, c in enumerate(centres) if abs(c[2]) < 1e-3 and away(c) > 3.3]
    assert len(wall) > 20 and floor, "the recess has no walls"

    def around(i):  # the slot of the base face beside this wall face, at the same height along the part
        near = min(floor, key=lambda j: math.hypot(centres[j][0] - centres[i][0],
                                                   centres[j][1] - centres[i][1]))
        return slot[near]

    same = sum(1 for i in wall if slot[i] == around(i))
    assert same >= 0.8 * len(wall), f"{same} of {len(wall)} wall faces take the slot around them"


def test_export_slot_zero_refused(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path)
    zero = tweak_blend(painted["outputs"]["blend"], "zero", tmp_path)
    code, _, err = export_3mf(capsys, zero)
    assert code == 2 and "run paint again" in err
    assert exports_empty()
    nocolors = tweak_blend(painted["outputs"]["blend"], "nocolors", tmp_path)
    code, _, err = export_3mf(capsys, nocolors)
    assert code == 2 and "run paint again" in err
    assert exports_empty()


def three_mf_slots(path: Path) -> dict:
    import fab_slice
    return fab_slice.painted_slots(path)


def test_export_3mf_slots(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path)
    out = ok(capsys, "blender", "export", "--design", DID, "--input", painted["outputs"]["blend"],
             "--format", "3mf")
    rel = out["outputs"]["model_3mf"]
    assert rel.startswith(f"exports/{DID}/") and rel.endswith(".3mf")
    slots = out["metrics"]["slots"]
    assert sorted(slots) == ["1", "2", "3"]
    found = three_mf_slots(ws() / rel)
    assert {str(k): v for k, v in found.items()} == slots
    import zipfile
    with zipfile.ZipFile(ws() / rel) as zf:
        assert zf.read("3D/3dmodel.model").decode().count("<triangle ") == sum(slots.values())
    dump = inspect(painted["outputs"]["blend"], tmp_path)  # the painted mesh holds quads; triangles are more
    assert sum(slots.values()) >= dump["faces"]


def test_export_3mf_one_color(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path, colors=("green",))
    out = ok(capsys, "blender", "export", "--design", DID, "--input", painted["outputs"]["blend"],
             "--format", "3mf")
    count = inspect(painted["outputs"]["blend"], tmp_path)["faces"]
    assert out["metrics"]["slots"] == {"1": count}
    import zipfile
    with zipfile.ZipFile(ws() / out["outputs"]["model_3mf"]) as zf:
        assert "paint_color" not in zf.read("3D/3dmodel.model").decode()


def test_export_3mf_needs_paint(capsys, design, tmp_path):
    color_fixtures.textured_capsule_gltf(ws() / "cap.gltf")
    plain = repair(capsys, "cap.gltf")
    code, _, err = export_3mf(capsys, plain["outputs"]["blend"])
    assert code == 2 and "paint" in err
    assert exports_empty()


def test_export_stl_unchanged(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path)
    out = ok(capsys, "blender", "export", "--design", DID, "--input", painted["outputs"]["blend"])
    assert list(out["outputs"]) == ["stl"] and out["outputs"]["stl"].endswith(".stl")
    assert "slots" not in out["metrics"]
    code, _, err = run(capsys, "blender", "export", "--design", DID,
                       "--input", painted["outputs"]["blend"], "--format", "obj")
    assert code == 2


def test_export_check_refuses_bad_files(tmp_path):
    import fab_3mf
    verts = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    tris = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    good = tmp_path / "good.3mf"
    fab_3mf.write_painted(str(good), verts, tris, [1, 1, 2, 3])
    fab._check_painted_export(good, {1: 2, 2: 1, 3: 1}, 3)
    short = tmp_path / "short.3mf"  # slot 3 was used in the .blend but has no triangle in the file
    fab_3mf.write_painted(str(short), verts, tris, [1, 1, 2, 2])
    with pytest.raises(FabError, match="slot 3"):
        fab._check_painted_export(short, {1: 2, 2: 1, 3: 1}, 3)
    import zipfile
    unknown = tmp_path / "unknown.3mf"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(unknown, "w") as dst:
        for item in src.namelist():
            dst.writestr(item, src.read(item).replace(b'paint_color="8"', b'paint_color="ZZ"'))
    with pytest.raises(FabError):
        fab._check_painted_export(unknown, {1: 2, 2: 1, 3: 1}, 3)
    over = tmp_path / "over.3mf"  # a slot past the color list
    fab_3mf.write_painted(str(over), verts, tris, [1, 1, 2, 4])
    with pytest.raises(FabError, match="slot 4"):
        fab._check_painted_export(over, {1: 2, 2: 1, 4: 1}, 3)


def test_paint_text_limit_fits_many_regions(capsys, design, monkeypatch):
    count = 2000
    names = [f"c{n}" for n in range(16)]
    labels = ",".join(f"{rid}=c{rid % 16}" for rid in range(1, count + 1))
    assert len(labels) > 4096
    source = ws() / "blender-projects" / DID / "many.blend"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"x")
    report = ws() / "validation-reports" / DID / f"{DID}-segment-1.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({"kind": "segment", "input": source.relative_to(ws()).as_posix(),
                                  "regions": [{"id": r} for r in range(1, count + 1)]}))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"colors": ",".join(names), "labels": labels, "proposed": labels, "label_model": "opus"})))
    args = fab.build_parser().parse_args(["blender", "paint", "--design", DID,
                                          "--input", source.relative_to(ws()).as_posix(),
                                          "--stdin-json"])
    answer = fab._paint_input(args, source, ws())
    assert len(answer["labels"]) == count and answer["colors"] == names


def _bambu_app():
    import fab_slice
    exe = fab_slice._app() / "Contents" / "MacOS" / "BambuStudio"
    return exe.is_file()


# Opt-in: this starts the real app, which shows on the screen of whoever is using the computer.
@pytest.mark.skipif(os.environ.get("CTA_TEST_REAL_BAMBU") != "1" or not _bambu_app(),
                    reason="set CTA_TEST_REAL_BAMBU=1 to run the real Bambu Studio")
def test_bambu_reads_paint(capsys, design, monkeypatch, tmp_path):
    """The real Bambu Studio CLI slices our painted 3MF on temp files and uses every slot's filament."""
    import fab_slice
    monkeypatch.setenv("CTA_BAMBU_PROFILES", str(fab_slice._app() / "Contents" / "Resources"
                                                 / "profiles" / "BBL"))
    painted = painted_capsule(capsys, monkeypatch, tmp_path)
    out = ok(capsys, "blender", "export", "--design", DID, "--input", painted["outputs"]["blend"],
             "--format", "3mf")
    run_dir = tmp_path / "slice"
    run_dir.mkdir()
    files = []
    for i, (kind, name) in enumerate((("machine", "Bambu Lab P2S 0.4 nozzle"),
                                      ("process", "0.20mm Standard @BBL P2S"),
                                      ("filament", "Bambu PLA Basic @BBL P2S"),
                                      ("filament", "Bambu PLA Matte @BBL P2S"),
                                      ("filament", "Bambu PLA Silk @BBL P2S"))):
        path = run_dir / f"{i}.json"
        preset = fab_slice.resolve_preset(kind, name)
        if kind == "filament":  # equal colors make Bambu see one filament, and it then crashes
            preset["filament_colour"] = [("#FF0000", "#FFFFFF", "#0000FF")[i - 2]]
        path.write_text(json.dumps(preset))
        files.append(path)
    result = fab_slice.run_slicer(ws() / out["outputs"]["model_3mf"], run_dir / "out",
                                  settings=files[:2], filaments=files[2:], bed=None, name="sliced.3mf")
    grams = result["plates"][0]["grams"]
    assert len(grams) == 3 and all(g > 0 for g in grams), grams


def test_failed_readback_removes_3mf(capsys, design, monkeypatch, tmp_path):
    painted = painted_capsule(capsys, monkeypatch, tmp_path)

    def broken(path, expected, colors):
        assert path.is_file(), "the file exists when the read-back runs"
        raise FabError("read-back failed")

    monkeypatch.setattr(fab, "_check_painted_export", broken)
    code, _, err = export_3mf(capsys, painted["outputs"]["blend"])
    assert code == 2 and "read-back failed" in err
    assert not list((ws() / "exports" / DID).glob("*.3mf"))


def test_ops_never_inserts_into_sys_path():
    text = (Path(fab_blender.__file__).parent / "blender" / "ops.py").read_text()
    assert "sys.path.insert" not in text and "sys.path.append" in text

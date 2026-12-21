"""Color and bodies as mesh attributes, run for real in headless Blender (skipped where it is absent)."""
import json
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

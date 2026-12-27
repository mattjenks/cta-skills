import hashlib
import json
import struct
import sys
import textwrap
from pathlib import Path

import pytest

import fab
import fab_blender
import fab_db
from fab_db import FabDbError

DID = "2026-12-07-test-dragon"
PREAMBLE = """\
#!{python}
import json, sys, time
if "--version" in sys.argv:
    print("Blender {version}")
    sys.exit(0)
payload = json.loads(sys.argv[-1])
def emit(result):
    print("FAB_RESULT " + payload["nonce"] + " " + json.dumps(result))
"""


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def fake_blender(tmp_path, monkeypatch):
    def make(body: str, version: str = "5.2.3") -> Path:
        script = tmp_path / "fake-blender"
        script.write_text(PREAMBLE.format(python=sys.executable, version=version)
                          + textwrap.dedent(body))
        script.chmod(0o755)
        monkeypatch.setenv("CTA_FABRICATION_BLENDER", str(script))
        return script
    return make


@pytest.fixture
def design(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Dragon", "--kind", "toy")
    return DID


def ws() -> Path:
    return fab_db.workspace().resolve()


def put(rel: str, data: bytes = b"x") -> Path:
    path = ws() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def blend_files() -> list[str]:
    folder = ws() / "blender-projects" / DID
    return sorted(p.name for p in folder.glob("*")) if folder.exists() else []


OK_BODY = 'emit({"ok": True, "op": payload["op"], "metrics": {"faces": 12}})\n'
WRITE_BLEND = """\
open(payload["outputs"]["blend"], "wb").write(b"blend")
emit({"ok": True, "op": payload["op"], "metrics": {}})
"""


def test_build_command_flags():
    exe = Path("/x/blender")
    payload = {"op": "size", "nonce": "n", "input": None, "outputs": {}, "params": {}}
    cmd = fab_blender.build_command(exe, payload)
    assert cmd == ["/x/blender", "-b", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(fab_blender.OPS_SCRIPT), "--",
                   json.dumps(payload)]
    assert "--disable-autoexec" in cmd
    assert cmd[-2] == "--"
    assert fab_blender.OPS_SCRIPT.name == "ops.py" and fab_blender.OPS_SCRIPT.exists()
    assert fab_blender.MIN_VERSION == (4, 2) and fab_blender.TIMEOUT_S == 600


def test_payload_is_data(capsys, design, fake_blender):
    fake_blender("""\
        emit({"ok": True, "op": payload["op"],
              "metrics": {"argc": len(sys.argv), "raw": sys.argv[-1], "sep": sys.argv[-2]}})
    """)
    name = "a'b; rm -rf $(x)\n.stl"
    source = put(name)
    out = ok(capsys, "blender", "repair", "--design", DID, "--input", name)
    assert out["metrics"]["argc"] == 10
    assert out["metrics"]["sep"] == "--"
    decoded = json.loads(out["metrics"]["raw"])
    assert decoded["input"] == str(source.resolve())
    assert decoded["op"] == "repair" and decoded["input"].startswith("/")
    assert out["outputs"] == {"blend": f"blender-projects/{DID}/{DID}-repair-1.blend"}


def test_find_blender_order(tmp_path, monkeypatch):
    def script(name):
        path = tmp_path / name
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        return path

    env_exe, cfg_exe, path_exe = script("env"), script("cfg"), script("onpath")
    config = tmp_path / "config.toml"
    config.write_text(f'[fabrication]\nblender = "{cfg_exe}"\n')
    monkeypatch.setenv("CTA_CONFIG", str(config))
    monkeypatch.setattr(fab_blender.shutil, "which", lambda name: str(path_exe))
    monkeypatch.setattr(fab_blender, "MAC_APP", tmp_path / "no-app")
    monkeypatch.setenv("CTA_FABRICATION_BLENDER", str(env_exe))
    assert fab_blender.find_blender() == env_exe
    monkeypatch.delenv("CTA_FABRICATION_BLENDER")
    assert fab_blender.find_blender() == cfg_exe
    config.write_text("")
    assert fab_blender.find_blender() == path_exe
    monkeypatch.setattr(fab_blender.shutil, "which", lambda name: None)
    with pytest.raises(FabDbError, match=r"\[fabrication\] blender"):
        fab_blender.find_blender()
    monkeypatch.setattr(fab_blender, "MAC_APP", cfg_exe)
    assert fab_blender.find_blender() == cfg_exe


def test_old_blender_refused(fake_blender):
    fake_blender(OK_BODY, version="3.6.0")
    with pytest.raises(FabDbError, match="too old"):
        fab_blender.run({"op": "size", "input": None, "outputs": {}, "params": {}})


def test_old_blender_is_refused_for_details_only(fake_blender):
    fake_blender(OK_BODY, version="4.4.0")
    for op in ("detail-find", "detail-fix"):
        with pytest.raises(FabDbError, match=f"4.4.0 is too old; 4.5 or later is needed for {op}"):
            fab_blender.run({"op": op, "input": None, "outputs": {}, "params": {}})
    assert fab_blender.run({"op": "size", "input": None, "outputs": {}, "params": {}})["ok"]


def test_new_blender_version_parsed(fake_blender):
    exe = fake_blender(OK_BODY)
    assert fab_blender.blender_version(exe) == (5, 2, 3)


def test_timeout_cleans_outputs(capsys, design, fake_blender, monkeypatch):
    fake_blender("time.sleep(5)\n")
    monkeypatch.setattr(fab_blender, "TIMEOUT_S", 1)
    put(f"blender-projects/{DID}/in.blend")
    code, _, err = run(capsys, "blender", "size", "--design", DID,
                       "--input", f"blender-projects/{DID}/in.blend", "--size-mm", "40")
    assert code == 1, err
    assert "timed out" in err
    assert blend_files() == ["in.blend"]


def test_nonzero_exit_reports_clean_stderr(capsys, design, fake_blender):
    fake_blender('sys.stderr.write("boom \\x1b[31m\\u00e9 " + "x" * 400 + "\\n")\nsys.exit(3)\n')
    put(f"blender-projects/{DID}/in.blend")
    code, _, err = run(capsys, "blender", "export", "--design", DID,
                       "--input", f"blender-projects/{DID}/in.blend")
    assert code == 1
    message = json.loads(err)["error"]
    assert "exit 3" in message and "\x1b" not in message and "\u00e9" not in message
    assert len(message) < 400
    assert not (ws() / "exports" / DID).exists() or not list((ws() / "exports" / DID).iterdir())


def test_nonzero_exit_includes_nonce_reason(capsys, design, fake_blender):
    fake_blender('emit({"ok": False, "op": payload["op"], "reason": "RuntimeError: bad \\x1b mesh", '
                 '"metrics": {}})\nsys.exit(1)\n')
    put(f"blender-projects/{DID}/in.blend")
    code, _, err = run(capsys, "blender", "export", "--design", DID,
                       "--input", f"blender-projects/{DID}/in.blend")
    assert code == 1
    message = json.loads(err)["error"]
    assert "exit 1" in message and "RuntimeError: bad" in message and "\x1b" not in message


def test_recess_refused_leaves_nothing(capsys, design, fake_blender):
    fake_blender("""\
        print("FAB_RESULT " + payload["nonce"] + " " + json.dumps({"ok": False, "op": "recess",
              "reason": "part is 2.5 mm tall; recess needs 3.2 mm", "metrics": {}}))
    """)
    put(f"blender-projects/{DID}/in.blend")
    code, _, err = run(capsys, "blender", "recess", "--design", DID,
                       "--input", f"blender-projects/{DID}/in.blend")
    assert code == 2
    assert "3.2 mm" in err
    assert blend_files() == ["in.blend"]


def _outside(tmp_path):
    path = tmp_path / "outside.stl"
    path.write_bytes(b"x")
    return ["repair", "--input", str(path)]


def SEGMENT(*opts):
    put(f"blender-projects/{DID}/in.blend")
    return ["segment", "--input", f"blender-projects/{DID}/in.blend", *opts]


CASES = {
    "outside-workspace": lambda tmp: _outside(tmp),
    "blend-outside-blender-projects": lambda tmp: (
        put("generated-meshes/in.blend"), ["size", "--input", "generated-meshes/in.blend",
                                           "--size-mm", "40"])[1],
    "blend-in-other-design-folder": lambda tmp: (
        put("blender-projects/2026-01-01-other/in.blend"),
        ["size", "--input", "blender-projects/2026-01-01-other/in.blend", "--size-mm", "40"])[1],
    "exe-for-repair": lambda tmp: (put("in.exe"), ["repair", "--input", "in.exe"])[1],
    "stl-for-size": lambda tmp: (put("in.stl"), ["size", "--input", "in.stl", "--size-mm", "4"])[1],
    "missing-file": lambda tmp: ["repair", "--input", "nope.stl"],
    "directory": lambda tmp: ((ws() / "dir.stl").mkdir(), ["repair", "--input", "dir.stl"])[1],
    "no-input": lambda tmp: ["repair"],
    "coupon-with-input": lambda tmp: (put("in.stl"), ["coupon", "--input", "in.stl"])[1],
    "diameter-too-small": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["recess", "--input", f"blender-projects/{DID}/in.blend", "--diameter", "0.5"])[1],
    "diameter-nan": lambda tmp: ["coupon", "--diameter", "nan"],
    "diameter-inf": lambda tmp: ["coupon", "--diameter", "inf"],
    "steps-out-of-range": lambda tmp: ["coupon", "--steps", "0.1,2"],
    "steps-too-many": lambda tmp: ["coupon", "--steps", ",".join(["0.1"] * 9)],
    "steps-empty-item": lambda tmp: ["coupon", "--steps", "0.1,,0.2"],
    "rotate-wrong-count": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["base", "--input", f"blender-projects/{DID}/in.blend", "--rotate", "1,2"])[1],
    "rotate-out-of-range": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["base", "--input", f"blender-projects/{DID}/in.blend", "--rotate", "0,0,361"])[1],
    "size-zero": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["size", "--input", f"blender-projects/{DID}/in.blend", "--size-mm", "0"])[1],
    "size-missing": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["size", "--input", f"blender-projects/{DID}/in.blend"])[1],
    "size-too-big": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["size", "--input", f"blender-projects/{DID}/in.blend", "--size-mm", "400.5"])[1],
    "bad-axis": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["size", "--input", f"blender-projects/{DID}/in.blend", "--size-mm", "40", "--axis", "w"])[1],
    "cut-too-deep": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["base", "--input", f"blender-projects/{DID}/in.blend", "--cut-mm", "5.1"])[1],
    "only-x": lambda tmp: (
        put(f"blender-projects/{DID}/in.blend"),
        ["recess", "--input", f"blender-projects/{DID}/in.blend", "--x", "3"])[1],
    "bad-depth": lambda tmp: ["coupon", "--depth", "0.1"],
    "bad-margin": lambda tmp: ["coupon", "--margin", "11"],
    "bad-cover": lambda tmp: ["coupon", "--cover", "0.1"],
    "bad-min-wall": lambda tmp: ["coupon", "--min-wall", "6"],
    "segment-colors-17": lambda tmp: SEGMENT("--colors", "17"),
    "segment-colors-0": lambda tmp: SEGMENT("--colors", "0"),
    "segment-colors-fraction": lambda tmp: SEGMENT("--colors", "2.5"),
    "segment-angle-0": lambda tmp: SEGMENT("--colors", "3", "--angle", "0"),
    "segment-angle-46": lambda tmp: SEGMENT("--colors", "3", "--angle", "46"),
    "segment-merge-share-high": lambda tmp: SEGMENT("--colors", "3", "--merge-share", "0.06"),
    "segment-merge-share-negative": lambda tmp: SEGMENT("--colors", "3", "--merge-share", "-0.1"),
    "segment-bump-low": lambda tmp: SEGMENT("--colors", "3", "--bump-mm", "0.05"),
    "segment-bump-high": lambda tmp: SEGMENT("--colors", "3", "--bump-mm", "11"),
    "segment-region-0": lambda tmp: SEGMENT("--region", "0"),
    "segment-region-fraction": lambda tmp: SEGMENT("--region", "1.5"),
    "segment-bad-signal": lambda tmp: SEGMENT("--signal", "magic"),
    "segment-stl-input": lambda tmp: (put("in.stl"), ["segment", "--input", "in.stl"])[1],
    "segment-color-needs-colors": lambda tmp: SEGMENT("--signal", "color"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_input_rules(name, tmp_path, capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    tail = CASES[name](tmp_path)
    code, out, err = run(capsys, "blender", tail[0], "--design", DID, *tail[1:])
    assert code == 2, (out, err)
    assert "error" in json.loads(err)
    assert [n for n in blend_files() if n != "in.blend"] == []


@pytest.mark.parametrize("op", ["repair", "analyze"])
def test_blend_under_generated_meshes_refused(op, capsys, design, fake_blender):
    fake_blender(OK_BODY)
    put("generated-meshes/" + DID + "/downloaded.blend")
    code, _, err = run(capsys, "blender", op, "--design", DID,
                       "--input", f"generated-meshes/{DID}/downloaded.blend")
    assert code == 2 and "blender-projects" in err


def test_repair_accepts_a_downloaded_glb(capsys, design, fake_blender):
    fake_blender(OK_BODY)
    rel = f"generated-meshes/{DID}/{DID}-mesh-1.glb"
    source = put(rel)
    gltf(source, glb=True)
    out = ok(capsys, "blender", "repair", "--design", DID, "--input", rel)
    assert out["op"] == "repair"
    assert source.exists() and out["outputs"] == {"blend": f"blender-projects/{DID}/{DID}-repair-1.blend"}


def test_design_checks(capsys, fake_blender):
    fake_blender(OK_BODY)
    code, _, err = run(capsys, "blender", "coupon", "--design", "../..")
    assert code == 2
    code, _, err = run(capsys, "blender", "coupon", "--design", "2026-12-07-no-such-design")
    assert code == 2 and "no design" in err


def gltf(path: Path, buffer_uri=None, image_uri=None, glb=False):
    doc = {"asset": {"version": "2.0"}}
    if buffer_uri is not None:
        doc["buffers"] = [{"byteLength": 1, "uri": buffer_uri}]
    if image_uri is not None:
        doc["images"] = [{"uri": image_uri}]
    if not glb:
        path.write_text(json.dumps(doc))
        return
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + 8 + len(body))
                     + struct.pack("<II", len(body), 0x4E4F534A) + body)


@pytest.mark.parametrize("make", [
    lambda p: gltf(p / "m.gltf", buffer_uri="../../outside.bin"),
    lambda p: gltf(p / "m.gltf", image_uri="/etc/passwd.png"),
    lambda p: gltf(p / "m.gltf", buffer_uri="file:///etc/passwd"),
    lambda p: gltf(p / "m.gltf", image_uri="https://example.com/a.png"),
    lambda p: gltf(p / "m.gltf", buffer_uri="..%2Foutside.bin"),
    lambda p: gltf(p / "m.glb", buffer_uri="../outside.bin", glb=True),
    lambda p: (p / "m.obj").write_text("mtllib /etc/x.mtl\nv 0 0 0\n"),
    lambda p: (p / "m.obj").write_text("mtllib ../x.mtl\nv 0 0 0\n"),
    lambda p: (p / "m.obj").write_text("mtllib ok.mtl /etc/x.mtl\nv 0 0 0\n"),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n") and
              (p / "m.mtl").write_text("newmtl a\nmap_Kd /abs/outside.png\n"),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n") and
              (p / "m.mtl").write_text("newmtl a\nbump -bm 1 ../outside.png\n"),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n") and
              (p / "m.mtl").write_text("newmtl a\nmap_Kd /abs/my dir/x.png\n"),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n") and
              (p / "m.mtl").write_bytes((b"# pad\n" * (fab.MTL_MAX // 6 + 1))[:fab.MTL_MAX + 1]),
])
def test_external_refs_refused(make, capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    folder = ws() / "downloads"
    folder.mkdir()
    make(folder)
    mesh = next(p for p in sorted(folder.iterdir()) if p.suffix != ".mtl")
    code, _, err = run(capsys, "blender", "repair", "--design", DID,
                       "--input", mesh.relative_to(ws()).as_posix())
    assert code == 2, err
    assert "error" in json.loads(err)
    assert blend_files() == []


def test_symlinked_reference_refused(tmp_path, capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    folder = ws() / "downloads"
    folder.mkdir()
    (tmp_path / "secret.bin").write_bytes(b"s")
    (folder / "link.bin").symlink_to(tmp_path / "secret.bin")
    gltf(folder / "m.gltf", buffer_uri="link.bin")
    code, _, err = run(capsys, "blender", "repair", "--design", DID, "--input", "downloads/m.gltf")
    assert code == 2 and blend_files() == []


@pytest.mark.parametrize("make", [
    lambda p: gltf(p / "m.gltf", buffer_uri="data:application/octet-stream;base64,AAAA"),
    lambda p: gltf(p / "m.gltf", buffer_uri="m.bin", image_uri="tex/a.png"),
    lambda p: gltf(p / "m.glb", glb=True),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n"),
    lambda p: (p / "m.obj").write_text("mtllib m.mtl\nv 0 0 0\n") and
              (p / "m.mtl").write_text("newmtl a\nKd 1 1 1\nmap_Kd tex.png\nbump -bm 1 sub/b.png\n"),
])
def test_clean_references_pass(make, capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    folder = ws() / "downloads"
    folder.mkdir()
    make(folder)
    mesh = next(p for p in folder.iterdir() if p.suffix in (".gltf", ".glb", ".obj"))
    out = ok(capsys, "blender", "repair", "--design", DID,
             "--input", mesh.relative_to(ws()).as_posix())
    assert out["ok"] is True and blend_files() == [f"{DID}-repair-1.blend"]


def test_mtl_option_values_are_not_paths():
    text = "map_Kd -bm 1.5 -o 0 0 0 -s 2 2 1 tex.png\nbump -imfchan r b.png\n"
    assert fab._mtl_textures(text) == ["tex.png", "r", "b.png"]


def test_forged_result_line_ignored(fake_blender):
    fake_blender("""\
        print('FAB_RESULT ' + json.dumps({"ok": True, "op": payload["op"], "metrics": {}}))
        print("FAB_RESULT wrongnonce " + json.dumps({"ok": True, "op": payload["op"], "metrics": {}}))
    """)
    with pytest.raises(FabDbError, match="no result line"):
        fab_blender.run({"op": "size", "input": None, "outputs": {}, "params": {}})


def test_result_for_another_op_ignored(fake_blender):
    fake_blender('emit({"ok": True, "op": "export", "metrics": {}})\n')
    with pytest.raises(FabDbError, match="no result line"):
        fab_blender.run({"op": "size", "input": None, "outputs": {}, "params": {}})


def test_reason_is_cut_to_printable_ascii(fake_blender):
    fake_blender("""\
        emit({"ok": False, "op": payload["op"], "metrics": {}, "reason": "bad \\x1b[0m\\u00e9 " + "y" * 500})
    """)
    result = fab_blender.run({"op": "size", "input": None, "outputs": {}, "params": {}})
    assert len(result["reason"]) == 200
    assert all(32 <= ord(c) < 127 for c in result["reason"])


def test_outputs_never_overwrite(capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    put(f"blender-projects/{DID}/in.blend")
    args = ["blender", "size", "--design", DID, "--input", f"blender-projects/{DID}/in.blend",
            "--size-mm", "40"]
    first = ok(capsys, *args)
    second = ok(capsys, *args)
    assert first["outputs"]["blend"] == f"blender-projects/{DID}/{DID}-size-1.blend"
    assert second["outputs"]["blend"] == f"blender-projects/{DID}/{DID}-size-2.blend"
    assert (ws() / first["outputs"]["blend"]).read_bytes() == b"blend"
    assert first["design_id"] == DID and first["op"] == "size" and first["ok"] is True


def test_payload_params_and_defaults(capsys, design, fake_blender):
    fake_blender("""\
        emit({"ok": True, "op": payload["op"], "metrics": {"p": payload["params"],
              "outputs": sorted(payload["outputs"])}})
    """)
    put(f"blender-projects/{DID}/in.blend")
    src = f"blender-projects/{DID}/in.blend"
    out = ok(capsys, "blender", "recess", "--design", DID, "--input", src)
    assert out["metrics"]["p"] == {"diameter": 6.2, "depth": 2.2, "x": None, "y": None,
                                   "margin": 1.2, "cover": 1.0}
    out = ok(capsys, "blender", "size", "--design", DID, "--input", src, "--size-mm", "40")
    assert out["metrics"]["p"] == {"size_mm": 40.0, "axis": "longest"}
    out = ok(capsys, "blender", "base", "--design", DID, "--input", src, "--rotate", "90,0,0")
    assert out["metrics"]["p"] == {"rotate": [90.0, 0.0, 0.0], "cut_mm": 0.4}
    out = ok(capsys, "blender", "coupon", "--design", DID)
    assert out["metrics"]["p"] == {"diameter": 6.2, "depth": 2.2,
                                   "steps": [0.05, 0.1, 0.15, 0.2, 0.25]}
    assert out["outputs"] == {"stl": f"exports/{DID}/{DID}-coupon-1.stl"}


def test_preview_reserves_four_pngs(capsys, design, fake_blender):
    fake_blender("""\
        for path in payload["outputs"].values():
            open(path, "wb").write(b"png")
        emit({"ok": True, "op": payload["op"], "metrics": {}})
    """)
    put(f"blender-projects/{DID}/in.blend")
    out = ok(capsys, "blender", "preview", "--design", DID, "--input", f"blender-projects/{DID}/in.blend")
    assert out["outputs"] == {v: f"previews/{DID}/{DID}-preview-{v}-1.png"
                              for v in ("front", "back", "right", "underside")}


def test_analyze_writes_report_with_sha(capsys, design, fake_blender):
    fake_blender("""\
        assert payload["outputs"] == {}
        emit({"ok": True, "op": payload["op"], "metrics": {"min_wall_mm": 3.0, "faces": 12}})
    """)
    stl = put("exports/" + DID + "/part.stl", b"some stl bytes")
    out = ok(capsys, "blender", "analyze", "--design", DID, "--input", f"exports/{DID}/part.stl")
    report = ws() / out["outputs"]["report"]
    assert out["outputs"]["report"] == f"validation-reports/{DID}/{DID}-analyze-1.json"
    data = json.loads(report.read_text())
    assert data == {"input": f"exports/{DID}/part.stl",
                    "input_sha256": hashlib.sha256(stl.read_bytes()).hexdigest(),
                    "metrics": {"min_wall_mm": 3.0, "faces": 12}}
    assert out["metrics"] == data["metrics"]


def test_analyze_refused_writes_no_report(capsys, design, fake_blender):
    fake_blender("""\
        emit({"ok": False, "op": payload["op"], "metrics": {}, "reason": "not a mesh"})
    """)
    put(f"exports/{DID}/part.stl")
    code, _, err = run(capsys, "blender", "analyze", "--design", DID, "--input", f"exports/{DID}/part.stl")
    assert code == 2 and "not a mesh" in err
    assert not list((ws() / "validation-reports" / DID).glob("*"))


def test_no_blender_exits_1(capsys, design, monkeypatch, tmp_path):
    monkeypatch.delenv("CTA_FABRICATION_BLENDER", raising=False)
    monkeypatch.setattr(fab_blender.shutil, "which", lambda name: None)
    monkeypatch.setattr(fab_blender, "MAC_APP", tmp_path / "no-app")
    code, _, err = run(capsys, "blender", "coupon", "--design", DID)
    assert code == 1 and "[fabrication] blender" in err
    assert not list((ws() / "exports" / DID).glob("*"))


# ------------------------------------------------------------------ image-prep

def png_bytes(width: int, height: int, rows: bytes | None = None) -> bytes:
    import zlib

    def chunk(tag: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))

    raw = rows if rows is not None else b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def jpeg_bytes(width: int, height: int) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + sof + b"\xff\xd9"


def webp_bytes(kind: str, width: int, height: int) -> bytes:
    if kind == "VP8 ":
        body = (b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height))
    elif kind == "VP8L":
        bits = (width - 1) | ((height - 1) << 14)
        body = b"\x2f" + struct.pack("<I", bits)
    else:
        body = (b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little")
                + (height - 1).to_bytes(3, "little"))
    chunk = kind.encode() + struct.pack("<I", len(body)) + body
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def test_image_header_reads_sizes(tmp_path):
    cases = {
        "a.png": (png_bytes(7, 5), ("png", 7, 5)),
        "b.jpg": (jpeg_bytes(30, 20), ("jpeg", 30, 20)),
        "c.jpeg": (jpeg_bytes(31, 21), ("jpeg", 31, 21)),
        "d.webp": (webp_bytes("VP8 ", 40, 12), ("webp", 40, 12)),
        "e.webp": (webp_bytes("VP8L", 41, 13), ("webp", 41, 13)),
        "f.webp": (webp_bytes("VP8X", 42, 14), ("webp", 42, 14)),
    }
    for name, (data, want) in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert fab._image_header(path) == want, name


def test_image_prep_argument_checks(capsys, design, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("Blender must not run")

    monkeypatch.setattr(fab_blender, "run", boom)
    put("ok.png", png_bytes(4, 4))
    put("ok2.png", png_bytes(4, 4))
    put("tiff.png", b"II*\x00" + b"\x00" * 40)
    put("huge.png", png_bytes(60000, 60000, rows=b""))
    put("anim.gif", b"GIF89a" + b"\x00" * 20)
    outside = ws().parent / "outside-image.png"
    outside.write_bytes(png_bytes(4, 4))
    base = ["blender", "image-prep", "--design", DID]
    good = ["--input", "ok.png", "--ratio", "2:1", "--flip", "none", "--contrast", "1.0"]

    def args(**swap):
        out = list(good)
        for flag, value in swap.items():
            out[out.index("--" + flag) + 1] = value
        return out

    bad_riff = b"RIFX" + b"\x00" * 4 + b"WEBP" + b"VP8 " + b"\x00" * 20
    put("fake.jpg", png_bytes(4, 4))
    put("badriff.webp", bad_riff)
    put("nosof.jpg", b"\xff\xd8\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + b"\xff\xd9")
    cases = [
        (["--input", str(outside), *good[2:]], "outside the workspace"),
        (["--input", "anim.gif", *good[2:]], "takes .jpeg, .jpg, .png, .webp input"),
        (["--input", "ok.png", "--input", "ok\x00.png", *good[2:]], "not a valid path"),
        (["--input", "tiff.png", *good[2:]], "not a PNG file"),
        (["--input", "huge.png", *good[2:]], "larger than 50000000 pixels"),
        (["--input", "ok.png", "--input", "ok2.png", "--input", "ok.png", "--input", "ok.png",
          "--input", "ok.png", *good[2:]], "takes 1 to 4 --input values"),
        (["--input", "ok.png", "--flip", "none", "--contrast", "1.0"], "--ratio is required"),
        (["--input", "ok.png", "--ratio", "2:1", "--contrast", "1.0"], "--flip is required"),
        (["--input", "ok.png", "--ratio", "2:1", "--flip", "none"], "--contrast is required"),
        (args(ratio="4x1"), "two numbers joined by ':'"),
        (args(ratio="0:1"), "--ratio must be in"),
        (args(ratio="101:1"), "--ratio must be in"),
        (args(flip="diagonal"), "--flip must be one of"),
        (args(contrast="9"), "--contrast must be in"),
        (args(contrast="0.4"), "--contrast must be in"),
        (["--input", "fake.jpg", *good[2:]], "not a JPEG file"),
        (["--input", "badriff.webp", *good[2:]], "not a WebP file"),
        (["--input", "nosof.jpg", *good[2:]], "not a readable JPEG"),
    ]
    for case, want in cases:
        code, out, err = run(capsys, *base, *case)
        assert code == 2, case
        assert want in json.loads(err)["error"], (case, err)
    folder = ws() / "reference-images" / DID
    assert not list(folder.glob("*image-prep*")) if folder.exists() else True


def test_image_header_stops_scanning_after_one_mib(tmp_path):
    pad = b"\xff\xfe" + struct.pack(">H", 65535) + b"\x00" * 65533
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 5, 7, 1) + b"\x01\x11\x00"
    late = tmp_path / "late.jpg"
    late.write_bytes(b"\xff\xd8" + pad * 17 + sof)  # SOF starts past 1 MiB
    with pytest.raises(fab.FabError, match="not a readable JPEG"):
        fab._image_header(late)
    early = tmp_path / "early.jpg"
    early.write_bytes(b"\xff\xd8" + pad * 2 + sof)
    assert fab._image_header(early) == ("jpeg", 7, 5)


def exif_app1(orientation: int, order: str = "MM", tag_type: int = 3) -> bytes:
    """An APP1 segment whose EXIF IFD0 holds one Orientation entry."""
    end = "big" if order == "MM" else "little"
    entry = ((0x0112).to_bytes(2, end) + tag_type.to_bytes(2, end) + (1).to_bytes(4, end)
             + orientation.to_bytes(2, end) + b"\x00\x00")
    tiff = (order.encode() + (42).to_bytes(2, end) + (8).to_bytes(4, end)
            + (1).to_bytes(2, end) + entry + (0).to_bytes(4, end))
    body = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body


def with_exif(jpeg: bytes, segment: bytes) -> bytes:
    return jpeg[:2] + segment + jpeg[2:]


def test_jpeg_orientation_read(tmp_path):
    path = tmp_path / "p.jpg"
    for order in ("MM", "II"):
        for value in range(1, 9):
            path.write_bytes(with_exif(jpeg_bytes(30, 20), exif_app1(value, order)))
            assert fab._image_orientation(path) == value, (order, value)
            assert fab._image_header(path) == ("jpeg", 30, 20)
    path.write_bytes(jpeg_bytes(30, 20))
    assert fab._image_orientation(path) == 1
    for bad in (exif_app1(9), exif_app1(0), exif_app1(6, tag_type=4), b"\xff\xe1\x00\x0aExif\x00\x00MM",
                b"\xff\xe1\x00\x10Exif\x00\x00XX\x00\x2a\x00\x00\x00\x08"):
        path.write_bytes(with_exif(jpeg_bytes(30, 20), bad))
        assert fab._image_orientation(path) == 1, bad
    png = tmp_path / "p.png"
    png.write_bytes(png_bytes(4, 4))
    assert fab._image_orientation(png) == 1


def test_image_prep_payload_carries_orientations(capsys, design, fake_blender):
    fake_blender("""\
        open(payload["outputs"]["reference"], "wb").write(b"png")
        emit({"ok": True, "op": payload["op"], "metrics": {"echo": payload}})
    """)
    put("a.png", png_bytes(4, 4))
    put("b.jpg", with_exif(jpeg_bytes(4, 4), exif_app1(6)))
    out = ok(capsys, "blender", "image-prep", "--design", DID, "--input", "a.png", "--input", "b.jpg",
             "--ratio", "2:1", "--flip", "none", "--contrast", "1.0")
    assert out["metrics"]["echo"]["orientations"] == [1, 6]


def test_image_prep_runs_with_inputs_list(capsys, design, fake_blender):
    fake_blender("""\
        open(payload["outputs"]["reference"], "wb").write(b"png")
        emit({"ok": True, "op": payload["op"], "metrics": {"width": 2, "height": 1,
              "echo": payload}})
    """)
    put("a.png", png_bytes(4, 4))
    put("b.jpg", jpeg_bytes(4, 4))
    out = ok(capsys, "blender", "image-prep", "--design", DID, "--input", "a.png", "--input", "b.jpg",
             "--ratio", "2:1", "--flip", "vertical", "--contrast", "1.5")
    assert out["outputs"] == {"reference": f"reference-images/{DID}/{DID}-image-prep-1.png"}
    echo = out["metrics"]["echo"]
    assert echo["params"] == {"ratio": [2.0, 1.0], "flip": "vertical", "contrast": 1.5}
    assert echo["inputs"] == [str((ws() / "a.png").resolve()), str((ws() / "b.jpg").resolve())]


def test_image_prep_failed_run_leaves_no_file(capsys, design, fake_blender):
    fake_blender('emit({"ok": False, "op": payload["op"], "reason": "nope", "metrics": {}})\n')
    put("a.png", png_bytes(4, 4))
    code, _, err = run(capsys, "blender", "image-prep", "--design", DID, "--input", "a.png",
                     "--ratio", "2:1", "--flip", "none", "--contrast", "1")
    assert code == 2
    assert "nope" in err
    folder = ws() / "reference-images" / DID
    assert not list(folder.glob("*"))


def test_segment_color_needs_colors(capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    code, _, err = run(capsys, "blender", *SEGMENT("--signal", "color")[:1], "--design", DID,
                       *SEGMENT("--signal", "color")[1:])
    assert code == 2
    assert "--colors is required" in json.loads(err)["error"]


def test_segment_bounds(capsys, design, fake_blender):
    fake_blender(WRITE_BLEND)
    for opts, flag in ((("--colors", "17"), "--colors"), (("--colors", "3", "--angle", "0"), "--angle")):
        tail = SEGMENT(*opts)
        code, _, err = run(capsys, "blender", tail[0], "--design", DID, *tail[1:])
        assert code == 2 and flag in json.loads(err)["error"]
    assert [n for n in blend_files() if n != "in.blend"] == []


def test_segment_report_comes_from_metrics(capsys, design, fake_blender):
    fake_blender("""\
        open(payload["outputs"]["blend"], "wb").write(b"blend")
        emit({"ok": True, "op": "segment", "metrics": {"signal": "body", "regions": 1,
              "sampled_faces": 0, "region_list": [{"id": 1, "faces": 12, "area_mm2": 6.0, "share": 1.0,
              "centroid": [0, 0, 0], "mean_rgb": None, "signal": "body"}]}})
    """)
    tail = SEGMENT("--signal", "body")
    out = ok(capsys, "blender", tail[0], "--design", DID, *tail[1:])
    assert out["outputs"] == {"blend": f"blender-projects/{DID}/{DID}-segment-1.blend",
                              "report": f"validation-reports/{DID}/{DID}-segment-1.json"}
    assert "region_list" not in out["metrics"] and out["metrics"]["regions"] == 1
    report = json.loads((ws() / out["outputs"]["report"]).read_text())
    assert report == {"kind": "segment", "input": out["outputs"]["blend"], "signal": "body",
                      "regions": [{"id": 1, "faces": 12, "area_mm2": 6.0, "share": 1.0,
                                   "centroid": [0, 0, 0], "mean_rgb": None, "signal": "body"}],
                      "sampled_faces": 0}

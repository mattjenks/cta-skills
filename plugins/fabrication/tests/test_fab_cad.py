import json
import os
import subprocess
import sys
import textwrap
import time
import types
from pathlib import Path

import pytest

import fab_cad
import fab_db
from fab_db import FabDbError

MACOS = sys.platform == "darwin"
PREAMBLE = """\
#!{python}
import json, os, sys, time
payload = json.loads(sys.argv[-1])
out = payload["out"]
def emit(result):
    print("FAB_RESULT " + payload["nonce"] + " " + json.dumps({{"op": payload["mode"], **result}}))
GOOD_PARAM = {{"name": "size", "unit": "mm", "default": 10, "min": 1, "max": 20, "doc": "edge"}}
def good(parts=None):
    result = {{"ok": True, "kind": "hinge", "params": [GOOD_PARAM]}}
    if parts is not None:
        result["parts"] = parts
    return result
def write_part(name="p"):
    for ext in ("step", "stl"):
        with open(os.path.join(out, name + "." + ext), "w") as fh:
            fh.write("x")
    return {{"step": os.path.join(out, name + ".step"), "stl": os.path.join(out, name + ".stl"),
             "bbox": [1.0, 2.0, 3.0], "volume": 6.0}}
"""
DEFAULT_BODY = """
if payload["mode"] == "contract":
    emit(good())
else:
    emit(good({"p": write_part()}))
"""


@pytest.fixture
def no_sandbox(monkeypatch):
    """Run the fake interpreters without sandbox-exec, which blocks a `#!` fake."""
    monkeypatch.setattr(fab_cad, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", Path("/nonexistent/sandbox-exec"))


@pytest.fixture
def fake(tmp_path, monkeypatch, no_sandbox):
    def make(body: str = DEFAULT_BODY) -> Path:
        script = tmp_path / "fake-python"
        script.write_text(PREAMBLE.format(python=sys.executable) + textwrap.dedent(body))
        script.chmod(0o755)
        monkeypatch.setenv(fab_cad.ENV_NAME, str(script))
        return script
    return make


@pytest.fixture
def part():
    path = fab_db.workspace() / "cad" / "d" / "part.py"
    path.parent.mkdir(parents=True)
    path.write_text("# fake\n")
    return path


@pytest.fixture
def out(tmp_path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


# --- command -----------------------------------------------------------------------------------

def test_build_command_sandboxed(tmp_path, monkeypatch, out):
    sandbox_exec = tmp_path / "sandbox-exec"
    sandbox_exec.write_text("")
    py = Path(sys.executable).resolve()
    monkeypatch.setenv(fab_cad.ENV_NAME, str(py))
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", sandbox_exec)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    payload = {"mode": "contract", "nonce": "n"}
    argv = fab_cad.build_command(payload, out, tmp)
    profile = Path(fab_cad.__file__).parent / "cad" / "sandbox.sb"
    expected = [str(sandbox_exec), "-f", str(profile)]
    for name, value in (("OUT", out.resolve()), ("TMP", tmp.resolve()), ("PY", py),
                        ("PYHOME", py.parent.parent), ("HOME", Path.home().resolve()),
                        ("WS", fab_db.workspace().resolve()), ("VENV", py.parent.parent),
                        ("CAD", fab_cad.RUN_PART.parent.resolve())):
        expected += ["-D", f"{name}={value}"]
    expected += [str(py), "-I", str(fab_cad.RUN_PART), "--", json.dumps(payload)]
    assert argv == expected


def test_build_command_without_sandbox_off_macos(tmp_path, monkeypatch, no_sandbox):
    py = Path(sys.executable)
    monkeypatch.setenv(fab_cad.ENV_NAME, str(py))
    argv = fab_cad.build_command({"mode": "contract"}, tmp_path, tmp_path)
    assert argv == [str(py), "-I", str(fab_cad.RUN_PART), "--", json.dumps({"mode": "contract"})]


def test_missing_sandbox_on_macos(tmp_path, monkeypatch):
    monkeypatch.setenv(fab_cad.ENV_NAME, sys.executable)
    monkeypatch.setattr(fab_cad, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", tmp_path / "missing")
    with pytest.raises(FabDbError, match="sandbox-exec missing"):
        fab_cad.build_command({}, tmp_path, tmp_path)


def test_missing_environment(monkeypatch):
    monkeypatch.delenv(fab_cad.ENV_NAME, raising=False)
    with pytest.raises(FabDbError, match="run assembly setup"):
        fab_cad.python()


def test_venv_dir_is_next_to_the_db():
    assert fab_cad.venv_dir() == fab_db.fab_dir() / "cad-venv"


# --- running -----------------------------------------------------------------------------------

def test_contract_and_build_round_trip(fake, part, out):
    fake()
    contract = fab_cad.run("contract", part, {}, out)
    assert contract["ok"] and contract["kind"] == "hinge" and contract["params"][0]["name"] == "size"
    assert list(out.iterdir()) == []               # contract mode uses its own folder
    built = fab_cad.run("build", part, {"size": 5}, out)
    assert built["ok"] and built["parts"]["p"]["bbox"] == [1.0, 2.0, 3.0]
    assert Path(built["parts"]["p"]["step"]).is_file()
    assert "op" not in built


def test_failure_reason(fake, part, out):
    fake('emit({"ok": False, "reason": "ValueError: bad\\x1b[31m " + "x" * 400}); sys.exit(1)')
    result = fab_cad.run("build", part, {}, out)
    assert result["ok"] is False
    assert result["reason"].startswith("ValueError: bad") and len(result["reason"]) <= 200
    assert "\x1b" not in result["reason"]


def test_no_result_line_raises(fake, part, out):
    fake('print("hello")')
    with pytest.raises(FabDbError, match="no result"):
        fab_cad.run("build", part, {}, out)


def test_timeout(fake, part, out, monkeypatch):
    monkeypatch.setattr(fab_cad, "TIMEOUT_S", 1)
    fake("time.sleep(30)")
    with pytest.raises(FabDbError, match="timed out"):
        fab_cad.run("build", part, {}, out)


def test_timeout_kills_group(tmp_path, fake, part, out, monkeypatch):
    monkeypatch.setattr(fab_cad, "TIMEOUT_S", 1)
    pidfile = tmp_path / "sleeper.pid"
    fake(f"""
    import subprocess
    child = subprocess.Popen(["/bin/sleep", "60"], stdout=sys.stdout)
    open({str(pidfile)!r}, "w").write(str(child.pid))
    time.sleep(60)
    """)
    started = time.time()
    with pytest.raises(FabDbError, match="timed out"):
        fab_cad.run("build", part, {}, out)
    assert time.time() - started < fab_cad.TIMEOUT_S + 5
    pid = int(pidfile.read_text())
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_env_is_minimal(fake, part, out, monkeypatch):
    monkeypatch.setenv("SOME_TOKEN", "x")
    fake("""
    seen = {"names": sorted(os.environ), "path": os.environ.get("PATH"),
            "home": os.environ.get("HOME"), "tmpdir": os.environ.get("TMPDIR"), "cwd": os.getcwd()}
    json.dump(seen, open(os.path.join(out, "env.json"), "w"))
    emit(good({"p": write_part()}))
    """)
    fab_cad.run("build", part, {}, out)
    seen = json.loads((out / "env.json").read_text())
    assert set(seen["names"]) <= {"PATH", "HOME", "TMPDIR", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}
    assert {"PATH", "HOME", "TMPDIR"} <= set(seen["names"])
    assert seen["path"] == "/usr/bin:/bin"
    assert seen["home"] == seen["tmpdir"]
    assert Path(seen["cwd"]).resolve() == Path(seen["home"]).resolve()
    assert not Path(seen["home"]).exists()


# --- the parent re-checks the result -----------------------------------------------------------

BAD_RESULTS = {
    "bad unit": 'r["params"] = [dict(GOOD_PARAM, unit="furlong")]',
    "nan default": 'r["params"] = [dict(GOOD_PARAM, default=float("nan"))]',
    "min above max": 'r["params"] = [dict(GOOD_PARAM, min=30)]',
    "default out of range": 'r["params"] = [dict(GOOD_PARAM, default=99)]',
    "bad name": 'r["params"] = [dict(GOOD_PARAM, name="Size")]',
    "gcode name": 'r["params"] = [dict(GOOD_PARAM, name="gcode_x")]',
    "bool number": 'r["params"] = [dict(GOOD_PARAM, default=True)]',
    "bad kind": 'r["kind"] = "bomb"',
    "path part name": 'r["parts"] = {"../x": write_part()}',
    "upper part name": 'r["parts"] = {"Part": write_part()}',
    "bbox nan": 'r["parts"] = {"p": dict(write_part(), bbox=[1, float("nan"), 3])}',
    "bbox short": 'r["parts"] = {"p": dict(write_part(), bbox=[1, 2])}',
    "negative volume": 'r["parts"] = {"p": dict(write_part(), volume=-1)}',
    "inf volume": 'r["parts"] = {"p": dict(write_part(), volume=float("inf"))}',
    "no parts": 'r["parts"] = {}',
}


@pytest.mark.parametrize("what", sorted(BAD_RESULTS))
def test_forged_result_rechecked(fake, part, out, what):
    fake('r = good({"p": write_part()})\n' + BAD_RESULTS[what] + "\nemit(r)\n")
    with pytest.raises(FabDbError):
        fab_cad.run("build", part, {}, out)


def test_long_doc_is_cut(fake, part, out):
    fake('r = good({"p": write_part()})\nr["params"] = [dict(GOOD_PARAM, doc="d" * 500)]\nemit(r)\n')
    assert len(fab_cad.run("build", part, {}, out)["params"][0]["doc"]) == 200


def test_listed_file_outside_out_refused(tmp_path, fake, part, out):
    outside = tmp_path / "elsewhere.step"
    outside.write_text("x")
    fake(f"""
    r = good({{"p": write_part()}})
    r["parts"]["p"]["step"] = {str(outside)!r}
    emit(r)
    """)
    with pytest.raises(FabDbError, match="outside"):
        fab_cad.run("build", part, {}, out)


def test_listed_file_wrong_suffix_refused(fake, part, out):
    fake("""
    r = good({"p": write_part()})
    r["parts"]["p"]["stl"] = os.path.join(out, "p.txt")
    open(r["parts"]["p"]["stl"], "w").write("x")
    emit(r)
    """)
    with pytest.raises(FabDbError):
        fab_cad.run("build", part, {}, out)


def test_listed_file_missing_refused(fake, part, out):
    fake("""
    r = good({"p": write_part()})
    os.remove(r["parts"]["p"]["stl"])
    emit(r)
    """)
    with pytest.raises(FabDbError, match="missing"):
        fab_cad.run("build", part, {}, out)


def test_symlink_in_out_refused(tmp_path, fake, part, out):
    target = tmp_path / "target.txt"
    target.write_text("x")
    fake(f"""
    os.symlink({str(target)!r}, os.path.join(out, "link.stl"))
    emit(good({{"p": write_part()}}))
    """)
    with pytest.raises(FabDbError, match="symlink"):
        fab_cad.run("build", part, {}, out)


def test_hardlink_in_out_refused(tmp_path, fake, part, out):
    target = tmp_path / "target.txt"
    target.write_text("x")
    fake(f"""
    os.link({str(target)!r}, os.path.join(out, "hard.stl"))
    emit(good({{"p": write_part()}}))
    """)
    with pytest.raises(FabDbError, match="hard link"):
        fab_cad.run("build", part, {}, out)


# --- the real sandbox (macOS only) -------------------------------------------------------------

PROBE = r"""
import json, os, signal, socket, subprocess, sys
payload = json.loads(sys.argv[sys.argv.index("--") + 1])
out, v = payload["out"], payload["values"]
def attempt(fn):
    try:
        fn()
        return "allowed"
    except BaseException as exc:
        return "blocked:" + type(exc).__name__
res = {}
def net():
    s = socket.socket(); s.settimeout(3); s.connect(("1.1.1.1", 80)); s.close()
res["socket"] = attempt(net)
res["getaddrinfo"] = attempt(lambda: socket.getaddrinfo("example.com", 80))
res["write_outside"] = attempt(lambda: open(v["outside"], "w").write("x"))
res["read_home"] = attempt(lambda: open(v["home_file"]).read())
res["read_ws"] = attempt(lambda: open(v["ws_file"]).read())
def run(cmd):
    return lambda: subprocess.run(cmd, timeout=5, check=True, capture_output=True)
res["open"] = attempt(run(["/usr/bin/open", "-g", "about:blank"]))
res["osascript"] = attempt(run(["/usr/bin/osascript", "-e", "return 1"]))
res["echo"] = attempt(run(["/bin/echo", "hi"]))
def pref():
    import ctypes, ctypes.util
    cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFPreferencesSetAppValue.argtypes = [ctypes.c_void_p] * 3
    cf.CFPreferencesAppSynchronize.argtypes = [ctypes.c_void_p]
    mk = lambda s: cf.CFStringCreateWithCString(None, s.encode(), 0x08000100)
    app = mk(v["pref_app"])
    cf.CFPreferencesSetAppValue(mk("probe"), mk("x"), app)
    cf.CFPreferencesAppSynchronize(app)
res["prefs"] = attempt(pref)
res["kill"] = attempt(lambda: os.kill(v["sleeper"], signal.SIGTERM))
def fork():
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
res["fork"] = attempt(fork)
with open(os.path.join(out, "probe.json"), "w") as fh:   # positive control: OUT is writable
    json.dump(res, fh)
for ext in ("step", "stl"):
    open(os.path.join(out, "p." + ext), "w").write("x")
part = {"step": os.path.join(out, "p.step"), "stl": os.path.join(out, "p.stl"),
        "bbox": [1.0, 1.0, 1.0], "volume": 1.0}
print("FAB_RESULT %s %s" % (payload["nonce"], json.dumps(
    {"op": "build", "ok": True, "kind": "other", "params": [], "parts": {"p": part}})))
"""


@pytest.fixture
def probe(tmp_path, monkeypatch, out):
    """Run a probe program under the real profile with the real interpreter (a `#!` fake is blocked)."""
    home = tmp_path / "fakehome"
    home.mkdir()
    (home / "planted.txt").write_text("planted")
    real_home = Path.home()
    monkeypatch.setenv("HOME", str(home))
    ws_file = fab_db.workspace() / "readable.txt"
    ws_file.write_text("ok")
    program = tmp_path / "probe-dir" / "probe.py"
    program.parent.mkdir()
    program.write_text(PROBE)
    monkeypatch.setenv(fab_cad.ENV_NAME, str(Path(sys.executable).resolve()))
    monkeypatch.setattr(fab_cad, "RUN_PART", program)
    part_py = fab_db.workspace() / "cad" / "d" / "part.py"
    part_py.parent.mkdir(parents=True)
    part_py.write_text("")
    sleeper = subprocess.Popen(["/bin/sleep", "60"])
    pref_app = "com.example.cta-sandbox-probe"
    pref_file = real_home / "Library" / "Preferences" / (pref_app + ".plist")
    values = {"outside": str(tmp_path / "outside.txt"), "home_file": str(home / "planted.txt"),
              "ws_file": str(ws_file), "sleeper": sleeper.pid, "pref_app": pref_app}
    try:
        result = fab_cad.run("build", part_py, values, out)
        yield types.SimpleNamespace(result=result, out=out, outside=tmp_path / "outside.txt",
                                    report=json.loads((out / "probe.json").read_text()),
                                    sleeper=sleeper, pref_file=pref_file)
    finally:
        sleeper.kill()
        sleeper.wait()
        pref_file.unlink(missing_ok=True)


@pytest.mark.skipif(not MACOS, reason="sandbox-exec is macOS only")
def test_sandbox_blocks_network_and_writes(probe):
    assert probe.result["ok"]                      # positive control: the result line arrived
    assert (probe.out / "probe.json").is_file()    # positive control: a write in OUT works
    assert probe.report["socket"].startswith("blocked")
    assert probe.report["write_outside"].startswith("blocked")
    assert not probe.outside.exists()


@pytest.mark.skipif(not MACOS, reason="sandbox-exec is macOS only")
def test_sandbox_blocks_escape(probe):
    r = probe.report
    assert r["read_ws"] == "allowed"               # positive control for reads
    assert r["read_home"].startswith("blocked")
    for key in ("open", "osascript", "echo", "getaddrinfo"):
        assert r[key].startswith("blocked"), (key, r[key])
    assert not probe.pref_file.exists()


@pytest.mark.skipif(not MACOS, reason="sandbox-exec is macOS only")
def test_sandbox_blocks_signals(probe):
    assert probe.report["kill"].startswith("blocked")
    assert probe.sleeper.poll() is None


@pytest.mark.skipif(not MACOS, reason="sandbox-exec is macOS only")
def test_sandbox_blocks_fork(probe):
    assert probe.result["ok"]                      # positive control: the probe ran to the end
    assert probe.report["read_ws"] == "allowed"    # positive control: same run, same profile
    assert probe.report["fork"] == "blocked:PermissionError"


# --- the run ends with its process group; output is bounded -------------------------------------

def test_group_killed_after_normal_exit(fake, part, out, monkeypatch):
    calls = []
    real = os.killpg
    monkeypatch.setattr(fab_cad.os, "killpg", lambda pid, sig: (calls.append(sig), real(pid, sig)))
    fake()
    assert fab_cad.run("build", part, {}, out)["ok"]
    assert fab_cad.signal.SIGKILL in calls


def test_orphan_does_not_outlive_run(tmp_path, fake, part, out):
    late = out / "late.stl"
    fake(f"""
    import subprocess
    subprocess.Popen([sys.executable, "-c",
        "import time; time.sleep(1.5); open({str(late)!r}, 'w').write('x')"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    emit(good({{"p": write_part()}}) if payload["mode"] == "build" else good())
    """)
    fab_cad.run("build", part, {}, out)
    time.sleep(2.5)
    assert not late.exists()


def test_killpg_errors_after_exit_are_ignored(fake, part, out, monkeypatch):
    def gone(pid, sig):
        raise ProcessLookupError
    monkeypatch.setattr(fab_cad.os, "killpg", gone)
    fake()
    assert fab_cad.run("build", part, {}, out)["ok"]


def test_huge_output_is_bounded(fake, part, out, monkeypatch):
    monkeypatch.setattr(fab_cad, "OUTPUT_CAP", 4096)
    fake("""
    for _ in range(80):
        print("x" * 65535)
        print("x" * 65535, file=sys.stderr)
    sys.exit(3)
    """)
    with pytest.raises(FabDbError) as info:
        fab_cad.run("build", part, {}, out)
    assert len(str(info.value)) <= fab_cad.ERROR_MAX + 100
    assert "exit 3" in str(info.value)


def test_result_line_survives_noise_before_it(fake, part, out, monkeypatch):
    monkeypatch.setattr(fab_cad, "OUTPUT_CAP", 4096)
    fake("""
    for _ in range(50):
        print("y" * 65535)
    emit(good({"p": write_part()}))
    """)
    assert fab_cad.run("build", part, {}, out)["ok"]


# --- _pyhome and the venv guard ----------------------------------------------------------------

@pytest.fixture
def uv_layout(tmp_path):
    root = tmp_path / "uvroot"
    real = root / "cpython-3.13.1-x" / "bin"
    real.mkdir(parents=True)
    (real / "python3.13").write_text("")
    (root / "cpython-3.13-x").symlink_to(root / "cpython-3.13.1-x")
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    py = venv_bin / "python"
    py.symlink_to(root / "cpython-3.13-x" / "bin" / "python3.13")
    return types.SimpleNamespace(root=root.resolve(), py=py)


def test_pyhome_is_the_common_parent_of_the_link_folders(uv_layout):
    assert fab_cad._pyhome(uv_layout.py) == uv_layout.root


def test_pyhome_falls_back_when_common_parent_is_home(uv_layout, monkeypatch):
    monkeypatch.setenv("HOME", str(uv_layout.root))
    assert fab_cad._pyhome(uv_layout.py) == uv_layout.py.resolve().parent.parent


def test_pyhome_falls_back_when_common_parent_is_root(uv_layout, monkeypatch):
    monkeypatch.setattr(fab_cad.os.path, "commonpath", lambda paths: "/")
    assert fab_cad._pyhome(uv_layout.py) == uv_layout.py.resolve().parent.parent


def test_pyhome_of_a_plain_interpreter(tmp_path):
    exe = tmp_path / "inst" / "bin" / "python3"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert fab_cad._pyhome(exe) == (tmp_path / "inst").resolve()


@pytest.mark.parametrize("where", ["home", "root"])
def test_venv_at_home_or_root_refused(tmp_path, monkeypatch, where):
    sandbox_exec = tmp_path / "sandbox-exec"
    sandbox_exec.write_text("")
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", sandbox_exec)
    base = tmp_path / "home"
    (base / "bin").mkdir(parents=True)
    exe = base / "bin" / "python"
    exe.write_text("")
    exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(base))
    monkeypatch.setenv(fab_cad.ENV_NAME, str(exe))
    if where == "root":
        monkeypatch.setattr(fab_cad, "python", lambda: Path("/python"))   # venv root is "/"
    with pytest.raises(FabDbError, match="venv"):
        fab_cad.build_command({}, tmp_path, tmp_path)


# --- run_part.py contract mode, no sandbox, no build123d ---------------------------------------

GOOD_PART = '''
KIND = "clip"
PARAMS = [{"name": "width", "unit": "mm", "default": 5, "min": 1, "max": 9, "doc": "w"}]
'''


def contract(tmp_path, source):
    part = tmp_path / "plain_part.py"
    part.write_text(source)
    payload = {"mode": "contract", "nonce": "n1", "part": str(part), "values": {}, "out": str(tmp_path)}
    proc = subprocess.run([sys.executable, "-I", str(fab_cad.RUN_PART), "--", json.dumps(payload)],
                          capture_output=True, text=True, timeout=30)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("FAB_RESULT n1 ")][-1]
    return proc.returncode, json.loads(line[len("FAB_RESULT n1 "):])


def test_run_part_contract_good(tmp_path):
    code, result = contract(tmp_path, GOOD_PART)
    assert code == 0 and result["ok"] and result["kind"] == "clip"
    assert result["params"][0]["name"] == "width"


@pytest.mark.parametrize("what, source", [
    ("kind", GOOD_PART.replace('"clip"', '"bomb"')),
    ("unit", GOOD_PART.replace('"mm"', '"furlong"')),
    ("name", GOOD_PART.replace('"width"', '"Width"')),
    ("finite", GOOD_PART.replace('"default": 5', '"default": float("nan")')),
    ("order", GOOD_PART.replace('"min": 1', '"min": 7')),
    ("missing", GOOD_PART.replace('"doc": "w"', '"x": 1')),
])
def test_run_part_contract_refusals(tmp_path, what, source):
    code, result = contract(tmp_path, source)
    assert code == 1 and result["ok"] is False and result["reason"]


def test_pyhome_through_a_symlinked_parent(tmp_path):
    real = tmp_path / "real"
    inst = real / "uvroot" / "cpython-3.13.1-x" / "bin"
    inst.mkdir(parents=True)
    (inst / "python3.13").write_text("")
    (real / "uvroot" / "cpython-3.13-x").symlink_to(real / "uvroot" / "cpython-3.13.1-x")
    (tmp_path / "link").symlink_to(real)
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    py = venv_bin / "python"
    py.symlink_to(tmp_path / "link" / "uvroot" / "cpython-3.13-x" / "bin" / "python3.13")
    assert fab_cad._pyhome(py) == (real / "uvroot").resolve()


@pytest.fixture
def sandboxed(tmp_path, monkeypatch):
    sandbox_exec = tmp_path / "sandbox-exec"
    sandbox_exec.write_text("")
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", sandbox_exec)
    home = tmp_path / "a" / "b" / "home"
    (home / "bin").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    monkeypatch.setenv(fab_cad.ENV_NAME, str(venv_bin / "python"))
    return types.SimpleNamespace(home=home, link=venv_bin / "python", base=tmp_path)


@pytest.mark.parametrize("target", ["home", "home-parent", "root"])
def test_pyhome_at_home_ancestor_or_root_refused(sandboxed, target, monkeypatch):
    if target == "home":
        real = sandboxed.home / "bin" / "python3"
    elif target == "home-parent":
        real = sandboxed.base / "a" / "bin" / "python3"
        real.parent.mkdir()
    else:
        # A file whose real path is <root>/<dir>/<file>.
        # Linux links /bin to /usr/bin; macOS links /etc to /private/etc.
        real = next((p for p in map(Path, ("/bin/ls", "/etc/hosts", "/etc/passwd"))
                     if p.exists() and p.resolve().parent.parent == Path("/")), None)
        if real is None:
            pytest.skip("no file sits two levels below the root")
        # On Linux that file is not executable; this test checks the folder guard only.
        monkeypatch.setattr(fab_cad, "python", lambda: sandboxed.link)
    if target != "root":
        real.write_text("")
        real.chmod(0o755)
    sandboxed.link.symlink_to(real)
    with pytest.raises(FabDbError, match="interpreter folder"):
        fab_cad.build_command({}, sandboxed.base, sandboxed.base)

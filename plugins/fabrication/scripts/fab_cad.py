"""Runs a part.py with build123d in a fixed environment under sandbox-exec. Standard library only.

Mirrors fab_blender.py: an argument list (never a shell), a constant program (`cad/run_part.py`), the
payload passed as one JSON argument after `--`, a timeout, and one `FAB_RESULT <nonce> <json>` line.
The part code is untrusted, so the parent re-checks everything the child prints or writes.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import fab_blender
import fab_db
import fab_slice
from fab_db import FabDbError

TIMEOUT_S = 300
B123D_PIN = "build123d==0.14.0"
PYTHON_VERSION = "3.13"
ENV_NAME = "CTA_FABRICATION_CAD_PYTHON"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
RUN_PART = Path(__file__).parent / "cad" / "run_part.py"
PROFILE = Path(__file__).parent / "cad" / "sandbox.sb"
LOCK = Path(__file__).parent / "cad" / "requirements.lock"

KINDS = ("hinge", "spring", "clip", "latch", "joint", "fastener", "other")
UNITS = ("mm", "deg", "count")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
MISSING = "CAD environment missing; run assembly setup"
KILL_WAIT_S = 5
OUTPUT_CAP = 64 * 1024   # bytes kept from the end of each of stdout and stderr
ERROR_MAX = 500
_clean = fab_blender._clean


def venv_dir() -> Path:
    return fab_db.fab_dir() / "cad-venv"


def _venv_python() -> Path:
    return venv_dir() / "bin" / "python"


def _check_call(argv: list[str], what: str) -> None:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FabDbError(f"{what} failed: {_clean(exc)}") from None
    if proc.returncode != 0:
        tail = " | ".join([ln for ln in (proc.stderr or "").splitlines() if ln.strip()][-5:])
        raise FabDbError(f"{what} failed: {_clean(tail, ERROR_MAX)}")


def setup() -> dict:
    """Create the CAD environment from the hash-locked, wheels-only requirements. Idempotent."""
    venv = venv_dir()
    py = _venv_python()
    _check_call(["uv", "venv", "--managed-python", "--python", PYTHON_VERSION, "--allow-existing",
                 str(venv)], "creating the CAD environment")
    _check_call(["uv", "pip", "install", "--python", str(py), "--require-hashes", "--only-binary",
                 ":all:", "--compile-bytecode", "-r", str(LOCK)], "installing build123d")
    return {"python": str(py), "build123d": B123D_PIN.split("==", 1)[1]}


def python() -> Path:
    override = os.environ.get(ENV_NAME)
    path = Path(override) if override else _venv_python()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise FabDbError(MISSING)
    return path


def _pyhome(py: Path, resolved: Path | None = None) -> Path:
    """The folder the sandbox may read for the interpreter's files.

    A uv venv links to `<root>/cpython-3.13-<os>/bin/python3.13`, itself a link to
    `<root>/cpython-3.13.<n>-<os>/`. The sandbox must read both link folders to follow the exec, so
    the folder is their common parent (the uv python root), not only the resolved install folder.
    """
    resolved = resolved or py.resolve()
    home = resolved.parent.parent
    if py.is_symlink():
        hop = Path(os.path.abspath(Path(py.parent) / os.readlink(py))).parent.parent
        first = hop.parent.resolve() / hop.name   # resolve the root, keep the link folder's own name
        common = Path(os.path.commonpath([home, first]))
        if common != Path(common.anchor) and common != Path.home().resolve():
            return common
    return home


def build_command(payload: dict, out_dir: Path, tmp_dir: Path) -> list[str]:
    py = python()
    prefix: list[str] = []
    if SANDBOX_EXEC.exists():
        resolved = py.resolve()
        venv = py.parent.parent.resolve()
        if venv in (Path(venv.anchor), Path.home().resolve()):
            raise FabDbError("CAD venv must not be the home folder or the root")
        pyhome = _pyhome(py, resolved)
        home = Path.home().resolve()
        if pyhome == Path(pyhome.anchor) or pyhome == home or pyhome in home.parents:
            raise FabDbError("CAD interpreter folder must not be the root, home or a parent of home")
        params = {"OUT": out_dir, "TMP": tmp_dir, "PY": resolved, "PYHOME": pyhome,
                  "HOME": Path.home(), "WS": fab_db.workspace(), "VENV": py.parent.parent,
                  "CAD": RUN_PART.parent}
        prefix = [str(SANDBOX_EXEC), "-f", str(PROFILE)]
        for name, value in params.items():
            prefix += ["-D", f"{name}={Path(value).resolve()}"]
    elif sys.platform == "darwin":
        raise FabDbError("sandbox-exec missing")
    return prefix + [str(py), "-I", str(RUN_PART), "--", json.dumps(payload)]


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_param(entry: object) -> dict:
    if not isinstance(entry, dict):
        raise FabDbError("CAD result has a bad parameter")
    name = entry.get("name")
    if (not isinstance(name, str) or not NAME_RE.fullmatch(name) or fab_slice.FORBIDDEN_KEY(name)
            or entry.get("unit") not in UNITS):
        raise FabDbError("CAD result has a bad parameter name or unit")
    if not all(_number(entry.get(k)) for k in ("default", "min", "max")):
        raise FabDbError(f"CAD parameter {name} has a value that is not a finite number")
    if not entry["min"] <= entry["default"] <= entry["max"]:
        raise FabDbError(f"CAD parameter {name} needs min <= default <= max")
    return {"name": name, "unit": entry["unit"], "default": entry["default"], "min": entry["min"],
            "max": entry["max"], "doc": _clean(entry.get("doc", ""))}


def _check_listed(raw: object, suffix: str, out_root: Path) -> str:
    if not isinstance(raw, str) or not raw:
        raise FabDbError("CAD result lists a bad file")
    path = Path(raw)
    if path.suffix != suffix:
        raise FabDbError(f"CAD result lists a file that is not {suffix}")
    try:
        info = path.lstat()
    except OSError:
        raise FabDbError("CAD result lists a file that is missing") from None
    resolved = path.resolve()
    if not resolved.is_relative_to(out_root) or resolved == out_root:
        raise FabDbError("CAD result lists a file outside the output folder")
    if not os.path.isfile(resolved) or info.st_nlink > 1 or path.is_symlink():
        raise FabDbError("CAD result lists a file that is not a plain file")
    return str(resolved)


def _check_parts(raw: object, out_root: Path) -> dict:
    if not isinstance(raw, dict) or not raw:
        raise FabDbError("CAD result lists no parts")
    parts = {}
    for name, entry in raw.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name) or not isinstance(entry, dict):
            raise FabDbError("CAD result has a bad part name")
        bbox, volume = entry.get("bbox"), entry.get("volume")
        if not (isinstance(bbox, list) and len(bbox) == 3 and all(_number(v) for v in bbox)):
            raise FabDbError(f"CAD part {name} has a bad bounding box")
        if not _number(volume) or volume < 0:
            raise FabDbError(f"CAD part {name} has a bad volume")
        parts[name] = {"step": _check_listed(entry.get("step"), ".step", out_root),
                       "stl": _check_listed(entry.get("stl"), ".stl", out_root),
                       "bbox": [float(v) for v in bbox], "volume": float(volume)}
    return parts


def _walk_out(out_root: Path) -> None:
    """Refuse any symlink or hard link the part code left in the output folder."""
    for folder, dirs, files in os.walk(out_root):
        for name in dirs + files:
            info = (Path(folder) / name).lstat()
            if os.path.islink(Path(folder) / name) or (info.st_mode & 0o170000) == 0o120000:
                raise FabDbError("CAD output holds a symlink")
            if name in files and info.st_nlink > 1:
                raise FabDbError("CAD output holds a hard link")


def _check_result(result: dict, mode: str, out_root: Path | None) -> dict:
    if result["ok"] is False:
        return {"ok": False, "reason": _clean(result.get("reason", ""))}
    if result.get("kind") not in KINDS:
        raise FabDbError("CAD result has a bad kind")
    params = result.get("params")
    if not isinstance(params, list):
        raise FabDbError("CAD result has no parameters")
    checked = {"ok": True, "kind": result["kind"], "params": [_check_param(p) for p in params]}
    if mode == "build":
        _walk_out(out_root)
        checked["parts"] = _check_parts(result.get("parts"), out_root)
    return checked


class _Tail:
    """Read a pipe to its end and keep only the last OUTPUT_CAP bytes."""

    def __init__(self, pipe) -> None:
        self.pipe, self.data = pipe, b""
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def _pump(self) -> None:
        try:
            while chunk := self.pipe.read1(65536):
                self.data = (self.data + chunk)[-OUTPUT_CAP:]
        except (OSError, ValueError):
            pass

    def finish(self) -> str:
        self.thread.join(KILL_WAIT_S)
        try:
            self.pipe.close()
        except OSError:
            pass
        return self.data.decode("utf-8", errors="replace")


def _end_group(proc: subprocess.Popen) -> None:
    """Kill whatever the part code left running in its process group."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _execute(payload: dict, out_dir: Path, tmp_dir: Path) -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_dir), "TMPDIR": str(tmp_dir)}
    argv = build_command(payload, out_dir, tmp_dir)
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, cwd=tmp_dir, start_new_session=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FabDbError(f"could not run the CAD runner: {_clean(exc)}") from None
    out_tail, err_tail = _Tail(proc.stdout), _Tail(proc.stderr)
    try:
        proc.wait(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _end_group(proc)
        proc.kill()
        proc.wait()
        out_tail.finish()
        err_tail.finish()
        raise FabDbError(f"CAD runner timed out after {TIMEOUT_S} s") from None
    _end_group(proc)
    return proc.returncode, out_tail.finish(), err_tail.finish()


def run(mode: str, part: Path, values: dict, out_dir: Path) -> dict:
    """Run `part` in `contract` or `build` mode and return the checked result. Raises FabDbError."""
    if mode not in ("contract", "build"):
        raise FabDbError("mode must be contract or build")
    own_out = tempfile.mkdtemp(prefix="cta-cad-out-") if mode == "contract" else None
    tmp_dir = Path(tempfile.mkdtemp(prefix="cta-cad-tmp-")).resolve()
    out_root = Path(own_out if own_out else out_dir).resolve()
    payload = {"mode": mode, "nonce": secrets.token_hex(8), "part": str(Path(part).resolve()),
               "values": values, "out": str(out_root)}
    try:
        code, stdout, stderr = _execute(payload, out_root, tmp_dir)
        result = fab_blender._parse_result(stdout, payload["nonce"], mode)
        if code != 0 and (result is None or result["ok"] is not False):
            tail = " | ".join([ln for ln in (stderr or "").splitlines() if ln.strip()][-5:])
            raise FabDbError(f"CAD runner exit {code}: {_clean(tail)}"[:ERROR_MAX])
        if result is None:
            raise FabDbError("CAD runner gave no result line")
        return _check_result(result, mode, out_root)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if own_out:
            shutil.rmtree(own_out, ignore_errors=True)

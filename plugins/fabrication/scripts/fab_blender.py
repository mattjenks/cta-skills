"""Runs Blender headless for the fabrication ops. Standard library only.

Mirrors fab_photos.py: an argument list (never a shell), a constant program (`blender/ops.py`), the
payload passed as one JSON argument after `--`, a timeout, and one result line read from stdout.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

import fab_db
from fab_db import FabDbError, FabError

OPS = ("repair", "size", "base", "recess", "analyze", "preview", "export", "coupon", "image-prep", "segment",
       "region-preview", "paint", "feature-views",
       "paint-features", "cut-preview", "cut", "cut-check", "detail-find", "detail-fix")
OPS_SCRIPT = Path(__file__).parent / "blender" / "ops.py"
MIN_VERSION = (4, 2)
# these need the MANIFOLD boolean
OP_MIN_VERSION = {"detail-find": (4, 5), "detail-fix": (4, 5)}
TIMEOUT_S = 600
MASK_OPS = ("cut", "cut-check", "detail-fix")  # they render into the folder payload["scratch"]
MAC_APP = Path("/Applications/Blender.app/Contents/MacOS/Blender")
ENV_NAME = "CTA_FABRICATION_BLENDER"
NOT_FOUND = "Blender not found; set [fabrication] blender in the CTA config"
VERSION_RE = re.compile(r"^Blender (\d+)\.(\d+)\.(\d+)", re.MULTILINE)
REASON_MAX = 200
ERROR_MAX = 500


def _clean(text: object, limit: int = REASON_MAX) -> str:
    """Printable ASCII only, cut to `limit`: text from Blender can echo names chosen by a file's author."""
    return re.sub(r"[^\x20-\x7e]", " ", str(text))[:limit]


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _configured() -> Path | None:
    raw = fab_db._config_section().get("blender")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise FabError("[fabrication] blender must be a non-empty path")
    path = Path(raw).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise FabError("[fabrication] blender must be absolute and contain no '..'")
    return path


def find_blender() -> Path:
    """The env override, then the config key, then PATH, then the macOS app."""
    candidates: list[Path | None] = []
    env = os.environ.get(ENV_NAME)
    candidates.append(Path(env) if env else None)
    candidates.append(_configured())
    found = shutil.which("blender")
    candidates.append(Path(found) if found else None)
    candidates.append(MAC_APP)
    for path in candidates:
        if path is not None and _executable(path):
            return path
    raise FabDbError(NOT_FOUND)


def blender_version(exe: Path) -> tuple[int, int, int]:
    try:
        proc = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FabDbError(f"could not run Blender: {_clean(exc)}") from None
    match = VERSION_RE.search(proc.stdout or "")
    if proc.returncode != 0 or not match:
        raise FabDbError("could not read the Blender version")
    version = tuple(int(g) for g in match.groups())
    if version[:2] < MIN_VERSION:
        raise FabDbError("Blender %d.%d.%d is too old; %d.%d or later is needed"
                         % (*version, *MIN_VERSION))
    return version  # type: ignore[return-value]


def build_command(exe: Path, payload: dict) -> list[str]:
    return [str(exe), "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
            "--python", str(OPS_SCRIPT), "--", json.dumps(payload)]


def _stderr_tail(stderr: str) -> str:
    lines = [ln for ln in (stderr or "").splitlines() if ln.strip()][-5:]
    return _clean(" | ".join(lines))


def _parse_result(stdout: str, nonce: str, op: str) -> dict | None:
    prefix = f"FAB_RESULT {nonce} "
    found = None
    for line in (stdout or "").splitlines():
        if not line.startswith(prefix):
            continue
        try:
            result = json.loads(line[len(prefix):])
        except ValueError:
            continue
        if isinstance(result, dict) and result.get("op") == op and isinstance(result.get("ok"), bool):
            found = result
    return found


def run(payload: dict, timeout: int | None = None) -> dict:
    """Run one op in headless Blender and return its result. Raises FabDbError on any tool failure."""
    if payload["op"] not in MASK_OPS:
        return _run(payload, timeout)
    # made and removed here, since a Blender killed at the timeout cannot clean up
    scratch = tempfile.mkdtemp(prefix="fab-masks-")  # mode 0700
    try:
        return _run({**payload, "scratch": scratch}, timeout)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _run(payload: dict, timeout: int | None) -> dict:
    timeout = TIMEOUT_S if timeout is None else timeout
    exe = find_blender()
    version = blender_version(exe)
    need = OP_MIN_VERSION.get(payload["op"], MIN_VERSION)
    if version[:2] < need:
        raise FabDbError("Blender %d.%d.%d is too old; %d.%d or later is needed for %s"
                         % (*version, *need, payload["op"]))
    payload = {**payload, "nonce": secrets.token_hex(8)}
    try:
        proc = subprocess.run(build_command(exe, payload), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise FabDbError(f"Blender timed out after {timeout} s") from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise FabDbError(f"could not run Blender: {_clean(exc)}") from None
    result = _parse_result(proc.stdout, payload["nonce"], payload["op"])
    if proc.returncode != 0:
        reason = ""
        if result is not None and result["ok"] is False and result.get("reason"):
            reason = _clean(result["reason"])
        raise FabDbError(f"Blender exit {proc.returncode}: {reason or _stderr_tail(proc.stderr)}"[:ERROR_MAX])
    if result is None:
        raise FabDbError(f"Blender gave no result line: {_stderr_tail(proc.stderr)}"[:ERROR_MAX])
    if "reason" in result:
        result["reason"] = _clean(result["reason"])
    if not isinstance(result.get("metrics"), dict):
        result["metrics"] = {}
    return result

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Command line for the fabrication database: designs, assets, job links and workspace
folders. Standard library only.

Prints one JSON object on stdout (`export` prints CSV). Exit 0 done, 1 database or tool failure,
2 bad input; an error is `{"error": ...}` on stderr.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import fab_blender
import fab_cad
import fab_db
import fab_filaments
import fab_mesh
import fab_meshy
import fab_photos
import fab_printer
import fab_project
import fab_sell
import fab_slice
from fab_db import FabDbError, FabError

PHOTOS_ID_RE = re.compile(
    r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/L0/[0-9]{3}")
CSV_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
STEM_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
WORKSPACE_EXTS = {"md", "txt", "png", "jpg", "csv", "json", "blend", "stl",
                  "glb", "obj", "webp", "jpeg", "3mf"}
BUDGET_CAP = 1000

KIND_FOLDERS = {
    "reference": "reference-images", "idea_photo": "reference-images",
    "concept": "concepts", "render": "concepts",
    "preview": "previews", "slice_screenshot": "previews", "prototype_photo": "previews",
    "final_photo": "previews", "other": "previews",
    "mesh": "generated-meshes",
    "model_3mf": "exports", "stl": "exports",
    "blend": "blender-projects",
    "report": "validation-reports",
}

DESIGN_FIELDS = ("title", "kind", "origin", "status", "brief", "source_url", "license", "kb_ref",
                 "designer", "notes",
                 "purpose", "audience", "age_min", "priority")
INTENT_VALUES = {"purpose": ("decorative", "functional", "load_bearing"),
                 "audience": ("adult", "child"),
                 "priority": ("quality", "balanced", "speed")}
DESIGN_ADD_KEYS = {"id", *DESIGN_FIELDS}
DESIGN_UPDATE_KEYS = set(DESIGN_FIELDS)
LINK_ROLES = ("original", "part", "remix_of", "reference")
LINK_ADD_KEYS = {"url", "label", "role"}
LINK_URL_MAX = 2000
LINK_LABEL_MAX = 200
DESIGN_CLEARABLE = ("brief", "source_url", "license", "kb_ref", "designer", "notes", "purpose", "audience",
                    "age_min", "priority")  # optional fields `design update --clear` sets back to empty
ASSET_ADD_KEYS = {"design", "kind", "path", "view", "job", "prompt", "source", "photos_id",
                  "approved", "copy", "unverified"}

_EXPORT_SQL = {t: "SELECT * FROM " + fab_db._quote(t) + " ORDER BY id" for t in fab_db.TABLES}


# ------------------------------------------------------------------ helpers

def read_stdin_json(args, allowed: set[str]) -> None:
    """Merge one JSON object from stdin into `args` when `--stdin-json` is set.

    Keys are the command's long option names without dashes. An unknown key, or one also given on the
    command line, is bad input.
    """
    if not getattr(args, "stdin_json", False):
        return
    try:
        data = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise FabError("--stdin-json: expected one JSON object")
    for key, value in data.items():
        if key not in allowed:
            raise FabError(f"--stdin-json: unknown key {key!r}")
        if getattr(args, key, None) is not None:
            raise FabError(f"--stdin-json: {key!r} is also given on the command line")
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise FabError(f"--stdin-json: {key!r} must be text, a number or a boolean")
        setattr(args, key, value)


def _need(args, *names) -> None:
    for name in names:
        if getattr(args, name, None) in (None, ""):
            raise FabError(f"--{name.replace('_', '-')} is required")


def _design_row(conn, design_id: str) -> dict:
    row = conn.execute("SELECT * FROM design WHERE design_id=?", (design_id,)).fetchone()
    if row is None:
        raise FabError(f"no design {design_id!r}")
    return dict(row)


def _check_design_id(design_id: str) -> None:
    if not fab_db.DESIGN_ID_RE.fullmatch(design_id):
        raise FabError(f"design id {design_id!r} must look like 2026-12-07-small-dragon")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ assets

def add_asset(conn, design_id: str, kind: str, path: Path, *, view: str = "none",
              job: str | None = None, prompt: str | None = None, source: str = "file",
              photos_id: str | None = None, approved: bool = False, copy: bool = False) -> int:
    """Record a file as an asset of the design and return the asset id.

    Without `copy` the file must already be inside the workspace. With `copy`, a file outside is copied
    (never moved) into `<workspace>/<folder>/<design_id>/` under a generated name.
    """
    _design_row(conn, design_id)
    if kind not in KIND_FOLDERS:
        raise FabError(f"unknown asset kind {kind!r}")
    if photos_id is not None and not PHOTOS_ID_RE.fullmatch(photos_id):
        raise FabError("photos id is not a Photos local identifier")
    root = fab_db.workspace().resolve()
    given = Path(path).expanduser()
    created: Path | None = None
    if copy:
        if given.is_absolute():
            src = given
        elif (root / given).exists():
            src = root / given
        else:
            src = Path.cwd() / given
        resolved = src.resolve()
        if not resolved.is_file():
            raise FabError("file not found")
        if resolved != root and not resolved.is_relative_to(root):
            if kind == "blend":
                raise FabError("a downloaded .blend is never imported; export it as glTF, OBJ or STL instead")
            folder = root / KIND_FOLDERS[kind] / design_id
            fab_db.inside_workspace(folder)  # before mkdir, so a symlinked folder writes nothing outside
            folder.mkdir(parents=True, exist_ok=True)
            fab_db.inside_workspace(folder)  # after mkdir, so a symlinked folder is caught
            ext = resolved.suffix.lower()
            target, out = fab_db.next_free(folder, f"{design_id}-{kind}", ext if EXT_RE.fullmatch(ext) else "")
            created = target
            try:
                with out, open(resolved, "rb") as fh:
                    shutil.copyfileobj(fh, out)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            resolved = target.resolve()
    else:
        resolved = fab_db.inside_workspace(given)
        if not resolved.is_file():
            raise FabError("file not found")
    try:
        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM asset WHERE design_id=? AND kind=? AND view=?",
            (design_id, kind, view)).fetchone()[0]
        values = {"design_id": design_id, "kind": kind, "view": view,
                  "path": resolved.relative_to(root).as_posix(), "sha256": _sha256(resolved),
                  "version": version, "approved": 1 if approved else 0, "source": source}
        for column, value in (("job_label", job), ("prompt", prompt), ("photos_id", photos_id)):
            if value is not None:
                values[column] = value
        return fab_db.write(conn, "asset", "insert", values)
    except BaseException:
        if created is not None:
            created.unlink(missing_ok=True)
        raise


def _strict_bool(args, name: str) -> bool:
    """A --stdin-json boolean must be true, false, 1 or 0; text such as "false" is bad input."""
    flag = getattr(args, name, None)
    if flag is None:
        return False
    if isinstance(flag, bool) or (isinstance(flag, int) and flag in (0, 1)):
        return bool(flag)
    raise FabError(f"--stdin-json: {name!r} must be true, false, 1 or 0")


def _check_job(label, unverified: bool) -> None:
    """Refuse a job label the inventory cannot confirm unless --unverified is given."""
    if label in (None, ""):
        return
    found = fab_db.resolve("job", label)
    if found is not True and not unverified:
        why = "there is no inventory database" if found is None else "the inventory has no such job"
        raise FabError(f"cannot verify job {label!r}: {why}; pass --unverified to store it anyway")


def cmd_asset_add(conn, a) -> dict:
    read_stdin_json(a, ASSET_ADD_KEYS)
    _need(a, "design", "kind", "path")
    approved, copy, unverified = (_strict_bool(a, n) for n in ("approved", "copy", "unverified"))
    _check_job(a.job, unverified)
    asset_id = add_asset(conn, a.design, a.kind, Path(a.path), view=a.view or "none", job=a.job or None,
                         prompt=a.prompt, source=a.source or "file", photos_id=a.photos_id,
                         approved=approved, copy=copy)
    row = conn.execute("SELECT path, version FROM asset WHERE id=?", (asset_id,)).fetchone()
    return {"asset_id": asset_id, "path": row["path"], "version": row["version"]}


def cmd_asset_update(conn, a) -> dict:
    values = {}
    if a.view is not None:
        values["view"] = a.view
    if a.kind is not None:
        values["kind"] = a.kind
    if a.job is not None:
        _check_job(a.job, bool(a.unverified))
        values["job_label"] = a.job or None
    if a.approved:
        values["approved"] = 1
    if not values:
        raise FabError("nothing to update")
    fab_db.write(conn, "asset", "update", values, a.asset_id)
    return {"asset": dict(conn.execute("SELECT * FROM asset WHERE id=?", (a.asset_id,)).fetchone())}


def cmd_asset_list(conn, a) -> dict:
    rows = conn.execute(
        "SELECT * FROM asset WHERE design_id=? AND (? IS NULL OR kind=?) ORDER BY id",
        (a.design, a.kind, a.kind)).fetchall()
    return {"assets": [dict(r) for r in rows]}


PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".webp"}
PRINT_WORDS = {"print", "printed", "finished", "final"}
WIP_WORDS = {"prototype", "wip", "progress"}  # a work-in-progress photo: kept, never sent to the gallery
VIEW_WORDS = (("front", "front"), ("back", "back"), ("left", "left"), ("right", "right"), ("side", "right"),
              ("top", "top"), ("underside", "underside"), ("bottom", "underside"))


def _file_view(words: list[str]) -> str:
    for word, view in VIEW_WORDS:
        if word in words:
            return view
    if "three" in words and "quarter" in words:
        return "three_quarter"
    return "detail" if "detail" in words else "none"


def cmd_asset_candidates(conn, a) -> dict:
    """Print photos under previews/<design id>/ that are not registered yet (read only)."""
    _design_row(conn, a.design)
    root = fab_db.workspace().resolve()
    folder = root / "previews" / a.design
    if not folder.is_dir():
        return {"design_id": a.design, "candidates": [], "rejected": [], "skipped": 0}
    known = {r[0] for r in conn.execute("SELECT path FROM asset WHERE design_id=?", (a.design,))}
    out, rejected, skipped = [], [], 0
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() not in PHOTO_EXTS or not path.is_file():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            continue
        rel = resolved.relative_to(root).as_posix()
        if rel in known:
            continue
        sub = path.relative_to(folder).as_posix().lower()
        words = [w for w in re.split(r"[-_./ ]+", sub) if w]
        if not PRINT_WORDS & set(words):
            skipped += 1
            continue
        view = _file_view([w for w in re.split(r"[-_./ ]+", path.stem.lower()) if w])
        kind = "other" if {"screen", "printer"} & set(words) else "prototype_photo" if WIP_WORDS & set(words) \
            else "final_photo"
        why = _unsafe(rel)
        if why:
            rejected.append({"path": rel, "reason": why})
            continue
        out.append({"path": rel, "kind": kind, "view": view})
    return {"design_id": a.design, "candidates": out, "rejected": rejected, "skipped": skipped}


# ------------------------------------------------------------------ workspace folders

def cmd_workspace(conn, a) -> dict:
    """Print the next free file name for a design's kind folder. Creates no file and no row."""
    _need(a, "design", "kind")
    _check_design_id(a.design)
    if a.kind not in KIND_FOLDERS:
        raise FabError(f"unknown kind {a.kind!r}")
    stem = a.stem if a.stem is not None else a.kind.replace("_", "-")
    if not STEM_RE.fullmatch(stem):
        raise FabError(f"stem {stem!r} must be lowercase words joined by single hyphens")
    ext = a.ext if a.ext is not None else "md"
    if ext not in WORKSPACE_EXTS:
        raise FabError(f"ext {ext!r} must be one of {', '.join(sorted(WORKSPACE_EXTS))}")
    _design_row(conn, a.design)
    folder = _stage_folder(a.kind, a.design)
    n = 1
    while os.path.lexists(folder / f"{a.design}-{stem}-{n}.{ext}"):
        n += 1
    name = f"{a.design}-{stem}-{n}.{ext}"
    root = fab_db.workspace().resolve()
    return {"design_id": a.design, "kind": a.kind, "folder": str(folder),
            "folder_relative": (folder.relative_to(root)).as_posix(), "name": name,
            "path": str(folder / name), "relative_path": (folder / name).relative_to(root).as_posix()}


# ------------------------------------------------------------------ printer (setup, no access code)

_PRINTER_NAME_RE = fab_printer.NAME_RE
_PRINTER_MODEL_RE = re.compile(r"[A-Z0-9]{1,8}")
_PRINTER_ISSUER_RE = re.compile(r"BBL Device CA (N7|N10)(-V\d+)?")
_FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")
_PROFILE_KEY_RE = re.compile(r"N\d{1,3}")


def cmd_printer_discover(conn, a) -> dict:
    pinned = {e["serial"] for e in fab_printer.load_config().values()}
    out = []
    for r in fab_printer.listen_ssdp(a.seconds):
        raw_name = r.get("name")
        model = r.get("model")
        out.append({
            "name": fab_printer.clean_text(raw_name),
            "model": model if isinstance(model, str) and _PRINTER_MODEL_RE.fullmatch(model) else None,
            "firmware": fab_printer.clean_text(r.get("firmware")),
            "mode": fab_printer.clean_text(r.get("mode")),
            "pinned": r.get("serial") in pinned,
            "name_ok": r["name_ok"] if "name_ok" in r else (
                isinstance(raw_name, str) and bool(_PRINTER_NAME_RE.fullmatch(raw_name))),
        })
    return {"printers": out}


def _heard_printer(name: str) -> dict:
    wanted = name.lower()
    found = [r for r in fab_printer.listen_ssdp(fab_printer.LISTEN_SECONDS)
             if isinstance(r.get("name"), str) and r["name"].lower() == wanted]
    if not found:
        raise fab_printer.PrinterError(f"no printer named {name} was heard on the network")
    if len(found) > 1:
        raise fab_printer.PrinterError(
            f"more than one printer broadcasts the name {name}: rename one on its screen")
    hosts = found[0].get("hosts") or [found[0].get("host")]
    found[0]["hosts"] = hosts
    if len(hosts) != 1 or not hosts[0]:
        raise fab_printer.PrinterError(
            f"{name} was heard from more than one address: check the network, then retry")
    return found[0]


def cmd_printer_add(conn, a) -> dict:
    wanted = None
    if a.fingerprint is not None:
        wanted = a.fingerprint.lower()
        if not _FINGERPRINT_RE.fullmatch(wanted):
            raise fab_printer.PrinterError("--fingerprint must be 64 lowercase hex characters")
    heard = _heard_printer(a.name)
    name, model = heard.get("name"), heard.get("model")
    if heard.get("name_ok") is False or not _PRINTER_NAME_RE.fullmatch(name):
        raise fab_printer.PrinterError("the printer name has characters a pin cannot store: rename it")
    if not isinstance(model, str) or model not in ("N7", "N10"):
        raise fab_printer.PrinterError(f"{name} is not a supported model")
    host = heard["hosts"][0]
    sock, info = fab_printer.handshake(host)
    sock.close()
    issuer = info.get("issuer") or ""
    match = _PRINTER_ISSUER_RE.fullmatch(issuer)
    if not match or match.group(1) != model:
        raise fab_printer.PrinterError(f"the certificate of {name} does not match model {model}")
    fingerprint = info["fingerprint"]
    if wanted is None:
        return {"name": name, "model": model, "issuer": issuer, "fingerprint": fingerprint,
                "confirm": f"run again with --fingerprint {fingerprint} to save"}
    if wanted != fingerprint:
        raise fab_printer.PrinterError(
            f"the certificate of {name} is not the one you confirmed: nothing saved")
    fab_printer.save_entry({
        "name": name, "model": model, "serial": heard["serial"], "host": host,
        "fingerprint": fingerprint, "issuer": issuer,
        "pinned_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return {"saved": name}


def cmd_printer_list(conn, a) -> dict:
    return {"printers": [{"name": e["name"], "model": e["model"], "pinned_at": e["pinned_at"]}
                         for e in fab_printer.load_config().values()]}


def cmd_printer_remove(conn, a) -> dict:
    return {"removed": fab_printer.remove_entry(a.name)}


def cmd_printer_profile(conn, a) -> dict:
    key = a.target
    if not _PROFILE_KEY_RE.fullmatch(key):
        entry = fab_printer.find_entry(key)
        if entry is None:
            raise fab_printer.PrinterError("profile takes N7, N10 or a configured printer name")
        key = entry["model"]
    if not _PROFILE_KEY_RE.fullmatch(key):
        raise fab_printer.PrinterError("the configured model has no capability profile")
    return fab_printer.profile(key)


# ------------------------------------------------------------------ generate (Meshy ledger)
# There is no approve or consume command: approval happens only in the plugin's hooks.

def _generate_ref(ref: str, want: str) -> int:
    kind, number = fab_meshy.parse_ref(ref)
    if kind != want:
        raise FabError(f"expected a {'quote q<id>' if want == 'q' else 'budget b<id>'}, got {ref!r}")
    return number


def _read_quote_stdin() -> dict:
    """The one stdin reader that carries a nested object: {"params": {...}} and nothing else."""
    try:
        data = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(data, dict) or set(data) != {"params"}:
        raise FabError('--stdin-json: expected exactly {"params": {...}}')
    if not isinstance(data["params"], dict):
        raise FabError("--stdin-json: 'params' must be an object")
    return data["params"]


def cmd_generate_quote(conn, a) -> dict:
    _need(a, "design", "tool")
    if not getattr(a, "stdin_json", False):
        raise FabError("generate quote needs --stdin-json with {\"params\": {...}}")
    budget_id = _generate_ref(a.budget, "b") if a.budget else None
    params = _read_quote_stdin()
    return fab_meshy.quote(conn, a.design, a.tool, params, budget_id)


def cmd_generate_budget(conn, a) -> dict:
    _need(a, "design", "credits")
    try:
        credits = int(a.credits)
    except ValueError:
        raise FabError("--credits must be a whole number") from None
    if not 1 <= credits <= BUDGET_CAP:
        raise FabError(f"--credits must be between 1 and {BUDGET_CAP}")
    return fab_meshy.request_budget(conn, a.design, credits)


def cmd_generate_close(conn, a) -> dict:
    return fab_meshy.close_budget(conn, _generate_ref(a.ref, "b"))


def cmd_generate_list(conn, a) -> dict:
    _need(a, "design")
    return {"quotes": fab_meshy.list_rows(conn, a.design)}


def cmd_generate_show(conn, a) -> dict:
    return fab_meshy.show(conn, _generate_ref(a.ref, "q"))


def cmd_generate_update(conn, a) -> dict:
    if a.status is None and a.task_id is None and a.asset_id is None:
        raise FabError("nothing to update")
    asset_id = None
    if a.asset_id is not None:
        try:
            asset_id = int(a.asset_id)
        except ValueError:
            raise FabError("--asset-id must be a whole number") from None
    return fab_meshy.update(conn, _generate_ref(a.ref, "q"), status=a.status,
                            task_id=a.task_id, asset_id=asset_id)


def cmd_generate_spend(conn, a) -> dict:
    _need(a, "design")
    return fab_meshy.spend(conn, a.design)


# ------------------------------------------------------------------ blender

BLEND_INPUTS = {
    "repair": {".glb", ".gltf", ".obj", ".stl", ".blend"},
    "size": {".blend"}, "base": {".blend"}, "recess": {".blend"}, "preview": {".blend"},
    "export": {".blend"}, "analyze": {".blend", ".stl"}, "coupon": set(), "segment": {".blend"},
    "region-preview": {".blend"},
    "paint": {".blend"}, "feature-views": {".blend"}, "paint-features": {".blend"},
    "cut-preview": {".blend"}, "cut": {".blend"}, "cut-check": {".blend"},
    "detail-find": {".blend"}, "detail-fix": {".blend"},
    "image-prep": {".png", ".jpg", ".jpeg", ".webp"},
}
BLEND_OUTPUTS = {  # op -> (kind, extension)
    "repair": ("blend", ".blend"), "size": ("blend", ".blend"), "base": ("blend", ".blend"),
    "recess": ("blend", ".blend"), "export": ("stl", ".stl"), "coupon": ("stl", ".stl"),
    "image-prep": ("reference", ".png"), "segment": ("blend", ".blend"), "paint": ("blend", ".blend"),
    "paint-features": ("blend", ".blend"),
}
IMAGE_MAX_INPUTS = 4
IMAGE_MAX_PIXELS = 50_000_000
JPEG_SCAN_MAX = 1024 * 1024
IMAGE_FLIPS = ("none", "vertical", "horizontal")
IMAGE_RATIO_MAX = 100
IMAGE_CONTRAST = (0.5, 3.0)
PREVIEW_VIEWS = ("front", "back", "right", "underside")
REGION_VIEWS = ("front", "back", "left", "right", "top", "underside")
FEATURE_VIEWS = (*REGION_VIEWS, "high-front-left", "high-front-right", "high-back-left",
                 "high-back-right")
CLOSEUPS_MAX = 8
CUT_OPS = ("cut-preview", "cut", "cut-check")
DETAIL_OPS = ("detail-find", "detail-fix")
# a failed run of these deletes every file reserved
STRICT_OPS = ("feature-views", "paint-features", *CUT_OPS, *DETAIL_OPS)
CUT_VIEWS = ("front", "back", "left", "right", "top")  # as CUT_VIEWS in blender/ops.py
CUT_TIMEOUT_S = 1800
CUT_REQUEST_KEYS = ("faces", "pick", "moves", "gap_mm", "pivot", "range", "holes", "margin", "cover")
CUT_CHECK_KEYS = ("gap_mm", "pivot", "range", "accept")
CUT_COORD_MAX = 1000.0  # mm, either way, as COORD_MAX_MM in blender/ops.py
CUT_FACES_MAX = 3
CUT_HOLES_MAX = 8
CUT_LINE_MIN_PX = 10
CUT_PIECES = (2, 8)
CUT_SPOT_MAX_MM = 3500.0  # over the diagonal of the largest model, so no real spot is worse
PLAN_AGAIN = "not a usable cut plan for this file; run cut-preview again"
CHECK_AGAIN = "not a usable check report for these files; run cut-check again"
FRAME = 1500  # pixels, both ways, of a feature view
VIEW_CLOSEUPS_RUN = 12
VIEW_CLOSEUPS_REPORT = 24
VIEW_REPORT_MAX = 8 * 1024 * 1024
VIEW_NUMBER_MAX = 1e7  # mm; a larger camera number is not from feature-views
NESTED_STDIN_MAX = 2_000_000
DETAIL_AGAIN = "not a usable find report for this file; run detail-find again"
DETAIL_CLOSEUPS = 6  # as DETAIL_CLOSEUPS in blender/ops.py
DETAIL_SPOTS_MAX = 60  # as SPOTS_MAX in blender/details.py
DETAIL_FIXES = ("flatten", "fill", "thicken", "solid", "leave", "remove")
DETAIL_KINDS = ("neck", "tip", "slender", "hanging", "wall")
DETAIL_SKIPPED = ("slender", "neck", "fine detail")
DETAIL_NOT_CHECKED = ("load", "other print directions", "detail under 0.2 mm")
DETAIL_SIZE_KEYS = ("tip", "relief", "face_tip", "face_relief", "thick")
DETAIL_ROW = {"at": None, "size_mm": None, "thinnest_mm": (0, 3500), "stands_mm": (0, 3500),
              "count": (1, 1e9), "holds_mm3": (0, 1e10), "id": None, "kind": None}
KEEP_MAX = 20
KEEP_RADIUS = (0.5, 50)
PROJECT_CHANGED = "a file or the request changed since the preview; preview it again"
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
CAMERA_KEYS = {"target", "right", "up", "look", "scale", "size"}
VIEWS_AGAIN = "not a usable views report for this file; run feature-views again"
PAINT_AGAIN = "not a usable paint report for this file; run paint-features again"
NAME_LIST_MAX = 1000  # names in corrected, self_fixed or removed of a paint report
BLEND_OPTS = ("input", "size_mm", "axis", "rotate", "cut_mm", "diameter", "depth", "x", "y", "margin",
              "cover", "min_wall", "steps", "signal", "colors", "angle", "merge_share", "bump_mm",
              "region")
SEGMENT_SIGNALS = ("auto", "body", "color", "shape")
PAINT_KEYS = {"colors", "labels", "proposed", "label_model", "border_passes"}
PAINT_MODELS = ("opus", "sonnet", "fable")
PAINT_TEXT_MAX = 1_000_000  # a mesh with thousands of regions still fits
FEATURE_ANSWER_KEYS = {"colors", "base", "label_model", "features", "corrected", "self_fixed"}
FEATURE_CHANGE_KEYS = {"features", "corrected", "self_fixed"}  # stdin with --previous
EXPORT_FORMATS = ("stl", "3mf")
COLOR_NAME_RE = re.compile(r"[A-Za-z0-9 ._-]{1,32}")
FEATURE_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
FEATURES_MAX = 40
OUTLINES_MAX = 200
OUTLINE_POINTS = (3, 64)
UNSURE_POINTS = (2, 64)
REGION_ID_RE = re.compile(r"[1-9][0-9]{0,6}")
COLORS_MAX = 16
SEGMENT_REPORT_MAX = 8 * 1024 * 1024
AXES = ("x", "y", "z", "longest")
DEFAULT_STEPS = "0.05,0.1,0.15,0.2,0.25"
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
MAX_GLTF_JSON = 64 * 1024 * 1024


def _num(name: str, raw, lo: float, hi: float, *, lo_open: bool = False) -> float:
    flag = "--" + name.replace("_", "-")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise FabError(f"{flag} must be a number") from None
    low_ok = value > lo if lo_open else value >= lo
    if not math.isfinite(value) or not low_ok or value > hi:
        raise FabError(f"{flag} must be in {'(' if lo_open else '['}{lo:g}, {hi:g}]")
    return value


def _num_list(name: str, raw: str, lo: float, hi: float, *, count: tuple[int, int]) -> list[float]:
    parts = str(raw).split(",")
    if not count[0] <= len(parts) <= count[1]:
        want = str(count[0]) if count[0] == count[1] else f"{count[0]} to {count[1]}"
        raise FabError(f"--{name.replace('_', '-')} needs {want} comma-separated numbers")
    return [_num(name, part.strip(), lo, hi) for part in parts]


def _image_prep_params(a) -> dict:
    """ratio, flip and contrast have no defaults: each is required and checked here."""
    for name in ("ratio", "flip", "contrast"):
        if getattr(a, name, None) in (None, ""):
            raise FabError(f"--{name} is required")
    parts = str(a.ratio).split(":")
    if len(parts) != 2:
        raise FabError("--ratio must be two numbers joined by ':', like 'W:H'")
    ratio = [_num("ratio", part.strip(), 0, IMAGE_RATIO_MAX, lo_open=True) for part in parts]
    if a.flip not in IMAGE_FLIPS:
        raise FabError(f"--flip must be one of {', '.join(IMAGE_FLIPS)}")
    contrast = _num("contrast", a.contrast, *IMAGE_CONTRAST)
    return {"ratio": ratio, "flip": a.flip, "contrast": contrast}


def _jpeg_size(handle) -> tuple[int, int]:
    handle.seek(2)
    while handle.tell() <= JPEG_SCAN_MAX:
        byte = handle.read(1)
        if not byte:
            raise FabError("--input is not a readable JPEG")
        if byte != b"\xff":
            continue
        marker = handle.read(1)
        while marker == b"\xff":
            marker = handle.read(1)
        if not marker:
            raise FabError("--input is not a readable JPEG")
        code = marker[0]
        if code in (0x01, 0xD8) or 0xD0 <= code <= 0xD7 or code == 0x00:
            continue
        head = handle.read(2)
        if len(head) < 2:
            raise FabError("--input is not a readable JPEG")
        length = int.from_bytes(head, "big")
        if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
            body = handle.read(5)
            if len(body) < 5:
                raise FabError("--input is not a readable JPEG")
            return int.from_bytes(body[3:5], "big"), int.from_bytes(body[1:3], "big")
        if code == 0xD9 or length < 2:
            raise FabError("--input is not a readable JPEG")
        handle.seek(length - 2, 1)
    raise FabError("--input is not a readable JPEG")


def _tiff_orientation(tiff: bytes) -> int:
    """The Orientation tag (0x0112) of a TIFF block's IFD0; 1 when absent or unreadable."""
    order = {b"II": "little", b"MM": "big"}.get(tiff[:2])
    if order is None or len(tiff) < 8 or int.from_bytes(tiff[2:4], order) != 42:
        return 1
    ifd = int.from_bytes(tiff[4:8], order)
    if ifd + 2 > len(tiff):
        return 1
    for index in range(int.from_bytes(tiff[ifd:ifd + 2], order)):
        entry = tiff[ifd + 2 + 12 * index:ifd + 14 + 12 * index]
        if len(entry) < 12:
            return 1
        if int.from_bytes(entry[0:2], order) == 0x0112:
            if int.from_bytes(entry[2:4], order) != 3:
                return 1
            value = int.from_bytes(entry[8:10], order)
            return value if 1 <= value <= 8 else 1
    return 1


def _image_orientation(path: Path) -> int:
    """EXIF Orientation (1-8) of a JPEG, read from its APP1 segment; 1 for other formats or no tag.
    Phones store pixels as the sensor saw them and set this tag; Blender ignores it."""
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        return 1
    with path.open("rb") as handle:
        if handle.read(2) != b"\xff\xd8":
            return 1
        while handle.tell() <= JPEG_SCAN_MAX:
            head = handle.read(4)
            if len(head) < 4 or head[0] != 0xFF:
                return 1
            code, length = head[1], int.from_bytes(head[2:4], "big")
            if code in (0xD9, 0xDA) or 0xC0 <= code <= 0xCF or length < 2:
                return 1
            body = handle.read(length - 2)
            if code == 0xE1 and body[:6] == b"Exif\x00\x00":
                return _tiff_orientation(body[6:])
    return 1


def _webp_size(head: bytes) -> tuple[int, int]:
    kind, data = head[12:16], head[20:]
    try:
        if kind == b"VP8 " and data[3:6] == b"\x9d\x01\x2a":
            return (int.from_bytes(data[6:8], "little") & 0x3FFF,
                    int.from_bytes(data[8:10], "little") & 0x3FFF)
        if kind == b"VP8L" and data[0] == 0x2F:
            bits = int.from_bytes(data[1:5], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if kind == b"VP8X" and len(data) >= 10:
            return (int.from_bytes(data[4:7], "little") + 1, int.from_bytes(data[7:10], "little") + 1)
    except IndexError:
        pass
    raise FabError("--input is not a readable WebP")


def _image_header(path: Path) -> tuple[str, int, int]:
    """(format, width, height) read from the first bytes; magic must match the suffix. Standard library only."""
    suffix = path.suffix.lower()
    with path.open("rb") as handle:
        head = handle.read(32)
        if suffix == ".png":
            if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR" or len(head) < 24:
                raise FabError("--input is not a PNG file")
            kind, width, height = "png", int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        elif suffix in (".jpg", ".jpeg"):
            if head[:3] != b"\xff\xd8\xff":
                raise FabError("--input is not a JPEG file")
            kind = "jpeg"
            width, height = _jpeg_size(handle)
        elif suffix == ".webp":
            if head[:4] != b"RIFF" or head[8:12] != b"WEBP":
                raise FabError("--input is not a WebP file")
            kind = "webp"
            width, height = _webp_size(head)
        else:
            raise FabError("--input is not an image file")
    if width < 1 or height < 1:
        raise FabError("--input has no image size")
    if width * height > IMAGE_MAX_PIXELS:
        raise FabError(f"--input is larger than {IMAGE_MAX_PIXELS} pixels")
    return kind, width, height


def _whole(name: str, raw, lo: int, hi: int) -> int:
    value = _num(name, raw, lo, hi)
    if value != int(value):
        raise FabError(f"--{name.replace('_', '-')} must be a whole number")
    return int(value)


def _segment_params(a) -> dict:
    signal = a.signal if a.signal is not None else "auto"
    if signal not in SEGMENT_SIGNALS:
        raise FabError(f"--signal must be one of {', '.join(SEGMENT_SIGNALS)}")
    colors = None if a.colors is None else _whole("colors", a.colors, 1, 16)
    if signal == "color" and colors is None:
        raise FabError("--colors is required when --signal is color")
    angle = 7.0 if a.angle is None else _num("angle", a.angle, 1, 45)
    share = 0.002 if a.merge_share is None else _num("merge_share", a.merge_share, 0, 0.05)
    bump = 0.6 if a.bump_mm is None else _num("bump_mm", a.bump_mm, 0.1, 10)
    region = None if a.region is None else _whole("region", a.region, 1, 10_000_000)
    return {"signal": signal, "colors": colors, "angle": angle, "merge_share": share,
            "bump_mm": bump, "region": region}


def _check_color_names(names: list) -> None:
    if not 1 <= len(names) <= COLORS_MAX:
        raise FabError(f"give 1 to {COLORS_MAX} colors")
    seen: set[str] = set()
    for name in names:
        if not isinstance(name, str) or not COLOR_NAME_RE.fullmatch(name) or name != name.strip():
            raise FabError("a color name is 1 to 32 letters, digits, spaces, '.', '_' or '-', "
                           "with no space at either end")
        if name.casefold() in seen:
            raise FabError(f"color {name!r} is listed twice")
        seen.add(name.casefold())


def _paint_labels(colors: str, labels: str, region_ids: set[int]) -> tuple[list[str], dict[int, int]]:
    """Check the paint answer; return the colors in slot order and each region id's 1-based slot.

    `colors` is comma-separated names (slot n is the nth); `labels` is `id=color` pairs joined by
    commas. Every region id must be labelled once and no other id may appear.
    """
    if not isinstance(colors, str) or not isinstance(labels, str):
        raise FabError("colors and labels must be text")
    names = colors.split(",")
    _check_color_names(names)
    slot_of_color = {name: n for n, name in enumerate(names, 1)}
    slots: dict[int, int] = {}
    for pair in labels.split(","):
        left, sep, color = pair.partition("=")
        if not sep or "=" in color or not REGION_ID_RE.fullmatch(left):
            raise FabError("labels must look like 1=red,2=white with whole region ids")
        rid = int(left)
        if rid in slots:
            raise FabError(f"region {rid} is labelled twice")
        if color not in slot_of_color:
            raise FabError(f"region {rid}: the color is not in the list")
        slots[rid] = slot_of_color[color]
    unknown = sorted(set(slots) - region_ids)
    if unknown:
        raise FabError(f"labels name unknown regions: {', '.join(map(str, unknown[:5]))}")
    missing = sorted(region_ids - set(slots))
    if missing:
        raise FabError(f"labels miss regions: {', '.join(map(str, missing[:5]))}")
    return names, slots


def _keys(value, where: str, required: set[str], optional: frozenset = frozenset()) -> None:
    if not isinstance(value, dict) or not required <= set(value) <= required | optional:
        also = f", and may have {', '.join(sorted(optional))}" if optional else ""
        raise FabError(f"{where}: an object with the keys {', '.join(sorted(required))}{also}")


def _check_points(points, where: str, count: tuple[int, int]) -> None:
    if not isinstance(points, list) or not count[0] <= len(points) <= count[1]:
        raise FabError(f"{where}: {count[0]} to {count[1]} points")
    for point in points:
        if (not isinstance(point, list) or len(point) != 2
                or not all(_within(v, 0, FRAME) for v in point)):
            raise FabError(f"{where}: a point is [x, y] inside the {FRAME} pixel frame")


def _check_outline(outline, where: str, views: dict) -> None:
    _keys(outline, where, {"view", "points"}, frozenset({"unsure"}))
    if not isinstance(outline["view"], str) or outline["view"] not in views["views"]:
        raise FabError(f"{where}.view: not a view in the views report")
    points = outline["points"]
    _check_points(points, f"{where}.points", OUTLINE_POINTS)
    twice_area = sum(x0 * y1 - x1 * y0
                     for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]))
    if abs(twice_area) <= 1e-6:
        raise FabError(f"{where}.points: the outline has no area")
    if "unsure" in outline:
        _check_points(outline["unsure"], f"{where}.unsure", UNSURE_POINTS)


def _check_features(answer: dict, views: dict) -> dict:
    """The labeller's answer, checked against the views report it outlined; FabError names the
    field at fault. The answer is data from a model: every type is checked before it is used."""
    _keys(answer, "answer", {"colors", "base", "label_model", "features"},
          frozenset({"corrected", "self_fixed"}))
    colors, base, features = answer["colors"], answer["base"], answer["features"]
    if not isinstance(colors, list):
        raise FabError("colors: a list of color names")
    try:
        _check_color_names(colors)
    except FabError as error:
        raise FabError(f"colors: {error}") from None
    if answer["label_model"] not in PAINT_MODELS:
        raise FabError(f"label_model must be one of {', '.join(PAINT_MODELS)}")
    if not isinstance(features, list) or not 1 <= len(features) <= FEATURES_MAX:
        raise FabError(f"features: a list of 1 to {FEATURES_MAX}")
    on: dict[str, str | None] = {}
    for n, feature in enumerate(features):
        where = f"features[{n}]"
        _keys(feature, where, {"name", "color", "on", "outlines"})
        name = feature["name"]
        if not isinstance(name, str) or not FEATURE_NAME_RE.fullmatch(name) or name in on:
            raise FabError(f"{where}.name: a new name matching {FEATURE_NAME_RE.pattern}")
        if feature["color"] not in colors:
            raise FabError(f"{where}.color: not in colors")
        if not isinstance(feature["outlines"], list):
            raise FabError(f"{where}.outlines: a list")
        on[name] = feature["on"]
    if not isinstance(base, str) or base not in on:
        raise FabError("base: the name of one feature")
    if sum(len(feature["outlines"]) for feature in features) > OUTLINES_MAX:
        raise FabError(f"outlines: at most {OUTLINES_MAX} in all")
    for n, feature in enumerate(features):
        where = f"features[{n}]"
        below, outlines = feature["on"], feature["outlines"]
        if feature["name"] == base:
            if below is not None or outlines:
                raise FabError(f"{where}: the base has a null on and no outlines")
            continue
        if below is not None and (not isinstance(below, str) or below not in on):
            raise FabError(f"{where}.on: the name of a feature, or null")
        if not outlines:
            raise FabError(f"{where}.outlines: at least one")
        for m, outline in enumerate(outlines):
            _check_outline(outline, f"{where}.outlines[{m}]", views)
    for name, below in on.items():
        seen = {name}
        while below is not None:
            if below in seen:
                raise FabError(f"on: a loop through {below}")
            seen.add(below)
            below = on[below]
    for key in ("corrected", "self_fixed"):
        listed = answer.get(key, [])
        if not isinstance(listed, list) or not all(isinstance(v, str) and v in on for v in listed):
            raise FabError(f"{key}: a list of feature names")
    return answer


def _segment_report_regions(a, source: Path, root: Path) -> set[int]:
    """The region ids of the segment report whose input is `source`; exit 2 when there is none.

    Only `validation-reports/<design>/<design>-segment*.json` is opened, never a path read from a
    report, and only a plain file of a bounded size with "kind": "segment".
    """
    wanted = source.relative_to(root).as_posix()
    folder = _stage_folder("report", a.design)
    for path in sorted(folder.glob(f"{a.design}-segment*.json")):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > SEGMENT_REPORT_MAX:
                continue
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("kind") != "segment" or data.get("input") != wanted:
            continue
        listing = data.get("regions")
        ids = {r.get("id") for r in listing if isinstance(r, dict)} if isinstance(listing, list) else set()
        if ids and all(isinstance(i, int) and not isinstance(i, bool) and i >= 1 for i in ids):
            return ids
    raise FabError("no segment report for this file; run segment again")


def _read_nested_stdin(keys: set[str]) -> dict:
    """One JSON object from stdin, nested values allowed, with no key outside `keys`."""
    try:
        text = sys.stdin.read(NESTED_STDIN_MAX + 1)  # bytes that are not text raise ValueError
        if len(text) > NESTED_STDIN_MAX:
            raise FabError(f"--stdin-json: more than {NESTED_STDIN_MAX} characters")
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise FabError("--stdin-json: not valid JSON") from None
    if not isinstance(data, dict):
        raise FabError("--stdin-json: expected one JSON object")
    if set(data) - keys:
        raise FabError(f"--stdin-json: the only keys are {', '.join(sorted(keys))}")
    return data


def _within(value, lo: float, hi: float) -> bool:
    """A JSON number (not a boolean) from lo to hi. The range is checked first: a huge whole number
    would overflow math.isfinite."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi
            and math.isfinite(value))


def _camera_ok(name: str, camera) -> bool:
    wide = name in FEATURE_VIEWS
    if not wide:
        number = name.removeprefix("closeup-")
        if name != f"closeup-{number}" or number not in map(str, range(1, VIEW_CLOSEUPS_REPORT + 1)):
            return False
    if not isinstance(camera, dict) or set(camera) != (CAMERA_KEYS if wide else CAMERA_KEYS | {"of"}):
        return False
    if not wide and camera["of"] not in FEATURE_VIEWS:
        return False
    for key in ("target", "right", "up", "look"):
        vector = camera[key]
        if not isinstance(vector, list) or len(vector) != 3:
            return False
        if not all(_within(v, -VIEW_NUMBER_MAX, VIEW_NUMBER_MAX) for v in vector):
            return False
    return (_within(camera["scale"], 0, VIEW_NUMBER_MAX) and camera["scale"] > 0
            and _within(camera["size"], FRAME, FRAME))


def _design_report(a, raw: str, root: Path, refusal: str):
    """The JSON of the report at `raw`; FabError(`refusal`) when it cannot be read."""
    return _hashed_report(a, raw, root, refusal)[0]


def _hashed_report(a, raw: str, root: Path, refusal: str) -> tuple:
    """(the JSON of the report at `raw`, the SHA-256 of the bytes it was read from).

    Only a plain file of a bounded size directly under validation-reports/<design>/ is opened, and no
    part of its path may be a symlink.
    """
    folder = root / KIND_FOLDERS["report"] / a.design
    path = root / raw
    try:
        if "\x00" in raw or path.parent != folder or path.resolve() != path or not path.is_file():
            raise FabError(refusal)
        if path.stat().st_size > VIEW_REPORT_MAX:
            raise FabError(refusal)
        content = path.read_bytes()
        return json.loads(content), hashlib.sha256(content).hexdigest()
    except (OSError, ValueError, RecursionError, RuntimeError):
        raise FabError(refusal) from None


def _views_report(a, raw: str, source: Path, root: Path) -> dict:
    """The views report at `raw`, checked; exit 2 unless feature-views wrote it for `source`."""
    data = _design_report(a, raw, root, VIEWS_AGAIN)
    if (not isinstance(data, dict) or data.get("kind") != "feature-views"
            or data.get("input") != source.relative_to(root).as_posix()
            or not DIGEST_RE.fullmatch(str(data.get("mesh")))):
        raise FabError(VIEWS_AGAIN)
    views = data.get("views")
    if (not isinstance(views, dict) or not set(FEATURE_VIEWS) <= set(views)
            or not all(_camera_ok(name, camera) for name, camera in views.items())):
        raise FabError(VIEWS_AGAIN)
    return data


def _paint_report(a, raw: str, source: Path, root: Path, field: str) -> tuple[dict, dict]:
    """The paint-features report at `raw` whose `field` is `source`, and the views report it painted
    from. The mesh digest of that report is left alone: painting can add faces."""
    data = _design_report(a, raw, root, PAINT_AGAIN)
    if (not isinstance(data, dict) or data.get("kind") != "paint-features"
            or data.get(field) != source.relative_to(root).as_posix()
            or not isinstance(data.get("input"), str) or not isinstance(data.get("views"), str)):
        raise FabError(PAINT_AGAIN)
    painted_from = root / data["input"]
    if not painted_from.is_relative_to(root):
        raise FabError(PAINT_AGAIN)
    try:
        return data, _views_report(a, data["views"], painted_from, root)
    except FabError:
        raise FabError(PAINT_AGAIN) from None


def _painted_input(a, source: Path, root: Path) -> dict | None:
    """The params of a --painted render; None for any other feature-views run."""
    if not a.painted:
        if a.paint_report is not None or a.mark_unsure:
            raise FabError("--paint-report and --mark-unsure need --painted")
        return None
    if a.paint_report is None:
        raise FabError("--painted needs --paint-report")
    if a.views is not None or a.stdin_json:
        raise FabError("--painted takes no --views and no --stdin-json")
    _, views = _paint_report(a, a.paint_report, source, root, "output")
    return {"painted": True, "mark_unsure": bool(a.mark_unsure), "views": views["views"]}


def _views_input(a, source: Path, root: Path) -> dict | None:
    """The report and the close-ups of a close-up run, by new name; None for the wide views."""
    if (a.views is None) != (not a.stdin_json):
        raise FabError("--views and --stdin-json go together")
    if a.views is None:
        return None
    report = _views_report(a, a.views, source, root)
    wanted = _read_nested_stdin({"closeups"}).get("closeups")
    if not isinstance(wanted, list) or not 1 <= len(wanted) <= VIEW_CLOSEUPS_RUN:
        raise FabError(f"give 1 to {VIEW_CLOSEUPS_RUN} close-ups")
    for item in wanted:
        if not isinstance(item, dict) or set(item) != {"view", "box"}:
            raise FabError("a close-up is a view and a box")
        if not isinstance(item["view"], str) or item["view"] not in FEATURE_VIEWS:
            raise FabError(f"a close-up's view is one of {', '.join(FEATURE_VIEWS)}")
        box = item["box"]
        if (not isinstance(box, list) or len(box) != 4 or not all(_within(v, 0, FRAME) for v in box)
                or box[2] <= box[0] or box[3] <= box[1]):
            raise FabError(f"a box is [x0, y0, x1, y1] inside the {FRAME} pixel frame, "
                           "with x1 above x0 and y1 above y0")
    last = max((int(name.removeprefix("closeup-")) for name in report["views"]
                if name not in FEATURE_VIEWS), default=0)
    if last + len(wanted) > VIEW_CLOSEUPS_REPORT:
        raise FabError(f"a views report holds {VIEW_CLOSEUPS_REPORT} close-ups; "
                       "run feature-views again")
    return {"report": report,
            "closeups": {f"closeup-{last + n}": item for n, item in enumerate(wanted, 1)}}


def _paint_input(a, source: Path, root: Path) -> dict:
    """Read and check the paint answer from stdin; return the params for Blender and the report."""
    if not getattr(a, "stdin_json", None):
        raise FabError("blender paint needs --stdin-json")
    read_stdin_json(a, PAINT_KEYS)
    for key in ("colors", "labels", "proposed", "label_model"):
        value = getattr(a, key, None)
        if not isinstance(value, str) or not value or len(value) > PAINT_TEXT_MAX:
            raise FabError(f"--stdin-json: {key!r} must be text of 1 to {PAINT_TEXT_MAX} characters")
    if a.label_model not in PAINT_MODELS:
        raise FabError(f"label_model must be one of {', '.join(PAINT_MODELS)}")
    passes = 2 if a.border_passes is None else _whole("border_passes", a.border_passes, 0, 3)
    ids = _segment_report_regions(a, source, root)
    colors, slots = _paint_labels(a.colors, a.labels, ids)
    _, proposed = _paint_labels(a.colors, a.proposed, ids)
    return {"params": {"colors": colors, "slots": {str(r): s for r, s in slots.items()},
                       "border_passes": passes},
            "colors": colors, "labels": {str(r): colors[s - 1] for r, s in sorted(slots.items())},
            "proposed": {str(r): colors[s - 1] for r, s in sorted(proposed.items())},
            "corrected": sum(1 for r in slots if slots[r] != proposed[r]),
            "label_model": a.label_model}


def _stored_names(value) -> list[str]:
    """A list of feature names read back from a paint report."""
    if (not isinstance(value, list) or len(value) > NAME_LIST_MAX
            or not all(isinstance(v, str) and FEATURE_NAME_RE.fullmatch(v) for v in value)):
        raise FabError(PAINT_AGAIN)
    return value


def _previous_painting(a, source: Path, root: Path) -> tuple[dict, dict, dict]:
    """The --previous report's answer without its two lists, its three name lists, and the cameras
    it painted from. Everything read is checked as if a model had just sent it."""
    data, views = _paint_report(a, a.previous, source, root, "input")
    answer = data.get("answer")
    if not isinstance(answer, dict):
        raise FabError(PAINT_AGAIN)
    names = {key: _stored_names(answer.get(key, [])) for key in ("corrected", "self_fixed")}
    names["removed"] = _stored_names(data.get("removed", []))
    answer = {key: value for key, value in answer.items() if key not in names}
    try:
        _check_features(answer, views)
    except FabError:
        raise FabError(PAINT_AGAIN) from None
    return answer, names, views["views"]


def _views_of(outlines) -> set[str] | None:
    """The views of a change's outlines; None when it is not a list of outlines naming a view."""
    if not isinstance(outlines, list):
        return None
    views = [o.get("view") if isinstance(o, dict) else None for o in outlines]
    return set(views) if all(isinstance(view, str) for view in views) else None


def _redrawn(earlier: dict, change: dict) -> dict:
    """`change`, keeping the outlines of `earlier` in every view it does not draw again. A change the
    answer check will refuse is returned as sent."""
    views = _views_of(change.get("outlines"))
    if views is None:
        return change
    kept = [outline for outline in earlier["outlines"] if outline["view"] not in views]
    return {**change, "outlines": [*change["outlines"], *kept]}


def _merge_features(features: list, changes) -> tuple[list, list[str], set[str]]:
    """The earlier features with the changes made by name; the names removed; every old or new name."""
    if not isinstance(changes, list):
        raise FabError("features: a list of the changed or new features")
    merged = {feature["name"]: feature for feature in features}
    old = set(merged)
    sent: set[str] = set()
    removed: list[str] = []
    for n, change in enumerate(changes):
        name = change.get("name") if isinstance(change, dict) else None
        if not isinstance(name, str) or name in sent:
            raise FabError(f"features[{n}].name: a name, sent once")
        sent.add(name)
        if "remove" not in change:
            merged[name] = _redrawn(merged[name], change) if name in old else change
        elif set(change) != {"name", "remove"} or change["remove"] is not True:
            raise FabError(f'features[{n}]: to remove a feature, send its name and "remove": true')
        elif name not in old:
            raise FabError(f"features[{n}]: cannot remove a feature the earlier painting lacks")
        else:
            del merged[name]
            removed.append(name)
    return list(merged.values()), removed, old | sent


def _joined(key: str, earlier: list[str], new, known: set[str]) -> list[str]:
    """`earlier` then `new`, without repeats; `new` may name only `known` features."""
    if not isinstance(new, list) or not all(isinstance(v, str) and v in known for v in new):
        raise FabError(f"{key}: a list of feature names")
    joined = list(dict.fromkeys([*earlier, *new]))
    if len(joined) > NAME_LIST_MAX:  # a longer list could not be read back
        raise FabError(f"{key}: at most {NAME_LIST_MAX} names; paint again without --previous")
    return joined


def _features_input(a, source: Path, root: Path) -> dict:
    """The checked views report and the checked labeller's answer of a paint-features run. With
    --previous, stdin holds only the changes to that painting's answer."""
    if a.views is None or not a.stdin_json:
        raise FabError("blender paint-features needs --views and --stdin-json")
    report = _views_report(a, a.views, source, root)
    if a.previous is None:
        return {"report": report, "removed": [],
                "answer": _check_features(_read_nested_stdin(FEATURE_ANSWER_KEYS), report)}
    answer, names, cameras = _previous_painting(a, source, root)
    if any(report["views"].get(name) != camera for name, camera in cameras.items()):
        raise FabError("--views must hold every camera of the earlier painting, unchanged")
    sent = _read_nested_stdin(FEATURE_CHANGE_KEYS)
    features, removed, known = _merge_features(answer["features"], sent.get("features"))
    answer = _check_features({**answer, "features": features}, report)
    for key in ("corrected", "self_fixed"):  # after the check: a removed name stays counted
        answer[key] = _joined(key, names[key], sent.get(key, []), known)
    return {"report": report, "answer": answer,
            "removed": _joined("removed", names["removed"], removed, known)}


def _private_json(data: dict) -> Path:
    """`data` in a new temporary file that only the owner can read; the caller removes it."""
    handle, name = tempfile.mkstemp(prefix="fab-features-", suffix=".json")  # mode 0600
    with os.fdopen(handle, "w") as out:
        json.dump(data, out)
    return Path(name)


# A cut request and a stored cut plan. Every message names the field and never echoes a value.

def _cut_keys(value, field: str, required: tuple, optional: tuple = ()) -> None:
    if not isinstance(value, dict) or not set(required) <= set(value) <= {*required, *optional}:
        also = f", and may hold {', '.join(optional)}" if optional else ""
        raise FabError(f"{field}: an object that holds {', '.join(required)}{also}; no other key")


def _cut_numbers(value, field: str, count: int, lo: float, hi: float) -> list:
    if (not isinstance(value, list) or len(value) != count
            or not all(_within(v, lo, hi) for v in value)):
        raise FabError(f"{field}: {count} numbers from {lo:g} to {hi:g}")
    return value


def _cut_number(value, field: str, lo: float, hi: float):
    if not _within(value, lo, hi):
        raise FabError(f"{field}: a number from {lo:g} to {hi:g}")
    return value


def _cut_point(value, field: str) -> list:
    return _cut_numbers(value, field, 3, -CUT_COORD_MAX, CUT_COORD_MAX)


def _cut_direction(value, field: str) -> list:
    if math.hypot(*_cut_point(value, field)) < 1e-6:
        raise FabError(f"{field}: must not be zero")
    return value


def _cut_view(value, field: str, views: dict | None) -> str:
    if views is None:
        raise FabError(f"{field}: a view needs --views, and a stored plan holds none")
    if not isinstance(value, str) or value not in views:
        raise FabError(f"{field}: the views report has no such view")
    return value


def _cut_face(value, field: str, views: dict | None) -> dict:
    if isinstance(value, dict) and "line" in value:
        _cut_keys(value, field, ("view", "line"))
        _cut_view(value["view"], f"{field}.view", views)
        line = value["line"]
        if not isinstance(line, list) or len(line) != 2:
            raise FabError(f"{field}.line: two points")
        a, b = (_cut_numbers(point, f"{field}.line", 2, 0, FRAME) for point in line)
        if math.dist(a, b) < CUT_LINE_MIN_PX:
            raise FabError(f"{field}.line: the points must be {CUT_LINE_MIN_PX} pixels apart or more")
        return {"view": value["view"], "line": [a, b]}
    _cut_keys(value, field, ("point", "normal"))
    return {"point": _cut_point(value["point"], f"{field}.point"),
            "normal": _cut_direction(value["normal"], f"{field}.normal")}


def _cut_pick(value, views: dict | None) -> dict:
    if isinstance(value, dict) and ("at" in value or "view" in value):
        _cut_keys(value, "pick", ("view", "at"))
        return {"view": _cut_view(value["view"], "pick.view", views),
                "at": _cut_numbers(value["at"], "pick.at", 2, 0, FRAME)}
    _cut_keys(value, "pick", ("point",))
    return {"point": _cut_point(value["point"], "pick.point")}


def _cut_gap(value, moves: bool):
    if value is None:
        return 0.4 if moves else 0.0
    return _cut_number(value, "gap_mm", *((0.1, 2.0) if moves else (0.0, 0.5)))


def _cut_pivot(value) -> dict | None:
    if value is None:
        return None
    _cut_keys(value, "pivot", ("point", "axis"))
    return {"point": _cut_point(value["point"], "pivot.point"),
            "axis": _cut_direction(value["axis"], "pivot.axis")}


def _cut_range(value, moves: bool) -> list | None:
    if value is None:
        return None
    lo, hi = _cut_numbers(value, "range", 2, -360, 360)
    if not lo <= 0 <= hi:
        raise FabError("range: must hold 0, the lower angle first")
    if moves and lo == hi:  # the swing test would check the rest position alone
        raise FabError("range: a moving joint needs two different ends")
    return [lo, hi]


def _cut_hole(value, field: str, faces: int) -> dict:
    _cut_keys(value, field, ("face", "diameter", "depth"), ("at",))
    face, at = value["face"], value.get("at")
    if type(face) is not int or not 1 <= face <= faces:
        raise FabError(f"{field}.face: the cut's faces are 1 to {faces}")
    depth = _cut_numbers(value["depth"], f"{field}.depth", 2, 0, 100)
    if not any(depth):
        raise FabError(f"{field}.depth: one of the two depths must be over 0")
    return {"face": face, "at": None if at is None else _cut_point(at, f"{field}.at"),
            "diameter": _cut_numbers(value["diameter"], f"{field}.diameter", 2, 1, 50),
            "depth": depth}


def _cut_plan(data: dict, views: dict | None) -> dict:
    """`data` checked, with the defaults filled in. It is a request on stdin, which may name a
    view of `views`, or a stored plan (`views` None)."""
    _cut_keys(data, "the plan", (), CUT_REQUEST_KEYS)
    faces = data.get("faces")
    if not isinstance(faces, list) or not 1 <= len(faces) <= CUT_FACES_MAX:
        raise FabError(f"faces: 1 to {CUT_FACES_MAX} faces")
    moves = data.get("moves")
    if not isinstance(moves, bool):
        raise FabError("moves: true or false is required")
    holes = [] if data.get("holes") is None else data["holes"]
    if not isinstance(holes, list) or len(holes) > CUT_HOLES_MAX:
        raise FabError(f"holes: a list of at most {CUT_HOLES_MAX}")
    margin, cover = data.get("margin"), data.get("cover")
    plan = {"faces": [_cut_face(f, f"faces[{n}]", views) for n, f in enumerate(faces)],
            "pick": _cut_pick(data.get("pick"), views), "moves": moves,
            "gap_mm": _cut_gap(data.get("gap_mm"), moves),
            "pivot": _cut_pivot(data.get("pivot")), "range": _cut_range(data.get("range"), moves),
            "holes": [_cut_hole(h, f"holes[{n}]", len(faces)) for n, h in enumerate(holes)],
            "margin": 1.2 if margin is None else _cut_number(margin, "margin", 0.4, 10),
            "cover": 1.0 if cover is None else _cut_number(cover, "cover", 0.4, 10)}
    if moves and plan["range"] is None:
        raise FabError("range: a moving joint needs a range")
    if moves and plan["pivot"] is None and not plan["holes"]:
        raise FabError("pivot: a moving joint with no hole needs a pivot")
    return plan


def _resolved_plan(data) -> dict:
    """A plan as Blender resolved it. Its pivot is filled in: without one a moving joint would pass
    with no swing test."""
    plan = _cut_plan(data, None)
    if plan["moves"] and plan["pivot"] is None:
        raise FabError("pivot: a moving joint needs a pivot")
    return plan


def _stored_plan(a, source_rel: str, source_sha: str, root: Path) -> tuple[dict, str]:
    """(the plan of the cut-preview report at --plan, that file's SHA-256)."""
    data, digest = _hashed_report(a, a.plan, root, PLAN_AGAIN)
    if (not isinstance(data, dict) or data.get("kind") != "cut-preview"
            or data.get("input") != source_rel):
        raise FabError(PLAN_AGAIN)
    if data.get("input_sha256") != source_sha:
        raise FabError(f"{PLAN_AGAIN} (the model changed after it)")
    try:
        return _resolved_plan(data.get("plan")), digest
    except FabError as exc:
        raise FabError(f"{PLAN_AGAIN} ({exc})") from None


def _earlier_report(a, source_rel: str, source_sha: str, hashes: list[str], root: Path) -> dict:
    """The report at --previous, which a cut or a check wrote for this model and these pieces."""
    data = _design_report(a, a.previous, root, CHECK_AGAIN)
    try:
        if (data["kind"] not in ("cut", "cut-check") or data["input"] != source_rel
                or data["input_sha256"] != source_sha
                or [piece["sha256"] for piece in data["pieces"]] != hashes):
            raise FabError(CHECK_AGAIN)
    except (KeyError, TypeError):
        raise FabError(CHECK_AGAIN) from None
    return data


def _earlier_joint(data: dict) -> dict:
    """The gap and swing of the check that wrote `data`, for a run with no plan."""
    if data["kind"] == "cut" or data.get("plan_sha256") is not None:
        raise FabError("--previous: that report was made with a plan; give the same --plan")
    try:
        joint = data.get("joint")
        _cut_keys(joint, "joint", ("gap_mm", "moves", "pivot", "range"))
        moves = joint["moves"]
        swing = {"pivot": _cut_pivot(joint["pivot"]), "range": _cut_range(joint["range"], bool(moves))}
        if (not isinstance(moves, bool) or joint["gap_mm"] is None
                or any((value is not None) != moves for value in swing.values())):
            raise FabError("joint: its values do not agree")
        return {"gap_mm": _cut_gap(joint["gap_mm"], moves), **swing}
    except FabError as exc:
        raise FabError(f"{CHECK_AGAIN} ({exc})") from None


def _accepted_spots(data: dict, numbers) -> list[dict]:
    """The spots that `numbers` name in the report `data`."""
    if (not isinstance(numbers, list) or not numbers
            or not all(type(n) is int for n in numbers) or len(set(numbers)) != len(numbers)):
        raise FabError("accept: a list of spot numbers, each given once")
    try:
        spots = {spot["id"]: spot for spot in data["check"]["surface"]["spots"]}
        missing = [n for n in numbers if n not in spots]
        if missing:
            raise FabError(f"accept: the earlier report has no spot {missing[0]}")
        out = []
        for spot in (spots[n] for n in numbers):
            if spot["kind"] not in ("added", "missing"):
                raise FabError(CHECK_AGAIN)
            out.append({"kind": spot["kind"], "at": _cut_point(spot["at"], CHECK_AGAIN),
                        "worst_mm": _cut_number(spot["worst_mm"], CHECK_AGAIN, 0, CUT_SPOT_MAX_MM)})
        return out
    except (KeyError, TypeError):
        raise FabError(CHECK_AGAIN) from None


def _cut_pieces(a, root: Path) -> list[Path]:
    """The --piece files, each checked as --input is."""
    given, (lo, hi) = a.piece or [], CUT_PIECES
    if not lo <= len(given) <= hi:
        raise FabError(f"blender cut-check takes {lo} to {hi} --piece values")
    pieces: list[Path] = []
    for raw in given:
        path = _blender_file(a, "cut-check", root, raw, "--piece", {".blend", ".stl"})
        if any(os.path.samefile(path, other) for other in pieces):
            raise FabError("--piece: the same file is given twice")
        pieces.append(path)
    return pieces


def _cut_input(a, source: Path, root: Path) -> dict:
    """Everything a cut op reads, checked: the params for Blender and the report's first fields."""
    source_rel, source_sha = source.relative_to(root).as_posix(), _sha256(source)
    report = {"kind": a.sub, "input": source_rel, "input_sha256": source_sha}
    if a.sub == "cut-preview":
        if not a.stdin_json:
            raise FabError("blender cut-preview needs --stdin-json")
        views = None if a.views is None else _views_report(a, a.views, source, root)
        cameras = views and views["views"]
        request = _cut_plan(_read_nested_stdin(set(CUT_REQUEST_KEYS)), cameras)
        return {"report": report,
                "params": {**request, "views": cameras, "mesh": views and views["mesh"]}}
    if a.sub == "cut":
        _need(a, "plan")
        plan, digest = _stored_plan(a, source_rel, source_sha, root)
        return {"report": {**report, "plan": plan, "plan_sha256": digest},
                "params": {"plan": plan, "plan_sha256": digest}}

    pieces = _cut_pieces(a, root)
    hashes = [_sha256(path) for path in pieces]
    plan = digest = None
    if a.plan is not None:
        plan, digest = _stored_plan(a, source_rel, source_sha, root)
    data = {}
    if a.stdin_json:
        fixed = "--plan" if plan is not None else "--previous" if a.previous is not None else None
        try:
            data = _read_nested_stdin(set(("accept",) if fixed else CUT_CHECK_KEYS))
        except FabError as exc:
            raise FabError(f"{exc} with {fixed}" if fixed else str(exc)) from None
    earlier = None
    if "accept" in data:
        if a.previous is None:
            raise FabError("accept needs --previous")
        earlier = _earlier_report(a, source_rel, source_sha, hashes, root)
        # another plan could drop the swing test under which the spot was seen
        if plan is not None and earlier.get("plan_sha256") != digest:
            raise FabError("--previous: that report was not made with this --plan; "
                           "give the --plan it used")
    elif a.previous is not None:
        raise FabError("--previous needs accept on --stdin-json")
    if plan is not None:
        swing = {k: plan[k] if plan["moves"] else None for k in ("pivot", "range")}
        gap, faces = plan["gap_mm"], plan["faces"]
    elif earlier is not None:  # the joint as the earlier check used it, so no test is dropped
        swing = _earlier_joint(earlier)
        gap, faces = swing.pop("gap_mm"), None
    else:
        swing = {"pivot": _cut_pivot(data.get("pivot")),
                 "range": _cut_range(data.get("range"), data.get("pivot") is not None)}
        for key, other in (("pivot", "range"), ("range", "pivot")):
            if swing[key] is None and swing[other] is not None:
                raise FabError(f"{key}: a swing test needs both pivot and range")
        gap, faces = _cut_gap(data.get("gap_mm"), swing["pivot"] is not None), None
    accept = [] if earlier is None else _accepted_spots(earlier, data["accept"])
    report["pieces"] = [{"path": path.relative_to(root).as_posix(), "sha256": value}
                        for path, value in zip(pieces, hashes)]
    moves = plan["moves"] if plan is not None else swing["pivot"] is not None
    report["joint"] = {"gap_mm": gap, "moves": moves, **swing}
    if plan is not None:
        report["plan_sha256"] = digest
    return {"report": report,
            "params": {"pieces": [str(path) for path in pieces], "plan_sha256": digest,
                       "gap_mm": gap, "faces": faces, **swing, "accept": accept}}


# The sizes, the stored report and the request of a detail fix. No message echoes a value.

def _detail_sizes(given: dict) -> dict:
    """The five sizes, each checked; `given` holds None for one that takes its default."""
    def size(name, default, lo, hi):
        raw = given.get(name)
        return default if raw is None else _num(f"{name}_mm", raw, lo, hi)

    tip, relief = size("tip", 1.2, 0.4, 2), size("relief", 0.5, 0.2, 2)
    # a face is never trimmed harder than the rest, so its defaults follow the chosen sizes
    return {"tip": tip, "relief": relief, "face_tip": size("face_tip", min(0.8, tip), 0.4, tip),
            "face_relief": size("face_relief", max(1.2, relief), relief, 3),
            "thick": size("thick", 3.0, 1, 5)}


def _detail_row(row) -> dict:
    _cut_keys(row, "spot", tuple(DETAIL_ROW))
    if (type(row["id"]) is not int or not 1 <= row["id"] <= DETAIL_SPOTS_MAX
            or row["kind"] not in DETAIL_KINDS):
        raise FabError("spot: not a spot of detail-find")
    _cut_point(row["at"], "at")
    _cut_numbers(row["size_mm"], "size_mm", 3, 0, 3500)
    for key, bounds in DETAIL_ROW.items():
        if bounds is not None:
            _cut_number(row[key], key, *bounds)
    return row


def _find_report(a, source_rel: str, source_sha: str, root: Path) -> tuple[dict, str]:
    """(the detail-find report at --plan, checked; that file's SHA-256)."""
    data, digest = _hashed_report(a, a.plan, root, DETAIL_AGAIN)
    if (not isinstance(data, dict) or data.get("kind") != "detail-find"
            or data.get("input") != source_rel):
        raise FabError(DETAIL_AGAIN)
    if data.get("input_sha256") != source_sha:
        raise FabError(f"{DETAIL_AGAIN} (the model changed after it)")
    try:
        _cut_keys(data.get("sizes"), "sizes", DETAIL_SIZE_KEYS)
        for key, value in data["sizes"].items():
            _cut_number(value, key, 0, 5)
        if _detail_sizes(data["sizes"]) != data["sizes"]:
            raise FabError("sizes: out of range")
        _cut_numbers(data.get("rotate"), "rotate", 3, -360, 360)
        spots, skipped = data.get("spots"), data.get("skipped")
        if not isinstance(spots, list) or len(spots) > DETAIL_SPOTS_MAX:
            raise FabError("spots: not a list of spots")
        if len({_detail_row(row)["id"] for row in spots}) != len(spots):
            raise FabError("spots: an id is given twice")
        if (not isinstance(data.get("piece"), bool)
                or not DIGEST_RE.fullmatch(str(data.get("mesh")))
                or not isinstance(skipped, list)
                or not all(kind in DETAIL_SKIPPED for kind in skipped)):
            raise FabError("the report is not one that detail-find wrote")
    except FabError as exc:
        raise FabError(f"{DETAIL_AGAIN} ({exc})") from None
    return data, digest


def _detail_fixes(data: dict, spots: list) -> tuple[list, list]:
    """(one fix for every spot, the keep balls) of a request; a spot not listed is left."""
    given, keep = data.get("fixes"), data.get("keep")
    keep = [] if keep is None else keep
    ids = [row["id"] for row in spots]
    if not isinstance(given, list) or not 1 <= len(given) <= DETAIL_SPOTS_MAX:
        raise FabError(f"fixes: 1 to {DETAIL_SPOTS_MAX} fixes")
    asked = {}
    for n, item in enumerate(given):
        field = f"fixes[{n}]"
        _cut_keys(item, field, ("spot", "fix"), ("face", "owner_asked"))
        spot, fix, face = item["spot"], item["fix"], item.get("face", False)
        if type(spot) is not int or spot not in ids:
            raise FabError(f"{field}.spot: the number of a spot in the report")
        if spot in asked:
            raise FabError(f"{field}.spot: each spot is given once")
        if fix not in DETAIL_FIXES:
            raise FabError(f"{field}.fix: one of {', '.join(DETAIL_FIXES)}")
        if not isinstance(face, bool):
            raise FabError(f"{field}.face: true or false")
        if fix == "fill" and face:
            raise FabError(f"{field}: no fill goes under a face")
        if fix == "remove" and item.get("owner_asked") is not True:
            raise FabError(f"{field}: a remove needs owner_asked true, and only when the owner asked")
        asked[spot] = {"spot": spot, "fix": fix, "face": face}
    if not isinstance(keep, list) or len(keep) > KEEP_MAX:
        raise FabError(f"keep: a list of at most {KEEP_MAX} balls")
    for n, ball in enumerate(keep):
        _cut_keys(ball, f"keep[{n}]", ("at", "radius"))
        _cut_point(ball["at"], f"keep[{n}].at")
        _cut_number(ball["radius"], f"keep[{n}].radius", *KEEP_RADIUS)
    return [asked.get(n, {"spot": n, "fix": "leave", "face": False}) for n in ids], keep


def _detail_input(a, source: Path, root: Path, params: dict) -> dict:
    """Everything a detail op reads, checked: the params for Blender and the report's first
    fields. `params` holds the sizes and the turn of a find."""
    source_rel, source_sha = source.relative_to(root).as_posix(), _sha256(source)
    report = {"kind": a.sub, "input": source_rel, "input_sha256": source_sha}
    if a.sub == "detail-find":
        return {"report": {**report, **params}, "params": params}
    _need(a, "plan")
    if not a.stdin_json:
        raise FabError("blender detail-fix needs --stdin-json")
    found, digest = _find_report(a, source_rel, source_sha, root)
    fixes, keep = _detail_fixes(_read_nested_stdin({"fixes", "keep"}), found["spots"])
    return {"report": {**report, "plan_sha256": digest, "fixes": fixes, "keep": keep},
            "skipped": found["skipped"],
            "params": {**{k: found[k] for k in ("sizes", "rotate", "mesh", "spots")},
                       "choices": fixes, "keep": keep}}


def _solid_input(a, root: Path) -> str:
    """The STL at --solid, which must sit in this design's exports."""
    path = _blender_file(a, "base", root, a.solid, "--solid", {".stl"})
    if not path.is_relative_to(root / KIND_FOLDERS["stl"] / a.design):
        raise FabError(f"--solid must sit under {KIND_FOLDERS['stl']}/{a.design}/")
    return str(path)


def _blender_params(op: str, a) -> dict:
    """Validate every number given; return the params the op uses, with defaults filled in."""
    if op == "image-prep":
        return _image_prep_params(a)
    if op == "detail-find":
        rotate = (_num_list("rotate", a.rotate, -360, 360, count=(3, 3)) if a.rotate is not None
                  else [0.0, 0.0, 0.0])
        return {"sizes": _detail_sizes({k: getattr(a, f"{k}_mm") for k in DETAIL_SIZE_KEYS}),
                "rotate": rotate}
    if op == "detail-fix":
        return {}  # its sizes come from the find report
    if op in ("paint", "feature-views", "paint-features", *CUT_OPS):
        return {}  # its answer is checked after the input, in _paint_input and the like
    if op == "export":
        fmt = a.format if getattr(a, "format", None) is not None else "stl"
        if fmt not in EXPORT_FORMATS:
            raise FabError(f"--format must be one of: {', '.join(EXPORT_FORMATS)}")
        return {"format": fmt}

    def get(name, default, lo, hi, **kw):
        raw = getattr(a, name, None)
        return default if raw is None else _num(name, raw, lo, hi, **kw)

    diameter = get("diameter", 6.2, 1, 50)
    depth = get("depth", 2.2, 0.2, 20)
    margin = get("margin", 1.2, 0.4, 10)
    cover = get("cover", 1.0, 0.4, 10)
    min_wall = get("min_wall", 0.8, 0.2, 5)
    cut_mm = get("cut_mm", 0.4, 0, 5)
    size_mm = get("size_mm", None, 0, 400, lo_open=True)
    x, y = get("x", None, -1000, 1000), get("y", None, -1000, 1000)
    if (x is None) != (y is None):
        raise FabError("--x and --y go together")
    axis = a.axis if a.axis is not None else "longest"
    if axis not in AXES:
        raise FabError(f"--axis must be one of {', '.join(AXES)}")
    rotate = (_num_list("rotate", a.rotate, -360, 360, count=(3, 3)) if a.rotate is not None
              else [0.0, 0.0, 0.0])
    steps = _num_list("steps", a.steps if a.steps is not None else DEFAULT_STEPS, 0, 1, count=(1, 8))
    if op == "size":
        if size_mm is None:
            raise FabError("--size-mm is required")
        return {"size_mm": size_mm, "axis": axis}
    if op == "base":
        return {"rotate": rotate, "cut_mm": cut_mm}
    if op == "recess":
        return {"diameter": diameter, "depth": depth, "x": x, "y": y, "margin": margin, "cover": cover}
    if op == "segment":
        return _segment_params(a)
    if op == "analyze":
        params = {"min_wall": min_wall}
        if a.diameter is not None:
            params.update(diameter=diameter, depth=depth, x=x, y=y, margin=margin, cover=cover)
        return params
    if op == "coupon":
        return {"diameter": diameter, "depth": depth, "steps": steps}
    return {}


def _inside_folder(folder: Path, reference: str) -> bool:
    if "\x00" in reference or "\\" in reference or SCHEME_RE.match(reference):
        return False
    try:
        target = (folder / unquote(reference)).resolve()
    except (OSError, ValueError, RuntimeError):
        return False
    return target.is_relative_to(folder)


def _gltf_json(path: Path) -> dict:
    with open(path, "rb") as fh:
        head = fh.read(20)
        if path.suffix.lower() == ".glb":
            if len(head) < 20 or head[:4] != b"glTF" or head[16:20] != b"JSON":
                raise FabError("glb file has no JSON chunk first")
            length = int.from_bytes(head[12:16], "little")
            if length > MAX_GLTF_JSON:
                raise FabError("glb JSON chunk is too large")
            raw = fh.read(length)
        else:
            raw = head + fh.read(MAX_GLTF_JSON + 1 - len(head))
            if len(raw) > MAX_GLTF_JSON:
                raise FabError("gltf file is too large")
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise FabError("gltf JSON could not be read") from None
    if not isinstance(doc, dict):
        raise FabError("gltf JSON could not be read")
    return doc


MTL_MAX = 1 << 20
MTL_TEXTURE_KEYS = ("map_", "bump", "disp", "decal", "refl")


def _read_mtl(folder: Path, ref: str) -> str:
    """The text of an in-folder .mtl, or '' when it is missing or outside. Refuses one over MTL_MAX."""
    if ref.startswith(("/", "~")) or not _inside_folder(folder, ref):
        return ""  # reported on its own as an outside mtllib
    try:
        target = (folder / unquote(ref)).resolve()
        if not target.is_file():
            return ""
        with open(target, "rb") as fh:
            data = fh.read(MTL_MAX + 1)
    except OSError:
        return ""
    if len(data) > MTL_MAX:
        shown = "".join(c if " " <= c <= "~" else "?" for c in ref)[:80]
        raise FabError(f"mtllib {shown!r} is larger than 1 MiB and cannot be checked in full")
    return data.decode("utf-8", "replace")


def _mtl_textures(text: str) -> list[str]:
    """Every path token on a texture line: all tokens after the keyword, minus option flags and numbers."""
    found = []
    for raw in text.splitlines():
        tokens = raw.split()
        if len(tokens) >= 2 and tokens[0].lower().startswith(MTL_TEXTURE_KEYS):
            for token in tokens[1:]:
                if token.startswith("-") or _mtl_is_number(token):
                    continue
                found.append(token)
    return found


def _mtl_is_number(token: str) -> bool:
    try:
        float(token)
    except ValueError:
        return False
    return True


def _check_external_refs(path: Path) -> None:
    """Refuse a glTF, GLB or OBJ that points outside its own folder, before Blender starts."""
    folder = path.parent.resolve()
    suffix = path.suffix.lower()
    refs: list[tuple[str, str]] = []
    if suffix in (".gltf", ".glb"):
        doc = _gltf_json(path)
        for key in ("buffers", "images"):
            items = doc.get(key, [])
            for item in items if isinstance(items, list) else []:
                uri = item.get("uri") if isinstance(item, dict) else None
                if uri is None:
                    continue
                if not isinstance(uri, str):
                    raise FabError(f"{key} uri is not text")
                if not uri.lower().startswith("data:"):
                    refs.append((key, uri))
    elif suffix == ".obj":
        with open(path, "rb") as fh:
            for raw in fh:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("mtllib") and line[6:7] in ("", " ", "\t"):
                    value = line[6:].strip()
                    for ref in {value, *value.split()}:
                        if ref:
                            refs.append(("mtllib", ref))
                            mtl = _read_mtl(folder, ref)
                            for tex in _mtl_textures(mtl):
                                refs.append(("mtl texture", tex))
    for kind, ref in refs:
        if ref.startswith(("/", "~")) or not _inside_folder(folder, ref):
            shown = "".join(c if " " <= c <= "~" else "?" for c in ref)[:80]
            raise FabError(f"{kind} reference {shown!r} points outside the input's folder")


def _image_inputs(a, op: str) -> list[Path]:
    given = a.input or []
    if not 1 <= len(given) <= IMAGE_MAX_INPUTS:
        raise FabError(f"blender {op} takes 1 to {IMAGE_MAX_INPUTS} --input values")
    paths = []
    for raw in given:
        if raw in (None, ""):
            raise FabError("--input is required")
        if "\x00" in raw:
            raise FabError("--input is not a valid path")
        path = fab_db.inside_workspace(raw)
        if path.suffix.lower() not in BLEND_INPUTS[op]:
            raise FabError(f"blender {op} takes {', '.join(sorted(BLEND_INPUTS[op]))} input")
        if not path.is_file():
            raise FabError("--input is not an existing file")
        _image_header(path)
        paths.append(path)
    return paths


def _blender_input(a, op: str, root: Path) -> Path | list[Path] | None:
    if op == "image-prep":
        return _image_inputs(a, op)
    allowed = BLEND_INPUTS[op]
    if not allowed:
        if a.input is not None:
            raise FabError(f"blender {op} takes no --input")
        return None
    return _blender_file(a, op, root, a.input, "--input", allowed)


def _blender_file(a, op: str, root: Path, raw, flag: str, allowed: set[str]) -> Path:
    """The file at `raw`, which `flag` named, checked before Blender may open it."""
    if raw in (None, ""):
        raise FabError(f"{flag} is required")
    if "\x00" in raw:
        raise FabError(f"{flag} is not a valid path")
    path = fab_db.inside_workspace(raw)
    if path.suffix.lower() not in allowed:
        raise FabError(f"blender {op} takes {', '.join(sorted(allowed))} input")
    if not path.is_file():
        raise FabError(f"{flag} is not an existing file")
    if path.suffix.lower() == ".blend":
        if not path.is_relative_to(root / KIND_FOLDERS["blend"] / a.design):
            raise FabError(f"a .blend must sit under {KIND_FOLDERS['blend']}/{a.design}/; "
                           "a downloaded .blend is never opened")
    else:
        _check_external_refs(path)
    return path


def _check_painted_export(path: Path, expected: dict[int, int], colors: int) -> dict[int, int]:
    """Read the written 3MF back; return slot -> triangles, or refuse (exit 2) when it disagrees.

    `expected` is each slot's face count in the .blend. Every slot with faces there must have
    triangles in the file, and no slot may fall outside 1 to `colors`.
    """
    try:
        found = fab_slice.painted_slots(path)
    except fab_slice.SliceError as exc:
        raise FabError(f"the written 3MF is not usable: {exc}") from None
    for slot in sorted(found):
        if not 1 <= slot <= colors:
            raise FabError(f"the written 3MF has triangles in slot {slot}, outside the "
                           f"{colors} colors; run paint again")
    for slot, count in sorted(expected.items()):
        if count > 0 and found.get(slot, 0) == 0:
            raise FabError(f"slot {slot} has {count} faces in the .blend but no triangle in the "
                           "written 3MF")
    return found


def cmd_blender(conn, a) -> dict:
    """Run one Blender op headless. Writes files only, never a row; every output is a fresh name."""
    op = a.sub
    _need(a, "design")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    params = _blender_params(op, a)
    root = fab_db.workspace().resolve()
    source = _blender_input(a, op, root)
    solid = getattr(a, "solid", None) is not None
    if solid:
        params["solid"] = _solid_input(a, root)
    detail = _detail_input(a, source, root, params) if op in DETAIL_OPS else None
    strict = op in STRICT_OPS or solid
    answer = None
    if op == "paint":
        answer = _paint_input(a, source, root)
        params = answer["params"]
    earlier = shown = None
    if op == "feature-views":
        shown = _painted_input(a, source, root)
        if shown is not None:
            params = shown
        else:
            earlier = _views_input(a, source, root)
        if earlier is not None:
            report = earlier["report"]
            params = {"views": report["views"], "mesh": report["mesh"],
                      "closeups": earlier["closeups"]}
    painting = _features_input(a, source, root) if op == "paint-features" else None
    cutting = _cut_input(a, source, root) if op in CUT_OPS else None
    private = None
    reserved: list[Path] = []
    outputs: dict[str, Path] = {}

    def reserve(name: str, kind: str, stem: str, ext: str) -> None:
        folder = _stage_folder(kind, a.design)
        target, handle = fab_db.next_free(folder, f"{a.design}-{stem}", ext)
        handle.close()
        reserved.append(target)
        outputs[name] = target

    try:
        if op == "preview":
            for view in PREVIEW_VIEWS:
                reserve(view, "preview", f"preview-{view}", ".png")
        elif op == "region-preview":
            for view in REGION_VIEWS:
                reserve(view, "preview", f"region-preview-{view}", ".png")
            for rank in range(1, CLOSEUPS_MAX + 1):
                reserve(f"closeup-{rank}", "preview", f"region-preview-closeup-{rank}", ".png")
        elif shown is not None:
            for name in shown["views"]:
                reserve(f"painted-{name}", "preview", f"painted-{name}", ".png")
        elif op == "feature-views":
            for name in (earlier["closeups"] if earlier else FEATURE_VIEWS):
                reserve(name, "preview", f"feature-views-{name}", ".png")
        elif op == "export" and params["format"] == "3mf":
            reserve("model_3mf", "model_3mf", "export", ".3mf")
        elif cutting is not None:
            for view in CUT_VIEWS:
                reserve(view, "preview", f"{op}-{view}", ".png")
            if op == "cut":
                for name in ("part", "body"):
                    reserve(name, "blend", f"cut-{name}", ".blend")
            elif op == "cut-check" and a.plan is not None:  # only a plan can clear a marked piece
                for n, path in enumerate(cutting["params"]["pieces"], 1):
                    if path.lower().endswith(".blend"):
                        reserve(f"piece-{n}", "blend", f"cut-check-piece-{n}", ".blend")
        elif detail is not None:
            for view in (*CUT_VIEWS, *(f"closeup-{n}" for n in range(1, DETAIL_CLOSEUPS + 1))):
                reserve(view, "preview", f"{op}-{view}", ".png")
            if op == "detail-fix":
                reserve("blend", "blend", op, ".blend")
                if any(f["fix"] == "solid" for f in detail["report"]["fixes"]):
                    reserve("solid", "stl", "detail-solid", ".stl")
        elif op in BLEND_OUTPUTS:
            kind, ext = BLEND_OUTPUTS[op]
            reserve(kind, kind, op, ext)
            if solid:
                reserve("solid", "stl", "base-solid", ".stl")
        payload = {"op": op, "input": str(source) if source else None,
                   "outputs": {k: str(v) for k, v in outputs.items()}, "params": params}
        if op == "image-prep":
            payload["inputs"] = [str(path) for path in source]
            payload["orientations"] = [_image_orientation(path) for path in source]
            del payload["input"]
        if painting is not None:  # the outlines go in a file, never on the command line
            private = _private_json({"answer": painting["answer"], "views": painting["report"]["views"],
                                     "mesh": painting["report"]["mesh"]})
            payload["params"] = {"payload": str(private)}
        if cutting is not None:  # the request goes in a file too
            private = _private_json(cutting["params"])
            payload["params"] = {"payload": str(private)}
        if detail is not None:
            private = _private_json(detail["params"])
            payload["params"] = {"payload": str(private)}
        long_run = cutting is not None or detail is not None
        result = fab_blender.run(payload, timeout=CUT_TIMEOUT_S if long_run else None)
        if not result["ok"]:
            raise FabError(result.get("reason") or f"blender {op} failed")
        metrics = result["metrics"]
        if op == "export" and params["format"] == "3mf":
            expected = {int(k): int(v) for k, v in metrics.pop("expected_slots", {}).items()}
            try:
                found = _check_painted_export(outputs["model_3mf"], expected, len(expected))
            except FabError:
                outputs.pop("model_3mf").unlink(missing_ok=True)
                raise
            metrics["slots"] = {str(k): v for k, v in sorted(found.items())}
        if cutting is not None:
            report = cutting["report"]
            if op == "cut-preview":  # checked again: a line on a view can resolve far outside
                try:
                    report["plan"] = _resolved_plan(metrics.get("plan"))
                except FabError as exc:
                    raise FabError(f"the cut resolves out of range ({exc})") from None
            elif op == "cut":
                report["pieces"] = [{"path": outputs[name].relative_to(root).as_posix(),
                                     "sha256": _sha256(outputs[name])} for name in ("part", "body")]
                report["check"] = metrics.get("check")
            else:
                report["check"] = metrics.get("check")
                cleared = metrics.get("cleared") or []
                for name in [n for n in outputs if n.startswith("piece-")]:
                    if int(name.removeprefix("piece-")) not in cleared:  # reserved but not written
                        outputs.pop(name).unlink(missing_ok=True)
            reserve("report", "report", op, ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif detail is not None:
            report = detail["report"]
            unused = {f"closeup-{n}" for n in range(1, DETAIL_CLOSEUPS + 1)
                      if str(n) not in metrics.get("closeups", {})}
            if op == "detail-find":
                report.update({k: metrics.get(k)
                               for k in ("mesh", "piece", "spots", "broad", "skipped", "closeups")})
            else:
                if not metrics.get("solid"):
                    unused.add("solid")
                report.update({k: metrics.get(k) for k in ("check", "fixed", "weak")})
                report["not_checked"] = [*DETAIL_NOT_CHECKED, *detail["skipped"]]
                report["output"] = outputs["blend"].relative_to(root).as_posix()
                report["output_sha256"] = _sha256(outputs["blend"])
            for name in unused & set(outputs):  # reserved but not written
                outputs.pop(name).unlink(missing_ok=True)
            reserve("report", "report", op, ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif op == "analyze":
            report = {"input": source.relative_to(root).as_posix(), "input_sha256": _sha256(source),
                      "metrics": metrics}
            reserve("report", "report", "analyze", ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif op == "region-preview":
            used = {f"closeup-{rank}" for rank in metrics.get("closeups", {})}
            for rank in range(1, CLOSEUPS_MAX + 1):
                name = f"closeup-{rank}"
                if name not in used:  # a reserved close-up the run did not need
                    outputs.pop(name).unlink(missing_ok=True)
        elif op == "paint":
            report = {"kind": "paint", "input": source.relative_to(root).as_posix(),
                      "colors": answer["colors"], "labels": answer["labels"],
                      "proposed": answer["proposed"], "corrected": answer["corrected"],
                      "label_model": answer["label_model"], "regions": metrics.get("regions")}
            metrics["corrected"] = answer["corrected"]
            reserve("report", "report", "paint", ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif op == "paint-features":
            report = {"kind": "paint-features", "input": source.relative_to(root).as_posix(),
                      "output": outputs["blend"].relative_to(root).as_posix(),
                      "views": (root / a.views).relative_to(root).as_posix(),
                      "answer": painting["answer"], "removed": painting["removed"],
                      "unseen_share": metrics["unseen_share"],
                      "features": metrics.pop("features")}
            reserve("report", "report", "paint-features", ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif op == "feature-views" and shown is None:
            views = earlier["report"]["views"] if earlier else {}
            report = {"kind": "feature-views", "input": source.relative_to(root).as_posix(),
                      "mesh": metrics.pop("mesh"), "views": {**views, **metrics.pop("views")}}
            reserve("report", "report", "feature-views", ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
        elif op == "segment":
            listing = metrics.pop("region_list", [])
            report = {"kind": "segment", "input": outputs["blend"].relative_to(root).as_posix(),
                      "signal": metrics.get("signal"), "regions": listing,
                      "sampled_faces": metrics.get("sampled_faces", 0)}
            reserve("report", "report", "segment", ".json")
            outputs["report"].write_text(json.dumps(report, indent=2) + "\n")
    except BaseException:
        for target in reserved:  # a failed run leaves no empty reserved file behind
            try:
                if strict or target.stat().st_size == 0:
                    target.unlink()
            except OSError:
                pass
        raise
    finally:
        if private is not None:
            private.unlink(missing_ok=True)
    return {"op": op, "design_id": a.design, "ok": True,
            "outputs": {k: v.relative_to(root).as_posix() for k, v in outputs.items()},
            "metrics": metrics}


# ------------------------------------------------------------------ assemblies

TEMPLATE_PART = Path(__file__).parent / "cad" / "template_part.py"
TEMPLATE_README = "# {slug}\n\nA {kind} assembly. Describe what it does, how it prints and what was learned.\n"
RUN_OPTS = ("design", "slug", "path", "printer", "material", "nozzle")


def _check_slug(slug: str, what: str = "slug") -> str:
    if not isinstance(slug, str) or len(slug) > SLUG_MAX or not SLUG_RE.fullmatch(slug):
        raise FabError(f"{what} must be a slug of at most {SLUG_MAX} characters, not {slug!r}")
    return slug


def _cad_design_folder(design_id: str) -> Path:
    folder = fab_db.workspace().resolve() / "cad" / design_id
    fab_db.inside_workspace(folder)  # before mkdir, so a symlinked folder writes nothing outside
    folder.mkdir(parents=True, exist_ok=True)
    fab_db.inside_workspace(folder)  # after mkdir, so a symlinked folder is caught
    return folder


def _plain_file(path: Path, what: str) -> Path:
    if path.is_symlink():
        raise FabError(f"{what} must not be a symlink")
    if not path.is_file():
        raise FabError(f"{what} is missing")
    return path


def _assembly_row(conn, slug: str) -> dict:
    row = conn.execute("SELECT * FROM assembly WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise FabError(f"no recorded assembly {slug!r}")
    return dict(row)


def cmd_assembly_setup(conn, a) -> dict:
    return fab_cad.setup()


def cmd_assembly_new(conn, a) -> dict:
    _need(a, "design", "kind", "slug")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    _check_slug(a.slug)
    if a.kind not in fab_cad.KINDS:
        raise FabError("--kind must be one of: " + ", ".join(fab_cad.KINDS))
    code, readme = None, TEMPLATE_README.format(slug=a.slug, kind=a.kind)
    if a.from_slug is not None:
        source = fab_db.inside_workspace(_assembly_row(conn, a.from_slug)["path"])
        code = _plain_file(source / "part.py", "the recorded part.py").read_bytes()
        if (source / "README.md").is_file() and not (source / "README.md").is_symlink():
            readme = (source / "README.md").read_text()
    else:
        text = TEMPLATE_PART.read_text()
        if 'KIND = "other"' not in text:
            raise FabError("the part template has no KIND line")
        code = text.replace('KIND = "other"', f'KIND = "{a.kind}"', 1).encode()
    folder = _cad_design_folder(a.design) / a.slug
    fab_db.inside_workspace(folder)
    try:
        folder.mkdir()
    except FileExistsError:
        raise FabError(f"assembly folder cad/{a.design}/{a.slug} already exists") from None
    try:
        fab_db.inside_workspace(folder)
        (folder / "part.py").write_bytes(code)
        (folder / "README.md").write_text(readme)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"path": folder.relative_to(fab_db.workspace().resolve()).as_posix()}


def _parse_sets(items) -> dict[str, float]:
    sets: dict[str, float] = {}
    for item in items or []:
        name, sep, raw = str(item).partition("=")
        if not sep or not PARAM_NAME_RE.fullmatch(name) or not raw.strip():
            raise FabError(f"--set must look like name=number, not {item!r}")
        try:
            value = float(raw)
        except ValueError:
            raise FabError(f"--set {name}: {raw!r} is not a number") from None
        if not math.isfinite(value):
            raise FabError(f"--set {name}: {raw!r} is not a finite number")
        if name in sets:
            raise FabError(f"--set {name} is given twice")
        sets[name] = value
    return sets


def _check_range(name: str, value: float, lo: float, hi: float) -> None:
    if not lo <= value <= hi:
        raise FabError(f"{name} = {value:g} is outside {lo:g} to {hi:g}")


def _assembly_target(conn, a, sets: dict) -> tuple[dict | None, Path, str, Path]:
    """The recorded row (slug only), the work folder, the slug and the part.py to run."""
    root = fab_db.workspace().resolve()
    design_folder = root / "cad" / a.design
    if (a.slug is None) == (a.path is None):
        raise FabError("give exactly one of --slug and --path")
    if a.path is not None:
        raw = root / a.path
        if raw.is_symlink():
            raise FabError("--path must not be a symlink")
        folder = fab_db.inside_workspace(a.path)
        if folder.parent != design_folder:
            raise FabError(f"--path must sit directly under cad/{a.design}/")
        slug = _check_slug(folder.name, "the folder name")
        if not folder.is_dir():
            raise FabError(f"no folder {a.path!r}")
        return None, folder, slug, _plain_file(folder / "part.py", "part.py")
    slug = _check_slug(a.slug)
    row = _assembly_row(conn, slug)
    if row["superseded_by"] is not None:
        raise FabError(f"assembly {slug!r} is superseded; use its replacement")
    part = _plain_file(fab_db.inside_workspace(row["path"]) / "part.py", "part.py")
    if _sha256(part) != row["code_sha256"]:
        raise FabError("part.py changed since it was recorded")
    for name, value in sets.items():
        p = conn.execute("SELECT min_value, max_value FROM assembly_param WHERE assembly_id = ? "
                         "AND name = ?", (row["id"], name)).fetchone()
        if p is None:
            raise FabError(f"assembly {slug!r} has no parameter {name!r}")
        _check_range(name, value, p["min_value"], p["max_value"])
    folder = _cad_design_folder(a.design) / slug
    fab_db.inside_workspace(folder)
    folder.mkdir(exist_ok=True)
    fab_db.inside_workspace(folder)
    return row, folder, slug, part


def _fill_values(conn, params: list[dict], sets: dict, slug: str | None, a) -> dict[str, dict]:
    known = {p["name"]: p for p in params}
    for name in sets:
        if name not in known:
            raise FabError(f"no parameter {name!r}; the assembly has: " + ", ".join(known))
    facts = {}
    if slug is not None:
        nozzle = _coerce("nozzle", a.nozzle)
        facts = parameter_values(conn, slug, a.printer, a.material, nozzle)
    values = {}
    for name, p in known.items():
        if name in sets:
            entry = {"value": sets[name], "source": "set"}
        elif name in facts:
            try:
                fv = float(facts[name]["value"])
            except ValueError:
                raise FabError(f"parameter fact {facts[name]['fact']} for {name} is not a number") from None
            if not math.isfinite(fv):
                raise FabError(f"parameter fact {facts[name]['fact']} for {name} is not finite")
            entry = {"value": fv, "source": "fact", "fact": facts[name]["fact"]}
        else:
            entry = {"value": p["default"], "source": "default"}
        _check_range(name, entry["value"], p["min"], p["max"])
        values[name] = entry
    return values


def _next_out(folder: Path) -> Path:
    n = 1
    while True:
        out = folder / f"out-{n}"
        fab_db.inside_workspace(out)  # before mkdir
        try:
            out.mkdir()
        except FileExistsError:
            n += 1
            continue
        if out.is_symlink() or fab_db.inside_workspace(out).parent != folder.resolve():
            shutil.rmtree(out, ignore_errors=True)
            raise FabError("the output folder is not a plain folder in the workspace")
        return out


def cmd_assembly_run(conn, a) -> dict:
    _need(a, "design")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    sets = _parse_sets(a.set_values)
    row, folder, slug, part = _assembly_target(conn, a, sets)
    code_sha = _sha256(part)
    contract = fab_cad.run("contract", part, {}, folder)
    if not contract["ok"]:
        raise FabError(contract["reason"] or "part.py failed its contract")
    values = _fill_values(conn, contract["params"], sets, slug if row else None, a)
    root = fab_db.workspace().resolve()
    out = _next_out(folder)
    try:
        result = fab_cad.run("build", part, {k: v["value"] for k, v in values.items()}, out)
        if not result["ok"]:
            raise FabError(result["reason"] or "part.py failed to build")
        if _sha256(part) != code_sha:
            raise FabError("part.py changed while it ran")
        parts = {name: {"step": Path(p["step"]).relative_to(root).as_posix(),
                        "stl": Path(p["stl"]).relative_to(root).as_posix(),
                        "bbox": p["bbox"], "volume": p["volume"]}
                 for name, p in result["parts"].items()}
        with fab_db.write_group(conn):
            row_id = fab_db.write(conn, "design_assembly", "insert", {
                "design_id": a.design, "assembly_id": row["id"] if row else None,
                "part_path": part.relative_to(root).as_posix(),
                "values_json": json.dumps(values), "code_sha256": code_sha,
                "outputs_json": json.dumps(parts)})
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    shown = {k: dict(v, note="default, untested") if v["source"] == "default" else v
             for k, v in values.items()}
    return {"design_assembly": row_id, "values": shown, "parts": parts}


RECORD_OUTCOMES = ("succeeded", "succeeded_with_fixes")


def _record_conditions(conn, ctx: dict, slug: str) -> list[dict]:
    conds = [{"key": "assembly", "value": slug}]
    if ctx["printer"]:
        conds.append({"key": "printer", "value": ctx["printer"]})
    seen: list[str] = []
    for r in conn.execute("SELECT material, roles FROM job_material WHERE job_context_id = ? "
                          "ORDER BY id", (ctx["id"],)):
        if r["material"] and "model" in (r["roles"] or "").split(",") and r["material"] not in seen:
            seen.append(r["material"])
    conds += [{"key": "material", "role": "model", "value": m} for m in seen]
    if ctx["nozzle_mm"] is not None:
        conds.append({"key": "nozzle_mm", "value": ctx["nozzle_mm"]})
    return conds


def _record_copy(source: Path, slug: str, sha: str) -> Path:
    """Copy part.py and README.md to <ws>/assemblies/<slug>/; the caller removes it on failure."""
    root = fab_db.workspace().resolve()
    readme = source / "README.md"
    if readme.is_symlink():
        raise FabError("README.md must not be a symlink")
    shelf = root / "assemblies"
    fab_db.inside_workspace(shelf)
    shelf.mkdir(exist_ok=True)
    fab_db.inside_workspace(shelf)
    target = shelf / slug
    try:
        target.mkdir()
    except FileExistsError:
        raise FabError(f"assembly folder assemblies/{slug} already exists") from None
    try:
        fab_db.inside_workspace(target)
        (target / "part.py").write_bytes((source / "part.py").read_bytes())
        if readme.is_file():
            (target / "README.md").write_bytes(readme.read_bytes())
        if _sha256(target / "part.py") != sha:
            raise FabError("part.py changed while it was copied")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


def cmd_assembly_record(conn, a) -> dict:
    if not a.confirmed:
        raise FabError("Matt's yes is required to record an assembly; ask, then pass --confirmed")
    _need(a, "design", "path", "job", "name")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    name = _plain_text("--name", a.name, 80)
    if a.supersedes and a.from_slug is None:
        raise FabError("--supersedes needs --from")
    parent = _assembly_row(conn, a.from_slug) if a.from_slug is not None else None
    if parent is not None and a.supersedes and parent["superseded_by"] is not None:
        raise FabError(f"assembly {a.from_slug!r} is already superseded")
    ctx = _job_context_row(conn, a.design, a.job)
    if ctx["status"] != "sent" or ctx["outcome"] not in RECORD_OUTCOMES:
        raise FabError(f"job {a.job!r} must be sent with outcome succeeded or succeeded_with_fixes")
    _, folder, slug, part = _assembly_target(
        conn, argparse.Namespace(design=a.design, slug=None, path=a.path), {})
    root = fab_db.workspace().resolve()
    run_row = conn.execute(
        "SELECT * FROM design_assembly WHERE design_id = ? AND part_path = ? ORDER BY id DESC LIMIT 1",
        (a.design, part.relative_to(root).as_posix())).fetchone()
    if run_row is None:
        raise FabError(f"no `assembly run --path {a.path}` for design {a.design}; run it first")
    if _sha256(part) != run_row["code_sha256"]:
        raise FabError("part.py changed since it ran; run it again")
    if conn.execute("SELECT 1 FROM assembly WHERE slug = ?", (slug,)).fetchone():
        raise FabError(f"assembly {slug!r} already exists")
    try:
        values = json.loads(run_row["values_json"])
    except ValueError:
        values = None
    if not isinstance(values, dict):
        raise FabError("the run's values are unreadable")
    target = _record_copy(folder, slug, run_row["code_sha256"])
    try:
        contract = fab_cad.run("contract", target / "part.py", {}, target)
        if not contract["ok"]:
            raise FabError(contract["reason"] or "part.py failed its contract")
        used = {}
        for p in contract["params"]:
            entry = values.get(p["name"])
            value = entry.get("value") if isinstance(entry, dict) else None
            if not _is_number(value):
                raise FabError(f"the run has no number for parameter {p['name']!r}")
            used[p["name"]] = (value, p["unit"])
        conds = _record_conditions(conn, ctx, slug)
        facts = []
        with fab_db.write_group(conn):
            aid = fab_db.write(conn, "assembly", "insert", {
                "slug": slug, "kind": contract["kind"], "name": name,
                "path": f"assemblies/{slug}", "code_sha256": run_row["code_sha256"],
                "derived_from": parent["id"] if parent else None, "source_design_id": a.design})
            for p in contract["params"]:
                fab_db.write(conn, "assembly_param", "insert", {
                    "assembly_id": aid, "name": p["name"], "unit": p["unit"],
                    "default_value": p["default"], "min_value": p["min"], "max_value": p["max"],
                    "doc": p["doc"]})
            if parent is not None and a.supersedes:
                fab_db.write(conn, "assembly", "update", {"superseded_by": aid}, parent["id"])
            fab_db.write(conn, "design_assembly", "update", {"assembly_id": aid}, run_row["id"])
            fab_db.write(conn, "job_assembly", "insert", {
                "job_context_id": ctx["id"], "assembly_id": aid, "how": "detected"})
            for pname, (value, unit) in used.items():
                text = format(value, ".10g")
                fact_id = _fact_add(conn, {
                    "kind": "parameter", "config_key": pname, "value": text, "unit": unit,
                    "origin": "personal_test", "conditions": conds})["fact"]["id"]
                facts.append(fact_id)
                fab_db.write(conn, "job_fact", "insert", {
                    "job_context_id": ctx["id"], "fact_id": fact_id, "value_applied": text})
                fab_db.write(conn, "evidence", "insert", {
                    "job_context_id": ctx["id"], "fact_id": fact_id, "direction": "supports",
                    "printer": ctx["printer"],
                    "created_at": datetime.now().isoformat(timespec="microseconds")})
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {"slug": slug, "path": f"assemblies/{slug}", "assembly": aid, "facts": facts,
            "superseded": parent["slug"] if parent is not None and a.supersedes else None}


def cmd_assembly_find(conn, a) -> dict:
    _need(a, "kind")
    if a.kind not in fab_cad.KINDS:
        raise FabError("--kind must be one of: " + ", ".join(fab_cad.KINDS))
    nozzle = _coerce("nozzle", a.nozzle)
    pat = _like(a.text)
    rows = conn.execute(
        "SELECT * FROM assembly WHERE kind = :kind AND superseded_by IS NULL AND (:pat IS NULL "
        "OR name LIKE :pat ESCAPE '\\' OR slug LIKE :pat ESCAPE '\\' OR notes LIKE :pat ESCAPE '\\') "
        "ORDER BY slug", {"kind": a.kind, "pat": pat}).fetchall()
    found = []
    for row in rows:
        params = [dict(p) for p in conn.execute(
            "SELECT name, unit, default_value, min_value, max_value, doc FROM assembly_param "
            "WHERE assembly_id = ? ORDER BY id", (row["id"],))]
        jobs = conn.execute("SELECT COUNT(*) FROM job_assembly WHERE assembly_id = ?",
                            (row["id"],)).fetchone()[0]
        found.append({"slug": row["slug"], "name": row["name"], "notes": row["notes"],
                      "path": row["path"], "params": params, "jobs": jobs,
                      "values": parameter_values(conn, row["slug"], a.printer, a.material, nozzle)})
    out = {"assemblies": found}
    if not found:
        out["note"] = "no recorded assembly fits"
    return out


# ------------------------------------------------------------------ validate

VALIDATE_OPTS = ("path", "target_mm", "recess_diameter", "recess_depth", "recess_x", "recess_y",
                 "margin", "cover", "min_wall", "plate")
VALIDATE_CHECKS = ("watertight", "manifold", "dimensions", "plate_contact", "overhangs",
                   "magnet_recess", "min_wall", "fragile_features", "collisions", "fit")
NOT_AUTOMATIC = {"verdict": "not_checked", "reason": "not checked automatically"}


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _analyze_metrics(design_id: str, sha: str) -> tuple[dict, str] | None:
    """Metrics and relative path of the newest analyze report whose input_sha256 is `sha`."""
    root = fab_db.workspace().resolve()
    folder = root / KIND_FOLDERS["report"] / design_id
    try:
        fab_db.inside_workspace(folder)
        found = [p for p in folder.glob("*-analyze-*.json") if p.is_file() and not p.is_symlink()]
        found.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    except (OSError, FabError):
        return None
    for path in found:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict) and data.get("input_sha256") == sha
                and isinstance(data.get("metrics"), dict)):
            return data["metrics"], path.relative_to(root).as_posix()
    return None


def cmd_validate(conn, a) -> dict:
    """Check one STL with the standard-library checks. Reads files only; writes no file and no row."""
    _need(a, "design", "path")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    if "\x00" in a.path:
        raise FabError("--path is not a valid path")
    path = fab_db.inside_workspace(a.path)
    if path.suffix.lower() != ".stl":
        raise FabError("--path must be an .stl file")
    if not path.is_file():
        raise FabError("--path is not an existing file")
    root = fab_db.workspace().resolve()
    target = None
    if a.target_mm is not None:
        parts = str(a.target_mm).split(",")
        if len(parts) != 3:
            raise FabError("--target-mm needs 3 comma-separated numbers")
        target = tuple(_num("target_mm", p.strip(), 0, 1000, lo_open=True) for p in parts)
    min_wall = _num("min_wall", a.min_wall if a.min_wall is not None else 0.8, 0.2, 5)
    recess = None
    if a.recess_diameter is not None or a.recess_depth is not None:
        if a.recess_diameter is None or a.recess_depth is None:
            raise FabError("--recess-diameter and --recess-depth go together")
        if (a.recess_x is None) != (a.recess_y is None):
            raise FabError("--recess-x and --recess-y go together")
        recess = {"diameter": _num("recess_diameter", a.recess_diameter, 1, 50),
                  "depth": _num("recess_depth", a.recess_depth, 0.2, 20),
                  "margin": _num("margin", a.margin if a.margin is not None else 1.2, 0.4, 10),
                  "cover": _num("cover", a.cover if a.cover is not None else 1.0, 0.4, 10)}
        if a.recess_x is not None:
            recess["x"] = _num("recess_x", a.recess_x, -1000, 1000)
            recess["y"] = _num("recess_y", a.recess_y, -1000, 1000)
    elif any(getattr(a, n) is not None for n in ("recess_x", "recess_y", "margin", "cover")):
        raise FabError("--recess-x, --recess-y, --margin and --cover need --recess-diameter")
    plate = a.plate if a.plate is not None else "flat"
    if plate not in ("flat", "brim"):
        raise FabError("--plate must be 'flat' or 'brim'")
    mesh = fab_mesh.read_stl(path)
    sha = _sha256(path)
    checks = {
        "watertight": fab_mesh.check_watertight(mesh),
        "manifold": fab_mesh.check_manifold(mesh),
        "dimensions": fab_mesh.check_dimensions(mesh, target),
        "plate_contact": fab_mesh.check_plate_contact(mesh, plate=plate),
        "overhangs": fab_mesh.check_overhangs(mesh),
    }
    if recess is None:
        checks["magnet_recess"] = {"verdict": "not_checked", "reason": "no --recess-diameter given"}
    else:
        if "x" not in recess:
            recess["x"], recess["y"] = fab_mesh.footprint_centroid(mesh)
        checks["magnet_recess"] = fab_mesh.check_recess(mesh, **recess)
    missing = {"verdict": "not_checked",
               "reason": "no analyze report for this file; run blender analyze"}
    checks["min_wall"] = checks["fragile_features"] = missing
    report = _analyze_metrics(a.design, sha)
    if report is not None:
        metrics, rel = report
        wall = metrics.get("min_wall_mm")
        if _is_number(wall):
            checks["min_wall"] = {"verdict": "pass" if wall >= min_wall else "fail",
                                  "min_wall_mm": wall, "required_mm": min_wall, "report": rel}
        parts, thin = metrics.get("fragile_parts"), metrics.get("thin_share")
        if _is_number(parts) and _is_number(thin):
            checks["fragile_features"] = {"verdict": "pass" if parts == 0 and thin <= 0.05 else "fail",
                                          "fragile_parts": parts, "thin_share": thin, "report": rel}
    checks["collisions"] = dict(NOT_AUTOMATIC)
    checks["fit"] = dict(NOT_AUTOMATIC)
    ordered = {name: checks[name] for name in VALIDATE_CHECKS}
    return {"design_id": a.design, "path": path.relative_to(root).as_posix(), "sha256": sha,
            "verdict": "fail" if any(c["verdict"] == "fail" for c in ordered.values()) else "pass",
            "checks": ordered,
            "not_checked": [n for n, c in ordered.items() if c["verdict"] == "not_checked"]}


# ------------------------------------------------------------------ designs

def cmd_init(conn, a) -> dict:
    return {"db": str(fab_db.db_path()), "user_version": conn.execute("PRAGMA user_version").fetchone()[0]}


def _check_intent(values: dict, current: dict | None = None) -> None:
    """Validate intent fields in `values`; `current` is the stored row for an update."""
    for name, allowed in INTENT_VALUES.items():
        if values.get(name) is not None and values[name] not in allowed:
            raise FabError(f"{name} must be one of {', '.join(allowed)}")
    if values.get("age_min") is not None:
        raw = values["age_min"]
        try:
            age = int(raw)
            if isinstance(raw, bool) or str(raw).strip() != str(age):
                raise ValueError
        except (TypeError, ValueError):
            raise FabError("age_min must be a whole number from 0 to 17") from None
        if not 0 <= age <= 17:
            raise FabError("age_min must be a whole number from 0 to 17")
        values["age_min"] = age
    if values.get("age_min") is not None or "audience" in values:
        merged = {**(current or {}), **values}
        if merged.get("age_min") is not None and merged.get("audience") != "child":
            raise FabError("age_min is only for a child audience")


def cmd_design_add(conn, a) -> dict:
    read_stdin_json(a, DESIGN_ADD_KEYS)
    _need(a, "id", "title", "kind")
    _check_design_id(a.id)
    if a.status == "closed":
        raise FabError("a design is closed only by closeout close")
    values = {"design_id": a.id}
    values.update({f: getattr(a, f) for f in DESIGN_FIELDS if getattr(a, f) is not None})
    _check_intent(values)
    fab_db.write(conn, "design", "insert", values)
    return {"design": _design_row(conn, a.id)}


def cmd_design_update(conn, a) -> dict:
    read_stdin_json(a, DESIGN_UPDATE_KEYS)
    _design_row(conn, a.design_id)
    if a.status == "closed":
        raise FabError("a design is closed only by closeout close: use closeout close")
    values = {f: getattr(a, f) for f in DESIGN_FIELDS if getattr(a, f) is not None}
    for f in dict.fromkeys(a.clear or []):
        if f in values:
            raise FabError(f"{f} is both set and cleared")
        values[f] = None
    if not values:
        raise FabError("nothing to update")
    row = _design_row(conn, a.design_id)
    _check_intent(values, row)
    fab_db.write(conn, "design", "update", values, row["id"])
    return {"design": _design_row(conn, a.design_id)}


def cmd_design_drop(conn, a) -> dict:
    row = _design_row(conn, a.design_id)
    fab_db.write(conn, "design", "update", {"status": "dropped", "drop_reason": a.reason}, row["id"])
    return {"design": _design_row(conn, a.design_id)}


def cmd_design_show(conn, a) -> dict:
    design = _design_row(conn, a.design_id)
    assets = conn.execute("SELECT * FROM asset WHERE design_id=? ORDER BY id", (a.design_id,)).fetchall()
    jobs = conn.execute("SELECT * FROM design_job WHERE design_id=? ORDER BY seq", (a.design_id,)).fetchall()
    links = conn.execute("SELECT * FROM design_link WHERE design_id=? ORDER BY id", (a.design_id,)).fetchall()
    return {"design": design, "assets": [dict(r) for r in assets], "jobs": [dict(r) for r in jobs],
            "links": [dict(r) for r in links],
            "missing_views": fab_db.missing_views(conn, a.design_id)}


_URL_BAD_CHARS = set("'\"`\\$")
_BAD_CATEGORIES = {"Cc", "Cf", "Zl", "Zp"}


def _check_url(url: str) -> None:
    if not isinstance(url, str):
        raise FabError("url must be text")
    if len(url) > LINK_URL_MAX:
        raise FabError(f"url is longer than {LINK_URL_MAX} characters")
    if not url.lower().startswith(("http://", "https://")):
        raise FabError("url must start with http:// or https://")
    for ch in url:
        if (ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in _URL_BAD_CHARS
                or unicodedata.category(ch) in _BAD_CATEGORIES):
            raise FabError("url must not contain whitespace, control characters, quotes, backtick, backslash or $")


def _check_label(label: str) -> None:
    if not isinstance(label, str):
        raise FabError("label must be text")
    if len(label) > LINK_LABEL_MAX:
        raise FabError(f"label is longer than {LINK_LABEL_MAX} characters")
    if any(unicodedata.category(ch) in _BAD_CATEGORIES for ch in label):
        raise FabError("label must not contain control characters")


def cmd_design_link_add(conn, a) -> dict:
    read_stdin_json(a, LINK_ADD_KEYS)
    _need(a, "url")
    _check_url(a.url)
    role = a.role if a.role is not None else "part"
    if not isinstance(role, str) or role not in LINK_ROLES:
        raise FabError(f"role must be one of {', '.join(LINK_ROLES)}")
    if a.label is not None:
        _check_label(a.label)
    design = _design_row(conn, a.design)
    if design.get("source_url") == a.url:
        raise FabError("that url is already the design's source_url; links hold other pages")
    if conn.execute("SELECT 1 FROM design_link WHERE design_id=? AND url=?", (a.design, a.url)).fetchone():
        raise FabError("that url is already linked to this design")
    values = {"design_id": a.design, "url": a.url, "role": role}
    if a.label:
        values["label"] = a.label
    row_id = fab_db.write(conn, "design_link", "insert", values)
    return {"link": dict(conn.execute("SELECT * FROM design_link WHERE id=?", (row_id,)).fetchone())}


def cmd_design_link_list(conn, a) -> dict:
    _design_row(conn, a.design)
    rows = conn.execute("SELECT * FROM design_link WHERE design_id=? ORDER BY id", (a.design,)).fetchall()
    return {"links": [dict(r) for r in rows]}


def cmd_design_link_remove(conn, a) -> dict:
    row = conn.execute("SELECT * FROM design_link WHERE id=?", (a.link_id,)).fetchone()
    if row is None:
        raise FabError(f"no design link {a.link_id}")
    fab_db.write(conn, "design_link", "delete", {}, a.link_id)
    return {"removed": dict(row)}


def cmd_design_list(conn, a) -> dict:
    rows = conn.execute(
        "SELECT * FROM design WHERE (? IS NULL OR status=?) AND (? IS NULL OR kind=?) ORDER BY id",
        (a.status, a.status, a.kind, a.kind)).fetchall()
    return {"designs": [dict(r) for r in rows]}


# ------------------------------------------------------------------ may it be sold

def cmd_sell_show(conn, a) -> dict:
    return fab_sell.show(conn, a.design)


def cmd_sell_set(conn, a) -> dict:
    return fab_sell.set_answer(conn, a.design, a.answer, _stdin_object(a, {"note"}).get("note"))


def cmd_sell_list(conn, a) -> dict:
    return fab_sell.listing(conn, a.answer, a.recheck)


# ------------------------------------------------------------------ finished files

# What reading a damaged 3MF can raise. One bad file is reported for that file only.
_UNREADABLE = (*fab_project._DAMAGED, fab_slice.SliceError, ET.ParseError, LookupError, ValueError)


def _files_stdin(a, key: str):
    """The value of `key`, the one key of the JSON object on stdin."""
    raw = sys.stdin.read(SLICE_STDIN_BYTES + 1)
    if len(raw.encode("utf-8")) > SLICE_STDIN_BYTES:
        raise FabError("--stdin-json: input is too large (1 MiB at most)")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        raise FabError("--stdin-json: not valid JSON") from None
    if not isinstance(data, dict) or set(data) != {key}:
        raise FabError(f"--stdin-json: expected one JSON object with only the key {key!r}")
    return data[key]


def _files_design(conn, design_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM design WHERE design_id=?", (design_id,)).fetchone()
    return None if row is None else dict(row)


def _known_design(conn, design_id: str) -> None:
    if _files_design(conn, design_id) is None:
        raise FabError("--design: no such design")


def _model_assets(conn, design_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM asset WHERE design_id=? AND kind='model_3mf' ORDER BY id", (design_id,))]


def _listed_assets(rows: list[dict]) -> list[dict]:
    return [{"asset_id": r["id"], "path": r["path"]} for r in rows]


def _workspace_3mf(raw) -> Path:
    """The real 3MF file in the workspace that `raw` names; FabError says why there is none."""
    try:
        path = _sent_path(raw)
        if not path.is_file():
            raise FabError("the file is not in the workspace")
    except (OSError, ValueError, RuntimeError):  # a name the file system cannot take
        raise FabError("the file cannot be read") from None
    return path


def _model_fault(path: Path) -> str | None:
    """The `missing` value this file earns as a final model, or None."""
    try:
        project = fab_slice.read_project(path)
        if not fab_slice.triangle_count(path):
            return "final model"
    except _UNREADABLE:
        return "final model"
    return None if project else "print settings"


def _asset_fault(row: dict) -> str | None:
    try:
        path = _workspace_3mf(row["path"])
    except FabError:
        return "final model"
    return _model_fault(path)


def _has_photo(conn, design_id: str) -> bool:
    for row in conn.execute("SELECT path FROM asset WHERE design_id=? AND kind='final_photo'",
                            (design_id,)):
        try:
            if fab_db.inside_workspace(row["path"]).is_file():
                return True
        except (FabError, OSError, ValueError, RuntimeError):
            continue
    return False


def cmd_files_final(conn, a) -> dict:
    if a.stdin_json:
        if a.path:
            raise FabError("--stdin-json: 'paths' is also given on the command line")
        given = _files_stdin(a, "paths")
        if not isinstance(given, list) or not all(isinstance(p, str) and p for p in given):
            raise FabError("--stdin-json: paths must be a list of file paths")
    else:
        given = a.path or []
        if not all(CLI_PATH_RE.fullmatch(p) for p in given):
            raise FabError("--path has characters that must go through --stdin-json (key paths)")
    if not given:
        raise FabError("--path is required")
    _known_design(conn, a.design)
    root = fab_db.workspace().resolve()
    rows = {r["path"]: dict(r) for r in conn.execute(
        "SELECT * FROM asset WHERE design_id=?", (a.design,))}

    chosen: dict[str, Path] = {}
    for number, raw in enumerate(given, 1):  # every file is checked before anything is written
        try:
            path = _workspace_3mf(raw)
            fault = _model_fault(path)
            if fault == "print settings":
                raise FabError("the 3MF has no print settings")
            if fault:
                raise FabError("the file is not a readable 3MF with a model")
            rel = path.relative_to(root).as_posix()
            if rel in rows and rows[rel]["kind"] != "model_3mf":
                raise FabError("the file is registered as another kind of asset")
        except FabError as exc:
            raise FabError(f"--path {number}: {exc}") from None
        chosen[rel] = path

    marked = []
    with fab_db.write_group(conn):
        for rel, path in chosen.items():
            row = rows.get(rel)
            if row is None:
                asset_id = add_asset(conn, a.design, "model_3mf", path, approved=True)
            else:
                asset_id = row["id"]
                new = {"sha256": _sha256(path), "approved": 1}
                changes = {k: v for k, v in new.items() if row[k] != v}
                if changes:
                    fab_db.write(conn, "asset", "update", changes, asset_id)
            marked.append({"asset_id": asset_id, "path": rel})
        for rel, row in rows.items():
            if row["kind"] == "model_3mf" and row["approved"] and rel not in chosen:
                fab_db.write(conn, "asset", "update", {"approved": 0}, row["id"])
    return {"design_id": a.design, "final": marked}


def _files_state(conn, design_id: str) -> dict:
    design = _files_design(conn, design_id)
    if design is None:
        return {"design_id": design_id, "title": None, "license": None, "links": [], "final": [],
                "candidates": [], "missing": ["design"], "ready": False, "sell": None}
    links = [dict(r) for r in conn.execute(
        "SELECT url, label, role FROM design_link WHERE design_id=? ORDER BY id", (design_id,))]
    if design["source_url"]:
        links.insert(0, {"url": design["source_url"], "label": "Original", "role": "original"})
    models = _model_assets(conn, design_id)
    final = [r for r in models if r["approved"]]
    faults = {_asset_fault(r) for r in final} if final else {"final model"}
    missing = [value for value in ("final model", "print settings") if value in faults]
    if not _has_photo(conn, design_id):
        missing.append("photo")
    return {"design_id": design_id, "title": design["title"], "license": design["license"],
            "links": links, "final": _listed_assets(final),
            "candidates": _listed_assets([r for r in models if not r["approved"]]),
            "missing": missing, "ready": not missing, "sell": fab_sell.summary(conn, design)}


def _write_result(raw: str, result: dict) -> None:
    """Create the result file, private to the owner. An existing file or link is never written."""
    refusal = "--out must be an absolute .json path that does not exist, in an existing folder"
    path = Path(raw)
    if not path.is_absolute() or path.suffix != ".json":
        raise FabError(refusal)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except (OSError, ValueError):
        raise FabError(refusal) from None
    with open(handle, "w", encoding="utf-8") as out:
        json.dump(result, out)


def cmd_files_show(conn, a) -> dict:
    result = {"schema": "cta.fabrication.files", "schema_version": 1,
              "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "designs": [_files_state(conn, d) for d in dict.fromkeys(a.design)]}
    if a.out is not None:
        _write_result(a.out, result)
    return result


def cmd_files_find(conn, a) -> dict:
    if not a.stdin_json:
        raise FabError("--stdin-json is required (key words)")
    words = _plain_text("--stdin-json: words", _files_stdin(a, "words"), 200).casefold().split()
    if not words:
        raise FabError("--stdin-json: words must hold at least one word")
    found = []
    for row in conn.execute(
            "SELECT d.design_id, d.title, COUNT(a.id) AS final FROM design d "
            "LEFT JOIN asset a ON a.design_id = d.design_id AND a.kind = 'model_3mf' "
            "AND a.approved = 1 GROUP BY d.id ORDER BY d.id"):
        text = f"{row['title']} {row['design_id']}".casefold()
        if all(word in text for word in words):
            found.append(dict(row))
    return {"designs": found}


def cmd_files_open(conn, a) -> dict:
    """Open one final file in Bambu Studio, or list them to choose from. Writes nothing."""
    _known_design(conn, a.design)
    models = _model_assets(conn, a.design)
    if a.asset is None:
        final = [r for r in models if r["approved"]]
        if len(final) != 1:
            return {"opened": None, "choose": _listed_assets(final)}
        row = final[0]
    else:
        row = next((r for r in models if str(r["id"]) == a.asset), None)
        if row is None:
            raise FabError("--asset: no 3MF of this design has that id")
    path = _workspace_3mf(row["path"])
    try:
        fab_slice.read_project(path)
    except _UNREADABLE:
        raise FabError("the file is damaged or unsafe, so it was not opened") from None
    _open_in_bambu(path)
    return {"opened": str(path)}


# ------------------------------------------------------------------ job links, undo, export

def cmd_job_link(conn, a) -> dict:
    _design_row(conn, a.design)
    found = fab_db.resolve("job", a.job)
    if found is not True and not a.unverified:
        why = "there is no inventory database" if found is None else "the inventory has no such job"
        raise FabError(f"cannot verify job {a.job!r}: {why}; pass --unverified to link it anyway")
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM design_job WHERE design_id=?",
                       (a.design,)).fetchone()[0]
    row_id = fab_db.write(conn, "design_job", "insert", {
        "design_id": a.design, "job_label": a.job, "role": a.role, "seq": seq,
        "unverified": 0 if found is True else 1})
    return {"job": dict(conn.execute("SELECT * FROM design_job WHERE id=?", (row_id,)).fetchone())}


def _design_name(design_id: str) -> str:
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", design_id)


def _unsafe(value: str) -> str | None:
    """Why a label or path cannot go into a single-quoted shell value, or None when it can."""
    if "'" in value:
        return "contains a single quote"
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return "contains a control character"
    return None


def cmd_job_candidates(conn, a) -> dict:
    """Inventory print jobs that look like prints of the design (read only)."""
    _design_row(conn, a.design)
    inv = fab_db.inventory_ro()
    if inv is None:
        return {"design_id": a.design, "candidates": [], "rejected": [], "inventory": False}
    name, day = _design_name(a.design).lower(), a.design[:10]
    linked = {r[0] for r in conn.execute("SELECT job_label FROM design_job WHERE design_id=?", (a.design,))}
    try:
        rows = inv.execute("SELECT label, project_ref, file_ref, status, started_at, finished_at "
                           "FROM print_job ORDER BY id").fetchall()
    finally:
        inv.close()
    out, rejected = [], []
    for r in rows:
        if r["status"] in ("printing", "cancelled") or r["label"] in linked:
            continue
        file_ref = r["file_ref"] or ""
        hay = [(r[k] or "").lower() for k in ("label", "project_ref", "file_ref")]
        if not (any(name in h for h in hay) or a.design.lower() in file_ref.lower()):
            continue
        stamp = r["finished_at"] or r["started_at"]
        date = stamp[:10] if stamp else None
        if date is not None and date < day:
            continue
        why = _unsafe(r["label"])
        if why:
            rejected.append({"label": r["label"], "reason": why})
            continue
        label = r["label"].lower()
        role = ("prototype" if "prototype" in label
                else "test" if "test" in label or r["status"] == "failed" else "final")
        out.append({"label": r["label"], "date": date, "status": r["status"], "role": role,
                    "file_ref": r["file_ref"]})
    return {"design_id": a.design, "candidates": out, "rejected": rejected, "inventory": True}


def cmd_undo(conn, a) -> dict:
    return {"undone": fab_db.undo(conn)}


def _csv_cell(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str) and value.startswith(CSV_FORMULA_START):
        return "'" + value  # a spreadsheet would run it as a formula
    return value


def cmd_export(conn, a) -> str:
    cur = conn.execute(_EXPORT_SQL[a.table])
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([d[0] for d in cur.description])
    for row in cur:
        writer.writerow([_csv_cell(v) for v in row])
    return buf.getvalue()


# ------------------------------------------------------------------ knowledge: issues, experiments

# option name -> column, per table
ISSUE_COLS = {"title": "title", "symptom": "symptom", "observed": "observed", "inferred": "inferred",
              "printer": "printer", "design": "design_id", "status": "status", "source_ref": "source_ref"}
ISSUE_UPDATE_COLS = {"status": "status", "observed": "observed", "inferred": "inferred",
                     "resolution_lesson": "resolution_lesson", "closed_on": "closed_on"}
EXPERIMENT_COLS = {"variable": "variable", "issue": "issue_id", "design": "design_id",
                   "before": "before_value", "after": "after_value", "expected": "expected",
                   "observed": "observed", "verdict": "verdict", "job": "job_label", "lesson": "lesson_id"}
EXPERIMENT_UPDATE_COLS = {"observed": "observed", "verdict": "verdict", "job": "job_label",
                          "lesson": "lesson_id"}
INT_OPTIONS = {"issue", "lesson", "resolution_lesson"}
REF_OPTIONS = {"printer", "filament", "evidence_job", "job", "issue", "lesson", "resolution_lesson", "design"}
REF_KINDS = {"printer": "printer", "filament": "filament", "evidence_job": "job", "job": "job"}

# Fixed statements with named parameters; recall binds every value, none is spliced in.
_RECALL_SQL = {
    "issue": "SELECT * FROM issue WHERE (:printer IS NULL OR printer IS NULL OR printer = :printer COLLATE NOCASE) "
             "AND (:design IS NULL OR design_id IS NULL OR design_id = :design) "
             "AND (:pat IS NULL OR title LIKE :pat ESCAPE '\\' OR symptom LIKE :pat ESCAPE '\\' "
             "OR observed LIKE :pat ESCAPE '\\' OR inferred LIKE :pat ESCAPE '\\') ORDER BY id",
    "experiment": "SELECT * FROM experiment WHERE (:design IS NULL OR design_id IS NULL OR design_id = :design) "
                  "AND (:pat IS NULL OR variable LIKE :pat ESCAPE '\\' OR before_value LIKE :pat ESCAPE '\\' "
                  "OR after_value LIKE :pat ESCAPE '\\' OR expected LIKE :pat ESCAPE '\\' "
                  "OR observed LIKE :pat ESCAPE '\\') ORDER BY id",
}

_DANGLING_COLUMNS = {
    "fact": (("evidence_job", "job"),),
    "issue": (("printer", "printer"),),
    "experiment": (("job_label", "job"),),
}
_ROW_SQL = {t: "SELECT * FROM " + fab_db._quote(t) + " WHERE id=?" for t in fab_db.TABLES}


def _coerce(name: str, value):
    if value is None:
        return None
    if name == "nozzle":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise FabError(f"--nozzle must be a number, not {value!r}") from None
    if name in INT_OPTIONS:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise FabError(f"--{name.replace('_', '-')} must be a whole number, not {value!r}") from None
    return value


def _collect(a, cols: dict) -> dict:
    """Column -> value for every option the caller gave."""
    values = {}
    for opt, col in cols.items():
        value = getattr(a, opt, None)
        if value is None:
            continue
        if value == "" and opt in REF_OPTIONS:
            values[col] = None  # an empty reference clears it; never store ""
        else:
            values[col] = _coerce(opt, value)
    return values


def _check_refs(a, cols: dict, allow_unverified: bool) -> int:
    """Check each printer, filament and job against the inventory; return 1 if any went unverified."""
    flagged = 0
    for opt, kind in REF_KINDS.items():
        value = getattr(a, opt, None) if opt in cols else None
        if value in (None, ""):
            continue
        found = fab_db.resolve(kind, value)
        if found is True:
            continue
        if not (allow_unverified and a.unverified):
            why = "there is no inventory database" if found is None else f"the inventory has no such {kind}"
            hint = "; pass --unverified to store it anyway" if allow_unverified else ""
            raise FabError(f"cannot verify {kind} {value!r}: {why}{hint}")
        flagged = 1
    return flagged


def _add(conn, a, table: str, cols: dict, required: tuple, *, unverified: bool = True,
         one_of: tuple = (), defaults: dict | None = None, prepare=None) -> dict:
    read_stdin_json(a, set(cols) | ({"unverified"} if unverified else set()))
    if unverified:
        flag = getattr(a, "unverified", None)
        if flag is not None and (isinstance(flag, bool) or (isinstance(flag, int) and flag in (0, 1))):
            a.unverified = bool(flag)
        elif flag is not None:
            raise FabError("--stdin-json: 'unverified' must be true, false, 1 or 0")
    _need(a, *required)
    if one_of and all(getattr(a, o, None) in (None, "") for o in one_of):
        raise FabError("needs " + " or ".join("--" + o for o in one_of))
    extra = prepare(a) if prepare else 0
    values = dict(defaults or {})
    values.update(_collect(a, cols))
    if unverified:
        values["unverified"] = _check_refs(a, cols, True) or extra
    else:
        _check_refs(a, cols, False)
    row_id = fab_db.write(conn, table, "insert", values)
    return dict(conn.execute(_ROW_SQL[table], (row_id,)).fetchone())


def _update(conn, a, table: str, cols: dict) -> dict:
    read_stdin_json(a, set(cols))
    values = _collect(a, cols)
    if not values:
        raise FabError("nothing to update")
    _check_refs(a, cols, False)
    fab_db.write(conn, table, "update", values, a.id)
    return dict(conn.execute(_ROW_SQL[table], (a.id,)).fetchone())


def _supersede(conn, a, table: str) -> dict:
    a.by = _coerce("lesson", a.by)
    if a.by is None:
        raise FabError("--by is required")
    if a.id == a.by:
        raise FabError("a row cannot supersede itself")
    for row_id in (a.id, a.by):
        if conn.execute(_ROW_SQL[table], (row_id,)).fetchone() is None:
            raise FabError(f"no {table} {row_id}")
    seen, cursor = set(), a.by
    while cursor is not None and cursor not in seen:
        if cursor == a.id:
            raise FabError(f"{table} {a.by} is already superseded by {table} {a.id}: that would make a cycle")
        seen.add(cursor)
        nxt = conn.execute(_ROW_SQL[table], (cursor,)).fetchone()
        cursor = nxt["superseded_by"] if nxt is not None else None
    fab_db.write(conn, table, "update", {"superseded_by": a.by}, a.id)
    return {table: dict(conn.execute(_ROW_SQL[table], (a.id,)).fetchone())}


def cmd_issue_add(conn, a) -> dict:
    return {"issue": _add(conn, a, "issue", ISSUE_COLS, ("title", "symptom"),
                          defaults={"opened_on": datetime.now().date().isoformat()})}


def cmd_issue_update(conn, a) -> dict:
    return {"issue": _update(conn, a, "issue", ISSUE_UPDATE_COLS)}


def cmd_experiment_add(conn, a) -> dict:
    return {"experiment": _add(conn, a, "experiment", EXPERIMENT_COLS, ("variable",), unverified=False,
                               one_of=("issue", "design"))}


def cmd_experiment_update(conn, a) -> dict:
    return {"experiment": _update(conn, a, "experiment", EXPERIMENT_UPDATE_COLS)}


# ------------------------------------------------------------------ facts and terms

MATURITY = ("observation", "hypothesis", "correlation", "validated", "best_practice")
FACT_ORIGINS = ("manufacturer", "personal_test", "community", "chat", "kb_migration")
CONDITION_KEYS = ("printer", "toolheads", "nozzle_mm", "material", "filament", "shared_nozzle",
                  "technique", "job", "assembly")
PARAM_UNITS = ("mm", "deg", "count")
PARAM_NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SLUG_MAX = 40
FACT_KINDS = ("setting", "lesson", "parameter")
# input name -> column; `fact add` and `fact update` take these and nothing else
FACT_FIELDS = {"name": "name", "topic": "topic", "statement": "statement", "config_key": "config_key",
               "value": "value", "unit": "unit", "tab": "tab", "section": "section",
               "when_set": "when_set", "relative_to": "relative_to", "relation": "relation",
               "origin": "origin", "checked_on": "checked_on", "source_ref": "source_ref",
               "design": "design_id", "notes": "notes", "evidence_text": "evidence_text",
               "evidence_job": "evidence_job"}
FACT_ADD_KEYS = {"kind", "maturity", "unverified", "conditions"} | set(FACT_FIELDS)
FACT_UPDATE_KEYS = {"unverified", "conditions"} | set(FACT_FIELDS)
_FACT_TEXT_LIMIT = {"name": 200, "config_key": 80, "value": 200, "unit": 40, "tab": 80, "section": 80,
                    "relative_to": 80, "source_ref": 500, "design": 100, "evidence_job": 200,
                    "checked_on": 10, "when_set": 20, "relation": 20, "origin": 30}
_FACT_LONG_TEXT = {"topic": 200, "statement": 4000, "notes": 4000, "evidence_text": 4000}
TERM_KEYS = {"config_key", "label", "tab", "section", "confirmed_by", "notes"}
REVIEW_KEYS = {"id", "config_key", "conditions", "technique", "label", "tab", "section"}

# Fixed statement, every value bound; no column or operator comes from input.
_FACT_LIST_SQL = (
    "SELECT f.id FROM fact f WHERE (:kind IS NULL OR f.kind = :kind) "
    "AND (:printer IS NULL "
    "OR NOT EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.key = 'printer') "
    "OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.key = 'printer' "
    "AND c.value = :printer COLLATE NOCASE)) "
    "AND (:nozzle IS NULL "
    "OR NOT EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.key = 'nozzle_mm') "
    "OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.key = 'nozzle_mm' "
    "AND CAST(c.value AS REAL) = :nozzle)) "
    "AND (:material IS NULL "
    "OR (:role IS NULL AND NOT EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'material')) "
    "OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'material' AND c.value = :material COLLATE NOCASE AND (:role IS NULL OR c.role = :role))) "
    "AND (:filament IS NULL "
    "OR NOT EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.key = 'filament') "
    "OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'filament' AND c.value = :filament COLLATE NOCASE AND (:role IS NULL OR c.role = :role))) "
    "AND (:role IS NULL OR :material IS NOT NULL OR :filament IS NOT NULL "
    "OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id AND c.role = :role)) "
    "AND (:technique IS NULL OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'technique' AND c.value = :technique COLLATE NOCASE)) "
    "AND (:topic IS NULL OR f.topic = :topic COLLATE NOCASE) "
    "AND (:design IS NULL OR f.design_id IS NULL OR f.design_id = :design) "
    "AND (:maturity IS NULL OR f.maturity = :maturity) "
    "AND (:assembly IS NULL OR EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'assembly' AND c.value = :assembly)) "
    "AND (:needs_review IS NULL OR f.needs_review = :needs_review) "
    "AND (:superseded OR f.superseded_by IS NULL) "
    "AND (:pat IS NULL OR f.topic LIKE :pat ESCAPE '\\' OR f.statement LIKE :pat ESCAPE '\\' "
    "OR f.name LIKE :pat ESCAPE '\\' OR f.config_key LIKE :pat ESCAPE '\\' OR f.value LIKE :pat ESCAPE '\\' "
    "OR f.tab LIKE :pat ESCAPE '\\' OR f.section LIKE :pat ESCAPE '\\' OR f.label LIKE :pat ESCAPE '\\' "
    "OR f.evidence_text LIKE :pat ESCAPE '\\' OR f.notes LIKE :pat ESCAPE '\\') ORDER BY f.id")


def _printer_name(text) -> str | None:
    """A printer's name for its name or its Bambu model (P2S, H3C), or None."""
    low = str(text).strip().lower()
    for name, spec in fab_slice.PRINTERS.items():
        if low in (name.lower(), spec["preset"].lower()):
            return name
    return None


def _fact_text(opt: str, value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise FabError(f"{opt} must be text")
    if isinstance(value, (int, float)):
        value = str(value)
    if opt in _FACT_TEXT_LIMIT:
        return _plain_text(opt, value, _FACT_TEXT_LIMIT[opt])
    if not isinstance(value, str) or len(value) > _FACT_LONG_TEXT[opt]:
        raise FabError(f"{opt} must be text of at most {_FACT_LONG_TEXT[opt]} characters")
    return value


def _stdin_object(a, allowed: set[str]) -> dict:
    """The one JSON object on stdin when `--stdin-json` is set. An unknown key is refused by name."""
    if not getattr(a, "stdin_json", False):
        return {}
    try:
        data = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise FabError("--stdin-json: expected one JSON object")
    for key, value in data.items():
        if key not in allowed:
            raise FabError(f"--stdin-json: unknown key {key!r}")
        if getattr(a, key, None) is not None:
            raise FabError(f"--stdin-json: {key!r} is also given on the command line")
        if key != "conditions" and value is not None and not isinstance(value, (str, int, float, bool)):
            raise FabError(f"--stdin-json: {key!r} must be text, a number or a boolean")
    return data


def _fact_input(a, allowed: set[str]) -> dict:
    data = {k: getattr(a, k) for k in allowed if getattr(a, k, None) is not None}
    data.update(_stdin_object(a, allowed))
    flag = data.get("unverified")
    if flag is not None:
        if isinstance(flag, bool) or (isinstance(flag, int) and flag in (0, 1)):
            data["unverified"] = bool(flag)
        else:
            raise FabError("--stdin-json: 'unverified' must be true, false, 1 or 0")
    return data


def _clean_conditions(raw) -> list[tuple]:
    """(key, role, value) for each condition; a bad one is refused by name."""
    if not isinstance(raw, list):
        raise FabError("conditions must be a list of {key, role, value}")
    out: list[tuple] = []
    for cond in raw:
        if (not isinstance(cond, dict) or set(cond) - {"key", "role", "value"}
                or "key" not in cond or "value" not in cond):
            raise FabError("each condition needs key and value, and may carry role")
        key, role, value = cond["key"], cond.get("role") or None, cond["value"]
        if key not in CONDITION_KEYS:
            raise FabError(f"unknown condition key {key!r}; allowed: " + ", ".join(CONDITION_KEYS))
        if key == "assembly" and role is not None:
            raise FabError("an assembly condition takes no role")
        if role is not None and (key not in ("material", "filament") or role not in fab_slice.ROLES):
            raise FabError(f"role {role!r} is not allowed here; material and filament take: "
                           + ", ".join(fab_slice.ROLES))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        value = _plain_text(f"condition {key}", value, 80)
        if key == "printer":
            name = _printer_name(value)
            if name is None:
                raise FabError(f"unknown printer {value!r}; allowed: " + ", ".join(fab_slice.PRINTERS))
            value = name
        elif key == "assembly":
            if len(value) > SLUG_MAX or not SLUG_RE.fullmatch(value):
                raise FabError(f"assembly must be a slug of at most {SLUG_MAX} characters, not {value!r}")
        elif key == "toolheads":
            if value not in ("one", "per_slot"):
                raise FabError("toolheads must be one or per_slot")
        elif key == "nozzle_mm":
            try:
                number = float(value)
            except ValueError:
                number = float("nan")
            if not math.isfinite(number) or number <= 0:
                raise FabError(f"nozzle_mm must be a positive number, not {value!r}")
            value = f"{number:g}"
        elif key == "job" and value not in fab_slice.CONDITION_TOKENS:
            raise FabError(f"unknown job token {value!r}; allowed: "
                           + ", ".join(sorted(fab_slice.CONDITION_TOKENS)))
        item = (key, role, value)
        if item not in out:
            out.append(item)
    return out


def _term_known(conn, config_key) -> bool:
    return conn.execute("SELECT 1 FROM term WHERE config_key=?", (config_key,)).fetchone() is not None


def _check_setting(row: dict) -> int:
    """Refuse a row that can never be used; return 1 when its key is not a process key.

    A forbidden key is refused for every kind of fact and every write.
    """
    for key in (row.get("config_key"), row.get("relative_to")):
        if key is not None and fab_slice.FORBIDDEN_KEY(key):
            raise FabError("refused: forbidden key")
    if row.get("kind") != "setting":
        return 0
    if (row.get("relative_to") is None) != (row.get("relation") is None):
        raise FabError("relation (offset or factor) and relative_to go together")
    problem = fab_slice._text_problem(row)
    if problem == "not a process key":
        return 1
    if problem == "not a job field":
        raise FabError(f"{row['config_key']!r} is not a job field; allowed: "
                       + ", ".join(sorted(fab_slice.JOB_FIELDS)))
    if problem:
        raise FabError(f"refused: {problem}")
    return 0


def _unconfirmed(conn, row: dict, key_problem: int) -> bool:
    return row.get("kind") == "setting" and (
        bool(key_problem) or (row.get("tab") != "Job" and not _term_known(conn, row.get("config_key"))))


def _fact_columns(data: dict, *, clear: bool) -> dict:
    values = {}
    for opt, col in FACT_FIELDS.items():
        if opt not in data:
            continue
        text = _fact_text(opt, data[opt])
        if text is None and not clear:
            continue
        values[col] = text
    if values.get("origin") not in (None, *FACT_ORIGINS):
        raise FabError("origin must be one of: " + ", ".join(FACT_ORIGINS))
    if values.get("when_set") not in (None, "before_slice", "preview", "send"):
        raise FabError("when_set must be before_slice, preview or send")
    if values.get("relation") not in (None, "offset", "factor"):
        raise FabError("relation must be offset or factor")
    if values.get("checked_on") is not None:
        try:
            date.fromisoformat(values["checked_on"])
        except ValueError:
            raise FabError("checked_on must be a date as YYYY-MM-DD") from None
    return values


def _fact_unverified(values: dict, data: dict) -> int:
    ns = argparse.Namespace(evidence_job=values.get("evidence_job"), unverified=data.get("unverified"))
    return _check_refs(ns, {"evidence_job": "evidence_job"}, True)


def _fact_view(conn, fact_id: int) -> dict:
    row = conn.execute("SELECT * FROM fact WHERE id=?", (fact_id,)).fetchone()
    if row is None:
        raise FabError(f"no fact {fact_id}")
    out = dict(row)
    out["conditions"] = [dict(c) for c in conn.execute(
        "SELECT key, role, value FROM fact_condition WHERE fact_id=? ORDER BY id", (fact_id,))]
    counts = dict(conn.execute(
        "SELECT direction, COUNT(*) FROM evidence WHERE fact_id=? GROUP BY direction", (fact_id,)).fetchall())
    out["evidence"] = {"supports": counts.get("supports", 0), "contradicts": counts.get("contradicts", 0)}
    term = (conn.execute("SELECT label FROM term WHERE config_key=?", (out["config_key"],)).fetchone()
            if out["config_key"] else None)
    out["label"] = term["label"] if term else out["label"]
    return out


def _put_conditions(conn, fact_id: int, conds: list[tuple]) -> None:
    for key, role, value in conds:
        fab_db.write(conn, "fact_condition", "insert",
                     {"fact_id": fact_id, "key": key, "role": role, "value": value})


def _replace_conditions(conn, fact_id: int, conds: list[tuple]) -> None:
    for row in conn.execute("SELECT id FROM fact_condition WHERE fact_id=? ORDER BY id",
                            (fact_id,)).fetchall():
        fab_db.write(conn, "fact_condition", "delete", {}, row["id"])
    _put_conditions(conn, fact_id, conds)


def _check_parameter(values: dict, conds: list[tuple]) -> None:
    """A parameter is a named number for one assembly; the slicer never reads it."""
    if not PARAM_NAME_RE.fullmatch(values["config_key"]):
        raise FabError("a parameter name is lowercase letters, digits and underscores, "
                       "starting with a letter")
    if values["unit"] not in PARAM_UNITS:
        raise FabError("unit must be one of: " + ", ".join(PARAM_UNITS))
    try:
        number = float(values["value"])
    except ValueError:
        number = float("nan")
    if not math.isfinite(number):
        raise FabError(f"a parameter value must be a finite number, not {values['value']!r}")
    if sum(1 for c in conds if c[0] == "assembly") != 1:
        raise FabError("a parameter needs exactly one assembly condition")


def _fact_add(conn, data: dict) -> dict:
    kind = data.get("kind")
    if kind not in FACT_KINDS:
        raise FabError("kind must be setting, lesson or parameter")
    need = {"setting": ("config_key", "value"), "lesson": ("topic", "statement"),
            "parameter": ("config_key", "value", "unit")}[kind]
    missing = [n for n in need if data.get(n) in (None, "")]
    if missing:
        raise FabError(f"{missing[0]} is required for a {kind}")
    maturity = data.get("maturity", "observation")
    if maturity not in ("observation", "hypothesis"):
        raise FabError("maturity can only start as observation or hypothesis; promotion is a separate step")
    values = _fact_columns(data, clear=False)
    values.update({"kind": kind, "maturity": maturity, "level_changed_at": fab_db._now()})
    conds = _clean_conditions(data["conditions"]) if "conditions" in data else []
    if kind == "parameter":
        _check_parameter(values, conds)
    problem = _check_setting(values)
    unconfirmed = _unconfirmed(conn, values, problem)
    values["needs_review"] = 1 if unconfirmed else 0
    values["unverified"] = _fact_unverified(values, data)
    with fab_db.write_group(conn):
        fact_id = fab_db.write(conn, "fact", "insert", values)
        _put_conditions(conn, fact_id, conds)
    out = {"fact": _fact_view(conn, fact_id)}
    if unconfirmed:
        out["term"] = out["fact"]["term"] = "unconfirmed"
    return out


def cmd_fact_add(conn, a) -> dict:
    return _fact_add(conn, _fact_input(a, FACT_ADD_KEYS))


def cmd_fact_update(conn, a) -> dict:
    return _fact_update(conn, a.id, _fact_input(a, FACT_UPDATE_KEYS))


def _fact_update(conn, fact_id: int, data: dict) -> dict:
    row = conn.execute("SELECT * FROM fact WHERE id=?", (fact_id,)).fetchone()
    if row is None:
        raise FabError(f"no fact {fact_id}")
    values = _fact_columns(data, clear=True)
    if "unverified" in data:
        values["unverified"] = int(data["unverified"])
    if not values and "conditions" not in data:
        raise FabError("nothing to update")
    merged = {**dict(row), **values}
    problem = _check_setting(merged)
    if ("config_key" in values and values["config_key"] != row["config_key"]
            and _unconfirmed(conn, merged, problem)):
        values["needs_review"] = 1  # a new key is judged again; only `fact review --apply` clears it
    if "evidence_job" in values:
        values["unverified"] = _fact_unverified(values, data) or values.get("unverified", row["unverified"])
    conds = _clean_conditions(data["conditions"]) if "conditions" in data else None
    with fab_db.write_group(conn):
        if values:
            fab_db.write(conn, "fact", "update", values, fact_id)
        if conds is not None:
            _replace_conditions(conn, fact_id, conds)
    return {"fact": _fact_view(conn, fact_id)}


def cmd_fact_show(conn, a) -> dict:
    return {"fact": _fact_view(conn, a.id)}


def cmd_fact_supersede(conn, a) -> dict:
    _supersede(conn, a, "fact")
    return {"fact": _fact_view(conn, a.id)}


def cmd_fact_demote(conn, a) -> dict:
    if a.to not in MATURITY:
        raise FabError("--to must be one of: " + ", ".join(MATURITY))
    if not a.note:
        raise FabError("--note is required")
    note = _plain_text("--note", a.note, 500)
    row = conn.execute("SELECT maturity, notes FROM fact WHERE id=?", (a.id,)).fetchone()
    if row is None:
        raise FabError(f"no fact {a.id}")
    if MATURITY.index(a.to) >= MATURITY.index(row["maturity"]):
        raise FabError(f"{a.to} is not lower than {row['maturity']}: "
                       "a fact can only be demoted to a lower level")
    notes = f"{row['notes']}; {note}" if row["notes"] else note
    fab_db.write(conn, "fact", "update", {"maturity": a.to, "level_changed_at": fab_db._now(),
                                          "notes": notes}, a.id)
    return {"fact": _fact_view(conn, a.id)}


def _fact_params(a) -> dict:
    printer = getattr(a, "printer", None)
    if printer is not None:
        printer = _printer_name(printer) or printer
    role = getattr(a, "role", None)
    if role is not None and role not in fab_slice.ROLES:
        raise FabError("--role must be one of: " + ", ".join(fab_slice.ROLES))
    maturity = getattr(a, "maturity", None)
    if maturity is not None and maturity not in MATURITY:
        raise FabError("--maturity must be one of: " + ", ".join(MATURITY))
    kind = getattr(a, "kind", None)
    if kind is not None and kind not in FACT_KINDS:
        raise FabError("--kind must be one of: " + ", ".join(FACT_KINDS))
    assembly = getattr(a, "assembly", None)
    if assembly is not None and (len(assembly) > SLUG_MAX or not SLUG_RE.fullmatch(assembly)):
        raise FabError("--assembly must be a slug")
    return {"kind": kind, "assembly": assembly, "printer": printer, "nozzle": _coerce("nozzle", getattr(a, "nozzle", None)),
            "material": getattr(a, "material", None), "filament": getattr(a, "filament", None),
            "role": role, "technique": getattr(a, "technique", None), "topic": getattr(a, "topic", None),
            "design": getattr(a, "design", None), "maturity": maturity,
            "needs_review": 1 if getattr(a, "needs_review", None) else None,
            "superseded": 1 if getattr(a, "include_superseded", None) else 0,
            "pat": _like(getattr(a, "text", None))}


def _fact_list_rows(conn, a) -> list[dict]:
    ids = [r["id"] for r in conn.execute(_FACT_LIST_SQL, _fact_params(a)).fetchall()]
    return [_fact_view(conn, i) for i in ids]


def _condition_holds(cond: dict, ctx: dict) -> bool:
    want = ctx.get(cond["key"])
    if want is None:
        return False
    if cond["key"] == "nozzle_mm":
        try:
            return float(cond["value"]) == want
        except ValueError:
            return False
    return str(cond["value"]).casefold() == str(want).casefold()


def parameter_values(conn, slug: str, printer: str | None, material: str | None,
                     nozzle_mm: float | None) -> dict[str, dict]:
    """The winning value of each parameter of an assembly for this printer, material and nozzle."""
    printer = (_printer_name(printer) or printer) if printer is not None else None
    ctx = {"assembly": slug, "printer": printer, "material": material, "nozzle_mm": nozzle_mm}
    facts = [dict(r) for r in conn.execute(
        "SELECT * FROM fact WHERE kind = 'parameter' AND superseded_by IS NULL ORDER BY id")]
    conds = _grouped(conn.execute("SELECT * FROM fact_condition ORDER BY id"), "fact_id")
    groups: dict[str, list[dict]] = {}
    for row in facts:
        mine = conds.get(row["id"], [])
        if (any(c["key"] == "assembly" and c["value"] == slug for c in mine)
                and all(_condition_holds(c, ctx) for c in mine)):
            groups.setdefault(row["config_key"], []).append(row)
    out = {}
    for name, rows in groups.items():
        try:
            won = fab_slice.winners(rows, conds)[name]
        except fab_slice.FactConflict as exc:
            ids = re.findall(r"#(\d+)", str(exc))
            raise FabError(f"parameter {name}: facts " + " and ".join(ids) + " disagree") from None
        jobs = conn.execute("SELECT COUNT(*) FROM evidence WHERE fact_id = ? AND direction = 'supports'",
                            (won["id"],)).fetchone()[0]
        out[name] = {"value": won["value"], "fact": won["id"], "maturity": won["maturity"],
                     "jobs": jobs}
    return out


def cmd_fact_list(conn, a) -> dict:
    return {"facts": _fact_list_rows(conn, a)}


def cmd_fact_review(conn, a) -> dict:
    if not a.apply:
        a.needs_review = True
        a.include_superseded = True
        return {"facts": _fact_list_rows(conn, a)}
    if not a.stdin_json:
        raise FabError("--apply needs --stdin-json")
    try:
        items = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise FabError("--stdin-json: expected a list of objects")
    with fab_db.write_group(conn):
        done = [_review_one(conn, item) for item in items]
    return {"facts": [_fact_view(conn, i) for i in done]}


def _review_one(conn, item: dict) -> int:
    for key, value in item.items():
        if key not in REVIEW_KEYS:
            raise FabError(f"--stdin-json: unknown key {key!r}")
        if key != "conditions" and value is not None and not isinstance(value, (str, int)):
            raise FabError(f"--stdin-json: {key!r} must be text or a number")
    fact_id = item.get("id")
    row = (conn.execute("SELECT * FROM fact WHERE id=?", (fact_id,)).fetchone()
           if isinstance(fact_id, int) and not isinstance(fact_id, bool) else None)
    if row is None:
        raise FabError(f"no fact {fact_id!r}")
    if not row["needs_review"]:
        raise FabError(f"fact {fact_id} is not waiting for review")
    values = {opt: _fact_text(opt, item[opt]) for opt in ("config_key", "tab", "section")
              if item.get(opt) is not None}
    label = _plain_text("label", item["label"], 80) if item.get("label") is not None else None
    merged = {**dict(row), **values}
    if _check_setting(merged):
        raise FabError(f"{merged['config_key']!r} is not a process key: the flag stays until it is")
    conds = _clean_conditions(item["conditions"]) if "conditions" in item else None
    if item.get("technique") is not None:
        name = _plain_text("technique", item["technique"], 80)
        if conn.execute("SELECT 1 FROM technique WHERE name=?", (name,)).fetchone() is None:
            raise FabError(f"no technique named {name!r}")
        if conds is None:
            conds = [(c["key"], c["role"], c["value"]) for c in conn.execute(
                "SELECT key, role, value FROM fact_condition WHERE fact_id=? ORDER BY id", (fact_id,))]
        conds = conds + [("technique", None, name)]
    key = merged["config_key"]
    existing = conn.execute("SELECT * FROM term WHERE config_key=?", (key,)).fetchone() if key else None
    if label is not None or "tab" in values or "section" in values:
        if not key:
            raise FabError("a label needs a config_key")
        if label is None and existing is None:
            raise FabError("a label is needed to write the term")
        _term_upsert(conn, {"config_key": key, "label": label or existing["label"],
                            "tab": merged["tab"], "section": merged["section"], "confirmed_by": "matt"})
    if label is not None:
        values["label"] = label
    values["needs_review"] = 0
    fab_db.write(conn, "fact", "update", values, fact_id)
    if conds is not None:
        _replace_conditions(conn, fact_id, list(dict.fromkeys(conds)))
    return fact_id


def cmd_fact_legacy(conn, a) -> dict:
    row = conn.execute("SELECT id FROM fact WHERE legacy_table=? AND legacy_id=?",
                       (a.table, a.id)).fetchone()
    if row is None:
        raise FabError(f"no fact came from {a.table} {a.id}")
    return {"fact_id": row["id"]}


def _term_upsert(conn, values: dict) -> dict:
    existing = conn.execute("SELECT id FROM term WHERE config_key=?", (values["config_key"],)).fetchone()
    if existing:
        fab_db.write(conn, "term", "update", {k: v for k, v in values.items() if k != "config_key"},
                     existing["id"])
        term_id = existing["id"]
    else:
        term_id = fab_db.write(conn, "term", "insert", values)
    return dict(conn.execute("SELECT * FROM term WHERE id=?", (term_id,)).fetchone())


def cmd_term_add(conn, a) -> dict:
    data = _stdin_object(a, TERM_KEYS)
    if not data:
        raise FabError("term add needs --stdin-json")
    key = data.get("config_key")
    if not isinstance(key, str):
        raise FabError("config_key is required")
    if fab_slice.FORBIDDEN_KEY(key):
        raise FabError("refused: forbidden key")
    if not fab_slice._KEY_RE.fullmatch(key) or len(key) > 80:
        raise FabError(f"{key!r} is not a process key")
    if data.get("confirmed_by") not in ("matt", "source"):
        raise FabError("confirmed_by must be matt or source")
    values = {"config_key": key, "label": _plain_text("label", data.get("label"), 80),
              "confirmed_by": data["confirmed_by"]}
    for opt in ("tab", "section"):
        values[opt] = _plain_text(opt, data[opt], 80) if data.get(opt) is not None else None
    if data.get("notes") is not None:
        values["notes"] = _fact_text("notes", data["notes"])
    return {"term": _term_upsert(conn, values)}


def cmd_term_lookup(conn, a) -> dict:
    rows = conn.execute("SELECT * FROM term WHERE config_key = :t COLLATE NOCASE OR label = :t COLLATE NOCASE "
                        "ORDER BY id", {"t": a.text}).fetchall()
    return {"terms": [dict(r) for r in rows]}


def cmd_term_list(conn, a) -> dict:
    return {"terms": [dict(r) for r in conn.execute("SELECT * FROM term ORDER BY id")]}


# -- techniques

TECHNIQUE_KEYS = {"name", "description", "caveats", "conditions"}


def _technique_view(conn, tid: int) -> dict:
    out = dict(conn.execute("SELECT * FROM technique WHERE id=?", (tid,)).fetchone())
    out["conditions"] = [dict(c) for c in conn.execute(
        "SELECT key, role, value FROM technique_condition WHERE technique_id=? ORDER BY id", (tid,))]
    return out


def cmd_technique_add(conn, a) -> dict:
    data = _stdin_object(a, TECHNIQUE_KEYS)
    name = _plain_text("name", data.get("name"), 80)
    values = {"name": name}
    for key in ("description", "caveats"):
        if data.get(key) is not None:
            if not isinstance(data[key], str) or len(data[key]) > 4000:
                raise FabError(f"{key} must be text of at most 4000 characters")
            values[key] = data[key]
    conds = _clean_conditions(data["conditions"]) if "conditions" in data else []
    if conn.execute("SELECT 1 FROM technique WHERE name=?", (name,)).fetchone():
        raise FabError(f"technique {name!r} already exists")
    with fab_db.write_group(conn):
        tid = fab_db.write(conn, "technique", "insert", values)
        for key, role, value in conds:
            fab_db.write(conn, "technique_condition", "insert",
                         {"technique_id": tid, "key": key, "role": role, "value": value})
    return {"technique": _technique_view(conn, tid)}


# Fixed statement, every value bound.
_TECHNIQUE_FACTS_SQL = (
    "SELECT f.id FROM fact f WHERE f.kind = ? AND f.superseded_by IS NULL "
    "AND EXISTS (SELECT 1 FROM fact_condition c WHERE c.fact_id = f.id "
    "AND c.key = 'technique' AND c.value = ? COLLATE NOCASE) ORDER BY f.id")


def cmd_technique_show(conn, a) -> dict:
    row = conn.execute("SELECT id, name FROM technique WHERE name=? COLLATE NOCASE", (a.name,)).fetchone()
    if row is None:
        raise FabError(f"no technique named {a.name!r}")
    out = _technique_view(conn, row["id"])
    for label, kind in (("settings", "setting"), ("lessons", "lesson")):
        out[label] = [_fact_view(conn, r["id"])
                      for r in conn.execute(_TECHNIQUE_FACTS_SQL, (kind, row["name"])).fetchall()]
    return {"technique": out}


def cmd_technique_list(conn, a) -> dict:
    return {"techniques": [_technique_view(conn, r["id"])
                           for r in conn.execute("SELECT id FROM technique ORDER BY id")]}


# -- the renamed commands: `lesson` and `preset` run the matching `fact` command

ALIAS_ADD_KEYS = {"lesson": ("topic", "statement", "origin", "checked_on", "design", "source_ref",
                             "evidence_job", "printer", "nozzle", "filament", "evidence"),
                  "preset": ("name", "tab", "field", "value", "section", "unit", "origin", "checked_on",
                             "source_ref", "when", "relative_to", "relation", "printer", "nozzle",
                             "filament")}
_ALIAS_RENAMES = {"field": "config_key", "when": "when_set", "evidence": "evidence_text"}
_ALIAS_KIND = {"lesson": "lesson", "preset": "setting"}


def _alias_notice(verb: str, kind: str | None = None) -> None:
    tail = f" --kind {kind}" if kind else ""
    print(json.dumps({"notice": f"renamed: use fact {verb}{tail}"}), file=sys.stderr)


def _alias_add(alias: str):
    keys = set(ALIAS_ADD_KEYS[alias]) | {"unverified", "conditions"}

    def run(conn, a) -> dict:
        _alias_notice("add", _ALIAS_KIND[alias])
        raw = {k: getattr(a, k) for k in keys if getattr(a, k, None) is not None}
        raw.update(_stdin_object(a, keys))
        data = {_ALIAS_RENAMES.get(k, k): v for k, v in raw.items()}
        conds = list(data.pop("conditions", None) or [])
        for opt, key in (("printer", "printer"), ("nozzle", "nozzle_mm"), ("filament", "filament")):
            if data.get(opt) not in (None, ""):
                conds.append({"key": key, "value": data[opt]})
            data.pop(opt, None)
        data["kind"] = _ALIAS_KIND[alias]
        if conds:
            data["conditions"] = conds
        if "unverified" in data:
            flag = data["unverified"]
            if not (isinstance(flag, bool) or (isinstance(flag, int) and flag in (0, 1))):
                raise FabError("--stdin-json: 'unverified' must be true, false, 1 or 0")
            data["unverified"] = bool(flag)
        return _fact_add(conn, data)
    return run


def _alias_list(alias: str):
    def run(conn, a) -> dict:
        _alias_notice("list")
        a.kind = _ALIAS_KIND[alias]
        return cmd_fact_list(conn, a)
    return run


def _alias_supersede(alias: str):
    def run(conn, a) -> dict:
        _alias_notice("supersede")
        return cmd_fact_supersede(conn, a)
    return run


# ------------------------------------------------------------------ lights

LIGHT_FACTS = ("diameter_mm", "length_mm", "battery", "switch", "weight_g", "hanging_point")
LIGHT_COLS = {"name": "name", "model": "model", "diameter_mm": "diameter_mm", "length_mm": "length_mm",
              "battery": "battery", "switch": "switch", "weight_g": "weight_g",
              "hanging_point": "hanging_point", "source_ref": "source_ref", "notes": "notes"}
LIGHT_UPDATE_COLS = {**LIGHT_COLS, "bore_mm": "bore_mm", "bore_job": "bore_job"}
LIGHT_RANGES = {"diameter_mm": (0, 500), "length_mm": (0, 500), "weight_g": (0, 5000), "bore_mm": (0, 100)}


def _light_row(conn, ident) -> dict:
    row = None
    if isinstance(ident, str):
        row = conn.execute("SELECT * FROM light_source WHERE name=?", (ident,)).fetchone()
    if row is None and str(ident).isdigit():
        row = conn.execute(_ROW_SQL["light_source"], (int(ident),)).fetchone()
    if row is None:
        raise FabError(f"no light {ident!r}")
    light = dict(row)
    light["sources"] = json.loads(light["sources_json"])
    return light


def _light_values(a, cols: dict) -> tuple[dict, set]:
    """Column -> value for the options given (numbers range-checked), and the facts named in --measured."""
    values = {}
    for opt, col in cols.items():
        value = getattr(a, opt, None)
        if value is None:
            continue
        if opt in LIGHT_RANGES:
            value = _num(opt, value, *LIGHT_RANGES[opt], lo_open=True)
        elif not isinstance(value, str):
            value = str(value)
        values[col] = value
    raw = getattr(a, "measured", None)
    measured = {m.strip() for m in str(raw).split(",") if m.strip()} if raw is not None else set()
    unknown = sorted(measured - set(LIGHT_FACTS))
    if unknown:
        raise FabError(f"--measured: unknown fact {unknown[0]!r}; use {', '.join(LIGHT_FACTS)}")
    return values, measured


def _light_write(conn, op: str, values: dict, row_id: int | None = None) -> int:
    """fab_db.write, but a duplicate name is a database failure (exit 1), as the brief asks."""
    try:
        return fab_db.write(conn, "light_source", op, values, row_id)
    except FabError as exc:
        if "UNIQUE constraint" in str(exc):
            raise FabDbError(str(exc)) from None
        raise


def cmd_light_add(conn, a) -> dict:
    cols = LIGHT_COLS
    read_stdin_json(a, set(cols) | {"measured"})
    _need(a, "name")
    values, measured = _light_values(a, cols)
    missing = sorted(m for m in measured if m not in values)
    if missing:
        raise FabError(f"--measured names {missing[0]!r}, which was not given")
    values["sources_json"] = json.dumps(
        {f: "measured" if f in measured else "listed" for f in LIGHT_FACTS if f in values},
        separators=(",", ":"))
    row_id = _light_write(conn, "insert", values)
    return {"light": _light_row(conn, row_id)}


def cmd_light_update(conn, a) -> dict:
    read_stdin_json(a, set(LIGHT_UPDATE_COLS) | {"measured"})
    values, measured = _light_values(a, LIGHT_UPDATE_COLS)
    current = _light_row(conn, a.id)
    missing = sorted(m for m in measured if m not in values and current[m] is None)
    if missing:
        raise FabError(f"--measured names {missing[0]!r}, which has no value")
    sources = dict(current["sources"])
    for fact in LIGHT_FACTS:
        if fact in values or fact in measured:
            sources[fact] = "measured" if fact in measured else "listed"
    values["sources_json"] = json.dumps(sources, separators=(",", ":"))
    _light_write(conn, "update", values, a.id)
    return {"light": _light_row(conn, a.id)}


def cmd_light_list(conn, a) -> dict:
    ids = [r["id"] for r in conn.execute("SELECT id FROM light_source ORDER BY id")]
    return {"lights": [_light_row(conn, i) for i in ids]}


def cmd_light_show(conn, a) -> dict:
    return {"light": _light_row(conn, a.ref)}


def _like(text: str | None) -> str | None:
    if text is None:
        return None
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _params(a) -> dict:
    return {"printer": getattr(a, "printer", None), "design": getattr(a, "design", None),
            "pat": _like(getattr(a, "text", None))}


def cmd_recall(conn, a) -> dict:
    narrowed = getattr(a, "assembly", None) is not None or getattr(a, "kind", None) == "parameter"
    got = {t: [] if narrowed else [dict(r) for r in conn.execute(_RECALL_SQL[t], _params(a))]
           for t in ("issue", "experiment")}
    got["fact"] = _fact_list_rows(conn, a)
    dangling = []
    cache: dict[tuple[str, str], bool | None] = {}
    for table, columns in _DANGLING_COLUMNS.items():
        for row in got[table]:
            for column, kind in columns:
                value = row[column]
                if value in (None, ""):
                    continue
                if (kind, value) not in cache:
                    cache[(kind, value)] = fab_db.resolve(kind, value)
                if cache[(kind, value)] is False:
                    dangling.append({"table": table, "id": row["id"], "column": column, "value": value})
    return {"facts": got["fact"], "issues": got["issue"], "experiments": got["experiment"],
            "dangling": dangling}


# ------------------------------------------------------------------ feedback

SINCE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Fixed statements; the date is bound as a parameter, never formatted in. Timestamps are ISO text.
FEEDBACK_SQL = {
    "facts": (
        "SELECT COUNT(*) FROM fact f WHERE updated_at >= ? AND superseded_by IS NULL "
        "AND f.kind <> 'parameter'",
        "SELECT id, kind, name, topic, statement, config_key, value, unit, tab, maturity, origin, "
        "needs_review, updated_at FROM fact f "
        "WHERE updated_at >= ? AND superseded_by IS NULL AND f.kind <> 'parameter' ORDER BY updated_at DESC, id DESC LIMIT 50"),
    "issues_open": (
        "SELECT COUNT(*) FROM issue WHERE status IN ('open','testing')",
        "SELECT id, title, printer, status, opened_on FROM issue WHERE status IN ('open','testing') "
        "ORDER BY updated_at DESC, id DESC LIMIT 50"),
    "issues_changed": (
        "SELECT COUNT(*) FROM issue WHERE updated_at >= ?",
        "SELECT id, title, printer, status, opened_on FROM issue WHERE updated_at >= ? "
        "ORDER BY updated_at DESC, id DESC LIMIT 50"),
    "designs_closed": (
        "SELECT COUNT(*) FROM design WHERE status='closed' AND closed_at >= ?",
        "SELECT design_id, title, kind, one_shot, accepted_missing, closed_at FROM design "
        "WHERE status='closed' AND closed_at >= ? ORDER BY closed_at DESC, id DESC LIMIT 50"),
}


def cmd_feedback(conn, a) -> dict:
    since = a.since or ""
    if not SINCE_RE.fullmatch(since):
        raise FabError("--since must be a date as YYYY-MM-DD")
    try:
        since = date.fromisoformat(since).isoformat()
    except ValueError:
        raise FabError("--since must be a real date as YYYY-MM-DD") from None
    out: dict = {"schema": "cta.fabrication.feedback", "version": 2, "since": since, "counts": {}}
    for name, (count_sql, rows_sql) in FEEDBACK_SQL.items():
        params = (since,) if "?" in count_sql else ()
        out["counts"][name] = conn.execute(count_sql, params).fetchone()[0]
        rows = conn.execute(rows_sql, params).fetchall()
        out[name] = [dict(r) for r in rows]
    for row in out["designs_closed"]:
        row["accepted_missing"] = _json_list(row["accepted_missing"])
    return {key: out[key] for key in ("schema", "version", "since", "counts", "facts",
                                      "issues_open", "issues_changed", "designs_closed")}


# ------------------------------------------------------------------ close-out

def _gallery_set(conn, design: dict) -> list[dict]:
    """The gallery takes final photos only; work-in-progress photos, ideas, references and concepts
    stay in the database."""
    keep = conn.execute(
        "SELECT id, path, kind, view, gallery_at FROM asset WHERE design_id=? AND kind='final_photo' "
        "ORDER BY id", (design["design_id"],)).fetchall()
    out = []
    for r in keep:
        keywords = [design["design_id"], r["kind"]] + ([] if r["view"] == "none" else [r["view"]])
        out.append({"asset_id": r["id"], "path": r["path"], "kind": r["kind"], "view": r["view"],
                    "keywords": keywords, "description": f"{design['title']}: {r['kind']} {r['view']}",
                    "exported": bool(r["gallery_at"])})
    return out


def _json_list(text) -> list:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _closeout_state(conn, design_id: str) -> dict:
    design = _design_row(conn, design_id)
    jobs = conn.execute("SELECT * FROM design_job WHERE design_id=? ORDER BY seq", (design_id,)).fetchall()
    missing = fab_db.missing_views(conn, design_id)
    accepted = _json_list(design["accepted_missing"])
    open_views = [v for v in missing if v not in accepted]
    job_ok = bool(jobs) or "job" in accepted
    toy_open = list(_toy_status(conn, design)["open"])
    ready = (not open_views and job_ok and design["one_shot"] is not None
             and design["hand_tools"] is not None and not toy_open)
    return {"design": design, "missing_views": missing, "jobs": [dict(j) for j in jobs],
            "one_shot": design["one_shot"], "hand_tools": design["hand_tools"],
            "accepted_missing": accepted, "history_incomplete": bool(accepted),
            "defaulted_answers": _json_list(design["defaulted_answers"]),
            "gallery_set": _gallery_set(conn, design), "toy_open": toy_open, "ready": ready}


def cmd_closeout_check(conn, a) -> dict:
    state = _closeout_state(conn, a.design_id)
    del state["design"]
    return state


def _yes_no(name: str, value) -> int:
    if value not in ("yes", "no"):
        raise FabError(f"--{name} must be yes or no")
    return 1 if value == "yes" else 0


CLOSEOUT_RECORD_KEYS = {"one_shot", "hand_tools", "note"}


def cmd_closeout_record(conn, a) -> dict:
    read_stdin_json(a, CLOSEOUT_RECORD_KEYS)
    if a.note is not None and not isinstance(a.note, str):
        raise FabError("--note must be text")
    given = [n for n in ("one_shot", "hand_tools") if getattr(a, n) is not None]
    if not given:
        raise FabError("give --one-shot or --hand-tools, or both")
    values = {n: _yes_no(n.replace("_", "-"), getattr(a, n)) for n in given}
    if a.note is not None:
        values["one_shot_note"] = a.note
    row = _design_row(conn, a.design_id)
    values["defaulted_answers"] = json.dumps(
        [n for n in _json_list(row["defaulted_answers"]) if n not in given])
    fab_db.write(conn, "design", "update", values, row["id"])
    design = _design_row(conn, a.design_id)
    return {"design": design}


CLOSEOUT_ACCEPT_KEYS = {"note"}


def cmd_closeout_accept(conn, a) -> dict:
    read_stdin_json(a, CLOSEOUT_ACCEPT_KEYS)
    if a.note is not None and not isinstance(a.note, str):
        raise FabError("--note must be text")
    design = _design_row(conn, a.design_id)
    if design["status"] in ("dropped", "closed"):
        raise FabError(f"design {a.design_id} is already {design['status']}")
    gaps = fab_db.missing_views(conn, a.design_id)
    if not conn.execute("SELECT 1 FROM design_job WHERE design_id=?", (a.design_id,)).fetchone():
        gaps.append("job")
    if not gaps:
        raise FabError(f"nothing is missing for {a.design_id}")
    values = {"accepted_missing": json.dumps(gaps)}
    if a.note is not None:
        values["history_note"] = a.note
    fab_db.write(conn, "design", "update", values, design["id"])
    return {"design": _design_row(conn, a.design_id), "accepted_missing": gaps}


def _first_print_succeeded(conn, design_id: str) -> bool:
    jobs = conn.execute("SELECT job_label, role FROM design_job WHERE design_id=? ORDER BY seq",
                        (design_id,)).fetchall()
    if not jobs or any(j["role"] in ("test", "prototype") for j in jobs):
        return False
    inv = fab_db.inventory_ro()
    if inv is None:
        return False
    try:
        order = []
        for n, j in enumerate(jobs):
            r = inv.execute("SELECT status, started_at, finished_at FROM print_job WHERE label=?",
                            (j["job_label"],)).fetchone()
            stamp = (r["finished_at"] or r["started_at"]) if r is not None else None
            # a job the inventory cannot confirm sorts first, so it can never be a defaulted yes
            order.append(((stamp or "")[:10], n, r["status"] if r else None))
    finally:
        inv.close()
    return sorted(order)[0][2] == "completed"


def cmd_closeout_default(conn, a) -> dict:
    design = _design_row(conn, a.design_id)
    if design["status"] == "dropped":
        raise FabError(f"design {a.design_id} is already dropped")
    defaulted = _json_list(design["defaulted_answers"])
    values, now = {}, {"one_shot": design["one_shot"], "hand_tools": design["hand_tools"]}
    computed = {"one_shot": 1 if _first_print_succeeded(conn, a.design_id) else 0, "hand_tools": 0}
    for name in ("one_shot", "hand_tools"):
        if now[name] is None or name in defaulted:
            values[name] = computed[name]
            if name not in defaulted:
                defaulted.append(name)
    if values:
        values["defaulted_answers"] = json.dumps(defaulted)
        fab_db.write(conn, "design", "update", values, design["id"])
    row = _design_row(conn, a.design_id)
    return {"design": row, "one_shot": row["one_shot"], "hand_tools": row["hand_tools"],
            "defaulted": defaulted,
            "rule": "hand tools no; one-shot yes only when the earliest linked job completed and no "
                    "test or prototype job is linked"}


def cmd_closeout_close(conn, a) -> dict:
    state = _closeout_state(conn, a.design_id)
    design = state["design"]
    if design["status"] in ("dropped", "closed"):
        raise FabError(f"design {a.design_id} is already {design['status']}")
    problems = []
    open_views = [v for v in state["missing_views"] if v not in state["accepted_missing"]]
    if open_views:
        problems.append("missing final photo views: " + ", ".join(open_views))
    if not state["jobs"] and "job" not in state["accepted_missing"]:
        problems.append("no job linked: use job link")
    if design["one_shot"] is None:
        problems.append("no --one-shot answer: use closeout record")
    if design["hand_tools"] is None:
        problems.append("no --hand-tools answer: use closeout record")
    if state["toy_open"]:
        problems.append("open toy rules: " + ", ".join(state["toy_open"]) + ": use toy record")
    if problems:
        raise FabError("cannot close " + a.design_id + ": " + "; ".join(problems))
    fab_db.write(conn, "design", "update", {
        "status": "closed", "closed_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}, design["id"])
    return {"design": _design_row(conn, a.design_id)}


# ------------------------------------------------------------------ toy rules

TOY_STAGES = ("start", "concept", "prep", "closeout")
TOY_RESULTS = ("pass", "fail", "override")
TOY_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TOY_RULE_ADD_KEYS = {"slug", "title", "check_text", "stage", "max_age", "source"}


def _text_option(name: str, value) -> None:
    if value is not None and not isinstance(value, str):
        raise FabError(f"--{name.replace('_', '-')} must be text")


def _toy_rule(conn, slug: str) -> dict:
    row = conn.execute("SELECT * FROM toy_rule WHERE slug=?", (slug,)).fetchone()
    if row is None:
        raise FabError(f"no toy rule '{slug}'")
    return dict(row)


def cmd_toy_rule_list(conn, a) -> dict:
    if a.all:
        rows = conn.execute("SELECT * FROM toy_rule ORDER BY id").fetchall()
    else:
        rows = conn.execute("SELECT * FROM toy_rule WHERE status='active' ORDER BY id").fetchall()
    return {"rules": [dict(r) for r in rows]}


def cmd_toy_rule_add(conn, a) -> dict:
    read_stdin_json(a, TOY_RULE_ADD_KEYS)
    for name in ("slug", "title", "check_text", "source"):
        _text_option(name, getattr(a, name))
        value = getattr(a, name)
        if isinstance(value, str):
            setattr(a, name, value.strip())
    _need(a, "slug", "title", "check_text", "source", "stage", "max_age")
    if not TOY_SLUG_RE.match(a.slug):
        raise FabError("--slug must be lowercase words joined by single hyphens")
    if a.stage not in TOY_STAGES:
        raise FabError(f"--stage must be one of {', '.join(TOY_STAGES)}")
    try:
        age = int(a.max_age)
        if isinstance(a.max_age, bool) or str(a.max_age).strip() != str(age):
            raise ValueError
    except (TypeError, ValueError):
        raise FabError("--max-age must be a whole number from 0 to 17") from None
    if not 0 <= age <= 17:
        raise FabError("--max-age must be a whole number from 0 to 17")
    if conn.execute("SELECT 1 FROM toy_rule WHERE slug=?", (a.slug,)).fetchone():
        raise FabError(f"toy rule '{a.slug}' already exists")
    fab_db.write(conn, "toy_rule", "insert", {
        "slug": a.slug, "title": a.title, "check_text": a.check_text, "stage": a.stage,
        "max_age": age, "source": a.source})
    return {"rule": _toy_rule(conn, a.slug)}


def cmd_toy_rule_retire(conn, a) -> dict:
    _text_option("slug", a.slug)
    rule = _toy_rule(conn, a.slug)
    if rule["status"] == "retired":
        raise FabError(f"toy rule '{a.slug}' is already retired")
    fab_db.write(conn, "toy_rule", "update", {
        "status": "retired", "retired_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}, rule["id"])
    return {"rule": _toy_rule(conn, a.slug)}


TOY_RECORD_KEYS = {"note", "job"}
TOY_RULE_FIELDS = ("slug", "title", "check_text", "stage", "max_age")


def _toy_status(conn, design: dict) -> dict:
    """The toy rules that apply to a design now, with each rule's newest result."""
    audience, age_min = design["audience"], design["age_min"]
    applies = audience == "child" or (design["kind"] == "toy" and audience is None)
    status = {"applies": applies, "age": age_min, "rules": [], "open": []}
    if not applies:
        return status
    rules = conn.execute("SELECT * FROM toy_rule WHERE status='active' ORDER BY id").fetchall()
    for rule in rules:
        if audience is None:
            if rule["slug"] != "age-intent":
                continue
        elif (age_min or 0) > rule["max_age"]:
            continue
        entry = {f: rule[f] for f in TOY_RULE_FIELDS}
        if rule["slug"] == "age-intent":
            done = audience is not None and age_min is not None
            entry.update(result="pass" if done else "unanswered", note=None, job_label=None,
                         recorded_at=None)
            is_open = not done
        else:
            row = conn.execute(
                "SELECT * FROM design_toy_check WHERE design_id=? AND rule_id=? ORDER BY id DESC LIMIT 1",
                (design["design_id"], rule["id"])).fetchone()
            if row is None:
                entry.update(result="unanswered", note=None, job_label=None, recorded_at=None)
                is_open = True
            else:
                entry.update(result=row["result"], note=row["note"], job_label=row["job_label"],
                             recorded_at=row["created_at"])
                is_open = (row["result"] == "fail"
                           or (row["result"] == "override" and not (row["note"] or "").strip()))
        status["rules"].append(entry)
        if is_open:
            status["open"].append(rule["slug"])
    return status


def cmd_toy_check(conn, a) -> dict:
    _text_option("stage", a.stage)
    if a.stage is not None and a.stage not in TOY_STAGES:
        raise FabError(f"--stage must be one of {', '.join(TOY_STAGES)}")
    status = _toy_status(conn, _design_row(conn, a.design_id))
    if a.stage is not None:
        status["rules"] = [r for r in status["rules"] if r["stage"] == a.stage]
        keep = {r["slug"] for r in status["rules"]}
        status["open"] = [s for s in status["open"] if s in keep]
    return status


def cmd_toy_record(conn, a) -> dict:
    read_stdin_json(a, TOY_RECORD_KEYS)
    for name in ("note", "job"):
        _text_option(name, getattr(a, name))
    design = _design_row(conn, a.design_id)
    rule = _toy_rule(conn, a.rule)
    if rule["slug"] == "age-intent":
        raise FabError("set audience and age_min with design update")
    if a.result not in TOY_RESULTS:
        raise FabError(f"--result must be one of {', '.join(TOY_RESULTS)}")
    if rule["status"] != "active":
        raise FabError(f"toy rule '{a.rule}' is retired")
    if a.rule not in {r["slug"] for r in _toy_status(conn, design)["rules"]}:
        raise FabError(f"toy rule '{a.rule}' does not apply to {a.design_id}")
    note = a.note.strip() if a.note is not None else None
    if a.result == "override" and not note:
        raise FabError("an override needs a --note that says why")
    if a.job is not None and not conn.execute(
            "SELECT 1 FROM design_job WHERE design_id=? AND job_label=?",
            (a.design_id, a.job)).fetchone():
        raise FabError(f"job {a.job!r} is not linked to {a.design_id}")
    row_id = fab_db.write(conn, "design_toy_check", "insert", {
        "design_id": a.design_id, "rule_id": rule["id"], "result": a.result,
        "note": note or None, "job_label": a.job})
    check = dict(conn.execute("SELECT * FROM design_toy_check WHERE id=?", (row_id,)).fetchone())
    return {"check": check, "status": _toy_status(conn, design)}


# ------------------------------------------------------------------ Apple Photos

def _check_photo_ids(ids) -> list[str]:
    ids = list(ids or [])
    if not ids:
        raise FabError("--photo is required")
    for photo_id in ids:
        if not PHOTOS_ID_RE.fullmatch(photo_id):
            raise FabError("photo id is not a Photos local identifier")
    return list(dict.fromkeys(ids))


def _registered_photo_ids(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT photos_id FROM asset WHERE photos_id IS NOT NULL")}


def _stage_folder(kind: str, design_id: str) -> Path:
    folder = fab_db.workspace().resolve() / KIND_FOLDERS[kind] / design_id
    fab_db.inside_workspace(folder)  # before mkdir, so a symlinked folder writes nothing outside
    folder.mkdir(parents=True, exist_ok=True)
    fab_db.inside_workspace(folder)  # after mkdir, so a symlinked folder is caught
    return folder


def _export_and_register(conn, photos, design_id: str, kind: str, item) -> dict:
    """Export one photo under a generated name and register it; raises FabError when the export is empty."""
    folder = _stage_folder(kind, design_id)
    staged = photos.export_one(item.id, folder)
    if staged is None:
        raise FabError("Photos exported zero or several files")
    staged = Path(staged)
    target = None
    try:
        if staged.is_symlink() or not staged.is_file():
            raise FabError("Photos export is not a regular file")
        target, out = fab_db.next_free(folder, f"{design_id}-{kind}", ".jpg")
        with out, open(staged, "rb") as fh:
            shutil.copyfileobj(fh, out)
        asset_id = add_asset(conn, design_id, kind, target, source="photos", photos_id=item.id)
    except BaseException:
        if target is not None:
            target.unlink(missing_ok=True)
        raise
    finally:
        if staged.parent.parent == folder:
            shutil.rmtree(staged.parent, ignore_errors=True)
    row = conn.execute("SELECT path FROM asset WHERE id=?", (asset_id,)).fetchone()
    return {"asset_id": asset_id, "path": row["path"], "photos_id": item.id}


def _photo_row(item) -> dict:
    return {"id": item.id, "filename": item.filename, "date": item.date.isoformat(timespec="seconds"),
            "caption": item.caption}


def cmd_ideas_scan(conn, a) -> dict:
    items = fab_photos.get_photos().album_items(fab_db.albums()["ideas"])
    seen = _registered_photo_ids(conn)
    skipped = [{"id": i.id, "reason": "video"} for i in items if i.is_video]
    fresh = [i for i in items if not i.is_video and i.id not in seen]
    groups = [{"n": n, "title": g["title"], "items": [_photo_row(i) for i in g["items"]]}
              for n, g in enumerate(fab_photos.group_ideas(fresh), 1)]
    return {"groups": groups, "skipped": skipped}


def cmd_ideas_import(conn, a) -> dict:
    ids = _check_photo_ids(a.photo)
    _need(a, "design", "kind")
    _check_design_id(a.design)
    photos = fab_photos.get_photos()
    album = {i.id: i for i in photos.album_items(fab_db.albums()["ideas"])}
    unknown = [i for i in ids if i not in album]
    if unknown:
        raise FabError("photo is not in the ideas album: " + unknown[0])
    chosen = sorted((album[i] for i in ids), key=lambda i: (i.date, i.id))
    exists = conn.execute("SELECT 1 FROM design WHERE design_id=?", (a.design,)).fetchone()
    if exists is None:
        title = next((i.caption.strip() for i in chosen if i.caption.strip()),
                     a.design.split("-", 3)[3])
        fab_db.write(conn, "design", "insert", {"design_id": a.design, "title": title, "kind": a.kind,
                                                "status": "idea"})
    written, skipped, failed = [], [], []
    seen = _registered_photo_ids(conn)
    for item in chosen:
        if item.is_video:
            skipped.append({"id": item.id, "reason": "video"})
        elif item.id in seen:
            skipped.append({"id": item.id, "reason": "already registered"})
        else:
            _try_export(conn, photos, a.design, "idea_photo", item, written, failed)
    return {"design_id": a.design, "written": written, "skipped": skipped, "failed": failed}


def _try_export(conn, photos, design_id, kind, item, written, failed) -> None:
    try:
        written.append(_export_and_register(conn, photos, design_id, kind, item))
    except FabError as exc:
        failed.append({"id": item.id, "error": str(exc)})
    except (FabDbError, OSError) as exc:
        if fab_photos.PERMISSION_HINT in str(exc):  # a denied Photos permission affects every photo: stop
            raise
        failed.append({"id": item.id, "error": str(exc)})


def cmd_photos_selection(conn, a) -> dict:
    _need(a, "design", "kind")
    if a.kind not in ("final_photo", "prototype_photo"):
        raise FabError("--kind must be final_photo or prototype_photo")
    _design_row(conn, a.design)
    photos = fab_photos.get_photos()
    written, skipped, failed = [], [], []
    registered = {r[0] for r in conn.execute(
        "SELECT photos_id FROM asset WHERE design_id=? AND kind=? AND photos_id IS NOT NULL",
        (a.design, a.kind))}
    for item in photos.selection():
        if item.is_video:
            skipped.append({"id": item.id, "reason": "video"})
        elif item.id in registered:
            skipped.append({"id": item.id, "reason": "already registered"})
        else:
            registered.add(item.id)
            _try_export(conn, photos, a.design, a.kind, item, written, failed)
    return {"design_id": a.design, "written": written, "skipped": skipped, "failed": failed}


def cmd_gallery_export(conn, a) -> dict:
    design = _design_row(conn, a.design_id)
    entries = _gallery_set(conn, design)
    todo = [e for e in entries if not e["exported"]]
    album = fab_db.albums()["gallery"]
    if not todo:
        return {"imported": 0, "already_exported": len(entries), "already_in_album": 0, "album": album}
    photos = fab_photos.get_photos()
    photos.ensure_album(album)
    in_album = photos.album_ids(album)
    photo_ids = {r["id"]: r["photos_id"] for r in conn.execute(
        "SELECT id, photos_id FROM asset WHERE design_id=?", (a.design_id,))}
    already = [e for e in todo if photo_ids.get(e["asset_id"]) in in_album]
    send = [e for e in todo if e not in already]
    stamp = lambda: datetime.now().strftime("%Y-%m-%dT%H:%M:%S")  # noqa: E731
    for e in already:
        fab_db.write(conn, "asset", "update", {"gallery_at": stamp()}, e["asset_id"])
    conn.commit()
    files = [fab_db.inside_workspace(e["path"]) for e in send]
    for f in files:
        if not f.is_file():
            raise FabError(f"asset file is missing: {f.name}")
    for e, f in zip(send, files):  # one file per call, stamped at once: a rerun resumes after a failure
        ids = photos.import_to_album(album, [f], [e["keywords"]], [e["description"]])
        if len(ids) != 1:
            raise FabDbError("Photos imported a different number of items than were sent")
        fab_db.write(conn, "asset", "update", {"gallery_at": stamp()}, e["asset_id"])
        conn.commit()  # main() rolls back on error, so commit each stamp to keep it
    return {"imported": len(send), "already_exported": len(entries) - len(todo),
            "already_in_album": len(already), "album": album}


# ------------------------------------------------------------------ slice (Bambu Studio, headless)
# Nothing here sends, starts or controls a print. The only printer data used is an AMS answer
# passed in as JSON.

TOKEN_RE = re.compile(r"[a-z0-9.]+(?:-[a-z0-9.]+)*")
TOKEN_MAX = 40
SLICE_STDIN_BYTES = 1 << 20
SLICE_STDIN_KEYS = frozenset({"input", "overrides", "ranges", "count", "colours", "tokens",
                              "visible_top", "figure", "keep_designer", "ams", "nozzle_mm",
                              "answers", "techniques", "materials"})
OVERRIDE_KEY_RE = re.compile(r"[a-z0-9_]{1,80}")
CLI_PATH_RE = re.compile(r"[A-Za-z0-9._/ -]+")
MAX_OVERRIDES, MAX_RANGES, MAX_TOKENS, MAX_COUNT, MAX_LABELS = 50, 200, 8, 64, 50
MAX_ANSWERS = 50
SLICE_INPUT_EXTS = (".3mf", ".stl")
# Placeholder filament colors for a painted model, in filament order; all far apart.
DEFAULT_COLOURS = ("#FFFFFF", "#000000", "#FF0000", "#0000FF", "#00AA00", "#FFFF00", "#FF8000",
                   "#8000FF", "#00FFFF", "#FF00FF", "#808080", "#804000", "#FF9999", "#000080",
                   "#005500", "#C0C0C0")
HEX_COLOUR_RE = re.compile(r"#[0-9A-Fa-f]{6}")
OPEN_TIMEOUT_S = 30
_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _plain_text(name: str, value, limit: int) -> str:
    if (not isinstance(value, str) or not value or len(value) > limit
            or any(unicodedata.category(c) in _CONTROL_CATEGORIES for c in value)):
        raise FabError(f"{name} must be plain text of at most {limit} characters")
    return value


def _token(name: str, value) -> str:
    if not isinstance(value, str) or len(value) > TOKEN_MAX or not TOKEN_RE.fullmatch(value):
        raise FabError(f"{name} must be a token: lowercase letters, digits and dots, "
                       f"joined by single hyphens, at most {TOKEN_MAX} characters")
    return value


def read_slice_stdin(args, allowed=SLICE_STDIN_KEYS) -> dict:
    """The `--stdin-json` object of a slice command, checked against its schema (1 MiB cap).

    `read_stdin_json` takes simple values only; this reader also takes lists and objects.
    """
    if not getattr(args, "stdin_json", False):
        return {}
    raw = sys.stdin.read(SLICE_STDIN_BYTES + 1)
    if len(raw.encode("utf-8")) > SLICE_STDIN_BYTES:
        raise FabError("--stdin-json: input is too large (1 MiB at most)")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise FabError("--stdin-json: expected one JSON object")
    for key in data:
        if key not in allowed:
            raise FabError(f"--stdin-json: unknown key {key!r}")
    out: dict = {}
    for key, value in data.items():
        if key == "input":
            out[key] = _plain_text("--stdin-json: input", value, 4096)
        elif key == "overrides":
            out[key] = _read_overrides(value)
        elif key == "ranges":
            if not isinstance(value, list) or len(value) > MAX_RANGES:
                raise FabError(f"--stdin-json: ranges must be a list of at most {MAX_RANGES}")
            for entry in value:
                fab_slice._check_range(entry)
            out[key] = value
        elif key == "count":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_COUNT:
                raise FabError(f"--stdin-json: count must be a whole number from 1 to {MAX_COUNT}")
            out[key] = value
        elif key == "colours":
            if not (isinstance(value, list) and 1 <= len(value) <= fab_project.MAX_FILAMENTS
                    and all(isinstance(c, str) and HEX_COLOUR_RE.fullmatch(c) for c in value)):
                raise FabError(f"--stdin-json: colours must be a list of 1 to "
                               f"{fab_project.MAX_FILAMENTS} #RRGGBB strings")
            out[key] = [c.upper() for c in value]
        elif key == "materials":
            if not isinstance(value, list) or not 1 <= len(value) <= MAX_COUNT:
                raise FabError(f"--stdin-json: materials must be a list of 1 to {MAX_COUNT}")
            out[key] = [_plain_text("--stdin-json: each material", m, 80) for m in value]
        elif key == "tokens":
            if not isinstance(value, list) or len(value) > MAX_TOKENS:
                raise FabError(f"--stdin-json: tokens must be a list of at most {MAX_TOKENS}")
            out[key] = [_token("--stdin-json: each token", t) for t in value]
        elif key == "techniques":
            if not isinstance(value, list) or len(value) > MAX_TOKENS:
                raise FabError(f"--stdin-json: techniques must be a list of at most {MAX_TOKENS}")
            out[key] = list(dict.fromkeys(_plain_text("--stdin-json: each technique", t, 80)
                                          for t in value))
        elif key in ("visible_top", "figure", "keep_designer"):
            if not isinstance(value, bool):
                raise FabError(f"--stdin-json: {key} must be true or false")
            out[key] = value
        elif key == "nozzle_mm":
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0.1 <= value <= 1.0):
                raise FabError("--stdin-json: nozzle_mm must be a number from 0.1 to 1.0")
            out[key] = float(value)
        elif key == "answers":
            out[key] = _read_answers(value)
        else:  # ams
            if not isinstance(value, dict):
                raise FabError("--stdin-json: ams must be an object")
            out[key] = value
    return out


def _read_answers(value) -> dict:
    if not isinstance(value, dict) or len(value) > MAX_ANSWERS:
        raise FabError(f"--stdin-json: answers must be an object of at most {MAX_ANSWERS} entries")
    for key, item in value.items():
        _plain_text("--stdin-json: answer id", key, 80)
        if item not in ("yes", "no"):
            raise FabError("--stdin-json: each answer must be exactly yes or no")
    return dict(value)


def _read_overrides(value) -> dict:
    if not isinstance(value, dict) or len(value) > MAX_OVERRIDES:
        raise FabError(f"--stdin-json: overrides must be an object of at most {MAX_OVERRIDES} keys")
    out = {}
    for key, item in value.items():
        if not OVERRIDE_KEY_RE.fullmatch(key):
            raise FabError(f"--stdin-json: override key {key!r} must match [a-z0-9_]+")
        if isinstance(item, str):
            _plain_text(f"--stdin-json: override {key}", item, 200)
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise FabError(f"--stdin-json: override {key} must be a finite number")
        elif not isinstance(item, (int, bool)):
            raise FabError(f"--stdin-json: override {key} must be text, a number or a boolean")
        out[key] = item
    return out


def _slice_input(a, data: dict) -> Path:
    """The workspace file to slice, from `--input` or the stdin key `input`."""
    given, piped = getattr(a, "input", None), data.get("input")
    if given is not None and piped is not None:
        raise FabError("--stdin-json: 'input' is also given on the command line")
    if given is None and piped is None:
        raise FabError("--input is required")
    if given is not None and not CLI_PATH_RE.fullmatch(given):
        raise FabError("this path has characters that must go through --stdin-json (key input)")
    path = fab_db.inside_workspace(given if given is not None else piped)
    if not path.is_file():
        raise FabError("the input is not a file in the workspace")
    if path.suffix.lower() not in SLICE_INPUT_EXTS:
        raise FabError("the input must be a .3mf or .stl file")
    return path


def cmd_project_show(conn, a) -> dict:
    """The plates, parts and filaments of a multi-plate project. Writes nothing."""
    path = _slice_input(a, read_slice_stdin(a, allowed=frozenset({"input"})))
    if path.suffix.lower() != ".3mf":
        raise FabError("project show needs a .3mf file")
    return fab_project.show(path)


def _project_design(conn, a) -> None:
    _need(a, "design")
    _check_design_id(a.design)
    _design_row(conn, a.design)
    if not a.stdin_json:
        raise FabError("--stdin-json is required")


def _project_path(kind: str, design_id: str, stem: str, ext: str) -> Path:
    """The next free `<design>-<stem>-<n>.<ext>` of the design's folder, as `workspace` names it."""
    folder = _stage_folder(kind, design_id)
    n = 1
    while os.path.lexists(folder / f"{design_id}-{stem}-{n}.{ext}"):
        n += 1
    return folder / f"{design_id}-{stem}-{n}.{ext}"


def _project_unchanged(a, request: dict, files: list[Path], expected: str) -> None:
    if fab_project.digest(a.sub, a.design, request, files) != expected:
        raise FabError(PROJECT_CHANGED)


def _project_preview(a, request: dict, files: list[Path], digest: str, prepared: dict) -> dict:
    """Draw the pictures and answer with the digest the owner approves."""
    pictures = []
    for stem, draw in prepared["pictures"]():
        path = _project_path("preview", a.design, stem, "png")
        draw(path)
        pictures.append(_relative(path))
    _project_unchanged(a, request, files, digest)
    return {"written": False, "digest": digest, "pictures": pictures, **prepared["answer"]}


def _project_finish(conn, a, request: dict, files: list[Path], prepared: dict) -> dict:
    """Preview, or check the approved digest, write and verify.

    `prepared` holds "digest" (taken before any file was read), "source", "edits", "count",
    "problems", "answer" and "pictures".
    """
    digest = prepared["digest"]
    _project_unchanged(a, request, files, digest)
    if a.approved is None:
        fab_project.check_rewrite(prepared["source"], prepared["edits"])
        return _project_preview(a, request, files, digest, prepared)
    if a.approved != digest:
        raise FabError(PROJECT_CHANGED)
    if prepared["problems"]:
        raise FabError("; ".join(prepared["problems"]))
    target = _project_path("model_3mf", a.design, "project", "3mf")
    fab_project.rewrite(prepared["source"], target, prepared["edits"])
    check = fab_project.verify(prepared["source"], target, prepared["edits"], prepared["count"])
    try:
        _project_unchanged(a, request, files, digest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"written": True, "digest": digest, "output": _relative(target), "check": check,
            **prepared["answer"]}


def cmd_project_swap(conn, a) -> dict:
    """Preview a part swap, or with --approved DIGEST write the new project."""
    _project_design(conn, a)
    request = _read_nested_stdin({"input", "parts", "settle"})
    spec, files = fab_project.swap_request(request)
    digest = fab_project.digest(a.sub, a.design, request, files)
    if a.approved not in (None, digest):  # before the files are read, so a change says so
        raise FabError(PROJECT_CHANGED)
    prepared = fab_project.prepare_swap(spec)
    return _project_finish(conn, a, request, files, {**prepared, "digest": digest})


def cmd_project_add(conn, a) -> dict:
    """Preview an added part or modifier, or with --approved DIGEST write the new project."""
    _project_design(conn, a)
    request = _read_nested_stdin(fab_project.ADD_KEYS)
    spec, files = fab_project.add_request(request)
    digest = fab_project.digest(a.sub, a.design, request, files)
    if a.approved not in (None, digest):  # before the files are read, so a change says so
        raise FabError(PROJECT_CHANGED)
    prepared = fab_project.prepare_add(spec)
    return _project_finish(conn, a, request, files, {**prepared, "digest": digest})


def cmd_project_build(conn, a) -> dict:
    """Preview a project built from part files, or with --approved DIGEST write it.

    Only the approved run starts the slicer, once, to get the project settings from a cube.
    """
    _project_design(conn, a)
    request = _read_nested_stdin(fab_project.BUILD_KEYS)
    spec, files = fab_project.build_request(request)
    digest = fab_project.digest(a.sub, a.design, request, files)
    if a.approved not in (None, digest):  # before the files are read, so a change says so
        raise FabError(PROJECT_CHANGED)
    prepared = fab_project.prepare_build(spec)
    _project_unchanged(a, request, files, digest)
    if a.approved is None:
        return _project_preview(a, request, files, digest, prepared)
    if prepared["problems"]:
        raise FabError("; ".join(prepared["problems"]))
    scratch = fab_db.fab_dir() / "slice-runs" / secrets.token_hex(8)
    scratch.mkdir(parents=True, mode=0o700)
    try:
        settings = fab_project.full_settings(spec["printer"], spec["process"], spec["bed"],
                                             prepared["filaments"], scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    settings = fab_project.tower_settings(settings, len(prepared["plates"]), prepared["bed_size"],
                                          prepared["tower"])
    target = _project_path("model_3mf", a.design, "project", "3mf")
    fab_project.write_project(target, prepared["objects"], prepared["plates"], settings)
    try:
        _project_unchanged(a, request, files, digest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    check = {"objects": len(prepared["objects"]),
             "parts": sum(len(o["parts"]) for o in prepared["objects"])}
    return {"written": True, "digest": digest, "output": _relative(target), "check": check,
            **prepared["answer"]}


def _relative(path: Path) -> str:
    return path.relative_to(fab_db.workspace().resolve()).as_posix()


def _owner_overrides(process: dict, overrides: dict,
                     beds: list[str] = ()) -> tuple[dict, list[dict], list[str]]:
    """Owner overrides on a flat process: kept only for keys the process has and not forbidden.

    `curr_bed_type` is not a process key: it names the plate and must be one of `beds`.
    """
    out, applied, dropped = dict(process), [], []
    for key, value in overrides.items():
        text = ("1" if value else "0") if isinstance(value, bool) else (
            f"{value:g}" if isinstance(value, float) else str(value))
        if key == "curr_bed_type":
            if text not in beds:
                dropped.append(key)
                continue
        elif fab_slice.FORBIDDEN_KEY(key) or key in ("name", "inherits") or key not in out:
            dropped.append(key)
            continue
        else:
            out[key] = [text] * max(len(out[key]), 1) if isinstance(out[key], list) else text
        applied.append({"key": key, "value": text, "reason": "asked for by the owner",
                        "source": "owner"})
    return out, applied, dropped


def _filament_type(flat: dict) -> str:
    value = flat.get("filament_type")
    value = value[0] if isinstance(value, list) and value else value
    return value if isinstance(value, str) else ""


def _json_field(row: dict, key: str, kind: type):
    try:
        data = json.loads(row[key] or "")
    except ValueError:
        return kind()
    return data if isinstance(data, kind) else kind()


def _row_result(row: dict) -> dict:
    """A parse_result-like dict for a recorded slice: times, grams and purge from the row."""
    grams = _json_field(row, "grams_json", list)
    stored = _json_field(row, "presets_json", dict)
    return {"plates": [{**stats, "grams": grams[i] if i < len(grams) else []}
                       for i, stats in enumerate(stored.get("plates") or [])]}


def _baseline(conn, design_id: str) -> dict | None:
    rows = conn.execute("SELECT * FROM slice WHERE design_id=? AND status='ok' ORDER BY id DESC",
                        (design_id,)).fetchall()
    for row in rows:
        if _json_field(dict(row), "presets_json", dict).get("as_is") is True:
            return _row_result(dict(row))
    return None


def _drift_presets(conn, stored: dict) -> list[dict]:
    """The facts a stored slice is checked against.

    A slice made from facts lists the ids it used in `matched` and says `"ids": "fact"`. An older
    slice lists preset ids; each maps to its fact through `legacy_id`. Only those facts are
    compared, a relative one by the value it computed. A slice with no `matched` compares every
    active fact for its printer and filaments.
    """
    ref = stored.get("reference") if isinstance(stored.get("reference"), dict) else {}
    flats = [f for f in ref.get("filaments") or [] if isinstance(f, dict)]
    matched = stored.get("matched")
    if isinstance(matched, list):
        computed = stored.get("computed") if isinstance(stored.get("computed"), dict) else {}
        out = []
        for stored_id in (i for i in matched if isinstance(i, int)):
            if stored.get("ids") == "fact":
                found = conn.execute("SELECT * FROM fact WHERE id=? AND superseded_by IS NULL",
                                     (stored_id,)).fetchone()
            else:
                found = conn.execute(
                    "SELECT * FROM fact WHERE legacy_table='preset' AND legacy_id=? "
                    "AND superseded_by IS NULL", (stored_id,)).fetchone()
            if found is None:
                continue
            row = dict(found)
            if row.get("relation"):
                if str(stored_id) not in computed:
                    continue
                row["value"] = computed[str(stored_id)]
            out.append(row)
        return out
    names = {str(stored.get("printer_name") or "").lower(), str(stored.get("model") or "").lower(),
             str(stored.get("preset") or "").lower()} - {""}
    bases = {str(f.get("name", "")).split(" @BBL ")[0].lower() for f in flats}
    facts, conds = _fact_rows(conn)
    out = []
    for row in facts:
        if row["superseded_by"] is not None or row["needs_review"]:
            continue
        wanted = conds.get(row["id"], ())
        if any(c["key"] == "printer" and c["value"].lower() not in names for c in wanted):
            continue
        if any(c["key"] == "filament" and not any(
                c["value"].lower() in b or b in c["value"].lower() for b in bases if b)
                for c in wanted):
            continue
        out.append(row)
    return out


def _expected(conn, design_id: str, stored: dict) -> tuple[dict, list[dict]]:
    """The `expected` argument of `fab_slice.check`, and the drift presets to pass with it."""
    ref = stored.get("reference") if isinstance(stored.get("reference"), dict) else {}
    expected = {"types": stored.get("types") or [], "supports": stored.get("supports"),
                "magnet_recess": bool(stored.get("magnet_recess")),
                "priority": stored.get("priority") or "balanced",
                "baseline": None if stored.get("as_is") else _baseline(conn, design_id),
                "reference": ref}
    return expected, _drift_presets(conn, stored)


def _slice_row(conn, design_id: str, label: str) -> dict:
    _design_row(conn, design_id)
    _token("--label", label)
    row = conn.execute("SELECT * FROM slice WHERE design_id=? AND label=? AND status='ok' "
                       "ORDER BY id DESC", (design_id, label)).fetchone()
    if row is None:
        raise FabError(f"no slice {label!r} for design {design_id!r}")
    return dict(row)


def _stored_file(row: dict) -> Path:
    """The recorded sliced 3MF, checked to be inside the workspace and unchanged."""
    path = fab_db.inside_workspace(row["output_path"] or "")
    if path.suffix != ".3mf" or not path.is_file():
        raise FabError("the recorded sliced file is missing")
    if _sha256(path) != row["output_sha256"]:
        raise FabError("the recorded sliced file does not match its checksum")
    return path


def _run_pass(source: Path, folder: Path, files: dict, bed, name: str) -> dict:
    return fab_slice.run_slicer(
        source, folder / "out", settings=[files["machine"], files["process"]],
        filaments=files["filaments"], bed=bed, name=name)


def _with_ranges(source: Path, scratch: Path, ranges: list[dict], files: dict, bed) -> Path:
    """A copy of the input with `ranges` set. A model with no objects is sliced once first."""
    ranged = scratch / "ranged.3mf"
    try:
        if source.suffix.lower() != ".3mf":
            raise fab_slice.SliceError("the input has no objects to set ranges on")
        return fab_slice.write_ranges(source, ranged, ranges)
    except fab_slice.SliceError as exc:
        if "no objects" not in str(exc):
            raise
    (scratch / "pass1").mkdir()
    first = _run_pass(source, scratch / "pass1", files, bed, "pass1.3mf")
    return fab_slice.write_ranges(Path(first["output"]), ranged, ranges)


def _grouped(rows, owner: str) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r[owner], []).append({"key": r["key"], "role": r["role"], "value": r["value"]})
    return out


def _fact_rows(conn) -> tuple[list[dict], dict[int, list[dict]]]:
    """Every setting fact and its conditions. Matching, and the superseded and review checks,
    happen in fab_slice. `label` is the confirmed screen label from `term`, else None."""
    facts = []
    for found in conn.execute(
            "SELECT f.*, t.label AS term_label FROM fact f "
            "LEFT JOIN term t ON t.config_key = f.config_key WHERE f.kind = 'setting' "
            "ORDER BY f.id"):
        row = dict(found)
        row["label"] = row.pop("term_label")
        facts.append(row)
    return facts, _grouped(conn.execute("SELECT * FROM fact_condition ORDER BY id"), "fact_id")


def _technique_rows(conn) -> tuple[list[dict], dict[int, list[dict]]]:
    techs = [dict(r) for r in conn.execute("SELECT * FROM technique ORDER BY id")]
    return techs, _grouped(conn.execute("SELECT * FROM technique_condition ORDER BY id"),
                           "technique_id")


def _slice_tokens(design: dict, data: dict, as_is: bool) -> set[str]:
    """The condition tokens of a run. An as-is run has only the balanced token."""
    if as_is:
        return {"balanced"}
    tokens = {design["priority"] or "balanced"}
    if design["purpose"]:
        tokens.add(design["purpose"])
    if data.get("figure"):
        tokens.add("figure")
    if data.get("visible_top"):
        tokens.add("visible_top")
    if design["audience"] == "child":
        tokens.add("child")
    return tokens


def _filament_keys(names: list, types: list) -> list[str]:
    """Names a row's `filament` can match: each base preset name and each filament type."""
    keys = [str(n).split(" @BBL ")[0] for n in names]
    keys += [t for t in types if isinstance(t, str)]
    return [k for k in keys if k]


def _first_number(value) -> float | None:
    value = value[0] if isinstance(value, list) and value else value
    try:
        number = float(str(value))
    except ValueError:
        return None
    return number if number > 0 else None


def _job_for(facts: list[dict], conds: dict, ctx: dict,
             notes: list[str]) -> tuple[dict, dict, list[dict]]:
    """(job values, winning facts, skipped facts) for a context.

    A plate that is not one of the known plates is dropped with a note: it never becomes an argument.
    """
    matched, skipped = fab_slice.match_facts(facts, conds, ctx)
    chosen = fab_slice.job_winners(matched, conds)
    bad = [r for f, r in chosen.items() if f == "curr_bed_type"
           and str(r["value"]).strip() not in fab_slice.BEDS]
    for row in bad:
        notes.append(f"fact #{row['id']}: the plate {fab_slice.clean_text(row['value'], 40)} is "
                     "not one of the known plates; the slicer's default is used")
    if bad:
        chosen = {f: r for f, r in chosen.items() if f != "curr_bed_type"}
    return fab_slice.job_values(chosen), chosen, skipped


def _first_text(value) -> str | None:
    value = value[0] if isinstance(value, list) and value else value
    return value if isinstance(value, str) else None


def _context(project: dict | None, printer: str, tokens: set[str], techniques: set[str], *,
             settings: dict | None = None, machine: dict | None = None,
             flats: list[dict] | None = None, names: list | None = None,
             types: list | None = None) -> dict:
    """`fab_slice.job_context` for a run: the project, with the machine and filaments it will use.

    `flats` (the retargeted filament presets) or `names` and `types` replace the project's own
    filament lists. `types` with `flats` are the owner's stated types. A model with no project
    reads as one object on slot 1.
    """
    base = dict(settings if settings is not None else (project["settings"] if project else {}))
    if machine is not None:
        base["nozzle_diameter"] = machine.get("nozzle_diameter")
    if flats is not None:
        names = [f.get("name", "") for f in flats]
        types = types or [_filament_type(f) for f in flats]
        base["filament_vendor"] = [_first_text(f.get("filament_vendor")) or "" for f in flats]
    if names is not None:
        base["filament_settings_id"] = list(names)
        base["filament_type"] = list(types or [])
    return fab_slice.job_context({"settings": base, "objects": (project or {}).get("objects") or []},
                                 printer, tokens, techniques)


def _techniques(techs: list[dict], tconds: dict, ctx: dict, stated: list[str]) -> dict:
    """Which techniques this job uses. The file proves `detected` ones; a technique with no
    condition the file can prove is `needs_answer` until Matt states it."""
    candidates = fab_slice.candidate_techniques(techs, tconds, ctx)
    proven = [t["name"] for t in candidates
              if any(c["key"] != "technique" for c in tconds.get(t["id"], ()))]
    unproven = [t["name"] for t in candidates if t["name"] not in proven and t["name"] not in stated]
    return {"detected": proven, "stated": list(stated), "needs_answer": unproven}


_UNREAD_PAINT = "the paint could not be read; sliced as if it were unpainted"


def _filament_count(source: Path, notes: list[str]) -> int:
    """The highest filament a 3MF's paint and assignments use; 1 for any other input.

    A filament is used by a paint number, or by the `extruder` of an object or part. Unpainted
    faces and an unset `extruder` count as filament 1.
    """
    if source.suffix.lower() != ".3mf":
        return 1
    highest = 1
    for value in fab_slice.assigned_filaments(source):
        if value in ("", "0"):
            note = "an object or part has no filament number; it prints with filament 1"
            if note not in notes:
                notes.append(note)
            continue
        number = int(value) if value.isascii() and value.isdigit() and len(value) <= 2 else 0
        if not 1 <= number <= fab_project.MAX_FILAMENTS:
            raise FabError(f"the model assigns {fab_slice.clean_text(value, 20)!r}, which is not "
                           f"a filament number from 1 to {fab_project.MAX_FILAMENTS}")
        highest = max(highest, number)
    try:
        return max(highest, *fab_slice.painted_slots(source), 1)
    except fab_slice.PaintNumberError:
        raise
    except fab_slice.SliceError:
        # fixed wording: the reason quotes text from the file
        notes.append(_UNREAD_PAINT)
        return highest


def _shades(moved: list[dict]) -> list[str]:
    return [f"filament {m['filament']} shared a color; changed {m['from']} to {m['to']} so the "
            "slicer keeps them apart" for m in moved]


def _given_colours(given: list[str] | None, count: int, highest: int,
                   notes: list[str]) -> list[str] | None:
    """The colors for a file without filament colors of its own, or None to keep the preset's.

    Filaments of one color get merged by the slicer, which loses the paint.
    """
    if given is not None:
        if len(given) != count:
            raise FabError(f"--stdin-json: {len(given)} colours for {count} filaments; give one "
                           "colour for each filament")
        fixed, moved = fab_filaments.distinct(given)
        notes += _shades(moved)
        return fixed
    if highest == 1 and not (_UNREAD_PAINT in notes and 1 < count <= fab_project.MAX_FILAMENTS):
        return None
    colours = list(DEFAULT_COLOURS[:count])
    notes.append("no colours given; these are placeholders: "
                 + ", ".join(f"filament {i} {c}" for i, c in enumerate(colours, 1)))
    return colours


def _separate_colours(flats: list[dict], own: object, notes: list[str]) -> None:
    """Give each filament of a project its own color, changing the flat presets in place.

    The project's own colors come first, so a color filled in from a preset is the one that moves.
    """
    if len(flats) < 2:
        return
    effective = [_first_text(f.get("filament_colour")) for f in flats]
    effective = [c if fab_slice._rgb(c) else None for c in effective]
    own = own if isinstance(own, list) else []
    order = sorted(range(len(flats)),
                   key=lambda i: not (i < len(own) and fab_slice._rgb(own[i])))
    taken = {fab_slice._rgb(c) for c in effective if c}
    wanted, missing = list(effective), []
    for i in order:
        if wanted[i] is None:
            wanted[i] = next((c for c in DEFAULT_COLOURS if fab_slice._rgb(c) not in taken),
                             DEFAULT_COLOURS[0])
            taken.add(fab_slice._rgb(wanted[i]))
            missing.append(i)
    fixed, moved = fab_filaments.distinct([wanted[i] for i in order])
    for i, colour in zip(order, fixed):
        if colour != effective[i]:
            flats[i]["filament_colour"] = [colour]
    notes += [f"filament {i + 1} had no color; set to {flats[i]['filament_colour'][0]}"
              for i in sorted(missing)]
    notes += _shades([{**m, "filament": order[m["filament"] - 1] + 1} for m in moved])


def _plan_slice(a, data: dict, design: dict, project: dict | None, book: tuple,
                source: Path) -> dict:
    """Printer, facts, process and applied values for one run. Writes nothing."""
    facts, conds, techs, tconds = book
    as_is = bool(a.as_is)
    settings = project["settings"] if project else {}
    ids = settings.get("filament_settings_id")
    ids = ids if isinstance(ids, list) and ids else None
    listed = settings.get("filament_colour")
    listed = listed if isinstance(listed, list) else []
    if project is not None and data.get("colours") and (ids or any(map(fab_slice._rgb, listed))):
        raise FabError("--stdin-json: colours is not for a project with filaments of its own; "
                       "this project's own colors hold")
    materials = data.get("materials") or []
    if ids and materials:
        raise FabError("this file names its own filaments; leave materials out")
    notes: list[str] = []
    # without filament ids, the colors, paint and assignments say how many filaments there are
    highest = 1 if ids else max(_filament_count(source, notes), len(listed))
    if highest > fab_project.MAX_FILAMENTS:
        raise FabError(f"the project lists {highest} filament colors; at most "
                       f"{fab_project.MAX_FILAMENTS} filaments can be sliced")
    if not ids and not materials:
        uses = f" and uses {highest} filaments" if highest > 1 else ""
        raise FabError(f'this file names no filament{uses}; ask the owner for the material and '
                       'pass it in --stdin-json as {"materials": ["<type or preset name>"]}, one '
                       'per filament in slot order')
    if materials and data.get("count") not in (None, len(materials)):
        raise FabError("count and materials disagree; materials alone sets the count")
    if highest > 1 and not highest <= len(materials) <= fab_project.MAX_FILAMENTS:
        raise FabError(f"--stdin-json: the model uses filament number {highest}, so materials must "
                       f"name at least {highest} and at most {fab_project.MAX_FILAMENTS} filaments")
    early = [fab_slice.find_material(m) for m in materials]
    count = len(ids or materials)
    colours = (_given_colours(data.get("colours"), count, highest, notes)
               if project is None or data.get("colours") else None)
    types = settings.get("filament_type") if isinstance(settings.get("filament_type"), list) else []
    if early:
        types = [m["type"] for m in early]
    tokens = _slice_tokens(design, data, as_is)
    known = {t["name"].lower(): t["name"] for t in techs}
    unknown = [n for n in data.get("techniques") or [] if n.lower() not in known]
    if unknown:
        raise FabError("unknown technique: " + ", ".join(fab_slice.clean_text(n, 80) for n in unknown)
                       + " (see `technique list`)")
    stated = list(dict.fromkeys(known[n.lower()] for n in data.get("techniques") or []))
    if a.printer is not None:
        if a.printer not in fab_slice.PRINTERS:
            raise FabError(f"--printer must be one of {', '.join(fab_slice.PRINTERS)}")
        name, reasons = a.printer, ["chosen by the owner"]
    else:
        before = _context(project, "", tokens, set(stated),
                          names=[m["preset"]["name"] for m in early] or None, types=types)
        job, _, _ = _job_for(facts, conds, before, [])
        choice = fab_slice.choose_printer(
            {"filaments": count, "types": types,
             "size_mm": fab_slice.model_size(source)}, job)
        name, reasons = choice["printer"], choice["reasons"]
    preset = fab_slice.PRINTERS[name]["preset"]
    if as_is:
        preset = fab_slice.baseline_printer(project, preset)
        own = next((n for n, p in fab_slice.PRINTERS.items() if p["preset"] == preset), name)
        if own != name:
            reasons = ["as-is: project's own printer"]
        name = own
    model = fab_slice.PRINTERS[name]["model"]
    chosen_materials = [fab_slice.stated_material(m, preset) for m in materials]
    names = [m["preset"]["name"] for m in chosen_materials] or None
    if chosen_materials:
        types = [m["type"] for m in chosen_materials]
    machine = fab_slice.resolve_preset("machine", f"Bambu Lab {preset} 0.4 nozzle")
    ctx = _context(project, name, tokens, set(stated), machine=machine,
                   names=ids or names, types=types)
    job, job_facts, _ = _job_for(facts, conds, ctx, notes)
    priority = design["priority"] or "balanced"
    if as_is and project and project["printer"] == preset and project["process"]:
        process_name = project["process"]
        try:
            fab_slice.resolve_preset("process", process_name)
        except fab_slice.SliceError as exc:
            if not str(exc).startswith("no process preset named"):
                raise
            fallback = fab_slice.process_name(job, preset)
            notes.append(f"the project's process {process_name} is not a preset; "
                         f"used {fallback} with the project's changes")
            process_name = fallback
    else:
        process_name = fab_slice.process_name(job, preset)
    plan = fab_slice.retarget(project, preset, process_name, names, colours)
    if project:
        _separate_colours(plan["filaments"], settings.get("filament_colour"), notes)
    plan["substituted"] += [
        {"from": fab_slice.clean_text(given), "to": m["preset"]["name"]}
        for given, m in zip(materials, chosen_materials) if m["substituted"]]
    if project:
        fab_slice.refuse_custom_gcode(project, plan["machine"])
    process, applied, dropped = plan["process"], [], list(plan["dropped"])
    skipped: list[dict] = []
    matched_ids: list[int] = []
    computed: dict[str, str] = {}
    full = _context(project, name, tokens, set(stated), machine=plan["machine"],
                    flats=plan["filaments"], types=types if materials else None)
    found = _techniques(techs, tconds, full, stated)
    full["techniques"] = set(stated) | set(found["detected"])
    if not as_is:
        for field, key in (("process_preset", "process"), ("curr_bed_type", "curr_bed_type")):
            row = job_facts.get(field)
            if row is not None:
                applied.append({**fab_slice._applied_entry(row, key, job[field]),
                                "config_key": field})
        matched_ids = [r["id"] for r in job_facts.values()]
        matched, skipped_rows = fab_slice.match_facts(facts, conds, full)
        chosen = fab_slice.slice_winners(matched, conds)
        process, rowed, skipped_more = fab_slice.apply_facts(
            process, chosen, kept=list(plan["kept"]),
            keep_designer=bool(data.get("keep_designer")), tokens=tokens)
        applied += rowed
        skipped += skipped_rows
        skipped += skipped_more
        used = {w["id"] for w in chosen.values()}
        used |= {w["fallback"]["id"] for w in chosen.values() if w.get("fallback")}
        skipped += [{"id": r["id"], "field": fab_slice.clean_text(r["config_key"], 80),
                     "reason": f"outranked by fact #{chosen[r['config_key']]['id']}"}
                    for r in matched if r.get("tab") != "Job" and r["id"] not in used]
        process, owner, refused = _owner_overrides(
            process, data.get("overrides") or {}, fab_slice.BEDS)
        gone = {o["key"] for o in owner}
        overrode = {r["id"] for f, r in job_facts.items() if f in gone}
        matched_ids = [i for i in matched_ids if i not in overrode]
        applied = [e for e in applied if e["key"] not in gone] + owner
        dropped += [k for k in refused if k not in dropped]
        for entry in applied:
            if "fact" in entry:
                if entry["fact"] not in matched_ids:
                    matched_ids.append(entry["fact"])
                computed[str(entry["fact"])] = entry["value"]
    return {"name": name, "model": model, "reasons": reasons, "preset": preset,
            "priority": priority, "as_is": as_is, "plan": plan, "process": process,
            "applied": applied, "dropped": dropped, "notes": notes, "skipped": skipped,
            "matched": matched_ids, "computed": computed, "tokens": sorted(tokens),
            "techniques": found, "active_techniques": sorted(full["techniques"]),
            "materials": [{"stated": fab_slice.clean_text(given, 80),
                           "preset": m["preset"]["name"], "type": m["type"]}
                          for given, m in zip(materials, chosen_materials)]}


def cmd_slice_run(conn, a) -> dict:
    _need(a, "design", "label")
    data = read_slice_stdin(a)
    label = _token("--label", a.label)
    design = _design_row(conn, a.design)
    source = _slice_input(a, data)
    book = (*_fact_rows(conn), *_technique_rows(conn))
    project = fab_slice.read_project(source) if source.suffix.lower() == ".3mf" else None
    had_ranges = fab_slice.has_ranges(source)
    run = _plan_slice(a, data, design, project, book, source)
    plan, name, preset = run["plan"], run["name"], run["preset"]
    model = run["model"]
    own = fab_slice.part_settings(source, run["applied"], include_ranges=not data.get("ranges"))
    flat = {"machine": plan["machine"], "process": run["process"], "filaments": plan["filaments"]}
    beds = [e["value"] for e in run["applied"] if e["key"] == "curr_bed_type"]
    bed = beds[-1] if beds else flat["process"].get("curr_bed_type")
    if bed is not None and bed not in fab_slice.BEDS:
        shown = fab_slice.clean_text(bed, 40) if isinstance(bed, str) else "a non-text value"
        run["notes"].append(f"the project's bed type {shown} is not one of the known plates; "
                            f"the slicer's default is used")
        flat["process"].pop("curr_bed_type", None)
        bed = None
    kinds = [m["type"] for m in run["materials"]] or [
        _filament_type(f) for f in flat["filaments"]]
    supports = True if data.get("figure") and not run["as_is"] else (
        False if str(flat["process"].get("enable_support")) == "0" else None)

    runs = fab_db.fab_dir() / "slice-runs"
    runs.mkdir(parents=True, exist_ok=True)
    scratch = runs / secrets.token_hex(8)
    scratch.mkdir(mode=0o700)
    scratch.chmod(0o700)
    target = None
    try:
        files = {"filaments": []}
        for key in ("machine", "process"):
            files[key] = scratch / f"{key}.json"
            files[key].write_text(json.dumps(flat[key]), encoding="utf-8")
        for i, value in enumerate(flat["filaments"], 1):
            files["filaments"].append(scratch / f"filament-{i}.json")
            files["filaments"][-1].write_text(json.dumps(value), encoding="utf-8")
        to_slice = source
        if data.get("ranges"):
            to_slice = _with_ranges(source, scratch, data["ranges"], files, bed)
        result = _run_pass(to_slice, scratch, files, bed, "sliced.3mf")
        plates = result["plates"]
        stored = {"preset": preset, "as_is": run["as_is"], "types": kinds if all(kinds) else [],
                  "supports": supports, "magnet_recess": False, "priority": run["priority"],
                  "printer_name": name, "model": model, "matched": run["matched"], "ids": "fact",
                  "techniques": run["active_techniques"],
                  "technique_marks": {k: run["techniques"][k] for k in ("detected", "stated")},
                  "computed": run["computed"], "tokens": run["tokens"], "bed": bed, "machine": flat["machine"].get("name"), "process": flat["process"].get("name"),
                  "filaments": [f.get("name") for f in flat["filaments"]],
                  "kept": plan["kept"], "dropped": run["dropped"],
                  "substituted": plan["substituted"], "reference": flat,
                  "plates": [{k: p.get(k) for k in ("seconds", "filament_changes", "layers",
                                                    "flush_seconds", "tower_seconds")}
                             for p in plates]}
        expected, presets = _expected(conn, a.design, stored)
        checked = fab_slice.check(result, expected, presets)
        gcode = checked["checks"]["gcode_safety"]
        if gcode["verdict"] == "fail":
            raise fab_slice.SliceError(f"the slice failed the gcode_safety check: {gcode['detail']}")

        folder = fab_db.inside_workspace(Path("print-profiles") / a.design)
        folder.mkdir(parents=True, exist_ok=True)
        stem = "_".join([a.design, label, *data.get("tokens", []), preset.lower()])
        target, handle = fab_slice.free_output(folder, stem)
        with handle, open(result["output"], "rb") as src:
            shutil.copyfileobj(src, handle)
        output = _relative(target)
        warnings = list(result.get("warnings") or []) + run["notes"] + [
            p["warning"] for p in plates if p.get("warning")]
        replaced = bool(data.get("ranges")) and had_ranges
        if replaced:
            warnings.append("the input's existing height ranges were replaced by the new ranges")
        if own:
            said = "part setting replaces" if len(own) == 1 else "part settings replace"
            warnings.append(f"{len(own)} {said} an applied value; "
                            "the part's own value is the one that prints")
        layers = [p["layers"] for p in plates if isinstance(p.get("layers"), int)]
        cur = conn.execute(
            "INSERT INTO slice (design_id, label, source_path, source_sha256, printer, model, "
            "presets_json, overrides_json, output_path, output_sha256, seconds, grams_json, "
            "filament_changes, layers, warnings_json, slicer_version, status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ok')",
            (a.design, label, _relative(source), _sha256(source), name, model,
             json.dumps(stored), json.dumps({"overrides": {} if run["as_is"] else data.get("overrides") or {},
                                             "ranges": data.get("ranges") or [],
                                             "applied": run["applied"]}),
             output, _sha256(target), sum(p["seconds"] for p in plates),
             json.dumps([p["grams"] for p in plates]),
             sum(p["filament_changes"] for p in plates), sum(layers) if layers else None,
             json.dumps(warnings), result.get("slicer_version")))
        out = {"slice": cur.lastrowid, "design": a.design, "label": label, "printer": name,
               "model": model, "printer_reasons": run["reasons"], "as_is": run["as_is"],
               "output": output, "result": {k: v for k, v in result.items() if k != "output"},
               "checks": checked["checks"], "verdict": checked["verdict"],
               "applied": run["applied"], "skipped": run["skipped"], "techniques": run["techniques"],
               "kept": plan["kept"],
               "dropped": run["dropped"], "substituted": plan["substituted"],
               "materials": run["materials"], "part_settings": own,
               "warnings": warnings, "source": "slicer"}
        if data.get("ranges"):
            out["ranges_replaced"] = replaced
        if run["as_is"] and data.get("overrides"):
            out["ignored_overrides"] = list(data["overrides"])
        if isinstance(data.get("ams"), dict):
            colours = result["filament_colours"]
            out["ams_match"] = fab_slice.match_ams(
                [{"type": t, "colour": colours[i] if i < len(colours) else None}
                 for i, t in enumerate(result["filament_types"])], data["ams"])
        return out
    except BaseException:
        if target is not None:
            target.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def cmd_slice_ranges(conn, a) -> dict:
    """A proposal only: reads the input, writes nothing."""
    data = read_slice_stdin(a, {"input"})
    path = _slice_input(a, data)
    layer = _num("layer", a.layer if a.layer is not None else "0.12", 0.04, 0.40)
    base = 0.2
    if path.suffix.lower() == ".3mf":
        project = fab_slice.read_project(path)
        try:
            height = float(str((project or {}).get("settings", {}).get("layer_height")))
            base = height if 0 < height <= 1 else base
        except ValueError:
            pass
    return {"ranges": fab_slice.propose_ranges(path, layer, base), "layer": layer, "base": base,
            "existing": fab_slice.has_ranges(path), "source": "rules"}


def cmd_slice_list(conn, a) -> dict:
    _need(a, "design")
    _design_row(conn, a.design)
    out = []
    for r in conn.execute("SELECT * FROM slice WHERE design_id=? ORDER BY id", (a.design,)):
        r = dict(r)
        grams = sum(g for plate in _json_field(r, "grams_json", list)
                    if isinstance(plate, list) for g in plate)
        out.append({"id": r["id"], "label": r["label"], "printer": r["printer"],
                    "model": r["model"], "status": r["status"], "output": r["output_path"],
                    "seconds": r["seconds"], "grams": round(grams, 2),
                    "created_at": r["created_at"]})
    return {"slices": out, "source": "slicer"}


def cmd_slice_compare(conn, a) -> dict:
    _need(a, "design")
    _design_row(conn, a.design)
    labels = None
    if a.labels is not None:
        labels = [_token("--labels", x) for x in a.labels.split(",")]
        if len(labels) > MAX_LABELS:
            raise FabError(f"--labels takes at most {MAX_LABELS} labels")
    # one fixed statement: the label list is a bound JSON parameter, never part of the SQL text
    found = conn.execute(
        "SELECT * FROM slice WHERE design_id=? AND status='ok' "
        "AND (? IS NULL OR label IN (SELECT value FROM json_each(?))) ORDER BY id",
        (a.design, None if labels is None else json.dumps(labels),
         json.dumps(labels or []))).fetchall()
    results = {r["label"]: _row_result(dict(r)) for r in found}
    return {"rows": fab_slice.compare(results), "source": "slicer"}


def cmd_slice_check(conn, a) -> dict:
    """Parse the recorded sliced 3MF again (checksum first) and run the checks on it."""
    _need(a, "design", "label")
    row = _slice_row(conn, a.design, a.label)
    path = _stored_file(row)
    stored = _json_field(row, "presets_json", dict)
    result = fab_slice.reparse(path, stored.get("plates") or [])
    for plate, own in zip(result["plates"], _row_result(row)["plates"]):
        plate["grams"] = own["grams"]
    result["warnings"] = _json_field(row, "warnings_json", list)
    expected, presets = _expected(
        conn, a.design, {**stored, "printer_name": row["printer"], "model": row["model"]})
    return {"label": a.label, **fab_slice.check(result, expected, presets)}


def _checklist_rows(conn, row: dict, stored: dict) -> list[dict]:
    """Preview and send facts that fit this slice's printer, nozzle, filament and tokens.

    `match_facts` takes only `before_slice` facts, so these pass through it relabelled; every
    fact check (needs review, forbidden keys, control characters) still applies.
    """
    design = _design_row(conn, row["design_id"])
    ref = stored.get("reference") if isinstance(stored.get("reference"), dict) else {}
    machine = ref.get("machine") if isinstance(ref.get("machine"), dict) else {}
    process = ref.get("process") if isinstance(ref.get("process"), dict) else {}
    flats = [f for f in ref.get("filaments") or [] if isinstance(f, dict)]
    tokens = stored.get("tokens")
    tokens = (set(t for t in tokens if isinstance(t, str)) if isinstance(tokens, list)
              else _slice_tokens(design, {}, bool(stored.get("as_is"))))
    techniques = stored.get("techniques")
    techniques = set(t for t in techniques if isinstance(t, str)) if isinstance(techniques, list) else set()
    ctx = _context(None, row["printer"] or "", tokens, techniques, settings=process,
                   machine=machine, flats=flats)
    facts, conds = _fact_rows(conn)
    late = {r["id"]: r for r in facts if r["when_set"] in ("preview", "send")}
    matched, _skipped = fab_slice.match_facts(
        [{**r, "when_set": "before_slice"} for r in late.values()], conds, ctx)
    return [late[r["id"]] for r in matched]


def _item(item_id: str, item: str, expected: str, sliced: str, status: str,
          maturity: str | None = None) -> dict:
    out = {"id": item_id, "item": item, "expected": expected, "sliced": sliced, "status": status}
    if maturity is not None:  # a fact item keeps its label so a hypothesis stays visible at send
        out["maturity"] = maturity
    return out


def _checklist(conn, row: dict, data: dict) -> list[dict]:
    """The send checklist for a recorded slice. Reads the stored file; writes nothing."""
    path = _stored_file(row)
    stored = _json_field(row, "presets_json", dict)
    settings = fab_slice._load_output(path)[0] or {}
    ref = stored.get("reference") if isinstance(stored.get("reference"), dict) else {}
    process = ref.get("process") if isinstance(ref.get("process"), dict) else {}
    machine = ref.get("machine") if isinstance(ref.get("machine"), dict) else {}
    items = []
    if isinstance(stored.get("matched"), list):
        for r in _checklist_rows(conn, row, stored):
            name = fab_slice.clean_text(f"{r['tab']} / {r['config_key']} ({r['when_set']})", 120)
            if r.get("relation"):
                how = f"{r['relation']} of {fab_slice.clean_text(r['relative_to'], 80)}"
                items.append(_item(f"fact-{r['id']}", name,
                                   f"relative: {how} by {fab_slice.clean_text(r['value'], 40)}",
                                   "not checked", "unverified", r["maturity"]))
                continue
            have = settings.get(r["config_key"])
            if have is None:
                status, shown = "unverified", "not read from the file"
            else:
                shown = fab_slice.clean_text(
                    ", ".join(map(str, have)) if isinstance(have, list) else have, 80)
                status = "pass" if fab_slice._same_setting(r["value"], have) else "warn"
            items.append(_item(f"fact-{r['id']}", name,
                               fab_slice.clean_text(r["value"], 80), shown, status, r["maturity"]))
    plate = stored["bed"] if "bed" in stored else process.get("curr_bed_type")
    items.append(_item("plate", "build plate", fab_slice.clean_text(plate, 40) or "unknown",
                       fab_slice.clean_text(settings.get("curr_bed_type"), 40) or "not read",
                       "unverified" if plate is None or settings.get("curr_bed_type") is None
                       else ("pass" if str(plate) == str(settings["curr_bed_type"]) else "fail")))
    if isinstance(data.get("ams"), dict):
        colours = settings.get("filament_colour")
        types = settings.get("filament_type")
        types = types if isinstance(types, list) else []
        colours = colours if isinstance(colours, list) else []
        matches = fab_slice.match_ams(
            [{"type": t, "colour": fab_slice._strict_colour(colours[i]) if i < len(colours) else None}
             for i, t in enumerate(types)], data["ams"])
        loaded = sum(m["status"] == "loaded" for m in matches)
        items.append(_item("ams", "filaments in the AMS", f"{len(matches)} loaded",
                           f"{loaded} loaded", "pass" if matches and loaded == len(matches)
                           else "warn"))
    else:
        items.append(_item("ams", "filaments in the AMS", "every filament loaded",
                           "no AMS reading given", "unverified"))
    sliced = _first_number(settings.get("nozzle_diameter", machine.get("nozzle_diameter")))
    wanted = data.get("nozzle_mm")
    shown = f"{sliced:g} mm" if sliced is not None else "not read"
    if wanted is None:
        items.append(_item("nozzle", "nozzle size", shown, "no nozzle reading given", "unverified"))
    else:
        same = sliced is not None and abs(sliced - wanted) < 1e-6
        items.append(_item("nozzle", "nozzle size", shown, f"{wanted:g} mm on the printer",
                           "pass" if same else "fail"))
    result = fab_slice.reparse(path, stored.get("plates") or [])
    for plate_, own in zip(result["plates"], _row_result(row)["plates"]):
        plate_["grams"] = own["grams"]
    result["warnings"] = _json_field(row, "warnings_json", list)
    expected, presets = _expected(
        conn, row["design_id"], {**stored, "printer_name": row["printer"], "model": row["model"]})
    estimate = fab_slice.check(result, expected, presets)["checks"]["estimate"]
    items.append(_item("time_grams", "time and filament in the slicer preview",
                       "the preview shows the same time and grams",
                       fab_slice.clean_text(estimate["detail"], 300) + " (compare with the preview)",
                       estimate["verdict"]))
    return items


def cmd_slice_checklist(conn, a) -> dict:
    """The checklist to read before sending a print. Read-only."""
    _need(a, "design", "label")
    data = read_slice_stdin(a, {"ams", "nozzle_mm"})
    return {"label": a.label, "items": _checklist(conn, _slice_row(conn, a.design, a.label), data)}


def cmd_slice_confirm(conn, a) -> dict:
    """Store Matt's yes/no answers to the checklist on the slice row."""
    _need(a, "design", "label")
    data = read_slice_stdin(a, {"answers"})
    if "answers" not in data:
        raise FabError('confirm needs --stdin-json with {"answers": {...}}')
    row = _slice_row(conn, a.design, a.label)
    known = {i["id"] for i in _checklist(conn, row, {})}
    unknown = sorted(set(data["answers"]) - known)
    if unknown:
        raise FabError("unknown checklist id: " + ", ".join(fab_slice.clean_text(u, 80)
                                                          for u in unknown))
    stored = {"answers": data["answers"],
              "confirmed_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
    conn.execute("UPDATE slice SET checklist_json=? WHERE id=?", (json.dumps(stored), row["id"]))
    return {"label": a.label, "checklist": stored}


def cmd_slice_match_ams(conn, a) -> dict:
    _need(a, "design", "label")
    data = read_slice_stdin(a, {"ams"})
    if "ams" not in data:
        raise FabError('match-ams needs --stdin-json with {"ams": {...}}')
    row = _slice_row(conn, a.design, a.label)
    result = fab_slice.reparse(_stored_file(row), _json_field(row, "presets_json", dict)
                               .get("plates") or [])
    colours = result["filament_colours"]
    job = [{"type": t, "colour": colours[i] if i < len(colours) else None}
           for i, t in enumerate(result["filament_types"])]
    return {"label": a.label, "matches": fab_slice.match_ams(job, data["ams"])}


def _open_in_bambu(path: Path) -> None:
    app = Path(os.environ.get("CTA_BAMBU_STUDIO") or fab_slice.DEFAULT_APP)
    try:
        proc = subprocess.run(["open", "-a", str(app), str(path)], shell=False, check=False,
                              timeout=OPEN_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FabDbError(f"could not run open: {exc}") from None
    if proc.returncode != 0:
        raise FabDbError(f"open failed (exit {proc.returncode})")


def cmd_slice_open(conn, a) -> dict:
    _need(a, "design", "label")
    row = _slice_row(conn, a.design, a.label)
    path = fab_db.inside_workspace(row["output_path"] or "")
    if path.suffix != ".3mf" or not path.is_file():
        raise FabError("the recorded sliced file is missing")
    job = a.job
    if job is not None:  # a test open (no --job) writes nothing
        _need(a, "role")
        if not isinstance(job, str) or not job or len(job) > 200 or _unsafe(job):
            raise FabError("--job must be a job label of at most 200 plain characters")
        if conn.execute("SELECT 1 FROM job_context WHERE design_id=? AND job_label=?",
                        (a.design, job)).fetchone():
            raise FabError(f"job {job!r} already has a context for design {a.design!r}")
    _open_in_bambu(path)
    out = {"opened": str(path)}
    if job is not None:
        out["job_context"] = _open_job(conn, a, row, path)
    return out


def _open_job(conn, a, row: dict, path: Path) -> dict:
    """The design_job link, the job_context and one job_fact per applied fact, as one undo step."""
    found = fab_db.resolve("job", a.job)
    applied = {}
    for entry in _json_field(row, "overrides_json", dict).get("applied") or []:
        fact_id = entry.get("fact") if isinstance(entry, dict) else None
        if (isinstance(fact_id, int) and not isinstance(fact_id, bool)
                and conn.execute("SELECT 1 FROM fact WHERE id=?", (fact_id,)).fetchone()):
            applied[fact_id] = fab_slice.clean_text(entry.get("value"), 40)
    marks = _json_field(row, "presets_json", dict).get("technique_marks")
    marked: dict[int, str] = {}
    for how in ("stated", "detected"):  # detected wins when a name is in both
        names = marks.get(how) if isinstance(marks, dict) else None
        for name in names if isinstance(names, list) else []:
            found_t = (conn.execute("SELECT id FROM technique WHERE name=?", (name,)).fetchone()
                       if isinstance(name, str) else None)
            if found_t is not None:
                marked[found_t["id"]] = how
    assemblies = [dict(r) for r in conn.execute(
        "SELECT DISTINCT a.id, a.slug FROM design_assembly d JOIN assembly a ON a.id = d.assembly_id "
        "WHERE d.design_id = ? ORDER BY a.id", (a.design,))]
    with fab_db.write_group(conn):
        if conn.execute("SELECT 1 FROM design_job WHERE design_id=? AND job_label=?",
                        (a.design, a.job)).fetchone() is None:
            seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM design_job WHERE design_id=?",
                               (a.design,)).fetchone()[0]
            fab_db.write(conn, "design_job", "insert", {
                "design_id": a.design, "job_label": a.job, "role": a.role, "seq": seq,
                "unverified": 0 if found is True else 1})
        ctx_id = fab_db.write(conn, "job_context", "insert", {
            "design_id": a.design, "job_label": a.job, "printer": row["printer"],
            "file_path": _relative(path), "file_sha256": _sha256(path), "status": "opened"})
        for fact_id, value in applied.items():
            fab_db.write(conn, "job_fact", "insert", {
                "job_context_id": ctx_id, "fact_id": fact_id, "value_applied": value})
        for technique_id, how in marked.items():
            fab_db.write(conn, "job_technique", "insert", {
                "job_context_id": ctx_id, "technique_id": technique_id, "how": how})
        for item in assemblies:
            fab_db.write(conn, "job_assembly", "insert", {
                "job_context_id": ctx_id, "assembly_id": item["id"], "how": "detected"})
    return {"id": ctx_id, "status": "opened", "facts": sorted(applied),
            "unverified": 0 if found is True else 1, "assemblies": [i["slug"] for i in assemblies]}


# -- sent-file check

SENT_VALUE_LIMIT = 40
AFTER_PRINT_ACTIONS = ("new_fact", "update_fact", "one_off", "skip")
ANSWER_KEYS = {"config_key", "action", "fact", "value", "notes", "conditions", "tab", "section",
               "unit", "name"}


def _job_context_row(conn, design_id, job) -> dict:
    _need_text = (design_id, job)
    if not all(isinstance(t, str) and t for t in _need_text):
        raise FabError("--design and --job are required")
    row = conn.execute("SELECT * FROM job_context WHERE design_id=? AND job_label=?",
                       (design_id, job)).fetchone()
    if row is None:
        raise FabError(f"no job context for job {job!r} of design {design_id!r}")
    return dict(row)


def _sent_path(raw) -> Path:
    """A path inside the workspace that is not a symlink and ends in .3mf, or exit 2."""
    if not isinstance(raw, str) or not raw:
        raise FabError("the job has no recorded file; pass --path")
    root = fab_db.workspace().resolve()
    if (root / raw).is_symlink():
        raise FabError("the file is a symlink")
    path = fab_db.inside_workspace(raw)
    if path.suffix.lower() != ".3mf":
        raise FabError("the file must be a .3mf")
    return path


def _asks(ctx: dict, reason: str) -> dict:
    return {"job": ctx["job_label"], "status": ctx["status"], "asks": reason}


def _same_value(applied, sent) -> bool:
    if applied == sent:
        return True
    try:
        return float(applied) == float(sent)
    except (TypeError, ValueError):
        return False


def cmd_job_sent(conn, a) -> dict:
    ctx = _job_context_row(conn, a.design, a.job)
    path = _sent_path(a.path if a.path is not None else ctx["file_path"])
    if not path.is_file():
        return _asks(ctx, "the file is gone or moved; ask Matt where it is or what he sent")
    try:
        project = fab_slice.read_project(path)
    except fab_slice.UnreadableProject:
        return _asks(ctx, "the file is no longer a readable 3MF; ask Matt what he sent")
    if project is None:
        return _asks(ctx, "no settings in this file; ask Matt what he sent")
    digest = _sha256(path)
    unchanged = digest == ctx["file_sha256"]
    printer = _printer_name(project["printer"]) if project["printer"] else None
    seen = fab_slice.job_context(project, printer or ctx["printer"] or "", set(), set())
    settings = project["settings"]
    differences = []
    for r in conn.execute(
            "SELECT f.id, f.config_key, f.label, j.value_applied FROM job_fact j "
            "JOIN fact f ON f.id = j.fact_id WHERE j.job_context_id=? ORDER BY j.id", (ctx["id"],)):
        key = r["config_key"]
        if not key or fab_slice.FORBIDDEN_KEY(key) or key not in settings:
            continue
        sent = fab_slice._shown(settings[key])
        if not _same_value(r["value_applied"], sent):
            differences.append({
                "fact": r["id"], "config_key": fab_slice.clean_text(key, 80),
                "label": fab_slice.clean_text(r["label"], 80),
                "applied": fab_slice.clean_text(r["value_applied"], SENT_VALUE_LIMIT),
                "sent": fab_slice.clean_text(sent, SENT_VALUE_LIMIT)})
    source = "both" if ctx["source"] in ("matt", "both") else "file"
    with fab_db.write_group(conn):
        fab_db.write(conn, "job_context", "update", {
            "file_path": _relative(path), "file_sha256": digest, "printer": seen["printer"] or None,
            "nozzle_mm": seen["nozzle_mm"], "status": "sent", "source": source}, ctx["id"])
        for old in conn.execute("SELECT id FROM job_material WHERE job_context_id=?",
                                (ctx["id"],)).fetchall():
            fab_db.write(conn, "job_material", "delete", {}, old["id"])
        for m in seen["materials"]:
            fab_db.write(conn, "job_material", "insert", {
                "job_context_id": ctx["id"], "slot": str(m["slot"]), "preset": m["preset"],
                "material": m["material"], "vendor": m["vendor"], "filament": m["filament"],
                "roles": ",".join(m["roles"]), "head": str(m["head"])})
    return {"job": ctx["job_label"], "status": "sent", "source": source, "printer": seen["printer"],
            "nozzle_mm": seen["nozzle_mm"], "materials": seen["materials"],
            "differences": differences, "unchanged": unchanged}


def _answer_value(item: dict) -> str:
    return _plain_text("value", item.get("value") if not isinstance(item.get("value"), (int, float))
                       or isinstance(item.get("value"), bool) else str(item["value"]), SENT_VALUE_LIMIT)


def _replace_fact(conn, ctx: dict, old: dict, value: str, extra) -> int:
    """Supersede, never overwrite: a new observation with the old key and conditions replaces `old`.
    The old fact keeps its level and its evidence."""
    conds = [{"key": c["key"], "role": c["role"], "value": c["value"]} for c in conn.execute(
        "SELECT key, role, value FROM fact_condition WHERE fact_id=? ORDER BY id", (old["id"],))]
    note = f"replaced fact {old['id']} from job {ctx['job_label']}"
    data = {k: old[k] for k in ("config_key", "unit", "tab", "section", "when_set", "relative_to",
                                "relation", "name") if old[k] is not None}
    data.update({"kind": "setting", "value": value, "conditions": conds, "origin": "personal_test",
                 "maturity": "observation", "notes": f"{extra}; {note}" if extra else note})
    new_id = _fact_add(conn, data)["fact"]["id"]
    if old["label"] is not None:
        fab_db.write(conn, "fact", "update", {"label": old["label"]}, new_id)
    fab_db.write(conn, "fact", "update", {"superseded_by": new_id}, old["id"])
    return new_id


def _answer_one(conn, ctx: dict, item: dict, notes: list[str]) -> dict | None:
    key, action = item.get("config_key"), item.get("action")
    if action not in AFTER_PRINT_ACTIONS:
        raise FabError("action must be one of: " + ", ".join(AFTER_PRINT_ACTIONS))
    if not isinstance(key, str) or not key:
        raise FabError("config_key is required")
    if fab_slice.FORBIDDEN_KEY(key):
        raise FabError("refused: forbidden key")
    if action == "skip":
        return
    value = _answer_value(item)
    if action == "one_off":
        notes.append(f"one-off {fab_slice.clean_text(key, 80)}: {value}")
        return
    if action == "new_fact":
        conds = item.get("conditions")
        if conds is None:
            conds = [{"key": "printer", "value": ctx["printer"]}] if ctx["printer"] else []
            if ctx["nozzle_mm"]:
                conds.append({"key": "nozzle_mm", "value": f"{ctx['nozzle_mm']:g}"})
        data = {k: v for k, v in item.items() if k not in ("action", "fact")}
        data.update({"kind": "setting", "value": value, "conditions": conds,
                     "origin": "personal_test", "maturity": "observation"})
        _fact_add(conn, data)
        return None
    fact_id = item.get("fact")
    row = (conn.execute("SELECT * FROM fact WHERE id=?", (fact_id,)).fetchone()
           if isinstance(fact_id, int) and not isinstance(fact_id, bool) else None)
    if row is None:
        raise FabError(f"no fact {fact_id!r}")
    if row["config_key"] != key:
        raise FabError(f"fact {fact_id} is not about {fab_slice.clean_text(key, 80)}")
    if row["superseded_by"] is not None:
        raise FabError(f"fact {fact_id} is already superseded by fact {row['superseded_by']}")
    extra = _fact_text("notes", item["notes"]) if item.get("notes") is not None else None
    return {"old": fact_id, "new": _replace_fact(conn, ctx, dict(row), value, extra)}


def cmd_job_answer(conn, a) -> dict:
    ctx = _job_context_row(conn, a.design, a.job)
    if not a.stdin_json:
        raise FabError("job answer needs --stdin-json")
    try:
        items = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise FabError("--stdin-json: expected a list of objects")
    for item in items:
        for key, value in item.items():
            if key not in ANSWER_KEYS:
                raise FabError(f"--stdin-json: unknown key {key!r}")
            if key != "conditions" and value is not None and not isinstance(value, (str, int, float, bool)):
                raise FabError(f"--stdin-json: {key!r} must be text or a number")
    notes: list[str] = []
    replaced: list[dict] = []
    with fab_db.write_group(conn):
        for item in items:
            done = _answer_one(conn, ctx, item, notes)
            if done is not None:
                replaced.append(done)
        values = {"status": "sent", "source": "both" if ctx["source"] in ("file", "both") else "matt"}
        if notes:
            values["notes"] = "; ".join(([ctx["notes"]] if ctx["notes"] else []) + notes)
        fab_db.write(conn, "job_context", "update", values, ctx["id"])
    return {"job": ctx["job_label"], "answered": len(items), "source": values["source"],
            "replaced": replaced}


def cmd_job_context(conn, a) -> dict:
    ctx = _job_context_row(conn, a.design, a.job)
    ctx["materials"] = [dict(r) for r in conn.execute(
        "SELECT slot, preset, material, vendor, filament, roles, head FROM job_material "
        "WHERE job_context_id=? ORDER BY id", (ctx["id"],))]
    ctx["facts"] = [dict(r) for r in conn.execute(
        "SELECT fact_id, value_applied FROM job_fact WHERE job_context_id=? ORDER BY id", (ctx["id"],))]
    ctx["assemblies"] = [r["slug"] for r in conn.execute(
        "SELECT a.slug FROM job_assembly j JOIN assembly a ON a.id = j.assembly_id "
        "WHERE j.job_context_id = ? ORDER BY j.id", (ctx["id"],))]
    return {"context": ctx}


def cmd_job_pending(conn, a) -> dict:
    rows = conn.execute(
        "SELECT id, design_id, job_label, file_path, created_at FROM job_context "
        "WHERE status='opened' AND (? IS NULL OR design_id=?) ORDER BY id",
        (a.design, a.design)).fetchall()
    return {"pending": [dict(r) for r in rows]}


# -- outcome, the after-print check, evidence and promotion

OUTCOMES = ("succeeded", "succeeded_with_fixes", "failed", "cancelled", "unknown")
EVIDENCE_KEYS = {"job", "design", "fact", "direction", "note"}
EVIDENCE_NOTE_LIMIT = 500
PROMOTE_AT = 3
CHECK_LIMIT = 3


def cmd_job_outcome(conn, a) -> dict:
    ctx = _job_context_row(conn, a.design, a.job)
    if a.outcome not in OUTCOMES:
        raise FabError("--outcome must be one of: " + ", ".join(OUTCOMES))
    values = {"outcome": a.outcome}
    if a.note is not None:
        values["outcome_note"] = _plain_text("--note", a.note, EVIDENCE_NOTE_LIMIT)
    fab_db.write(conn, "job_context", "update", values, ctx["id"])
    return {"job": ctx["job_label"], "outcome": a.outcome, "note": values.get("outcome_note")}


def cmd_job_check(conn, a) -> dict:
    """At most 3 applied facts for the after-print question: least mature, then least evidence."""
    ctx = _job_context_row(conn, a.design, a.job)
    rows = conn.execute(
        "SELECT f.id, f.config_key, f.label, f.maturity, j.value_applied, "
        "(SELECT COUNT(*) FROM evidence e WHERE e.fact_id = f.id) AS evidence "
        "FROM job_fact j JOIN fact f ON f.id = j.fact_id WHERE j.job_context_id=? "
        "ORDER BY CASE f.maturity WHEN 'observation' THEN 0 WHEN 'hypothesis' THEN 1 "
        "WHEN 'correlation' THEN 2 WHEN 'validated' THEN 3 ELSE 4 END, evidence, f.id LIMIT ?",
        (ctx["id"], CHECK_LIMIT)).fetchall()
    return {"job": ctx["job_label"], "facts": [{
        "fact": r["id"], "config_key": fab_slice.clean_text(r["config_key"], 80),
        "label": fab_slice.clean_text(r["label"], 80), "maturity": r["maturity"],
        "applied": fab_slice.clean_text(r["value_applied"], SENT_VALUE_LIMIT),
        "evidence": r["evidence"]} for r in rows]}


def _promote(conn, fact_id: int, printer: str | None, since: str | None = None) -> dict | None:
    """Raise the fact one level when 3 supports on this printer came since its last level change."""
    fact = conn.execute("SELECT maturity, level_changed_at FROM fact WHERE id=?", (fact_id,)).fetchone()
    if fact is None or not printer or fact["maturity"] not in MATURITY[:-1]:
        return None
    count = conn.execute(
        "SELECT COUNT(*) FROM evidence WHERE fact_id=? AND direction='supports' AND printer=? "
        "AND created_at >= ?", (fact_id, printer, fact["level_changed_at"] or "")).fetchone()[0]
    if count < PROMOTE_AT:
        return None
    new = MATURITY[MATURITY.index(fact["maturity"]) + 1]
    # one microsecond after the newest evidence, so that row does not count toward the next level
    stamp = since or datetime.now().isoformat(timespec="microseconds")
    changed = (datetime.fromisoformat(stamp) + timedelta(microseconds=1)).isoformat(timespec="microseconds")
    fab_db.write(conn, "fact", "update", {"maturity": new, "level_changed_at": changed}, fact_id)
    return {"fact": fact_id, "from": fact["maturity"], "to": new}


def _check_evidence_item(conn, item: dict, seen: set) -> tuple[dict, dict]:
    if not isinstance(item, dict):
        raise FabError("--stdin-json: expected a list of objects")
    for key, value in item.items():
        if key not in EVIDENCE_KEYS:
            raise FabError(f"--stdin-json: unknown key {key!r}")
        if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float))):
            raise FabError(f"--stdin-json: {key!r} must be text or a number")
    if item.get("direction") not in ("supports", "contradicts"):
        raise FabError("direction must be supports or contradicts")
    fact_id = item.get("fact")
    if not isinstance(fact_id, int):
        raise FabError("fact must be a fact id")
    ctx = _job_context_row(conn, item.get("design"), item.get("job"))
    if ctx["status"] != "sent":
        raise FabError(f"job {ctx['job_label']!r} is not sent yet: evidence needs a sent job")
    if conn.execute("SELECT 1 FROM job_fact WHERE job_context_id=? AND fact_id=?",
                    (ctx["id"], fact_id)).fetchone() is None:
        raise FabError(f"fact {fact_id} was not applied to job {ctx['job_label']!r}")
    if (ctx["id"], fact_id) in seen or conn.execute(
            "SELECT 1 FROM evidence WHERE job_context_id=? AND fact_id=?", (ctx["id"], fact_id)).fetchone():
        raise FabError(f"job {ctx['job_label']!r} already has evidence for fact {fact_id}")
    seen.add((ctx["id"], fact_id))
    note = item.get("note")
    if note is not None:
        note = _plain_text("note", note, EVIDENCE_NOTE_LIMIT)
    return ctx, {"fact_id": fact_id, "direction": item["direction"], "note": note}


def cmd_evidence_add(conn, a) -> dict:
    if not a.stdin_json:
        raise FabError("evidence add needs --stdin-json")
    try:
        items = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        raise FabError(f"--stdin-json: not valid JSON: {exc}") from None
    if not isinstance(items, list) or not items:
        raise FabError("--stdin-json: expected a list of objects")
    seen: set = set()
    checked = [_check_evidence_item(conn, item, seen) for item in items]
    results = []
    with fab_db.write_group(conn):
        for ctx, row in checked:
            stamp = datetime.now().isoformat(timespec="microseconds")
            fab_db.write(conn, "evidence", "insert", dict(
                row, job_context_id=ctx["id"], printer=ctx["printer"], created_at=stamp))
            out = {"job": ctx["job_label"], "fact": row["fact_id"], "direction": row["direction"]}
            if row["direction"] == "supports":
                promoted = _promote(conn, row["fact_id"], ctx["printer"], stamp)
                if promoted:
                    out["promoted"] = promoted
            else:
                out["issue"] = fab_db.write(conn, "issue", "insert", {
                    "title": f"Fact {row['fact_id']} contradicted by {ctx['job_label']}",
                    "symptom": row["note"] or f"Job {ctx['job_label']} contradicted fact {row['fact_id']}",
                    "printer": ctx["printer"], "design_id": ctx["design_id"], "status": "open",
                    "opened_on": datetime.now().date().isoformat()})
            results.append(out)
    return {"results": results}


# ------------------------------------------------------------------ parser and main

def _opts(p, *names, flags=()):
    for name in names:
        p.add_argument("--" + name.replace("_", "-"), dest=name, default=None)
    for name in flags:
        p.add_argument("--" + name.replace("_", "-"), dest=name, action="store_true", default=None)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # bad input is exit 2 with a JSON error, not usage text
        raise FabError(message)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="fab")
    top = p.add_subparsers(dest="cmd", required=True)

    top.add_parser("init").set_defaults(fn=cmd_init)
    top.add_parser("undo").set_defaults(fn=cmd_undo)
    ex = top.add_parser("export")
    ex.add_argument("--table", required=True, choices=sorted(fab_db.TABLES))
    ex.set_defaults(fn=cmd_export)

    design = top.add_parser("design").add_subparsers(dest="sub", required=True)
    d = design.add_parser("add")
    _opts(d, "id", *DESIGN_FIELDS, flags=("stdin_json",))
    d.set_defaults(fn=cmd_design_add)
    d = design.add_parser("update")
    d.add_argument("design_id")
    _opts(d, *DESIGN_FIELDS, flags=("stdin_json",))
    d.add_argument("--clear", action="append", choices=DESIGN_CLEARABLE,
                   help="set an optional field back to empty; repeat for more")
    d.set_defaults(fn=cmd_design_update)
    d = design.add_parser("drop")
    d.add_argument("design_id")
    d.add_argument("--reason", required=True)
    d.set_defaults(fn=cmd_design_drop)
    d = design.add_parser("show")
    d.add_argument("design_id")
    d.set_defaults(fn=cmd_design_show)
    d = design.add_parser("list")
    _opts(d, "status", "kind")
    d.set_defaults(fn=cmd_design_list)
    link = design.add_parser("link").add_subparsers(dest="link_sub", required=True)
    d = link.add_parser("add")
    d.add_argument("design")
    _opts(d, "url", "label", flags=("stdin_json",))
    d.add_argument("--role", choices=LINK_ROLES, default=None)
    d.set_defaults(fn=cmd_design_link_add)
    d = link.add_parser("list")
    d.add_argument("design")
    d.set_defaults(fn=cmd_design_link_list)
    d = link.add_parser("remove")
    d.add_argument("link_id", type=int)
    d.set_defaults(fn=cmd_design_link_remove)

    asset = top.add_parser("asset").add_subparsers(dest="sub", required=True)
    d = asset.add_parser("add")
    _opts(d, "design", "kind", "path", "view", "job", "prompt", "source", "photos_id",
          flags=("approved", "copy", "stdin_json", "unverified"))
    d.set_defaults(fn=cmd_asset_add)
    d = asset.add_parser("update")
    d.add_argument("asset_id", type=int)
    _opts(d, "view", "kind", "job", flags=("approved", "unverified"))
    d.set_defaults(fn=cmd_asset_update)
    d = asset.add_parser("list")
    d.add_argument("--design", required=True)
    d.add_argument("--kind", default=None)
    d.set_defaults(fn=cmd_asset_list)
    d = asset.add_parser("candidates")
    d.add_argument("--design", required=True)
    d.set_defaults(fn=cmd_asset_candidates)

    d = top.add_parser("workspace")
    _opts(d, "design", "kind", "stem", "ext")
    d.set_defaults(fn=cmd_workspace)

    gen = top.add_parser("generate").add_subparsers(dest="sub", required=True)
    d = gen.add_parser("quote")
    _opts(d, "design", "tool", "budget", flags=("stdin_json",))
    d.set_defaults(fn=cmd_generate_quote)
    d = gen.add_parser("budget")
    _opts(d, "design", "credits")
    d.set_defaults(fn=cmd_generate_budget)
    d = gen.add_parser("close")
    d.add_argument("ref")
    d.set_defaults(fn=cmd_generate_close)
    d = gen.add_parser("list")
    _opts(d, "design")
    d.set_defaults(fn=cmd_generate_list)
    d = gen.add_parser("show")
    d.add_argument("ref")
    d.set_defaults(fn=cmd_generate_show)
    d = gen.add_parser("update")
    d.add_argument("ref")
    _opts(d, "status", "task_id", "asset_id")
    d.set_defaults(fn=cmd_generate_update)
    d = gen.add_parser("spend")
    _opts(d, "design")
    d.set_defaults(fn=cmd_generate_spend)

    pr = top.add_parser("printer").add_subparsers(dest="sub", required=True)
    d = pr.add_parser("discover")
    d.add_argument("--seconds", type=float, default=fab_printer.LISTEN_SECONDS)
    d.set_defaults(fn=cmd_printer_discover)
    d = pr.add_parser("add")
    d.add_argument("--name", required=True)
    d.add_argument("--fingerprint")
    d.set_defaults(fn=cmd_printer_add)
    pr.add_parser("list").set_defaults(fn=cmd_printer_list)
    d = pr.add_parser("remove")
    d.add_argument("--name", required=True)
    d.set_defaults(fn=cmd_printer_remove)
    d = pr.add_parser("profile")
    d.add_argument("target")
    d.set_defaults(fn=cmd_printer_profile)

    project = top.add_parser("project").add_subparsers(dest="sub", required=True)
    d = project.add_parser("show")
    _opts(d, "input", flags=("stdin_json",))
    d.set_defaults(fn=cmd_project_show)
    d = project.add_parser("swap")
    _opts(d, "design", "approved", flags=("stdin_json",))
    d.set_defaults(fn=cmd_project_swap)
    d = project.add_parser("add")
    _opts(d, "design", "approved", flags=("stdin_json",))
    d.set_defaults(fn=cmd_project_add)
    d = project.add_parser("build")
    _opts(d, "design", "approved", flags=("stdin_json",))
    d.set_defaults(fn=cmd_project_build)

    sl = top.add_parser("slice").add_subparsers(dest="sub", required=True)
    d = sl.add_parser("run")
    _opts(d, "design", "input", "label", "printer", flags=("as_is", "stdin_json"))
    d.set_defaults(fn=cmd_slice_run)
    d = sl.add_parser("compare")
    _opts(d, "design", "labels")
    d.set_defaults(fn=cmd_slice_compare)
    d = sl.add_parser("check")
    _opts(d, "design", "label")
    d.set_defaults(fn=cmd_slice_check)
    d = sl.add_parser("checklist")
    _opts(d, "design", "label", flags=("stdin_json",))
    d.set_defaults(fn=cmd_slice_checklist)
    d = sl.add_parser("confirm")
    _opts(d, "design", "label", flags=("stdin_json",))
    d.set_defaults(fn=cmd_slice_confirm)
    d = sl.add_parser("match-ams")
    _opts(d, "design", "label", flags=("stdin_json",))
    d.set_defaults(fn=cmd_slice_match_ams)
    d = sl.add_parser("ranges")
    _opts(d, "input", "layer", flags=("stdin_json",))
    d.set_defaults(fn=cmd_slice_ranges)
    d = sl.add_parser("list")
    _opts(d, "design")
    d.set_defaults(fn=cmd_slice_list)
    d = sl.add_parser("open")
    _opts(d, "design", "label", "job")
    d.add_argument("--role", choices=["test", "prototype", "final"], default=None)
    d.set_defaults(fn=cmd_slice_open)

    blender = top.add_parser("blender").add_subparsers(dest="sub", required=True)
    for op in fab_blender.OPS:
        d = blender.add_parser(op)
        if op == "image-prep":
            _opts(d, "design", "ratio", "flip", "contrast")
            d.add_argument("--input", dest="input", action="append", default=None)
        elif op == "paint":  # free text arrives on stdin only, never on the command line
            _opts(d, "design", "input", "border_passes", flags=("stdin_json",))
        elif op == "feature-views":
            _opts(d, "design", "input", "views", "paint_report",
                  flags=("stdin_json", "painted", "mark_unsure"))
        elif op == "paint-features":
            _opts(d, "design", "input", "views", "previous", flags=("stdin_json",))
        elif op == "cut-preview":
            _opts(d, "design", "input", "views", flags=("stdin_json",))
        elif op == "cut":
            _opts(d, "design", "input", "plan")
        elif op == "cut-check":
            _opts(d, "design", "input", "plan", "previous", flags=("stdin_json",))
            d.add_argument("--piece", dest="piece", action="append", default=None)
        elif op == "detail-find":
            _opts(d, "design", "input", "rotate", "tip_mm", "relief_mm", "face_tip_mm",
                  "face_relief_mm", "thick_mm")
        elif op == "detail-fix":
            _opts(d, "design", "input", "plan", flags=("stdin_json",))
        elif op == "base":
            _opts(d, "design", *BLEND_OPTS, "solid")
        elif op == "export":
            _opts(d, "design", *BLEND_OPTS, "format")
        else:
            _opts(d, "design", *BLEND_OPTS)
        d.set_defaults(fn=cmd_blender)

    asm = top.add_parser("assembly").add_subparsers(dest="sub", required=True)
    asm.add_parser("setup").set_defaults(fn=cmd_assembly_setup)
    d = asm.add_parser("new")
    _opts(d, "design", "kind", "slug")
    d.add_argument("--from", dest="from_slug", default=None)
    d.set_defaults(fn=cmd_assembly_new)
    d = asm.add_parser("run")
    _opts(d, *RUN_OPTS)
    d.add_argument("--set", dest="set_values", action="append", default=None)
    d.set_defaults(fn=cmd_assembly_run)
    d = asm.add_parser("record")
    _opts(d, "design", "path", "job", "name", flags=("confirmed", "supersedes"))
    d.add_argument("--from", dest="from_slug", default=None)
    d.set_defaults(fn=cmd_assembly_record)
    d = asm.add_parser("find")
    _opts(d, "kind", "printer", "material", "nozzle", "text")
    d.set_defaults(fn=cmd_assembly_find)

    d = top.add_parser("validate")
    _opts(d, "design", *VALIDATE_OPTS)
    d.set_defaults(fn=cmd_validate)

    def add_cmd(group, name, fn, *, positional=(), opts=(), flags=()):
        sp = group.add_parser(name)
        for pos in positional:
            sp.add_argument(pos, type=int)
        _opts(sp, *opts, flags=flags)
        sp.set_defaults(fn=fn)

    scope = ("printer", "nozzle", "filament", "plate", "topic", "design")
    fact = top.add_parser("fact").add_subparsers(dest="sub", required=True)
    add_cmd(fact, "add", cmd_fact_add, opts=("kind", "maturity") + tuple(FACT_FIELDS),
            flags=("unverified", "stdin_json"))
    add_cmd(fact, "update", cmd_fact_update, positional=("id",), opts=tuple(FACT_FIELDS),
            flags=("unverified", "stdin_json"))
    add_cmd(fact, "show", cmd_fact_show, positional=("id",))
    add_cmd(fact, "list", cmd_fact_list, opts=("kind", "assembly", "printer", "nozzle", "material",
                                               "filament", "role", "technique", "topic", "design",
                                               "text", "maturity"),
            flags=("needs_review", "include_superseded"))
    add_cmd(fact, "supersede", cmd_fact_supersede, positional=("id",), opts=("by",))
    add_cmd(fact, "demote", cmd_fact_demote, positional=("id",), opts=("to", "note"))
    add_cmd(fact, "review", cmd_fact_review, flags=("apply", "stdin_json"))
    d = fact.add_parser("legacy")
    d.add_argument("table", choices=["preset", "lesson"])
    d.add_argument("id", type=int)
    d.set_defaults(fn=cmd_fact_legacy)
    term = top.add_parser("term").add_subparsers(dest="sub", required=True)
    add_cmd(term, "add", cmd_term_add, flags=("stdin_json",))
    d = term.add_parser("lookup")
    d.add_argument("text")
    d.set_defaults(fn=cmd_term_lookup)
    add_cmd(term, "list", cmd_term_list)
    technique = top.add_parser("technique").add_subparsers(dest="sub", required=True)
    add_cmd(technique, "add", cmd_technique_add, flags=("stdin_json",))
    d = technique.add_parser("show")
    d.add_argument("name")
    d.set_defaults(fn=cmd_technique_show)
    add_cmd(technique, "list", cmd_technique_list)
    for alias, verbs in (("lesson", ALIAS_ADD_KEYS["lesson"]), ("preset", ALIAS_ADD_KEYS["preset"])):
        group = top.add_parser(alias).add_subparsers(dest="sub", required=True)
        add_cmd(group, "add", _alias_add(alias), opts=verbs, flags=("unverified", "stdin_json"))
        add_cmd(group, "supersede", _alias_supersede(alias), positional=("id",), opts=("by",))
        add_cmd(group, "list", _alias_list(alias), opts=scope + ("text",), flags=("include_superseded",))
    issue = top.add_parser("issue").add_subparsers(dest="sub", required=True)
    add_cmd(issue, "add", cmd_issue_add, opts=tuple(ISSUE_COLS), flags=("unverified", "stdin_json"))
    add_cmd(issue, "update", cmd_issue_update, positional=("id",), opts=tuple(ISSUE_UPDATE_COLS),
            flags=("stdin_json",))
    experiment = top.add_parser("experiment").add_subparsers(dest="sub", required=True)
    add_cmd(experiment, "add", cmd_experiment_add, opts=tuple(EXPERIMENT_COLS), flags=("stdin_json",))
    add_cmd(experiment, "update", cmd_experiment_update, positional=("id",),
            opts=tuple(EXPERIMENT_UPDATE_COLS), flags=("stdin_json",))
    light = top.add_parser("light").add_subparsers(dest="sub", required=True)
    add_cmd(light, "add", cmd_light_add, opts=tuple(LIGHT_COLS) + ("measured",), flags=("stdin_json",))
    add_cmd(light, "update", cmd_light_update, positional=("id",),
            opts=tuple(LIGHT_UPDATE_COLS) + ("measured",), flags=("stdin_json",))
    add_cmd(light, "list", cmd_light_list)
    d = light.add_parser("show")
    d.add_argument("ref")
    d.set_defaults(fn=cmd_light_show)
    d = top.add_parser("feedback")
    _opts(d, "since")
    d.set_defaults(fn=cmd_feedback)
    add_cmd(top, "recall", cmd_recall, opts=("kind", "assembly", "printer", "nozzle", "material",
                                             "filament", "role", "technique", "topic", "design",
                                             "text", "maturity"),
            flags=("needs_review", "include_superseded"))

    closeout = top.add_parser("closeout").add_subparsers(dest="sub", required=True)
    for name, fn in (("check", cmd_closeout_check), ("close", cmd_closeout_close)):
        d = closeout.add_parser(name)
        d.add_argument("design_id")
        d.set_defaults(fn=fn)
    d = closeout.add_parser("record")
    d.add_argument("design_id")
    _opts(d, "one_shot", "hand_tools", "note", flags=("stdin_json",))
    d.set_defaults(fn=cmd_closeout_record)
    d = closeout.add_parser("accept")
    d.add_argument("design_id")
    _opts(d, "note", flags=("stdin_json",))
    d.set_defaults(fn=cmd_closeout_accept)
    d = closeout.add_parser("default")
    d.add_argument("design_id")
    d.set_defaults(fn=cmd_closeout_default)

    toy = top.add_parser("toy").add_subparsers(dest="sub", required=True)
    rule = toy.add_parser("rule").add_subparsers(dest="rule_sub", required=True)
    d = rule.add_parser("list")
    d.add_argument("--all", action="store_true", default=False)
    d.set_defaults(fn=cmd_toy_rule_list)
    d = rule.add_parser("add")
    _opts(d, "slug", "title", "check_text", "stage", "max_age", "source", flags=("stdin_json",))
    d.set_defaults(fn=cmd_toy_rule_add)
    d = rule.add_parser("retire")
    d.add_argument("slug")
    d.set_defaults(fn=cmd_toy_rule_retire)

    d = toy.add_parser("check")
    d.add_argument("design_id")
    _opts(d, "stage")
    d.set_defaults(fn=cmd_toy_check)
    d = toy.add_parser("record")
    d.add_argument("design_id")
    d.add_argument("rule")
    _opts(d, "result", "job", "note", flags=("stdin_json",))
    d.set_defaults(fn=cmd_toy_record)

    ideas = top.add_parser("ideas").add_subparsers(dest="sub", required=True)
    ideas.add_parser("scan").set_defaults(fn=cmd_ideas_scan)
    d = ideas.add_parser("import")
    _opts(d, "design", "kind")
    d.add_argument("--photo", action="append", default=None)
    d.set_defaults(fn=cmd_ideas_import)
    d = top.add_parser("photos").add_subparsers(dest="sub", required=True).add_parser("selection")
    _opts(d, "design", "kind")
    d.set_defaults(fn=cmd_photos_selection)
    d = top.add_parser("gallery").add_subparsers(dest="sub", required=True).add_parser("export")
    d.add_argument("design_id")
    d.set_defaults(fn=cmd_gallery_export)

    job = top.add_parser("job").add_subparsers(dest="sub", required=True)
    d = job.add_parser("link")
    d.add_argument("--design", required=True)
    d.add_argument("--job", required=True)
    d.add_argument("--role", required=True, choices=["test", "prototype", "final"])
    d.add_argument("--unverified", action="store_true")
    d.set_defaults(fn=cmd_job_link)
    d = job.add_parser("candidates")
    d.add_argument("--design", required=True)
    d.set_defaults(fn=cmd_job_candidates)
    d = job.add_parser("sent")
    _opts(d, "design", "job", "path")
    d.set_defaults(fn=cmd_job_sent)
    d = job.add_parser("answer")
    _opts(d, "design", "job", flags=("stdin_json",))
    d.set_defaults(fn=cmd_job_answer)
    d = job.add_parser("context")
    _opts(d, "design", "job")
    d.set_defaults(fn=cmd_job_context)
    d = job.add_parser("pending")
    _opts(d, "design")
    d.set_defaults(fn=cmd_job_pending)
    d = job.add_parser("outcome")
    _opts(d, "design", "job", "outcome", "note")
    d.set_defaults(fn=cmd_job_outcome)
    d = job.add_parser("check")
    _opts(d, "design", "job")
    d.set_defaults(fn=cmd_job_check)
    sell = top.add_parser("sell").add_subparsers(dest="sub", required=True)
    d = sell.add_parser("show")
    d.add_argument("--design", required=True)
    d.set_defaults(fn=cmd_sell_show)
    d = sell.add_parser("set")
    d.add_argument("--design", required=True)
    d.add_argument("--answer", required=True)
    d.add_argument("--stdin-json", action="store_true")
    d.set_defaults(fn=cmd_sell_set)
    d = sell.add_parser("list")
    d.add_argument("--answer")
    d.add_argument("--recheck", action="store_true")
    d.set_defaults(fn=cmd_sell_list)
    files = top.add_parser("files").add_subparsers(dest="sub", required=True)
    d = files.add_parser("final")
    d.add_argument("--design", required=True)
    d.add_argument("--path", nargs="+", action="extend")
    d.add_argument("--stdin-json", action="store_true")
    d.set_defaults(fn=cmd_files_final)
    d = files.add_parser("show")
    d.add_argument("--design", required=True, nargs="+", action="extend")
    d.add_argument("--out")
    d.set_defaults(fn=cmd_files_show)
    d = files.add_parser("find")
    d.add_argument("--stdin-json", action="store_true")
    d.set_defaults(fn=cmd_files_find)
    d = files.add_parser("open")
    d.add_argument("--design", required=True)
    d.add_argument("--asset")
    d.set_defaults(fn=cmd_files_open)
    ev = top.add_parser("evidence").add_subparsers(dest="sub", required=True)
    d = ev.add_parser("add")
    _opts(d, flags=("stdin_json",))
    d.set_defaults(fn=cmd_evidence_add)
    return p


def _backup_note() -> None:
    """Back up fab.db after a committed write. Prints one stderr line; never changes the exit code."""
    try:
        if fab_db.backup_dir() is None:
            note = "skipped: no backup folder configured"
        else:
            note = str(fab_db.backup())
    except Exception as exc:  # the write is committed: any backup fault is only a note
        note = f"failed: {exc}"
    print(json.dumps({"backup": note}), file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    conn = None
    changed = False
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as exc:  # --help or a bad argument
            return int(exc.code or 0)
        conn = fab_db.connect()
        baseline = conn.total_changes  # the migration run at connect counts too
        result = args.fn(conn, args)
        conn.commit()
        changed = conn.total_changes > baseline
    except FabError as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except (fab_printer.PrinterError, fab_slice.SliceError) as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except OSError as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": f"file error: {exc}"}), file=sys.stderr)
        return 1
    except (FabDbError, sqlite3.Error) as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": f"database error: {exc}"}), file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    if changed:
        _backup_note()
    if isinstance(result, str):
        sys.stdout.write(result)
    else:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

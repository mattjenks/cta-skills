#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Command line for the fabrication database: designs, assets and job links. Standard library only.

Prints one JSON object on stdout (`export` prints CSV). Exit 0 done, 1 database or tool failure,
2 bad input; an error is `{"error": ...}` on stderr.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import fab_db
from fab_db import FabDbError, FabError

PHOTOS_ID_RE = re.compile(
    r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/L0/\d{3}$")
CSV_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")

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

DESIGN_FIELDS = ("title", "kind", "origin", "status", "brief", "source_url", "license", "kb_ref")
DESIGN_ADD_KEYS = {"id", *DESIGN_FIELDS}
DESIGN_UPDATE_KEYS = set(DESIGN_FIELDS)
ASSET_ADD_KEYS = {"design", "kind", "path", "view", "job", "prompt", "source", "photos_id",
                  "approved", "copy"}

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
        if value is not None and not isinstance(value, (str, int, bool)):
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
    if not fab_db.DESIGN_ID_RE.match(design_id):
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
    if photos_id is not None and not PHOTOS_ID_RE.match(photos_id):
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
            folder = root / KIND_FOLDERS[kind] / design_id
            fab_db.inside_workspace(folder)  # before mkdir, so a symlinked folder writes nothing outside
            folder.mkdir(parents=True, exist_ok=True)
            fab_db.inside_workspace(folder)  # after mkdir, so a symlinked folder is caught
            ext = resolved.suffix.lower()
            target, out = fab_db.next_free(folder, f"{design_id}-{kind}", ext if EXT_RE.match(ext) else "")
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


def cmd_asset_add(conn, a) -> dict:
    read_stdin_json(a, ASSET_ADD_KEYS)
    _need(a, "design", "kind", "path")
    asset_id = add_asset(conn, a.design, a.kind, Path(a.path), view=a.view or "none", job=a.job,
                         prompt=a.prompt, source=a.source or "file", photos_id=a.photos_id,
                         approved=bool(a.approved), copy=bool(a.copy))
    row = conn.execute("SELECT path, version FROM asset WHERE id=?", (asset_id,)).fetchone()
    return {"asset_id": asset_id, "path": row["path"], "version": row["version"]}


def cmd_asset_update(conn, a) -> dict:
    values = {}
    if a.view is not None:
        values["view"] = a.view
    if a.kind is not None:
        values["kind"] = a.kind
    if a.job is not None:
        values["job_label"] = a.job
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


# ------------------------------------------------------------------ designs

def cmd_init(conn, a) -> dict:
    return {"db": str(fab_db.db_path()), "user_version": conn.execute("PRAGMA user_version").fetchone()[0]}


def cmd_design_add(conn, a) -> dict:
    read_stdin_json(a, DESIGN_ADD_KEYS)
    _need(a, "id", "title", "kind")
    _check_design_id(a.id)
    if a.status == "closed":
        raise FabError("a design is closed only by closeout close")
    values = {"design_id": a.id}
    values.update({f: getattr(a, f) for f in DESIGN_FIELDS if getattr(a, f) is not None})
    fab_db.write(conn, "design", "insert", values)
    return {"design": _design_row(conn, a.id)}


def cmd_design_update(conn, a) -> dict:
    read_stdin_json(a, DESIGN_UPDATE_KEYS)
    _design_row(conn, a.design_id)
    if a.status == "closed":
        raise FabError("a design is closed only by closeout close: use closeout close")
    values = {f: getattr(a, f) for f in DESIGN_FIELDS if getattr(a, f) is not None}
    if not values:
        raise FabError("nothing to update")
    fab_db.write(conn, "design", "update", values, _design_row(conn, a.design_id)["id"])
    return {"design": _design_row(conn, a.design_id)}


def cmd_design_drop(conn, a) -> dict:
    row = _design_row(conn, a.design_id)
    fab_db.write(conn, "design", "update", {"status": "dropped", "drop_reason": a.reason}, row["id"])
    return {"design": _design_row(conn, a.design_id)}


def cmd_design_show(conn, a) -> dict:
    design = _design_row(conn, a.design_id)
    assets = conn.execute("SELECT * FROM asset WHERE design_id=? ORDER BY id", (a.design_id,)).fetchall()
    jobs = conn.execute("SELECT * FROM design_job WHERE design_id=? ORDER BY seq", (a.design_id,)).fetchall()
    return {"design": design, "assets": [dict(r) for r in assets], "jobs": [dict(r) for r in jobs],
            "missing_views": fab_db.missing_views(conn, a.design_id)}


def cmd_design_list(conn, a) -> dict:
    rows = conn.execute(
        "SELECT * FROM design WHERE (? IS NULL OR status=?) AND (? IS NULL OR kind=?) ORDER BY id",
        (a.status, a.status, a.kind, a.kind)).fetchall()
    return {"designs": [dict(r) for r in rows]}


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

    asset = top.add_parser("asset").add_subparsers(dest="sub", required=True)
    d = asset.add_parser("add")
    _opts(d, "design", "kind", "path", "view", "job", "prompt", "source", "photos_id",
          flags=("approved", "copy", "stdin_json"))
    d.set_defaults(fn=cmd_asset_add)
    d = asset.add_parser("update")
    d.add_argument("asset_id", type=int)
    _opts(d, "view", "kind", "job", flags=("approved",))
    d.set_defaults(fn=cmd_asset_update)
    d = asset.add_parser("list")
    d.add_argument("--design", required=True)
    d.add_argument("--kind", default=None)
    d.set_defaults(fn=cmd_asset_list)

    job = top.add_parser("job").add_subparsers(dest="sub", required=True)
    d = job.add_parser("link")
    d.add_argument("--design", required=True)
    d.add_argument("--job", required=True)
    d.add_argument("--role", required=True, choices=["test", "prototype", "final"])
    d.add_argument("--unverified", action="store_true")
    d.set_defaults(fn=cmd_job_link)
    return p


def main(argv: list[str] | None = None) -> int:
    conn = None
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as exc:  # --help or a bad argument
            return int(exc.code or 0)
        conn = fab_db.connect()
        result = args.fn(conn, args)
        conn.commit()
    except FabError as exc:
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
    if isinstance(result, str):
        sys.stdout.write(result)
    else:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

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
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import fab_db
import fab_photos
from fab_db import FabDbError, FabError

PHOTOS_ID_RE = re.compile(
    r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/L0/[0-9]{3}")
CSV_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
STEM_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
WORKSPACE_EXTS = {"md", "txt", "png", "jpg", "csv", "json"}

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


# ------------------------------------------------------------------ knowledge: lessons, issues, experiments, presets

# option name -> column, per table
LESSON_COLS = {"topic": "topic", "statement": "statement", "printer": "printer", "nozzle": "nozzle_mm",
               "filament": "filament", "plate": "plate", "firmware": "firmware",
               "confidence": "confidence", "origin": "origin", "evidence": "evidence",
               "evidence_job": "evidence_job", "checked_on": "checked_on", "design": "design_id",
               "source_ref": "source_ref"}
ISSUE_COLS = {"title": "title", "symptom": "symptom", "observed": "observed", "inferred": "inferred",
              "printer": "printer", "design": "design_id", "status": "status", "source_ref": "source_ref"}
ISSUE_UPDATE_COLS = {"status": "status", "observed": "observed", "inferred": "inferred",
                     "resolution_lesson": "resolution_lesson", "closed_on": "closed_on"}
EXPERIMENT_COLS = {"variable": "variable", "issue": "issue_id", "design": "design_id",
                   "before": "before_value", "after": "after_value", "expected": "expected",
                   "observed": "observed", "verdict": "verdict", "job": "job_label", "lesson": "lesson_id"}
EXPERIMENT_UPDATE_COLS = {"observed": "observed", "verdict": "verdict", "job": "job_label",
                          "lesson": "lesson_id"}
PRESET_COLS = {"name": "name", "tab": "tab", "field": "field", "value": "value", "section": "section",
               "unit": "unit", "printer": "printer", "nozzle": "nozzle_mm", "filament": "filament",
               "plate": "plate", "when": "when_set", "job": "validated_by_job",
               "confidence": "confidence", "origin": "origin", "checked_on": "checked_on",
               "source_ref": "source_ref"}
INT_OPTIONS = {"issue", "lesson", "resolution_lesson"}
REF_OPTIONS = {"printer", "filament", "evidence_job", "job", "issue", "lesson", "resolution_lesson", "design"}
REF_KINDS = {"printer": "printer", "filament": "filament", "evidence_job": "job", "job": "job"}

# Fixed statements with named parameters; recall and list bind every value, none is spliced in.
_SCOPE = ("(:printer IS NULL OR printer IS NULL OR printer = :printer COLLATE NOCASE) "
          "AND (:nozzle IS NULL OR nozzle_mm IS NULL OR nozzle_mm = :nozzle) "
          "AND (:filament IS NULL OR filament IS NULL OR filament = :filament COLLATE NOCASE) "
          "AND (:plate IS NULL OR plate IS NULL OR plate = :plate COLLATE NOCASE) ")
_RECALL_SQL = {
    "lesson": "SELECT * FROM lesson WHERE " + _SCOPE +
              "AND (:topic IS NULL OR topic = :topic COLLATE NOCASE) "
              "AND (:design IS NULL OR design_id IS NULL OR design_id = :design) "
              "AND (:superseded OR superseded_by IS NULL) "
              "AND (:pat IS NULL OR topic LIKE :pat ESCAPE '\\' OR statement LIKE :pat ESCAPE '\\' "
              "OR evidence LIKE :pat ESCAPE '\\' OR firmware LIKE :pat ESCAPE '\\') ORDER BY id",
    "issue": "SELECT * FROM issue WHERE (:printer IS NULL OR printer IS NULL OR printer = :printer COLLATE NOCASE) "
             "AND (:design IS NULL OR design_id IS NULL OR design_id = :design) "
             "AND (:pat IS NULL OR title LIKE :pat ESCAPE '\\' OR symptom LIKE :pat ESCAPE '\\' "
             "OR observed LIKE :pat ESCAPE '\\' OR inferred LIKE :pat ESCAPE '\\') ORDER BY id",
    "experiment": "SELECT * FROM experiment WHERE (:design IS NULL OR design_id IS NULL OR design_id = :design) "
                  "AND (:pat IS NULL OR variable LIKE :pat ESCAPE '\\' OR before_value LIKE :pat ESCAPE '\\' "
                  "OR after_value LIKE :pat ESCAPE '\\' OR expected LIKE :pat ESCAPE '\\' "
                  "OR observed LIKE :pat ESCAPE '\\') ORDER BY id",
    "preset": "SELECT * FROM preset WHERE " + _SCOPE +
              "AND (:superseded OR superseded_by IS NULL) "
              "AND (:pat IS NULL OR name LIKE :pat ESCAPE '\\' OR tab LIKE :pat ESCAPE '\\' "
              "OR section LIKE :pat ESCAPE '\\' OR field LIKE :pat ESCAPE '\\' "
              "OR value LIKE :pat ESCAPE '\\') ORDER BY id",
}
_DANGLING_COLUMNS = {
    "lesson": (("printer", "printer"), ("filament", "filament"), ("evidence_job", "job")),
    "issue": (("printer", "printer"),),
    "experiment": (("job_label", "job"),),
    "preset": (("printer", "printer"), ("filament", "filament"), ("validated_by_job", "job")),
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
         one_of: tuple = (), defaults: dict | None = None) -> dict:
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
    values = dict(defaults or {})
    values.update(_collect(a, cols))
    if unverified:
        values["unverified"] = _check_refs(a, cols, True)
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


def cmd_lesson_add(conn, a) -> dict:
    return {"lesson": _add(conn, a, "lesson", LESSON_COLS, ("topic", "statement"))}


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


def cmd_preset_add(conn, a) -> dict:
    return {"preset": _add(conn, a, "preset", PRESET_COLS, ("name", "tab", "field", "value"))}


def cmd_lesson_supersede(conn, a) -> dict:
    return _supersede(conn, a, "lesson")


def cmd_preset_supersede(conn, a) -> dict:
    return _supersede(conn, a, "preset")


def _like(text: str | None) -> str | None:
    if text is None:
        return None
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _params(a) -> dict:
    return {"printer": a.printer, "nozzle": _coerce("nozzle", a.nozzle), "filament": a.filament,
            "plate": a.plate, "topic": a.topic, "design": a.design,
            "superseded": 1 if a.include_superseded else 0, "pat": _like(a.text)}


def _fetch(conn, a, *tables: str) -> dict:
    params = _params(a)
    return {t: [dict(r) for r in conn.execute(_RECALL_SQL[t], params)] for t in tables}


def cmd_lesson_list(conn, a) -> dict:
    return {"lessons": _fetch(conn, a, "lesson")["lesson"]}


def cmd_preset_list(conn, a) -> dict:
    return {"presets": _fetch(conn, a, "preset")["preset"]}


def cmd_recall(conn, a) -> dict:
    got = _fetch(conn, a, "lesson", "issue", "experiment", "preset")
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
    return {"lessons": got["lesson"], "issues": got["issue"], "experiments": got["experiment"],
            "presets": got["preset"], "dangling": dangling}


# ------------------------------------------------------------------ close-out

GALLERY_ORDER = {"reference": 0, "idea_photo": 0, "concept": 1, "prototype_photo": 2, "final_photo": 3}


def _gallery_set(conn, design: dict) -> list[dict]:
    rows = conn.execute(
        "SELECT id, path, kind, view, approved, version, gallery_at FROM asset WHERE design_id=? "
        "AND kind IN ('reference','idea_photo','concept','prototype_photo','final_photo') ORDER BY id",
        (design["design_id"],)).fetchall()
    latest: dict[str, sqlite3.Row] = {}
    for r in rows:  # the latest approved concept per view: highest version, then newest
        if r["kind"] == "concept" and r["approved"]:
            best = latest.get(r["view"])
            if best is None or (r["version"], r["id"]) > (best["version"], best["id"]):
                latest[r["view"]] = r
    keep = [r for r in rows if r["kind"] != "concept" or latest.get(r["view"]) is r]
    keep.sort(key=lambda r: (GALLERY_ORDER[r["kind"]], r["id"]))
    out = []
    for r in keep:
        keywords = [design["design_id"], r["kind"]] + ([] if r["view"] == "none" else [r["view"]])
        out.append({"asset_id": r["id"], "path": r["path"], "kind": r["kind"], "view": r["view"],
                    "keywords": keywords, "description": f"{design['title']}: {r['kind']} {r['view']}",
                    "exported": bool(r["gallery_at"])})
    return out


def _closeout_state(conn, design_id: str) -> dict:
    design = _design_row(conn, design_id)
    jobs = conn.execute("SELECT * FROM design_job WHERE design_id=? ORDER BY seq", (design_id,)).fetchall()
    missing = fab_db.missing_views(conn, design_id)
    ready = (not missing and bool(jobs) and design["one_shot"] is not None
             and design["hand_tools"] is not None)
    return {"design": design, "missing_views": missing, "jobs": [dict(j) for j in jobs],
            "one_shot": design["one_shot"], "hand_tools": design["hand_tools"],
            "gallery_set": _gallery_set(conn, design), "ready": ready}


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
    values = {"one_shot": _yes_no("one-shot", a.one_shot), "hand_tools": _yes_no("hand-tools", a.hand_tools)}
    if a.note is not None:
        values["one_shot_note"] = a.note
    fab_db.write(conn, "design", "update", values, _design_row(conn, a.design_id)["id"])
    design = _design_row(conn, a.design_id)
    return {"design": design}


def cmd_closeout_close(conn, a) -> dict:
    state = _closeout_state(conn, a.design_id)
    design = state["design"]
    if design["status"] in ("dropped", "closed"):
        raise FabError(f"design {a.design_id} is already {design['status']}")
    problems = []
    if state["missing_views"]:
        problems.append("missing final photo views: " + ", ".join(state["missing_views"]))
    if not state["jobs"]:
        problems.append("no job linked: use job link")
    if design["one_shot"] is None:
        problems.append("no --one-shot answer: use closeout record")
    if design["hand_tools"] is None:
        problems.append("no --hand-tools answer: use closeout record")
    if problems:
        raise FabError("cannot close " + a.design_id + ": " + "; ".join(problems))
    fab_db.write(conn, "design", "update", {
        "status": "closed", "closed_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}, design["id"])
    return {"design": _design_row(conn, a.design_id)}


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

    d = top.add_parser("workspace")
    _opts(d, "design", "kind", "stem", "ext")
    d.set_defaults(fn=cmd_workspace)

    def add_cmd(group, name, fn, *, positional=(), opts=(), flags=()):
        sp = group.add_parser(name)
        for pos in positional:
            sp.add_argument(pos, type=int)
        _opts(sp, *opts, flags=flags)
        sp.set_defaults(fn=fn)

    scope = ("printer", "nozzle", "filament", "plate", "topic", "design")
    lesson = top.add_parser("lesson").add_subparsers(dest="sub", required=True)
    add_cmd(lesson, "add", cmd_lesson_add, opts=tuple(LESSON_COLS), flags=("unverified", "stdin_json"))
    add_cmd(lesson, "supersede", cmd_lesson_supersede, positional=("id",), opts=("by",))
    add_cmd(lesson, "list", cmd_lesson_list, opts=scope + ("text",), flags=("include_superseded",))
    issue = top.add_parser("issue").add_subparsers(dest="sub", required=True)
    add_cmd(issue, "add", cmd_issue_add, opts=tuple(ISSUE_COLS), flags=("unverified", "stdin_json"))
    add_cmd(issue, "update", cmd_issue_update, positional=("id",), opts=tuple(ISSUE_UPDATE_COLS),
            flags=("stdin_json",))
    experiment = top.add_parser("experiment").add_subparsers(dest="sub", required=True)
    add_cmd(experiment, "add", cmd_experiment_add, opts=tuple(EXPERIMENT_COLS), flags=("stdin_json",))
    add_cmd(experiment, "update", cmd_experiment_update, positional=("id",),
            opts=tuple(EXPERIMENT_UPDATE_COLS), flags=("stdin_json",))
    preset = top.add_parser("preset").add_subparsers(dest="sub", required=True)
    add_cmd(preset, "add", cmd_preset_add, opts=tuple(PRESET_COLS), flags=("unverified", "stdin_json"))
    add_cmd(preset, "supersede", cmd_preset_supersede, positional=("id",), opts=("by",))
    add_cmd(preset, "list", cmd_preset_list, opts=scope + ("text",), flags=("include_superseded",))
    add_cmd(top, "recall", cmd_recall, opts=scope + ("text",), flags=("include_superseded",))

    closeout = top.add_parser("closeout").add_subparsers(dest="sub", required=True)
    for name, fn in (("check", cmd_closeout_check), ("close", cmd_closeout_close)):
        d = closeout.add_parser(name)
        d.add_argument("design_id")
        d.set_defaults(fn=fn)
    d = closeout.add_parser("record")
    d.add_argument("design_id")
    _opts(d, "one_shot", "hand_tools", "note", flags=("stdin_json",))
    d.set_defaults(fn=cmd_closeout_record)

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

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Connection, paths, writes and undo for the fabrication database. Standard library only.

Database: `<fab dir>/fab.db`. The fab dir is `CTA_FABRICATION_DIR` if set, else `[fabrication] dir` in
`CTA_CONFIG` or `~/.config/cta/config.toml` (absolute, `~` expanded, no `..`), else
`~/.local/share/cta/fabrication`. The workspace works the same way (`CTA_FABRICATION_WORKSPACE`,
`[fabrication] workspace`, `~/ai-3d-printing`).

Exit codes for callers: FabError is bad input (2); FabDbError is a database or tool failure (1).
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import tempfile
import tomllib
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Literal

KEEP_DAYS = 7
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BUSY_TIMEOUT_MS = 5000  # keep in step with the literal PRAGMA busy_timeout=5000 below
DESIGN_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")
REQUIRED_VIEWS = ("front", "back", "right")
TABLES = frozenset({"design", "design_job", "design_link", "asset", "issue", "experiment", "light_source",
                    "fact", "fact_condition", "technique", "technique_condition", "term", "job_context",
                    "job_material", "job_technique", "job_fact", "evidence", "assembly", "assembly_param",
                    "design_assembly", "job_assembly", "toy_rule", "design_toy_check"})
IDENTITY_COLUMNS = frozenset({"id", "created_at"})  # never rewritten by an update


class FabError(Exception):
    """Bad input: exit 2."""


class FabDbError(Exception):
    """Database or tool failure: exit 1."""


# ---------------------------------------------------------------- locations

def _config_path() -> Path:
    env = os.environ.get("CTA_CONFIG")
    return Path(env) if env else Path.home() / ".config/cta/config.toml"


def _config_section() -> dict:
    try:
        section = tomllib.loads(_config_path().read_text()).get("fabrication", {})
    except (OSError, tomllib.TOMLDecodeError, AttributeError, UnicodeDecodeError):
        return {}
    return section if isinstance(section, dict) else {}


def _expand(raw: str) -> Path:
    try:
        return Path(raw).expanduser()
    except RuntimeError as exc:  # "~nosuchuser" or no home directory
        raise FabError(f"cannot expand path {raw!r}: {exc}") from exc


def _location(env_name: str, key: str, default: Path) -> Path:
    env = os.environ.get(env_name)
    if env:
        return Path(env)
    raw = _config_section().get(key)
    if raw is None:
        return default
    if not isinstance(raw, str) or not raw:
        raise FabError(f"[fabrication] {key} must be a non-empty path")
    path = _expand(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise FabError(f"[fabrication] {key} must be absolute and contain no '..'")
    return path


def fab_dir() -> Path:
    return _location("CTA_FABRICATION_DIR", "dir", Path.home() / ".local/share/cta/fabrication")


def db_path() -> Path:
    return fab_dir() / "fab.db"


def _config_dir(section: dict, key: str, label: str) -> Path | None:
    raw = section.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise FabError(f"[{label}] {key} must be a non-empty path")
    path = _expand(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise FabError(f"[{label}] {key} must be absolute and contain no '..'")
    return path


def backup_dir() -> Path | None:
    """Folder for fab.db backups: env, then [fabrication] backup_dir, then next to the telemetry
    backup folder. None when none is set. Raises FabError for a bad config path."""
    env = os.environ.get("CTA_FABRICATION_BACKUP_DIR")
    if env:
        return Path(env)
    own = _config_dir(_config_section(), "backup_dir", "fabrication")
    if own is not None:
        return own
    try:
        telemetry = tomllib.loads(_config_path().read_text()).get("telemetry", {})
    except (OSError, tomllib.TOMLDecodeError, AttributeError, UnicodeDecodeError):
        return None
    if not isinstance(telemetry, dict):
        return None
    base = _config_dir(telemetry, "backup_dir", "telemetry")
    return base.parent / "fabrication" if base is not None else None


def backup(src: Path | None = None, day: date | None = None) -> Path:
    """Zip a copy of fab.db to <backup_dir>/fab-<day>.zip and drop copies older than KEEP_DAYS.

    Reads the source read-only through SQLite's online backup in a local temporary folder, checks the
    copy with `PRAGMA integrity_check`, zips it and renames the zip into place. Only `fab-<date>.db`
    and `fab-<date>.zip` names are pruned, and the copy just written is never one of them.
    Raises FabDbError on any failure.
    """
    src = Path(src) if src is not None else db_path()
    day = day or date.today()
    folder = backup_dir()
    if folder is None:
        raise FabDbError("no backup folder configured")
    if not src.is_file():
        raise FabDbError("fab.db does not exist")
    target = folder / f"fab-{day.isoformat()}.zip"
    # The process id keeps this apart from the nightly job, which writes to the same folder.
    tmp = folder / f".fab-{day.isoformat()}.{os.getpid()}.zip.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory() as local:
            snapshot = Path(local) / "fab.db"
            source = sqlite3.connect("file:" + urllib.parse.quote(str(src)) + "?mode=ro", uri=True)
            copy = sqlite3.connect(snapshot)
            try:
                source.backup(copy)
                result = copy.execute("PRAGMA integrity_check").fetchall()
            finally:
                copy.close()
                source.close()
            if result != [("ok",)]:
                raise FabDbError(f"backup failed the integrity check: {result[:1]}")
            # 600 from the first byte: a copy is as private as the database
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
                    zf.write(snapshot, "fab.db")
        with zipfile.ZipFile(tmp) as zf:
            if zf.testzip() is not None:
                raise FabDbError("backup failed the zip check")
        os.replace(tmp, target)
        _prune_backups(folder, day - timedelta(days=KEEP_DAYS))
    except (sqlite3.Error, OSError, ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise FabDbError(f"backup failed: {exc}") from exc
    finally:
        with contextlib.suppress(OSError, ValueError):
            tmp.unlink(missing_ok=True)
    return target


def _prune_backups(folder: Path, cutoff: date) -> None:
    for path in folder.iterdir():
        match = re.fullmatch(r"fab-(\d{4}-\d{2}-\d{2})\.(?:db|zip)", path.name)
        if not match:
            continue
        try:
            dated = date.fromisoformat(match.group(1))
        except ValueError:  # not a date, so not one of ours
            continue
        if dated < cutoff:
            path.unlink(missing_ok=True)


def workspace() -> Path:
    return _location("CTA_FABRICATION_WORKSPACE", "workspace", Path.home() / "ai-3d-printing")


def albums() -> dict[str, str]:
    section = _config_section()
    out = {}
    for key, name, default in (("ideas", "ideas_album", "3D Print Ideas"),
                               ("gallery", "gallery_album", "3D Print Gallery")):
        value = section.get(name)
        out[key] = value if isinstance(value, str) and value.strip() else default
    return out


def inside_workspace(path: str | Path) -> Path:
    """Resolve `path` (relative paths are taken from the workspace) and refuse anything outside it."""
    root = workspace().resolve()
    resolved = (root / Path(path)).resolve()
    if resolved != root and not resolved.is_relative_to(root):
        raise FabError("path is outside the workspace")
    return resolved


def next_free(dir: Path, stem: str, ext: str) -> tuple[Path, BinaryIO]:
    """Open `<stem>-<n><ext>` in `dir` with "xb", from n = 1, so an existing file is never overwritten."""
    folder = inside_workspace(dir)
    n = 1
    while True:
        target = folder / f"{stem}-{n}{ext}"
        try:
            return target, open(target, "xb")
        except FileExistsError:
            n += 1


# ---------------------------------------------------------------- connection, migrations

def _migration_files() -> list[tuple[int, Path]]:
    found = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        m = re.match(r"(\d+)-", path.name)
        if m:
            found.append((int(m.group(1)), path))
    return sorted(found)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every migration above `PRAGMA user_version`, each in one transaction."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    pending = [(v, p) for v, p in _migration_files() if v > current]
    if not pending:
        return current
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        for version, path in pending:
            try:
                conn.executescript(f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {version};")
                violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    first = violations[0]
                    raise FabDbError(f"migration {path.name} left a foreign key violation in "
                                     f"{first[0]} (row {first[1]}, references {first[2]})")
                conn.execute("COMMIT")
            except (sqlite3.Error, FabDbError) as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, FabDbError):
                    raise
                raise FabDbError(f"migration {path.name} failed: {exc}") from exc
            current = version
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    return current


def connect(path: Path | None = None, *, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path) if path is not None else db_path()
    if readonly:
        uri = "file:" + urllib.parse.quote(str(path)) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn
    folder = path.parent
    if not folder.exists():
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    return conn


# ---------------------------------------------------------------- writes and undo

def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _columns(conn: sqlite3.Connection, table: str, exc: type[Exception] = FabError) -> list[str]:
    if table not in TABLES:
        raise exc(f"unknown table: {table}")
    return [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))]


def _check_keys(conn, table, keys, exc: type[Exception] = FabError) -> list[str]:
    allowed = set(_columns(conn, table, exc))
    keys = list(keys)
    bad = [k for k in keys if k not in allowed]
    if bad:
        raise exc(f"{table}: unknown column {bad[0]!r}")
    return keys


# Prebuilt per-table statements (module-load constants from the fixed TABLES set, never built from input).
_SELECT_SQL = {t: "SELECT * FROM " + _quote(t) + " WHERE id=?" for t in TABLES}
_DELETE_SQL = {t: "DELETE FROM " + _quote(t) + " WHERE id=?" for t in TABLES}


def _insert_sql(table: str, cols: list[str]) -> str:
    return (f"INSERT INTO {_quote(table)} ({', '.join(map(_quote, cols))}) "
            f"VALUES ({', '.join('?' * len(cols))})")


def _update_sql(table: str, cols: list[str]) -> str:
    return f"UPDATE {_quote(table)} SET {', '.join(_quote(c) + '=?' for c in cols)} WHERE id=?"


def _begin(conn: sqlite3.Connection) -> None:
    """Releasing an outermost savepoint commits, so open the caller's transaction first."""
    if not conn.in_transaction:
        conn.execute("BEGIN")


def _row(conn, table: str, row_id: int) -> dict | None:
    r = conn.execute(_SELECT_SQL[table], (row_id,)).fetchone()
    return dict(r) if r else None


_BATCHES: dict[int, int] = {}  # id(conn) -> open write group's batch number


@contextlib.contextmanager
def write_group(conn: sqlite3.Connection):
    """Tag every `write` inside the block with one batch number so `undo` reverts them together.

    A nested group joins the outer one.
    """
    key = id(conn)
    if key in _BATCHES:
        yield _BATCHES[key]
        return
    batch = conn.execute("SELECT COALESCE(MAX(batch), 0) + 1 FROM change_log").fetchone()[0]
    _BATCHES[key] = batch
    try:
        yield batch
    finally:
        del _BATCHES[key]


def _log(conn, table, row_id, op, before, after) -> None:
    conn.execute(
        "INSERT INTO change_log(table_name, row_id, op, before_json, after_json, at, batch)"
        " VALUES (?,?,?,?,?,?,?)",
        (table, row_id, op, None if before is None else json.dumps(before),
         None if after is None else json.dumps(after), _now(), _BATCHES.get(id(conn))))


def write(conn: sqlite3.Connection, table: str, op: Literal["insert", "update", "delete"],
          values: dict, row_id: int | None = None) -> int:
    """Run one insert, update or delete and log it in `change_log`, in the caller's transaction.

    Table and column names are checked against `TABLES` and `PRAGMA table_info` and double-quoted;
    values are bound.
    """
    cols = _check_keys(conn, table, values)
    if op not in ("insert", "update", "delete"):
        raise FabError(f"unknown op: {op}")
    if op != "insert" and row_id is None:
        raise FabError(f"{op} needs a row id")
    if op == "update":
        locked = [c for c in cols if c in IDENTITY_COLUMNS]
        if locked:
            raise FabError(f"{locked[0]} cannot be changed")
        if not cols:
            raise FabError("nothing to update")
    _begin(conn)
    conn.execute("SAVEPOINT fab_write")
    try:
        if op == "insert":
            cur = conn.execute(_insert_sql(table, cols), [values[c] for c in cols])
            row_id = cur.lastrowid
            _log(conn, table, row_id, "insert", None, _row(conn, table, row_id))
        elif op == "update":
            before = _row(conn, table, row_id)
            if before is None:
                raise FabError(f"{table} row {row_id} not found")
            new = dict(values)
            if "updated_at" in _columns(conn, table):  # design_assembly has no such column
                new.setdefault("updated_at", _now())
            ucols = list(new)
            conn.execute(_update_sql(table, ucols), [new[c] for c in ucols] + [row_id])
            _log(conn, table, row_id, "update", before, _row(conn, table, row_id))
        else:
            before = _row(conn, table, row_id)
            if before is None:
                raise FabError(f"{table} row {row_id} not found")
            conn.execute(_DELETE_SQL[table], (row_id,))
            _log(conn, table, row_id, "delete", before, None)
        conn.execute("RELEASE fab_write")
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK TO fab_write")
        conn.execute("RELEASE fab_write")
        raise FabError(f"{table}: {exc}") from exc
    except BaseException:
        conn.execute("ROLLBACK TO fab_write")
        conn.execute("RELEASE fab_write")
        raise
    return row_id


def _undo_entry(conn: sqlite3.Connection, entry: sqlite3.Row) -> dict:
    """Revert one change_log row and remove it. Returns that row."""
    table, row_id, op = entry["table_name"], entry["row_id"], entry["op"]
    try:
        before = json.loads(entry["before_json"]) if entry["before_json"] else None
        after = json.loads(entry["after_json"]) if entry["after_json"] else None
    except json.JSONDecodeError as exc:
        raise FabDbError("change_log row is not valid JSON") from exc
    _columns(conn, table, FabDbError)  # table allowlist, so a tampered log row cannot name another table
    if op not in ("insert", "update", "delete"):
        raise FabDbError(f"change_log row has unknown op {op!r}")
    for side in (before, after):
        if side is not None:
            if not isinstance(side, dict):
                raise FabDbError("change_log row is not an object")
            _check_keys(conn, table, side, FabDbError)
    if (op == "insert" and after is None) or (op != "insert" and before is None):
        raise FabDbError("change_log row is incomplete")
    try:
        if op == "insert":
            conn.execute(_DELETE_SQL[table], (row_id,))
        elif op == "update":
            cols = [c for c in before if c != "id"]
            conn.execute(_update_sql(table, cols), [before[c] for c in cols] + [row_id])
        else:
            cols = list(before)
            conn.execute(_insert_sql(table, cols), [before[c] for c in cols])
        conn.execute("DELETE FROM change_log WHERE id=?", (entry["id"],))
    except sqlite3.Error as exc:
        raise FabDbError(f"cannot undo: {exc}") from exc
    return {"id": entry["id"], "table_name": table, "row_id": row_id, "op": op,
            "before": before, "after": after}


def undo(conn: sqlite3.Connection) -> dict:
    """Revert the newest change: one ungrouped row, or every row of the newest batch, newest first.

    Returns `{"batch": int | None, "rows": [<reverted row>, ...]}`.
    """
    newest = conn.execute("SELECT * FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    if newest is None:
        raise FabError("nothing to undo")
    batch = newest["batch"]
    if batch is None:
        entries = [newest]
    else:
        entries = conn.execute("SELECT * FROM change_log WHERE batch=? ORDER BY id DESC", (batch,)).fetchall()
    _begin(conn)
    conn.execute("SAVEPOINT fab_undo")
    try:
        rows = [_undo_entry(conn, e) for e in entries]
        conn.execute("RELEASE fab_undo")
    except BaseException:
        conn.execute("ROLLBACK TO fab_undo")
        conn.execute("RELEASE fab_undo")
        raise
    return {"batch": batch, "rows": rows}


# ---------------------------------------------------------------- inventory references, views

def _inventory_path() -> Path:
    env = os.environ.get("CTA_INVENTORY_DIR")
    root = Path.home() / ".local/share/cta/inventory"
    if env:
        root = Path(env)
    else:
        try:
            value = tomllib.loads(_config_path().read_text()).get("inventory", {}).get("dir")
        except (OSError, ValueError, AttributeError):
            value = None
        if isinstance(value, str) and value:
            cand = Path(value).expanduser()
            if cand.is_absolute() and ".." not in cand.parts:
                root = cand
    return root / "inventory.db"


def inventory_ro() -> sqlite3.Connection | None:
    """The inventory database opened read-only, or None when the file is missing."""
    path = _inventory_path()
    if not path.is_file():
        return None
    try:
        return connect(path, readonly=True)
    except sqlite3.Error as exc:
        raise FabDbError(f"cannot open inventory database: {exc}") from exc


_RESOLVE_SQL = {
    "job": "SELECT 1 FROM print_job WHERE label = ?",
    "filament": "SELECT 1 FROM filament WHERE slug = ?",
}


def resolve(kind: Literal["job", "printer", "filament"], ref: str) -> bool | None:
    """Whether the inventory knows `ref`; None when there is no inventory database."""
    inv = inventory_ro()
    if inv is None:
        return None
    try:
        if kind == "printer":
            names = {r[0] for r in inv.execute("SELECT name FROM pragma_table_info('printer')")}
            sql = "SELECT 1 FROM printer WHERE label = ?"
            params: tuple = (ref,)
            if "name" in names:
                sql += " OR name = ? COLLATE NOCASE"
                params = (ref, ref)
        elif kind in _RESOLVE_SQL:
            sql, params = _RESOLVE_SQL[kind], (ref,)
        else:
            raise FabError(f"unknown reference kind: {kind!r}")
        return inv.execute(sql, params).fetchone() is not None
    except sqlite3.Error as exc:
        raise FabDbError(f"cannot read inventory database: {exc}") from exc
    finally:
        inv.close()


def missing_views(conn: sqlite3.Connection, design_id: str) -> list[str]:
    """The views in REQUIRED_VIEWS with no `final_photo` asset for the design."""
    have = {r[0] for r in conn.execute(
        "SELECT DISTINCT view FROM asset WHERE design_id=? AND kind='final_photo'", (design_id,))}
    return [v for v in REQUIRED_VIEWS if v not in have]

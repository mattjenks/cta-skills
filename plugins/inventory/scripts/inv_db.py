#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Connection, path and migrations for the inventory database. Standard library only.

Database: `<inventory dir>/inventory.db`. The inventory dir is `CTA_INVENTORY_DIR` if set (tests), else
`[inventory] dir` in `CTA_CONFIG` or `~/.config/cta/config.toml` (absolute, no `..`, `~` expanded), else
`~/.local/share/cta/inventory`.

Exit codes for callers: InvError is bad input (2); InvDbError is a database or tool failure (1).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tomllib
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

import purchase_event

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BUSY_TIMEOUT_MS = 5000  # keep in step with the literal PRAGMA busy_timeout=5000 below


class InvError(Exception):
    """Bad input: exit 2."""


class InvDbError(Exception):
    """Database or tool failure: exit 1."""


def _default_dir() -> Path:
    return Path.home() / ".local/share/cta/inventory"


def _config_path() -> Path:
    env = os.environ.get("CTA_CONFIG")
    return Path(env) if env else Path.home() / ".config/cta/config.toml"


def inventory_dir() -> Path:
    env = os.environ.get("CTA_INVENTORY_DIR")
    if env:
        return Path(env)
    try:
        data = tomllib.loads(_config_path().read_text())
        raw = data.get("inventory", {}).get("dir")
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return _default_dir()
    if not isinstance(raw, str) or not raw:
        return _default_dir()
    path = Path(raw).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        return _default_dir()
    return path


def receipt_window_hours() -> float:
    """`[inventory] receipt_window_hours` in the config; 48 unless it is a positive finite number."""
    try:
        raw = tomllib.loads(_config_path().read_text()).get("inventory", {}).get("receipt_window_hours")
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return 48.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 48.0
    value = float(raw)
    return value if 0 < value < float("inf") else 48.0


def tag_config() -> dict:
    """`{"tags", "store_tags", "warnings"}` from `[purchases]` in the config. `store_tags` maps a normalized store
    name to at most 8 configured tags; bad entries are dropped with a fixed warning, never a value."""
    tags, warnings = purchase_event.configured_tags()
    store_tags: dict[str, list[str]] = {}
    try:
        raw = tomllib.loads(_config_path().read_text()).get("purchases", {}).get("store_tags")
    except (OSError, tomllib.TOMLDecodeError, AttributeError, UnicodeDecodeError):
        raw = None
    if raw is not None:
        dropped = 0
        if not isinstance(raw, dict):
            dropped = 1
        else:
            for name, value in raw.items():
                key = purchase_event.normalize_name(name) if isinstance(name, str) else ""
                if isinstance(value, dict) or not isinstance(value, list) or not key:
                    dropped += 1
                    continue
                keep = []
                for tag in value:
                    if isinstance(tag, str) and tag in tags and tag not in keep:
                        keep.append(tag)
                store_tags[key] = keep[:purchase_event.TAGS_MAX]
                if len(keep) != len(value):
                    dropped += 1
        if dropped:
            warnings = warnings + [f"purchases.store_tags: {dropped} " + ("entry dropped" if dropped == 1 else "entries dropped")]
    return {"tags": tags, "store_tags": store_tags, "warnings": warnings}


def db_path() -> Path:
    return inventory_dir() / "inventory.db"


def logistics_db_path() -> Path | None:
    """The logistics plugin's database, by the same dir rules as its own, only if the file exists."""
    folder = Path.home() / ".local/share/cta/logistics"
    env = os.environ.get("CTA_LOGISTICS_DIR")
    if env:
        folder = Path(env)
    else:
        try:
            raw = tomllib.loads(_config_path().read_text()).get("logistics", {}).get("dir")
        except (OSError, tomllib.TOMLDecodeError, AttributeError):
            raw = None
        if isinstance(raw, str) and raw:
            path = Path(raw).expanduser()
            if path.is_absolute() and ".." not in path.parts:
                folder = path
    path = folder / "logistics.db"
    return path if path.is_file() else None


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
    # A table rebuild needs foreign keys off, and that pragma does nothing inside a transaction. So it is
    # switched off here, `PRAGMA foreign_key_check` runs before the commit, and it is switched back on.
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        for version, path in pending:
            try:
                conn.executescript(f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {version};")
                violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    first = violations[0]
                    raise InvDbError(f"migration {path.name} left a foreign key violation in "
                                     f"{first[0]} (row {first[1]}, references {first[2]})")
                conn.execute("COMMIT")
            except (sqlite3.Error, InvDbError) as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, InvDbError):
                    raise
                if "duplicate order number for one vendor" in str(exc):
                    pair = conn.execute(
                        "SELECT order_number, vendor_id FROM purchase_order"
                        " WHERE order_number IS NOT NULL AND vendor_id IS NOT NULL"
                        " GROUP BY vendor_id, order_number HAVING count(*) > 1"
                        " ORDER BY vendor_id, order_number LIMIT 1").fetchone()
                    if pair:
                        raise InvDbError(f"migration {path.name} failed: duplicate order number "
                                         f"{pair[0]} for vendor id {pair[1]}; merge or renumber them "
                                         "first") from exc
                raise InvDbError(f"migration {path.name} failed: {exc}") from exc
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


# ---------------------------------------------------------------- writes, references, undo

# Tables write() accepts: the schema's tables that hold data. change_log is never one of them.
RECORD_TABLES = frozenset({
    "org", "product", "filament", "spool", "weighing", "stock_move", "purchase_order", "order_line",
    "printer", "ams_unit", "print_job", "usage", "maintenance", "import_run",
    "unit", "unit_event", "unit_shipment", "intake_seen", "intake_pending", "tag_link",
})
WRITE_TABLES = RECORD_TABLES | {"link"}  # link carries no uid of its own
IDENTITY_COLUMNS = frozenset({"uid", "id", "created_at"})  # never rewritten by an update
UID_PATTERN = re.compile(r"[0-9a-f]{32}")
# `<type>:<label>` -> (table, label column); a fixed map, never built from input.
TYPED_REFS = {
    "org": ("org", "name"),
    "product": ("product", "name"),
    "filament": ("filament", "slug"),
    "spool": ("spool", "label"),
    "order": ("purchase_order", "label"),
    "job": ("print_job", "label"),
    "printer": ("printer", "label"),
}
# Prebuilt lookups (module-load constants), one per table.
def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_ID_BY_UID = {t: "SELECT id FROM " + _quote(t) + " WHERE uid=?" for t in RECORD_TABLES}
_ID_BY_LABEL = {
    kind: "SELECT id, uid FROM " + _quote(table) + " WHERE " + _quote(col) + "=?"
    for kind, (table, col) in TYPED_REFS.items()
}
# A printer ref is its label (case-sensitive) or its name (case-insensitive).
_ID_BY_LABEL["printer"] = "SELECT id, uid FROM printer WHERE label = ? OR name = ? COLLATE NOCASE"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    if table not in WRITE_TABLES:
        raise InvError(f"unknown table: {table}")
    return [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))]


def _check_keys(conn: sqlite3.Connection, table: str, keys) -> list[str]:
    allowed = set(_columns(conn, table))
    keys = list(keys)
    bad = [k for k in keys if k not in allowed]
    if bad:
        raise InvError(f"{table}: unknown column {bad[0]!r}")
    return keys


def _insert_sql(table: str, cols: list[str]) -> str:
    names = ", ".join(map(_quote, cols))
    marks = ", ".join("?" * len(cols))
    return "INSERT INTO " + _quote(table) + " (" + names + ") VALUES (" + marks + ")"


def _update_sql(table: str, cols: list[str]) -> str:
    sets = ", ".join(_quote(c) + "=?" for c in cols)
    return "UPDATE " + _quote(table) + " SET " + sets + " WHERE id=?"


def _delete_sql(table: str) -> str:
    return "DELETE FROM " + _quote(table) + " WHERE id=?"


def _select_sql(table: str) -> str:
    return "SELECT * FROM " + _quote(table) + " WHERE id=?"


def _begin(conn: sqlite3.Connection) -> None:
    """Releasing an outermost savepoint commits, so open the caller's transaction first."""
    if not conn.in_transaction:
        conn.execute("BEGIN")


def _row(conn: sqlite3.Connection, table: str, row_id: int) -> dict | None:
    r = conn.execute(_select_sql(table), (row_id,)).fetchone()
    return dict(r) if r else None


def _log(conn, table, row_id, op, before, after) -> None:
    conn.execute(
        "INSERT INTO change_log(table_name, row_id, op, before_json, after_json, at) VALUES (?,?,?,?,?,?)",
        (table, row_id, op,
         None if before is None else json.dumps(before),
         None if after is None else json.dumps(after), _now()))


def _links_of(conn, uid: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM link WHERE from_uid=? OR to_uid=? ORDER BY id", (uid, uid))
    return [dict(r) for r in rows]


def _write(conn, table, op, values, row_id=None, *, allow_uid=False) -> int:
    cols = _check_keys(conn, table, values)
    if not allow_uid and "uid" in cols:
        raise InvError("uid is generated, never given")
    if op not in ("insert", "update", "delete"):
        raise InvError(f"unknown op: {op}")
    if op != "insert" and row_id is None:
        raise InvError(f"{op} needs a row id")
    if op == "update":
        locked = [c for c in cols if c in IDENTITY_COLUMNS]
        if locked:
            raise InvError(f"{locked[0]} cannot be changed")
        if not cols:
            raise InvError("nothing to update")
    _begin(conn)
    conn.execute("SAVEPOINT inv_write")
    try:
        if op == "insert":
            row = dict(values)
            if table in RECORD_TABLES:
                if "uid" not in row:
                    row["uid"] = uuid.uuid4().hex
                conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (row["uid"], table))
            cols = _check_keys(conn, table, row)
            cur = conn.execute(_insert_sql(table, cols), [row[c] for c in cols])
            row_id = cur.lastrowid
            _log(conn, table, row_id, "insert", None, _row(conn, table, row_id))
        elif op == "update":
            before = _row(conn, table, row_id)
            if before is None:
                raise InvError(f"{table} row {row_id} not found")
            new = dict(values)
            new.setdefault("updated_at", _now())
            ucols = _check_keys(conn, table, new)
            conn.execute(_update_sql(table, ucols), [new[c] for c in ucols] + [row_id])
            _log(conn, table, row_id, "update", before, _row(conn, table, row_id))
        else:
            before = _row(conn, table, row_id)
            if before is None:
                raise InvError(f"{table} row {row_id} not found")
            logged = dict(before)
            if table in RECORD_TABLES:
                logged["_links"] = _links_of(conn, before["uid"])
            conn.execute(_delete_sql(table), (row_id,))
            if table in RECORD_TABLES:
                conn.execute("DELETE FROM record WHERE uid=?", (before["uid"],))  # cascades to link
            _log(conn, table, row_id, "delete", logged, None)
        conn.execute("RELEASE inv_write")
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK TO inv_write")
        conn.execute("RELEASE inv_write")
        raise InvError(f"{table}: {exc}") from exc
    except BaseException:
        conn.execute("ROLLBACK TO inv_write")
        conn.execute("RELEASE inv_write")
        raise
    return row_id


def write(conn: sqlite3.Connection, table: str, op: Literal["insert", "update", "delete"],
          values: dict, row_id: int | None = None) -> int:
    """Run one insert, update or delete and log it in `change_log`, in the caller's transaction.

    Table and column names are checked against the schema (the allowlist and `PRAGMA table_info`) and
    double-quoted; values are bound. `uid` is generated on insert and never accepted here.
    """
    return _write(conn, table, op, values, row_id)


def resolve(conn: sqlite3.Connection, ref: str) -> tuple[str, int, str]:
    """`<type>:<label>` or a 32-hex uid -> (table, id, uid)."""
    if UID_PATTERN.fullmatch(ref):
        rec = conn.execute("SELECT table_name FROM record WHERE uid=?", (ref,)).fetchone()
        if rec is None or rec[0] not in _ID_BY_UID:
            raise InvError(f"no record with uid {ref}")
        row = conn.execute(_ID_BY_UID[rec[0]], (ref,)).fetchone()
        if row is None:
            raise InvError(f"no record with uid {ref}")
        return rec[0], row[0], ref
    kind, sep, label = ref.partition(":")
    if not sep or not label:
        raise InvError(f"not a reference: {ref!r} (use <type>:<label> or a uid)")
    if kind not in TYPED_REFS:
        raise InvError(f"unknown type {kind!r} (one of {', '.join(sorted(TYPED_REFS))})")
    params = (label, label) if kind == "printer" else (label,)
    rows = conn.execute(_ID_BY_LABEL[kind], params).fetchall()
    if not rows:
        raise InvError(f"no {kind} named {label!r}")
    if len(rows) > 1:
        raise InvError(f"{ref!r} matches {len(rows)} records; use the uid")
    return TYPED_REFS[kind][0], rows[0][0], rows[0][1]


def undo(conn: sqlite3.Connection) -> dict:
    """Revert the newest change_log row and remove it. Returns that row."""
    entry = conn.execute("SELECT * FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    if entry is None:
        raise InvError("nothing to undo")
    table, row_id, op = entry["table_name"], entry["row_id"], entry["op"]
    before = json.loads(entry["before_json"]) if entry["before_json"] else None
    after = json.loads(entry["after_json"]) if entry["after_json"] else None
    _columns(conn, table)  # table allowlist, so a tampered log row cannot name change_log
    links = []
    if before is not None:
        links = before.pop("_links", [])
        _check_keys(conn, table, before)
    if after is not None:
        _check_keys(conn, table, after)
    for lk in links:
        _check_keys(conn, "link", lk)
    _begin(conn)
    conn.execute("SAVEPOINT inv_undo")
    try:
        if op == "insert":
            conn.execute(_delete_sql(table), (row_id,))
            if table in RECORD_TABLES:
                conn.execute("DELETE FROM record WHERE uid=?", (after["uid"],))
        elif op == "update":
            cols = [c for c in before if c != "id"]
            conn.execute(_update_sql(table, cols), [before[c] for c in cols] + [row_id])
        else:
            if table in RECORD_TABLES:
                conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (before["uid"], table))
            cols = list(before)
            conn.execute(_insert_sql(table, cols), [before[c] for c in cols])
            for lk in links:
                lcols = list(lk)
                conn.execute(_insert_sql("link", lcols), [lk[c] for c in lcols])
        conn.execute("DELETE FROM change_log WHERE id=?", (entry["id"],))
        conn.execute("RELEASE inv_undo")
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK TO inv_undo")
        conn.execute("RELEASE inv_undo")
        raise InvError(f"cannot undo: {exc}") from exc
    except BaseException:
        conn.execute("ROLLBACK TO inv_undo")
        conn.execute("RELEASE inv_undo")
        raise
    return {"id": entry["id"], "table_name": table, "row_id": row_id, "op": op,
            "before": before, "after": after, "at": entry["at"]}


_MONEY = re.compile(r"(~?)\$(\d+)(?:\.(\d{2}))?")


def parse_money(text: str) -> tuple[int, bool]:
    """`"$18.99"` -> (1899, False); `"~$0.64"` -> (64, True). Anything else is bad input."""
    m = _MONEY.fullmatch(text.strip()) if isinstance(text, str) else None
    if m is None:
        raise InvError(f"not a money amount: {text!r} (use $18.99 or ~$18.99)")
    return int(m.group(2)) * 100 + int(m.group(3) or 0), bool(m.group(1))

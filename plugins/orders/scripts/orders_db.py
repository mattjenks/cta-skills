#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Connection, paths, writes and undo for the orders database. Standard library only.

Database: `<orders dir>/orders.db`. The orders dir is `CTA_ORDERS_DIR` if set, else `[orders] dir` in
`CTA_CONFIG` or `~/.config/cta/config.toml` (absolute, `~` expanded, no `..`), else
`~/.local/share/cta/orders`. `[orders] me` is the name on the owner's own orders.

Exit codes for callers: OrdersError is bad input (2); OrdersDbError is a database or tool failure (1).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sqlite3
import tomllib
import urllib.parse
from datetime import date, datetime
from pathlib import Path
from typing import Literal

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BUSY_TIMEOUT_MS = 5000  # keep in step with the literal PRAGMA busy_timeout=5000 below
TABLES = frozenset({"print_order", "item", "item_color", "item_design", "item_job", "link", "photo",
                    "status_change", "not_needed"})
LISTS = frozenset({"order_type", "order_status", "waiting_on", "arrival", "link_role"})
IDENTITY_COLUMNS = frozenset({"id", "created_at"})  # never rewritten by an update
# Columns people type into. `write` refuses contact details in them; URLs are stored in `link.url`.
FREE_TEXT: dict[str, frozenset[str]] = {
    "print_order": frozenset({"display_name", "passed_on_by", "occasion", "notes"}),
    "item": frozenset({"description", "material", "finish", "intended_use", "special_requirements"}),
    "item_color": frozenset({"part", "color"}),
    "item_design": frozenset({"title"}),
    "item_job": frozenset({"reason"}),
    "link": frozenset({"label"}),
    "photo": frozenset({"caption"}),
    "status_change": frozenset({"note"}),
    "not_needed": frozenset({"detail"}),
}
LEFT_OUT = "[left out]"
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_URL_RE = re.compile(r"((?:https?://|www\.)\S+)")
_EMAIL_RE = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
# The edges keep dates, sizes and job labels whole: a number never starts or ends inside a longer one.
_PHONE_RE = re.compile(r"""
    (?<![\dA-Za-z])(?<!\d[-.])
    (?: \+\d(?:[ ().-]{0,2}\d){6,14}                                     # international
      | (?:1[-. ])?(?:\(\d{3}\)[ .-]?|\d{3}[-. ])\d{3}[-. ]\d{4}           # with an area code
      | \d{3}[-.]\d{4}                                                    # local
      | \d{10,11} )                                                       # unbroken
    (?:\ ?(?:x|ext\.?)\ ?\d{1,5})?
    (?![\dA-Za-z])(?![-.]\d)
""", re.VERBOSE)


class OrdersError(Exception):
    """Bad input: exit 2."""


class OrdersDbError(Exception):
    """Database or tool failure: exit 1."""


class OrdersParser(argparse.ArgumentParser):
    """Bad arguments raise OrdersError, naming the option and never the value given."""

    def error(self, message: str):
        if message.startswith("the following arguments are required:"):
            raise OrdersError(message)  # names only
        if message.startswith("argument "):
            raise OrdersError(f"{message.removeprefix('argument ').split(':', 1)[0]}: missing or bad value")
        if message.startswith("unrecognized arguments:"):
            names = [word.split("=", 1)[0] for word in message.split()[2:] if word.startswith("--")]
            raise OrdersError(f"unknown option: {' '.join(names)}" if names else "unexpected argument")
        raise OrdersError("bad arguments")


# ---------------------------------------------------------------- locations

def _config_section() -> dict:
    given = os.environ.get("CTA_CONFIG")
    path = Path(given) if given else Path.home() / ".config/cta/config.toml"
    try:
        section = tomllib.loads(path.read_text()).get("orders", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return section if isinstance(section, dict) else {}


def orders_dir() -> Path:
    given = os.environ.get("CTA_ORDERS_DIR")
    if given:
        return Path(given)
    raw = _config_section().get("dir")
    if raw is None or raw == "":
        return Path.home() / ".local/share/cta/orders"
    if not isinstance(raw, str):
        raise OrdersError("[orders] dir must be a string")
    try:
        path = Path(raw).expanduser()
    except RuntimeError:  # ~user that does not exist
        raise OrdersError("[orders] dir names an unknown user") from None
    if not path.is_absolute() or ".." in path.parts:
        raise OrdersError("[orders] dir must be absolute and contain no '..'")
    return path


def db_path() -> Path:
    return orders_dir() / "orders.db"


def me() -> str | None:
    value = _config_section().get("me")
    return value.strip() or None if isinstance(value, str) else None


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
    for version, path in _migration_files():
        if version <= current:
            continue
        try:
            conn.executescript(f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise OrdersDbError(f"migration {path.name} failed: {exc}") from exc
        current = version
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


# ---------------------------------------------------------------- contact details

def strip_contacts(text: str) -> tuple[str, bool]:
    """Replace email addresses and phone numbers outside URLs. Returns the text and whether it changed."""
    parts = _URL_RE.split(text)
    for i in range(0, len(parts), 2):  # odd parts are the URLs
        parts[i] = _PHONE_RE.sub(LEFT_OUT, _EMAIL_RE.sub(LEFT_OUT, parts[i]))
    out = "".join(parts)
    return out, out != text


# ---------------------------------------------------------------- writes

def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# Prebuilt per-table statements (module-load constants from the fixed table sets, never built from input).
_SELECT_SQL = {t: "SELECT * FROM " + _quote(t) + " WHERE id=?" for t in TABLES}
_DELETE_SQL = {t: "DELETE FROM " + _quote(t) + " WHERE id=?" for t in TABLES}
_CHOICE_SQL = {t: "SELECT 1 FROM " + _quote(t) + " WHERE code=? AND retired_on IS NULL" for t in LISTS}


def _insert_sql(table: str, cols: list[str]) -> str:
    """`table` and `cols` are checked by the caller."""
    return (f"INSERT INTO {_quote(table)} ({', '.join(map(_quote, cols))}) "
            f"VALUES ({', '.join('?' * len(cols))})")


def _update_sql(table: str, cols: list[str]) -> str:
    """`table` and `cols` are checked by the caller."""
    return f"UPDATE {_quote(table)} SET {', '.join(_quote(c) + '=?' for c in cols)} WHERE id=?"


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    if table not in TABLES:
        raise OrdersError("unknown table")
    return [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))]


def _row(conn: sqlite3.Connection, table: str, row_id: int) -> dict | None:
    r = conn.execute(_SELECT_SQL[table], (row_id,)).fetchone()
    return dict(r) if r else None


def _begin(conn: sqlite3.Connection) -> None:
    """Releasing an outermost savepoint commits, so open the caller's transaction first. IMMEDIATE, so
    two processes never read the same next batch number."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


@contextlib.contextmanager
def _savepoint(conn: sqlite3.Connection):
    _begin(conn)
    conn.execute("SAVEPOINT orders_step")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO orders_step")
        conn.execute("RELEASE orders_step")
        raise
    conn.execute("RELEASE orders_step")


_BATCHES: dict[int, int] = {}  # id(conn) -> open write group's batch number


@contextlib.contextmanager
def write_group(conn: sqlite3.Connection):
    """Tag every `write` inside the block with one batch number so `undo` reverts them together.

    A nested group joins the outer one. The caller commits.
    """
    key = id(conn)
    if key in _BATCHES:
        yield _BATCHES[key]
        return
    _begin(conn)
    batch = conn.execute("SELECT COALESCE(MAX(batch), 0) + 1 FROM change_log").fetchone()[0]
    _BATCHES[key] = batch
    try:
        yield batch
    finally:
        del _BATCHES[key]


def _apply(conn: sqlite3.Connection, table: str, op: str, values: dict, row_id: int | None) -> int:
    """One logged change with no guards on which columns it sets. `write` and `undo` call it."""
    known = _columns(conn, table)
    bad = [k for k in values if k not in known]
    if bad:
        raise OrdersError(f"{table}: unknown column {bad[0]!r}")
    cols = list(values)
    with write_group(conn) as batch, _savepoint(conn):
        before = None if op == "insert" else _row(conn, table, row_id)
        if op != "insert" and before is None:
            raise OrdersError(f"{table}: row not found")
        try:
            if op == "insert":
                row_id = conn.execute(_insert_sql(table, cols), [values[c] for c in cols]).lastrowid
            elif op == "update":
                conn.execute(_update_sql(table, cols), [values[c] for c in cols] + [row_id])
            else:
                conn.execute(_DELETE_SQL[table], (row_id,))
        except sqlite3.IntegrityError as exc:
            raise OrdersError(f"{table}: {exc}") from exc
        after = None if op == "delete" else _row(conn, table, row_id)
        conn.execute(
            "INSERT INTO change_log(table_name, row_id, op, before_json, after_json, at, batch)"
            " VALUES (?,?,?,?,?,?,?)",
            (table, row_id, op, None if before is None else json.dumps(before),
             None if after is None else json.dumps(after), _now(), batch))
    return row_id


def write(conn: sqlite3.Connection, table: str, op: Literal["insert", "update", "delete"],
          values: dict, row_id: int | None = None) -> int:
    """Run one insert, update or delete and log it in `change_log`, in the caller's transaction.

    An update never sets an order's status (use `set_status`), and no write stores contact details
    in a `FREE_TEXT` column.
    """
    if op not in ("insert", "update", "delete"):
        raise OrdersError("unknown op")
    if op != "insert" and row_id is None:
        raise OrdersError(f"{op} needs a row id")
    if op == "delete":
        return _apply(conn, table, op, {}, row_id)
    for column in FREE_TEXT.get(table, ()):
        value = values.get(column)
        if value is not None and strip_contacts(str(value))[1]:
            raise OrdersError(f"{table}.{column}: contact details are not stored")
    if op == "update":
        locked = [c for c in values if c in IDENTITY_COLUMNS or (table == "print_order" and c == "status")]
        if locked:
            raise OrdersError(f"{locked[0]} cannot be changed here")
        if not values:
            raise OrdersError("nothing to update")
        values = {"updated_at": _now(), **values}
    return _apply(conn, table, op, values, row_id)


def choice(conn: sqlite3.Connection, table: str, code: str) -> str:
    """`code` when it is a current choice of the list `table`."""
    if table not in LISTS:
        raise OrdersError("unknown list")
    found = conn.execute(_CHOICE_SQL[table], (code,)).fetchone()
    if not found:
        raise OrdersError(f"{table}: not a current choice")
    return code


def iso_date(field: str, value, *, future: bool = True) -> str:
    """`value` when it is a real YYYY-MM-DD date, and not after today when `future` is False."""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise OrdersError(f"{field}: must be a date as YYYY-MM-DD")
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise OrdersError(f"{field}: no such date") from None
    if not future and day > date.today():
        raise OrdersError(f"{field}: cannot be in the future")
    return value


def touch(conn: sqlite3.Connection, order_id: int) -> None:
    write(conn, "print_order", "update", {"last_activity_at": _now()}, order_id)


def set_status(conn: sqlite3.Connection, order_id: int, new: str, on_date: str, note: str | None = None) -> None:
    """The one way to change an order's status: the order and its history change together."""
    choice(conn, "order_status", new)
    iso_date("on_date", on_date)
    with write_group(conn), _savepoint(conn):
        order = _row(conn, "print_order", order_id)
        if order is None:
            raise OrdersError("print_order: row not found")
        _apply(conn, "print_order", "update", {"status": new, "updated_at": _now()}, order_id)
        write(conn, "status_change", "insert", {"order_id": order_id, "old_status": order["status"],
                                                "new_status": new, "on_date": on_date, "note": note})
        touch(conn, order_id)


def undo(conn: sqlite3.Connection) -> dict:
    """Revert the newest batch that is neither undone nor an undo, newest row first, as a new batch.

    Returns `{"batch": <the reverted batch>, "rows": <how many rows>}`.
    """
    with _savepoint(conn):
        target = conn.execute(
            "SELECT MAX(batch) FROM change_log WHERE undo_of IS NULL AND undone_by IS NULL").fetchone()[0]
        if target is None:
            raise OrdersError("nothing to undo")
        entries = conn.execute("SELECT * FROM change_log WHERE batch=? ORDER BY id DESC", (target,)).fetchall()
        with write_group(conn) as batch:
            for entry in entries:
                before = json.loads(entry["before_json"]) if entry["before_json"] else None
                if entry["op"] == "insert":
                    _apply(conn, entry["table_name"], "delete", {}, entry["row_id"])
                elif entry["op"] == "update":
                    before.pop("id")
                    _apply(conn, entry["table_name"], "update", before, entry["row_id"])
                else:
                    _apply(conn, entry["table_name"], "insert", before, None)
            conn.execute("UPDATE change_log SET undo_of=? WHERE batch=?", (target, batch))
            conn.execute("UPDATE change_log SET undone_by=? WHERE batch=?", (batch, target))
    return {"batch": target, "rows": len(entries)}

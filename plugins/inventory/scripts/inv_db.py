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

import os
import re
import sqlite3
import tomllib
import urllib.parse
from pathlib import Path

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


def db_path() -> Path:
    return inventory_dir() / "inventory.db"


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
        script = f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;"
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise InvDbError(f"migration {path.name} failed: {exc}") from exc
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

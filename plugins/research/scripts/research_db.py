#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Connection, path and migrations for the research database. Standard library only.

Database: `<research dir>/research.db`. The research dir is `CTA_RESEARCH_DIR` if set (tests), else
`[research] dir` in `CTA_CONFIG` or `~/.config/cta/config.toml` (absolute, no `..`, `~` expanded), else
`~/.local/share/cta/research`.

Exit codes for callers: ResearchError is bad input (2); ResearchDbError is a database or tool failure (1).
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


class ResearchError(Exception):
    """Bad input: exit 2."""


class ResearchDbError(Exception):
    """Database or tool failure: exit 1."""


def _config_path() -> Path:
    env = os.environ.get("CTA_CONFIG")
    return Path(env) if env else Path.home() / ".config/cta/config.toml"


def research_dir() -> Path:
    env = os.environ.get("CTA_RESEARCH_DIR")
    if env:
        return Path(env)
    default = Path.home() / ".local/share/cta/research"
    try:
        raw = tomllib.loads(_config_path().read_text()).get("research", {}).get("dir")
        if not isinstance(raw, str) or not raw:
            return default
        path = Path(raw).expanduser()
    except (OSError, ValueError, AttributeError, RuntimeError):  # RuntimeError: unknown ~user
        return default
    if not path.is_absolute() or ".." in path.parts:
        return default
    return path


def db_path() -> Path:
    return research_dir() / "research.db"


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
            raise ResearchDbError(f"migration {path.name} failed: {exc}") from exc
        current = version
    return current


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = "file:" + urllib.parse.quote(str(path)) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def connect(path: Path | None = None, *, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path) if path is not None else db_path()
    if readonly:
        conn = _open_readonly(path)
        if conn.execute("PRAGMA user_version").fetchone()[0] < _migration_files()[-1][0]:
            # A first write that died before its migration leaves a file with no tables. A missing file
            # never gets here, because the read-only open above fails on it.
            conn.close()
            connect(path).close()
            conn = _open_readonly(path)
        return conn
    folder = path.parent
    if not folder.exists():
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    migrate(conn)
    return conn

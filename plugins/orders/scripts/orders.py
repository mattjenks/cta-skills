#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Orders and lists command line. Standard library only.

Prints one JSON object. Errors go to stderr as `{"error": ...}`: exit 2 for bad input, 1 for a
database or tool failure.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

import orders_capture
import orders_change
import orders_db
import orders_lists
from orders_db import OrdersDbError, OrdersError

MAX_FILE_BYTES = 1_000_000


def take_file(path: str, schema: str) -> dict:
    """Read a JSON result file, then delete it. A file that fails any check stays where it is."""
    given = Path(path)
    if not given.is_absolute() or given.suffix != ".json" or given.is_symlink():
        raise OrdersError("file: must be an absolute path to a .json file, not a link")
    try:
        real = given.resolve(strict=True)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(real, flags), "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise OrdersError("file: not a regular file")
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise OrdersError("file: cannot be read") from None
    if len(data) > MAX_FILE_BYTES:
        raise OrdersError("file: larger than 1 MB")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise OrdersError("file: not valid JSON") from None
    if not isinstance(doc, dict) or doc.get("schema") != schema:
        raise OrdersError("schema: not the expected kind of file")
    real.unlink()
    return doc


# ---------------------------------------------------------------- commands

def cmd_init(args) -> dict:
    with contextlib.closing(orders_db.connect()) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    return {"database": str(orders_db.db_path()), "schema_version": version}


def cmd_undo(args) -> dict:
    with contextlib.closing(orders_db.connect()) as conn, conn:
        return orders_db.undo(conn)


def build_parser() -> orders_db.OrdersParser:
    parser = orders_db.OrdersParser(prog="orders.py", description="Orders and lists.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the database").set_defaults(func=cmd_init)
    sub.add_parser("undo", help="undo the newest change").set_defaults(func=cmd_undo)
    orders_capture.register(sub)
    orders_change.register(sub)
    orders_lists.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        print(json.dumps(args.func(args)))
        return 0
    except OrdersError as exc:
        code, message = 2, str(exc)
    except (OrdersDbError, sqlite3.Error, OSError) as exc:
        code, message = 1, str(exc)
    print(json.dumps({"error": message}), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Print which of the owner's principles files the skills may read, as one JSON object.

CLI: principles.py [--config PATH]. Paths only, never file text. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def note(text: str | None) -> dict:
    return {"dir": None, "files": [], "note": text and f"principles: {text}"}


def forbidden(resolved: Path) -> bool:
    """True for gigatech-kb or anything under it. Case is folded because APFS ignores it."""
    return any(part.casefold() == "gigatech-kb" for part in resolved.parts)


def find(config: str | None) -> dict:
    try:
        path = Path(config or os.environ.get("CTA_CONFIG") or Path.home() / ".config/cta/config.toml")
        data = tomllib.loads(path.expanduser().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return note(None)
    except (OSError, RuntimeError, ValueError):  # ValueError: broken TOML or not UTF-8
        return note("the config could not be read")
    if "principles" not in data:
        return note(None)
    unset = "dir is not set to a folder path"
    table = data["principles"]
    value = table.get("dir") if isinstance(table, dict) else None
    if not isinstance(value, str) or not value:
        return note(unset)
    try:
        folder = Path(value).expanduser()
        if not folder.is_absolute():
            return note(unset)
        folder = folder.resolve()
        if forbidden(folder):
            return note("the folder is not allowed")
        if not folder.is_dir():
            return note("the folder was not found")
    except (OSError, RuntimeError, ValueError):
        return note(unset)
    try:
        entries = sorted(folder.iterdir())  # glob would hide a folder that cannot be listed
    except OSError:
        return note("the folder could not be listed")
    files = []
    for entry in entries:
        if entry.suffix != ".md" or entry.name.lower() == "readme.md" or not NAME_RE.fullmatch(entry.stem):
            continue
        try:
            if entry.is_file() and not forbidden(entry.resolve()):
                files.append({"name": entry.stem, "path": str(entry)})
        except (OSError, RuntimeError):
            continue
    if not files:
        return note("the folder has no usable file")
    return {"dir": str(folder), "files": files, "note": None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find the owner's principles files.")
    parser.add_argument("--config")
    print(json.dumps(find(parser.parse_args(argv).config)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

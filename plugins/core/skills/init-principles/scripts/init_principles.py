#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Check a principles folder, add starter files to it, and record `[principles] dir`.

CLI (prints one JSON object; a refusal goes to stderr with exit 2):
  init_principles.py check [--dir DIR] [--config PATH]
  init_principles.py write [--from FOLDER] --dir DIR [--config PATH]
The config is --config, else $CTA_CONFIG, else ~/.config/cta/config.toml.
Stdlib only. The skill, not this script, asks the person before writing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

NAMES = ("architecture", "security", "reliability", "performance", "validation", "tooling")
WEIGHTS = ("top", "high", "medium")
MAX_BYTES = 64 * 1024
BAD_CONFIG = "the config could not be read as UTF-8 TOML"
OTHER_SETTING = "[principles] in the config does not name this folder; ask the user before changing it"
BAD_DIR = "the folder must be an absolute path to a folder that is not gigatech-kb, inside it or around it"


class Refused(Exception):
    """Writing would be unsafe."""


def config_file(option: str | None) -> Path:
    return Path(option or os.environ.get("CTA_CONFIG") or Path.home() / ".config" / "cta" / "config.toml")


def read_config(option: str | None) -> tuple[Path, str, dict]:
    """The real config file (links followed), its text and its values. A missing file is empty."""
    try:
        path = Path(os.path.realpath(config_file(option).expanduser()))
        try:
            text = path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            text = ""
        return path, text, tomllib.loads(text)
    except (OSError, RuntimeError, ValueError) as exc:  # ValueError: broken TOML or not UTF-8
        raise Refused(BAD_CONFIG) from exc


def absolute(value: object) -> Path | None:
    """`value` as a resolved path, or None when it is not an absolute path after `~`."""
    if not isinstance(value, str) or not value:
        return None
    try:
        path = Path(value).expanduser()
        return path.resolve() if path.is_absolute() else None
    except (OSError, RuntimeError, ValueError):
        return None


def forbidden(resolved: Path) -> bool:
    """True for gigatech-kb or anything under it. Case is folded because APFS ignores it."""
    return any(part.casefold() == "gigatech-kb" for part in resolved.parts)


def target(value: str) -> Path:
    """Rule 1: the resolved folder for `value`. It may be missing."""
    folder = absolute(value)
    if folder is None or forbidden(folder):
        raise Refused(BAD_DIR)
    try:
        if folder.exists() and (not folder.is_dir()
                                or any(p.name.casefold() == "gigatech-kb" for p in folder.iterdir())):
            raise Refused(BAD_DIR)
    except OSError as exc:
        raise Refused("the folder could not be listed") from exc
    return folder


def setting(data: dict) -> object:
    table = data.get("principles")
    return table.get("dir") if isinstance(table, dict) else None


def match_setting(data: dict, folder: Path | None) -> None:
    """Rule 4: an existing setting must name `folder`."""
    if "principles" not in data:
        return
    current = absolute(setting(data))
    if current is None or (folder is not None and current != folder):
        raise Refused(OTHER_SETTING)


def usable(path: Path) -> bool:
    """A topic file that does not link into the forbidden folder."""
    try:
        return path.is_file() and not forbidden(path.resolve())
    except (OSError, RuntimeError):
        return False


def check(value: str | None, option: str | None) -> dict:
    problem = None
    try:
        data = read_config(option)[2]
    except Refused as exc:
        data, problem = {}, str(exc)
    source, shown = None, None
    if value is not None:
        source, shown = "argument", value
    elif absolute(setting(data)) is not None:
        source, shown = "config", setting(data)
    elif "principles" not in data and (kb := absolute(data.get("kb"))) is not None:
        source, shown = "kb", str(kb / "principles")
    folder = None
    if shown is not None:
        try:
            folder = target(shown)
            shown = str(folder)
            if folder == absolute(setting(data)):
                source = "config"
        except Refused as exc:
            if source == "kb":
                source, shown = None, None
            else:
                problem = problem or str(exc)
    if problem is None:
        try:
            match_setting(data, folder)
        except Refused as exc:
            problem = str(exc)
    existing = [n for n in NAMES if folder and usable(folder / f"{n}.md")]
    return {"config": str(config_file(option)), "dir": shown, "from": source, "existing": existing,
            "missing": [n for n in NAMES if n not in existing], "problem": problem}


def section(text: str, title: str) -> list[list[str]]:
    """The lines under each `## title` heading, up to the next level-one or level-two heading."""
    found: list[list[str]] = []
    inside = False
    for line in text.splitlines():
        heading = re.match(r"^#{1,2}\s+(.*\S)\s*$", line)
        if heading:
            inside = line.startswith("## ") and heading.group(1) == title
            if inside:
                found.append([])
        elif inside:
            found[-1].append(line)
    return found


def first_table(text: str) -> list[list[str]]:
    """The cells of each row of the first table under `## Topics`, split as the newsletter reader does."""
    for lines in section(text, "Topics"):
        rows: list[list[str]] = []
        for line in lines:
            if line.strip().startswith("|"):
                rows.append([c.strip() for c in line.strip().strip("|").split("|")])
            elif rows:
                break
        if rows:
            return rows
    return []


def missing_part(content: bytes) -> str | None:
    """Rule 3: what a topic file lacks, or None."""
    if len(content) > MAX_BYTES:
        return "is larger than 64 KiB"
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "is not UTF-8 text"
    if not re.search(r"^#[ \t]+\S", text, re.MULTILINE):
        return "has no level-one title"
    table = first_table(text)
    if not table:
        return "has no table under ## Topics"
    if len(table) < 2 or not all(re.fullmatch(r":?-+:?", c) for c in table[1]):
        return "has no header and separator in its ## Topics table"
    rows = table[2:]
    if not rows or not all(len(r) == 2 and r[0].lower() in WEIGHTS and r[1] for r in rows):
        return "needs each ## Topics row to be a top, high or medium weight and a topic without |"
    if not any(re.match(r"\s*(?:[-*+]|\d+[.)])\s+\S", line) for lines in section(text, "Rules") for line in lines):
        return "has no list item under ## Rules"
    return None


def files_in(source: str) -> dict[str, bytes]:
    """Rules 2 and 3: the checked bytes of the README and topic files in `source`."""
    folder = absolute(os.path.join(os.getcwd(), os.path.expanduser(source)))
    if folder is None or forbidden(folder) or not folder.is_dir():
        raise Refused("--from must be a folder that is not gigatech-kb or inside it")
    topics = [f"{n}.md" for n in NAMES]
    files = {}
    try:
        for entry in sorted(folder.iterdir()):
            if entry.name not in ["README.md", *topics] or entry.is_symlink() or not entry.is_file():
                raise Refused(f"--from holds {entry.name!r}, which is not README.md or a topic file")
            files[entry.name] = entry.read_bytes()
    except OSError as exc:
        raise Refused("--from could not be read") from exc
    if not any(name in files for name in topics):
        raise Refused("--from holds none of the six topic files")
    for name in topics:
        if name in files and (lack := missing_part(files[name])):
            raise Refused(f"{name} {lack}")
    return files


def copy(folder: Path, name: str, content: bytes) -> bool:
    """Create the file. False when anything, a link included, is already there."""
    dest = folder / name
    if dest.is_symlink() or dest.exists():
        return False
    try:
        fh = open(dest, "xb")
    except FileExistsError:
        return False
    except OSError as exc:
        raise Refused(f"{name} could not be created") from exc
    try:
        with fh:
            fh.write(content)
    except OSError as exc:
        dest.unlink(missing_ok=True)
        raise Refused(f"{name} could not be written") from exc
    return True


def toml_str(value: str) -> str:
    out = []
    for ch in value:
        if ch in '\\"':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def with_table(text: str, data: dict, folder: Path) -> bytes:
    """The config with `[principles]` appended. It must parse to the old values plus that table."""
    nl = "\r\n" if "\r\n" in text else "\n"
    if text and not text.endswith("\n"):
        text += nl
    out = text + (nl if text else "") + f"[principles]{nl}dir = {toml_str(str(folder))}{nl}"
    try:
        same = tomllib.loads(out) == {**data, "principles": {"dir": str(folder)}}
        encoded = out.encode("utf-8")
    except ValueError as exc:
        raise Refused("the setting cannot be added to the config") from exc
    if not same:
        raise Refused("the setting cannot be added to the config")
    return encoded


def replace(path: Path, content: bytes) -> None:
    """Write `content` over `path` in one move, keeping its mode."""
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
        with os.fdopen(handle, "wb") as fh:
            fh.write(content)
        if path.exists():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    except OSError as exc:
        if temp:
            Path(temp).unlink(missing_ok=True)
        raise Refused("the config could not be written") from exc


def write(source: str | None, value: str, option: str | None) -> dict:
    # Every check runs before the first file is written.
    folder = target(value)
    files = {} if source is None else files_in(source)
    path, text, data = read_config(option)
    match_setting(data, folder)
    new = None if "principles" in data else with_table(text, data, folder)
    if source is None and not any((folder / f"{n}.md").is_file() for n in NAMES):
        raise Refused("the folder holds none of the six topic files")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Refused("the folder could not be created") from exc
    copied, skipped = [], []
    try:
        for name, content in files.items():
            (copied if copy(folder, name, content) else skipped).append(name)
        if new is not None:
            replace(path, new)
    except Refused as exc:
        if not copied:
            raise
        raise Refused(f"{exc}; already written: {', '.join(copied)}") from exc
    return {"dir": str(folder), "copied": copied, "skipped": skipped,
            "setting": "unchanged" if new is None else "written"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--dir")
    p.add_argument("--config")
    p = sub.add_parser("write")
    p.add_argument("--from", dest="source")
    p.add_argument("--dir", required=True)
    p.add_argument("--config")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            result = check(args.dir, args.config)
        else:
            result = write(args.source, args.dir, args.config)
    except Refused as exc:
        print(f"init-principles: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Diagnose one personal Claude Code session: find it, gate it, read it without holding bodies.

Usage: diagnose.py locate <session-id|latest|path> [--cwd PATH] [--config PATH]

`locate` prints `SESSION: <id>`, `FIRST: <timestamp or ->`, `LINES: <n>` and one `SUBAGENT: <stem>`
per subagent transcript. It prints no path of any kind: later commands take the session id (and a
subagent stem) and find the file themselves. A refusal exits 2 with `diagnose locate: <message>` on
stderr and prints nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import learn_config
from kb_audit import encode_project
from rot import _common

PROJECTS_ROOT = Path.home() / ".claude" / "projects"
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
STEM = re.compile(r"[A-Za-z0-9_-]{1,80}")
SAFE_TOOL = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
MAX_LINE = 8 * 1024 * 1024
FIRST_RECORDS = 100
REPEAT_MIN = 3
GAPS_KEPT = 5
REPEATS_KEPT = 10
TELEMETRY_DAYS = 30
LOKI_LIMIT = 5000
DEFAULT_SLICE_BYTES = 2000
MAX_SLICE_BYTES = 20000
MAX_SLICE_LINES = 300
MAX_PLAN_LINES = 1500
MAX_SLICES = 12
MAX_FINDINGS = 40
MAX_CITES = 5
MAX_INPUT_BYTES = 64 * 1024
DIR_MODE = 0o700
FILE_MODE = 0o600
DIMENSIONS = ("cost-time", "repeated-work", "stumbles", "plan-adherence", "skill-timeline")

_WORKTREE = "--claude-worktrees-"
_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?(Z|[+-]\d\d:\d\d)?")
_DRAIN = 1024 * 1024
_NOT_PERSONAL = "not a personal session"
_NOT_FOUND = "no session found"


class Refused(ValueError):
    """A transcript or output path the diagnosis may not touch. The message names no folder or cwd."""


@dataclass(frozen=True)
class Line:
    number: int
    size: int
    head: bytes
    complete: bool


@dataclass(frozen=True)
class Transcript:
    path: Path
    session_id: str
    parent_id: str
    stem: str
    subagent: bool


def _load_cfg(path: Path | None = None):
    return learn_config.load_learn_config(path)


def iter_lines(path: Path, keep: int) -> Iterator[Line]:
    """One Line per newline-ended line (and a last line without one); never more than keep+1 bytes of a line in memory."""
    with open(path, "rb") as fh:
        number = 0
        while True:
            data = fh.readline(keep + 1)
            if not data:
                return
            number += 1
            if data.endswith(b"\n"):
                size = len(data) - 1
            elif len(data) <= keep:
                size = len(data)  # last line, no newline
            else:
                size = len(data)
                while True:
                    chunk = fh.readline(_DRAIN)
                    if not chunk:
                        break
                    if chunk.endswith(b"\n"):
                        size += len(chunk) - 1
                        break
                    size += len(chunk)
            head = data[:size] if size <= keep else data[:keep]
            yield Line(number, size, head, size <= keep)


def personal_paths(cfg) -> list[Path]:
    """The KB and repos a session may belong to: configured, and not owned by an excluded owner."""
    found = []
    for p in [cfg.kb, *cfg.repos]:
        if p is not None and _common.personal_repo(Path(p), cfg):
            found.append(Path(p))
    return found


def _folder_matches(folder: str, p: Path) -> bool:
    for q in {p, p.resolve()}:
        name = encode_project(q)
        if folder == name or folder.startswith(name + _WORKTREE):
            return True
    return False


def _first_cwd(path: Path) -> str | None:
    for line in iter_lines(path, MAX_LINE):
        if line.number > FIRST_RECORDS:
            break
        if not line.complete:
            continue
        try:
            obj = json.loads(line.head)
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("cwd"), str):
            return obj["cwd"]
    return None


def check_transcript(path: Path, cfg, projects_root: Path | None = None) -> Transcript:
    root = projects_root if projects_root is not None else PROJECTS_ROOT
    path = Path(path)
    try:
        rel = path.relative_to(root)
    except ValueError:
        try:
            rel = path.relative_to(root.resolve())
            root = root.resolve()
        except ValueError:
            raise Refused("transcript is outside the projects folder") from None
    if ".." in rel.parts:
        raise Refused("transcript is outside the projects folder")
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise Refused("transcript path contains a symlink")
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise Refused(_NOT_FOUND) from None
    if not real.is_relative_to(root.resolve()):
        raise Refused("transcript is outside the projects folder")
    if not path.is_file() or path.suffix != ".jsonl":
        raise Refused("transcript is not a .jsonl file")
    parts = rel.parts
    if len(parts) == 2:
        folder, sid, stem, sub = parts[0], parts[1][:-6], parts[1][:-6], False
    elif len(parts) == 4 and parts[2] == "subagents":
        folder, sid, stem, sub = parts[0], parts[1], parts[3][:-6], True
        if not STEM.fullmatch(stem):
            raise Refused("unexpected transcript layout")
    else:
        raise Refused("unexpected transcript layout")
    if not SESSION_ID.fullmatch(sid):
        raise Refused("unexpected transcript layout")
    matched = [p for p in personal_paths(cfg) if _folder_matches(folder, p)]
    if not matched:
        raise Refused(_NOT_PERSONAL)
    try:
        cwd = _first_cwd(path)
    except OSError:
        raise Refused(_NOT_PERSONAL) from None
    if cwd is None:
        raise Refused(_NOT_PERSONAL)
    cwd_path = Path(cwd)
    if not cwd_path.is_absolute() or ".." in cwd_path.parts or encode_project(cwd_path) != folder:
        raise Refused(_NOT_PERSONAL)
    if not any(cwd_path.is_relative_to(q) for p in matched for q in {p, p.resolve()}):
        raise Refused(_NOT_PERSONAL)
    return Transcript(path, sid, sid, stem, sub)


def _subdirs(root: Path) -> list[Path]:
    try:
        return sorted(p for p in root.iterdir() if not p.is_symlink() and p.is_dir())
    except OSError:
        return []


def find_transcript(arg: str, cfg, projects_root: Path | None = None, cwd: Path | None = None) -> Path:
    root = projects_root if projects_root is not None else PROJECTS_ROOT
    if "/" in arg or arg.endswith(".jsonl"):
        return Path(arg)
    if arg == "latest":
        folder = root / encode_project((cwd if cwd is not None else Path.cwd()).resolve())
        newest, newest_mtime = None, -1.0
        if folder.is_dir() and not folder.is_symlink():
            for p in folder.glob("*.jsonl"):
                try:
                    if p.is_symlink() or not p.is_file():
                        continue
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                if mtime > newest_mtime:
                    newest, newest_mtime = p, mtime
        if newest is None:
            raise Refused(_NOT_FOUND)
        return newest
    if not SESSION_ID.fullmatch(arg):
        raise Refused("not a session id")
    paths = personal_paths(cfg)
    for folder in _subdirs(root):
        if not any(_folder_matches(folder.name, p) for p in paths):
            continue
        candidate = folder / f"{arg}.jsonl"
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    raise Refused(_NOT_FOUND)


def subagent_files(t: Transcript, projects_root: Path | None = None, cfg=None) -> list[Path]:
    """Sorted *.jsonl directly under <folder>/<id>/subagents/, symlinks skipped.

    With cfg each file also passes check_transcript (resolve_session always passes it)."""
    root = projects_root if projects_root is not None else PROJECTS_ROOT
    if t.subagent:
        return []
    base = t.path.parent / t.session_id
    sub = base / "subagents"
    if base.is_symlink() or sub.is_symlink() or not sub.is_dir():
        return []
    found = []
    for p in sorted(sub.glob("*.jsonl")):
        if p.is_symlink() or not p.is_file() or not STEM.fullmatch(p.stem):
            continue
        if cfg is not None:
            try:
                check_transcript(p, cfg, root)
            except Refused:
                continue
        found.append(p)
    return found


def resolve_session(session_id: str, cfg, stem: str | None = None,
                    projects_root: Path | None = None) -> Transcript:
    """The one way commands find a transcript: a session id (and a subagent stem), never a path."""
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("not a session id")
    if stem is not None and not STEM.fullmatch(stem):
        raise ValueError("not a subagent stem")
    t = check_transcript(find_transcript(session_id, cfg, projects_root), cfg, projects_root)
    if stem is None:
        return t
    for p in subagent_files(t, projects_root, cfg):
        if p.stem == stem:
            return check_transcript(p, cfg, projects_root)
    raise Refused(_NOT_FOUND)


def diagnosis_dir(cfg, session_id: str) -> Path:
    """<local dir>/diagnoses/<id>, not created; refused under the KB or a repo (slices copy raw bodies)."""
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("not a session id")
    path = learn_config.local_dir(cfg) / "diagnoses" / session_id
    real = path.resolve()
    for p in [cfg.kb, *cfg.repos]:
        if p is not None and real.is_relative_to(Path(p).resolve()):
            raise Refused("diagnosis folder must not be inside the KB or a repo")
    return path


def make_private_dir(path: Path) -> Path:
    """Create path and missing parents with DIR_MODE (umask cannot loosen it); refuse symlinks."""
    path = Path(path)
    missing = []
    cur = path
    while True:
        if cur.is_symlink():
            raise Refused("refusing a symlink in the output path")
        if cur.exists():
            break
        missing.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for d in reversed(missing):
        os.mkdir(d, DIR_MODE)
        d.chmod(DIR_MODE)
    return path


def write_private(path: Path, text: str) -> None:
    """Atomic write with FILE_MODE: same-folder temp file made with O_EXCL, then os.replace."""
    path = Path(path)
    if path.is_symlink():
        raise Refused("refusing to write through a symlink")
    tmp = path.parent / f".{path.name}.{os.getpid()}.{os.urandom(6).hex()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _first_user_timestamp(path: Path) -> tuple[str, int]:
    first, count = "-", 0
    for line in iter_lines(path, MAX_LINE):
        count += 1
        if first != "-" or not line.complete:
            continue
        try:
            obj = json.loads(line.head)
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and obj.get("type") == "user":
            ts = obj.get("timestamp")
            first = ts if isinstance(ts, str) and _TIMESTAMP.fullmatch(ts) else "-"
    return first, count


def _locate(args) -> list[str]:
    cfg = _load_cfg(Path(args.config) if args.config else None)
    cwd = Path(args.cwd) if args.cwd else None
    t = check_transcript(find_transcript(args.target, cfg, cwd=cwd), cfg)
    first, count = _first_user_timestamp(t.path)
    out = [f"SESSION: {t.session_id}", f"FIRST: {first}", f"LINES: {count}"]
    out += [f"SUBAGENT: {p.stem}" for p in subagent_files(t, cfg=cfg)]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="diagnose.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    loc = sub.add_parser("locate")
    loc.add_argument("target", help="session id, `latest`, or a transcript path")
    loc.add_argument("--cwd")
    loc.add_argument("--config")
    args = ap.parse_args(argv)
    try:
        lines = _locate(args)
    except ValueError as exc:
        print(f"diagnose locate: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("diagnose locate: cannot read the transcript", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())

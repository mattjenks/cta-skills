#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Scope of the KB audit: which memory files an audit reads, and the dates git gives them.

Usage: kb_audit.py scope [--config PATH]

Prints JSON `{"files": [{"path", "group", "size", "dates"}], "branch_changed": [...]}`.
Symlinks and paths that resolve outside their own root are never listed. Git is called with argv
lists and a timeout.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import learn_config
from rot import _common

PROJECTS_ROOT = Path.home() / ".claude" / "projects"
EXCLUDED = frozenset({"DECISIONS.md", "inbox.md"})
_HEADER = re.compile(r"^[0-9a-f]{40} \d+ (\d+)")


@dataclass(frozen=True)
class ScopeFile:
    path: Path
    group: Literal["always", "kb", "auto"]
    size: int


def encode_project(path: Path) -> str:
    """Auto-memory folder name: the absolute path with `/` and `.` replaced by `-`."""
    return str(path).replace("/", "-").replace(".", "-")


def _safe(path: Path, root: Path) -> bool:
    """A regular, non-symlink file whose resolved path stays under the resolved root."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def scope(cfg, projects_root: Path = PROJECTS_ROOT) -> list[ScopeFile]:
    found: list[ScopeFile] = []
    seen: set[Path] = set()

    def add(path: Path, group: str) -> None:
        try:
            key = path.resolve()
            size = path.stat().st_size
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            found.append(ScopeFile(path, group, size))  # type: ignore[arg-type]

    always = [p for p in (cfg.persona, *cfg.context) if p is not None]
    for path in always:
        if path.is_file():
            add(path, "always")
    if cfg.kb is not None and _safe(cfg.kb / "CLAUDE.md", cfg.kb):
        add(cfg.kb / "CLAUDE.md", "always")

    if cfg.kb is not None:
        for pattern in cfg.kb_audit_files:
            for path in sorted(cfg.kb.glob(pattern)):
                if path.name not in EXCLUDED and _safe(path, cfg.kb):
                    add(path, "kb")

    projects = [p for p in (cfg.kb, *cfg.repos) if p is not None]
    for project in projects:
        if not _common.personal_repo(project, cfg):
            continue
        memory = projects_root / encode_project(project) / "memory"
        if memory.is_symlink() or not memory.is_dir():
            continue
        for path in sorted(memory.glob("*.md")):
            if _safe(path, memory):
                add(path, "auto")
    return found


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def blame_dates(path: Path) -> dict[int, str]:
    """Line number to ISO committer date; empty when git does not track the file."""
    out = _git(path.parent, "blame", "--line-porcelain", "--", path.name)
    if not out:
        return {}
    dates: dict[int, str] = {}
    line = 0
    for row in out.splitlines():
        header = _HEADER.match(row)
        if header:
            line = int(header.group(1))
        elif row.startswith("committer-time ") and line:
            try:
                stamp = int(row.split()[1])
            except ValueError:
                continue
            dates[line] = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
    return dates


def _default_branch(kb: Path) -> str:
    out = _git(kb, "symbolic-ref", "refs/remotes/origin/HEAD")
    if out and out.strip():
        return out.strip().removeprefix("refs/remotes/")
    return "main"


def branch_changed(kb: Path) -> set[str]:
    """KB-relative paths changed on branches not yet merged into the default branch."""
    out = _git(kb, "log", "--branches", "--remotes", "--not", _default_branch(kb),
               "--name-only", "--format=")
    return {line for line in (out or "").splitlines() if line.strip()}


def _load_cfg(path: Path | None = None):
    return learn_config.load_learn_config(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kb_audit.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scope")
    sc.add_argument("--config")
    args = ap.parse_args(argv)
    cfg = _load_cfg(Path(args.config) if args.config else None)
    files = scope(cfg, PROJECTS_ROOT)
    changed = sorted(branch_changed(cfg.kb)) if cfg.kb is not None else []
    print(json.dumps({
        "files": [{"path": str(f.path), "group": f.group, "size": f.size,
                   "dates": {str(k): v for k, v in blame_dates(f.path).items()}} for f in files],
        "branch_changed": changed,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())

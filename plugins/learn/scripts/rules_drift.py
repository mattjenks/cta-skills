#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Rules drift: do the rules and skills in the personal repos still match the code they describe?

Usage (wired in a later task):
       rules_drift.py scope [--all] [--config PATH]
       rules_drift.py record [--input FILE] [--config PATH]   (results JSON from FILE)

This part holds the scope: `scope_files` lists the rules files (`CLAUDE.md`, `AGENTS.md`,
`.claude/rules`), the skill files and the KB's `CLAUDE.md` and `PREFERENCES.md`; `select` picks
the files due for a check (never checked, or the repo changed in the last 8 days, at most 40,
stalest first). Symlinks, files that resolve outside their root and files over 256 KB are never
listed. Git is called with argv lists and a timeout. Every path, key and note is sanitized.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import audit_common
import sanitize
from rot import _common

WINDOW_DAYS = 8
CAP = 40
MAX_FILE = 256 * 1024
STATUSES = ("true", "false", "unclear")
KINDS = ("path", "command", "script", "map", "tool")
RULE_GLOBS = ("CLAUDE.md", "AGENTS.md", ".claude/rules/*.md")
SKILL_GLOBS = ("skills/*/SKILL.md", "skills/*/references/*.md",
               ".claude/skills/*/SKILL.md", ".claude/skills/*/references/*.md",
               "plugins/*/skills/*/SKILL.md", "plugins/*/skills/*/references/*.md")
KB_FILES = ("CLAUDE.md", "PREFERENCES.md")


@dataclass(frozen=True)
class ScopeFile:
    path: Path
    group: Literal["kb", "rules", "skill"]
    size: int
    root: Path
    key: str


def repo_key(repo: Path) -> str:
    """`repo:<owner/name>` for a github origin, else `local:<folder name>`."""
    owner = _common.origin_repo(repo)
    return sanitize.path(f"repo:{owner}" if owner else f"local:{repo.name}")


def _resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def _collect(root: Path, group: str, patterns, prefix: str,
             files: list[ScopeFile], notes: list[str]) -> None:
    found: set[Path] = set()
    for pattern in patterns:
        try:
            found.update(root.glob(pattern))
        except (OSError, ValueError):
            continue
    for path in sorted(found, key=lambda p: p.relative_to(root).as_posix()):
        shown = sanitize.path(path.relative_to(root).as_posix())
        if not audit_common.safe(path, root):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE:
            notes.append(sanitize.path(f"{shown} is over 256 KB; skipped"))
            continue
        files.append(ScopeFile(path, group, size, root, sanitize.path(f"{prefix}:{shown}")))


def scope_files(cfg) -> tuple[list[ScopeFile], list[str]]:
    """Every candidate file (KB first, then each repo in config order) and notes."""
    files: list[ScopeFile] = []
    notes: list[str] = []
    seen: set[Path] = set()
    if cfg.kb is not None:
        seen.add(_resolve(cfg.kb))
        _collect(cfg.kb, "kb", KB_FILES, "kb", files, notes)
    keys: set[str] = set()
    for repo in cfg.repos:
        resolved = _resolve(repo)
        if resolved in seen:
            continue
        seen.add(resolved)
        if not _common.personal_repo(repo, cfg):
            continue
        key = repo_key(repo)
        if key in keys:
            notes.append(sanitize.path(f"two repos share the identity {key}; the second is skipped"))
            continue
        keys.add(key)
        _collect(repo, "rules", RULE_GLOBS, key, files, notes)
        _collect(repo, "skill", SKILL_GLOBS, key, files, notes)
    return files, notes


def changed_since(root: Path, since: date) -> bool:
    out = audit_common.git(root, "log", f"--since={since.isoformat()}", "-1", "--format=%H")
    return bool(out and out.strip())


def select(files: list[ScopeFile], checked: dict[str, str], today: date, *,
           all_files: bool = False) -> tuple[list[ScopeFile], list[str]]:
    """The files due for a check, stalest first, at most CAP; the keys left over."""
    since = today - timedelta(days=WINDOW_DAYS)
    recent: dict[Path, bool] = {}

    def due(f: ScopeFile) -> bool:
        if all_files or f.key not in checked:
            return True
        if f.root not in recent:
            recent[f.root] = changed_since(f.root, since)
        return recent[f.root]

    ordered = sorted((f for f in files if due(f)), key=lambda f: (checked.get(f.key, ""), f.key))
    return ordered[:CAP], [f.key for f in ordered[CAP:]]

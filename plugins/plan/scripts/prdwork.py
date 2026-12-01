#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Open a knowledge-base worktree for a project's PRD.

The plan stage writes `prd.md` into a git worktree of the owner's knowledge base, on
its own branch, so the live checkout is never touched. Stdlib only.

CLI (prints JSON):
  prdwork.py open --slug S [--date YYYY-MM-DD] [--root DIR] [--config PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import date as Date
from pathlib import Path

SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
PART_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
DEFAULT_ROOT = Path.home() / ".local/share/cta/kb-worktrees"
LEGACY = "reqs" + ".md"
README_TEMPLATE = """# {slug}

Purpose: TBD — needs owner.

| Document | Holds |
| --- | --- |
| [prd.md](prd.md) | Requirements (the PRD) |
"""


class PrdError(Exception):
    """The knowledge base cannot be used to open a PRD."""


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _ok(cwd: Path, *args: str) -> bool:
    try:
        return _git(cwd, *args, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _out(cwd: Path, *args: str) -> str:
    try:
        r = _git(cwd, *args, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _fetch(kb: Path) -> None:
    """Best-effort fetch: offline or hung remotes degrade to local refs."""
    try:
        _git(kb, "fetch", "--quiet", check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _check_slug(value: str, what: str) -> None:
    if not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value):
        raise ValueError(f"{what} {value!r} must match [a-z0-9][a-z0-9-]{{0,62}}")


def _check_projects_dir(value: str) -> None:
    parts = value.split("/")
    if value.startswith("/") or any(p in ("", ".", "..") or not PART_PATTERN.fullmatch(p) for p in parts):
        raise PrdError(
            f"`projects_dir` {value!r} must be a relative path of parts matching [A-Za-z0-9._-]+, without `..`"
        )


def load_config(path: Path | None = None) -> tuple[Path, str]:
    """`(kb, projects_dir)` from the CTA config (`$CTA_CONFIG`, else ~/.config/cta/config.toml)."""
    cfg = Path(path) if path else Path(
        os.environ.get("CTA_CONFIG") or Path.home() / ".config/cta/config.toml"
    )
    cfg = cfg.expanduser()
    try:
        data = tomllib.loads(cfg.read_text()) if cfg.exists() else {}
    except tomllib.TOMLDecodeError as exc:
        raise PrdError(f"{cfg} is not valid TOML ({exc})") from exc
    kb = data.get("kb")
    if not isinstance(kb, str) or not kb.strip():
        raise PrdError(f"`kb` is not set in {cfg}; run /core:init-kb")
    projects_dir = data.get("projects_dir")
    if not isinstance(projects_dir, str) or not projects_dir:
        projects_dir = "projects"
    _check_projects_dir(projects_dir)
    return Path(kb).expanduser(), projects_dir


def _require_repo(kb: Path) -> None:
    top = _out(kb, "rev-parse", "--show-toplevel") if Path(kb).is_dir() else ""
    if not top or Path(top).resolve() != Path(kb).resolve():
        raise PrdError(f"knowledge base at {kb} is not a git repo; run /core:init-kb")


def _base_ref(kb: Path) -> str:
    """Default branch ref: origin/HEAD, else a conventional local default."""
    head = _out(kb, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head and _ok(kb, "rev-parse", "--verify", "-q", head):
        return head
    configured = _out(kb, "config", "init.defaultBranch")
    names = [n for n in (configured, "main", "master", "trunk") if n]
    for name in names:
        if _ok(kb, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{name}"):
            return f"origin/{name}"
    for name in names:
        if _ok(kb, "rev-parse", "--verify", "-q", f"refs/heads/{name}"):
            return name
    current = _out(kb, "symbolic-ref", "--short", "HEAD")
    if current:
        return current
    raise PrdError(f"knowledge base at {kb} has no default branch to build from")


def _worktree_paths(kb: Path) -> dict[Path, str]:
    """Registered worktrees: resolved path -> branch name ('' when detached)."""
    found: dict[Path, str] = {}
    path: Path | None = None
    for line in _out(kb, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line[9:]).resolve()
            found[path] = ""
        elif line.startswith("branch ") and path is not None:
            found[path] = line[7:].removeprefix("refs/heads/")
    return found


def _check_no_symlinks(worktree: Path, folder: Path, readme: Path, prd: Path, legacy: Path) -> None:
    """Refuse symlinks anywhere between the worktree and the files we touch."""
    here = worktree
    for part in folder.relative_to(worktree).parts:
        here = here / part
        if here.is_symlink():
            raise PrdError(f"{here} is a symlink; refusing to write through it")
    for f in (readme, prd, legacy):
        if f.is_symlink():
            raise PrdError(f"{f} is a symlink; refusing to use it")
    if not folder.resolve().is_relative_to(worktree.resolve()):
        raise PrdError(f"{folder} resolves outside the worktree {worktree}")


def open_prd(
    kb: Path,
    projects_dir: str,
    slug: str,
    today: Date,
    root: Path | None = None,
) -> dict:
    """Create (or reuse) the worktree for one PRD and its project folder."""
    _check_slug(slug, "slug")
    _check_projects_dir(projects_dir)
    kb = Path(kb).expanduser()
    root = Path(root).expanduser() if root is not None else DEFAULT_ROOT
    _require_repo(kb)

    name = f"{slug}-{today.isoformat()}-prd"
    branch = f"plan/{name}"
    worktree = root / name

    if _out(kb, "remote"):
        _fetch(kb)

    registered = _worktree_paths(kb)
    if worktree.resolve() in registered:
        if registered[worktree.resolve()] != branch:
            raise PrdError(f"worktree {worktree} exists but is not on branch {branch}")
    elif worktree.exists():
        raise PrdError(f"{worktree} exists and is not a worktree of {kb}")
    else:
        root.mkdir(parents=True, exist_ok=True)
        if _ok(kb, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"):
            args = ["worktree", "add", str(worktree), branch]
        else:
            args = ["worktree", "add", "-b", branch, str(worktree), _base_ref(kb)]
        try:
            _git(kb, *args)
        except subprocess.CalledProcessError as exc:
            raise PrdError(f"git worktree add failed: {exc.stderr.strip()}") from exc

    folder = worktree / projects_dir / slug
    readme, prd, legacy = folder / "README.md", folder / "prd.md", folder / LEGACY
    _check_no_symlinks(worktree, folder, readme, prd, legacy)

    folder.mkdir(parents=True, exist_ok=True)
    _check_no_symlinks(worktree, folder, readme, prd, legacy)
    created = False
    if not readme.exists():
        readme.write_text(README_TEMPLATE.format(slug=slug))
        created = True

    found = "prd" if prd.exists() else "reqs" if legacy.exists() else "none"
    return {
        "worktree": str(worktree),
        "branch": branch,
        "folder": str(folder),
        "prd": str(prd),
        "found": found,
        "legacy": str(legacy) if found == "reqs" else None,
        "readme_created": created,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    op = sub.add_parser("open")
    op.add_argument("--slug", required=True)
    op.add_argument("--date", type=Date.fromisoformat, default=None)
    op.add_argument("--root", type=Path, default=None)
    op.add_argument("--config", type=Path, default=None)
    args = ap.parse_args(argv)

    try:
        kb, projects_dir = load_config(args.config)
        result = open_prd(kb, projects_dir, args.slug, args.date or Date.today(), args.root)
        print(json.dumps(result))
    except (PrdError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

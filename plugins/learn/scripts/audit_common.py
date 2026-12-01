"""Helpers shared by the audits (kb-audit, rules-drift): git calls, path checks, fingerprints,
evidence validation, atomic writes and bounded input. Stdlib only; no function prints."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import sanitize
from rot import _common

MAX_CLAIM = 500
MAX_INPUT = 1_000_000
_NORM_DROP = re.compile(r"[^a-z0-9 ]")
_HEADER = re.compile(r"^[0-9a-f]{40} \d+ (\d+)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KIND = re.compile(r"[a-z]+")
SAFE_REL = re.compile(r"[A-Za-z0-9._/@-]+")  # a root-relative path with no spaces or control characters


def git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def under(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def safe(path: Path, root: Path) -> bool:
    """A regular, non-symlink file whose resolved path stays under the resolved root."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def positive_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{what} must be a positive integer")
    return value


def fingerprint(prefix: str, key: str, text: str, kind: str | None = None) -> str:
    """`<prefix>|<key>|[<kind>|]<12 hex of sha256(normalized text)>`; no line number."""
    if kind is not None and not _KIND.fullmatch(kind):
        raise ValueError("kind must be lowercase letters")
    norm = _NORM_DROP.sub("", re.sub(r"\s+", " ", str(text).lower())).strip()
    digest = hashlib.sha256(norm.encode()).hexdigest()[:12]
    middle = f"{kind}|" if kind is not None else ""
    return f"{prefix}|{sanitize.path(key)}|{middle}{digest}"


def blame_dates(path: Path) -> dict[int, str]:
    """Line number to ISO committer date; empty when git does not track the file."""
    out = git(path.parent, "blame", "--line-porcelain", "--", path.name)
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


def _lines(path: Path, line: int) -> list[str]:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError as exc:
        raise ValueError("scope file cannot be read") from exc
    if line > len(lines):
        raise ValueError("claim line is out of range or empty")
    return lines


def line_text(path: Path, line: int) -> str:
    """The text of line `line` (1-based) of a scope file, trimmed; the audit never takes claim text from the model."""
    lines = _lines(path, line)
    if not lines[line - 1].strip():
        raise ValueError("claim line is out of range or empty")
    return lines[line - 1].strip()[:MAX_CLAIM]


def evidence_text(path: Path, line: int) -> str:
    """Like `line_text`, but a blank line gives an empty string; a line past the end still raises."""
    return _lines(path, line)[line - 1].strip()[:MAX_CLAIM]


def tracked(path: Path, root: Path | None = None) -> bool:
    """Whether git tracks the file. With `root`, ask that repo (a nested repo cannot answer for it)."""
    if root is None:
        return git(path.parent, "ls-files", "--error-unmatch", "--", path.name) is not None
    try:
        name = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return False
    return git(root, "ls-files", "--error-unmatch", "--", name) is not None


def in_dotgit(path: Path) -> bool:
    try:
        return ".git" in path.resolve().parts
    except (OSError, RuntimeError):
        return False


def search_roots(cfg) -> list[Path]:
    """The KB and the repos whose owner is not excluded: where evidence may live and the audit may search."""
    return [p for p in (cfg.kb, *cfg.repos) if p is not None and _common.personal_repo(p, cfg)]


def validate_evidence(raw: object, cfg, allowed: set[Path], *, relative_to: Path | None,
                      need_date: bool = True, confine: tuple[Path, ...] | None = None,
                      require_tracked: bool = False) -> tuple[dict | None, Path | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, dict) or not isinstance(raw.get("file"), str):
        raise ValueError("evidence must be null or an object with a file")
    base = Path(raw["file"])
    if not base.is_absolute() and relative_to is not None:
        base = relative_to / base
    try:
        resolved = base.resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError("evidence file does not resolve") from exc
    roots = list(confine) if confine is not None else search_roots(cfg)
    if confine is not None:
        if not any(under(resolved, r) for r in confine):
            raise ValueError("evidence file is outside its root")
    elif resolved not in allowed and not any(under(resolved, r) for r in roots):
        raise ValueError("evidence file is outside the knowledge base and repos")
    if base.is_symlink() or not resolved.is_file():
        raise ValueError("evidence file must be an existing regular file")
    home = None
    if confine is not None:
        home = next((r for r in confine if under(resolved, r)), None)
        if home is None or not SAFE_REL.fullmatch(resolved.relative_to(home.resolve()).as_posix()):
            raise ValueError("evidence path is not plain")
    if require_tracked:
        if in_dotgit(resolved):
            raise ValueError("evidence is inside .git")
        if not tracked(resolved, home):
            raise ValueError("evidence is not tracked")
    day = raw.get("date")
    if day is not None or need_date:
        if not isinstance(day, str) or not _DATE.fullmatch(day):
            raise ValueError("evidence date must be YYYY-MM-DD")
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise ValueError("evidence date must be YYYY-MM-DD") from exc
    number = positive_int(raw.get("line"), "evidence line")
    blamed = blame_dates(resolved)
    if blamed:  # git-tracked: the commit date, never the model's word
        if number not in blamed:
            raise ValueError("evidence line is out of range")
        day = blamed[number]
    elif day is None:
        try:
            stamp = resolved.stat().st_mtime
        except OSError as exc:
            raise ValueError("evidence file must be an existing regular file") from exc
        day = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
    shown = str(resolved)
    for root in roots:
        if under(resolved, root):
            shown = resolved.relative_to(root.resolve()).as_posix()
            break
    return ({"file": sanitize.path(shown), "line": number, "date": day}, resolved)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def fence(lines: list[str]) -> str:
    longest = max((len(m) for t in lines for m in re.findall(r"`+", t)), default=0)
    mark = "`" * max(3, longest + 1)
    return "\n".join([mark, *lines, mark])


def load_input(path: str | None) -> object:
    """JSON from the file (or stdin when `path` is None), at most MAX_INPUT bytes."""
    try:
        if path is not None:
            with open(path, "rb") as fh:
                raw = fh.read(MAX_INPUT + 1)
        else:
            raw = sys.stdin.read(MAX_INPUT + 1).encode()
    except (OSError, UnicodeError) as exc:
        raise ValueError("input cannot be read") from exc
    if len(raw) > MAX_INPUT:
        raise ValueError("input is too large")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise ValueError("input is not valid JSON") from exc

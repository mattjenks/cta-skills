"""Facts in memory that the kb audit found wrong, plus the health of the audit itself.

Items name the file, line, evidence file and date. The claim text stays in the ledger.
"""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import kb_audit
import sanitize
from model import RotItem
from rot import _common

KIND = "stale"
CAP = 9500  # core's session_context.CAP, pinned by a test
STALE_DAYS = 8
MAX_DECODINGS = 4096
PROJECTS_ROOT = kb_audit.PROJECTS_ROOT


def _under(path: Path, root: Path | None) -> bool:
    try:
        return root is not None and path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def _contradicted(led: dict, cfg) -> list[RotItem]:
    items: list[RotItem] = []
    repo = (_common.origin_repo(cfg.kb) or "") if cfg.kb is not None else ""
    for f in led.get("findings", []):
        if not isinstance(f, dict) or f.get("status") != "contradicted":
            continue
        ev, line, fp = f.get("evidence"), f.get("line"), f.get("fingerprint")
        if (not isinstance(ev, dict) or not isinstance(line, int) or isinstance(line, bool)
                or not isinstance(fp, str) or not fp):
            continue
        file = str(f.get("file", ""))
        items.append(_common.item(
            "stale", f"{sanitize.path(file)}:{line}",
            f"contradicted by {sanitize.path(ev.get('file', ''))} ({sanitize.line(ev.get('date', ''))})",
            "run /learn:kb-fix", fingerprint=fp,
            repo=repo if _under(Path(file), cfg.kb) else ""))
    return items


def _unsupported(led: dict) -> list[RotItem]:
    count = sum(1 for f in led.get("findings", [])
                if isinstance(f, dict) and f.get("status") == "unsupported")
    if not count:
        return []
    return [_common.item("stale", "kb-audit", f"{count} memory claims have no evidence",
                         "answer them in /learn:kb-fix",
                         fingerprint=f"fact|unsupported|{sanitize.path(led.get('run', ''))}",
                         accept=False)]


def _misfiled(led: dict) -> list[RotItem]:
    count = sum(1 for f in led.get("findings", [])
                if isinstance(f, dict) and f.get("status") == "misfiled")
    if not count:
        return []
    return [_common.item("stale", "kb-audit", f"{count} KB pages are operations records",
                         "move each to its plugin's database",
                         fingerprint=f"fact|misfiled|{sanitize.path(led.get('run', ''))}",
                         accept=False)]


def _read(path: Path | None) -> str | None:
    try:
        return path.read_text(errors="replace") if path is not None else None
    except OSError:
        return None


def _context(cfg) -> list[RotItem]:
    blocks = []
    for path in (cfg.persona, *cfg.context):
        text = _read(path)
        if text is not None:
            blocks.append(f"===== {path.name} =====\n{text.rstrip()}")
    total = len("\n".join(blocks))
    if total <= CAP:
        return []
    return [_common.item(
        "stale", "session context",
        f"always-loaded files total {total} characters, over the {CAP} cap; "
        "the last files are dropped",
        "shorten or split the largest context file",
        fingerprint="fact|context-cap", accept=False)]


def _decodes(name: str) -> bool:
    """True when some reading of each `-` as `/`, `.` or `-` names an existing path.

    Over MAX_DECODINGS candidates the answer is True, so the folder is skipped."""
    tokens = name.split("-")[1:] if name.startswith("-") else name.split("-")
    if not tokens:
        return False
    seen = 0
    listed: dict[Path, list[str]] = {}

    def children(base: Path) -> list[str]:
        if base not in listed:
            try:
                listed[base] = [p.name for p in base.iterdir()]
            except OSError:
                listed[base] = []
        return listed[base]

    def walk(base: Path, part: str, rest: list[str]) -> bool:
        nonlocal seen
        seen += 1
        if seen > MAX_DECODINGS:
            return True
        if not any(c.startswith(part) for c in children(base)):
            return False  # no entry can still grow into this name
        if not rest:
            return (base / part).exists()
        head, tail = rest[0], rest[1:]
        if (base / part).is_dir() and walk(base / part, head, tail):
            return True
        return walk(base, f"{part}.{head}", tail) or walk(base, f"{part}-{head}", tail)

    return walk(Path("/"), tokens[0], tokens[1:])


def _orphans(cfg) -> list[RotItem]:
    projects = [p for p in (cfg.kb, *cfg.repos) if p is not None and _common.personal_repo(p, cfg)]
    try:
        names = sorted(p.name for p in PROJECTS_ROOT.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    items: list[RotItem] = []
    for name in names:
        for project in projects:
            if (name.endswith("-" + kb_audit.encode_project(Path(project.name)).lstrip("-"))
                    and name != kb_audit.encode_project(project)):
                if not _decodes(name):
                    digest = hashlib.sha256(name.encode()).hexdigest()[:12]
                    items.append(_common.item(
                        "stale", f"auto-memory for {sanitize.path(project.name)}",
                        "memory saved under a path that no longer exists",
                        "move it to the current project's memory or delete it",
                        fingerprint=f"fact|orphan|{digest}", accept=False))
                break
    return items


def _ledger_age(led: dict | None, week) -> list[RotItem]:
    run = None
    if led is not None:
        try:
            run = date.fromisoformat(str(led.get("run")))
        except ValueError:
            run = None
    if run is not None and (week.end - run).days <= STALE_DAYS:
        return []
    problem = "kb-audit has never run" if run is None else f"kb-audit has not run since {run.isoformat()}"
    return [_common.item("stale", "kb-audit", problem, "run /learn:kb-audit",
                         fingerprint="fact|ledger", accept=False)]


def check(week, cfg) -> list[RotItem]:
    led = kb_audit.load_ledger(cfg)
    items = [*_contradicted(led, cfg), *_unsupported(led), *_misfiled(led)] if led else []
    return [*items, *_context(cfg), *_orphans(cfg), *_ledger_age(led, week)]

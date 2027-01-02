#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""SessionStart (matcher `compact`) hook: tell a compacted build controller where to resume.

Reads `.cta/active-build` (found from the payload `cwd`) and `<folder>/progress.md`, and emits one
`additionalContext` line with paths and the number, title and status of the next task, or of every
task in progress when several run at once. Read-only: it writes
nothing, runs only `git rev-parse` and `git ls-files` (file monitor and fetching off), never exits
non-zero, and prints nothing when no build is active or on any error.

Both inputs are untrusted (a cloned repo can commit a pointer; ledger titles can trace to issue
text), so every injected field is validated first and ledger notes are never injected. A pointer
that git tracks prints nothing: a real pointer is always untracked.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

POINTER = Path(".cta") / "active-build"
LEDGER_CAP = 256 * 1024
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
NUMBER = re.compile(r"\d{1,3}")
STATUSES = {"todo", "building", "reviewing", "fixing", "done", "blocked"}
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
SEPARATOR_CELL = re.compile(r":?-+:?")
TITLE_MAX = 80
TASKS_MAX = 10  # the ledger is untrusted, so the injected list has a limit
PREFIX = "[cta build] Context was compacted during build"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    # the project's config can name programs: no file monitor, and no fetch for a missing object
    return subprocess.run(["git", "-c", "core.fsmonitor=", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=5,
                          env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})


def find_root(cwd: Path) -> Path | None:
    try:
        result = _git(cwd, "rev-parse", "--show-toplevel")
        top = result.stdout.strip()
        if result.returncode == 0 and top:
            return Path(top)
    except Exception:
        pass
    for parent in (cwd, *cwd.parents):
        if (parent / POINTER).is_file():
            return parent
    return None


def pointer_tracked(root: Path) -> bool:
    try:
        return _git(root, "ls-files", "--error-unmatch", str(POINTER)).returncode == 0
    except Exception:
        return False


def _cells(line: str) -> list[str]:
    text = line.strip()
    text = text[1:] if text.startswith("|") else text
    text = text[:-1] if text.endswith("|") else text
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", text)]


def read_ledger(path: Path) -> list[dict[str, str]]:
    try:
        with open(path, "rb") as handle:
            text = handle.read(LEDGER_CAP).decode("utf-8", errors="replace")
    except OSError:
        return []
    header: list[str] | None = None
    legacy = False
    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if header is None:
            if stripped.startswith("|"):
                names = [cell.lower() for cell in _cells(stripped)]
                if "#" in names and "status" in names:
                    header = names
                elif names[:2] == ["task", "title"] and "status" in names:
                    header = names
                    legacy = True
            continue
        if not stripped:
            continue
        if not stripped.startswith("|"):
            break
        cells = _cells(stripped)
        if all(SEPARATOR_CELL.fullmatch(cell) for cell in cells):
            continue
        if len(cells) >= len(header):
            row = dict(zip(header, cells))
            if legacy:
                row["#"], row["task"] = row.get("task", ""), row.get("title", "")
            rows.append(row)
    return rows


def _title(raw: str) -> str:
    cleaned = CONTROL.sub("", raw).replace("`", "")
    return " ".join(cleaned.split())[:TITLE_MAX].rstrip()


def _load_pointer(root: Path) -> tuple[str, Path] | None:
    try:
        data = json.loads((root / POINTER).read_text(encoding="utf-8")[:65536])
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    slug, topic, folder = data.get("slug"), data.get("topic"), data.get("folder")
    if not all(isinstance(v, str) for v in (slug, topic, folder)):
        return None
    if not (NAME.fullmatch(slug) and NAME.fullmatch(topic)):
        return None
    if not Path(folder).is_absolute() or CONTROL.search(folder) or not Path(folder).is_dir():
        return None
    return topic, Path(folder)


def resume_line(root: Path) -> str | None:
    if not (root / POINTER).is_file() or pointer_tracked(root):
        return None
    loaded = _load_pointer(root)
    if loaded is None:
        return None
    topic, folder = loaded
    ledger = folder / "progress.md"
    rows = []
    for row in read_ledger(ledger):
        number, status = row.get("#", ""), row.get("status", "").strip().lower()
        if NUMBER.fullmatch(number) and status in STATUSES:
            rows.append((number, row.get("task", ""), status))
    if not rows:
        return (f"{PREFIX} {topic}. No ledger yet; resume /build:loop from the design's "
                f"Status: line in {folder}.")
    started = [row for row in rows if row[2] not in ("todo", "done")]
    pending = started or [row for row in rows if row[2] == "todo"][:1]
    if pending:
        label = "tasks in progress" if len(pending) > 1 else "next task"
        listed = "; ".join(f"{number}: {_title(title)} (status {status})"
                           for number, title, status in pending[:TASKS_MAX])
        more = f" and {len(pending) - TASKS_MAX} more" if len(pending) > TASKS_MAX else ""
        return (f"{PREFIX} {topic}. Resume /build:implement from {ledger}, {label} "
                f"{listed}{more}. Read the ledger before acting.")
    return (f"{PREFIX} {topic}. All tasks are done; continue /build:loop after implement: check "
            f"{folder} for security.json and pr-notes.md to see which of validate, secure, review and pr "
            f"already ran (ledger {ledger}).")


def _emit(text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                             "additionalContext": text}}))


def main() -> int:
    try:
        try:
            data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
            given = data.get("cwd") if isinstance(data, dict) else None
            cwd = Path(given) if isinstance(given, str) and given else Path.cwd()
        except (ValueError, OSError):
            cwd = Path.cwd()
        root = find_root(cwd)
        line = resume_line(root) if root is not None else None
        if line is not None:
            _emit(line)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

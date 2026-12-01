#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Scope of the KB audit: which memory files an audit reads, and the dates git gives them.

Usage: kb_audit.py scope [--config PATH]
       kb_audit.py record [--input FILE] [--config PATH]   (results JSON from FILE, else stdin)
       kb_audit.py worktree [--config PATH]
       kb_audit.py supersede <file> <line> [--config PATH]   (the line's text on stdin)

`scope` prints JSON `{"files": [{"path", "group", "size", "dates"}], "branch_changed": [...], "roots": [...]}`
(`roots`: the KB and the non-excluded repos, absolute, where the audit may search).
`record` validates the audit results, writes the ledger (`kb-audit.json` and `kb-audit.md`) and
prints `LEDGER: <md path>`, a counts line and the top contradicted finding (never claim text); invalid input exits 2 and writes nothing.
`worktree` creates or reuses the kb-fix worktree and prints `WORKTREE: <path>`; `supersede` logs a line
about to be replaced. Symlinks and paths that resolve outside their own root are never listed. Git is called with argv
lists and a timeout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

import candidates
import learn_config
import sanitize
from rot import _common

PROJECTS_ROOT = Path.home() / ".claude" / "projects"
EXCLUDED = frozenset({"DECISIONS.md", "inbox.md"})
STATUSES = ("confirmed", "contradicted", "unsupported")
MAX_CLAIM = 500
_NORM_DROP = re.compile(r"[^a-z0-9 ]")
_HEADER = re.compile(r"^[0-9a-f]{40} \d+ (\d+)")


@dataclass(frozen=True)
class ScopeFile:
    path: Path
    group: Literal["always", "kb", "auto"]
    size: int
    origin: str = ""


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

    def add(path: Path, group: str, origin: str = "") -> None:
        try:
            key = path.resolve()
            size = path.stat().st_size
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            found.append(ScopeFile(path, group, size, origin))  # type: ignore[arg-type]

    always = [p for p in (cfg.persona, *cfg.context) if p is not None]
    for path in always:
        if path.is_file():
            add(path, "always", path.parent.name)
    if cfg.kb is not None and _safe(cfg.kb / "CLAUDE.md", cfg.kb):
        add(cfg.kb / "CLAUDE.md", "always", cfg.kb.name)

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
                add(path, "auto", project.name)
    return found


def search_roots(cfg) -> list[Path]:
    """The KB and the repos whose owner is not excluded: where evidence may live and the audit may search."""
    return [p for p in (cfg.kb, *cfg.repos) if p is not None and _common.personal_repo(p, cfg)]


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


def fingerprint(file: str, claim: str) -> str:
    """`fact|<file>|<12 hex of sha256(normalized claim)>`; the line number is not part of it."""
    norm = _NORM_DROP.sub("", re.sub(r"\s+", " ", str(claim).lower())).strip()
    return f"fact|{sanitize.path(file)}|{hashlib.sha256(norm.encode()).hexdigest()[:12]}"


def fingerprint_key(scope_file: ScopeFile, kb: Path | None) -> str:
    """The file part of a fingerprint: stable when the KB or a project folder moves.

    KB-relative for files under the KB, `auto/<origin>/<name>` for auto-memory, else `always/<origin>/<name>`."""
    if kb is not None:
        try:
            return sanitize.path(scope_file.path.resolve().relative_to(kb.resolve()).as_posix())
        except (ValueError, OSError):
            pass
    prefix = "auto" if scope_file.group == "auto" else "always"
    return sanitize.path(f"{prefix}/{scope_file.origin}/{scope_file.path.name}")


def load_ledger(cfg) -> dict | None:
    """The ledger, or None when it is missing, not JSON, or not version 1."""
    try:
        data = json.loads(learn_config.ledger_paths(cfg)[0].read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    return data


def _under(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def _int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{what} must be a positive integer")
    return value


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _line_text(path: Path, line: int) -> str:
    """The text of line `line` (1-based) of a scope file, trimmed; the audit never takes claim text from the model."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError as exc:
        raise ValueError("scope file cannot be read") from exc
    if line > len(lines) or not lines[line - 1].strip():
        raise ValueError("claim line is out of range or empty")
    return lines[line - 1].strip()[:MAX_CLAIM]


def _evidence(raw: object, cfg, scope_paths: set[Path]) -> tuple[dict | None, Path | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, dict) or not isinstance(raw.get("file"), str):
        raise ValueError("evidence must be null or an object with a file")
    base = Path(raw["file"])
    if not base.is_absolute() and cfg.kb is not None:
        base = cfg.kb / base
    try:
        resolved = base.resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError("evidence file does not resolve") from exc
    roots = search_roots(cfg)
    if resolved not in scope_paths and not any(_under(resolved, r) for r in roots):
        raise ValueError("evidence file is outside the knowledge base and repos")
    if base.is_symlink() or not resolved.is_file():
        raise ValueError("evidence file must be an existing regular file")
    day = raw.get("date")
    if not isinstance(day, str) or not _DATE.fullmatch(day):
        raise ValueError("evidence date must be YYYY-MM-DD")
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("evidence date must be YYYY-MM-DD") from exc
    number = _int(raw.get("line"), "evidence line")
    blamed = blame_dates(resolved)
    if blamed:  # git-tracked: the commit date, never the model's word
        if number not in blamed:
            raise ValueError("evidence line is out of range")
        day = blamed[number]
    shown = str(resolved)
    for root in roots:
        if _under(resolved, root):
            shown = resolved.relative_to(root.resolve()).as_posix()
            break
    return ({"file": sanitize.path(shown), "line": number, "date": day}, resolved)


def _write_atomic(path: Path, text: str) -> None:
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


def _fence(lines: list[str]) -> str:
    longest = max((len(m) for t in lines for m in re.findall(r"`+", t)), default=0)
    mark = "`" * max(3, longest + 1)
    return "\n".join([mark, *lines, mark])


def _render(led: dict) -> str:
    run = led["run"]
    out = ["# kb audit", "", "## Current State", ""]
    out += [f"- **{f['path']}** ({run}): {f['contradicted']} contradicted, "
            f"{f['unsupported']} unsupported." for f in led["files"]]
    out += ["", "## Findings", ""]
    for status in ("contradicted", "unsupported"):
        for f in led["findings"]:
            if f["status"] != status:
                continue
            ev = f.get("evidence")
            tail = f" (evidence: {ev['file']}:{ev['line']}, {ev['date']})" if ev else ""
            out.append(f"- {status}: {f['file']}:{f['line']}: {f['claim']}{tail}")
    out += ["", "## Log", ""]
    out += [f"- {r['date']}: {r['contradicted']} contradicted, {r['unsupported']} unsupported, "
            f"{r['confirmed']} confirmed, {r.get('deferred', 0)} deferred." for r in led["log"]]
    if led["superseded"]:
        flat = [f"{r['date']} {r['file']}:{r['line']}: " + " ".join(str(r["text"]).splitlines())
                for r in led["superseded"]]
        out += ["", _fence(flat)]
    return "\n".join(out) + "\n"


def _save(cfg, led: dict) -> None:
    js, md = learn_config.ledger_paths(cfg)
    _write_atomic(js, json.dumps(led, indent=2) + "\n")
    _write_atomic(md, _render(led))


def record(cfg, results: dict, today: date, projects_root: Path = PROJECTS_ROOT) -> dict:
    """Validate audit results and write the ledger. Raises ValueError, writing nothing, on bad input."""
    if not isinstance(results, dict) or not isinstance(results.get("claims"), list):
        raise ValueError("results must be an object with a claims list")
    in_scope = scope(cfg, projects_root)
    by_path = {f.path.resolve(): f for f in in_scope}
    scope_paths = set(by_path)
    changed = {(cfg.kb / p).resolve() for p in branch_changed(cfg.kb)} if cfg.kb is not None else set()
    muted = candidates.suppressed(learn_config.decisions_path(cfg))
    counts = {f.path.resolve(): {"contradicted": 0, "unsupported": 0, "confirmed": 0}
              for f in in_scope}
    findings: list[dict] = []
    deferred = 0
    for raw in results["claims"]:
        if not isinstance(raw, dict):
            raise ValueError("each claim must be an object")
        if not isinstance(raw.get("file"), str) or not raw["file"]:
            raise ValueError("claim file must be a string")
        try:
            key = Path(raw["file"]).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("claim file does not resolve") from exc
        if key not in by_path:
            raise ValueError("claim file is not in the audit scope")
        status = raw.get("status")
        if status not in STATUSES:
            raise ValueError("status must be confirmed, contradicted or unsupported")
        line = _int(raw.get("line"), "line")
        text = _line_text(by_path[key].path, line)
        evidence, ev_path = _evidence(raw.get("evidence"), cfg, scope_paths)
        if status == "contradicted" and evidence is None:
            raise ValueError("a contradicted claim must name its evidence")
        file = sanitize.path(str(by_path[key].path))
        fp = fingerprint(fingerprint_key(by_path[key], cfg.kb), text)
        if fp in muted:
            continue
        if status == "contradicted" and ev_path is not None and ev_path in changed:
            deferred += 1
            continue
        counts[key][status] += 1
        if status != "confirmed":
            findings.append({"fingerprint": fp, "status": status, "file": file, "line": line,
                             "claim": sanitize.line(text), "evidence": evidence})
    order = {"contradicted": 0, "unsupported": 1}
    findings.sort(key=lambda f: order[f["status"]])
    prior = load_ledger(cfg) or {}
    totals = {s: sum(c[s] for c in counts.values()) for s in STATUSES}
    led = {
        "version": 1,
        "run": today.isoformat(),
        "files": [{"path": sanitize.path(str(by_path[k].path)), "group": by_path[k].group,
                   **counts[k]} for k in counts],
        "findings": findings,
        "log": [*prior.get("log", []), {"date": today.isoformat(), **totals, "deferred": deferred}],
        "superseded": list(prior.get("superseded", [])),
    }
    _save(cfg, led)
    return led


def supersede(cfg, file: str, line: int, text: str, today: date) -> None:
    """Append a replaced line to the ledger so it can be restored; both files are rewritten."""
    led = load_ledger(cfg)
    if led is None:
        raise ValueError("no ledger to record the superseded line in")
    led["superseded"] = [*led.get("superseded", []),
                         {"date": today.isoformat(), "file": file, "line": int(line), "text": text}]
    _save(cfg, led)


def _git_ok(cwd: Path, *args: str) -> bool:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _common_dir(path: Path) -> Path | None:
    out = _git(path, "rev-parse", "--git-common-dir")
    if not out or not out.strip():
        return None
    found = Path(out.strip())
    try:
        return (found if found.is_absolute() else path / found).resolve()
    except OSError:
        return None


def fix_worktree(cfg, today: date) -> Path:
    """The kb-fix worktree `<reports_dir>/kb-fix/<date>` on branch `kb-fix/<date>`, made from the
    KB's default branch. Created or reused; the live KB checkout is never touched."""
    if cfg.kb is None:
        raise ValueError("kb is not configured")
    day = today.isoformat()
    path = learn_config.local_dir(cfg) / "kb-fix" / day
    branch = f"kb-fix/{day}"
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        if (_common_dir(path) is None or _common_dir(path) != _common_dir(cfg.kb)
                or (_git(path, "rev-parse", "--abbrev-ref", "HEAD") or "").strip() != branch):
            raise ValueError("the kb-fix path exists but is not this KB's worktree on " + branch)
        return path
    _git_ok(cfg.kb, "fetch", "--quiet", "origin")
    path.parent.mkdir(parents=True, exist_ok=True)
    if _git_ok(cfg.kb, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
        args = ["worktree", "add", str(path), branch]
    else:
        base = _default_branch(cfg.kb)
        if not _git_ok(cfg.kb, "rev-parse", "--verify", "--quiet", base):
            base = "main"
        args = ["worktree", "add", "-b", branch, str(path), base]
    if not _git_ok(cfg.kb, *args):
        raise ValueError("could not create the kb-fix worktree")
    return path


def _load_cfg(path: Path | None = None):
    return learn_config.load_learn_config(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kb_audit.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scope")
    sc.add_argument("--config")
    rec = sub.add_parser("record")
    rec.add_argument("--config")
    rec.add_argument("--input", help="results JSON file; stdin when omitted")
    wt = sub.add_parser("worktree")
    wt.add_argument("--config")
    sup = sub.add_parser("supersede")
    sup.add_argument("file")
    sup.add_argument("line", type=int)
    sup.add_argument("--config")
    args = ap.parse_args(argv)
    cfg = _load_cfg(Path(args.config) if args.config else None)
    if args.cmd == "worktree":
        try:
            print(f"WORKTREE: {fix_worktree(cfg, date.today())}")
        except ValueError as exc:
            print(f"kb_audit worktree: {exc}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "supersede":
        try:
            supersede(cfg, args.file, args.line, sys.stdin.read().rstrip("\n"), date.today())
        except ValueError as exc:
            print(f"kb_audit supersede: {exc}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "record":
        try:
            raw = Path(args.input).read_text() if args.input else sys.stdin.read()
            led = record(cfg, json.loads(raw), date.today(), PROJECTS_ROOT)
        except (OSError, ValueError) as exc:
            print(f"kb_audit record: {exc}", file=sys.stderr)
            return 2
        print(f"LEDGER: {learn_config.ledger_paths(cfg)[1]}")
        run = led["log"][-1]
        print(" ".join(f"{k}={run.get(k, 0)}" for k in
                       ("contradicted", "unsupported", "confirmed", "deferred")))
        top = next((f for f in led["findings"] if f["status"] == "contradicted"), None)
        if top is not None:
            ev = top["evidence"]
            print(f"TOP: {top['file']}:{top['line']} contradicted by {ev['file']} ({ev['date']})")
        return 0
    files = scope(cfg, PROJECTS_ROOT)
    changed = sorted(branch_changed(cfg.kb)) if cfg.kb is not None else []
    print(json.dumps({
        "files": [{"path": str(f.path), "group": f.group, "size": f.size,
                   "dates": {str(k): v for k, v in blame_dates(f.path).items()}} for f in files],
        "branch_changed": changed,
        "roots": [str(p.resolve()) for p in search_roots(cfg)],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())

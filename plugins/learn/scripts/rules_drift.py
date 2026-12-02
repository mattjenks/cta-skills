#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Rules drift: do the rules and skills in the personal repos still match the code they describe?

Usage: rules_drift.py scope [--all] [--config PATH]
       rules_drift.py record [--input FILE] [--all] [--config PATH]   (results JSON from FILE)

`scope` prints JSON `{"mode", "files", "over_cap", "notes", "roots"}`; `record` validates the
checker's results, writes the ledger (`rules-drift.json` and `.md`) and prints `LEDGER:`, a counts
line and at most one `TOP:` line (never rule text); invalid input exits 2 and writes nothing. Every
failure is one stderr line with fixed text, never a traceback.

The scope: `scope_files` lists the rules files (`CLAUDE.md`, `AGENTS.md`,
`.claude/rules`), the skill files and the KB's `CLAUDE.md` and `PREFERENCES.md`; `select` picks
the files due for a check (never checked, or the repo changed in the last 8 days, at most 40,
stalest first). Symlinks, files that resolve outside their root and files over 256 KB are never
listed. Git is called with argv lists and a timeout. Every path, key and note is sanitized.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import audit_common
import candidates
import learn_config
import sanitize
from rot import _common

WINDOW_DAYS = 8
CAP = 40
MAX_FILE = 256 * 1024
MAX_CLAIMS = 2000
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
    taken = {f.key for f in files}
    unsafe = False
    for path in sorted(found, key=lambda p: p.relative_to(root).as_posix()):
        shown = sanitize.path(path.relative_to(root).as_posix())
        if not audit_common.safe(path, root):
            continue
        if not audit_common.SAFE_REL.fullmatch(path.relative_to(root).as_posix()):
            unsafe = True  # a repo chooses file names; never print one that is not plain
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE:
            notes.append(sanitize.path(f"{shown} is over 256 KB; skipped"))
            continue
        key = sanitize.path(f"{prefix}:{shown}")
        if key in taken:  # sanitize.path can map two paths to one key; a shared key would share a dismissal
            notes.append(sanitize.path(f"{shown}: duplicate key, not checked"))
            continue
        taken.add(key)
        files.append(ScopeFile(path, group, size, root, key))
    if unsafe:
        notes.append("unsafe file name, not checked")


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


def fingerprint(key: str, kind: str, rule: str) -> str:
    """`drift|<key>|<kind>|<12 hex of sha256(normalized rule)>`; the line number is not part of it."""
    return audit_common.fingerprint("drift", key, rule, kind)


def load_ledger(cfg) -> dict | None:
    """The ledger, or None when it is missing, not JSON, or not version 1."""
    try:
        data = json.loads(learn_config.drift_ledger_paths(cfg)[0].read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    return data


def finding(cfg, fp: str) -> dict | None:
    """The ledger finding with this fingerprint, or None."""
    for row in (load_ledger(cfg) or {}).get("findings", []):
        if isinstance(row, dict) and row.get("fingerprint") == fp:
            return row
    return None


def _render(led: dict) -> str:
    run = led["run"]
    out = ["# rules drift", "", "## Current State", ""]
    out += [f"- **{f['key']}** ({run}): {f['false']} false, {f['unclear']} unclear."
            for f in led["files"]]
    out += ["", "## Findings", ""]
    for status in ("false", "unclear"):
        for f in led["findings"]:
            if f["status"] != status:
                continue
            ev = f.get("evidence")
            tail = f" (evidence: {ev['file']}:{ev['line']})" if ev else ""
            out.append(f"- {status}: {f['file']}:{f['line']} ({f['kind']}): {f['rule']}{tail}")
    out += ["", "## Not checked", ""]
    out += [f"- **{key}**: over the cap of {CAP}" for key in led["over_cap"]]
    out += ["", "## Log", ""]
    out += [f"- {r['date']}: {r['checked']} checked, {r['false']} false, {r['unclear']} unclear, "
            f"{r['true']} true, {r['over_cap']} over the cap." for r in led["log"]]
    return "\n".join(out) + "\n"


def _resolve_in_scope(raw: object, by_path: dict[Path, ScopeFile]) -> ScopeFile:
    if not isinstance(raw, str) or not raw:
        raise ValueError("claim file must be a string")
    try:
        found = by_path.get(Path(raw).resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("claim file does not resolve") from exc
    if found is None:
        raise ValueError("claim file is not in the scope")
    return found


def _claim(raw: object, cfg, by_path: dict[Path, ScopeFile]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("each claim must be an object")
    scope_file = _resolve_in_scope(raw.get("file"), by_path)
    status, kind = raw.get("status"), raw.get("kind")
    if status not in STATUSES:
        raise ValueError("status must be true, false or unclear")
    if kind not in KINDS:
        raise ValueError("kind must be path, command, script, map or tool")
    line = audit_common.positive_int(raw.get("line"), "line")
    rule = audit_common.line_text(scope_file.path, line)
    confine = ((scope_file.root,) if scope_file.group != "kb" else tuple(audit_common.search_roots(cfg)))
    try:
        evidence, ev_path = audit_common.validate_evidence(
            raw.get("evidence"), cfg, set(by_path), relative_to=scope_file.root, need_date=False,
            confine=confine, require_tracked=True)
    except ValueError as exc:
        if str(exc) != "evidence path is not plain":
            raise
        # a KB note name with a space is common; the claim stays, unproven, and the name is never printed
        status, evidence, ev_path = "unclear", None, None
    if status == "false" and evidence is None:
        raise ValueError("a false claim must name its evidence")
    if evidence is not None:
        evidence["text"] = sanitize.line(audit_common.evidence_text(ev_path, evidence["line"]))
    return {"file": scope_file, "status": status, "kind": kind, "line": line, "rule": rule,
            "evidence": evidence}


def _well_formed(row: dict) -> bool:
    """The shape a recorded finding has; a hand-edited or damaged carried row fails it."""
    def count(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 1

    ev = row.get("evidence")
    if ev is not None and not (isinstance(ev, dict) and isinstance(ev.get("file"), str)
                               and count(ev.get("line"))):
        return False
    if row.get("status") == "false" and ev is None:
        return False
    return (row.get("status") in ("false", "unclear") and row.get("kind") in KINDS
            and count(row.get("line")) and all(isinstance(row.get(k), str) and row.get(k)
                                               for k in ("fingerprint", "key", "file", "rule")))


def _load_prior(cfg) -> tuple[dict[str, str], list[dict], list[dict]]:
    prior = load_ledger(cfg) or {}
    checked = prior.get("checked")
    checked = ({k: v for k, v in checked.items() if isinstance(k, str) and isinstance(v, str)}
               if isinstance(checked, dict) else {})

    def rows(name: str) -> list[dict]:
        value = prior.get(name)
        return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []

    return checked, rows("findings"), rows("log")


def record(cfg, results: dict, today: date, *, all_files: bool = False) -> dict:
    """Validate the checker's results and write the ledger. Raises ValueError, writing nothing, on bad input."""
    if not isinstance(results, dict) or not isinstance(results.get("claims"), list):
        raise ValueError("results must be an object with a claims list")
    if len(results["claims"]) > MAX_CLAIMS:
        raise ValueError("too many claims")
    raw_checked = results.get("checked", [])
    if not isinstance(raw_checked, list):
        raise ValueError("checked must be a list")
    in_scope, _ = scope_files(cfg)
    by_path = {f.path.resolve(): f for f in in_scope}
    keys_in_scope = {f.key for f in in_scope}
    checked_files = [_resolve_in_scope(raw, by_path) for raw in raw_checked]
    claims = [_claim(raw, cfg, by_path) for raw in results["claims"]]

    learn_config.migrate_names(cfg)
    muted = candidates.suppressed(learn_config.decisions_path(cfg))
    previous_checked, previous_findings, previous_log = _load_prior(cfg)

    def new_row(f: ScopeFile) -> dict:
        return {"key": f.key, "path": sanitize.path(str(f.path)), "group": f.group,
                "false": 0, "unclear": 0, "true": 0}

    rows: dict[str, dict] = {f.key: new_row(f) for f in checked_files}
    new: list[dict] = []
    for c in claims:
        f = c["file"]
        row = rows.setdefault(f.key, new_row(f))
        fp = fingerprint(f.key, c["kind"], c["rule"])
        if fp in muted:
            continue
        row[c["status"]] += 1
        if c["status"] != "true":
            new.append({"fingerprint": fp, "status": c["status"], "kind": c["kind"],
                        "file": sanitize.path(str(f.path)),
                        "rel": sanitize.path(f.path.relative_to(f.root).as_posix()),
                        "key": f.key, "line": c["line"],
                        "repo": sanitize.path(_common.origin_repo(f.root) or ""),
                        "rule": sanitize.line(c["rule"]), "evidence": c["evidence"]})
    carried = [p for p in previous_findings
               if p.get("key") in keys_in_scope and p.get("key") not in rows
               and p.get("fingerprint") not in muted and _well_formed(p)]
    order = {"false": 0, "unclear": 1}
    found = sorted([*carried, *new], key=lambda r: order.get(r.get("status"), 2))

    checked = {k: v for k, v in previous_checked.items() if k in keys_in_scope}
    checked.update({key: today.isoformat() for key in rows})
    over_cap = select(in_scope, previous_checked, today, all_files=all_files)[1]
    totals = {s: sum(r[s] for r in rows.values()) for s in STATUSES}
    led = {
        "version": 1,
        "run": today.isoformat(),
        "mode": "all" if all_files else "week",
        "files": list(rows.values()),
        "findings": found,
        "checked": checked,
        "over_cap": over_cap,
        "log": [*previous_log, {"date": today.isoformat(), "checked": len(rows), **totals,
                                "over_cap": len(over_cap)}],
    }
    js, md = learn_config.drift_ledger_paths(cfg)
    text_js, text_md = json.dumps(led, indent=2) + "\n", _render(led)
    audit_common.write_atomic(js, text_js)
    audit_common.write_atomic(md, text_md)
    return led


def _load_cfg(path: Path | None = None):
    return learn_config.load_learn_config(path)


def _scope_json(cfg, all_files: bool) -> str:
    files, notes = scope_files(cfg)
    prior = load_ledger(cfg) or {}
    checked = prior.get("checked") if isinstance(prior.get("checked"), dict) else {}
    due, over = select(files, checked, date.today(), all_files=all_files)
    return json.dumps({
        "mode": "all" if all_files else "week",
        "files": [{"path": sanitize.path(str(f.path)), "group": f.group,
                   "root": sanitize.path(str(f.root)), "size": f.size} for f in due],
        "over_cap": [sanitize.path(k) for k in over],
        "notes": [sanitize.path(n) for n in notes],
        "roots": [sanitize.path(str(p.resolve())) for p in audit_common.search_roots(cfg)],
    })


def _run(args) -> int:
    cfg = _load_cfg(Path(args.config) if args.config else None)
    if args.cmd == "scope":
        print(_scope_json(cfg, args.all))
        return 0
    led = record(cfg, audit_common.load_input(args.input), date.today(), all_files=args.all)
    print(f"LEDGER: {sanitize.path(str(learn_config.drift_ledger_paths(cfg)[1]))}")
    run = led["log"][-1]
    print(" ".join(f"{k}={run[k]}" for k in ("checked", "false", "unclear", "true", "over_cap")))
    recorded = {r["key"] for r in led["files"]}  # this run's rows only; carried rows are never quoted
    top = next((f for f in led["findings"] if f["key"] in recorded and f["status"] == "false"
                and f.get("evidence")), None)
    if top is not None:
        ev = top["evidence"]
        print(f"TOP: {top['file']}:{top['line']} {top['kind']} no longer matches {ev['file']}:{ev['line']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rules_drift.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scope")
    sc.add_argument("--all", action="store_true")
    sc.add_argument("--config")
    rec = sub.add_parser("record")
    rec.add_argument("--all", action="store_true")
    rec.add_argument("--config")
    rec.add_argument("--input", help="the results JSON file")
    args = ap.parse_args(argv)
    try:
        return _run(args)
    except ValueError as exc:
        print(f"rules_drift {args.cmd}: refused ({exc})", file=sys.stderr)
    except Exception:  # noqa: BLE001 - never a traceback for the unattended parent
        print(f"rules_drift {args.cmd}: failed", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

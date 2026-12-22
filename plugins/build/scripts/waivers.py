#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Commit-gate waivers: `.cta/waivers.toml`. Stdlib only.

A waiver accepts one Semgrep rule, by its exact full name, on the listed paths, for a written
reason. Secrets, dependency findings and skipped or unscanned files are never waived. An invalid
file raises `WaiverError` and so waives nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from findings import Finding, check_ref, git_env, toplevel

WAIVERS = ".cta/waivers.toml"

_KEYS = {"rule", "paths", "reason"}
_UNWAIVABLE_RULES = {"semgrep.skipped-target", "unknown"}
# Semgrep rules that report a secret in the code, by name: a leaked secret always blocks
_SECRET_RULE = re.compile(
    r"(?:^|\.)secrets\.|hard-?code|static-credentials|password-storage-in-source-code")
_NOT_SECRET_RULE = re.compile(r"avoid_hardcoded_config_(?:TESTING|ENV|DEBUG)$")
_FILE_MODES = ("100644", "100755")  # a symlink (120000) or folder is never read


class WaiverError(ValueError):
    """The waiver file cannot be trusted: nothing is waived."""


@dataclass(frozen=True)
class Waiver:
    rule: str
    paths: tuple[str, ...]
    reason: str


def _text(value, what: str, allowed: str = "") -> str:
    """A non-blank string of printable characters (plus those in `allowed`)."""
    if not isinstance(value, str) or not value.strip():
        raise WaiverError(f"{what} must be a non-blank string")
    if not all(c.isprintable() or c in allowed for c in value):
        raise WaiverError(f"{what} holds a non-printable character: {value!r}")
    return value


def _path(value) -> str:
    path = _text(value, "a path")
    segments = path.split("/")
    if ("\\" in path
            or re.match(r"[A-Za-z]:", path)
            or any(s in ("", ".", "..") or ("**" in s and s != "**") for s in segments)
            or "*" in segments[0]):
        raise WaiverError(f"invalid path: {path!r}")
    return path


def _waiver(entry) -> Waiver:
    if not isinstance(entry, dict) or set(entry) != _KEYS:
        raise WaiverError("each [[waiver]] needs exactly the keys rule, paths and reason")
    rule = _text(entry["rule"], "rule")
    if "*" in rule:
        raise WaiverError(f"rule takes no wildcard: {rule!r}")
    paths = entry["paths"]
    if not isinstance(paths, list) or not paths:
        raise WaiverError("paths must be a non-empty array")
    return Waiver(rule, tuple(map(_path, paths)), _text(entry["reason"], "reason", "\t\n"))


def parse(text: str) -> list[Waiver]:
    if text.startswith("\ufeff"):
        raise WaiverError("the file starts with a byte order mark")
    try:
        data = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise WaiverError(f"not valid TOML: {type(exc).__name__}: {str(exc)[:200]}") from exc
    entries = data.pop("waiver", [])
    if data:
        raise WaiverError(f"unknown top-level key: {', '.join(map(repr, data))}")
    if not isinstance(entries, list):
        raise WaiverError("waiver must be written as [[waiver]]")
    return [_waiver(entry) for entry in entries]


def _git(top: Path, *args: str, env: dict) -> bytes:
    """Output of a git call. A failure raises: it is never read as "no waiver file"."""
    try:
        done = subprocess.run(["git", "-C", str(top), *args], capture_output=True, env=env)
    except OSError as exc:
        raise WaiverError(f"git {args[0]} did not run: {exc}") from exc
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", "replace").strip()[-300:]
        raise WaiverError(f"git {args[0]} failed: {err!r}")
    return done.stdout


def _top(repo: Path) -> Path:
    try:
        return toplevel(repo)
    except (RuntimeError, OSError) as exc:
        raise WaiverError(str(exc)) from exc


def _records(listing: bytes) -> list[tuple[list[str], bytes]]:
    """`-z` output of ls-files or ls-tree: (the fields before the tab, the path)."""
    rows = [row.partition(b"\t") for row in listing.split(b"\0") if row]
    return [(meta.decode("ascii").split(), path) for meta, _, path in rows]


def _load(top: Path, entries: list[tuple[str, str, bytes]], env: dict) -> list[Waiver]:
    """Parse the one regular file among `entries` (mode, blob id, path); none means absent."""
    if not entries:
        return []
    mode, oid, path = entries[0]
    if len(entries) != 1 or mode not in _FILE_MODES or path != WAIVERS.encode():
        raise WaiverError(f"{WAIVERS} is not one regular file")
    data = _git(top, "cat-file", "blob", oid, env=env)
    try:
        return parse(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise WaiverError(f"{WAIVERS} is not UTF-8") from exc


def load_index(top: Path, index_file: str | None) -> list[Waiver]:
    """The waivers staged in `index_file`, else in the repository's index."""
    top = _top(top)
    env = git_env(GIT_INDEX_FILE=index_file) if index_file else git_env()
    listing = _git(top, "ls-files", "--stage", "-z", "--full-name", "--", WAIVERS, env=env)
    entries = []
    for (mode, oid, stage), path in _records(listing):
        if stage != "0":
            raise WaiverError(f"{WAIVERS} is unmerged")
        entries.append((mode, oid, path))
    return _load(top, entries, env)


def load_commit(top: Path, ref: str) -> list[Waiver]:
    """The waivers in the commit `ref`."""
    top = _top(top)
    try:
        check_ref(ref)
    except ValueError as exc:
        raise WaiverError(str(exc)) from exc
    env = git_env()
    listing = _git(top, "ls-tree", "-z", "--full-tree", ref, "--", WAIVERS, env=env)
    entries = [(mode, oid, path) for (mode, _, oid), path in _records(listing)]
    return _load(top, entries, env)


def waivable(f: Finding) -> bool:
    """Only a real Semgrep rule match, on a line, that does not report a secret can be waived."""
    secret = _SECRET_RULE.search(f.rule) and not _NOT_SECRET_RULE.search(f.rule)
    return f.tool == "semgrep" and f.rule not in _UNWAIVABLE_RULES and f.line > 0 and not secret


def _path_matches(pattern: str, path: str) -> bool:
    """Segment by segment: `**` is zero or more whole segments, `*` stays inside one."""
    parts = path.split("/")
    reach = {0}  # how many segments of `path` the pattern so far can cover
    for segment in pattern.split("/"):
        if segment == "**":
            reach = set(range(min(reach), len(parts) + 1))
        else:
            rx = ".*".join(map(re.escape, segment.split("*")))
            reach = {i + 1 for i in reach
                     if i < len(parts) and re.fullmatch(rx, parts[i], re.DOTALL)}
        if not reach:
            return False
    return len(parts) in reach


def match(f: Finding, waivers: list[Waiver]) -> Waiver | None:
    if not waivable(f):
        return None
    return next((w for w in waivers
                 if w.rule == f.rule and any(_path_matches(p, f.path) for p in w.paths)), None)


def template(f: Finding) -> str:
    """A ready-made entry for `f`. The blank reason keeps it invalid until someone fills it in."""
    def quote(s: str) -> str:
        return json.dumps(s, ensure_ascii=False)

    return f'[[waiver]]\nrule = {quote(f.rule)}\npaths = [{quote(f.path)}]\nreason = ""\n'


def ignored(top: Path) -> dict | None:
    """The ignore rule that keeps git from adding the waiver file: its source, line and pattern."""
    # the user's own git config on purpose: git_env() would hide a global ignore file
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")}
    try:
        done = subprocess.run(
            ["git", "-C", str(_top(top)), "check-ignore", "-v", "--no-index", "-z", "--stdin"],
            input=WAIVERS.encode() + b"\0", capture_output=True, env=env)
    except OSError as exc:
        raise WaiverError(f"git check-ignore did not run: {exc}") from exc
    if done.returncode == 1:  # no rule matches
        return None
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", "replace").strip()[-300:]
        raise WaiverError(f"git check-ignore failed: {err!r}")
    source, line, pattern = (part.decode("utf-8", "replace")
                             for part in done.stdout.split(b"\0")[:3])
    if pattern.startswith("!"):
        return None
    return {"source": source, "line": int(line), "pattern": pattern}


def changed(top: Path, base: str) -> list[Waiver]:
    """Waivers at HEAD that were added or edited since the merge base with `base`."""
    top = _top(top)
    try:
        check_ref(base)
    except ValueError as exc:
        raise WaiverError(str(exc)) from exc
    fork = _git(top, "merge-base", base, "HEAD", env=git_env()).decode("ascii").strip()
    head = load_commit(top, "HEAD")
    try:
        before = load_commit(top, fork)
    except WaiverError:
        before = []  # an invalid base file waived nothing, so every entry is new
    return [w for w in head if w not in before]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Commit-gate waivers.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ignored", help="the ignore rule that hides the waiver file, or null")
    diff = commands.add_parser("changed", help="waivers added or edited since the merge base")
    diff.add_argument("--base", required=True)
    for command in commands.choices.values():
        command.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "ignored":
            result = ignored(args.repo)
        else:
            result = [asdict(w) for w in changed(args.repo, args.base)]
    except WaiverError as exc:
        print(f"cta waivers: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

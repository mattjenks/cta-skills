#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
# Adapted from coleam00/skills .claude/skills/ablate-ai-layer/scripts/build_blind.py (MIT)
"""Grader inputs for an ablation run: the rule checklist and the blind diffs.

Usage: ablate_grade.py rules --run-dir D [--config PATH]
       ablate_grade.py blind --run-dir D [--config PATH]

`rules` writes `rules.json` and `blind/rules.md`. `blind` copies each ok run's diff to
`blind/r<hex>.diff` in shuffled order and writes the id-to-arm map to `blind-map.json`, outside
the folder the grader reads. Diffs are agent output: cut at `MAX_DIFF_BYTES`, never executed.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import secrets
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import learn_config
import sanitize

MAX_RULES = 200
MAX_RULE_CHARS = 300
MAX_DIFF_BYTES = 500000
MIN_RULE_CHARS = 8

_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Rule:
    id: int
    file: str
    line: int
    text: str


def run_folder(path: str, cfg) -> Path:
    """The run folder, only when it is a real directory inside the ablate folder."""
    raw = Path(path)
    if raw.is_symlink():
        raise ValueError(f"{path}: a symlink is not a run folder")
    resolved = raw.resolve()
    base = learn_config.ablate_dir(cfg).resolve()
    if resolved == base or not resolved.is_relative_to(base):
        raise ValueError(f"{path}: not inside {base}")
    if not resolved.is_dir():
        raise ValueError(f"{path}: not a directory")
    return resolved


def extract_rules(text: str, file: str) -> list[tuple[int, str]]:
    """(line number, claim text) per claim line of a rule file."""
    out: list[tuple[int, str]] = []
    lines = text.splitlines()
    i = 0
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() != "---":
            i += 1
        i += 1
    in_fence = False
    in_comment = False
    for idx in range(i, len(lines)):
        raw = lines[idx]
        stripped = raw.strip()
        if in_comment:
            if "-->" in stripped:
                in_comment = False
            continue
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue
        if stripped.startswith("<!--"):
            if "-->" not in stripped:
                in_comment = True
            continue
        if stripped.startswith("#") or _TABLE_SEP.match(raw):
            continue
        claim = _MARKER.sub("", stripped, count=1).strip()
        if len(claim) < MIN_RULE_CHARS:
            continue
        out.append((idx + 1, claim[:MAX_RULE_CHARS]))
    return out


def _blind_dir(run_dir: Path) -> Path:
    blind = run_dir / "blind"
    if blind.is_symlink():
        raise ValueError("the blind folder is a symlink")
    blind.mkdir(mode=0o700, exist_ok=True)
    return blind


def build_rules(run_dir: Path) -> tuple[list[Rule], bool]:
    """The numbered rules and whether any were dropped at MAX_RULES."""
    rows = json.loads((run_dir / "layer.json").read_text())
    root = run_dir.resolve()
    rules: list[Rule] = []
    truncated = False
    for row in rows:
        snap = (run_dir / row["snapshot"]).resolve()
        if not snap.is_relative_to(root) or not snap.is_file():
            raise ValueError(f"snapshot outside the run folder: {row['snapshot']}")
        name = sanitize.path(row["path"])
        for line_no, claim in extract_rules(snap.read_text(encoding="utf-8", errors="replace"), name):
            if len(rules) >= MAX_RULES:
                truncated = True
                break
            rules.append(Rule(len(rules) + 1, name, line_no, claim))
    (run_dir / "rules.json").write_text(json.dumps([asdict(r) for r in rules], indent=2) + "\n")
    blind = _blind_dir(run_dir)
    (blind / "rules.md").write_text("".join(
        f"{r.id}. [{r.file}:{r.line}] {sanitize.line(r.text)}\n" for r in rules))
    return rules, truncated


def _write_blind(dst: Path, data: bytes) -> None:
    with dst.open("wb") as fh:
        fh.write(data)


def make_blind(run_dir: Path, rng: random.Random | None = None) -> dict[str, dict]:
    runs = json.loads((run_dir / "runs.json").read_text())["runs"]
    ok = [r for r in runs if r.get("ok")]
    if not ok:
        raise ValueError("no ok run to grade")
    root = run_dir.resolve()
    ids: dict[str, dict] = {}
    for r in ok:
        while True:
            rid = "r" + secrets.token_hex(3)
            if rid not in ids:
                break
        ids[rid] = r
    order = list(ids)
    (rng or random.SystemRandom()).shuffle(order)
    blind = _blind_dir(run_dir)
    for old in blind.glob("r*.diff"):
        old.unlink()
    mapping: dict[str, dict] = {}
    for rid in order:
        r = ids[rid]
        src = (run_dir / r["diff_file"]).resolve()
        if not src.is_relative_to(root) or not src.is_file():
            raise ValueError("a diff file is missing or outside the run folder")
        with src.open("rb") as fh:
            data = fh.read(MAX_DIFF_BYTES + 1)
        if len(data) > MAX_DIFF_BYTES:
            data = data[:MAX_DIFF_BYTES] + f"\n[diff cut at {MAX_DIFF_BYTES} bytes]\n".encode()
        _write_blind(blind / f"{rid}.diff", data)
        mapping[rid] = {"arm": r["arm"], "index": r["index"]}
    (run_dir / "blind-map.json").write_text(json.dumps(mapping, indent=2) + "\n")
    return mapping


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ablate_grade.py", description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("rules", "blind"))
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--config")
    args = ap.parse_args(argv)
    cfg = learn_config.load_learn_config(Path(args.config) if args.config else None)
    try:
        run_dir = run_folder(args.run_dir, cfg)
        if args.command == "rules":
            rules, truncated = build_rules(run_dir)
            print(f"RULES: {len(rules)}")
            if truncated:
                print(f"TRUNCATED: {MAX_RULES}")
            print(f"RULES-FILE: {run_dir}/blind/rules.md")
        else:
            mapping = make_blind(run_dir)
            print(f"BLIND: {run_dir}/blind")
            for rid in mapping:
                print(f"DIFF: {rid}")
    except (ValueError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"ablate_grade: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

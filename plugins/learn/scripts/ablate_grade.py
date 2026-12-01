#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
# Adapted from coleam00/skills .claude/skills/ablate-ai-layer/scripts/build_blind.py (MIT)
"""Grader inputs for an ablation run: the rule checklist and the blind diffs.

Usage: ablate_grade.py rules --run-dir D [--config PATH]
       ablate_grade.py blind --run-dir D [--config PATH]
       ablate_grade.py join --run-dir D --verdicts DIR [--config PATH]

`rules` writes `rules.json` and `blind/rules.md`. `blind` copies each ok run's diff to
`blind/r<hex>.diff` in shuffled order and writes the id-to-arm map to `blind-map.json`, outside
the folder the grader reads. Diffs are agent output: cut at `MAX_DIFF_BYTES`, never executed.

`join` reads the grader's verdict files strictly (any unknown run, rule, key or word refuses
everything), classifies each rule by arm and writes `report.md`.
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
MAX_VERDICT_BYTES = 200000
VERDICTS = ("followed", "violated", "n/a", "unfalsifiable")
BASES = ("new", "existing", "both", "none")
ARMS = ("control", "stripped")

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


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _grader_text(text: str) -> str:
    """Rule text for the grader: control characters out (one line per rule), nothing else changed.
    Brackets and parentheses stay, since a rule such as `Bash(git:*)` is its own subject."""
    return _CONTROL.sub(" ", text)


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
        f"{r.id}. [{r.file}:{r.line}] {_grader_text(r.text)}\n" for r in rules))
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


@dataclass(frozen=True)
class Verdict:
    run: str
    rule: int
    verdict: str
    basis: str


def _read_verdict_file(path: Path, blind_ids: set[str], rule_ids: set[int]) -> list[Verdict]:
    name = sanitize.path(path.name)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{name}: not a regular file")
    with path.open("rb") as fh:
        raw = fh.read(MAX_VERDICT_BYTES + 1)
    if len(raw) > MAX_VERDICT_BYTES:
        raise ValueError(f"{name}: larger than {MAX_VERDICT_BYTES} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(f"{name}: not valid JSON") from exc
    if not isinstance(data, dict) or set(data) != {"run", "verdicts"}:
        raise ValueError(f"{name}: expected exactly the keys run and verdicts")
    run = data["run"]
    if run != path.stem:
        raise ValueError(f"{name}: run does not match the file name")
    if run not in blind_ids:
        raise ValueError(f"{name}: unknown run")
    rows = data["verdicts"]
    if not isinstance(rows, list):
        raise ValueError(f"{name}: verdicts must be a list")
    out: list[Verdict] = []
    seen: set[int] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"rule", "verdict", "basis"}:
            raise ValueError(f"{name}: each verdict needs exactly rule, verdict and basis")
        rule, verdict, basis = row["rule"], row["verdict"], row["basis"]
        if isinstance(rule, bool) or not isinstance(rule, int) or rule not in rule_ids:
            raise ValueError(f"{name}: unknown rule")
        if rule in seen:
            raise ValueError(f"{name}: rule {rule} repeated")
        if not isinstance(verdict, str) or verdict not in VERDICTS:
            raise ValueError(f"{name}: rule {rule} has an unknown verdict word")
        if not isinstance(basis, str) or basis not in BASES:
            raise ValueError(f"{name}: rule {rule} has an unknown basis")
        seen.add(rule)
        out.append(Verdict(run, rule, verdict, basis))
    if seen != rule_ids:
        raise ValueError(f"{name}: every rule must appear exactly once")
    return out


def parse_verdicts(folder: Path, blind_ids: set[str], rule_ids: set[int]) -> list[Verdict]:
    """Every verdict file in `folder`, or ValueError and nothing."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"{sanitize.path(folder.name)}: not a verdicts folder")
    out: list[Verdict] = []
    for path in sorted(folder.glob("*.json")):
        out.extend(_read_verdict_file(path, blind_ids, rule_ids))
    return out


def classify(control: list[str], stripped: list[str]) -> str:
    """The row label for one rule from the verdict words of each arm."""
    if (control or stripped) and all(v == "unfalsifiable" for v in control + stripped):
        return "unfalsifiable"
    c = [v for v in control if v in ("followed", "violated")]
    s = [v for v in stripped if v in ("followed", "violated")]
    if not c or not s:
        return "untested"
    if len(set(c)) > 1 or len(set(s)) > 1:
        return "noise"
    if c[0] == "followed":
        return "load-bearing" if s[0] == "violated" else "followed anyway"
    return "ignored" if s[0] == "violated" else "noise"


SECTIONS = (
    ("load-bearing", "keep and shorten"),
    ("followed anyway", "delete"),
    ("ignored", "make it a hook or test, or delete"),
    ("noise", "more runs"),
    ("untested", "keep, no evidence"),
    ("unfalsifiable", "rewrite or delete"),
)
FRAMING = (
    "One task is a data point, not a verdict.",
    "Untested is not no difference: the task never exercised those rules.",
    "Neighbouring code substitutes for rules; each row names whether it rests on new files or edits.",
    "Cheaper models lean on rules more than the model used here.",
)
CONSTANTS = ("User-level settings and user CLAUDE.md were loaded in both arms and are not ablated; "
             "the stripped arm used the default persona and no context files")


def _basis(bases: set[str]) -> str:
    seen = bases - {"none"}
    if not seen:
        return "none"
    return next(iter(seen)) if len(seen) == 1 else "both"


def row_counts(text: str) -> list[tuple[str, int]]:
    """Rows per section label in a report."""
    counts = {label: 0 for label, _ in SECTIONS}
    current = None
    for ln in text.splitlines():
        if ln.startswith("## "):
            current = ln[3:]
        elif current in counts and ln.startswith("- R"):
            counts[current] += 1
    return list(counts.items())


def join(run_dir: Path, verdicts: list[Verdict]) -> str:
    """Build and write `report.md`; an arm with no graded run is refused."""
    rules = json.loads((run_dir / "rules.json").read_text())
    mapping = json.loads((run_dir / "blind-map.json").read_text())
    runs = json.loads((run_dir / "runs.json").read_text())["runs"]
    graded: dict[str, set[str]] = {arm: set() for arm in ARMS}
    words: dict[tuple[int, str], list[str]] = {}
    bases: dict[int, set[str]] = {}
    for v in verdicts:
        arm = mapping[v.run]["arm"]
        graded[arm].add(v.run)
        words.setdefault((v.rule, arm), []).append(v.verdict)
        bases.setdefault(v.rule, set()).add(v.basis)
    empty = [arm for arm in ARMS if not graded[arm]]
    if empty:
        raise ValueError(f"no graded run in the {' and '.join(empty)} arm; "
                         "an empty arm is not a finding")
    rows: dict[str, list[str]] = {label: [] for label, _ in SECTIONS}
    for rule in rules:
        c = words.get((rule["id"], "control"), [])
        s = words.get((rule["id"], "stripped"), [])
        label = classify(c, s)
        rows[label].append(
            f"- R{int(rule['id'])} [{sanitize.path(rule['file'])}:{int(rule['line'])}] "
            f"{sanitize.line(rule['text'])} (control {c.count('followed')}/{c.count('violated')}, "
            f"stripped {s.count('followed')}/{s.count('violated')}; "
            f"basis {_basis(bases.get(rule['id'], set()))})")
    lines = ["# ablate report", "", *FRAMING, "", "## Constants", "", CONSTANTS, "", "## Runs", ""]
    for arm in ARMS:
        mine = [r for r in runs if r.get("arm") == arm]
        failed = sum(1 for r in mine if not r.get("ok"))
        cost = sum(r["cost_usd"] for r in mine if isinstance(r.get("cost_usd"), (int, float)))
        lines.append(f"- {arm}: {len(graded[arm])} graded, {failed} failed, cost ${cost:.2f}")
    if len(graded["control"]) != len(graded["stripped"]):
        lines.append("- Note: the arms have unequal graded run counts; read the counts beside each row.")
    for label, action in SECTIONS:
        lines += ["", f"## {label}", ""]
        lines += rows[label] or ["- none"]
        lines += ["", f"Action: {action}."]
    text = "\n".join(lines) + "\n"
    out = run_dir / "report.md"
    if out.is_symlink():
        raise ValueError("report.md is a symlink")
    out.write_text(text)
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ablate_grade.py", description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("rules", "blind", "join"))
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--verdicts")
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
        elif args.command == "join":
            if not args.verdicts:
                raise ValueError("join needs --verdicts")
            rules = json.loads((run_dir / "rules.json").read_text())
            blind_ids = set(json.loads((run_dir / "blind-map.json").read_text()))
            vdir = Path(args.verdicts)
            if vdir.is_symlink() or not vdir.resolve().is_relative_to(run_dir):
                raise ValueError("the verdicts folder must be a real folder inside the run folder")
            found = parse_verdicts(vdir.resolve(), blind_ids, {r["id"] for r in rules})
            text = join(run_dir, found)
            print(f"REPORT: {run_dir}/report.md")
            print(" ".join(f"{label.replace(' ', '-')}={n}" for label, n in row_counts(text)))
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

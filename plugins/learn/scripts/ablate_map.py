#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
# Adapted from coleam00/skills .claude/skills/ablate-ai-layer/scripts/map_layer.py (MIT)
"""Map a repository's AI layer, read-only, plus the CTA persona and context files.

Finds every instruction or context artifact a coding agent would load, classifies each by when it
loads (always-loaded, on-demand, enforcement) and totals what the always-loaded set costs.

Usage: ablate_map.py [--repo PATH] [--config PATH] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

import learn_config

ALWAYS, ONDEMAND, ENFORCE = "always-loaded", "on-demand", "enforcement"

# (glob, agent, default classification, note)
PATTERNS: list[tuple[str, str, str, str]] = [
    # --- Claude Code
    ("CLAUDE.md",                        "Claude Code", ALWAYS,   "root project instructions"),
    ("CLAUDE.local.md",                  "Claude Code", ALWAYS,   "personal, gitignored"),
    (".claude/CLAUDE.md",                "Claude Code", ALWAYS,   "alt project instructions"),
    (".claude/rules/**/*.md",            "Claude Code", ALWAYS,   "path-scoped if it has paths: frontmatter"),
    (".claude/skills/*/SKILL.md",        "Claude Code", ONDEMAND, "loads when invoked or matched"),
    (".claude/agents/*.md",              "Claude Code", ONDEMAND, "loads only inside a subagent"),
    (".claude/commands/**/*.md",         "Claude Code", ONDEMAND, "loads when the command runs"),
    (".claude/settings.json",            "Claude Code", ENFORCE,  "hooks and permissions"),
    (".claude/settings.local.json",      "Claude Code", ENFORCE,  "hooks and permissions"),
    # --- open standard / Codex / Amp / Gemini CLI / Zed
    ("AGENTS.md",                        "AGENTS.md",   ALWAYS,   "open standard, read by most agents"),
    (".agents/skills/*/SKILL.md",        "Codex",       ONDEMAND, "filesystem-discovered skills"),
    (".agents/rules/**/*.md",            "AGENTS.md",   ALWAYS,   "proposed rules dir"),
    # --- Cursor
    (".cursorrules",                     "Cursor",      ALWAYS,   "legacy single-file rules"),
    (".cursor/rules/**/*.mdc",           "Cursor",      ALWAYS,   "alwaysApply decides; parsed below"),
    # --- Windsurf
    (".windsurfrules",                   "Windsurf",    ALWAYS,   "root rules file"),
    (".windsurf/rules/**/*.md",          "Windsurf",    ALWAYS,   "rules dir"),
    # --- Cline
    (".clinerules",                      "Cline",       ALWAYS,   "root rules file"),
    (".clinerules/**/*.md",              "Cline",       ALWAYS,   "rules dir"),
    # --- GitHub Copilot
    (".github/copilot-instructions.md",  "Copilot",     ALWAYS,   "repo-wide instructions"),
    (".github/instructions/**/*.md",     "Copilot",     ONDEMAND, "applyTo-scoped"),
    # --- Aider
    ("CONVENTIONS.md",                   "Aider",       ALWAYS,   "conventions file"),
    (".aider.conf.yml",                  "Aider",       ENFORCE,  "config"),
]

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build",
             "__pycache__", ".next", "target", ".ablation"}


@dataclass(frozen=True)
class Artifact:
    path: str
    agent: str
    kind: str
    note: str
    bytes: int
    lines: int
    source: Path | None = None


def frontmatter(path: Path) -> dict:
    """Parse leading YAML frontmatter shallowly. No yaml dependency."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.strip().startswith("#"):
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip()
    return out


def classify(path: Path, default: str) -> tuple[str, str]:
    """Refine classification using the file's own frontmatter."""
    name = path.name
    # Key PRESENCE, not truthiness: a YAML list renders as an empty value here
    # ("paths:\n  - src/**") and would otherwise read as absent.
    if name.endswith(".mdc"):                       # Cursor
        fm = frontmatter(path)
        if str(fm.get("alwaysApply", "")).lower() == "true":
            return ALWAYS, "alwaysApply: true"
        if "globs" in fm:
            return ONDEMAND, "glob-scoped"
        return ONDEMAND, "manual / description-matched"
    if "/.claude/rules/" in path.as_posix():
        fm = frontmatter(path)
        if "paths" in fm:
            return ONDEMAND, "path-scoped rule"
        return ALWAYS, "unscoped rule, loads every session"
    return default, ""


def _read_stats(path: Path) -> tuple[int, int]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return path.stat().st_size, len(text.splitlines())


def iter_matches(root: Path) -> Iterator[Artifact]:
    """Layer files under root; symlinks and anything resolving outside root are skipped."""
    real_root = root.resolve()
    seen: set[Path] = set()
    for pattern, agent, default, note in PATTERNS:
        for p in root.glob(pattern):
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                if not p.resolve().is_relative_to(real_root):
                    continue
                rp = p.relative_to(root)
                if any(part in SKIP_DIRS for part in rp.parts) or rp in seen:
                    continue
                seen.add(rp)
                kind, why = classify(p, default)
                size, lines = _read_stats(p)
            except OSError:
                continue
            yield Artifact(rp.as_posix(), agent, kind, why or note, size, lines)


def cta_context(cfg) -> list[Artifact]:
    """The CTA persona (when set and a file) then the context files that exist."""
    paths = ([cfg.persona] if cfg.persona else []) + list(cfg.context)
    out: list[Artifact] = []
    for p in paths:
        try:
            if not p.is_file():
                continue
            size, lines = _read_stats(p)
        except OSError:
            continue
        out.append(Artifact(f"cta-context/{p.name}", "CTA", ALWAYS,
                            "CTA persona or context file", size, lines, p.resolve()))
    return out


def layer(root: Path, cfg) -> list[Artifact]:
    return sorted([*iter_matches(root), *cta_context(cfg)], key=lambda a: (a.kind, a.path))


def totals(items: list[Artifact]) -> dict[str, int]:
    always = [i for i in items if i.kind == ALWAYS]
    size = sum(i.bytes for i in always)
    return {"files": len(always), "lines": sum(i.lines for i in always),
            "bytes": size, "tokens": size // 4}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ablate_map.py", description=__doc__.splitlines()[0])
    ap.add_argument("--repo")
    ap.add_argument("--config")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cfg = learn_config.load_learn_config(Path(args.config) if args.config else None)
    root = Path(args.repo).resolve() if args.repo else Path.cwd()
    items = layer(root, cfg)
    total = totals(items)
    if args.json:
        rows = [{k: v for k, v in asdict(i).items() if k != "source"} for i in items]
        print(json.dumps({"artifacts": rows, "totals": total}, indent=2))
        return 0
    if not items:
        print("No AI layer artifacts found. Nothing to ablate.")
        return 0
    for i in items:
        print(f"{i.kind:<14} {i.lines:>5} ln  {i.path}  ({i.note})")
    print(f"Always-loaded total: {total['files']} files, {total['lines']} lines, "
          f"about {total['tokens']:,} tokens per session.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

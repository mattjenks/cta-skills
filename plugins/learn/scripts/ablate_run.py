#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
# Adapted from coleam00/skills .claude/skills/ablate-ai-layer/scripts/run_ablation.py (MIT)
"""Ablation run planning: task check, the headless fence, the cost estimate and the dry-run text.

Everything here is pure or read-only. The only process it starts is `claude --help` in `preflight`.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
from datetime import datetime
from pathlib import Path

import gather
from ablate_map import ALWAYS, Artifact, totals

MAX_TASK_BYTES = 20000
MIN_TASK_WORDS = 15
MODEL_RE = r"^[A-Za-z0-9][A-Za-z0-9._\[\]-]*$"
FENCE_TOOLS = "Read,Edit,Write,Glob,Grep"
PLAN_MAX_AGE = 1800
MAX_DEP_FILES = 2000
HELP_TIMEOUT = 15

REQUIRED_FLAGS = ("--print", "--output-format", "--verbose", "--include-hook-events",
                  "--permission-mode", "--permission-prompts", "--tools", "--restricted",
                  "--plugin-dir", "--strict-mcp-config", "--disable-slash-commands",
                  "--max-budget-usd", "--no-session-persistence")

SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".rb",
                   ".java", ".kt", ".cs", ".php", ".swift", ".toml", ".json"}
SKIP = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__",
        ".next", "target", ".ablation"}

COST_QUERY = "sum by (session_id) (max_over_time(claude_code_cost_usage_USD_total[14d]))"


class Refused(ValueError):
    pass


def check_task(path: Path) -> str:
    """The probe task text, or a refusal before anything is created."""
    if path.is_symlink() or not path.is_file():
        raise Refused(f"task file must be a regular file, not a symlink: {path}")
    if path.stat().st_size > MAX_TASK_BYTES:
        raise Refused(f"task file is over {MAX_TASK_BYTES} bytes")
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text.split()) < MIN_TASK_WORDS:
        raise Refused(f"task needs at least {MIN_TASK_WORDS} words; a one-line task is derivable "
                      "from the layer, so both arms would match")
    return text


def core_plugin_root(home: Path | None = None) -> Path:
    path = (home or Path.home()) / ".claude" / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = None
    plugins = data.get("plugins") if isinstance(data, dict) else None
    for key, entries in (plugins.items() if isinstance(plugins, dict) else ()):
        if key.split("@", 1)[0] != "core":
            continue
        for entry in entries if isinstance(entries, list) else ():
            install = entry.get("installPath") if isinstance(entry, dict) else None
            if isinstance(install, str) and Path(install).is_dir():
                return Path(install)
    raise Refused("core plugin not installed; the control arm would lose its context hook")


def fence_args(*, model: str | None, max_budget_usd: float, plugin_root: Path) -> list[str]:
    if model is not None and not re.fullmatch(MODEL_RE, model):
        raise Refused(f"model name not allowed: {model!r}")
    args = ["--output-format", "stream-json", "--verbose", "--include-hook-events",
            "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--tools", FENCE_TOOLS, "--restricted", "--plugin-dir", str(plugin_root),
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--max-budget-usd", str(max_budget_usd)]
    if model is not None:
        args.append(f"--model={model}")
    return args


def missing_flags(help_text: str) -> list[str]:
    return [f for f in REQUIRED_FLAGS if f not in help_text]


def preflight(claude: str) -> list[str]:
    done = subprocess.run([claude, "--help"], capture_output=True, text=True, timeout=HELP_TIMEOUT)
    return missing_flags(done.stdout)


def child_env(arm: str, stripped_config: Path | None) -> dict[str, str]:
    env = dict(os.environ)
    env["CLAUDE_CODE_ENABLE_TELEMETRY"] = "0"
    if arm == "stripped" and stripped_config is not None:
        env["CTA_CONFIG"] = str(stripped_config)
    return env


def write_stripped_config(run_dir: Path) -> Path:
    path = run_dir / "stripped-config.toml"
    path.write_text("# ablate: stripped arm, no context\n")
    return path


def session_costs(cfg, at: datetime) -> list[float]:
    try:
        rows = gather.prom_query(cfg.prometheus_url, COST_QUERY, at)
    except gather.GatherError:
        return []
    costs: list[float] = []
    for row in rows:
        try:
            costs.append(float(row["value"][1]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return costs


def estimate_cost(costs: list[float], total_runs: int) -> tuple[float, float] | None:
    if len(costs) < 5:
        return None
    ordered = sorted(costs)
    p90 = ordered[int(0.9 * (len(ordered) - 1))]
    return (round(statistics.median(ordered) * total_runs, 2), round(p90 * total_runs, 2))


def plan_text(*, items: list[Artifact], runs: int, model: str | None, budget: float, estimate,
              dirty: bool, deps: list[str], timeout: int, nonce: str) -> str:
    total = 2 * runs
    always = totals([i for i in items if i.kind == ALWAYS])
    lines = [f"RUNS: {runs} control + {runs} stripped = {total} headless runs",
             f"MODEL: {model or 'session default'}"]
    if estimate is None:
        lines.append("ESTIMATE: unknown (fewer than 5 recent sessions)")
    else:
        lines.append(f"ESTIMATE: ${estimate[0]} to ${estimate[1]} (median to p90 of recent sessions)")
    lines += [
        f"CEILING: ${round(budget * total, 2)} (per-run cap ${budget} times {total})",
        f"ALWAYS-LOADED: {always['files']} files, {always['lines']} lines, "
        f"about {always['tokens']} tokens",
        f"FENCE: tools {FENCE_TOOLS}, files confined to the worktree; no shell, no web, no MCP; "
        f"{timeout}s and ${budget} per run",
        "TREE: the working tree is never touched"]
    if dirty:
        lines.append("WARNING: the working tree has uncommitted edits; runs test HEAD, not the edits")
    for dep in deps:
        lines.append(f"WARNING: build dependency: {dep}")
    lines.append(f"NONCE: {nonce} (rerun with --approved {nonce} within {PLAN_MAX_AGE // 60} "
                 "minutes; any changed parameter needs a new dry run)")
    lines.append("APPROVAL NEEDED: nothing has run")
    return "\n".join(lines)


def build_dependencies(root: Path, targets: list[Artifact]) -> list[str]:
    """Does the repo's own source read its AI layer? Bounded, and symlinks are never followed."""
    names = {Path(t.path).name for t in targets} | {t.path for t in targets}
    hits: list[str] = []
    seen = 0
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(files):
            seen += 1
            if seen > MAX_DEP_FILES:
                return hits
            p = Path(base) / name
            if p.suffix not in SOURCE_SUFFIXES or p.is_symlink():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for n in sorted(names):
                if n in text:
                    hits.append(f"{p.relative_to(root).as_posix()} references {n}")
                    break
    return hits

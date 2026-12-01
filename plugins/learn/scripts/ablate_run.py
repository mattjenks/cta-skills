#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
# Adapted from coleam00/skills .claude/skills/ablate-ai-layer/scripts/run_ablation.py (MIT)
"""Ablation runs: task check, the headless fence, the cost estimate, the dry-run plan and the runs.

Usage: ablate_run.py [--repo PATH] --task-file FILE [--runs N] [--model M] [--budget-usd X]
       [--timeout S] [--jobs N] [--allow-dirty] [--config PATH] (--dry-run | --approved NONCE)

Planning (`check_task`, `fence_args`, `plan_text`) is pure or read-only. A real run needs the nonce a
dry run printed. Every git command that runs after the agent started is pinned (see `pinned_git`),
because the agent can write its own worktree's `.git`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import ablate_map
import gather
import learn_config
import sanitize
from ablate_map import ALWAYS, Artifact, totals

MAX_TASK_BYTES = 20000
MIN_TASK_WORDS = 15
MODEL_RE = r"^[A-Za-z0-9][A-Za-z0-9._\[\]-]*$"
FENCE_TOOLS = "Read,Edit,Write,Glob,Grep"
PLAN_MAX_AGE = 1800
DEFAULT_RUNS = 2
MAX_RUNS = 5
DEFAULT_TIMEOUT = 1200
DEFAULT_BUDGET_USD = 2.0
MAX_BUDGET_USD = 10
DEFAULT_JOBS = 2
MAX_JOBS = 4
GIT_TIMEOUT = 60
RESULT_CHARS = 4000
RULE_FILES = ("CLAUDE.md", "AGENTS.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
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


def child_env(arm: str, stripped_config: Path | None, admin: Path, wt: Path) -> dict[str, str]:
    """The child's environment. Git inside the child (core's SessionStart hook runs `git status`) is
    pinned to the recorded admin dir with no fsmonitor and no hooks, so a `.git` the agent rewrites
    cannot make that git run a command outside the fence."""
    env = {k: v for k, v in os.environ.items()
           if not re.fullmatch(r"GIT_CONFIG_(COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)", k)}
    env["GIT_DIR"] = str(admin)
    env["GIT_WORK_TREE"] = str(wt)
    env["GIT_CONFIG_COUNT"] = "2"
    env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"] = "core.fsmonitor", "false"
    env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"] = "core.hooksPath", "/dev/null"
    env["CLAUDE_CODE_ENABLE_TELEMETRY"] = "0"
    if arm == "stripped" and stripped_config is not None:
        env["CTA_CONFIG"] = str(stripped_config)
    return env


def write_stripped_config(run_dir: Path) -> Path:
    path = run_dir / "stripped-config.toml"
    with open(path, "x") as fh:
        fh.write("# ablate: stripped arm, no context\n")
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
              dirty: bool, deps: list[str], timeout: int, nonce: str,
              untested: list[str] | None = None) -> str:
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
    for path in untested or ():
        lines.append(f"WARNING: {sanitize.path(path)} is not in HEAD and is not tested")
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


# ---------------------------------------------------------------- the runs

NO_HOOKS = "core.hooksPath=/dev/null"
NO_FSMONITOR = "core.fsmonitor=false"
_WT_LOCK = threading.Lock()


class GitError(RuntimeError):
    """A failed git call. The message carries only the code: stderr can name files the agent chose."""

    def __init__(self, returncode: int, stderr: str):
        super().__init__(f"git failed ({returncode})")
        self.returncode = returncode
        self.stderr = stderr


_LOG_LOCK = threading.Lock()
GIT_LOG_CHARS = 2000


def _log_git_error(run_dir: Path, label: str, stderr: str) -> None:
    """Keep git's stderr for the owner, bounded, in a private file that never reaches the parent."""
    path = run_dir / "git-errors.log"
    with _LOG_LOCK:
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
        with open(path, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"[{label}] {stderr.strip()[:GIT_LOG_CHARS]}\n")


def git(args: list[str], cwd: Path, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace",
                          timeout=GIT_TIMEOUT)
    if check and done.returncode != 0:
        raise GitError(done.returncode, done.stderr)
    return done.stdout


def pinned_git(args: list[str], git_dir: Path, wt: Path, attr_source: str | None = None) -> str:
    """Git against a worktree the agent wrote to: the recorded git dir, no fsmonitor, no hooks.

    `attr_source` reads `.gitattributes` from that commit, not from the files the agent wrote."""
    attr = [f"--attr-source={attr_source}"] if attr_source else []
    return git([f"--git-dir={git_dir}", f"--work-tree={wt}", *attr, "-c", NO_FSMONITOR,
                "-c", NO_HOOKS, *args], wt)


def read_git_pointer(wt: Path) -> tuple[bytes, Path]:
    """The bytes of `wt/.git` (a plain file) and the admin dir its `gitdir:` line names."""
    path = wt / ".git"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("worktree .git is not a regular file")
    raw = path.read_bytes()
    first = raw.decode("utf-8", errors="replace").splitlines()[:1]
    if not first or not first[0].startswith("gitdir:"):
        raise RuntimeError("worktree .git has no gitdir line")
    target = Path(first[0][len("gitdir:"):].strip())
    return raw, (target if target.is_absolute() else wt / target).resolve()


def _pointer_intact(wt: Path, pointer: bytes) -> bool:
    path = wt / ".git"
    try:
        return path.is_file() and not path.is_symlink() and path.read_bytes() == pointer
    except OSError:
        return False


def has_context_hook(stdout: str) -> bool:
    """Did a SessionStart hook finish with exit 0 in the stream-json output?"""
    for line in stdout.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if (isinstance(obj, dict) and obj.get("type") == "system"
                and obj.get("subtype") == "hook_response" and obj.get("hook_event") == "SessionStart"
                and type(obj.get("exit_code")) is int and obj["exit_code"] == 0):
            return True
    return False


def _result_line(stdout: str) -> dict | None:
    found = None
    for line in stdout.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            found = obj
    return found


# ---------------------------------------------------------------- approval

def _plan_path(cfg) -> Path:
    return learn_config.ablate_dir(cfg) / "plan.json"


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def _plan_fields(*, head, task_text, runs, model, budget, timeout, jobs) -> dict:
    return {"head": head, "task_sha256": hashlib.sha256(task_text.encode("utf-8")).hexdigest(),
            "runs": runs, "model": model, "budget": budget, "timeout": timeout, "jobs": jobs}


def write_plan(cfg, *, head: str, task_text: str, runs: int, model: str | None, budget: float,
               timeout: int, jobs: int, now: datetime) -> str:
    nonce = secrets.token_hex(8)
    plan = {"nonce": nonce, "created": now.isoformat(),
            **_plan_fields(head=head, task_text=task_text, runs=runs, model=model, budget=budget,
                           timeout=timeout, jobs=jobs)}
    _private_dir(learn_config.ablate_dir(cfg))
    path = _plan_path(cfg)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(json.dumps(plan, indent=2) + "\n")
    return nonce


def check_approval(cfg, nonce: str, *, head: str, task_text: str, runs: int, model: str | None,
                   budget: float, timeout: int, jobs: int, now: datetime) -> None:
    again = "run --dry-run again and approve the plan it prints"
    try:
        plan = json.loads(_plan_path(cfg).read_text())
    except (OSError, ValueError):
        plan = None
    if not isinstance(plan, dict):
        raise Refused(f"no approved plan on disk; {again}")
    if not isinstance(nonce, str) or not secrets.compare_digest(
            str(plan.get("nonce", "")).encode(), nonce.encode()):
        raise Refused(f"the nonce does not match the plan; {again}")
    want = _plan_fields(head=head, task_text=task_text, runs=runs, model=model, budget=budget,
                        timeout=timeout, jobs=jobs)
    for key, value in want.items():
        if plan.get(key) != value:
            raise Refused(f"{key} changed since the plan was approved; {again}")
    try:
        age = (now - datetime.fromisoformat(str(plan.get("created")))).total_seconds()
    except (TypeError, ValueError):
        raise Refused(f"the plan has no valid creation time; {again}")
    if age < 0 or age > PLAN_MAX_AGE:
        raise Refused(f"the plan is older than {PLAN_MAX_AGE // 60} minutes; {again}")


# ---------------------------------------------------------------- one run

def strip_layer(wt: Path, targets: list[Artifact]) -> list[str]:
    """Remove each repo-relative layer file from the worktree; CTA context files have no copy there."""
    base = wt.resolve()
    removed: list[str] = []
    for t in targets:
        if t.source is not None:
            continue
        path = wt / t.path
        try:
            if not path.resolve().is_relative_to(base) or not (path.is_file() or path.is_symlink()):
                continue
            path.unlink()
        except OSError:
            continue
        removed.append(t.path)
        parent = path.parent
        while parent != wt and parent.resolve().is_relative_to(base):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return removed


def _names(out: str) -> list[str]:
    return [n for n in out.split("\0") if n]


def _run_in_worktree(root, sha, arm, index, run_dir, task_file, targets, argv, timeout,
                     stripped_config, wt, out) -> None:
    label = f"{arm}-{index}"
    with _WT_LOCK:
        wt.parent.mkdir(parents=True, exist_ok=True)
        git(["-c", NO_HOOKS, "worktree", "add", "--detach", "--quiet", str(wt), sha], root)
    if arm == "stripped":
        strip_layer(wt, targets)
    pointer, admin = read_git_pointer(wt)

    attr: list[str] = []

    def pin(args: list[str]) -> str:
        return pinned_git(args, admin, wt, attr[0] if attr else None)

    pin(["add", "-A"])
    pin(["-c", "user.name=ablate", "-c", "user.email=ablate@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "base"])
    base = pin(["rev-parse", "HEAD"]).strip()
    attr.append(base)
    try:
        with open(task_file, "rb") as stdin:
            done = subprocess.run(argv, stdin=stdin, cwd=wt, env=child_env(arm, stripped_config, admin, wt),
                                  capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        out["note"] = f"timed out after {timeout}s"
        return
    out["exit_code"] = done.returncode
    if not _pointer_intact(wt, pointer):
        out["note"] = "git pointer changed"
        return
    result = _result_line(done.stdout)
    out["context_hook_ok"] = has_context_hook(done.stdout)
    excludes = [f":(exclude,literal){t.path}" for t in targets if t.source is None]
    pin(["add", "-A"])
    flags = ["--cached", "--no-ext-diff", "--no-textconv", base, "--"]
    diff = pin(["diff", *flags, ".", *excludes])
    names = _names(pin(["diff", "-z", "--name-only", *flags, ".", *excludes]))
    every = set(_names(pin(["diff", "-z", "--name-only", *flags, "."])))
    out["files_changed"] = len(names)
    out["layer_edits"] = any(t.path in every for t in targets if t.source is None)
    (run_dir / f"{label}.diff").write_text(diff)
    notes: list[str] = []
    if done.returncode != 0:
        notes.append(f"agent exited {done.returncode}")
    if result is None:
        notes.append("no result line")
    else:
        shown = dict(result)
        if isinstance(shown.get("result"), str):
            shown["result"] = shown["result"][:RESULT_CHARS]
        (run_dir / f"{label}.result.json").write_text(json.dumps(shown, indent=2) + "\n")
        cost = result.get("total_cost_usd")
        out["cost_usd"] = float(cost) if isinstance(cost, (int, float)) else None
        turns = result.get("num_turns")
        out["num_turns"] = turns if isinstance(turns, int) else None
        if result.get("is_error"):
            notes.append("agent reported an error")
    if arm == "control" and not out["context_hook_ok"]:
        notes.append("context hook did not run")
    if not diff.strip():
        notes.append("no changes")
    out["note"] = "; ".join(notes)
    out["ok"] = not notes


def run_one(root: Path, sha: str, arm: str, index: int, run_dir: Path, task_file: Path,
            targets: list[Artifact], argv: list[str], timeout: int,
            stripped_config: Path | None) -> dict:
    label = f"{arm}-{index}"
    wt = run_dir / "wt" / label
    out: dict = {"arm": arm, "index": index, "ok": False, "exit_code": None, "duration_s": 0.0,
                 "cost_usd": None, "num_turns": None, "files_changed": 0, "note": "",
                 "diff_file": f"{label}.diff", "context_hook_ok": False, "layer_edits": False}
    start = time.monotonic()
    try:
        _run_in_worktree(root, sha, arm, index, run_dir, task_file, targets, argv, timeout,
                         stripped_config, wt, out)
    except GitError as exc:
        out["note"] = str(exc)
        _log_git_error(run_dir, label, exc.stderr)
        out["ok"] = False
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        out["note"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        out["ok"] = False
    finally:
        # Cleanup runs from the live repo, never inside the worktree. A tampered `.git` makes
        # `worktree remove` refuse, so the folder goes next and `prune` drops the admin entry.
        with _WT_LOCK:
            try:
                git(["worktree", "remove", "--force", str(wt)], root, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
            shutil.rmtree(wt, ignore_errors=True)
            try:
                git(["worktree", "prune"], root, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
    out["duration_s"] = round(time.monotonic() - start, 2)
    for name in (f"{label}.diff", f"{label}.result.json"):
        path = run_dir / name
        if not path.exists():
            path.write_text("" if name.endswith(".diff") else json.dumps({"note": out["note"]}) + "\n")
    return out


# ---------------------------------------------------------------- the whole run

def _check_params(runs: int, budget: float, timeout: int, jobs: int) -> None:
    if not isinstance(runs, int) or not 1 <= runs <= MAX_RUNS:
        raise Refused(f"runs must be 1 to {MAX_RUNS}")
    if not isinstance(jobs, int) or not 1 <= jobs <= MAX_JOBS:
        raise Refused(f"jobs must be 1 to {MAX_JOBS}")
    if not isinstance(budget, (int, float)) or not 0 < budget <= MAX_BUDGET_USD:
        raise Refused(f"the per-run budget must be above 0 and at most ${MAX_BUDGET_USD}")
    if not isinstance(timeout, int) or timeout < 1:
        raise Refused("timeout must be a positive number of seconds")


MIN_GIT = (2, 40)  # `--attr-source`


def _git_version_text() -> str:
    return subprocess.run(["git", "--version"], capture_output=True, text=True,
                          timeout=GIT_TIMEOUT).stdout


def _check_git_version() -> None:
    found = re.search(r"(\d+)\.(\d+)", _git_version_text())
    if not found or (int(found[1]), int(found[2])) < MIN_GIT:
        raise Refused("git 2.40 or newer is needed (the post-run git pins attributes with "
                      "--attr-source)")


def _prepare(cfg, repo: Path, task_file: Path, runs, budget, timeout, jobs):
    """The checks a dry run and a real run share. Returns (root, head, task_text, items, targets)."""
    _check_git_version()
    _check_params(runs, budget, timeout, jobs)
    try:
        root = Path(git(["rev-parse", "--show-toplevel"], repo).strip()).resolve()
        head = git(["rev-parse", "HEAD"], root).strip()
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise Refused(f"not a git repository with a commit: {repo}")
    task_text = check_task(task_file)
    tracked = set(_names(git(["ls-tree", "-r", "-z", "--name-only", head], root)))
    found = ablate_map.layer(root, cfg)
    # The arms run at HEAD, so only what HEAD holds can be stripped, snapshotted and graded.
    untested = [i.path for i in found
                if i.kind == ALWAYS and i.source is None and i.path not in tracked]
    items = [i for i in found if i.path not in untested]
    targets = [i for i in items if i.kind == ALWAYS]
    if not targets:
        raise Refused("no always-loaded instruction files; there is nothing to strip")
    out = learn_config.ablate_dir(cfg).resolve()
    if out == root or out.is_relative_to(root) or root.is_relative_to(out):
        raise Refused("the results folder and the repo under test must not contain each other")
    user_level = Path.home().resolve() / ".claude" / "CLAUDE.md"  # the accepted constant
    for folder in (out, *out.parents):
        for name in RULE_FILES:
            if (folder / name) != user_level and (folder / name).exists():
                raise Refused(f"{folder / name} would be loaded by the agent in both arms; "
                              "choose a reports_dir with no rule file above it")
    return root, head, task_text, items, targets, untested


def _dirty(root: Path) -> bool:
    return bool(git(["status", "--porcelain"], root).strip())


def run_ablation(cfg, repo: Path, task_file: Path, *, runs: int = DEFAULT_RUNS,
                 model: str | None = None, max_budget_usd: float = DEFAULT_BUDGET_USD,
                 timeout: int = DEFAULT_TIMEOUT, jobs: int = DEFAULT_JOBS, allow_dirty: bool = False,
                 approved: str | None = None, plugin_root: Path | None = None,
                 agent: list[str] | None = None, now: datetime | None = None) -> Path:
    if not approved:
        raise Refused("a real run needs --approved <nonce> from a --dry-run")
    root, head, task_text, _items, targets, _untested = _prepare(cfg, repo, task_file, runs, max_budget_usd,
                                                      timeout, jobs)
    if not allow_dirty and _dirty(root):
        raise Refused("the working tree has uncommitted edits; commit them or pass --allow-dirty "
                      "(runs test HEAD, not the edits)")
    plugin_root = plugin_root or core_plugin_root()
    claude = None
    if agent is None:
        claude = shutil.which("claude")
        if not claude:
            raise Refused("claude is not on PATH")
        missing = preflight(claude)
        if missing:
            raise Refused("this claude lacks flags the fence needs: " + ", ".join(missing))
    fence = fence_args(model=model, max_budget_usd=max_budget_usd, plugin_root=plugin_root)
    argv = [claude, "-p", *fence] if agent is None else [*agent, *fence]
    now = now or datetime.now(timezone.utc)
    check_approval(cfg, approved, head=head, task_text=task_text, runs=runs, model=model,
                   budget=max_budget_usd, timeout=timeout, jobs=jobs, now=now)

    base_dir = learn_config.ablate_dir(cfg)
    _private_dir(base_dir)
    run_dir = base_dir / now.strftime("%Y%m%d-%H%M%S")
    try:
        run_dir.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError:
        raise Refused(f"{run_dir} already exists; wait a second and run again")
    run_dir.chmod(0o700)
    try:
        # The approval is spent here, before any worktree exists: a second run with the same nonce
        # finds no plan.
        os.replace(_plan_path(cfg), run_dir / "plan.json")
    except OSError:
        run_dir.rmdir()
        raise Refused("no approved plan on disk; run --dry-run again and approve the plan it prints")
    task_copy = run_dir / "task.md"
    task_copy.write_text(task_text)
    (run_dir / "layer").mkdir(mode=0o700)
    layer_rows = []
    for n, t in enumerate(targets, 1):
        try:
            text = (t.source.read_text(encoding="utf-8", errors="replace") if t.source is not None
                    else git(["show", f"{head}:{t.path}"], root))
        except GitError as exc:
            _log_git_error(run_dir, f"snapshot L{n}", exc.stderr)
            raise Refused(f"git failed ({exc.returncode}); see {run_dir}/git-errors.log")
        (run_dir / "layer" / f"L{n}.md").write_text(text)
        layer_rows.append({"id": f"L{n}", "path": t.path, "snapshot": f"layer/L{n}.md"})
    (run_dir / "layer.json").write_text(json.dumps(layer_rows, indent=2) + "\n")
    stripped_config = write_stripped_config(run_dir)

    plan = [(arm, i) for arm in ("control", "stripped") for i in range(1, runs + 1)]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(
            lambda p: run_one(root, head, p[0], p[1], run_dir, task_copy, targets, argv, timeout,
                              stripped_config), plan))
    (run_dir / "runs.json").write_text(json.dumps({
        "version": 1, "repo": root.name, "base_sha": head, "stamp": run_dir.name, "model": model,
        "runs_per_arm": runs, "max_budget_usd": max_budget_usd, "timeout": timeout,
        "stripped_files": [t.path for t in targets if t.source is None],
        "context_stripped": any(t.source is not None for t in targets),
        "runs": results}, indent=2) + "\n")
    return run_dir


# ---------------------------------------------------------------- command line

def _dry_run(cfg, args, now: datetime) -> int:
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    root, head, task_text, items, targets, untested = _prepare(cfg, repo, Path(args.task_file), args.runs,
                                                     args.budget_usd, args.timeout, args.jobs)
    fence_args(model=args.model, max_budget_usd=args.budget_usd, plugin_root=Path("/"))
    estimate = estimate_cost(session_costs(cfg, now), 2 * args.runs)
    nonce = write_plan(cfg, head=head, task_text=task_text, runs=args.runs, model=args.model,
                       budget=args.budget_usd, timeout=args.timeout, jobs=args.jobs, now=now)
    print(plan_text(items=items, runs=args.runs, model=args.model, budget=args.budget_usd,
                    estimate=estimate, untested=untested, dirty=_dirty(root), deps=build_dependencies(root, targets),
                    timeout=args.timeout, nonce=nonce))
    return 0


def _report(run_dir: Path) -> int:
    data = json.loads((run_dir / "runs.json").read_text())
    print(f"RESULTS: {run_dir}")
    costs = []
    for r in data["runs"]:
        mark = "ok" if r["ok"] else "!!"
        extra = f"  {r['note']}" if r["note"] else ""
        print(f"{mark} {r['arm']}-{r['index']}  {r['files_changed']} files  {r['duration_s']}s{extra}")
        if r["cost_usd"] is not None:
            costs.append(r["cost_usd"])
    if costs:
        print(f"COST: ${sum(costs):.2f}")
    empty = [arm for arm in ("control", "stripped")
             if not any(r["ok"] for r in data["runs"] if r["arm"] == arm)]
    if empty:
        print(f"ablate_run: no ok run in the {' and '.join(empty)} arm; an empty arm is a broken "
              "experiment, not a finding", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None, *, agent: list[str] | None = None,
         plugin_root: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ablate_run.py", description=__doc__.splitlines()[0])
    ap.add_argument("--repo")
    ap.add_argument("--task-file", required=True)
    ap.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    ap.add_argument("--model")
    ap.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    ap.add_argument("--jobs", type=int, default=DEFAULT_JOBS)
    ap.add_argument("--allow-dirty", action="store_true")
    ap.add_argument("--config")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approved")
    args = ap.parse_args(argv)
    if not args.dry_run and not args.approved:
        print("ablate_run: --approved <nonce> is required; run --dry-run first and approve the plan",
              file=sys.stderr)
        return 2
    cfg = learn_config.load_learn_config(Path(args.config) if args.config else None)
    try:
        if args.dry_run:
            return _dry_run(cfg, args, datetime.now(timezone.utc))
        run_dir = run_ablation(
            cfg, Path(args.repo).resolve() if args.repo else Path.cwd(), Path(args.task_file),
            runs=args.runs, model=args.model, max_budget_usd=args.budget_usd, timeout=args.timeout,
            jobs=args.jobs, allow_dirty=args.allow_dirty, approved=args.approved,
            plugin_root=plugin_root, agent=agent)
    except Refused as exc:
        print(f"ablate_run: {exc}", file=sys.stderr)
        return 2
    except GitError as exc:
        print(f"ablate_run: Refused: {exc}", file=sys.stderr)
        return 2
    return _report(run_dir)


if __name__ == "__main__":
    sys.exit(main())

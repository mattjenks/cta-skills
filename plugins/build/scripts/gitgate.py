"""The commit gate as real git hooks. Stdlib only.

The hooks in `plugins/build/hooks/git/` (`pre-commit`, `pre-merge-commit`, `pre-applypatch`) call
`hook_main`. git runs them on the exact index it is about to commit, so every way of making a
commit that runs hooks is covered: `commit -a`, `commit <paths>`, `git add` inside a `$(...)`
of the message, aliases, wrappers, scripts, merges that create a merge commit, and `git am`.
Commands that skip hooks (`--no-verify`, a `core.hooksPath` override, `GIT_CONFIG*`) are the job
of the PreToolUse guard `hooks/gate_guard.py`. History recommitters that run no pre-commit hook
(`cherry-pick`, `revert`, `rebase`, `commit-tree` + `update-ref`) only recommit content that
already passed a gate, and the branch-level `full_scan` (secure step, `pr` check) is the backstop.

Threat model: the assistant's mistakes and casual bypasses, not a determined attacker.

Launchers: `launcher_dir()` (`~/.config/cta/hooks/git`, or CTA_GATE_DIR) holds copies of the three
`sh` launchers and `plugin-root`, which names the plugin version and folder to run. `refresh`
repairs that folder and moves `plugin-root` forward, so a plugin update reaches every gated
repository. A launcher whose saved folder has no gate blocks the commit.
The gate guard (`hooks/gate_guard.py`) and the SessionStart hook (`hooks/gate_session.py`) call
`refresh`; the latter also calls `migrate` for the session's repository.

Install: `install_gate(repo)` writes the launcher folder, then points the repo-local
`core.hooksPath` at it. It writes the gate record
`<git common dir>/cta/gate.json`: the launcher folder, the previous LOCAL value (`previous`,
restored exactly on uninstall, empty string included) and the previous EFFECTIVE value (`chain`,
read with the user's normal git config, so a global `core.hooksPath` is chained too). The record
lives in the git common dir, out of reach of `rm -rf .cta` and `git clean -fdx`, and is shared by
every linked worktree, which also shares `core.hooksPath`. While an install changes that value the
record also holds `moved_from`, the value being replaced, so an install that was killed part way is
finished later; an install whose config write fails puts the earlier record back. The record is also the gate marker:
while it exists the repository is gated. `kbwork.write_pointer` installs the gate for a `loop`
run and `kbwork.clear_pointer` removes it, unless the repo opted in permanently with a tracked
`.cta/security.toml`.

A hook run (`check`):
- The repository is the one git runs the hook in; the index is git's GIT_INDEX_FILE (made
  absolute), else the repository's index.
- Not gated (no gate record, no `.cta/active-build`, no tracked `.cta/security.toml`): pass.
- Nothing staged against HEAD, or only `*.md` files: pass.
- semgrep or gitleaks missing (osv-scanner too when a staged path is a manifest): block with
  an install instruction.
- `scan.fast_scan` over that index, bounded by GATE_DEADLINE. Only findings on lines the commit
  adds or edits (`changed_lines`) are judged; file-level findings (line 0) and paths the diff does
  not map (binary, pure rename, quoted name) are judged whole. Findings on unchanged lines are
  counted in a note and left to the branch-level `full_scan`. Any judged finding of severity low or
  above blocks; up to MAX_LISTED one-line findings (rule, path, line, scanner message; never the
  matched text) plus info items go to stderr.
- Waivers (`waivers.py`) are read from that same index, never the working tree, and only when a
  judged finding remains. A matching Semgrep finding does not block; every waived finding prints
  its own line with the reason, uncapped. An invalid file waives nothing and the reason is
  printed. A block prints an entry, with a blank reason, for each listed finding that can be
  waived, and names the ignore rule that hides the waiver file, if any.
- Any exception (deadline exceeded included): block with `<label> error: <type>`.
Every message starts with `label()`: `cta commit gate (build <version>)`.
Blocking is exit 1, the git-hook convention. After a pass, the hook chains to the previous
effective `core.hooksPath` (relative to the work tree), else `<git common dir>/hooks`, when `<name>`
exists there and is executable, passing arguments and stdin, and returns its exit code. Chaining
also happens when the repo is not gated.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import platform_env
import waivers
from findings import git_env

HOOK_NAMES = ("pre-commit", "pre-merge-commit", "pre-applypatch")
STATE = Path("cta") / "gate.json"  # under the git common dir
POINTER = Path(".cta") / "active-build"
OPT_IN = ".cta/security.toml"
GATE_DEADLINE = 100  # seconds for the scanners together
MAX_LISTED = 10
BLOCKING = ("critical", "high", "medium", "low")
RANK = {s: i for i, s in enumerate(("critical", "high", "medium", "low", "info"))}
ROOT_FILE = "plugin-root"  # in the launcher folder: the version, then the plugin folder to run
_VERSION = re.compile(r"[0-9A-Za-z.+-]{1,64}")


class GateError(Exception):
    """git could not answer a question the gate needs."""


def plugin_root() -> Path:
    """This plugin's folder, resolved."""
    return Path(__file__).resolve().parent.parent


def hooks_dir() -> Path:
    """This plugin's git-hook directory (`plugins/build/hooks/git`), the source of the launchers."""
    return (plugin_root() / "hooks" / "git").resolve()


def launcher_dir() -> Path:
    """The fixed launcher folder every gated repository points at; CTA_GATE_DIR replaces it."""
    override = os.environ.get("CTA_GATE_DIR")
    return Path(override or Path.home() / ".config" / "cta" / "hooks" / "git").resolve()


def plugin_version(root: Path | None = None) -> str:
    """`version` from the plugin manifest, else "unknown" (it is printed, so its characters are limited)."""
    manifest = Path(root or plugin_root()) / ".claude-plugin" / "plugin.json"
    try:
        version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"
    return version if isinstance(version, str) and _VERSION.fullmatch(version) else "unknown"


def label() -> str:
    """How every gate message starts."""
    return f"cta commit gate (build {plugin_version()})"


def version_key(version: str) -> tuple[int, ...]:
    """The leading dotted numbers, so 1.10.0 is newer than 1.9.0; () when there are none."""
    match = re.match(r"[0-9]+(?:\.[0-9]+)*", version)
    return tuple(int(part) for part in match[0].split(".")) if match else ()


def saved_root() -> tuple[str, Path] | None:
    """(version, plugin folder) from `plugin-root`; None when it is missing or malformed."""
    try:
        lines = (launcher_dir() / ROOT_FILE).read_text(encoding="utf-8").split("\n")
    except (OSError, ValueError):
        return None
    if len(lines) < 2 or not _VERSION.fullmatch(lines[0]) or not Path(lines[1]).is_absolute():
        return None
    return lines[0], Path(lines[1])


def _write(path: Path, data: bytes, mode: int) -> None:
    """Replace `path` atomically: a reader sees the old file or the new one, never a part."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _gate_file(root: Path) -> Path:
    return root / "hooks" / "git" / "_gate.py"


def refresh(create: bool = False) -> bool:
    """Repair the launcher folder and move `plugin-root` forward to this plugin; True when it wrote.

    The saved path moves only when this version is newer, the saved folder has no gate, or the
    file is missing or malformed. A launcher with other bytes is rewritten only when this version
    is the saved one, so an older session repairs a broken launcher and changes nothing else.
    Without `create`, a missing launcher folder is left missing."""
    folder = launcher_dir()
    if not folder.is_dir():
        if not create:
            return False
        folder.mkdir(parents=True, exist_ok=True)
    saved = saved_root()
    running = plugin_version(), plugin_root()
    move = (saved is None or not _gate_file(saved[1]).is_file()
            or version_key(running[0]) > version_key(saved[0]))
    version, root = running if move else saved
    wrote = False
    for name in HOOK_NAMES:
        path = folder / name
        current = _read(path)
        data = (hooks_dir() / name).read_bytes() if not current or version == running[0] else current
        if data != current or not os.access(path, os.X_OK):
            _write(path, data, 0o755)
            wrote = True
    pointer = f"{version}\n{root.as_posix()}\n".encode("utf-8")
    if _read(folder / ROOT_FILE) != pointer:  # last: the launchers it serves are in place
        _write(folder / ROOT_FILE, pointer, 0o644)
        wrote = True
    return wrote


def _manifest_name(root: Path) -> str | None:
    try:
        return json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_gate_dir(path: str | Path | None) -> bool:
    """The launcher folder, or a hook folder of this gate (any build version). A relative path
    is never one, so a repository's own hook folder is not mistaken for it."""
    if not path:
        return False
    folder = Path(os.path.expanduser(str(path)))
    if not folder.is_absolute():
        return False
    if _same(str(folder), launcher_dir()) or _same(str(folder), hooks_dir()) or (folder / ROOT_FILE).is_file():
        return True
    return (folder.parts[-2:] == ("hooks", "git") and (folder / "_gate.py").is_file()
            and _manifest_name(folder.parent.parent) == "build")


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    # `core.fsmonitor=`: the repository's config can name a program there, which git would start
    return subprocess.run(["git", "-c", "core.fsmonitor=", "-C", str(repo), *args], capture_output=True,
                          text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                          env=git_env() if env is None else env)


def _toplevel(repo: Path) -> Path:
    proc = _git(Path(repo), "rev-parse", "--show-toplevel")
    if proc.returncode != 0:
        raise GateError(f"not a git work tree: {repo}")
    return Path(proc.stdout.rstrip("\n"))


def _hooks_path(top: Path) -> str | None:
    """The repo-local value; None when unset (an empty value stays "")."""
    proc = _git(top, "config", "--local", "--get", "core.hooksPath")
    if proc.returncode != 0:
        return None
    return proc.stdout.rstrip("\n")


def _effective_hooks_path(top: Path) -> str | None:
    """core.hooksPath as git itself would see it, global and system config included: this one
    read deliberately does not use git_env()."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")}
    proc = _git(top, "config", "--get", "core.hooksPath", env=env)
    return (proc.stdout.rstrip("\n") or None) if proc.returncode == 0 else None


def common_dir(top: Path) -> Path:
    proc = _git(Path(top), "rev-parse", "--git-common-dir")
    if proc.returncode != 0:
        raise GateError("git rev-parse --git-common-dir failed")
    common = Path(proc.stdout.rstrip("\n"))
    return common if common.is_absolute() else Path(top) / common


def _set_hooks_path(top: Path, value: str | None) -> None:
    if value is None:
        proc = _git(top, "config", "--local", "--unset-all", "core.hooksPath")
        ok = proc.returncode in (0, 5)  # 5: the key was not set
    else:
        ok = _git(top, "config", "--local", "core.hooksPath", value).returncode == 0
    if not ok:
        raise GateError("git config core.hooksPath failed")


def state_path(top: Path) -> Path:
    return common_dir(top) / STATE


def read_state(top: Path) -> dict | None:
    try:
        data = json.loads(state_path(top).read_text(encoding="utf-8"))
    except (OSError, ValueError, GateError):
        return None
    return data if isinstance(data, dict) else None


def _same(a: str | None, b: str | Path | None) -> bool:
    if not a or not b:
        return False
    return (os.path.normcase(os.path.realpath(os.path.expanduser(a)))
            == os.path.normcase(os.path.realpath(str(b))))


# ------------------------------------------------------------------ install

def launcher_write_error(exc: OSError) -> GateError:
    return GateError(f"{label()}: could not write the launchers in {launcher_dir()}: {type(exc).__name__}")


def _recorded(state: dict, current: str | None) -> bool:
    """`current` is the value the gate record put there, or the one an unfinished install was
    replacing (`moved_from`)."""
    if "moved_from" in state and current == state["moved_from"]:
        return True
    return current is not None and current == state.get("hooks_path")


def _write_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, (json.dumps(record, indent=2) + "\n").encode("utf-8"), 0o644)


def install_gate(repo: Path) -> None:
    """Point core.hooksPath at the launcher folder, remembering the previous value.
    Idempotent; a gate left pointing at a plugin folder is moved to the launchers.
    Raises GateError when the gate would not run."""
    top = _toplevel(repo)
    try:
        refresh(create=True)  # first: a failure here leaves the repository alone
    except OSError as exc:
        raise launcher_write_error(exc) from exc
    target = str(launcher_dir())
    current = _hooks_path(top)
    state = read_state(top) or {}
    if current is not None and (_recorded(state, current) or is_gate_dir(current)):
        previous, chain = state.get("previous"), state.get("chain")
    else:
        previous = current
        chain = _effective_hooks_path(top)
        if is_gate_dir(chain):
            chain = None
    try:
        permanent = opted_in(top)
    except GateError:  # the install goes on: a gate left on a missing folder checks nothing
        permanent = True
    record = {"hooks_path": target, "previous": previous, "chain": chain,
              "build": (top / POINTER).exists(), "opted_in": permanent}
    path = state_path(top)
    try:
        if current == target:
            _write_record(path, record)
        else:
            earlier = path.read_bytes() if path.is_file() else None
            # `moved_from` stays only when the process dies here, so a later call can finish the move
            _write_record(path, {**record, "moved_from": current})
            try:
                _set_hooks_path(top, target)
            except Exception:
                if earlier is None:
                    path.unlink(missing_ok=True)
                else:
                    _write(path, earlier, 0o644)
                raise
            _write_record(path, record)
    except OSError as exc:
        raise GateError(f"{label()}: could not write the record {path}: {type(exc).__name__}") from exc
    if not gate_installed(top):
        raise GateError(f"{label()}: not working after install; check {launcher_dir()}")


def migrate(repo: Path) -> bool:
    """Move a repository that an earlier build left pointing at its own folder to the launchers;
    True when it moved. It acts only when a gate record exists, the local hooks path is still the
    recorded one (or the one an unfinished install was replacing) and the gate is not working, so a
    clone or a path someone else set is left alone."""
    try:
        top = _toplevel(repo)
    except GateError:
        return False
    if not _recorded(read_state(top) or {}, _hooks_path(top)) or gate_installed(top):
        return False
    install_gate(top)
    return True


def uninstall_gate(repo: Path) -> None:
    """Restore the previous local core.hooksPath exactly (or unset it) and drop the gate record.
    A hooksPath someone else has set since install is left alone. The launcher folder is shared
    by every gated repository and stays."""
    top = _toplevel(repo)
    state = read_state(top) or {}
    current = _hooks_path(top)
    if current is not None and (_recorded(state, current) or is_gate_dir(current)):
        previous = state.get("previous")
        _set_hooks_path(top, previous if isinstance(previous, str) else None)
    state_path(top).unlink(missing_ok=True)


def gate_installed(repo: Path) -> bool:
    """core.hooksPath is the launcher folder, every launcher there is non-empty and executable,
    and the saved plugin folder holds the gate."""
    try:
        top = _toplevel(repo)
    except GateError:
        return False
    folder = launcher_dir()
    if not _same(_hooks_path(top), folder):
        return False
    for name in HOOK_NAMES:
        hook = folder / name
        if not (hook.is_file() and hook.stat().st_size and os.access(hook, os.X_OK)):
            return False
    saved = saved_root()
    return saved is not None and _gate_file(saved[1]).is_file()


def opted_in(repo: Path, fetch: bool = False) -> bool:
    """`.cta/security.toml` is tracked: the repo keeps the gate permanently. Raises GateError when git
    cannot tell. `fetch` is for the commit gate, which runs inside the owner's own `git commit`: git may
    fetch a missing tree, and a repository it cannot read is not opted in."""
    if fetch:
        return _git(Path(repo), "ls-files", "--error-unmatch", "--", OPT_IN).returncode == 0
    # no fetching: for a missing tree `ls-files` would start the transfer program the config names
    proc = _git(Path(repo), "ls-files", "--error-unmatch", "--", OPT_IN,
                env=git_env(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", LC_ALL="C"))
    # exit 1 means "not tracked", but git also gives it for a tree it could not read
    errors = [line for line in proc.stderr.splitlines()
              if line.startswith(("error:", "fatal:")) and not line.startswith("error: pathspec ")]
    if proc.returncode not in (0, 1) or errors:
        raise GateError(f"git cannot read the index of {repo}")
    return proc.returncode == 0


def _gate_version(folder: Path) -> str | None:
    """The version a commit would run from the hook folder `folder`; None when it is not a gate
    folder or its `_gate.py` is missing."""
    if _same(str(folder), launcher_dir()):
        saved = saved_root()
        return saved[0] if saved and _gate_file(saved[1]).is_file() else None
    if is_gate_dir(folder) and (folder / "_gate.py").is_file():
        return plugin_version(folder.parent.parent)
    return None


def status(repo: Path) -> dict:
    """What the repository's commit gate is now. Writes nothing."""
    top = _toplevel(repo)
    gated, installed, current = is_gated(top), gate_installed(top), plugin_version()
    configured = _hooks_path(top)
    # git resolves a relative path against the work tree
    folder = top / os.path.expanduser(configured) if configured else None
    version = _gate_version(folder) if folder else None
    stale = gated and (not installed or version_key(version or "") < version_key(current))
    return {"gated": gated, "installed": installed, "hooks_path": configured,
            "exists": folder is not None and folder.is_dir(), "version": version, "current": current,
            "stale": stale}


def is_gated(top: Path, fetch: bool = False) -> bool:
    """A gate record in the git common dir, `.cta/active-build`, or a tracked security.toml
    (`fetch`: see `opted_in`)."""
    if (Path(top) / POINTER).exists() or state_path(top).exists():
        return True
    return opted_in(top, fetch)


# ------------------------------------------------------------------- check

def _staged(top: Path, index_file: str | None) -> list[str]:
    env = git_env(GIT_INDEX_FILE=index_file) if index_file else None
    proc = _git(top, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT", env=env)
    if proc.returncode != 0:
        raise GateError("git diff --cached failed")
    return [n for n in proc.stdout.split("\0") if n]


_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_lines(top: Path, index_file: str | None) -> dict[str, set[int]]:
    """Post-image line numbers the commit adds or edits, by path (`git diff --cached -U0`).

    A path is in the result only when the diff names it with a `+++ b/<path>` header, so a
    binary file, a pure rename, a mode-only change or a quoted (unusual) path is absent and its
    findings are judged whole. A path with only deletions maps to an empty set."""
    env = git_env(GIT_INDEX_FILE=index_file) if index_file else git_env()
    proc = subprocess.run(
        ["git", "-C", str(top), "-c", "core.quotePath=true", "diff", "--cached", "-U0",
         "--no-color", "--no-ext-diff", "--no-textconv", "--diff-filter=ACMRT",
         "--src-prefix=a/", "--dst-prefix=b/"],
        capture_output=True, stdin=subprocess.DEVNULL, env=env)
    if proc.returncode != 0:
        raise GateError("git diff --cached -U0 failed")
    changed: dict[str, set[int]] = {}
    current: set[int] | None = None
    for line in proc.stdout.split(b"\n"):
        if line.startswith(b"diff --git "):
            current = None
        elif line.startswith(b"+++ "):
            name = line[4:]
            current = None
            if name.startswith(b"b/"):
                current = changed.setdefault(os.fsdecode(name[2:]), set())
        elif current is not None:
            m = _HUNK.match(line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or b"1")
                current.update(range(start, start + count))
    return changed


def _in_change(f, changed: dict[str, set[int]]) -> bool:
    """File-level findings (line 0) and unmapped paths always count; others only on a changed line."""
    lines = changed.get(f.path)
    return f.line <= 0 or lines is None or f.line in lines


def _one_line(f) -> str:
    msg = " ".join(str(f.message).split())[:160]
    return f"[{f.severity}] {f.path}:{f.line} {f.rule} - {msg}"


def _waived_line(f, waiver) -> str:
    reason = " ".join(waiver.reason.split())
    return f"waived [{f.severity}] {f.path}:{f.line} {f.rule} - {reason}"


def _apply_waivers(top: Path, index_file: str | None, found: list) -> tuple[list, list[str]]:
    """(findings still to judge, lines to print: every waived finding, never capped).
    An invalid file waives nothing, and the lines say why."""
    try:
        entries = waivers.load_index(top, index_file)
    except waivers.WaiverError as exc:
        return found, [f"{label()}: {waivers.WAIVERS} waives nothing: {' '.join(str(exc).split())}"]
    remaining, lines = [], []
    for f in found:
        waiver = waivers.match(f, entries)
        if waiver:
            lines.append(_waived_line(f, waiver))
        else:
            remaining.append(f)
    return remaining, lines


def _proposal(top: Path, listed: list) -> str:
    """A ready-made entry for each listed finding that can be waived; "" when none can."""
    entries = dict.fromkeys(waivers.template(f) for f in listed if waivers.waivable(f))
    if not entries:
        return ""
    lines = ["Fix a defect. Propose a waiver only for a decision; the owner approves it.",
             "A subagent reports this entry to the main session and does not edit the file.",
             f"Entry for {waivers.WAIVERS} (give the reason):", *entries]
    try:  # advice only: a failure here must not hide the findings or change the block
        rule = waivers.ignored(top)
        if rule:
            lines.append(f"{waivers.WAIVERS} is ignored by {rule['source']}:{rule['line']} "
                         f"({rule['pattern']}); change that rule only on the owner's yes.")
    except Exception as exc:
        lines.append(f"could not check whether {waivers.WAIVERS} is ignored: {exc}")
    return "\n".join(lines)


def _report(top: Path, found: list) -> tuple[bool, str]:
    ordered = sorted(found, key=lambda f: RANK.get(f.severity, 0))
    blocking = [f for f in ordered if f.severity in BLOCKING]
    lines = [_one_line(f) for f in ordered[:MAX_LISTED]]
    if len(ordered) > MAX_LISTED:
        lines.append(f"... and {len(ordered) - MAX_LISTED} more")
    head = (f"{label()}: {len(blocking)} finding(s) in the commit; fix them and re-stage"
            if blocking else f"{label()}: info findings only")
    proposal = _proposal(top, [f for f in ordered[:MAX_LISTED] if f.severity in BLOCKING])
    if proposal:
        lines.append(proposal)
    return bool(blocking), head + "\n" + "\n".join(lines)


def check(top: Path, index_file: str | None, scan_fn=None, which_fn=None) -> tuple[int, str]:
    """(exit code, stderr text) for the commit git is about to make from `index_file`."""
    try:
        import scan

        top = Path(top)
        if not is_gated(top, fetch=True):
            return 0, ""
        names = _staged(top, index_file)
        if not names or all(n.lower().endswith(".md") for n in names):
            return 0, ""
        needed = ["semgrep", "gitleaks"]
        if any(scan._is_manifest(n) for n in names):
            needed.append("osv-scanner")
        missing = scan.missing_scanners(needed, which_fn or platform_env.which)
        if missing:
            return 1, (f"{label()}: install {', '.join(missing)} "
                       f"({platform_env.install_hint(missing)})")
        if scan_fn is None:
            found = scan.fast_scan(top, staged=True, timeout=GATE_DEADLINE, index_file=index_file)
        else:
            found = scan_fn(top, index_file)
        if not found:
            return 0, ""
        changed = changed_lines(top, index_file)
        kept = [f for f in found if _in_change(f, changed)]
        note = ""
        if len(kept) < len(found):
            note = (f"{label()}: {len(found) - len(kept)} finding(s) on unchanged lines "
                    "not judged here; the branch scan (/build:secure) still reports them")
        if not kept:
            return 0, note
        kept, waived = _apply_waivers(top, index_file, kept)
        if kept:
            blocked, text = _report(top, kept)
        else:  # everything judged was waived
            blocked, text = False, f"{label()}: {len(waived)} waived finding(s)"
        return (1 if blocked else 0), "\n".join(part for part in (text, *waived, note) if part)
    except Exception as exc:
        tool = getattr(exc, "tool", None)
        return 1, f"{label()} error: {type(exc).__name__}{f' ({tool})' if tool else ''}"


# -------------------------------------------------------------------- hook

def _previous_hook(top: Path, name: str) -> Path | None:
    state = read_state(top) or {}
    previous = state.get("chain")
    if isinstance(previous, str) and previous:
        directory = Path(os.path.expanduser(previous))
        if not directory.is_absolute():
            directory = top / directory
    else:
        # the hook's own environment: git may have set GIT_DIR for a separate git dir
        proc = subprocess.run(["git", "rev-parse", "--git-common-dir"], capture_output=True,
                              text=True, encoding="utf-8", cwd=str(top), stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            raise GateError("git rev-parse --git-common-dir failed")
        common = Path(proc.stdout.rstrip("\n"))
        directory = (common if common.is_absolute() else top / common) / "hooks"
    if is_gate_dir(directory):
        return None  # never chain to ourselves
    hook = directory / name
    return hook if hook.is_file() and os.access(hook, os.X_OK) else None


def hook_main(name: str, args: list[str]) -> int:
    """Entry point of the git hooks: CTA's check, then the hook the repo would have run."""
    try:
        proc = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            raise GateError("no work tree")
        top = Path(proc.stdout.rstrip("\n"))
        index = os.environ.get("GIT_INDEX_FILE")
        index = os.path.abspath(index) if index else None
        code, text = check(top, index)
        if text:
            print(text, file=sys.stderr)
        if code:
            return code
        hook = _previous_hook(top, name)
    except Exception as exc:
        print(f"{label()} error: {type(exc).__name__}", file=sys.stderr)
        return 1
    if hook is None:
        return 0
    try:
        return platform_env.run_hook(hook, args)
    except OSError as exc:
        print(f"{label()}: could not run {hook.name}: {type(exc).__name__}", file=sys.stderr)
        return 1

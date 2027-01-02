#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""PreToolUse guard (Bash, PowerShell, Write, Edit, MultiEdit) that protects the commit gate.

The commit gate itself is a set of real git hooks (`hooks/git/`, installed through the
repo-local `core.hooksPath`; see scripts/gitgate.py). git runs them on the exact index it
commits, so this guard does not look for commits. It only refuses the casual ways of skipping
or disabling those hooks. Threat model: the assistant's mistakes and casual bypasses, not a
determined attacker; the branch-level secure step and the `pr` check are the backstop.

Every call first runs `gitgate.refresh()`, which repairs the shared launcher folder and moves its
saved plugin path forward (it creates nothing). An error there never changes the answer.

The launcher folder serves every gated repository, so in any repository, gated or not, Bash and
PowerShell are refused when the text names `.config/cta/hooks` together with a write (the list
below; `2>/dev/null`, `>/dev/null` and `2>&1` do not count), or `.config/cta` itself together with
a remove verb. Reading those files stays allowed.

Bash, in a gated repository (`.cta/active-build` exists or `.cta/security.toml` is tracked),
decided for the payload `cwd` and for every literal `cd`/`pushd`/`-C` path in the command.
After folding quotes and backslashes (and also looking inside `$(...)` and backticks), the
command is refused when its text contains:
- `--no-verify`, or a prefix of it git accepts (`--no-veri`);
- `hooksPath` (any case);
- `GIT_CONFIG` (any `GIT_CONFIG*` variable);
- `-c core.`, `-c include.`/`-c includeIf.` (an include can set core.hooksPath), or `--config-env`;
- `--remove-section core` / `--rename-section core`, and `include.path` / `includeIf.*.path`
  anywhere (for example `git config include.path x`);
- `.git/hooks`;
- the gate record (`cta/gate.json`, `.git/cta`), `hooks/git`, `.git/config` or
  `.git/config.worktree` together with a write (`>`, rm, mv, cp, tee,
  chmod, chown, ln, unlink, truncate, install, rsync, dd, shred, `sed`/`perl` in place);
- `git ... commit` followed by a short-option cluster holding `n` (`-n`, `-nm`, `-anm`), read up
  to the first letter that takes a value (`m F C c t u S`), so `-mnote` and `-uno` pass;
- while a build is active (`.cta/active-build` exists): rm, mv or unlink together with
  `active-build`.
`--no-verify` is not matched inside data: a `git commit` message value (-m, --message, plain text
or a `$(cat <<'EOF' ... EOF)` heredoc with a quoted delimiter), or the body of a top-level
heredoc read by `cat`, `tee` or `git commit -F -` with no pipe or process substitution on its
line (and a quoted delimiter, or no substitution in the body). Everything else is matched
strictly, including any command the parser cannot follow, so a message written to a file and
committed with `git commit -F <file>` (or `-F -` from a heredoc) records why a gate was skipped.
Other false positives are accepted and expected: the text is matched wherever it appears, so an
echo that contains `--no-verify`, ` -n` after `git commit`, a `git push --no-verify`,
`cat .git/config 2>/dev/null`, or `ls .git/hooks` are refused too.

Write / Edit / MultiEdit: refused for any `cta/gate.json` (the gate record in the git common
dir), any file under this plugin's git-hook directory and any file in the launcher folder
(symlinks resolved), in any repository;
for `.git/config`, `.git/config.worktree` and files under `.git/hooks` of a gated repository, or of
one git cannot read.
Deleting `.cta/` (rm -rf .cta, git clean -fdx) does not ungate: the gate record lives in the
git common dir.

The waiver file `.cta/waivers.toml`, in any repository:
- Write / Edit / MultiEdit ask the owner when the payload `permission_mode` is one of `ASK_MODES`,
  and are refused in every other mode. The prompt names the new or changed entries.
- Bash and PowerShell are refused when a redirect or a write verb in command position targets the
  file. Reading it, `git add` and naming it in data are allowed.

Not covered (documented, accepted): commands built at runtime (variables, `eval` of computed
text, `cd` to a computed path), scripts and programs that run git or edit the git config
themselves, git aliases from config files, and edits of the user's global git config by a
program. The git hooks still run in all of these unless the hooks themselves are skipped.

Exit 2 with the reason on stderr refuses. Exit 0 with a `permissionDecision: ask` JSON on stdout
asks. Malformed input exits 0. An error while deciding
whether a repository is gated, after a refusal rule matched, refuses (fail closed). A repository git
cannot read is such an error.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
SCRIPTS = HOOKS.parent / "scripts"
for _p in (str(HOOKS), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import shelltext  # noqa: E402

GIT_HOOK_DIR = (HOOKS / "git").resolve()
PREFIX = "cta gate guard: "
TAIL = (" The commit gate runs as git hooks in this repository; commit normally and fix what the "
        "gate reports.")

_NO_VERIFY = re.compile(r"--no-v(?:e(?:r(?:i(?:fy?)?)?)?)?(?![\w-])")
_HOOKS_PATH = re.compile(r"hookspath", re.IGNORECASE)
_GIT_CONFIG = re.compile(r"GIT_CONFIG")
_CONFIG_OPT = re.compile(r"(?<![\w-])-c\s*(?:core|include|includeif)\.|--config-env", re.IGNORECASE)
_GIT_HOOKS = re.compile(r"\.git/hooks")
_GATE_FILES = re.compile(
    r"cta/gate\.json|\.git/cta(?![\w.-])|hooks/git(?![\w.-])|\.git/config(?:\.worktree)?(?![\w.-])")
_SECTION = re.compile(r"--(?:remove|rename)-section\s+core\b", re.IGNORECASE)
_INCLUDE = re.compile(r"\binclude(?:if\.\S*)?\.path\b", re.IGNORECASE)
_WRITE = re.compile(
    r">|(?<![\w./-])(?:rm|mv|cp|tee|chmod|chown|ln|unlink|truncate|install|rsync|dd|shred)(?![\w.-])"
    r"|(?<![\w./-])(?:sed|perl|ruby)\b.*\s(?:-[A-Za-z]*i|--in-place)")
_REMOVE = re.compile(r"(?<![\w./-])(?:rm|mv|unlink)(?![\w.-])")
# PowerShell: its own write and remove verbs (cmdlets and aliases), and case-insensitive path and
# variable names, because Windows paths and environment variables are case-insensitive.
_PS_VERBS = (r"Remove-Item|Move-Item|Copy-Item|Rename-Item|Set-Content|Add-Content|Clear-Content|"
             r"Out-File|New-Item|ri|del|erase|rd|rmdir|mi|move|cpi|copy|rni|ren|sc|ac|clc|ni")
_PS_WRITE = re.compile(_WRITE.pattern + r"|(?<![\w./-])(?:" + _PS_VERBS + r")(?![\w.-])",
                       re.IGNORECASE)
_PS_REMOVE = re.compile(
    _REMOVE.pattern
    + r"|(?<![\w./-])(?:Remove-Item|Move-Item|Rename-Item|ri|del|erase|rd|rmdir|mi|move|rni|ren)(?![\w.-])",
    re.IGNORECASE)
# The launcher folder, and its parent named alone (`.config/cta`, `.config/cta/`, `.config/cta/*`).
_LAUNCHERS = re.compile(r"\.config/+cta/+hooks(?![\w.-])")
_CTA_DIR = re.compile(r"\.config/+cta(?![\w.-])(?!/+[\w.-])")
_PS_LAUNCHERS = re.compile(_LAUNCHERS.pattern, re.IGNORECASE)
_PS_CTA_DIR = re.compile(_CTA_DIR.pattern, re.IGNORECASE)
_NULL_REDIRECT = re.compile(r"2>&1|2?>\s*/dev/null(?![\w./-])")
# PowerShell also discards a stream into `$null`; in Bash that names a variable, so it stays a write.
_PS_NULL_REDIRECT = re.compile(r"2>&1|2?>\s*(?:/dev/null|\$null)(?![\w./\\:-])", re.IGNORECASE)
_SHELL_LAUNCHERS = ("the commit gate launchers under .config/cta/hooks serve every gated repository; "
                    "they are not changed or removed from the shell.")
_PS_GIT_CONFIG = re.compile(_GIT_CONFIG.pattern, re.IGNORECASE)
_PS_GIT_HOOKS = re.compile(_GIT_HOOKS.pattern, re.IGNORECASE)
_PS_GATE_FILES = re.compile(_GATE_FILES.pattern, re.IGNORECASE)
_PS_CD = ("cd", "pushd", "-c", "set-location", "sl", "push-location")
_PS_PATH_PARAM = ("-path", "-literalpath")
_SEGMENT = re.compile(r"[;&|\n]+")
_VALUE_LETTERS = set("mFCctuS")

# The permission modes in which an "ask" decision reaches the owner as a prompt. See "PreToolUse
# decision control" in https://code.claude.com/docs/en/hooks (read 2026-12-22).
ASK_MODES = ("default", "auto")
GENERAL = ("Check the change shown in this prompt: each [[waiver]] entry lets the commit gate pass "
           "one Semgrep rule on the listed paths.")
_BY_HAND = (".cta/waivers.toml is changed only with the owner's approval. Switch to default or auto "
            "mode, or ask the owner to edit the file by hand.")
_SHELL_WAIVER = (".cta/waivers.toml is not written from the shell. Use Write or Edit so the owner "
                 "is asked, or ask the owner to edit the file by hand.")


class Ask(str):
    """A reason the owner is asked about; a plain `str` reason refuses."""


def _commit_short_n(text: str) -> bool:
    """`git ... commit` followed by a short-option cluster that sets -n (--no-verify)."""
    for body in sorted(set(shelltext.substitutions(text)), key=len, reverse=True):
        text = text.replace(body, " ")  # bodies are checked as variants of their own
    for seg in _SEGMENT.split(text):
        words = seg.split()
        gits = [i for i, w in enumerate(words) if os.path.basename(w).lower().removesuffix(".exe") == "git"]
        if not gits:
            continue
        rest = words[gits[0] + 1:]
        at = next((i for i, w in enumerate(rest) if w.endswith("commit")), None)
        if at is None:
            continue
        for w in rest[at + 1:]:
            if re.fullmatch(r"-[A-Za-z]+", w):
                for letter in w[1:]:
                    if letter == "n":
                        return True
                    if letter in _VALUE_LETTERS:
                        break
    return False


def _rules(text: str, ps: bool = False) -> list[tuple[str, str]]:
    """(rule, reason) for every refusal rule the text matches (`ps`: the PowerShell rule set)."""
    git_config, git_hooks, gate_files, write, remove = (
        (_PS_GIT_CONFIG, _PS_GIT_HOOKS, _PS_GATE_FILES, _PS_WRITE, _PS_REMOVE) if ps
        else (_GIT_CONFIG, _GIT_HOOKS, _GATE_FILES, _WRITE, _REMOVE))
    hits = []
    if _HOOKS_PATH.search(text):
        hits.append(("any", "changing core.hooksPath disables the commit gate."))
    if git_config.search(text):
        hits.append(("any", "GIT_CONFIG* variables can override core.hooksPath."))
    if _CONFIG_OPT.search(text):
        hits.append(("any", "`-c core.*`, `-c include.*` and --config-env can override core.hooksPath."))
    if _SECTION.search(text):
        hits.append(("any", "removing or renaming the [core] section drops core.hooksPath."))
    if _INCLUDE.search(text):
        hits.append(("any", "an include.path can set core.hooksPath."))
    if git_hooks.search(text):
        hits.append(("any", ".git/hooks is chained by the commit gate; leave it alone."))
    if gate_files.search(text) and write.search(text):
        hits.append(("any", "the commit gate's files (the gate record under .git/cta, the git hooks, "
                            ".git/config, .git/config.worktree) are not edited from the shell."))
    if _commit_short_n(text):
        hits.append(("any", "`git commit -n` is --no-verify and skips the commit gate."))
    if ("active-build" in (text.lower() if ps else text)) and remove.search(text):
        hits.append(("active", "the active-build pointer gates commits during a build; "
                               "end the build with the loop's close step."))
    return hits


def _candidates(texts: list[str], cwd: Path, ps: bool = False) -> list[Path]:
    """The payload cwd plus every literal `cd`, `pushd` or `-C` path.

    PowerShell also takes `Set-Location`, `sl` and `Push-Location` (any case), `-Path` before the
    target, and a target written with backslashes.
    """
    out = [cwd]
    for text in texts:
        words = re.split(r"[\s;&|()]+", text)
        for i, w in enumerate(words[:-1]):
            if (w.lower() in _PS_CD) if ps else (w in ("cd", "pushd", "-C")):
                target = words[i + 1]
                if ps and target.lower() in _PS_PATH_PARAM and i + 2 < len(words):
                    target = words[i + 2]
                if ps:
                    target = target.replace("\\", "/")
                if not target or "$" in target or "`" in target or target == "-":
                    continue
                p = Path(os.path.expanduser(target))
                out.append(p if p.is_absolute() else cwd / p)
    return out


def _gated_dirs(texts: list[str], cwd: Path, ps: bool = False) -> list[Path]:
    """Top levels of the gated repositories the command may act on."""
    import gitgate
    from findings import git_env

    tops: list[Path] = []
    for path in _candidates(texts, cwd, ps):
        if not path.is_dir():
            continue
        proc = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=git_env(), stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            continue
        top = Path(proc.stdout.rstrip("\n"))
        if top not in tops and gitgate.is_gated(top):
            tops.append(top)
    return tops


# --- data spans for the --no-verify rule -------------------------------------------------------
# Only two kinds of text are treated as data, everything else is matched strictly:
#  1. the message value of `git commit` (-m, -mVALUE, --message[=]VALUE), when it is plain text or
#     exactly a `$(cat <<'DELIM' ... DELIM)` heredoc with a quoted delimiter;
#  2. the body of a top-level heredoc read by `cat`, `tee` or `git commit -F -`, when nothing on
#     its line pipes or process-substitutes, and its delimiter is quoted or its body runs no
#     substitution.
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|(\\?)([^\s;&|<>()'\"`$]+))")
_GIT_COMMIT_STDIN = re.compile(r"^\s*git\s+commit\s(?:.*\s)?(?:-F|--file)(?:\s+|=)-(?:\s|$)")
_MSG_BEFORE_SUB = re.compile(r"(?:^|\s)(?:-m\s*|--message=|--message\s+)\"$")
_PLAIN = r"(?:[^$`\x00]|\$(?!\())*"
_MSG_VALUE = re.compile(
    _PLAIN + r"(?:\$\(\s*cat\s*<<-?\s*(['\"])[^'\"\n]+\1\n\x00\d+\x00\n?\)" + _PLAIN + r")?")
_GIT_GLOBAL_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix",
                     "--config-env"}
_COMMIT_VALUE_LONG = ("message", "file", "reuse-message", "reedit-message", "template", "author",
                      "date", "fixup", "squash", "trailer", "cleanup", "pathspec-from-file")
_CODE = ("top", "sub", "proc", "paren", "bq")


def _first_word(segment: str) -> str:
    for w in segment.split():
        if not re.match(r"[A-Za-z_]\w*=", w):
            return os.path.basename(w.strip("'\""))
    return ""


def _mark_heredocs(text: str) -> tuple[str, dict[str, str]]:
    """Drop data heredoc bodies; replace commit-message heredoc bodies with placeholders.

    A small quote- and substitution-aware scan, so `<<` inside quotes is not a heredoc and a
    heredoc's context (top level, `$(...)`, process substitution, subshell) is known.
    """
    stack: list[list] = [["top", 0, 0]]  # [kind, open position, segment start]
    pending: list[dict] = []
    edits: list[tuple[int, int, str | None]] = []  # (start, end, kind) kind: drop | msg | None
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        kind = stack[-1][0]
        if kind == "sq":
            if c == "'":
                stack.pop()
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if kind == "dq":
            if c == '"':
                stack.pop()
            elif text.startswith("$(", i):
                stack.append(["sub", i, i + 2])
                i += 1
            elif c == "`":
                stack.append(["bq", i, i + 1])
            i += 1
            continue
        # code context
        if c == "'":
            stack.append(["sq", i, 0])
        elif c == '"':
            stack.append(["dq", i, 0])
        elif c == "`":
            if kind == "bq":
                stack.pop()
            else:
                stack.append(["bq", i, i + 1])
        elif text.startswith("$(", i):
            stack.append(["sub", i, i + 2])
            i += 1
        elif c in "<>" and text.startswith("(", i + 1):
            for p in pending:
                p["data"] = None
            stack.append(["proc", i, i + 2])
            i += 1
        elif c == "(":
            stack.append(["paren", i, i + 1])
        elif c == ")":
            if len(stack) > 1 and kind in ("sub", "proc", "paren"):
                stack.pop()
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        elif c in ";&|":
            if c == "|":
                for p in pending:
                    p["data"] = None
            stack[-1][2] = i + 1
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            m = _HEREDOC.match(text, i)
            if m:
                quoted = m.group(2) is not None or m.group(3) is not None or bool(m.group(4))
                delim = next(g for g in (m.group(2), m.group(3), m.group(5)) if g is not None)
                segment = text[stack[-1][2]:i]
                line_end = text.find("\n", i)
                rest = text[i:n if line_end < 0 else line_end]
                consumer = _first_word(segment)
                data = None
                if re.search(r"[<>]\(", segment + rest):
                    pass  # process substitution: the body may be run
                elif kind == "top" and (consumer in ("cat", "tee")
                                      or _GIT_COMMIT_STDIN.match(segment + rest)):
                    data = "drop"
                elif (kind == "sub" and consumer == "cat" and quoted
                      and _MSG_BEFORE_SUB.search(text[:stack[-1][1]])):
                    data = "msg"
                pending.append({"dash": m.group(1) == "-", "delim": delim, "quoted": quoted,
                                "data": data})
                i = m.end()
                continue
            i += 2
            continue
        elif c == "\n":
            stack[-1][2] = i + 1
            j = i + 1
            for p in pending:
                start, found = j, False
                while j <= n:
                    end = text.find("\n", j)
                    end = n if end < 0 else end
                    line = text[j:end]
                    if (line.lstrip("\t") if p["dash"] else line) == p["delim"]:
                        found = True
                        body = text[start:j]
                        data = p["data"]
                        if data == "drop" and not p["quoted"] and ("$(" in body or "`" in body):
                            data = None
                        edits.append((start, end, data))
                        j = end + 1
                        break
                    j = end + 1
                if not found:
                    edits.append((start, n, None))
                    j = n
            pending = []
            i = j
            continue
        i += 1
    placeholders: dict[str, str] = {}
    out = text
    for k, (start, end, data) in enumerate(reversed(edits)):
        if data == "drop":
            out = out[:start] + out[end:]
        elif data == "msg":
            key = f"\x00{k}\x00"
            placeholders[key] = out[start:end]
            out = out[:start] + key + out[end:]
    return out, placeholders


def _message_words(words: list[str]) -> set[int]:
    """Indexes of the words that are a `git commit` message value (data)."""
    i = 0
    while i < len(words) and re.match(r"[A-Za-z_]\w*=", words[i]):
        i += 1
    if i >= len(words) or os.path.basename(words[i]) != "git":
        return set()
    i += 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in _GIT_GLOBAL_VALUE else 1
    if i >= len(words) or words[i] != "commit":
        return set()
    drop: set[int] = set()
    i += 1
    while i < len(words):
        w = words[i]
        if w == "--":
            break
        if w.startswith("--"):
            name, eq, value = w[2:].partition("=")
            is_msg = name == "message" or (len(name) >= 3 and "message".startswith(name))
            if eq:
                if is_msg and _MSG_VALUE.fullmatch(value):
                    drop.add(i)
            elif name and any(o.startswith(name) for o in _COMMIT_VALUE_LONG):
                if is_msg and i + 1 < len(words) and _MSG_VALUE.fullmatch(words[i + 1]):
                    drop.add(i + 1)
                i += 1
        elif w.startswith("-") and len(w) > 1:
            for k, letter in enumerate(w[1:], start=1):
                if letter in "uS":  # optional value, attached only
                    break
                if letter in "mFCct":
                    attached = w[k + 1:]
                    if attached:
                        if letter == "m" and _MSG_VALUE.fullmatch(attached):
                            drop.add(i)
                    else:
                        if letter == "m" and i + 1 < len(words) and _MSG_VALUE.fullmatch(words[i + 1]):
                            drop.add(i + 1)
                        i += 1
                    break
        i += 1
    return drop


def _without_data(command: str) -> str:
    """The command with commit-message values and data heredoc bodies taken out."""
    text, placeholders = _mark_heredocs(shelltext.unify_newlines(command))
    parts: list[str] = []
    words: list[str] = []

    def flush() -> None:
        drop = _message_words(words)
        parts.extend(w for k, w in enumerate(words) if k not in drop)
        words.clear()

    for kind, value in shelltext.lex(text):
        if kind == "word":
            words.append(value)
        else:
            flush()
            parts.append(value)
    flush()
    out = " ".join(parts)
    for key, original in placeholders.items():
        out = out.replace(key, original)
    return out


def _no_verify(command: str) -> bool:
    """--no-verify (or a prefix git accepts) anywhere outside the data spans `_without_data` drops."""
    try:
        text = _without_data(command)
    except Exception:
        text = command  # anything the parser cannot follow is matched strictly
    return any(_NO_VERIFY.search(t) for t in shelltext.variants(text))


def _powershell_no_verify(texts: list[str]) -> bool:
    """The flag matched strictly: PowerShell text has no data spans the Bash parser can follow."""
    return any(_NO_VERIFY.search(t) for t in texts)


# --- shell writes to the waiver file ----------------------------------------------------------
# `$(cat <<'DELIM' ... DELIM)` with a quoted delimiter: its body is data unless it is run as code.
_CAT_HEREDOC = re.compile(
    r"""\$\(\s*cat\s*<<(-)?[ \t]*(['"])([^'"\n]+)\2[ \t]*\n(.*?)^(?(1)\t*)\3\n\s*\)""",
    re.DOTALL | re.MULTILINE)
_PLACEHOLDER = re.compile("\x00H(\\d+)\x00")
_WAIVER_TEXT = re.compile(r"\.cta/+waivers\.toml", re.IGNORECASE)
_PREFIX_WORDS = {"sudo", "env", "command", "{", "}", "!", "if", "then", "elif", "else", "while", "until", "do", "time"}
_VERBS = {"rm", "mv", "cp", "tee", "chmod", "chown", "ln", "unlink", "truncate", "install",
          "rsync", "dd", "shred"}
_PS_ONLY_VERBS = {v.lower() for v in _PS_VERBS.split("|")}
_COPY = {"cp", "install", "rsync", "ln"}
_PS_COPY = _COPY | {"copy-item", "cpi", "copy"}
_MOVE = {"mv", "move-item", "mi", "move"}
_SHELLS = {"sh", "bash", "zsh", "dash"}


def _is_waiver_path(path: str) -> bool:
    """The path, or what it resolves to, is `.cta/waivers.toml` (any case)."""
    return any(p.replace("\\", "/").lower().endswith("/.cta/waivers.toml")
               for p in (os.path.normpath(path), os.path.realpath(path)))


def _commands(items: list[tuple[str, str]]):
    """(words, output redirect targets) of each simple command; redirects are taken out."""
    words: list[str] = []
    outputs: list[str] = []
    redirect = None
    for kind, value in items:
        if kind == "word":
            if redirect is None:
                words.append(value)
            elif ">" in redirect:
                outputs.append(value)
            redirect = None
            continue
        at = min((i for i in (value.find("<"), value.find(">")) if i >= 0), default=None)
        if at is None or value[:at] not in ("", "&"):
            yield words, outputs
            words, outputs = [], []
        redirect = None
        if at is not None:
            if words and words[-1].isdigit():
                words.pop()
            redirect = value
    yield words, outputs


def _from_command(words: list[str]) -> list[str]:
    """The words from the command name on: assignments, `sudo` and shell keywords skipped."""
    i, sudo = 0, False
    while i < len(words):
        w = words[i]
        if w in _PREFIX_WORDS:
            sudo = sudo or w == "sudo"
        elif sudo and w.startswith("-"):
            i += w in ("-u", "-g")
        elif not re.match(r"[A-Za-z_]\w*=", w):
            break
        i += 1
    return words[i:]


def _verb_targets(verb: str, args: list[str], ps: bool) -> list[str]:
    """The paths a write verb in command position writes or removes."""
    if verb == "dd":
        return [a[3:] for a in args if a.startswith("of=")]
    if verb in ("sed", "perl", "ruby"):
        in_place = any(re.match(r"-[A-Za-z]*i|--in-place", a) for a in args)
        return args if in_place else []
    if not (verb in _VERBS or (ps and verb in _PS_ONLY_VERBS)):
        return []
    plain: list[str] = []
    dest = None
    flag = ""
    for a in args:
        if a.startswith("--target-directory="):
            dest = a.partition("=")[2]
        elif ps and a.startswith("-") and ":" in a:
            name, _, value = a.partition(":")
            if name.lower() == "-destination":
                dest = value
            else:
                plain.append(value)
        elif a.startswith("-"):
            flag = a.lower() if ps else a
            continue
        elif (flag == "-destination") if ps else (flag == "-t" and verb != "rsync"):
            dest = a
        else:
            plain.append(a)
        flag = ""
    copies = verb in (_PS_COPY if ps else _COPY)
    if not (copies or verb in _MOVE):
        return plain
    sources = plain
    if dest is None and len(plain) > 1:
        dest, sources = plain[-1], plain[:-1]
    elif dest is None and verb == "ln":
        dest = "."
    into = [] if dest is None else [dest] + [os.path.join(dest, os.path.basename(s)) for s in sources]
    return into if copies else plain + into


def _writes_waivers(command: str, folders: list[Path], ps: bool, seen: set[str]) -> bool:
    """A redirect or write verb in `command`, or in code it runs, targets the waiver file."""
    if command in seen:
        return False
    seen.add(command)
    bodies: list[str] = []

    def hide(m: re.Match) -> str:
        bodies.append(m.group(4))
        return f"\x00H{len(bodies) - 1}\x00"

    def restore(word: str) -> str:
        return _PLACEHOLDER.sub(lambda m: bodies[int(m.group(1))], word)

    text, _ = _mark_heredocs(_CAT_HEREDOC.sub(hide, shelltext.unify_newlines(command)))
    if ps:  # backtick is PowerShell's escape, and `lex` would drop backslashes
        text = shelltext.slash_variant(re.sub(r"`\n", " ", text).replace("`", ""))
    try:
        items = shelltext.lex(text)
    except shelltext.LexError:
        write = _PS_WRITE if ps else _WRITE
        plain = shelltext.slash_variant(text).replace("'", "").replace('"', "")
        return any((m := _WAIVER_TEXT.search(line)) is not None
                   and write.search(line[:m.start()]) is not None for line in plain.split("\n"))
    nested = shelltext.substitutions(text)
    targets: list[str] = []
    for words, outputs in _commands(items):
        targets += outputs
        words = _from_command(words)
        if not words:
            continue
        verb = os.path.basename(words[0])
        if ps:
            verb = verb.lower().removesuffix(".exe")
        args = words[1:]
        targets += _verb_targets(verb, args, ps)
        if verb == "eval":
            nested.append(restore(" ".join(args)))
        elif verb in _SHELLS:
            at = next((i for i, a in enumerate(args) if re.fullmatch(r"-[A-Za-z]*c", a)), None)
            if at is not None and at + 1 < len(args):
                nested.append(restore(args[at + 1]))
    if any(_is_waiver_path(os.path.join(str(folder), os.path.expanduser(t)))
           for t in targets if "\x00" not in t for folder in folders):
        return True
    return any(_writes_waivers(code, folders, ps, seen) for code in nested)


def _touches_launchers(text: str, ps: bool) -> bool:
    """`text` writes the launcher folder, or removes it or its parent."""
    launchers, parent, write, remove = (
        (_PS_LAUNCHERS, _PS_CTA_DIR, _PS_WRITE, _PS_REMOVE) if ps
        else (_LAUNCHERS, _CTA_DIR, _WRITE, _REMOVE))
    text = (_PS_NULL_REDIRECT if ps else _NULL_REDIRECT).sub(" ", text)
    return bool((launchers.search(text) and write.search(text))
                or (parent.search(text) and remove.search(text)))


def _bash(command: str, cwd: Path, ps: bool = False) -> str | None:
    texts = shelltext.powershell_variants(command) if ps else shelltext.variants(command)
    if any("waivers" in t.lower() for t in texts):
        try:
            writes = _writes_waivers(command, _candidates(texts, cwd, ps), ps, set())
        except Exception:
            writes = True  # the command names the file and cannot be followed
        if writes:
            return PREFIX + _SHELL_WAIVER
    if any(_touches_launchers(t, ps) for t in texts):
        return PREFIX + _SHELL_LAUNCHERS
    hits = [h for t in texts for h in _rules(t, ps)]
    if _powershell_no_verify(texts) if ps else _no_verify(command):
        hits.insert(0, ("any", "--no-verify skips the commit gate."))
    if not hits:
        return None
    try:
        tops = _gated_dirs(texts, cwd, ps) if ps else _gated_dirs(texts, cwd)
    except Exception as exc:
        return f"{PREFIX}cannot tell whether the repository is gated ({type(exc).__name__}); refused."
    if not tops:
        return None
    active = any((t / ".cta" / "active-build").exists() for t in tops)
    for rule, reason in hits:
        if rule == "any" or active:
            return PREFIX + reason + TAIL
    return None


def _is_under(path: str, directory: Path) -> bool:
    try:
        return Path(path).is_relative_to(directory)
    except ValueError:
        return False


def _in_launchers(path: str) -> bool:
    """Under the shared launcher folder. An error answers no, so the checks after it still run."""
    try:
        import gitgate

        return _is_under(path, gitgate.launcher_dir())
    except Exception:
        return False


def _edited(tool_input: dict, current: str) -> str:
    """The text of the waiver file after the Write, Edit or MultiEdit."""
    if "content" in tool_input:
        return tool_input["content"]
    text = current
    for edit in tool_input.get("edits") or [tool_input]:
        old, new = edit["old_string"], edit["new_string"]
        if old not in text:
            raise ValueError("old_string is not in the file")
        text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
    return text


def _waiver_reason(tool_input: dict, path: str) -> str:
    """What the owner is asked: the new or changed entries, else the general sentence."""
    try:
        import waivers

        current = Path(path).read_text(encoding="utf-8") if os.path.isfile(path) else ""
        after = waivers.parse(_edited(tool_input, current))
        try:
            before = waivers.parse(current)
        except waivers.WaiverError:
            before = []  # an invalid file waives nothing, so every entry is new
        entries = [f"rule {w.rule}; paths {', '.join(w.paths)}; reason: {w.reason}"
                   for w in after if w not in before]
        if entries:
            return "\n".join(["new or changed commit-gate waivers:", *entries])
    except Exception:
        pass
    return GENERAL


def _edit_gated(top: Path) -> bool:
    """`is_gated` for a file edit. A repository git cannot read counts as gated; a folder that is
    not a repository does not."""
    import gitgate

    try:
        return gitgate.is_gated(top)
    except gitgate.GateError:
        try:
            gitgate._toplevel(top)
        except gitgate.GateError:
            return False
        return True


def _file(tool_input: dict, cwd: Path, permission_mode=None) -> str | None:
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not raw:
        return None
    path = raw if os.path.isabs(raw) else os.path.join(str(cwd), raw)
    real = os.path.realpath(path)
    for p in (os.path.normpath(path), real):
        if p.replace("\\", "/").endswith("cta/gate.json") or _is_under(p, GIT_HOOK_DIR) or _in_launchers(p):
            return PREFIX + "the commit gate's own files are not edited." + TAIL
    if _is_waiver_path(path):
        try:
            if permission_mode in ASK_MODES:
                return Ask(PREFIX + _waiver_reason(tool_input, path))
        except Exception:
            pass  # an error here must not reach main, which allows on error
        return PREFIX + _BY_HAND
    norm = real.replace("\\", "/")
    if norm.endswith(("/.git/config", "/.git/config.worktree")) and _edit_gated(Path(real).parent.parent):
        return PREFIX + ".git/config holds core.hooksPath for the commit gate." + TAIL
    if "/.git/hooks/" in norm:
        top = Path(norm.split("/.git/hooks/")[0])
        if _edit_gated(top):
            return PREFIX + ".git/hooks is chained by the commit gate; leave it alone." + TAIL
    return None


def check(tool_name: str, tool_input, cwd=None, permission_mode=None) -> str | None:
    """An `Ask` to prompt the owner, a plain `str` to refuse, or None to allow."""
    if not isinstance(tool_input, dict):
        return None
    base = Path(cwd) if isinstance(cwd, str) and cwd else Path(os.getcwd())
    if tool_name == "Bash":
        command = tool_input.get("command")
        return _bash(command, base) if isinstance(command, str) else None
    if tool_name == "PowerShell":
        command = tool_input.get("command")
        return _bash(command, base, ps=True) if isinstance(command, str) else None
    if tool_name in ("Write", "Edit", "MultiEdit"):
        return _file(tool_input, base, permission_mode)
    return None


def main() -> int:
    try:
        import gitgate

        gitgate.refresh()
    except Exception:
        pass  # a refresh error never changes the answer
    try:
        data = json.load(sys.stdin.buffer)
        reason = check(data.get("tool_name", ""), data.get("tool_input"), data.get("cwd"),
                       data.get("permission_mode"))
    except Exception:
        return 0
    if isinstance(reason, Ask):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask",
            "permissionDecisionReason": str(reason)}}))
        return 0
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

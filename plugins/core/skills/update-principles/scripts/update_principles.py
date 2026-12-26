#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Show one rule edit to a principles file, and write it once it is approved.

CLI (prints one JSON object; a refusal goes to stderr with exit 2):
  update_principles.py preview --request PATH [--text-file PATH] [--replace ID] [--config PATH]
  update_principles.py apply --request PATH [--text-file PATH] [--replace ID] --approved CODE [--config PATH]
The config is --config, else $CTA_CONFIG, else ~/.config/cta/config.toml.
When the folder is in a git repository with a remote `origin`, `apply` pushes a new branch and
leaves the checkout as it is. Otherwise it writes the file. Stdlib only. The skill, not this
script, asks the person before `apply`.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parents[1] / "init-principles" / "scripts")]

import rule_text  # noqa: E402
from init_principles import Refused, absolute, read_config, replace, setting, target  # noqa: E402

MAX_BYTES = 64 * 1024
WIDTHS = range(100, 59, -1)
TEMP_PREFIX = "cta-principles-"
MARK = "ctaPrinciples"  # branch.<name>.ctaPrinciples: the commit this script left on a branch it made
BOM = "\ufeff"
REQUEST_KEYS = ("schema", "version", "action", "file", "rule_id", "text", "source", "source_type", "url")
KINDS = {"newsletter": "a newsletter", "feed": "a feed", "post": "a post"}
# Variables that would point git at another repository than the folder's own.
GIT_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                 "GIT_NAMESPACE")
# Characters that str.splitlines() breaks on, apart from \n and \r\n.
OTHER_BREAKS = re.compile("\r(?!\n)|[\v\f\x1c\x1d\x1e\x85\u2028\u2029]")

BAD_REQUEST = "the request could not be read as a cta.research.rule request"
BAD_TEXT_FILE = "the text file could not be read as UTF-8 text"
NO_FOLDER = "[principles] dir is not set; run /core:init-principles"
BAD_FILE = "the rule file must be a regular file, not a link, of UTF-8 text of at most 64 KiB"
STALE = "the rule or the file changed since it was shown; show it again"


class Repo(NamedTuple):
    top: Path
    path: str  # The rule file, from the top of the tree.
    base: str  # The default branch of origin, without `origin/`.
    commit: str
    mode: str  # The file's mode in the tree.


class Plan(NamedTuple):
    shown: dict  # What `preview` prints.
    content: bytes  # The whole new file.
    file: Path
    repo: Repo | None


def git(cwd: Path, *args: str, feed: bytes | None = None) -> subprocess.CompletedProcess:
    env = {name: value for name, value in os.environ.items() if name not in GIT_REDIRECTS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        # With no `feed` git reads an empty pipe, so nothing can wait at a prompt.
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, input=feed or b"", env=env,
                              timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Refused("git could not be run or took too long") from exc


def out(cwd: Path, *args: str, fail: str, feed: bytes | None = None) -> str:
    """The output of a git call. `fail` is the refusal; git's own words are never repeated."""
    r = git(cwd, *args, feed=feed)
    if r.returncode != 0:
        raise Refused(fail)
    return r.stdout.decode("utf-8", errors="replace").rstrip("\r\n")


def read_bytes(path: Path, fail: str) -> bytes:
    try:
        if not path.is_file():
            raise Refused(fail)
        with open(path, "rb") as fh:
            content = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise Refused(fail) from exc
    if len(content) > MAX_BYTES:
        raise Refused(fail)
    return content


def read_request(path: str, replaced: str | None) -> dict:
    try:
        doc = json.loads(read_bytes(Path(path), BAD_REQUEST).decode("utf-8-sig"))
    except (ValueError, RecursionError) as exc:
        raise Refused(BAD_REQUEST) from exc
    if not isinstance(doc, dict) or any(key not in doc for key in REQUEST_KEYS):
        raise Refused(BAD_REQUEST)
    action, name, rule_id = doc["action"], doc["file"], doc["rule_id"]
    good = (
        doc["schema"] == "cta.research.rule" and type(doc["version"]) is int and doc["version"] == 1
        and action in ("add", "change")
        and isinstance(name, str) and rule_text.FILE_RE.fullmatch(name) and name != "readme"
        and (rule_id is None if action == "add"
             else isinstance(rule_id, str) and rule_text.ID_RE.fullmatch(rule_id))
        and all(doc[key] is None or isinstance(doc[key], str) for key in ("source", "source_type", "url"))
    )
    if not good:
        raise Refused(BAD_REQUEST)
    if replaced is not None:
        if not rule_text.ID_RE.fullmatch(replaced):
            raise Refused("--replace needs a rule ID")
        doc |= {"action": "change", "rule_id": replaced}
    return doc


def read_text_file(path: str) -> str:
    try:
        return read_bytes(Path(path), BAD_TEXT_FILE).decode("utf-8-sig").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise Refused(BAD_TEXT_FILE) from exc


def rules_folder(data: dict) -> Path:
    value = setting(data)
    if absolute(value) is None:
        raise Refused(NO_FOLDER)
    return target(value)


def open_repo(folder: Path, name: str) -> tuple[Repo, bytes] | None:
    """The file on the default branch of origin, or None when the edit is made in place."""
    unreadable = "git could not read the repository that holds the folder"
    if not folder.is_dir():
        raise Refused(BAD_FILE)
    inside = any((part / ".git").exists() for part in (folder, *folder.parents))
    try:
        r = git(folder, "rev-parse", "--show-toplevel", "--show-prefix")
    except Refused:
        if inside:
            raise
        return None
    if r.returncode != 0:
        if inside:
            raise Refused(unreadable)
        return None
    top_line, _, prefix = r.stdout.decode("utf-8", errors="replace").partition("\n")
    top = Path(top_line.rstrip("\r"))
    if "origin" not in out(top, "remote", fail=unreadable).splitlines():
        return None
    unfetched = "the default branch of origin could not be fetched"
    out(top, "fetch", "--quiet", "--no-tags", "origin", fail=unfetched)
    base = default_branch(top)
    ref = f"refs/remotes/origin/{base}"
    out(top, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{base}:{ref}", fail=unfetched)
    commit = out(top, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", fail=unfetched)
    path = f"{prefix.rstrip()}{name}.md"
    missing = "the rule file is not a regular file on the default branch of origin"
    entry = out(top, "--literal-pathspecs", "ls-tree", "--full-tree", commit, "--", path, fail=missing)
    fields = entry.split("\t")[0].split()
    if len(fields) != 3 or fields[0] not in ("100644", "100755") or fields[1] != "blob":
        raise Refused(missing)
    shown = git(top, "show", fields[2])
    if shown.returncode != 0 or len(shown.stdout) > MAX_BYTES:
        raise Refused(BAD_FILE)
    return Repo(top, path, base, commit, fields[0]), shown.stdout


def default_branch(top: Path) -> str:
    """origin/HEAD, else origin/main, else origin/master. Never a local branch."""
    head = git(top, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    names = []
    if head.returncode == 0:
        names.append(head.stdout.decode("utf-8", errors="replace").strip().removeprefix("refs/remotes/origin/"))
    for name in [*names, "main", "master"]:
        if git(top, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}^{{commit}}").returncode == 0:
            return name
    raise Refused("origin has no default branch that can be found")


def note(request: dict, data: dict, today: str) -> str:
    kind, source = request["source_type"], request["source"]
    if kind is None:
        return f"yours, {today}"
    monitor = data.get("monitor")
    table = monitor.get("newsletters") if isinstance(monitor, dict) else None
    known = []
    for key in ("feeds", "people"):
        rows = table.get(key) if isinstance(table, dict) else None
        known += [row.get("name") for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    named = (source and len(source) <= 60 and source in known and rule_text._ALLOWED.fullmatch(source))
    return f"suggested, from {source if named else KINDS.get(kind, 'the web')}, {today}"


def layout(rule_id: str, text: str, note_text: str) -> list[str]:
    """The Markdown lines of one rule. No later line may read as a list item."""
    first = re.match(r".*?[.!?](?= [A-Z0-9]|$)", text).group()  # `e.g. with` does not end a sentence
    words = f"**{first}**{text[len(first):]} *({note_text})*".removeprefix("**").split(" ")
    # The ID stays with the first word, so line one always reads as a numbered rule.
    words[0] = f"- **{rule_id}. {words[0]}"
    for width in WIDTHS:
        lines = [words[0]]
        for word in words[1:]:
            if len(lines[-1]) + 1 + len(word) <= width:
                lines[-1] += f" {word}"
            else:
                lines.append(f"  {word}")
        if not any(rule_text._LIST_ITEM.match(line[2:]) for line in lines[1:]):
            return lines
    raise Refused("the rule cannot be wrapped without a line that reads as a list; reword it")


def edit(content: bytes, request: dict, text: str, note_text: str) -> tuple[str, str | None, list[str], int, bytes]:
    """The rule ID, the old lines, the new lines, the rule count and the new file."""
    try:
        whole = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Refused(BAD_FILE) from exc
    bom = BOM if whole.startswith(BOM) else ""
    body = whole.removeprefix(BOM)
    if OTHER_BREAKS.search(body):
        raise Refused("the rule file holds a line break other than LF or CRLF; fix it by hand")
    lines = body.splitlines(keepends=True)
    plain = body.splitlines()
    endings = [line[len(bare):] for line, bare in zip(lines, plain, strict=True)]
    rules = rule_text.rules_in(body)
    if not rules:
        raise Refused("the rule file has no numbered rule under ## Rules")
    if request["action"] == "add":
        rule = rules[-1]
        if any(rule_text.same_words(text, other.body) for other in rules):
            raise Refused("the file already holds this rule")
        prefix = rule_text.ID_RE.fullmatch(rule.id).group(1)
        matches = [rule_text.ID_RE.fullmatch(other.id) for other in rules]
        rule_id = f"{prefix}{1 + max(int(m.group(2)) for m in matches if m.group(1) == prefix)}"
        if not rule_text.ID_RE.fullmatch(rule_id):
            raise Refused("the file has no rule number left")
    else:
        rule_id = request["rule_id"]
        found = [other for other in rules if other.id == rule_id]
        if len(found) != 1:
            raise Refused("the file must hold the rule ID exactly once")
        rule = found[0]
        if rule_text.same_words(text, rule.body):
            raise Refused("the rule already says this")
    following = next((line for line in plain[rule.end:] if line.strip()), "")
    if following[:1] in (" ", "\t"):
        raise Refused("the rule has an indented second part; change the file by hand")

    new = layout(rule_id, text, note_text)
    newline = endings[rule.end - 1] or next((end for end in endings if end), "\n")
    # The last new line takes the old last line's ending, so a missing newline at the end stays missing.
    block = [line + newline for line in new[:-1]] + [new[-1] + endings[rule.end - 1]]
    if request["action"] == "add":
        start, old = rule.end, None
        lines[rule.end - 1] = plain[rule.end - 1] + newline
        lines[start:start] = block
        count = len(rules) + 1
    else:
        start, old = rule.start, "\n".join(plain[rule.start:rule.end])
        lines[start:rule.end] = block
        count = len(rules)
    result = "".join(lines)
    after = rule_text.rules_in(result)
    if len(after) != count or not any(r.start == start and r.end == start + len(new) and r.id == rule_id
                                      for r in after):
        raise Refused("the new rule would not read back from the file")
    encoded = (bom + result).encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise Refused("the rule file would be larger than 64 KiB")
    return rule_id, old, new, count, encoded


def build(args: argparse.Namespace) -> Plan:
    request = read_request(args.request, args.replace)
    text = request["text"] if args.text_file is None else read_text_file(args.text_file)
    data = read_config(args.config)[2]
    folder = rules_folder(data)
    if why := rule_text.problem(text):
        raise Refused(why)
    name = request["file"]
    file = folder / f"{name}.md"
    if file.is_symlink():
        raise Refused(BAD_FILE)
    found = open_repo(folder, name)
    if found is None:
        repo, content, mode = None, read_bytes(file, BAD_FILE), "in_place"
    else:
        (repo, content), mode = found, "pull_request"
    origin = "typed by the owner" if request["source_type"] is None else "came from the web"
    today = datetime.date.today().isoformat()
    rule_id, old, new, count, encoded = edit(content, request, text, note(request, data, today))
    new_text = "\n".join(new)
    signed = [mode, name, request["action"], rule_id, new_text, origin, hashlib.sha256(content).hexdigest()]
    shown = {"file": name, "action": request["action"], "rule_id": rule_id, "now": old, "new": new_text,
             "origin": origin, "source": request["source"], "url": request["url"], "rules": count, "mode": mode,
             "folder": str(folder), "approval": hashlib.sha256(json.dumps(signed).encode("utf-8")).hexdigest()}
    return Plan(shown, encoded, file, repo)


def clear_branch(repo: Repo, branch: str) -> None:
    """Remove a leftover of an earlier run. Any other local branch of this name is kept."""
    ref = f"refs/heads/{branch}"
    tip = git(repo.top, "rev-parse", "--verify", "--quiet", ref)
    if tip.returncode != 0:
        return
    refusal = "a local branch with this name exists and cannot be cleared; rename or remove it"
    mark = git(repo.top, "config", "--get", f"branch.{branch}.{MARK}")
    if mark.returncode != 0 or mark.stdout.strip() != tip.stdout.strip():
        raise Refused(refusal)
    for block in out(repo.top, "worktree", "list", "--porcelain", fail=refusal).replace("\r", "").split("\n\n"):
        lines = block.splitlines()
        if f"branch {ref}" not in lines:
            continue
        tree = Path(lines[0].removeprefix("worktree "))
        in_temp = tree.parent.parent.resolve() == Path(tempfile.gettempdir()).resolve()
        if tree.name != "tree" or not tree.parent.name.startswith(TEMP_PREFIX) or not in_temp:
            raise Refused(refusal)  # Someone checked it out.
        # Twice, because a run stopped while it made the worktree leaves it locked.
        out(repo.top, "worktree", "remove", "--force", "--force", str(tree), fail=refusal)
        with contextlib.suppress(OSError):  # Gone already, or it holds something else: leave it.
            tree.parent.rmdir()
    out(repo.top, "branch", "--quiet", "-D", branch, fail=refusal)


def commit_and_push(repo: Repo, tree: Path, branch: str, content: bytes, message: str) -> None:
    failed = "the change could not be committed; nothing was pushed"
    copy = tree / repo.path
    try:
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(content)
    except OSError as exc:
        raise Refused(failed) from exc
    # The blob is stored without filters, so the commit holds exactly the bytes that were built.
    blob = out(tree, "hash-object", "-w", "--no-filters", "--stdin", fail=failed, feed=content)
    out(tree, "update-index", "--add", "--cacheinfo", f"{repo.mode},{blob},{repo.path}", fail=failed)
    out(tree, "commit", "--quiet", "-m", message, fail=failed)
    tip = out(tree, "rev-parse", "HEAD", fail=failed)
    out(repo.top, "config", f"branch.{branch}.{MARK}", tip, fail=failed)
    # A hook may change a commit. Only the approved file and bytes are pushed.
    changed = out(tree, "diff-tree", "-r", "--name-only", "--no-renames", "-z", repo.commit, tip, fail=failed)
    stored = out(tree, "rev-parse", f"{tip}:{repo.path}", fail=failed)
    if changed.split("\0") != [repo.path, ""] or stored != blob:
        raise Refused("a hook changed the commit from what was approved; nothing was pushed")
    out(tree, "push", "--quiet", "--no-follow-tags", "origin", f"refs/heads/{branch}:refs/heads/{branch}",
        fail="the branch could not be pushed")


def push_branch(plan: Plan) -> tuple[bool, str]:
    repo, shown = plan.repo, plan.shown
    branch = f"principles/{shown['file']}-{shown['rule_id'].lower()}-{shown['approval'][:8]}"
    ref = f"refs/heads/{branch}"
    listed = out(repo.top, "ls-remote", "origin", ref, fail="the branches of origin could not be listed")
    if any(line.split("\t")[-1] == ref for line in listed.splitlines()):
        return False, branch
    clear_branch(repo, branch)
    failed = "a worktree for the change could not be made"
    temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    tree = temp / "tree"
    try:
        out(repo.top, "branch", "--no-track", branch, repo.commit, fail=failed)
        try:
            out(repo.top, "config", f"branch.{branch}.{MARK}", repo.commit, fail=failed)
            out(repo.top, "worktree", "add", "--quiet", str(tree), branch, fail=failed)
            verb = "add" if shown["action"] == "add" else "update"
            message = f"docs(principles): {verb} {shown['file']} {shown['rule_id']}"
            commit_and_push(repo, tree, branch, plan.content, message)
        finally:
            # Only the remote branch is needed. A run that is stopped before this keeps its mark.
            git(repo.top, "worktree", "remove", "--force", str(tree))
            git(repo.top, "branch", "--quiet", "-D", branch)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return True, branch


def apply(args: argparse.Namespace) -> dict:
    plan = build(args)
    shown, repo = plan.shown, plan.repo
    if args.approved != shown["approval"]:
        raise Refused(STALE)
    changed, branch = True, None
    if repo is None:
        try:
            replace(plan.file, plan.content)
        except Refused as exc:
            raise Refused("the rule file could not be written") from exc
    else:
        changed, branch = push_branch(plan)
    return {"changed": changed, "mode": shown["mode"], "file": shown["file"], "rule_id": shown["rule_id"],
            "branch": branch, "base": repo.base if repo else None, "repo": str(repo.top) if repo else None}


class Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse would repeat the argument
        raise Refused("the arguments are not valid; see --help")


def main(argv: list[str] | None = None) -> int:
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("preview", "apply"):
        p = sub.add_parser(name)
        p.add_argument("--request", required=True)
        p.add_argument("--text-file")
        p.add_argument("--replace")
        p.add_argument("--config")
        if name == "apply":
            p.add_argument("--approved", required=True)
    try:
        args = ap.parse_args(argv)
        result = build(args).shown if args.cmd == "preview" else apply(args)
    except Refused as exc:
        print(f"update-principles: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

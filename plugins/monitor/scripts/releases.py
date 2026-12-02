#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Releases collector: reports new GitHub releases for the repos on the watch list. Standard library only.

Usage:
  releases.py check [--config PATH] [--state PATH] [--out PATH]
  releases.py watch list [--config PATH]
  releases.py watch add OWNER/REPO [--config PATH]

`check` prints (or, with --out, writes) one JSON document: schema `cta.monitor.releases`, version 1. It reads
only; it never sends, notifies or schedules. The watch list is `[monitor] watch` in `CTA_CONFIG` or
`~/.config/cta/config.toml`. A repo with no state is seeded: its current releases are recorded and none reported.

Exit 0 done; 2 bad input. An error is `{"error": "<message>"}` on stderr.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

SCHEMA = "cta.monitor.releases"
VERSION = 1
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
URL_PREFIX = "https://github.com/"
API = "https://api.github.com/repos/{repo}/releases?per_page=30"
TEXT_CAP = 200
HAND_EDIT = "edit [monitor] watch by hand"


class MonitorError(Exception):
    """Bad input: reported on stderr with exit 2."""


def valid_repo(repo) -> bool:
    if not isinstance(repo, str) or not REPO.fullmatch(repo):
        return False
    return repo.split("/", 1)[1] not in (".", "..")


def clean(value, cap: int = TEXT_CAP) -> str:
    text = "" if value is None else str(value)
    return "".join(c for c in text if c.isprintable())[:cap]


def fetch(url: str) -> list[dict]:
    if not url.startswith("https://api.github.com/repos/"):
        raise ValueError("refusing a url outside api.github.com")
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "cta-monitor"})
    # build_opener keeps its default handlers, so a redirect could still reach http or ftp; only the first URL is
    # pinned to https://api.github.com by the check above.
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler)
    with opener.open(request, timeout=15) as response:
        data = json.load(response)
    if not isinstance(data, list):
        raise ValueError("unexpected reply")
    return data


def config_path(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    return Path(os.environ.get("CTA_CONFIG") or "~/.config/cta/config.toml").expanduser()


def state_path(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    base = os.environ.get("CTA_MONITOR_DIR") or "~/.local/share/cta/monitor"
    return Path(base).expanduser() / "releases.json"


def read_config(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MonitorError(f"cannot read config: {clean(exc)}") from exc


def watch_entries(path: Path) -> list:
    table = read_config(path).get("monitor", {})
    watch = table.get("watch", []) if isinstance(table, dict) else []
    if not isinstance(watch, list):
        raise MonitorError(f"[monitor] watch is not a list; {HAND_EDIT}")
    return watch


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def release_row(item: dict) -> dict:
    url = item.get("html_url")
    return {
        "tag": clean(item.get("tag_name")),
        "name": clean(item.get("name")),
        "published_at": clean(item.get("published_at")),
        "url": url if isinstance(url, str) and url.startswith(URL_PREFIX) and url.isprintable() else None,
    }


def check_repo(repo: str, state: dict) -> dict:
    """Fetch one repo. Updates `state` only on success. Returns the repo entry."""
    items = fetch(API.format(repo=repo))
    stable = [i for i in items if isinstance(i, dict) and not i.get("draft") and not i.get("prerelease")]
    ids = [i.get("id") for i in stable]
    if repo not in state:
        state[repo] = ids
        return {"repo": repo, "seeded": True, "new": [], "error": None}
    known = set(state[repo])
    new = [release_row(i) for i in stable if i.get("id") not in known]
    state[repo] = list(dict.fromkeys([*state[repo], *ids]))
    return {"repo": repo, "seeded": False, "new": new, "error": None}


def cmd_check(args) -> int:
    entries = watch_entries(config_path(args.config))
    path = state_path(args.state)
    state = load_state(path)
    repos, errors = [], []
    changed = False
    for repo in entries:
        if not valid_repo(repo):
            shown = clean(repo, 60)
            repos.append({"repo": shown, "seeded": False, "new": [], "error": "not an owner/repo entry"})
            errors.append(clean(f"{shown}: not an owner/repo entry"))
            continue
        trial = {repo: state[repo]} if repo in state else {}
        try:
            entry = check_repo(repo, trial)
        except Exception as exc:  # any fetch or parse failure leaves this repo's state alone
            message = clean(exc) or type(exc).__name__
            repos.append({"repo": repo, "seeded": False, "new": [], "error": message})
            errors.append(clean(f"{repo}: {message}"))
            continue
        state[repo] = trial[repo]
        changed = True
        repos.append(entry)
    if changed:
        save_state(path, state)
    doc = {"schema": SCHEMA, "version": VERSION, "ok": not errors, "errors": errors, "repos": repos}
    text = json.dumps(doc, indent=2)
    if args.out:
        out = Path(args.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n")
    else:
        print(text)
    return 0


def cmd_watch_list(args) -> int:
    print(json.dumps(watch_entries(config_path(args.config))))
    return 0


def _table_span(text: str) -> tuple[int, int] | None:
    start = re.search(r"^\[monitor\][ \t]*(?:#.*)?$", text, re.M)
    if not start:
        return None
    nxt = re.search(r"^\[", text[start.end():], re.M)
    return start.end(), start.end() + nxt.start() if nxt else len(text)


def _quote(repo: str) -> str:
    return json.dumps(repo)


def cmd_watch_add(args) -> int:
    repo = args.repo
    if not valid_repo(repo):
        raise MonitorError(f"not an owner/repo entry: {clean(repo, 60)!r}")
    path = config_path(args.config)
    data = read_config(path)
    text = path.read_text() if path.exists() else ""
    if "monitor" not in data:
        if re.search(r"^\s*monitor\s*[.=]", text, re.M):
            raise MonitorError(HAND_EDIT)
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        new = f"{text}{sep}[monitor]\nwatch = [{_quote(repo)}]\n"
        want = [repo]
    else:
        watch = data["monitor"].get("watch") if isinstance(data["monitor"], dict) else None
        if not isinstance(watch, list) or not all(isinstance(w, str) for w in watch):
            raise MonitorError(HAND_EDIT)
        if repo in watch:
            print(json.dumps({"watch": watch, "added": False}))
            return 0
        span = _table_span(text)
        match = span and re.search(r"^watch[ \t]*=[ \t]*\[(.*?)\]", text[span[0]:span[1]], re.M | re.S)
        if not match:
            raise MonitorError(HAND_EDIT)
        inner = match.group(1)
        if "\n" in inner:
            body = inner.rstrip()
            if body and not body.endswith(","):
                body += ","
            replacement = f"watch = [{body}\n  {_quote(repo)},\n]"
        else:
            items = [*(_quote(w) for w in watch), _quote(repo)]
            replacement = f"watch = [{', '.join(items)}]"
        lo = span[0] + match.start()
        hi = span[0] + match.end()
        new = text[:lo] + replacement + text[hi:]
        want = [*watch, repo]
    try:
        ok = tomllib.loads(new).get("monitor", {}).get("watch") == want
    except tomllib.TOMLDecodeError:
        ok = False
    if not ok:
        raise MonitorError(HAND_EDIT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    print(json.dumps({"watch": want, "added": True}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="releases.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check", help="report new releases for the watch list")
    check.add_argument("--config")
    check.add_argument("--state")
    check.add_argument("--out")
    check.set_defaults(func=cmd_check)
    watch = sub.add_parser("watch", help="show or extend the watch list")
    wsub = watch.add_subparsers(dest="watch_cmd", required=True)
    lst = wsub.add_parser("list", help="print the watch list")
    lst.add_argument("--config")
    lst.set_defaults(func=cmd_watch_list)
    add = wsub.add_parser("add", help="add OWNER/REPO to the watch list")
    add.add_argument("repo", metavar="OWNER/REPO")
    add.add_argument("--config")
    add.set_defaults(func=cmd_watch_add)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except MonitorError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

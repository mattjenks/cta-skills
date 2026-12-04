#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Picks which older CTA digests or weekly reports to move to Trash. Standard library only; never sends or deletes.

Usage:
  tidy.py query --source NAME [--config PATH]
  tidy.py pick  --source NAME --threads PATH [--config PATH]

`query` prints the mail search for one kind of CTA email. `pick` reads the saved search reply and prints the
thread ids to trash: only single-message, unstarred mail from the owner to the owner whose subject is the fixed
prefix and a date (and AM or PM for the digest), and only those older than the newest key. At most 50 ids.
Kinds: `CTA Digest`, `CTA weekly report`; any other source prints `{"tidy": false}`, as does no owner address.
The address is `[owner] email` in the CTA config (`CTA_CONFIG` or ~/.config/cta/config.toml), else
`[learn.delivery] to`. Exit 2: bad input.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path

RECIPIENT = re.compile(r"[^\s,;<>\"'()\[\]\\]+@[^\s,;<>\"'()\[\]\\]+")
THREAD_ID = re.compile(r"[A-Za-z0-9]{1,40}")
TRASH_MAX = 50
KINDS = {
    "CTA Digest": ("CTA Digest ", re.compile(r"^CTA Digest (\d{4}-\d{2}-\d{2}) (AM|PM):")),
    "CTA weekly report": ("CTA weekly report ", re.compile(r"^CTA weekly report (\d{4}-\d{2}-\d{2}):")),
}


class TidyError(Exception):
    pass


def config_path(arg: str | None) -> Path:
    return Path(arg or os.environ.get("CTA_CONFIG") or Path.home() / ".config" / "cta" / "config.toml")


def owner_address(config: Path) -> str | None:
    """`[owner] email`, else `[learn.delivery] to`; None when neither is set."""
    try:
        data = tomllib.loads(config.read_text())
    except FileNotFoundError:
        return None
    except (OSError, tomllib.TOMLDecodeError):
        raise TidyError("config is unreadable") from None
    owner = data.get("owner")
    to = owner.get("email") if isinstance(owner, dict) else None
    if to is None:
        learn = data.get("learn")
        delivery = learn.get("delivery") if isinstance(learn, dict) else None
        to = delivery.get("to") if isinstance(delivery, dict) else None
    if to is None:
        return None
    if not isinstance(to, str) or not RECIPIENT.fullmatch(to):
        raise TidyError("the owner address must be one plain email address")
    return to


def query(source: str, config: Path) -> dict:
    to, kind = owner_address(config), KINDS.get(source)
    if to is None or kind is None:
        return {"tidy": False}
    return {"tidy": True, "query": f'from:{to} to:{to} subject:"{kind[0].strip()}"'}


def _key(thread: object, owner: str, pattern: re.Pattern) -> tuple[str, int] | None:
    """The (date, half) key when the thread is a safe candidate, else None."""
    if not isinstance(thread, dict) or thread.get("messageCount") != 1:
        return None
    msgs = thread.get("messages")
    if not isinstance(msgs, list) or len(msgs) != 1 or not isinstance(msgs[0], dict):
        return None
    msg = msgs[0]
    sender, subject, to = msg.get("sender"), msg.get("subject"), msg.get("toRecipients")
    if not isinstance(sender, str) or sender.lower() != owner.lower():
        return None
    if (not isinstance(to, list) or len(to) != 1 or not isinstance(to[0], str)
            or to[0].lower() != owner.lower()):
        return None
    if msg.get("ccRecipients") or msg.get("bccRecipients"):
        return None
    if "labelIds" in msg and (not isinstance(msg["labelIds"], list) or "STARRED" in msg["labelIds"]):
        return None
    match = pattern.match(subject) if isinstance(subject, str) else None
    if not match:
        return None
    return match.group(1), 1 if match.lastindex == 2 and match.group(2) == "PM" else 0


def pick(source: str, threads_path: str, config: Path) -> dict:
    try:
        data = json.loads(Path(threads_path).read_text())
    except (OSError, ValueError):
        raise TidyError("threads file is missing or not JSON") from None
    items = data.get("threads", []) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise TidyError("threads file has the wrong shape")
    for t in items:
        tid = t.get("id") if isinstance(t, dict) else None
        if not isinstance(tid, str) or not THREAD_ID.fullmatch(tid):
            raise TidyError("a thread id is malformed")
    owner, kind = owner_address(config), KINDS.get(source)
    if owner is None or kind is None:
        return {"tidy": False}
    keyed = [(k, t["id"]) for t in items if (k := _key(t, owner, kind[1])) is not None]
    if not keyed:
        return {"tidy": True, "trash": [], "keep": []}
    newest = max(k for k, _ in keyed)
    trash = [tid for k, tid in keyed if k < newest][:TRASH_MAX]
    return {"tidy": True, "trash": trash, "keep": [tid for k, tid in keyed if k == newest]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tidy.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("query", "pick"):
        p = sub.add_parser(name)
        p.add_argument("--source", required=True)
        p.add_argument("--config")
        if name == "pick":
            p.add_argument("--threads", required=True)
    args = ap.parse_args(argv)
    try:
        config = config_path(args.config)
        out = query(args.source, config) if args.cmd == "query" else pick(args.source, args.threads, config)
    except TidyError as err:
        print(f"tidy.py: {err}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

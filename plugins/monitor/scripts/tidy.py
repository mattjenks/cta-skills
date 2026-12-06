#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Picks which older CTA digests or weekly reports to move to Trash. Standard library only; never sends or deletes.

Usage:
  tidy.py query --source NAME [--config PATH]
  tidy.py pick  --source NAME --threads PATH [--config PATH] [--today YYYY-MM-DD]

`query` prints the mail search for one kind of CTA email. `pick` reads the saved search reply and prints the
thread ids to trash: only single-message, unstarred mail from the owner to the owner whose subject is the
kind's name and a date (`CTA daily digest DATE`, `CTA weekly report DATE`, or the older formats with a
suffix after the date), and only those with a date older than the newest. A date after tomorrow (local date, or `--today`) is
never a candidate. Of several copies on the newest date, only the one with the largest Gmail id (the latest sent)
is kept; if any of them has an id that is not a Gmail id, all of them are kept. At most 50 ids. The query excludes starred mail (`-is:starred`), because the summary view's
messages carry no `labelIds`; a message whose `labelIds` is present is still refused when it is starred or not a list.
Kinds: `CTA Digest`, `CTA weekly report`; any other source prints `{"tidy": false}`, as does no owner address.
The address is `[owner] email` in the CTA config (`CTA_CONFIG` or ~/.config/cta/config.toml), else
`[learn.delivery] to`. Exit 2: bad input.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import tomllib
from pathlib import Path

RECIPIENT = re.compile(r"[^\s,;<>\"'()\[\]\\]+@[^\s,;<>\"'()\[\]\\]+")
THREAD_ID = re.compile(r"[A-Za-z0-9]{1,40}")
# A Gmail id is 16 hex digits whose high bits are the send time, so a larger id is a later message.
GMAIL_ID = re.compile(r"[0-9a-f]{16}")
TRASH_MAX = 50
# Each kind: its search words and the subject patterns (current, then legacy) that make a thread a candidate.
KINDS = {
    "CTA Digest": ("CTA digest", (re.compile(r"^CTA daily digest (\d{4}-\d{2}-\d{2})$"),
                                        re.compile(r"^CTA Digest (\d{4}-\d{2}-\d{2}) (?:AM|PM):"))),
    "CTA weekly report": ("CTA weekly report", (re.compile(r"^CTA weekly report (\d{4}-\d{2}-\d{2})$"),
                                                re.compile(r"^CTA weekly report (\d{4}-\d{2}-\d{2}):"))),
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
    return {"tidy": True, "query": f'from:{to} to:{to} -is:starred subject:({kind[0]})'}


def _key(thread: object, owner: str, patterns: tuple, latest: str) -> str | None:
    """The date key when the thread is a safe candidate (date no later than `latest`), else None."""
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
    # The summary view omits labelIds; starred mail is then excluded by the query (single-message threads only).
    if "labelIds" in msg and (not isinstance(msg["labelIds"], list) or "STARRED" in msg["labelIds"]):
        return None
    if not isinstance(subject, str):
        return None
    for pattern in patterns:
        if match := pattern.match(subject):
            return match.group(1) if match.group(1) <= latest else None
    return None


def pick(source: str, threads_path: str, config: Path, today: str | None = None) -> dict:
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
    try:
        day = datetime.date.fromisoformat(today) if today else datetime.date.today()
    except ValueError:
        raise TidyError("--today must be YYYY-MM-DD") from None
    latest = (day + datetime.timedelta(days=1)).isoformat()
    keyed = [(k, t["id"]) for t in items if (k := _key(t, owner, kind[1], latest)) is not None]
    if not keyed:
        return {"tidy": True, "trash": [], "keep": []}
    newest = max(k for k, _ in keyed)
    keep = [tid for k, tid in keyed if k == newest]
    if len(keep) > 1 and all(GMAIL_ID.fullmatch(tid) for tid in keep):
        keep = [max(keep, key=lambda tid: int(tid, 16))]
    trash = [tid for _, tid in keyed if tid not in keep][:TRASH_MAX]
    return {"tidy": True, "trash": trash, "keep": keep}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tidy.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("query", "pick"):
        p = sub.add_parser(name)
        p.add_argument("--source", required=True)
        p.add_argument("--config")
        if name == "pick":
            p.add_argument("--threads", required=True)
            p.add_argument("--today")
    args = ap.parse_args(argv)
    try:
        config = config_path(args.config)
        out = query(args.source, config) if args.cmd == "query" else pick(args.source, args.threads, config, args.today)
    except TidyError as err:
        print(f"tidy.py: {err}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

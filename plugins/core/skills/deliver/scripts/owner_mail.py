#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Prepare, record and fall back for finished content sent to the one owner address.

Usage:
  owner_mail.py prepare --subject TEXT --html PATH --md PATH --channel email [--config PATH]
  owner_mail.py record  --source NAME --result sent|fallback|skipped|swept --detail TEXT [--ref REF] [--config PATH]
  owner_mail.py notify  --source NAME --result skipped|fallback
  owner_mail.py sweep query --source NAME [--config PATH]
  owner_mail.py sweep pick  --source NAME --keep THREAD_ID --threads PATH [--config PATH]

`sweep` prints the mail search for older copies of a digest or weekly report, then picks from the search
reply which threads are safe to trash (at most 50). Other sources print `{"sweep": false}`.
The address is `[owner] email` in the CTA config, else `[learn.delivery] to`; unset prints `to: null`.
Exit 2: bad input, a malformed address, a missing file, or `skipped` recorded while an address is set.
Records go to `<CTA_DELIVERY_DIR or ~/.local/share/cta/delivery>/log.jsonl`. The script never sends mail.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

SUBJECT_CHARS = 150
DETAIL_CHARS = 200
RECIPIENT = re.compile(r"[^\s,;<>\"'()\[\]\\]+@[^\s,;<>\"'()\[\]\\]+")
SOURCE = re.compile(r"[A-Za-z0-9 ._-]{1,40}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SPACE = re.compile(r"\s+")
SWEEP_PREFIX = {"CTA Digest": "CTA Digest ", "CTA weekly report": "CTA weekly report "}
SWEEP_MAX = 50
THREAD_ID = re.compile(r"[A-Za-z0-9]{1,40}")


class MailError(Exception):
    pass


def _one_line(text: object, limit: int) -> str:
    """Control characters and whitespace runs collapsed to single spaces, then truncated."""
    out = _SPACE.sub(" ", _CONTROL.sub(" ", "" if text is None else str(text))).strip()
    return out[:limit].rstrip()


def _source(value: str) -> str:
    if not SOURCE.fullmatch(value):
        raise MailError("--source must be 1-40 characters of letters, digits, space, . _ -")
    return value


def _config_path(arg: str | None) -> Path:
    return Path(arg or os.environ.get("CTA_CONFIG") or Path.home() / ".config" / "cta" / "config.toml")


def owner_address(config: Path) -> str | None:
    """`[owner] email`, else `[learn.delivery] to`; None when neither is set."""
    try:
        data = tomllib.loads(config.read_text())
    except FileNotFoundError:
        return None
    except (OSError, tomllib.TOMLDecodeError):
        raise MailError("config is unreadable") from None
    owner = data.get("owner")
    to = owner.get("email") if isinstance(owner, dict) else None
    if to is None:
        learn = data.get("learn")
        delivery = learn.get("delivery") if isinstance(learn, dict) else None
        to = delivery.get("to") if isinstance(delivery, dict) else None
    if to is None:
        return None
    if not isinstance(to, str) or not RECIPIENT.fullmatch(to):
        raise MailError("the owner address must be one plain email address")
    return to


def prepare(subject: str, html: str, md: str, channel: str, config: Path) -> dict:
    if channel != "email":
        raise MailError("--channel must be email")
    for path in (html, md):
        if not Path(path).is_file():
            raise MailError(f"file not found: {path}")
    return {"to": owner_address(config), "subject": _one_line(subject, SUBJECT_CHARS),
            "html_path": html, "md_path": md, "channel": channel}


def delivery_dir() -> Path:
    return Path(os.environ.get("CTA_DELIVERY_DIR") or Path.home() / ".local" / "share" / "cta" / "delivery")


def record(source: str, result: str, detail: str, config: Path, ref: str | None = None) -> Path:
    if result == "skipped" and owner_address(config):
        raise MailError("cannot record skipped: an address is configured")
    if ref is not None and not SOURCE.fullmatch(ref):
        raise MailError("--ref must be 1-40 characters of letters, digits, space, . _ -")
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": source,
           "result": result, "detail": _one_line(detail, DETAIL_CHARS)}
    if ref is not None:
        row["ref"] = ref
    path = delivery_dir() / "log.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    return path


def sweep_query(source: str, config: Path) -> dict:
    to = owner_address(config)
    prefix = SWEEP_PREFIX.get(source)
    if to is None or prefix is None:
        return {"sweep": False}
    return {"sweep": True, "query": f'from:{to} to:{to} subject:"{prefix.strip()}"'}


def _safe_thread(thread: object, owner: str, prefix: str) -> bool:
    if not isinstance(thread, dict) or thread.get("messageCount") != 1:
        return False
    msgs = thread.get("messages")
    if not isinstance(msgs, list) or len(msgs) != 1 or not isinstance(msgs[0], dict):
        return False
    msg = msgs[0]
    sender, subject = msg.get("sender"), msg.get("subject")
    if not isinstance(sender, str) or sender.lower() != owner.lower():
        return False
    to = msg.get("toRecipients")
    if (not isinstance(to, list) or len(to) != 1 or not isinstance(to[0], str)
            or to[0].lower() != owner.lower()):
        return False
    if msg.get("ccRecipients") or msg.get("bccRecipients"):
        return False
    if not isinstance(subject, str) or not subject.startswith(prefix):
        return False
    if "labelIds" not in msg:
        return True
    labels = msg["labelIds"]
    return isinstance(labels, list) and "STARRED" not in labels


def sweep_pick(source: str, keep: str, threads_path: str, config: Path) -> dict:
    if not THREAD_ID.fullmatch(keep):
        raise MailError("--keep must be 1-40 letters or digits")
    try:
        data = json.loads(Path(threads_path).read_text())
    except (OSError, ValueError):
        raise MailError("threads file is missing or not JSON") from None
    items = data.get("threads", []) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise MailError("threads file has the wrong shape")
    ids = []
    for t in items:
        tid = t.get("id") if isinstance(t, dict) else None
        if not isinstance(tid, str) or not THREAD_ID.fullmatch(tid):
            raise MailError("a thread id is malformed")
        ids.append(tid)
    owner, prefix = owner_address(config), SWEEP_PREFIX.get(source)
    if owner is None or prefix is None:
        return {"sweep": False}
    if keep not in ids:
        # The search runs after the send, so the new thread must be in the reply; without it, pick nothing.
        return {"trash": [], "kept": len(items)}
    trash =[t["id"] for t in items if t["id"] != keep and _safe_thread(t, owner, prefix)][:SWEEP_MAX]
    return {"trash": trash, "kept": len(items) - len(trash)}


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def notification_args(source: str, result: str) -> list[str]:
    """The osascript argv: one of two fixed sentences; `result` only picks which."""
    if result == "skipped":
        message = f"{source} is ready but no address is configured."
    else:
        message = f"{source} is ready but was not emailed."
    return ["osascript", "-e", f'display notification "{_escape(message)}" with title "CTA"']


def _run(args: list[str]) -> None:
    subprocess.run(args, timeout=5, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def notify(source: str, result: str) -> int:
    if platform.system() != "Darwin":
        print(f"notifications need macOS; {source} is ready")
        return 0
    try:
        _run(notification_args(source, result))
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"owner_mail.py: notification failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="owner_mail.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "record", "notify"):
        p = sub.add_parser(name)
        p.add_argument("--source", required=name != "prepare")
        if name != "notify":
            p.add_argument("--config")
        if name == "prepare":
            p.add_argument("--subject", required=True)
            p.add_argument("--html", required=True)
            p.add_argument("--md", required=True)
            p.add_argument("--channel", required=True)
        elif name == "record":
            p.add_argument("--result", required=True, choices=["sent", "fallback", "skipped", "swept"])
            p.add_argument("--detail", required=True)
            p.add_argument("--ref")
        else:
            p.add_argument("--result", required=True, choices=["skipped", "fallback"])
    p = sub.add_parser("sweep")
    p.add_argument("action", choices=["query", "pick"])
    p.add_argument("--source", required=True)
    p.add_argument("--config")
    p.add_argument("--keep")
    p.add_argument("--threads")
    args = ap.parse_args(argv)
    try:
        if args.source is not None:
            _source(args.source)
        if args.cmd == "sweep":
            if args.action == "query":
                print(json.dumps(sweep_query(args.source, _config_path(args.config))))
            else:
                if not args.keep or not args.threads:
                    raise MailError("sweep pick needs --keep and --threads")
                print(json.dumps(sweep_pick(args.source, args.keep, args.threads, _config_path(args.config))))
            return 0
        if args.cmd == "prepare":
            print(json.dumps(prepare(args.subject, args.html, args.md, args.channel,
                                     _config_path(args.config))))
        elif args.cmd == "record":
            print(record(args.source, args.result, args.detail, _config_path(args.config), args.ref))
        else:
            return notify(args.source, args.result)
    except MailError as err:
        print(f"owner_mail.py: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

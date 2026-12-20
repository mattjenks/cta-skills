#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Newsletter reader: turns newsletter mail into candidate items for triage. Standard library only.

Usage:
  newsletters.py config [--config PATH]
  newsletters.py query [--config PATH]
  newsletters.py extract --run DIR --file BODY --meta META [--config PATH]
  newsletters.py dedupe --run DIR [--config PATH]

`config` prints the `[monitor.newsletters]` settings, or `{"enabled": false}`. `query` prints the Gmail search
for the configured senders. `extract` reads one mail body and its META json (message_id, thread_id, from,
subject, received), keeps the items whose link is on a configured domain, and appends them to
DIR/newsletters/items.jsonl. `dedupe` merges repeats into DIR/newsletters/candidates.json and writes
batch-<n>.json files of 20 for triage. It reads and writes files only; it never fetches a link. A click-tracking
link is decoded from its own text and never opened.

Exit 0 done; 2 bad input. An error is `{"error": "<message>"}` on stderr.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
SENDER_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+$")
LABEL_RE = re.compile(r"^[A-Za-z0-9/_-]{1,100}$")
TRACKING_HOST_RE = re.compile(r"^[a-z0-9]+\.click\.(convertkit-mail|kit-mail)\d*\.com$")
B64_RE = re.compile(r"^[A-Za-z0-9_=-]+$")
LINK_LINE_RE = re.compile(r"^<(https?://\S+)>$")
HEADING_RE = re.compile(r"^(.*\S) \( (https?://\S+) \)$")
RULE_RE = re.compile(r"^-{2,}$")
LINK_MARKUP_RE = re.compile(r"\(\s*https?://\S+\s*\)")
DEFAULT_LABEL = "cta/newsletters/processed"
DEFAULT_MAX_ITEMS = 5
BATCH_SIZE = 20
BLURB_CAP = 300
MAX_BODY_BYTES = 1024 * 1024
DROP_CUES = ("thanks to", "sponsor", "membership", "course", "subscribe", "last chance")
SENDER_RULES: dict[str, dict] = {
    "email.towardsdatascience.com": {
        "name": "Towards Data Science",
        "item_style": "title_then_link",
        "stop_markers": ["Your learning corner", "Also From the IMG Family"],
    },
    "dailydoseofds.com": {
        "name": "Daily Dose of Data Science",
        "item_style": "heading_with_link",
        "stop_markers": ["THAT'S A WRAP"],
    },
}


class MonitorError(Exception):
    """Bad input: reported on stderr with exit 2."""


def clean(value, cap: int = 200) -> str:
    text = "" if value is None else str(value)
    return "".join(c for c in text if c.isprintable())[:cap]


def config_path(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    return Path(os.environ.get("CTA_CONFIG") or "~/.config/cta/config.toml").expanduser()


def read_config(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MonitorError(f"cannot read config: {clean(exc)}") from exc


def string_list(table: dict, key: str, check, what: str) -> list[str]:
    values = table.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise MonitorError(f"[monitor.newsletters] {key} must be a list of strings")
    out = [v.strip().lower() for v in values]
    for value in out:
        if not check(value):
            raise MonitorError(f"[monitor.newsletters] {key}: {what}: {clean(value)}")
    return out


def load_settings(config_path: Path) -> dict:
    monitor = read_config(config_path).get("monitor", {})
    table = monitor.get("newsletters") if isinstance(monitor, dict) else None
    if not isinstance(table, dict) or table.get("enabled") is False:
        return {"enabled": False}
    senders = string_list(table, "senders", lambda s: bool(SENDER_RE.match(s)), "not an email address")
    if not senders:
        raise MonitorError("[monitor.newsletters] senders is empty")
    domains = string_list(table, "domains", lambda d: bool(DOMAIN_RE.match(d)),
                          "a bare domain such as example.com")
    max_items = table.get("max_items", DEFAULT_MAX_ITEMS)
    if isinstance(max_items, bool) or not isinstance(max_items, int) or not 1 <= max_items <= 10:
        raise MonitorError("[monitor.newsletters] max_items must be a whole number from 1 to 10")
    label = table.get("label", DEFAULT_LABEL)
    if not isinstance(label, str) or not LABEL_RE.match(label):
        raise MonitorError("[monitor.newsletters] label is not a valid label name")
    repos = table.get("repos", [])
    if not isinstance(repos, list) or not all(isinstance(r, str) for r in repos):
        raise MonitorError("[monitor.newsletters] repos must be a list of strings")
    return {"enabled": True, "senders": senders, "domains": domains, "label": label,
            "max_items": max_items, "repos": repos}


def run_dir(arg: str) -> Path:
    path = Path(arg).expanduser() / "newsletters"
    path.mkdir(parents=True, exist_ok=True)
    return path


def host_allowed(host: str | None, domains: list[str]) -> bool:
    """Display rule: a configured domain or any subdomain of it."""
    if not host:
        return False
    host = host.lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def item_host_allowed(host: str | None, domains: list[str]) -> bool:
    """Item rule: a configured domain or its www. form, nothing else."""
    if not host:
        return False
    return host.lower() in {x for d in domains for x in (d, "www." + d)}


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not k.lower().startswith("utm_")])
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def plain_https(url: str) -> bool:
    """True for an https URL with a host, no userinfo and no port."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc
            and ":" not in parts.netloc)


def decode_tracking(url: str) -> str | None:
    """Decode a kit click-tracking link from its last path segment. Never fetches."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if not parts.hostname or not TRACKING_HOST_RE.match(parts.hostname.lower()):
        return None
    segment = parts.path.rsplit("/", 1)[-1]
    if not segment or not B64_RE.match(segment):
        return None
    try:
        text = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    return text if plain_https(text) else None


def resolve(url: str) -> str | None:
    """The real target of a mail link: decoded when it is a tracking link, else itself."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    if TRACKING_HOST_RE.match(host):
        return decode_tracking(url)
    return url


def has_cue(text: str) -> bool:
    lower = text.lower()
    return any(cue in lower for cue in DROP_CUES)


def make_blurb(lines: list[str]) -> str:
    kept = []
    for line in lines:
        if has_cue(line):
            break
        kept.append(line)
    text = LINK_MARKUP_RE.sub("", " ".join(kept))
    text = " ".join(text.replace("→", " ").split())
    return "".join(c for c in text if c.isprintable())[:BLURB_CAP].strip()


def stop_index(lines: list[str], markers: list[str]) -> int:
    for n, line in enumerate(lines):
        stripped = line.strip().lower()
        if any(stripped.startswith(m.lower()) for m in markers):
            return n
    return len(lines)


def split_title_then_link(lines: list[str]) -> list[tuple[str, str, str]]:
    found = []
    for n in range(len(lines) - 1):
        title = lines[n].strip()
        link = LINK_LINE_RE.match(lines[n + 1].strip())
        if not title or title.startswith("<") or not link:
            continue
        rest = [x.strip() for x in lines[n + 2:n + 8] if x.strip()]
        if rest and rest[0].lower().startswith("by "):
            found.append((title, link.group(1), make_blurb(rest[:1])))
    return found


def split_heading_with_link(lines: list[str]) -> list[tuple[str, str, str]]:
    found = []
    for n in range(1, len(lines) - 1):
        heading = HEADING_RE.match(lines[n].strip())
        if not heading or not RULE_RE.match(lines[n - 1].strip()) or not RULE_RE.match(lines[n + 1].strip()):
            continue
        block = []
        for k in range(n + 2, len(lines)):
            if RULE_RE.match(lines[k].strip()):
                if block and block[-1].strip():
                    block.pop()  # the section label that sits above its underline
                break
            block.append(lines[k])
        found.append((heading.group(1), heading.group(2), make_blurb([x.strip() for x in block if x.strip()])))
    return found


def split_generic(lines: list[str]) -> list[tuple[str, str, str]]:
    found = []
    for n in range(len(lines) - 1):
        title = lines[n].strip()
        link = LINK_LINE_RE.match(lines[n + 1].strip())
        if title and not title.startswith("<") and link:
            following = [x.strip() for x in lines[n + 2:n + 5] if x.strip() and not x.strip().startswith("<")]
            found.append((title, link.group(1), make_blurb(following[:1])))
    return found


def sender_domain(sender: str) -> str:
    match = re.search(r"<([^<>]+)>", sender)
    address = (match.group(1) if match else sender).strip().lower()
    return address.rsplit("@", 1)[-1]


def sender_address(sender: str) -> str:
    match = re.search(r"<([^<>]+)>", sender)
    return (match.group(1) if match else sender).strip().lower()


def rule_for(domain: str) -> dict | None:
    for key, rule in SENDER_RULES.items():
        if domain == key or domain.endswith("." + key):
            return rule
    return None


def extract_items(text: str, domain: str, domains: list[str]) -> list[dict]:
    rule = rule_for(domain)
    lines = text.splitlines()
    if rule:
        lines = lines[:stop_index(lines, rule["stop_markers"])]
        splitter = {"title_then_link": split_title_then_link,
                    "heading_with_link": split_heading_with_link}[rule["item_style"]]
        source = rule["name"]
    else:
        splitter, source = split_generic, domain
    items, seen = [], set()
    for title, raw, blurb in splitter(lines):
        target = resolve(raw)
        if not target or not plain_https(target) or has_cue(title):
            continue
        url = canonical_url(target)
        if not item_host_allowed(urlsplit(url).hostname, domains):
            continue
        item_id = hashlib.sha256(url.encode()).hexdigest()[:12]
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({"id": item_id, "url": url, "title": clean(title, 300), "blurb": blurb, "source": source})
    return items


def read_json_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def write_json_lines(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def read_meta(path: Path) -> dict:
    try:
        meta = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise MonitorError(f"cannot read meta: {clean(exc)}") from exc
    if not isinstance(meta, dict):
        raise MonitorError("meta is not a json object")
    message_id = meta.get("message_id")
    if not isinstance(message_id, str) or not MESSAGE_ID_RE.match(message_id):
        raise MonitorError("meta message_id is not valid")
    out = {"message_id": message_id}
    for key in ("thread_id", "from", "subject", "received"):
        value = meta.get(key, "")
        if not isinstance(value, str):
            raise MonitorError(f"meta {key} is not text")
        out[key] = "".join(c for c in value if c.isprintable())[:500]
    return out


def cmd_config(args) -> int:
    print(json.dumps(load_settings(config_path(args.config))))
    return 0


def cmd_query(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    senders = " ".join(f"from:{s}" for s in settings["senders"])
    print(json.dumps({"query": "in:inbox {" + senders + "}"}))
    return 0


def cmd_extract(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    meta = read_meta(Path(args.meta))
    if sender_address(meta["from"]) not in settings["senders"]:
        raise MonitorError("sender is not configured")
    body = Path(args.file)
    try:
        if body.stat().st_size > MAX_BODY_BYTES:
            raise MonitorError("mail body is over 1 MB")
        text = body.read_text(errors="replace")
    except OSError as exc:
        raise MonitorError(f"cannot read body: {clean(exc)}") from exc
    items = extract_items(text, sender_domain(meta["from"]), settings["domains"])
    out = run_dir(args.run)
    mid = meta["message_id"]
    messages = [m for m in read_json_lines(out / "messages.jsonl") if m.get("message_id") != mid]
    old = [i for i in read_json_lines(out / "items.jsonl") if i.get("message_id") != mid]
    write_json_lines(out / "messages.jsonl", messages + [meta])
    write_json_lines(out / "items.jsonl", old + [{**i, "message_id": mid, "received": meta["received"]}
                                                 for i in items])
    print(json.dumps({"message_id": mid, "items": len(items)}))
    return 0


def normalize_subject(subject: str) -> str:
    text = " ".join(subject.lower().split())
    while True:
        stripped = re.sub(r"^(re|fwd):\s*", "", text)
        if stripped == text:
            return text
        text = stripped


def parse_received(value) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def later_twin_ids(messages: list[dict]) -> set[str]:
    """Message ids that repeat an earlier issue: same sender domain and subject, within 24 hours of it."""
    firsts: dict[tuple[str, str], list[datetime]] = {}
    later = set()
    keyed = [(parse_received(m.get("received")), m) for m in messages]
    for when, msg in sorted((k for k in keyed if k[0]), key=lambda k: k[0]):
        key = (sender_domain(str(msg.get("from", ""))), normalize_subject(str(msg.get("subject", ""))))
        if any(when - first <= timedelta(hours=24) for first in firsts.get(key, [])):
            later.add(msg.get("message_id"))
        else:
            firsts.setdefault(key, []).append(when)
    return later


def cmd_dedupe(args) -> int:
    load_settings(config_path(args.config))
    out = run_dir(args.run)
    twins = later_twin_ids(read_json_lines(out / "messages.jsonl"))
    rows = sorted((r for r in read_json_lines(out / "items.jsonl") if r.get("message_id") not in twins),
                  key=lambda r: str(r.get("received", "")))
    seen, candidates = set(), []
    for row in rows:
        item_id = row.get("id")
        if item_id in seen:
            continue
        seen.add(item_id)
        candidates.append({k: row.get(k, "") for k in ("id", "url", "title", "blurb", "source")})
    path = out / "candidates.json"
    path.write_text(json.dumps({"candidates": candidates}, indent=2) + "\n")
    batches = []
    for n, start in enumerate(range(0, len(candidates), BATCH_SIZE), 1):
        batch = out / f"batch-{n}.json"
        batch.write_text(json.dumps({"candidates": candidates[start:start + BATCH_SIZE]}, indent=2) + "\n")
        batches.append(str(batch))
    print(json.dumps({"candidates_path": str(path), "batches": batches}))
    return 0


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise MonitorError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonParser(prog="newsletters.py")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonParser)
    for name, func in (("config", cmd_config), ("query", cmd_query), ("extract", cmd_extract),
                       ("dedupe", cmd_dedupe)):
        p = sub.add_parser(name)
        p.add_argument("--config")
        if name in ("extract", "dedupe"):
            p.add_argument("--run", required=True)
        if name == "extract":
            p.add_argument("--file", required=True)
            p.add_argument("--meta", required=True)
        p.set_defaults(func=func)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        return args.func(args)
    except MonitorError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

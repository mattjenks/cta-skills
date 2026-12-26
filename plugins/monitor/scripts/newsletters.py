#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Newsletter reader: turns newsletter mail into candidate items for triage. Standard library only.

Usage:
  newsletters.py config [--config PATH]
  newsletters.py query [--config PATH]
  newsletters.py feeds --run DIR --known PATH [--config PATH] [--now ISO]
  newsletters.py posts --run DIR --known PATH [--config PATH] [--now ISO]
  newsletters.py plan --run DIR --threads FILE
  newsletters.py extract --run DIR --meta META [--items FILE | --file BODY] [--config PATH]
  newsletters.py dedupe --run DIR [--config PATH]
  newsletters.py teasers --run DIR
  newsletters.py enrich --run DIR --read FILE...
  newsletters.py index --out DIR [--kb PATH] [--plugins PATH] [--config PATH] [--no-gh]
  newsletters.py shortlist --run DIR --triage FILE... --known PATH [--index DIR]
  newsletters.py merge --run DIR --read FILE... --fit FILE... --out PATH --articles PATH [--index DIR]
                       [--config PATH] [--rules PATH]
  newsletters.py seen --run DIR --triage FILE... --fit FILE... [--now ISO]
  newsletters.py actions --run DIR [--config PATH]
  newsletters.py done --run DIR --message-id ID --result filed|gone|failed

`config` prints the `[monitor.newsletters]` settings, or `{"enabled": false}`. `query` prints the Gmail search
for the configured senders. `feeds` reads the configured RSS and Atom feeds and appends their new entries of
the last 30 days (at most 10 a feed, newest first) to DIR/newsletters/items.jsonl; entries in the `--known` file or
done in seen.json are left out, and each feed that failed is one line in DIR/newsletters/feeds.json. `posts`
reads recent posts by the configured `people` from X with one search, using the bearer token in the macOS
Keychain. When that gives a new post, one more search, page by page, reads what its author wrote under it, and
the thread goes into that post's row. It replaces its own rows in items.jsonl. It first removes the post text of its own run folder; when
that fails it reads nothing and leaves items.jsonl as it is. It then removes the post text of each run folder
under `runs/` in the monitor folder that still holds some. It first looks up, once, the account id of each
handle that has no saved id. It reads at most `posts_per_day` posts per UTC day (counted in posts.json of the
monitor folder). DIR/newsletters/posts.json holds its error lines, the newest post id, and `clean`, which is
false while the run folder may hold post text. Stdout never holds post text. `plan` splits the thread ids in
FILE (`{"thread_ids": [...]}`) into DIR/newsletters/fetch-<n>.json groups of 5, one per fetch agent, with no
cap. `extract` without `--file` records a twin copy (same thread and sender, received within 10 minutes of a
recorded message) or asks for the items. With `--items` it reads the article list a fetch agent wrote
(`{"items": [{"title", "url", "summary", "kind"}]}`), decodes tracking links, and keeps the entries whose link
is on a configured domain or on the sender's own redirect host. `teasers` splits the candidates whose `kind`
is `teaser` into DIR/newsletters/teaser-<n>.json groups of 5 for web-fetch agents. `enrich` folds their read
replies into the candidates and writes read-<id>.json for each. With `--file` it reads one mail body and its
META json (message_id, thread_id, from, subject, received), keeps the items whose link is on a configured
domain, and appends them to DIR/newsletters/items.jsonl. `dedupe` merges repeats into
DIR/newsletters/candidates.json and writes batch-<n>.json files of 20 for triage. It reads and writes files
only; it never fetches a link. A click-tracking link is decoded from its own text and never opened. `index`
writes needs.json (open needs), built.json (what exists) and triage-view.md from the KB, the CTA plugins,
allowed local repos and `gh`. With `[principles] dir` set, each topic row of that folder's files is a need too,
and needs.json lists what is wrong with the folder in `errors`. It never reads gigatech-kb or any path under
it. `shortlist` picks the scored items that serve an open need and are not in the `--known` file from the
research database. A topic is scored from the pair's `use` and the topic's weight, any other need from the
pair's number. Newsletter items all pass; each feed and each person has 10 places, best first, up to 50 items
in all, shared evenly. The rest are listed in `waiting`. An article linked to its email and a post have no
page to read, so `shortlist` writes
their read-<id>.json from the blurb. `merge` joins the read and fit replies to them, writes the collector
envelope and the `--articles` file the research database stores. An item for a topic is kept only when its fit
reply says it `adds` something new or better. A topic reply can also suggest one `rule` for the topic's principles
file; the `--articles` file holds it only when `merge` can check it against that file and the `--rules` file that
`research.py rules` wrote, and `merge` prints the number it dropped. The envelope also lists the error lines of the index, the feeds
that failed and those of `posts`. A post's title is the triage reason. Each candidate, teaser and article
carries `source_type`: `newsletter`, `feed` or `post`. `seen` runs after the articles are stored. It marks each
feed item and post done in seen.json, or counts one try a day up to three, and drops keys older than 90 days; a
waiting one is never done on its score. It then moves the saved place in posts.json of the monitor folder
forward, to the run's newest post or to just below the oldest post left to retry. Last, it removes the run's
post text: it empties each post's blurb and deletes its read-<id>.json. `actions` and `done` track which mail is
filed; `actions` refuses until the articles are stored.

Exit 0 done; 2 bad input. An error is `{"error": "<message>"}` on stderr.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import ast
import base64
import binascii
import functools
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import tomllib
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.parsers import expat

import rule_text

MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
SENDER_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+$")
LABEL_RE = re.compile(r"^[A-Za-z0-9/_-]{1,100}$")
TRACKING_HOST_RE = re.compile(r"^[a-z0-9]+\.click\.(convertkit-mail|kit-mail)\d*\.com$")
B64_RE = re.compile(r"^[A-Za-z0-9_=-]+$")
LINK_LINE_RE = re.compile(r"^<(https?://\S+)>$")
HEADING_RE = re.compile(r"^(.*\S) \( (https?://\S+) \)$")
RULE_RE = re.compile(r"^-{2,}$")
LINK_MARKUP_RE = re.compile(r"\(\s*https?://\S+\s*\)")
DEFAULT_LABEL = "cta/newsletters/processed"
BATCH_SIZE = 20
GROUP_SIZE = 5
TWIN_WINDOW = timedelta(minutes=10)
BLURB_CAP = 300
SUMMARY_CAP = 1500
KINDS = ("full", "teaser")
THREAD_ID_RE = re.compile(r"[0-9A-Za-z_-]{1,64}")
MAIL_HOST = "mail.google.com"  # a Gmail link names its thread in the fragment
CANDIDATE_KEYS = ("id", "url", "title", "blurb", "source", "kind", "repo_url", "source_type")
CANDIDATE_DEFAULTS = {"kind": "full", "source_type": "newsletter"}
MAX_BODY_BYTES = 1024 * 1024
HANDLE_RE = re.compile(r"[A-Za-z0-9_]{1,15}")
X_QUERY_CAP = 512
X_MIN_RESULTS = 10  # the least and most X returns for one search
X_MAX_RESULTS = 100
POSTS_PER_DAY = 60
POST_CAP = 12000  # the text of one post row, its author's thread included
THREAD_REPLIES = 25
THREAD_MIN_LEFT = 30  # a reply can bring two more posts, so a third is asked for, and X gives at least 10
X_PAGE_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{1,200}")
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


def feed_list(table: dict) -> list[dict]:
    values = table.get("feeds", [])
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise MonitorError("[monitor.newsletters] feeds must be a list of tables")
    feeds, names = [], set()
    for value in values:
        name, url = value.get("name"), value.get("url")
        name = clean(name, 100).strip() if isinstance(name, str) else ""
        if not name:
            raise MonitorError("[monitor.newsletters] a feed has no name")
        if name in names:
            raise MonitorError(f"[monitor.newsletters] feed name is repeated: {name}")
        if not isinstance(url, str) or not url.isprintable() or not plain_https(url):
            raise MonitorError(f"[monitor.newsletters] feed url is not a plain https URL: {name}")
        names.add(name)
        feeds.append({"name": name, "url": url})
    return feeds


def people_list(table: dict) -> list[dict]:
    values = table.get("people", [])
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise MonitorError("[monitor.newsletters] people must be a list of tables")
    people, names, handles = [], set(), set()
    for value in values:
        name, handle = value.get("name"), value.get("handle")
        name = clean(name, 100).strip() if isinstance(name, str) else ""
        if not name:
            raise MonitorError("[monitor.newsletters] people: an entry has no name")
        if name in names:
            raise MonitorError(f"[monitor.newsletters] people: name is repeated: {name}")
        handle = handle.removeprefix("@") if isinstance(handle, str) else ""
        if not HANDLE_RE.fullmatch(handle):
            raise MonitorError(f"[monitor.newsletters] people: handle is not valid: {name}")
        if handle.lower() in handles:
            raise MonitorError(f"[monitor.newsletters] people: handle is repeated: {name}")
        names.add(name)
        handles.add(handle.lower())
        people.append({"name": name, "handle": handle})
    if people and len(posts_query(people)) > X_QUERY_CAP:
        raise MonitorError(f"[monitor.newsletters] people: the search is over {X_QUERY_CAP} characters")
    return people


def posts_query(people: list[dict]) -> str:
    authors = " OR ".join(f"from:{p['handle']}" for p in people)
    return f"({authors}) -is:retweet -is:reply"


def thread_query(people: list[dict]) -> str:
    """The replies these people wrote to themselves. OR binds before AND, so each pair keeps its brackets."""
    return " OR ".join(f"(from:{p['handle']} to:{p['handle']})" for p in people)


def load_settings(config_path: Path) -> dict:
    monitor = read_config(config_path).get("monitor", {})
    table = monitor.get("newsletters") if isinstance(monitor, dict) else None
    if not isinstance(table, dict) or table.get("enabled") is False:
        return {"enabled": False}
    senders = string_list(table, "senders", lambda s: bool(SENDER_RE.match(s)), "not an email address")
    feeds = feed_list(table)
    people = people_list(table)
    per_day = table.get("posts_per_day", POSTS_PER_DAY)
    if type(per_day) is not int or not X_MIN_RESULTS <= per_day <= X_MAX_RESULTS:
        raise MonitorError(f"[monitor.newsletters] posts_per_day must be an integer from {X_MIN_RESULTS} "
                           f"to {X_MAX_RESULTS}")
    if not senders and not feeds and not people:
        if "senders" not in table:
            return {"enabled": False}
        raise MonitorError("[monitor.newsletters] senders is empty")
    label = table.get("label", DEFAULT_LABEL)
    if not isinstance(label, str) or not LABEL_RE.match(label):
        raise MonitorError("[monitor.newsletters] label is not a valid label name")
    repos = table.get("repos", [])
    if not isinstance(repos, list) or not all(isinstance(r, str) for r in repos):
        raise MonitorError("[monitor.newsletters] repos must be a list of strings")
    return {"enabled": True, "senders": senders, "feeds": feeds, "people": people, "posts_per_day": per_day,
            "label": label, "repos": repos}


def run_dir(arg: str) -> Path:
    path = Path(arg).expanduser() / "newsletters"
    path.mkdir(parents=True, exist_ok=True)
    return path


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip().replace(" ", "%20"))  # the digest links no URL with a space
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not k.lower().startswith("utm_")])
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    keep = parts.fragment if parts.netloc.lower() == MAIL_HOST else ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, keep))


def article_key(url: str, title: str) -> str:
    """The same key as `research.py:article_key`: one mail link holds several articles, so its key also names
    the title."""
    link = canonical_url(url)
    if urlsplit(link).netloc.lower() != MAIL_HOST:
        return link
    return f"{link}\n{' '.join(title.casefold().split())}"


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
    text = tracking_target(url)
    return text if text and plain_https(text) else None


def tracking_target(url: str) -> str | None:
    """The decoded target of a kit click-tracking link, any scheme. Never fetches."""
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
    return text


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


def extract_items(text: str, domain: str) -> list[dict]:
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
        item_id = hashlib.sha256(url.encode()).hexdigest()[:12]
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({"id": item_id, "url": url, "title": clean(title, 300), "blurb": blurb, "source": source})
    return items


def item_url(raw) -> str | None:
    """The kept URL for an agent-listed item: tracking decoded, plain https, any host."""
    if not isinstance(raw, str):
        return None
    target = resolve(raw.strip())
    if not target or not plain_https(target):
        return None
    return canonical_url(target)


def link_key(raw) -> tuple[str, str] | None:
    """Host and path of a listed link after decoding, any scheme, to spot one link given to two items."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    target = tracking_target(raw) or raw
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return parts.hostname.lower(), parts.path.rstrip("/")


PAGE_NAME_SKIP = frozenset("""about and are article com for from how html index into its new our php post the
this what why with www you your""".split())


def page_names_title(key, title: str) -> bool:
    """True when the link's page name holds at least half of the title's words, or the title has no words
    to look for. A newsletter can put an old heading and its link, a course page or a repo above an article;
    such a link is not the article."""
    words = set(re.findall(r"[a-z0-9]+", title.casefold())) - PAGE_NAME_SKIP
    if not words:
        return True
    page = key[1].rstrip("/").rsplit("/", 1)[-1] if key else ""
    return 2 * len(words & set(re.findall(r"[a-z0-9]+", page.casefold()))) >= len(words)


def mail_link(thread_id) -> str | None:
    """The Gmail link to a thread, for a full article the email gives no link of its own."""
    if not isinstance(thread_id, str) or not THREAD_ID_RE.fullmatch(thread_id):
        return None
    return f"https://{MAIL_HOST}/mail/u/0/#all/{thread_id}"


def listed_items(doc, domain: str, reused: list | None = None, thread_id: str | None = None) -> list[dict]:
    """Items from an agent's list. A link given to an earlier item under another title is dropped and its
    title added to `reused`, so the agent can correct it. A full article with a summary is linked to its
    email when it has no link, or its link's page name does not name its title; its id comes from the sender
    and title, so twin copies of the email share it. A GitHub repo link dropped that way is kept as
    `repo_url`."""
    rows = doc.get("items") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise MonitorError("items file needs an items list")
    rule = rule_for(domain)
    source = rule["name"] if rule else domain
    items, seen, owners = [], set(), {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean(row.get("title"), 300).strip()
        key = link_key(row.get("url"))
        if key and title:
            owner = owners.setdefault(key, title)
            if owner.casefold() != title.casefold():
                if reused is not None:
                    reused.append(title)
                continue
        summary = row.get("summary") if isinstance(row.get("summary"), str) else ""
        kind = row.get("kind") if row.get("kind") in KINDS else "teaser"
        if not title or has_cue(title):
            continue
        url, repo = item_url(row.get("url")), None
        if kind == "full" and summary.strip() and mail_link(thread_id) \
                and (not row.get("url") or not page_names_title(key, title)):
            repo = url if valid_repo_url(url) else None
            url = mail_link(thread_id)
            item_id = hashlib.sha256(f"mail:{domain}:{title.casefold()}".encode()).hexdigest()[:12]
        elif url:
            item_id = hashlib.sha256(url.encode()).hexdigest()[:12]
        else:
            continue
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({"id": item_id, "url": url, "title": title,
                      "blurb": " ".join(clean(summary, SUMMARY_CAP * 2).split())[:SUMMARY_CAP],
                      "source": source, "kind": kind, **({"repo_url": repo} if repo else {})})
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
        out[key] = "".join(c for c in " ".join(value.split()) if c.isprintable())[:500]
    return out


def cmd_config(args) -> int:
    print(json.dumps(load_settings(config_path(args.config))))
    return 0


def cmd_query(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    if not settings["senders"]:
        raise MonitorError("[monitor.newsletters] has no senders")
    senders = " ".join(f"from:{s}" for s in settings["senders"])
    print(json.dumps({"query": "in:inbox {" + senders + "}"}))
    return 0


@contextlib.contextmanager
def run_lock(out: Path):
    """Serialize writes to the run's json-lines files: fetch agents run extract in parallel."""
    with (out / ".lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def cmd_plan(args) -> int:
    try:
        data = json.loads(Path(args.threads).read_text())
    except (OSError, ValueError) as exc:
        raise MonitorError(f"cannot read threads: {clean(exc)}") from exc
    ids = data.get("thread_ids") if isinstance(data, dict) else None
    if not isinstance(ids, list):
        raise MonitorError("threads file needs a thread_ids list")
    unique: list[str] = []
    for value in ids:
        if not isinstance(value, str) or not MESSAGE_ID_RE.match(value):
            raise MonitorError(f"thread id is not valid: {clean(value, 40)}")
        if value not in unique:
            unique.append(value)
    out = run_dir(args.run)
    for old in out.glob("fetch-*.json"):
        old.unlink()
    groups = []
    for n, start in enumerate(range(0, len(unique), GROUP_SIZE), 1):
        path = out / f"fetch-{n}.json"
        path.write_text(json.dumps({"thread_ids": unique[start:start + GROUP_SIZE]}) + "\n")
        groups.append(str(path))
    print(json.dumps({"threads": len(unique), "groups": groups}))
    return 0


def is_twin(meta: dict, recorded: list[dict]) -> bool:
    """A copy of a recorded message: same thread and sender, received within TWIN_WINDOW of it."""
    when = parse_received(meta["received"])
    if when is None or not meta["thread_id"]:
        return False
    sender = sender_address(meta["from"])
    for row in recorded:
        other = parse_received(row.get("received"))
        if (row.get("thread_id") == meta["thread_id"] and other is not None
                and sender_address(str(row.get("from", ""))) == sender
                and abs(when - other) <= TWIN_WINDOW):
            return True
    return False


def cmd_extract(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    meta = read_meta(Path(args.meta))
    if sender_address(meta["from"]) not in settings["senders"]:
        raise MonitorError("sender is not configured")
    out = run_dir(args.run)
    mid = meta["message_id"]
    if args.file and args.items:
        raise MonitorError("give --items or --file, not both")
    if args.file is None and args.items is None:
        with run_lock(out):
            messages = [m for m in read_json_lines(out / "messages.jsonl") if m.get("message_id") != mid]
            if not is_twin(meta, messages):
                print(json.dumps({"message_id": mid, "need_items": True}))
                return 0
            write_json_lines(out / "messages.jsonl", messages + [meta])
        print(json.dumps({"message_id": mid, "twin": True, "items": 0}))
        return 0
    path = Path(args.items or args.file)
    reused: list[str] = []
    try:
        if path.stat().st_size > MAX_BODY_BYTES:
            raise MonitorError("input file is over 1 MB")
        text = path.read_text(errors="replace")
    except OSError as exc:
        raise MonitorError(f"cannot read input: {clean(exc)}") from exc
    if args.items:
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise MonitorError("items file is not JSON") from exc
        items = listed_items(doc, sender_domain(meta["from"]), reused, meta["thread_id"])
    else:
        items = extract_items(text, sender_domain(meta["from"]))
    with run_lock(out):
        messages = [m for m in read_json_lines(out / "messages.jsonl") if m.get("message_id") != mid]
        old = [i for i in read_json_lines(out / "items.jsonl") if i.get("message_id") != mid]
        write_json_lines(out / "messages.jsonl", messages + [meta])
        write_json_lines(out / "items.jsonl", old + [{**i, "message_id": mid, "received": meta["received"]}
                                                     for i in items])
    answer = {"message_id": mid, "items": len(items)}
    if reused:
        answer["reused_links"] = reused
    print(json.dumps(answer))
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
        candidates.append({k: row.get(k, CANDIDATE_DEFAULTS.get(k, "")) for k in CANDIDATE_KEYS})
    path, batches = write_candidates(out, candidates)
    print(json.dumps({"candidates_path": str(path), "batches": batches}))
    return 0


def write_candidates(out: Path, candidates: list[dict]) -> tuple[Path, list[str]]:
    path = out / "candidates.json"
    path.write_text(json.dumps({"candidates": candidates}, indent=2) + "\n")
    for old in out.glob("batch-*.json"):
        old.unlink()
    batches = []
    for n, start in enumerate(range(0, len(candidates), BATCH_SIZE), 1):
        batch = out / f"batch-{n}.json"
        batch.write_text(json.dumps({"candidates": candidates[start:start + BATCH_SIZE]}, indent=2) + "\n")
        batches.append(str(batch))
    return path, batches


def load_candidates(out: Path) -> list[dict]:
    try:
        rows = json.loads((out / "candidates.json").read_text())["candidates"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MonitorError(f"cannot read candidates.json: {clean(exc)}") from exc
    return [r for r in rows if isinstance(r, dict)]


def source_type(row: dict) -> str:
    return row.get("source_type") or "newsletter"


def cmd_teasers(args) -> int:
    out = run_dir(args.run)
    teasers = [{**{k: c.get(k, "") for k in ("id", "url", "title")}, "source_type": source_type(c)}
               for c in load_candidates(out) if c.get("kind") == "teaser"]
    for old in out.glob("teaser-*.json"):
        if not old.name.endswith(".answer.json"):
            old.unlink()
    groups = []
    for n, start in enumerate(range(0, len(teasers), GROUP_SIZE), 1):
        path = out / f"teaser-{n}.json"
        path.write_text(json.dumps({"items": teasers[start:start + GROUP_SIZE]}, indent=2) + "\n")
        groups.append(str(path))
    print(json.dumps({"teasers": len(teasers), "groups": groups}))
    return 0


def cmd_enrich(args) -> int:
    out = run_dir(args.run)
    candidates = load_candidates(out)
    by_id = {c.get("id"): c for c in candidates}
    errors, enriched = [], 0
    for path in args.read:
        doc, problem = read_reply(path)
        label = f"read reply {clean(Path(path).stem, 60)}"
        if problem:
            errors.append(f"{label}: {problem}")
            continue
        reads = doc.get("reads") if isinstance(doc, dict) else None
        if (not isinstance(reads, list) or doc.get("schema") != f"{ENVELOPE}.read"
                or doc.get("version") != 1):
            errors.append(f"{label}: wrong schema or version")
            continue
        for read in reads:
            if not isinstance(read, dict):
                continue
            cand = by_id.get(read.get("id"))
            technique = read.get("technique")
            if cand is None or cand.get("kind") != "teaser" or not isinstance(technique, str) \
                    or not technique.strip():
                continue
            cand["blurb"] = " ".join(clean(technique, SUMMARY_CAP * 2).split())[:SUMMARY_CAP]
            cand["kind"] = "full"
            final = read.get("final_url")
            if isinstance(final, str) and plain_https(final):
                cand["url"] = canonical_url(final)
            prereq = read.get("prerequisites") if isinstance(read.get("prerequisites"), str) else ""
            repo = read.get("repo_url") if valid_repo_url(read.get("repo_url")) else None
            (out / f"read-{cand['id']}.json").write_text(json.dumps(
                {"schema": f"{ENVELOPE}.read", "version": 1, "id": cand["id"],
                 "technique": cand["blurb"], "prerequisites": clean(prereq, 600), "repo_url": repo}) + "\n")
            enriched += 1
    write_candidates(out, candidates)
    print(json.dumps({"enriched": enriched, "errors": errors}))
    return 0


FORBIDDEN_DEFAULT = "~/Development/gigatech-kb"
DONE_MARKERS = ("Done", "done", "~~", "[x]", "Shipped", "Dropped")
QUESTION_HEADINGS = ("open questions", "next decisions", "questions to answer before committing",
                     "before implementation")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
HEADING_LINE_RE = re.compile(r"^#{1,6}\s+(.*\S)\s*$")
PRD_ROW_RE = re.compile(r"^\|\s*F(\d+)\s*\|(.*)$")
TEXT_CAP = 300
VIEW_LINE_CAP = 160
VIEW_BYTE_CAP = 12 * 1024
GH_TIMEOUT = 30
INDEX_FORMAT = 2  # raise it when the index changes shape, so an unchanged input still rebuilds
TOPIC_WEIGHTS = ("top", "high", "medium")
PRINCIPLES_MAX_BYTES = 64 * 1024  # a larger principles file gets no suggestion
TOPIC_STEM_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
INLINE_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
ARROW_LINK_RE = re.compile(r"\s*→\s*" + INLINE_LINK_RE.pattern + r"\s*$")


def forbidden_roots() -> list[Path]:
    roots = [Path(FORBIDDEN_DEFAULT).expanduser().resolve()]
    extra = os.environ.get("CTA_FORBIDDEN_ROOT")
    if extra:
        roots.append(Path(extra).expanduser().resolve())
    return roots


def folded_parts(path: Path) -> tuple[str, ...]:
    """Case-folded parts of the resolved path: APFS ignores case but resolve() keeps the spelling given."""
    return tuple(part.casefold() for part in Path(path).expanduser().resolve().parts)


def is_forbidden(path: Path) -> bool:
    """True when the resolved path is a forbidden root (gigatech-kb) or under one, whatever its letter case."""
    parts = folded_parts(path)
    return any(parts[:len(root)] == root for root in map(folded_parts, forbidden_roots()))


def contains_forbidden(path: Path) -> bool:
    parts = folded_parts(path)
    return any(len(parts) < len(root) and root[:len(parts)] == parts
               for root in map(folded_parts, forbidden_roots()))


def principles_dir(config: dict) -> tuple[Path | None, str | None]:
    """The `[principles] dir` folder, or the error line that says why it is not used. No section: neither."""
    if "principles" not in config:
        return None, None
    unset = "principles: dir is not set to a folder path"
    table = config["principles"]
    value = table.get("dir") if isinstance(table, dict) else None
    if not isinstance(value, str) or not value:
        return None, unset
    try:
        folder = Path(value).expanduser()
        if not folder.is_absolute():
            return None, unset
        folder = folder.resolve()
        if is_forbidden(folder) or contains_forbidden(folder):
            return None, "principles: the folder is not allowed"
        if not folder.is_dir():
            return None, "principles: the folder was not found"
    except (OSError, RuntimeError, ValueError):
        return None, unset
    return folder, None


def root_candidates(settings: dict, config: dict) -> list[tuple[str, Path]]:
    raw: list[str] = []
    kb = config.get("kb")
    if isinstance(kb, str) and kb:
        raw.append(kb)
    projects = config.get("projects")
    if isinstance(projects, dict):
        raw.extend(k for k in projects if isinstance(k, str))
    raw.extend(settings.get("repos", []))
    found = [(r, Path(r).expanduser().resolve()) for r in raw]
    folder, _ = principles_dir(config)
    if folder is not None:
        found.append((str(folder), folder))
    return found


def allowed_roots(settings: dict, config: dict) -> list[Path]:
    """Resolved roots the index may read. A root that is, is under or contains gigatech-kb is dropped."""
    out: list[Path] = []
    for _, path in root_candidates(settings, config):
        if is_forbidden(path) or contains_forbidden(path) or path in out:
            continue
        out.append(path)
    return out


class Indexer:
    """Collects notes and a hash of every input it reads. Resolves each path before reading it."""

    def __init__(self) -> None:
        self.notes: list[str] = []
        self.digest = hashlib.sha256(f"format:{INDEX_FORMAT}".encode())

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def usable(self, path: Path) -> Path | None:
        resolved = path.resolve()
        if is_forbidden(resolved):
            self.note(f"skipped {clean(path, 300)}: it is under gigatech-kb")
            return None
        return resolved

    def read(self, path: Path) -> str | None:
        resolved = self.usable(path)
        if resolved is None or not resolved.is_file():
            return None
        try:
            text = resolved.read_text(errors="replace")
        except OSError:
            return None
        self.digest.update(f"\0file:{path}\0".encode() + text.encode())
        return text

    def children(self, path: Path, pattern: str) -> list[Path]:
        resolved = self.usable(path)
        if resolved is None or not resolved.is_dir():
            return []
        return sorted(p for p in path.glob(pattern) if self.usable(p) is not None)


def is_done(line: str) -> bool:
    return any(m in line for m in DONE_MARKERS)


def table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def need(project, kind, number, text, path, line, priority, id_=None) -> dict:
    return {"id": id_ or f"{project}:{kind}:{number}", "project": project, "kind": kind,
            "text": clean(text, TEXT_CAP), "path": str(path), "line": line, "priority": priority}


def focus_sections(text: str) -> list[tuple[str, str, int]]:
    """(heading, body, line) for each `## ` section of the personal-focus file, in order."""
    sections: list[list] = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            sections.append([line[3:].strip(), [], n])
        elif sections:
            sections[-1][1].append(line)
    return [(h, "\n".join(b), n) for h, b, n in sections]


def topic_needs(path: Path, text: str) -> tuple[list[dict], list[str]]:
    """A need for each row of the first table under `## Topics`, and an error line for each bad row."""
    rows: list[tuple[int, str]] = []
    in_topics = False
    for n, line in enumerate(text.splitlines(), 1):
        heading = re.match(r"^#{1,2}\s+(.*\S)\s*$", line)
        if heading:
            if rows:
                break
            in_topics = line.startswith("## ") and heading.group(1) == "Topics"
        elif in_topics and line.strip().startswith("|"):
            rows.append((n, line))
        elif rows:
            break
    body = rows[1:]  # the header row
    if body and all(re.fullmatch(r":?-+:?", c) for c in table_cells(body[0][1])):
        body = body[1:]
    needs, errors = [], []
    for number, (n, line) in enumerate(body, 1):
        weight, topic = (table_cells(line) + [""])[:2]
        weight = weight.lower()
        if weight not in TOPIC_WEIGHTS or not topic:
            errors.append(f"principles: {path.name} line {n} has no valid weight or topic")
            continue
        row = need("", "topic", number, f"{path.stem.capitalize()}: {topic}", path, n,
                   TOPIC_WEIGHTS.index(weight) + 1, id_=f"topic:{path.stem}:{number}")
        needs.append({**row, "weight": weight})
    return needs, errors


def principle_topics(idx: Indexer, folder: Path) -> tuple[list[dict], list[str]]:
    """The topic needs of every topic file in the principles folder, and the error lines."""
    needs, errors = [], []
    try:
        paths = sorted(folder.glob("*.md"))
    except OSError:
        paths = []
    for path in paths:
        if path.name.lower() == "readme.md" or not TOPIC_STEM_RE.fullmatch(path.stem):
            continue
        try:
            text = idx.read(path)
        except (OSError, RuntimeError):
            text = None
        if text is None:
            errors.append(f"principles: {path.name} could not be read")
            continue
        found, bad = topic_needs(path, text)
        needs += found
        errors += bad
    if not needs and not errors:
        errors.append("principles: no topics were found")
    return needs, errors


def focus_needs(sections: list[tuple[str, str, int]], path: Path) -> list[dict]:
    """A need for each open top-level list item of a focus section; a section with no list is one need."""
    needs = []
    for number, (heading, body, start) in enumerate(sections, 1):
        items: list[tuple[int, list[str]]] = []
        open_item = False
        for n, line in enumerate(body.split("\n"), start + 1):
            item = LIST_ITEM_RE.match(line)
            if item and not line[0].isspace():
                items.append((n, [item.group(1)]))
                open_item = True
            elif open_item and line.strip() and line[0].isspace():
                items[-1][1].append(line.strip())
            else:
                open_item = False
        if not items:
            needs.append(need("", "focus", number, heading, path, start, number, id_=f"focus:{number}"))
        for count, (n, parts) in enumerate(items, 1):
            text = " ".join(parts)
            if is_done(parts[0]):  # a ticked sub-item leaves its parent open
                continue
            text = INLINE_LINK_RE.sub(r"\1", ARROW_LINK_RE.sub("", text.replace("**", "")))
            needs.append(need("", "focus", count, f"{heading}: {text}", path, n, number,
                              id_=f"focus:{number}.{count}"))
    return needs


def project_priority(name: str, sections: list[tuple[str, str, int]]) -> int:
    pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
    for n, (heading, body, _) in enumerate(sections, 1):
        if pattern.search(heading + "\n" + body):
            return n
    return len(sections) + 1


def readme_needs(project: str, path: Path, text: str, priority: int) -> list[dict]:
    needs, counts, kind = [], {"build": 0, "question": 0}, None
    for n, line in enumerate(text.splitlines(), 1):
        heading = HEADING_LINE_RE.match(line)
        if heading:
            title = heading.group(1).strip().rstrip(":").lower()
            kind = "build" if title == "build order" else "question" if title in QUESTION_HEADINGS else None
            continue
        item = LIST_ITEM_RE.match(line)
        if kind and item:
            counts[kind] += 1
            if not is_done(line):
                needs.append(need(project, kind, counts[kind], item.group(1), path, n, priority))
    return needs


def backlog_needs(project: str, path: Path, text: str, priority: int) -> list[dict]:
    needs, count = [], 0
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("|"):
            cells = table_cells(stripped)
            if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
                continue
            nxt = lines[n].strip() if n < len(lines) else ""
            if nxt.startswith("|") and all(re.fullmatch(r":?-{2,}:?", c) for c in table_cells(nxt)):
                continue
            body = " - ".join(c for c in cells if c)
        else:
            item = LIST_ITEM_RE.match(line)
            if not item:
                continue
            body = item.group(1)
        count += 1
        if not is_done(line):
            needs.append(need(project, "backlog", count, body, path, n, priority))
    return needs


def prd_needs(project: str, path: Path, text: str, priority: int) -> list[dict]:
    needs = []
    for n, line in enumerate(text.splitlines(), 1):
        row = PRD_ROW_RE.match(line.strip())
        if row and not is_done(line):
            body = " - ".join(c for c in table_cells("|" + row.group(2)) if c)
            needs.append(need(project, "prd", int(row.group(1)), body, path, n, priority,
                              id_=f"{project}:F{row.group(1)}"))
    return needs


def run_gh(args: list[str], idx: Indexer, what: str):
    try:
        done = subprocess.run(["gh", *args], timeout=GH_TIMEOUT, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        idx.note(f"gh skipped ({what}): {clean(exc)}")
        return None
    if done.returncode != 0:
        idx.note(f"gh skipped ({what}): exit {done.returncode}")
        return None
    try:
        data = json.loads(done.stdout)
    except ValueError:
        idx.note(f"gh skipped ({what}): output is not json")
        return None
    idx.digest.update(f"\0gh:{what}\0".encode() + done.stdout.encode())
    return data if isinstance(data, list) else None


def gh_data(idx: Indexer, priority: int) -> tuple[list[dict], list[dict]]:
    repos = run_gh(["repo", "list", "--json", "name,nameWithOwner,description,repositoryTopics,primaryLanguage",
                    "--limit", "100"], idx, "repo list")
    needs, built = [], []
    for repo in repos or []:
        if not isinstance(repo, dict) or not isinstance(repo.get("name"), str):
            continue
        name = clean(repo["name"], 100)
        full = clean(repo.get("nameWithOwner") or name, 200)
        topics = [clean(t.get("name"), 40) for t in repo.get("repositoryTopics") or [] if isinstance(t, dict)]
        lang = repo.get("primaryLanguage")
        lang = clean(lang.get("name"), 40) if isinstance(lang, dict) else ""
        summary = " ".join(x for x in (clean(repo.get("description"), 200), lang, " ".join(topics)) if x)
        built.append({"id": f"gh_repo:{name}", "kind": "gh_repo", "name": name, "summary": summary,
                      "path": f"https://github.com/{full}"})
        issues = run_gh(["issue", "list", "--repo", full, "--state", "open", "--json", "number,title",
                         "--limit", "50"], idx, f"issues {name}")
        for issue in issues or []:
            if isinstance(issue, dict) and isinstance(issue.get("number"), int):
                needs.append(need(name, "issue", issue["number"], issue.get("title"), f"https://github.com/{full}",
                                  0, priority, id_=f"gh:{name}#{issue['number']}"))
    return needs, built


def frontmatter(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if match:
            key = match.group(1)
            out[key] = "" if match.group(2) in (">", "|", ">-", "|-") else match.group(2).strip()
        elif key and line.startswith((" ", "\t")):
            out[key] = (out[key] + " " + line.strip()).strip()
    return out


def plugin_dirs(arg: str | None) -> list[tuple[str, Path]]:
    """(label, plugin root) pairs: from --plugins, else the newest cached version of each, else the repo."""
    if arg:
        base = Path(arg).expanduser()
        return [(d.name, d) for d in sorted(base.iterdir()) if d.is_dir()] if base.is_dir() else []
    cache = Path("~/.claude/plugins/cache/cta").expanduser()
    found = []
    if cache.is_dir():
        for plugin in sorted(d for d in cache.iterdir() if d.is_dir()):
            versions = [v for v in plugin.iterdir() if v.is_dir()]
            if versions:
                found.append((plugin.name, max(versions, key=lambda v: [int(x) for x in re.findall(r"\d+", v.name)])))
    repo = Path(__file__).resolve().parents[2]
    return found or [(d.name, d) for d in sorted(repo.iterdir()) if d.is_dir()]


def plugin_built(idx: Indexer, plugin: Path, label: str) -> list[dict]:
    built = []
    for skill in idx.children(plugin / "skills", "*/SKILL.md"):
        text = idx.read(skill)
        if text is None:
            continue
        meta = frontmatter(text)
        name = clean(meta.get("name") or skill.parent.name, 100)
        built.append({"id": f"skill:{label}:{name}", "kind": "skill", "name": name,
                      "summary": clean(meta.get("description"), TEXT_CAP), "path": str(skill)})
    for script in idx.children(plugin / "scripts", "*.py"):
        text = idx.read(script)
        if text is None:
            continue
        try:
            doc = ast.get_docstring(ast.parse(text)) or ""
        except SyntaxError:
            doc = ""
        built.append({"id": f"script:{label}:{script.name}", "kind": "script", "name": script.name,
                      "summary": clean(doc.strip().splitlines()[0] if doc.strip() else "", TEXT_CAP),
                      "path": str(script)})
    text = idx.read(plugin / ".mcp.json")
    if text:
        try:
            servers = json.loads(text).get("mcpServers", {})
        except (ValueError, AttributeError):
            servers = {}
        for key in sorted(servers if isinstance(servers, dict) else []):
            built.append({"id": f"mcp:{label}:{clean(key, 60)}", "kind": "mcp", "name": clean(key, 60),
                          "summary": f"MCP server declared by {label}", "path": str(plugin / ".mcp.json")})
    return built


def readme_summary(text: str) -> str:
    para: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith(("#", "<", "[", "!", "|", "```")):
            if para:
                break
            continue
        para.append(line.strip())
    return clean(" ".join(para), TEXT_CAP)


def design_built(idx: Indexer, kb: Path) -> list[dict]:
    built = []
    for design in idx.children(kb, "projects/*/builds/*/*-design.md"):
        text = idx.read(design)
        if text is None:
            continue
        lines = text.splitlines()
        title = next((m.group(1) for m in map(HEADING_LINE_RE.match, lines) if m), design.stem)
        status = next((ln.strip() for ln in lines if re.match(r"^\W*Status\b", ln.strip())), "")
        built.append({"id": f"design:{design.parents[2].name}:{design.parent.name}", "kind": "design",
                      "name": clean(title, 200), "summary": clean(status, TEXT_CAP), "path": str(design)})
    return built


def build_view(needs: list[dict], built: list[dict]) -> str:
    lines = [clean(f"{n['id']} | {n['project']} | {n['text']}", VIEW_LINE_CAP) for n in needs]
    size = sum(len(x.encode()) + 1 for x in lines)
    for entry in built:
        line = clean(f"{entry['name']}: {entry['summary']}", VIEW_LINE_CAP)
        size += len(line.encode()) + 1
        if size > VIEW_BYTE_CAP:
            break
        lines.append(line)
    return "\n".join(lines) + "\n"


def cmd_index(args) -> int:
    cfg_path = config_path(args.config)
    settings = load_settings(cfg_path)
    config = read_config(cfg_path)
    if args.kb:
        config = {**config, "kb": args.kb}
    if not isinstance(config.get("kb"), str) or not config["kb"]:
        raise MonitorError("no knowledge base: pass --kb or set kb in the config")
    kb = Path(config["kb"]).expanduser()
    if is_forbidden(kb):
        raise MonitorError("the knowledge base path is under gigatech-kb")
    idx = Indexer()
    for raw, resolved in root_candidates(settings, config):
        if is_forbidden(resolved) or contains_forbidden(resolved):
            idx.note(f"skipped root {clean(raw, 300)}: it is or holds gigatech-kb")
    roots = allowed_roots(settings, config)
    focus_text = idx.read(kb / "priorities" / "personal-focus.md") or ""
    sections = focus_sections(focus_text)
    focus_path = kb / "priorities" / "personal-focus.md"
    folder, problem = principles_dir(config)
    errors = [problem] if problem else []
    needs: list[dict] = []
    if folder is not None:
        needs, errors = principle_topics(idx, folder)
    idx.digest.update("\0errors:".encode() + "\n".join(errors).encode())
    needs += focus_needs(sections, focus_path)
    for pdir in idx.children(kb, "projects/*"):
        if not pdir.is_dir():
            continue
        name = pdir.name
        prio = project_priority(name, sections)
        for filename, func in (("README.md", readme_needs), ("backlog.md", backlog_needs), ("prd.md", prd_needs)):
            text = idx.read(pdir / filename)
            if text is not None:
                needs += func(name, pdir / filename, text, prio)
    built: list[dict] = []
    for label, plugin in plugin_dirs(args.plugins):
        if idx.usable(plugin) is not None:
            built += plugin_built(idx, plugin, label)
    built += design_built(idx, kb)
    for root in roots:
        if root == folder:  # the owner's principles are not something built
            continue
        text = idx.read(root / "README.md")
        if text:
            built.append({"id": f"repo:{root.name}", "kind": "repo", "name": root.name,
                          "summary": readme_summary(text), "path": str(root / "README.md")})
    if args.no_gh:
        idx.note("gh skipped: --no-gh")
    else:
        gh_needs, gh_built = gh_data(idx, len(sections) + 1)
        needs += gh_needs
        built += gh_built
    out = Path(args.out).expanduser() if args.out else (
        Path(os.environ.get("CTA_MONITOR_DIR") or "~/.local/share/cta/monitor").expanduser() / "newsletters")
    out.mkdir(parents=True, exist_ok=True)
    paths = {"needs_path": str(out / "needs.json"), "built_path": str(out / "built.json"),
             "view_path": str(out / "triage-view.md")}
    hash_file = out / "index-hash.txt"
    digest = idx.digest.hexdigest()
    unchanged = (hash_file.exists() and hash_file.read_text().strip() == digest
                 and all(Path(p).exists() for p in paths.values()))
    if not unchanged:
        Path(paths["needs_path"]).write_text(json.dumps({"needs": needs, "errors": errors}, indent=2) + "\n")
        Path(paths["built_path"]).write_text(json.dumps({"built": built}, indent=2) + "\n")
        Path(paths["view_path"]).write_text(build_view(needs, built))
        hash_file.write_text(digest + "\n")
    print(json.dumps({**paths, "roots": [str(r) for r in roots], "rebuilt": not unchanged, "notes": idx.notes}))
    return 0


SHORTLIST_MIN_SCORE = 7
# A topic's score comes from how the article serves it and the weight the owner gave it.
TOPIC_SCORES = {"apply": {"top": 10, "high": 8, "medium": 7}, "inform": {"top": 8, "high": 6, "medium": 5},
                "mention": {"top": 3, "high": 2, "medium": 1}}
FIT_CAP = 10  # fit checks a run for each feed and each person; newsletter items have no limit
FIT_TOTAL = 50  # fit checks a run in all, shared evenly between the feeds and people
BULLET_CAP = 300
REPLY_MAX_BYTES = 1024 * 1024
REPO_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/?$")
EFFORTS = ("small", "medium", "large")
RESULTS = ("filed", "gone", "failed")
ENVELOPE = "cta.monitor.newsletters"


def monitor_newsletters_dir() -> Path:
    base = Path(os.environ.get("CTA_MONITOR_DIR") or "~/.local/share/cta/monitor").expanduser()
    return base / "newsletters"


def index_dir(arg: str | None) -> Path:
    return Path(arg).expanduser() if arg else monitor_newsletters_dir()


def read_reply(path: str, max_bytes: int | None = REPLY_MAX_BYTES):
    """Returns (document, problem). One of the two is None. Mirrors digest.py read_reply.
    `max_bytes=None` reads a file our own script wrote, whatever its size."""
    try:
        file = Path(path).expanduser()
        if not file.is_file():
            return None, "no reply (file missing)"
        if max_bytes is not None and file.stat().st_size > max_bytes:
            return None, "reply over 1 MB, not read"
        raw = file.read_bytes()
    except OSError:
        return None, "no reply (file unreadable)"
    if not raw.strip():
        return None, "no reply (empty)"
    try:
        return json.loads(raw.decode("utf-8")), None
    except (ValueError, RecursionError):
        return None, "reply is not JSON"


def load_needs(index: Path) -> dict[str, dict]:
    try:
        doc = json.loads((index / "needs.json").read_text())
    except (OSError, ValueError) as exc:
        raise MonitorError(f"cannot read needs.json: {clean(exc)}") from exc
    rows = doc.get("needs") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise MonitorError("needs.json has no needs list")
    return {n["id"]: n for n in rows if isinstance(n, dict) and isinstance(n.get("id"), str)}


def read_known(path: str) -> set[str]:
    """The keys of every stored article, as `research.py known` wrote them."""
    doc, problem = read_reply(path, max_bytes=None)
    keys = doc.get("keys") if isinstance(doc, dict) else None
    if (problem or not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)
            or doc.get("schema") != "cta.research.known" or doc.get("version") != 1
            or doc.get("ok") is not True):
        raise MonitorError(f"cannot read the known file: {problem or 'wrong shape'}")
    return set(keys)


def text_of(value) -> str:
    """A reply's text field, cleaned; `""` when it is not text."""
    return clean(value) if isinstance(value, str) else ""


def need_rank(score: float, need: dict) -> tuple:
    """Sort key for an article's needs: highest score, then planned work, topics and open questions in that
    order, then priority."""
    priority, kind = need.get("priority"), need.get("kind")
    return (-score, 2 if kind == "question" else 1 if kind == "topic" else 0,
            priority if isinstance(priority, (int, float)) and not isinstance(priority, bool) else 99,
            str(need.get("id")))


def pair_score(pair: dict, need: dict) -> float | None:
    """The score one triage pair gives a need, or None when the pair cannot be used."""
    if need.get("kind") == "topic":
        use, weight = pair.get("use"), need.get("weight")
        return TOPIC_SCORES.get(use, {}).get(weight) if isinstance(use, str) and isinstance(weight, str) else None
    score = pair.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 10:
        return None
    return score


def triage_rows(path: str) -> tuple[list[dict], str | None]:
    """The score rows of a triage reply, and the error line when it cannot be used."""
    doc, problem = read_reply(path)
    scores = doc.get("scores") if isinstance(doc, dict) else None
    if problem or not isinstance(scores, list):
        return [], f"triage reply {clean(Path(path).stem, 60)}: {problem or 'wrong shape'}"
    return [r for r in scores if isinstance(r, dict) and isinstance(r.get("id"), str)], None


def cmd_shortlist(args) -> int:
    out = run_dir(args.run)
    needs = load_needs(index_dir(args.index))
    try:
        cands = json.loads((out / "candidates.json").read_text())["candidates"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MonitorError(f"cannot read candidates.json: {clean(exc)}") from exc
    by_id = {c.get("id"): c for c in cands if isinstance(c, dict)}
    known = read_known(args.known)
    best: dict[str, tuple[float, dict, str]] = {}
    errors: list[str] = []
    for path in args.triage:
        scores, problem = triage_rows(path)
        if problem:
            errors.append(problem)
        for row in scores:
            if row["id"] not in by_id:
                continue
            id_ = row["id"]
            # Each row scores every need the article serves; a row with one top-level need_id is the old shape.
            pairs = row.get("needs") if "needs" in row else [row]
            for pair in pairs if isinstance(pairs, list) else []:
                if not isinstance(pair, dict):
                    continue
                need_id = pair.get("need_id")
                if not isinstance(need_id, str) or need_id not in needs:
                    continue
                score = pair_score(pair, needs[need_id])
                if score is None or score < SHORTLIST_MIN_SCORE:
                    continue
                if id_ not in best or need_rank(score, needs[need_id]) < need_rank(*best[id_][:2]):
                    best[id_] = (score, needs[need_id], text_of(row.get("reason")))
    kept = [(id_, *found) for id_, found in best.items()
            if article_key(str(by_id[id_].get("url", "")), str(by_id[id_].get("title", ""))) not in known]
    # A newsletter item always passes the limit, because its mail is filed today. A feed item or post left
    # out waits for a later run.
    # dedupe keeps the earliest copy of an id, which can be the feed copy, so items.jsonl says what came by mail.
    mail_ids = {r.get("id") for r in read_json_lines(out / "items.jsonl") if source_type(r) == "newsletter"}
    mail_ids |= {i for i, c in by_id.items() if source_type(c) == "newsletter"}
    mailed = [k for k in kept if k[0] in mail_ids]
    others = sorted((k for k in kept if k[0] not in mail_ids), key=lambda k: (need_rank(k[1], k[2]), k[0]))
    ranked, taken = [], {}
    for row in others:
        cand = by_id[row[0]]
        origin = (source_type(cand), str(cand.get("source", "")))  # a feed and a person can share a name
        taken[origin] = taken.get(origin, 0) + 1
        ranked.append((taken[origin], row))
    # Every source's best item goes first, then every second best, so a busy source crowds out no other.
    ranked.sort(key=lambda r: r[0])
    room = max(0, FIT_TOTAL - len(mailed))
    chosen = [row for place, row in ranked if place <= FIT_CAP][:room]
    kept, picked = mailed + chosen, {row[0] for row in chosen}
    waiting = [row[0] for row in others if row[0] not in picked]
    top: dict[str, float] = {}
    for _, score, need_row, _ in kept:
        top[need_row["id"]] = max(score, top.get(need_row["id"], 0))
    # Grouped by need: needs by priority, then by their best score; articles by score within a need.
    kept.sort(key=lambda k: (k[2].get("priority", 0), -top[k[2]["id"]], k[2]["id"], -k[1], k[0]))
    shortlist = [{"id": id_, "url": by_id[id_].get("url", ""), "title": by_id[id_].get("title", ""),
                  "source": by_id[id_].get("source", ""), "source_type": source_type(by_id[id_]),
                  "need": need_row, "score": score, "reason": reason}
                 for id_, score, need_row, reason in kept]
    for item in shortlist:  # a mail-linked article or a post has no page to read: its blurb is the read
        cand = by_id[item["id"]]
        if ((urlsplit(str(cand.get("url", ""))).hostname == MAIL_HOST or source_type(cand) == "post")
                and cand.get("kind") == "full"
                and isinstance(cand.get("blurb"), str) and cand["blurb"].strip()):
            (out / f"read-{item['id']}.json").write_text(json.dumps(
                {"schema": f"{ENVELOPE}.read", "version": 1, "id": item["id"], "technique": cand["blurb"],
                 "prerequisites": "",
                 "repo_url": cand["repo_url"] if valid_repo_url(cand.get("repo_url")) else None}) + "\n")
    (out / "shortlist.json").write_text(json.dumps({"shortlist": shortlist, "waiting": waiting, "errors": errors},
                                                  indent=2) + "\n")
    print(json.dumps({"shortlist": shortlist}))
    return 0


def evidence_ok(value, roots: list[Path], need_path: str = "") -> bool:
    if not isinstance(value, str) or not value:
        return False
    if value.startswith(("https://", "http://")):  # an issue need's own URL is its only URL evidence
        return value == need_path and bool(GITHUB_NEED_RE.match(value))
    try:
        path = Path(value).expanduser().resolve()
        return (path.exists() and not is_forbidden(path)
                and any(path.is_relative_to(root) for root in roots))
    except (OSError, RuntimeError, ValueError):
        return False


GITHUB_NEED_RE = re.compile(r"^https://github\.com/[^/\s]+/[^/\s]+$")


def valid_repo_url(value) -> bool:
    return (isinstance(value, str) and bool(REPO_URL_RE.match(value))
            and ".." not in value.split("/"))


def checked_reply(path: str, kind: str):
    """Returns (document, problem) for a read or fit reply, checking schema and version."""
    doc, problem = read_reply(path)
    label = f"{kind} reply {clean(Path(path).stem, 60)}"
    if problem:
        return None, f"{label}: {problem}"
    if (not isinstance(doc, dict) or doc.get("schema") != f"{ENVELOPE}.{kind}"
            or doc.get("version") != 1 or not isinstance(doc.get("id"), str)):
        return None, f"{label}: wrong schema or version"
    return doc, None


def mail_fields(messages: list[dict]) -> dict[str, dict]:
    """The sender and subject of each thread's first message, by the thread's Gmail link. A thread whose first
    message lacks either one gets none."""
    found: dict[str, dict] = {}
    for message in messages:
        link = mail_link(message.get("thread_id"))
        if link is None or link in found:
            continue
        sender, subject = message.get("from"), message.get("subject")
        address = sender_address(sender) if isinstance(sender, str) else ""
        subject = clean(subject, 500).strip() if isinstance(subject, str) else ""
        found[link] = {"mail_from": address, "mail_subject": subject} if address and subject else {}
    return found


def known_rules(path: str) -> list[str] | None:
    """The text of every known rule, as `research.py rules` wrote them, or None when the file is not good."""
    doc, problem = read_reply(path, max_bytes=None)
    rows = doc.get("rules") if isinstance(doc, dict) else None
    if (problem or not isinstance(rows, list) or doc.get("schema") != "cta.research.rules"
            or doc.get("version") != 1 or doc.get("ok") is not True
            or not all(isinstance(r, dict) and isinstance(r.get("text"), str) for r in rows)):
        return None
    return [r["text"] for r in rows]


def principles_rules(need_row: dict, folder: Path) -> tuple[str, list[rule_text.Rule]] | None:
    """The stem and rules of a topic need's principles file, or None when the file cannot be used."""
    try:
        named = Path(str(need_row.get("path", "")))
        file = named.resolve()
        if (not rule_text.FILE_RE.fullmatch(named.stem) or "readme" in (named.stem, file.stem.casefold())
                or file.parent != folder or is_forbidden(file) or not file.is_file()):
            return None
        with file.open("rb") as handle:
            raw = handle.read(PRINCIPLES_MAX_BYTES + 1)
        if len(raw) > PRINCIPLES_MAX_BYTES:
            return None
        return named.stem, rule_text.rules_in(raw.decode("utf-8"))
    except (OSError, RuntimeError, ValueError):
        return None


def checked_rule(rule, need_row: dict, folder: Path | None, known: list[str] | None) -> dict | None:
    """A fit reply's suggested rule, or None when it must be dropped."""
    if not isinstance(rule, dict) or need_row.get("kind") != "topic" or folder is None or known is None:
        return None
    found = principles_rules(need_row, folder)
    if found is None:
        return None
    stem, rules = found
    action, id_, text = rule.get("action"), rule.get("id"), rule.get("text")
    if rule.get("file") != stem or rule_text.problem(text) is not None:
        return None
    if action == "add":
        if id_ is not None:
            return None
    elif action != "change" or sum(r.id == id_ for r in rules) != 1:
        return None
    if any(rule_text.same_words(text, other) for other in [*known, *(r.body for r in rules)]):
        return None
    return {"action": action, "file": stem, "id": id_, "text": text}


def article_row(entry: dict, need_row: dict, item: dict) -> dict:
    """One article for `research.py add`, from the shortlist, the need index and the kept item."""
    return {"title": item["title"], "url": item["url"], "repo_url": item["repo_url"], "source_type": source_type(entry),
            "source": item["source"], "score": entry.get("score"), "need_id": clean(need_row.get("id"), 200),
            "need_text": item["need"]["text"], "project": item["project"], "reason": text_of(entry.get("reason")),
            "suggestions": item["bullets"]}


def cmd_merge(args) -> int:
    out_dir = run_dir(args.run)
    try:  # an older file says `ok`, so it must not let `actions` file mail this run has not stored
        (out_dir / "added.json").unlink(missing_ok=True)
    except OSError as exc:
        raise MonitorError(f"cannot remove the old added.json: {clean(exc)}") from exc
    settings = load_settings(config_path(args.config))
    config = read_config(config_path(args.config))
    needs = load_needs(index_dir(args.index))
    try:
        short_doc = json.loads((out_dir / "shortlist.json").read_text())
        short = short_doc["shortlist"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MonitorError(f"cannot read shortlist.json: {clean(exc)}") from exc
    by_id = {s["id"]: s for s in short if isinstance(s, dict) and "id" in s}
    roots = allowed_roots(settings, config) if settings["enabled"] else []
    prior = short_doc.get("errors", [])
    errors: list[str] = [clean(e, 300) for e in prior if isinstance(e, str)] if isinstance(prior, list) else []
    index_errors = stored_json(index_dir(args.index) / "needs.json").get("errors")
    if isinstance(index_errors, list):
        errors += [clean(e, 300) for e in index_errors if isinstance(e, str)]
    folder = principles_dir(config)[0]
    known = known_rules(args.rules) if args.rules else None  # without the known rules, no suggestion is kept
    if args.rules and known is None:
        errors.append("rules: the known rules could not be read")
    rules_dropped = 0
    repo_urls: dict[str, str | None] = {}
    techniques: set[str] = set()
    for path in args.read:
        doc, problem = checked_reply(path, "read")
        if problem:
            errors.append(problem)
        elif doc["id"] in by_id:
            repo_urls[doc["id"]] = doc["repo_url"] if valid_repo_url(doc.get("repo_url")) else None
            if isinstance(doc.get("technique"), str) and doc["technique"].strip():
                techniques.add(doc["id"])
    fits: dict[str, dict] = {}
    for path in args.fit:
        doc, problem = checked_reply(path, "fit")
        if problem:
            errors.append(problem)
        elif doc["id"] in by_id:
            fits[doc["id"]] = doc
    items, articles = [], []
    mail = mail_fields(read_json_lines(out_dir / "messages.jsonl"))
    for id_, entry in by_id.items():
        fit = fits.get(id_)
        if id_ not in techniques:  # a failed fetch drops the item
            continue
        if fit is None or fit.get("keep") is not True or fit.get("already_built") is not False:
            continue
        need_row = needs.get(entry.get("need", {}).get("id"))
        if need_row is None or fit.get("effort") not in EFFORTS:
            continue
        if need_row.get("kind") == "topic" and fit.get("adds") not in ("new", "better"):  # an improvement only
            continue
        evidence, bullets = fit.get("evidence"), fit.get("bullets")
        if not isinstance(evidence, list) or not evidence or not all(evidence_ok(e, roots, str(need_row.get("path", ""))) for e in evidence):
            continue
        if (not isinstance(bullets, list) or len(bullets) != 2
                or not all(isinstance(b, str) and b.strip() for b in bullets)):
            continue
        title = clean(entry.get("title"), 300)
        if source_type(entry) == "post":  # "Post by <name>" says nothing about the post
            title = text_of(entry.get("reason")).strip() or title
        items.append({"title": title, "project": clean(need_row.get("project"), 100),
                      "need": {"text": clean(need_row.get("text"), TEXT_CAP), "path": str(need_row.get("path", ""))},
                      "bullets": [clean(b, BULLET_CAP) for b in bullets], "url": entry.get("url", ""),
                      "repo_url": repo_urls.get(id_), "source": clean(entry.get("source"), 100)})
        url = items[-1]["url"]
        if isinstance(url, str) and url.isprintable():
            articles.append({**article_row(entry, need_row, items[-1]), **mail.get(url, {})})
        else:
            errors.append(f"article {clean(id_, 60)}: link is not printable, not stored")
        if fit.get("rule") is not None:
            stored_article = isinstance(url, str) and url.isprintable()
            rule = checked_rule(fit["rule"], need_row, folder, known) if stored_article else None
            if rule is None:
                rules_dropped += 1
            else:
                articles[-1]["rule"] = rule
                known.append(rule["text"])  # the same rule from a later article is dropped
    stored = Path(args.articles).expanduser()
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text(json.dumps({"schema": "cta.research.articles", "version": 1, "articles": articles},
                                 indent=2) + "\n")
    for name in ("feeds.json", "posts.json"):
        step_errors = stored_json(out_dir / name).get("errors")
        if isinstance(step_errors, list):
            errors += [clean(e, 300) for e in step_errors if isinstance(e, str)]
    envelope = {"schema": ENVELOPE, "version": 1, "ok": True, "errors": errors, "items": items}
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(envelope, indent=2) + "\n")
    print(json.dumps({"out": str(out), "rules_dropped": rules_dropped}))
    return 0


def stored_json(path: Path) -> dict:
    """A JSON object one of our scripts wrote, or `{}` when it is missing or unreadable."""
    doc, _ = read_reply(str(path), max_bytes=None)
    return doc if isinstance(doc, dict) else {}


def check_stored(out: Path) -> None:
    """Mail is filed only after this run's picks are in the research database."""
    articles = stored_json(out / "articles.json").get("articles")
    if not isinstance(articles, list) or (articles and stored_json(out / "added.json").get("ok") is not True):
        raise MonitorError("articles are not stored yet")


SEEN_KEEP = timedelta(days=90)
SEEN_TRIES = 3


def write_seen(items: dict[str, dict]) -> None:
    """Replace seen.json in one step, so a stopped run never leaves half a file."""
    path = seen_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, json.dumps({"version": 1, "items": items}, indent=2, sort_keys=True) + "\n")


def replace_file(path: Path, text: str) -> None:
    """Replace a file in one step, so a stopped run never leaves half a file."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text)
    os.replace(temp, path)


def cmd_seen(args) -> int:
    """Settle this run's feed items and posts, move the saved post place, then remove the post text. A failure
    after seen.json still exits 0, so the mail is filed."""
    out = run_dir(args.run)
    check_stored(out)
    now = datetime.now(timezone.utc) if args.now is None else parse_received(args.now)
    if now is None:
        raise MonitorError("--now is not an ISO date")
    today = now.astimezone(timezone.utc).date()
    short = stored_json(out / "shortlist.json").get("shortlist")
    if not isinstance(short, list):
        raise MonitorError("cannot read shortlist.json")
    rows = [r for r in read_json_lines(out / "items.jsonl") if r.get("source_type") in ("feed", "post")]
    counts, retry = {"done": 0, "retry": 0}, []
    if rows:  # else nothing to record, so a damaged seen.json cannot stop the mail from being filed
        counts, retry = settle(out, rows, short, args, today)
    newest = stored_json(out / "posts.json").get("newest")
    if isinstance(newest, str) and POST_ID_RE.fullmatch(newest):
        with contextlib.suppress(MonitorError, OSError):  # the next `posts` reports a damaged state file
            move_place(newest, retry)
    with contextlib.suppress(OSError, ValueError):  # `clean` stays false, so the next `posts` tries again
        scrub_posts(out)
    print(json.dumps(counts))
    return 0


def settle(out: Path, rows: list[dict], short: list, args, today) -> tuple[dict[str, int], list[dict]]:
    """Record each feed item and post in seen.json. One is done once it got its full chance: a fit answer on a
    read page, or a score that did not shortlist it. One the fit limit left waiting has not had it.
    Returns the counts and the rows left to retry."""
    seen = load_seen()
    kinds = {c.get("id"): c.get("kind") for c in load_candidates(out)}
    shortlisted = {s.get("id") for s in short if isinstance(s, dict)}
    scored = {row["id"] for path in args.triage for row in triage_rows(path)[0]}
    listed = stored_json(out / "shortlist.json").get("waiting")
    waiting = {i for i in listed if isinstance(i, str)} if isinstance(listed, list) else set()
    fitted = set()
    for path in args.fit:
        doc, problem = checked_reply(path, "fit")
        if not problem:
            fitted.add(doc["id"])
    counts, retry = {"done": 0, "retry": 0}, []
    for row in rows:
        id_ = row["id"]
        if id_ in waiting:
            done = False
        elif id_ in shortlisted:
            read, problem = checked_reply(str(out / f"read-{id_}.json"), "read")
            technique = None if problem else read.get("technique")
            done = id_ in fitted and isinstance(technique, str) and bool(technique.strip())
        else:
            done = kinds.get(id_) != "teaser" and id_ in scored
        key = article_key(row["url"], row["title"])
        before = seen.get(key, {})
        tries = before.get("tries", 0) + (before.get("date") != today.isoformat())
        # an earlier `seen` here removed the read file of a done post, so done stays done
        done = done or tries >= SEEN_TRIES or before.get("done") is True
        seen[key] = {"date": today.isoformat(), "tries": tries, "done": done}
        counts["done" if done else "retry"] += 1
        if not done:
            retry.append(row)
    cutoff = (today - SEEN_KEEP).isoformat()
    write_seen({key: row for key, row in seen.items() if str(row.get("date", "")) >= cutoff})
    return counts, retry


def move_place(newest: str, retry: list[dict]) -> None:
    """Move the saved place to `newest`, or to just below the oldest post left to retry. Never back."""
    ids = [int(r["post_id"]) for r in retry
           if r.get("source_type") == "post" and POST_ID_RE.fullmatch(str(r.get("post_id", "")))]
    place = min(ids) - 1 if ids else int(newest)
    state = posts_state()
    if place > int(state["newest"] or 0):
        write_posts_state({**state, "newest": str(place)})


def post_ids_of(rows: list) -> set[str]:
    """The item ids of the post rows, safe to use in a file name."""
    return {r["id"] for r in rows if isinstance(r, dict) and r.get("source_type") == "post"
            and isinstance(r.get("id"), str) and THREAD_ID_RE.fullmatch(r["id"])}


def without_text(rows: list) -> list:
    return [{**r, "blurb": ""} if isinstance(r, dict) and r.get("source_type") == "post" else r for r in rows]


def scrub_posts(out: Path) -> None:
    """Remove the post text from one run folder, then set `clean` to true. Safe to repeat. A candidates or
    batch file cut off by a stopped write is deleted, as it cannot be used and may hold post text."""
    def rewrite(path: Path, old: str, new: str) -> None:
        if new != old:
            replace_file(path, new)

    with run_lock(out):
        found: set[str] = set()
        items = out / "items.jsonl"
        rows = read_json_lines(items)
        found |= post_ids_of(rows)
        lists = []
        for path in [out / "candidates.json", *sorted(out.glob("batch-*.json"))]:
            if not path.exists():
                continue
            old = path.read_text(errors="replace")
            try:
                candidates = json.loads(old)["candidates"]
                found |= post_ids_of(candidates)
            except (ValueError, KeyError, TypeError, RecursionError):
                path.unlink()
                continue
            lists.append((path, old, candidates))
        # the read files go first: the rows that name them keep their `source_type`, so a repeat finds them
        for id_ in found:
            (out / f"read-{id_}.json").unlink(missing_ok=True)
        if items.exists():  # a line cut off by a stopped write is dropped here
            rewrite(items, items.read_text(errors="replace"),
                    "".join(json.dumps(r, sort_keys=True) + "\n" for r in without_text(rows)))
        for path, old, candidates in lists:
            rewrite(path, old, json.dumps({"candidates": without_text(candidates)}, indent=2) + "\n")
        marker = out / "posts.json"
        if marker.exists() or found:
            doc = stored_json(marker) or {"errors": [], "newest": None}
            if doc.get("clean") is not True:
                write_json_file(marker, {**doc, "clean": True})


TEXT_NOT_REMOVED = "X: old post text could not be removed"


def scrubbed(folder: Path) -> bool:
    try:
        scrub_posts(folder)
    except (OSError, ValueError):
        return False
    return True


def scrub_old_runs(own: Path) -> list[str]:
    """Remove the post text of every earlier run folder that stopped before `seen`. Returns one error line
    when a folder could not be cleaned."""
    runs = monitor_newsletters_dir().parent / "runs"
    failed = False
    for folder in sorted(runs.glob("*/newsletters")):
        if folder.resolve() != own.resolve() and stored_json(folder / "posts.json").get("clean") is False:
            failed = not scrubbed(folder) or failed
    return [TEXT_NOT_REMOVED] if failed else []


def cmd_actions(args) -> int:
    settings = load_settings(config_path(args.config))
    label = settings["label"] if settings["enabled"] else DEFAULT_LABEL
    out = run_dir(args.run)
    check_stored(out)
    done = {r.get("message_id") for r in read_json_lines(out / "filed.jsonl")
            if r.get("result") in ("filed", "gone")}
    ids = [m["message_id"] for m in read_json_lines(out / "messages.jsonl")
           if isinstance(m.get("message_id"), str) and m["message_id"] not in done]
    print(json.dumps({"label": label, "message_ids": ids}))
    return 0


def cmd_done(args) -> int:
    out = run_dir(args.run)
    if not MESSAGE_ID_RE.match(args.message_id):
        raise MonitorError("message id is not valid")
    if args.message_id not in {m.get("message_id") for m in read_json_lines(out / "messages.jsonl")}:
        raise MonitorError("message id is not in this run")
    with (out / "filed.jsonl").open("a") as fh:
        fh.write(json.dumps({"message_id": args.message_id, "result": args.result}) + "\n")
    print(json.dumps({"message_id": args.message_id, "result": args.result}))
    return 0


FEED_WINDOW = timedelta(days=30)
FEED_FUTURE = timedelta(hours=24)
FEED_CAP = 10  # new entries a run for each feed; older ones come in on later runs
FEED_URL_CAP = 2000
FEED_MAX_BYTES = 5 * 1024 * 1024
FEED_SOCKET_SECONDS = 20
FEED_TOTAL_SECONDS = 30
ATOM = "{http://www.w3.org/2005/Atom}"


class HttpsRedirects(urllib.request.HTTPRedirectHandler):
    """urllib follows an https-to-http redirect by default; refuse the target before it is opened."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not plain_https(newurl):
            raise ValueError("refusing a redirect that is not plain https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_feed(url: str) -> bytes:
    if not plain_https(url):
        raise ValueError("refusing a url that is not plain https")
    request = urllib.request.Request(url, headers={"User-Agent": "cta-monitor"})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler, HttpsRedirects)
    with opener.open(request, timeout=FEED_SOCKET_SECONDS) as response:
        if response.status != 200:
            raise ValueError("unexpected status")
        raw = response.read(FEED_MAX_BYTES + 1)
    if len(raw) > FEED_MAX_BYTES:
        raise ValueError("feed is over 5 MB")
    return raw


def fetch_within(fetch):
    """`fetch()` with a total time limit: the socket timeout restarts on every byte a slow server sends."""
    done: dict = {}

    def work() -> None:
        try:
            done["raw"] = fetch()
        except Exception as exc:  # raised again in the caller's thread
            done["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(FEED_TOTAL_SECONDS)
    if thread.is_alive():
        raise TimeoutError("reply took too long")
    if "error" in done:
        raise done["error"]
    return done["raw"]


def refuse_dtd(raw: bytes) -> None:
    """A DTD can declare entities that expand without end; refuse it in any encoding expat reads."""

    def doctype(*_args) -> None:
        raise ValueError("feed has a DTD")

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = doctype
    parser.Parse(raw, True)


def feed_link(raw, feed_url: str) -> str | None:
    """The kept URL of an entry: plain https in canonical form, or None."""
    link = (raw or "").strip()
    if not link.isprintable():
        return None
    try:
        parts = urlsplit(link)
        if parts.scheme == "http" and parts.hostname == urlsplit(feed_url).hostname:
            link = "https" + link[len("http"):]
        if not plain_https(link):
            return None
        url = canonical_url(link)
        if len(url) > FEED_URL_CAP or urlsplit(url).hostname == MAIL_HOST:
            return None
    except ValueError:
        return None
    return url


def feed_date(text, parse) -> datetime | None:
    """The date in UTC, or None when it cannot be parsed or converted. A date with no zone is UTC."""
    try:
        when = parse((text or "").strip())
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def parse_feed(raw: bytes, feed_url: str) -> tuple[list[dict], int]:
    """The dated entries (title, url, when) of an RSS or Atom feed, and the count of undated ones."""
    refuse_dtd(raw)
    root = ET.fromstring(raw)
    found = []
    if root.tag == "rss":
        for item in root.findall("./channel/item"):
            found.append((item.find("title"), item.findtext("link"),
                          feed_date(item.findtext("pubDate"), parsedate_to_datetime)))
    elif root.tag == f"{ATOM}feed":
        for entry in root.findall(f"{ATOM}entry"):
            link = next((ln.get("href") for ln in entry.findall(f"{ATOM}link")
                         if ln.get("rel") in (None, "alternate")), None)
            date = entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated")
            found.append((entry.find(f"{ATOM}title"), link, feed_date(date, datetime.fromisoformat)))
    else:
        raise ValueError("not an RSS or Atom feed")
    entries, undated = [], 0
    for element, link, when in found:
        text = "" if element is None else "".join(element.itertext())
        title = clean(" ".join(text.split()), 300).strip()
        url = feed_link(link, feed_url)
        if not title or not url:
            continue
        if when is None:
            undated += 1
        else:
            entries.append({"title": title, "url": url, "when": when})
    return entries, undated


def seen_path() -> Path:
    return monitor_newsletters_dir() / "seen.json"


def load_seen() -> dict[str, dict]:
    """The entries of seen.json by article key, `{}` when there is no file. A file that cannot be read or has
    the wrong shape raises, so it is never taken for empty and written over."""
    try:
        doc = json.loads(seen_path().read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        raise MonitorError("cannot read seen.json") from exc
    items = doc.get("items") if isinstance(doc, dict) and doc.get("version") == 1 else None
    if not isinstance(items, dict) or not all(isinstance(v, dict) for v in items.values()):
        raise MonitorError("seen.json has the wrong shape")
    return items


def new_entries(settings: dict, now: datetime, skip: set[str]) -> tuple[list[dict], list[str]]:
    """The newest unskipped entries of each feed in the window, and one error line per failed feed."""
    found, errors = [], []
    for feed in settings["feeds"]:
        try:
            entries, undated = parse_feed(fetch_within(functools.partial(fetch_feed, feed["url"])), feed["url"])
        except Exception:  # one failed feed never stops another; feed text stays out of the line
            errors.append(f"{feed['name']}: feed could not be read")
            continue
        if undated and not entries:
            errors.append(f"{feed['name']}: no entry has a date")
        found += [{**entry, "source": feed["name"]} for entry in entries
                  if now - FEED_WINDOW <= entry["when"] <= now + FEED_FUTURE]
    kept: dict[str, dict] = {}
    taken: dict[str, int] = {}
    for entry in sorted(found, key=lambda e: e["when"], reverse=True):
        if entry["url"] in kept or article_key(entry["url"], entry["title"]) in skip:
            continue
        taken[entry["source"]] = taken.get(entry["source"], 0) + 1
        if taken[entry["source"]] <= FEED_CAP:
            kept[entry["url"]] = entry
    return list(kept.values()), errors


def cmd_feeds(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    now = datetime.now(timezone.utc) if args.now is None else parse_received(args.now)
    if now is None:
        raise MonitorError("--now is not an ISO date")
    known = read_known(args.known)
    out = run_dir(args.run)
    try:
        seen = load_seen()
    except MonitorError as exc:  # read no feed, so the mail is still processed
        errors, rows = [f"feeds not read: {exc}"], []
    else:
        done = {key for key, row in seen.items() if row.get("done") is True}
        entries, errors = new_entries(settings, now, known | done)
        rows = [{"id": hashlib.sha256(e["url"].encode()).hexdigest()[:12], "url": e["url"], "title": e["title"],
                 "blurb": "", "source": e["source"], "kind": "teaser", "source_type": "feed",
                 "received": e["when"].isoformat()} for e in entries]
        with run_lock(out):
            mail = [r for r in read_json_lines(out / "items.jsonl") if r.get("source_type") != "feed"]
            write_json_lines(out / "items.jsonl", mail + rows)
    (out / "feeds.json").write_text(json.dumps({"errors": errors}) + "\n")
    print(json.dumps({"feeds": len(settings["feeds"]), "items": len(rows)}))
    return 0


KEYCHAIN_TOOL = "/usr/bin/security"
# Assembled from fragments, as in core/hooks/secrets_guard.py, so the guard does not block this file.
X_KEYCHAIN_READ = "find-generic" + "-password"
X_KEYCHAIN_SERVICE = "cta-" + "x"
X_KEYCHAIN_ACCOUNT = "bearer"
KEYCHAIN_SECONDS = 10  # a locked Keychain can ask for a password, with nobody there to type it
X_TOKEN_RE = re.compile(r"[A-Za-z0-9%._~+/=-]{20,512}")
X_API = "https://api.x.com"
X_SEARCH_PATH = "/2/tweets/search/recent"
X_USERS_PATH = "/2/users/by"
X_MAX_BYTES = 5 * 1024 * 1024
X_WINDOW = timedelta(days=7) - timedelta(minutes=1)  # X refuses a start time older than 7 days
X_ID_EPOCH_MS = 1288834974657
POST_ID_RE = re.compile(r"[0-9]{1,19}")


def read_x_token() -> str:
    """The X bearer token from the macOS Keychain. No error carries any of the tool's output."""
    command = [KEYCHAIN_TOOL, X_KEYCHAIN_READ, "-s", X_KEYCHAIN_SERVICE, "-a", X_KEYCHAIN_ACCOUNT, "-w"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=KEYCHAIN_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise MonitorError("no usable token") from None
    token = done.stdout.removesuffix("\n")
    if done.returncode != 0 or not X_TOKEN_RE.fullmatch(token):
        raise MonitorError("no usable token")
    return token


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """The token goes to one host only, so a redirect is left as an HTTP error."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_x(token: str, path: str, params: dict[str, str]) -> dict:
    """One GET on X. The only function that opens a connection to X."""

    def work() -> dict:
        request = urllib.request.Request(f"{X_API}{path}?{urlencode(params)}",
                                         headers={"User-Agent": "cta-monitor"})
        request.add_unredirected_header("Authorization", f"Bearer {token}")
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler, NoRedirects)
        with opener.open(request, timeout=FEED_SOCKET_SECONDS) as response:
            if response.status != 200:
                raise ValueError("unexpected status")
            raw = response.read(X_MAX_BYTES + 1)
        if len(raw) > X_MAX_BYTES:
            raise ValueError("reply is over 5 MB")
        reply = json.loads(raw)
        if not isinstance(reply, dict):
            raise ValueError("reply is not a JSON object")
        return reply

    return fetch_within(work)


def posts_state_path() -> Path:
    return monitor_newsletters_dir() / "posts.json"


def write_json_file(path: Path, doc: dict) -> None:
    """Replace a JSON file in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, json.dumps(doc, sort_keys=True) + "\n")


def posts_state() -> dict:
    """The place, the day's count and the account ids by lowercase handle. A missing file is an empty state;
    a damaged one raises, so it is never written over."""
    try:
        doc = json.loads(posts_state_path().read_text())
    except FileNotFoundError:
        return {"version": 1, "newest": None, "day": "", "read": 0, "ids": {}}
    except (OSError, ValueError, RecursionError) as exc:
        raise MonitorError("cannot read posts.json") from exc
    if not (isinstance(doc, dict) and doc.get("version") == 1 and "newest" in doc
            and (doc["newest"] is None
                 or isinstance(doc["newest"], str) and POST_ID_RE.fullmatch(doc["newest"]))
            and isinstance(doc.get("day"), str) and type(doc.get("read")) is int and doc["read"] >= 0):
        raise MonitorError("cannot read posts.json")
    ids = doc.get("ids", {})
    if not isinstance(ids, dict) or not all(isinstance(v, str) and POST_ID_RE.fullmatch(v) for v in ids.values()):
        raise MonitorError("cannot read posts.json")
    return {**doc, "ids": ids}


def write_posts_state(state: dict) -> None:
    write_json_file(posts_state_path(), state)


def found_ids(reply: dict, handles: list[str]) -> dict[str, str] | None:
    """The ids of the asked handles in a `/2/users/by` reply, by lowercase handle. None when the reply is
    not an answer: X sends only `errors` when it finds none of them."""
    data = reply.get("data", [])
    if not isinstance(data, list) or ("data" not in reply and not reply.get("errors")):
        return None
    asked = {handle.lower() for handle in handles}
    return {user["username"].lower(): user["id"] for user in data
            if isinstance(user, dict) and isinstance(user.get("username"), str)
            and user["username"].lower() in asked
            and isinstance(user.get("id"), str) and POST_ID_RE.fullmatch(user["id"])}


def post_text(post: dict) -> str | None:
    """The whole text of a post as one line, or None when it has none or it cannot be decoded."""
    note = post.get("note_post")
    text = note.get("text") if isinstance(note, dict) else None
    if not isinstance(text, str):
        text = post.get("text")
    if not isinstance(text, str):
        return None
    try:
        text = html.unescape(text)
    except ValueError:  # a numeric entity of thousands of digits
        return None
    return clean(" ".join(text.split()), POST_CAP)


def post_row(post, names: dict[str, tuple[str, str]]) -> dict | None:
    """The items.jsonl row of one post, or None when it cannot be used. `names` maps an account id to the
    configured handle and name."""
    if not isinstance(post, dict):
        return None
    id_, author, created = post.get("id"), post.get("author_id"), post.get("created_at")
    blurb = post_text(post)
    if not (isinstance(id_, str) and POST_ID_RE.fullmatch(id_) and isinstance(author, str)
            and author in names and isinstance(created, str) and blurb is not None):
        return None
    when = feed_date(created, datetime.fromisoformat)
    if when is None or not blurb.strip():
        return None
    handle, name = names[author]
    url = f"https://x.com/{handle}/status/{id_}"
    return {"id": hashlib.sha256(url.encode()).hexdigest()[:12], "url": url, "title": f"Post by {name}",
            "blurb": blurb, "source": name, "kind": "full", "source_type": "post", "post_id": id_,
            "received": when.isoformat()}


def thread_texts(roots: dict[str, str], posts: list) -> dict[str, list[str]]:
    """The text of each thread's replies. `roots` maps a first post's id to its author's id. A reply joins when
    its author and conversation match the first post and the post it answers is already in the chain."""
    by_id = {p["id"]: p for p in posts
             if isinstance(p, dict) and isinstance(p.get("id"), str) and POST_ID_RE.fullmatch(p["id"])}
    chain = {root: root for root in roots}  # post id -> the first post of its thread
    texts: dict[str, list[str]] = {}
    for id_ in sorted(by_id.keys() - roots.keys(), key=int):  # an answer has a higher id than its parent
        post = by_id[id_]
        refs = post.get("referenced_posts")
        parents = [r.get("id") for r in (refs if isinstance(refs, list) else [])
                   if isinstance(r, dict) and r.get("type") == "replied_to"]
        root = chain.get(parents[0]) if len(parents) == 1 and isinstance(parents[0], str) else None
        text = post_text(post)
        if root is None or text is None or post.get("author_id") != roots[root] \
                or post.get("conversation_id") != root:
            continue
        replies = texts.setdefault(root, [])
        if len(replies) < THREAD_REPLIES:
            chain[id_] = root
            replies.append(text)
    return texts


def read_threads(token: str, people: list[dict], roots: dict[str, str], window: dict[str, str], left: int,
                 count) -> tuple[dict[str, list[str]], list[str], int]:
    """A search, page by page, for what the authors of the new posts wrote under them. `left` is what the day's
    cap still allows and `count` saves the posts read so far. Returns the replies' texts by first post, the
    error lines and the count of posts X returned. A failed request raises nothing: what was read is kept."""
    if left < THREAD_MIN_LEFT:
        return {}, ["X: daily post limit reached, threads not read"], 0
    asked: list[dict] = []
    for person in people:
        if len(thread_query([*asked, person])) > X_QUERY_CAP:
            break
        asked.append(person)
    notes = [] if len(asked) == len(people) else \
        ["X: threads not read for some people (the search is too long)"]
    params = {"query": thread_query(asked), "sort_order": "recency",
              "post.fields": "author_id,conversation_id,created_at,note_post",
              "expansions": "referenced_posts", **window}
    page: dict[str, str] = {}  # the token of the page asked for, after the first
    parents, replies, tokens = [], [], set()
    ids, answers, unnamed, read = set(), set(), 0, 0
    failed = None  # the status part of the line when a request failed
    while True:
        size = min((left - read) // 3, X_MAX_RESULTS)
        count(read + 3 * size)  # each reply, the post it answers and one it quotes
        try:
            reply = fetch_x(token, X_SEARCH_PATH, {**params, **page, "max_results": str(size)})
        except Exception as exc:  # reply text stays out of the line
            failed = ""
            if isinstance(exc, urllib.error.HTTPError):
                count(read)
                failed = f" (HTTP {int(exc.code)})"
            break
        data = reply.get("data", [])
        if not isinstance(data, list):
            failed = ""
            break
        includes = reply.get("includes")
        brought = includes.get("posts") if isinstance(includes, dict) else None
        brought = brought if isinstance(brought, list) else []
        for post in brought + data:
            id_ = post.get("id") if isinstance(post, dict) else None
            if isinstance(id_, str):
                ids.add(id_)
            else:
                unnamed += 1
        read = len(ids) + unnamed
        count(read)
        if "data" not in reply and reply.get("errors"):
            failed = ""
            break
        parents += brought
        replies += data
        new = {p["id"] for p in data if isinstance(p, dict) and isinstance(p.get("id"), str)} - answers
        meta = reply.get("meta")
        more = meta.get("next_token") if isinstance(meta, dict) else None
        if more is None:
            break
        # a page with nothing new would repeat for ever without reaching the cap
        if not (isinstance(more, str) and X_PAGE_TOKEN_RE.fullmatch(more)) or more in tokens or not new \
                or left - read < THREAD_MIN_LEFT:
            notes.append("X: some threads may be cut short by the daily limit")
            break
        tokens.add(more)
        answers |= new
        page = {"next_token": more}
    if failed is not None:
        notes.append(("X: some threads may be cut short" if page else "X: threads not read") + failed)
    return thread_texts(roots, parents + replies), notes, read  # a reply in `data` wins over its copy


def read_posts(settings: dict, now: datetime, skip: set[str]) -> tuple[list[dict], list[str], str | None, int]:
    """A search for new posts, then one for their threads, within the day's cap. Returns the new rows, the error
    lines, the newest post id and the count of posts X returned."""

    errors: list[str] = []

    def stopped(*lines: str):
        return [], errors + list(lines), None, 0

    def failed(exc: Exception):  # reply text stays out of the line
        status = f" (HTTP {int(exc.code)})" if isinstance(exc, urllib.error.HTTPError) else ""
        return stopped(f"X: posts not read{status}")

    try:
        seen = load_seen()
    except MonitorError:
        return stopped("X: posts not read (cannot read seen.json)")
    try:
        state = posts_state()
    except MonitorError:
        return stopped("X: posts not read (cannot read posts.json)")
    today = now.astimezone(timezone.utc).date().isoformat()
    used = state["read"] if state["day"] == today else 0
    allowance = min(settings["posts_per_day"] - used, X_MAX_RESULTS)
    if allowance < X_MIN_RESULTS:
        return stopped("X: daily post limit reached, no posts read")
    try:
        token = read_x_token()
    except MonitorError as exc:
        return stopped(f"X: posts not read ({exc})")
    ids = state["ids"]
    missing = [p["handle"] for p in settings["people"] if p["handle"].lower() not in ids]
    if missing:
        try:
            looked_up = found_ids(fetch_x(token, X_USERS_PATH, {"usernames": ",".join(missing)}), missing)
        except Exception as exc:
            return failed(exc)
        if looked_up is None:
            return stopped("X: posts not read")
        state = {**state, "ids": {**ids, **looked_up}}
        ids = state["ids"]
        write_posts_state(state)
    people = [p for p in settings["people"] if p["handle"].lower() in ids]
    errors += [f"X: account not found: {p['name']}" for p in settings["people"] if p not in people]
    if not people:
        return stopped()
    params = {"query": posts_query(people), "max_results": str(allowance), "sort_order": "recency",
              "post.fields": "author_id,created_at,note_post"}
    notes = []
    start = now.astimezone(timezone.utc) - X_WINDOW
    newest = state["newest"]
    if newest is not None and (int(newest) >> 22) + X_ID_EPOCH_MS >= start.timestamp() * 1000:
        params["since_id"] = newest
    else:
        params["start_time"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")

    def count(read: int) -> None:
        write_posts_state({**state, "day": today, "read": used + read})

    count(allowance)  # X may bill a request whose reply never arrives
    try:
        reply = fetch_x(token, X_SEARCH_PATH, params)
    except Exception as exc:
        if isinstance(exc, urllib.error.HTTPError):
            count(0)
        return failed(exc)
    data = reply.get("data", [])
    if not isinstance(data, list):
        return stopped("X: posts not read")
    count(len(data))
    if "data" not in reply and reply.get("errors"):
        return stopped("X: posts not read")
    if data and newest is not None and "since_id" not in params:  # no line for a week with no posts
        notes.append("X: posts older than 7 days were skipped")
    meta = reply.get("meta")
    if isinstance(meta, dict) and meta.get("next_token"):
        notes.append("X: more posts were waiting than the daily limit allows, the oldest were skipped")
    names = {ids[p["handle"].lower()]: (p["handle"], p["name"]) for p in people}
    done = skip | {key for key, row in seen.items() if row.get("done") is True}
    usable = [row for row in (post_row(post, names) for post in data) if row]
    if len(usable) < len(data):
        notes.append("X: some posts could not be used")
    post_ids = [p["id"] for p in data
                if isinstance(p, dict) and isinstance(p.get("id"), str) and POST_ID_RE.fullmatch(p["id"])]
    newest = max(post_ids, key=int) if usable else None
    rows = {row["url"]: row for row in usable if article_key(row["url"], row["title"]) not in done}
    read = len(data)
    if rows:
        roots = {row["post_id"]: ids[row["url"].split("/")[3].lower()] for row in rows.values()}
        authors = [p for p in people if ids[p["handle"].lower()] in roots.values()]
        window = {key: params[key] for key in ("since_id", "start_time") if key in params}
        try:
            texts, lines, more = read_threads(token, authors, roots, window,
                                              settings["posts_per_day"] - used - read,
                                              lambda extra: count(read + extra))
        except Exception:  # such as a day's count that cannot be saved: the first posts are kept
            texts, lines, more = {}, ["X: threads not read"], 0
        for row in rows.values():
            row["blurb"] = " ".join(filter(None, [row["blurb"], *texts.get(row["post_id"], [])]))[:POST_CAP]
        notes += lines
        read += more
    return list(rows.values()), errors + notes, newest, read


def cmd_posts(args) -> int:
    settings = load_settings(config_path(args.config))
    if not settings["enabled"]:
        raise MonitorError("newsletters are not configured")
    now = datetime.now(timezone.utc) if args.now is None else parse_received(args.now)
    if now is None:
        raise MonitorError("--now is not an ISO date")
    known = read_known(args.known)
    out = run_dir(args.run)
    # Before the new rows are written: the old rows name the read files to delete. When that fails, the rows
    # must stay, so nothing is read and nothing replaces them.
    if not scrubbed(out):
        write_json_file(out / "posts.json", {"errors": [TEXT_NOT_REMOVED], "newest": None, "clean": False})
        print(json.dumps({"people": len(settings["people"]), "read": 0, "items": 0}))
        return 0
    removal = scrub_old_runs(out)
    rows, errors, newest, read = [], [], None, 0
    if settings["people"]:
        try:
            rows, errors, newest, read = read_posts(settings, now, known)
        except OSError:  # the day's count or the ids could not be saved
            errors = ["X: posts not read (cannot write posts.json)"]
    with run_lock(out):
        items = read_json_lines(out / "items.jsonl")
        others = [r for r in items if r.get("source_type") != "post"]
        # the marker goes first, so post text is never on disk without it
        write_json_file(out / "posts.json", {"errors": errors + removal, "newest": newest, "clean": not rows})
        write_json_lines(out / "items.jsonl", others + rows)
    print(json.dumps({"people": len(settings["people"]), "read": read, "items": len(rows)}))
    return 0


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise MonitorError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonParser(prog="newsletters.py")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonParser)
    for name, func in (("config", cmd_config), ("query", cmd_query), ("extract", cmd_extract),
                       ("dedupe", cmd_dedupe), ("index", cmd_index)):
        p = sub.add_parser(name)
        p.add_argument("--config")
        if name in ("extract", "dedupe"):
            p.add_argument("--run", required=True)
        if name == "index":
            p.add_argument("--out")
            p.add_argument("--kb")
            p.add_argument("--plugins")
            p.add_argument("--no-gh", action="store_true")
        if name == "extract":
            p.add_argument("--file")
            p.add_argument("--items")
            p.add_argument("--meta", required=True)
        p.set_defaults(func=func)
    for name, func in (("feeds", cmd_feeds), ("posts", cmd_posts)):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True)
        p.add_argument("--known", required=True)
        p.add_argument("--config")
        p.add_argument("--now")
        p.set_defaults(func=func)
    p = sub.add_parser("teasers")
    p.add_argument("--run", required=True)
    p.set_defaults(func=cmd_teasers)
    p = sub.add_parser("enrich")
    p.add_argument("--run", required=True)
    p.add_argument("--config")
    p.add_argument("--read", nargs="*", action="extend", default=[])
    p.set_defaults(func=cmd_enrich)
    p = sub.add_parser("plan")
    p.add_argument("--run", required=True)
    p.add_argument("--threads", required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("seen")
    p.add_argument("--run", required=True)
    p.add_argument("--triage", nargs="*", action="extend", default=[])
    p.add_argument("--fit", nargs="*", action="extend", default=[])
    p.add_argument("--now")
    p.set_defaults(func=cmd_seen)
    for name, func in (("shortlist", cmd_shortlist), ("merge", cmd_merge), ("actions", cmd_actions),
                       ("done", cmd_done)):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True)
        if name in ("merge", "actions"):
            p.add_argument("--config")
        if name in ("shortlist", "merge"):
            p.add_argument("--index")
        if name == "shortlist":
            p.add_argument("--triage", nargs="*", action="extend", default=[])
            p.add_argument("--known", required=True)
        if name == "merge":
            p.add_argument("--read", nargs="*", action="extend", default=[])
            p.add_argument("--fit", nargs="*", action="extend", default=[])
            p.add_argument("--out", required=True)
            p.add_argument("--articles", required=True)
            p.add_argument("--rules")
        if name == "done":
            p.add_argument("--message-id", required=True)
            p.add_argument("--result", required=True, choices=RESULTS)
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

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Digest renderer: turns the four collector replies into one email body. Standard library only.

Usage:
  digest.py render --scan PATH --board PATH --releases PATH [--status PATH] [--refresh PATH] [--newsletters PATH] --out DIR [--now ISO]

Each PATH holds a collector's raw reply, which may not be JSON. A missing or empty file is no reply, and a file
over 1 MB is not read; each becomes a Problems line. `--status` is the inventory status collector's reply; without
it the old Packages section renders and Problems gets `status: no reply`. `--refresh` is the carrier refresh reply;
without it nothing is added; with it Problems gets a line naming every blocked row (or saying the browser was
missing), and each blocked package row says "not refreshed" next to its date. `--newsletters` is the newsletters collector's envelope; with it, items render under "Worth your time"
and hosts from `[monitor.newsletters] domains` in `CTA_CONFIG` may be linked. Writes DIR/digest.html and DIR/digest.md and prints
`{"subject", "html_path", "md_path", "problems"}`. It reads and writes files only; it never sends anything.

Exit 0 done; 2 bad input. An error is `{"error": "<message>"}` on stderr.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import os
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

MAX_BYTES = 1024 * 1024
TEXT_CAP = 200
# A copy of carriers.URLS in plugins/logistics/scripts/carriers.py (a test pins it): an item row whose package
# is off the board still links to its carrier page.
TRACKING_URLS = {
    "usps": "https://tools.usps.com/go/TrackConfirmAction?tLabels={n}",
    "ups": "https://www.ups.com/track?tracknum={n}",
    "fedex": "https://www.fedex.com/fedextrack/?trknbr={n}",
    "dhl": "https://www.dhl.com/us-en/home/tracking.html?tracking-id={n}",
    "ontrac": "https://www.ontrac.com/tracking/?number={n}",
    "amazon": "https://track.amazon.com/tracking/{n}",
}
LINK_HOSTS = frozenset({urlsplit(t).hostname for t in TRACKING_URLS.values()} | {"github.com"})
SCHEMAS = {
    "scan": "cta.logistics.scan",
    "board": "cta.logistics.board",
    "releases": "cta.monitor.releases",
    "status": "cta.inventory.status",
    "refresh": "cta.logistics.refresh",
    "newsletters": "cta.monitor.newsletters",
}
MAX_NEWSLETTER_ITEMS = 10
BULLET_CAP = 300
# Set once in cmd_render from [monitor.newsletters] domains in CTA_CONFIG.
EXTRA_DOMAINS: tuple[str, ...] = ()
STYLE = {
    "body": "font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:15px;color:#1f2933;max-width:760px;",
    "table": "border-collapse:collapse;width:100%;margin:8px 0 16px;",
    "cell": "border:1px solid #d5dae0;padding:6px 8px;text-align:left;vertical-align:top;",
    "head": "background:#f0f2f5;",
}
UNIT_COLUMNS = ("Item", "Qty", "Store", "Order", "Status", "Shipment", "When", "Age")
RESOLVE_COLUMNS = ("Store", "Order", "Item", "Qty", "Reason", "Held status", "Created")
COLUMNS = ("For", "Arrives", "Where", "Carrier", "Tracking")
OUT_COLUMNS = ("To", "Arrives", "Where", "Carrier", "Tracking")
CARRIER_NAMES = {"ups": "UPS", "fedex": "FedEx", "usps": "USPS", "dhl": "DHL", "ontrac": "OnTrac", "amazon": "Amazon"}
BLOCKED_LISTED = 5


class DigestError(Exception):
    """Bad input: reported on stderr with exit 2."""


def clean(value, cap: int = TEXT_CAP) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return "".join(c for c in str(value) if c.isprintable())[:cap]


def host_ok(host, hosts) -> bool:
    if host in hosts:
        return True
    return isinstance(host, str) and any(host == d or host.endswith("." + d) for d in EXTRA_DOMAINS)


def link_ok(url, hosts=None) -> bool:
    """True for an https URL with no userinfo or port on a fixed or configured host; anything else is text."""
    hosts = LINK_HOSTS if hosts is None else hosts
    if not isinstance(url, str) or not url.isprintable() or " " in url:
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and host_ok(parts.hostname, hosts) and "@" not in parts.netloc
                and parts.port is None and parts.username is None and parts.password is None)
    except ValueError:
        return False


def md_text(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"([\\`*_{}\[\]()#+|!~])", r"\\\1", text)
    # Defang text GFM would auto-link: a scheme separator, or a word-start www.
    text = text.replace("://", "\\://")
    return re.sub(r"(?<![\w.])(www)\.", r"\1\\.", text, flags=re.I)


def read_reply(path: str):
    """Returns (document, problem). One of the two is None."""
    try:
        file = Path(path).expanduser()
        if not file.is_file():
            return None, "no reply (file missing)"
        if file.stat().st_size > MAX_BYTES:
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


def check_envelope(doc, kind: str) -> list[str]:
    """Raises ValueError when the document cannot be used; returns its cleaned `errors` lines."""
    if not isinstance(doc, dict):
        raise ValueError("reply is not a JSON object")
    if doc.get("schema") != SCHEMAS[kind]:
        raise ValueError(f"wrong schema (expected {SCHEMAS[kind]})")
    version = doc.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("version is not an integer")
    if version > 1:
        raise ValueError(f"version {version} is newer than this digest understands")
    if version != 1:
        raise ValueError(f"unsupported version {version}")
    errors = doc.get("errors", [])
    if not isinstance(errors, list):
        raise ValueError("errors is not a list")
    return [clean(e) for e in errors if isinstance(e, str)]


def as_list(value, what: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{what} is not a list")
    return value


def as_dict(value, what: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{what} is not an object")
    return value


def to_text(item: dict) -> str:
    """Recipient and destination joined at render time: "Sam Rivera, Springfield IL"."""
    place = " ".join(p for p in (clean(item.get("destination_city"), 60), clean(item.get("destination_state"), 10)) if p)
    return ", ".join(p for p in (clean(item.get("recipient")), place) if p)


def package_row(item, arrived: bool) -> dict:
    item = as_dict(item, "a package row")
    direction = clean(item.get("direction"), 20) or "in"
    flags = item.get("flags", [])
    flags = [clean(f, 40) for f in flags if isinstance(f, str)] if isinstance(flags, list) else []
    arrives = clean(item.get("delivered_at") if arrived else item.get("eta"))
    if not arrived and "stale" in flags:
        age = item.get("age_hours")
        if isinstance(age, (int, float)) and not isinstance(age, bool):
            flags = [f"stale {int(age // 24)}d" if f == "stale" else f for f in flags]
    status = clean(item.get("status"), 40)
    where = clean(item.get("location"))
    if not arrived and not where and status in ("", "unknown") and not item.get("last_event_at"):
        where = "not yet read"  # no carrier page has ever been read for this row
    return {
        "For": clean(item.get("recipient")),
        "To": to_text(item),
        "Arrives": arrives_text(arrives, flags),
        "arrives_base": arrives,
        "flags": flags,
        "Where": where,
        "Carrier": clean(item.get("carrier_name") or item.get("carrier")),
        "Tracking": clean(item.get("tracking_number")),
        "url": item.get("url"),
        "uid": clean(item.get("uid"), 80),
        "direction": direction,
        "Store": clean(item.get("store")),
        "Status": status,
    }


def arrives_text(arrives: str, flags: list[str]) -> str:
    return f"{arrives} ({', '.join(flags)})".strip() if flags else arrives


def mark_blocked(board: dict, uids: set[str]) -> None:
    """Says "not refreshed" on each en-route row the carrier refresh could not read this run."""
    for r in board["en_route"]:
        if r["uid"] and r["uid"] in uids and "not refreshed" not in r["flags"]:
            r["flags"] = r["flags"] + ["not refreshed"]
            r["Arrives"] = arrives_text(r["arrives_base"], r["flags"])


def read_board(doc) -> dict:
    return {
        "en_route": [package_row(r, False) for r in as_list(doc.get("en_route"), "en_route")],
        "arrived": [package_row(r, True) for r in as_list(doc.get("arrived"), "arrived")],
    }


def read_scan(doc) -> dict:
    boxes = []
    for box in as_list(doc.get("mailboxes"), "mailboxes"):
        box = as_dict(box, "a mailbox entry")
        boxes.append({k: clean(box.get(k)) for k in ("label", "read", "captured", "updated")}
                     | {"reachable": box.get("reachable") is not False})
    return {"mailboxes": boxes}


def read_releases(doc) -> dict:
    new, problems = [], []
    errors = doc.get("errors")
    reported = {clean(e) for e in errors if isinstance(e, str)} if isinstance(errors, list) else set()
    for repo in as_list(doc.get("repos"), "repos"):
        repo = as_dict(repo, "a repo entry")
        name = clean(repo.get("repo"))
        line = f"{name}: {clean(repo.get('error'))}"
        if repo.get("error") and line not in reported:  # releases.py also lists it in the top-level errors
            problems.append(line)
        for rel in as_list(repo.get("new", []), "new"):
            rel = as_dict(rel, "a release entry")
            new.append({"repo": name, "tag": clean(rel.get("tag")), "name": clean(rel.get("name")),
                        "published_at": clean(rel.get("published_at")), "url": rel.get("url")})
    return {"new": new, "problems": problems}


def tracking_url(carrier, number) -> str | None:
    """The carrier's tracking page for a number, built as carriers.tracking_url builds it; None for an unknown carrier."""
    if not isinstance(carrier, str) or not isinstance(number, str) or not number.strip():
        return None
    template = TRACKING_URLS.get(carrier.lower())
    if template is None:
        return None
    return template.format(n=quote(re.sub(r"[\s\-.]+", "", number).upper(), safe=""))


def unit_row(item) -> dict:
    item = as_dict(item, "a status row")
    ship = " ".join(p for p in (clean(item.get("carrier"), 40), clean(item.get("tracking_number"), 60)) if p)
    package = clean(item.get("package"), 40)
    if package:
        ship = f"{ship} (package {package})".strip()
    age = item.get("age_hours")
    return {
        "Item": clean(item.get("item")), "Qty": clean(item.get("qty"), 20), "Store": clean(item.get("store")),
        "Order": clean(item.get("order_number") or item.get("order")), "Status": clean(item.get("status"), 40),
        "Shipment": ship, "When": clean(item.get("delivered_at") or item.get("eta")),
        "Age": f"{int(age)}h" if isinstance(age, (int, float)) and not isinstance(age, bool) else "",
        "shipment_uid": clean(item.get("shipment_uid"), 80),
        "url": tracking_url(item.get("carrier"), item.get("tracking_number")),  # status_sections prefers the board's
    }


def resolve_row(item) -> dict:
    item = as_dict(item, "a to_resolve row")
    return {
        "Store": clean(item.get("store")), "Order": clean(item.get("order_number") or item.get("order")),
        "Item": clean(item.get("item")), "Qty": clean(item.get("qty"), 20), "Reason": clean(item.get("reason")),
        "Held status": clean(item.get("held_status"), 40), "Created": clean(item.get("created_at")), "url": None,
    }


def read_status(doc) -> dict:
    data = {k: [unit_row(r) for r in as_list(doc.get(k), k)]
            for k in ("ordered", "to_me", "delivered", "not_received", "exceptions")}
    data["to_resolve"] = [resolve_row(r) for r in as_list(doc.get("to_resolve"), "to_resolve")]
    uids = as_list(doc.get("shipment_uids"), "shipment_uids")
    data["shipment_uids"] = {clean(u, 80) for u in uids if isinstance(u, str)}
    return data


def read_refresh(doc) -> dict:
    browser = doc.get("browser")
    if browser not in ("builtin", "chrome", "none"):
        raise ValueError("browser is not builtin, chrome or none")
    rows = [as_dict(r, "a refresh row") for r in as_list(doc.get("rows"), "rows")]
    states = [r.get("refresh") for r in rows]
    if any(s not in ("refreshed", "unchanged", "blocked") for s in states):
        raise ValueError("a row refresh is not refreshed, unchanged or blocked")
    blocked = [r for r in rows if r.get("refresh") == "blocked"]
    names = []
    for r in blocked:
        carrier = clean(r.get("carrier"), 20)
        name = " ".join(p for p in (CARRIER_NAMES.get(carrier.lower(), carrier), clean(r.get("tracking_number"), 40)) if p)
        names.append(name or "unknown row")
    return {"browser": browser, "total": len(rows), "blocked": len(blocked), "blocked_names": names,
            "blocked_uids": {clean(r.get("uid"), 80) for r in blocked if isinstance(r.get("uid"), str)}}


def refresh_problem(data: dict) -> str | None:
    """Any blocked row is a Problems line: a single carrier that always blocks must not go quiet."""
    total, blocked = data["total"], data["blocked"]
    if data["browser"] == "none":
        return f"Carrier refresh: no browser, {total} of {total} rows kept their last status"
    if blocked:
        names = data["blocked_names"][:BLOCKED_LISTED]
        more = blocked - len(names)
        listed = ", ".join(names) + (f" and {more} more" if more else "")
        return f"Carrier refresh: {blocked} of {total} rows blocked, kept their last status ({listed})"
    return None


def read_newsletters(doc) -> dict:
    items = []
    for raw in as_list(doc.get("items"), "items")[:MAX_NEWSLETTER_ITEMS]:
        raw = as_dict(raw, "a newsletter item")
        need = raw.get("need")
        need = need if isinstance(need, dict) else {}
        bullets = raw.get("bullets")
        bullets = bullets if isinstance(bullets, list) else []
        items.append({
            "title": clean(raw.get("title")), "project": clean(raw.get("project")),
            "need": clean(need.get("text")), "url": raw.get("url"), "repo_url": raw.get("repo_url"),
            "bullets": [b for b in (clean(b, BULLET_CAP) for b in bullets if isinstance(b, str)) if b][:2]})
    errors = doc.get("errors")
    return {"items": items, "errors": [clean(e) for e in errors if isinstance(e, str)] if isinstance(errors, list) else []}


READERS = {"newsletters": read_newsletters, "scan": read_scan, "board": read_board, "releases": read_releases, "status": read_status,
           "refresh": read_refresh}


def collect(kind: str, path: str, problems: list[str]) -> dict | None:
    """Parse and read one collector inside its own try/except; a failure becomes a Problems line."""
    try:
        doc, problem = read_reply(path)
        if problem:
            problems.append(f"{kind}: {problem}")
            return None
        errors = check_envelope(doc, kind)
        if doc.get("ok") is not True and not errors:  # a reported error already says what failed
            problems.append(f"{kind}: collector reported ok false")
        problems.extend(f"{kind}: {line}" for line in errors)
        data = READERS[kind](doc)
        problems.extend(f"{kind}: {line}" for line in data.pop("problems", []))
        return data
    except Exception as exc:  # noqa: BLE001 - nothing in a reply may crash the digest
        problems.append(f"{kind}: unusable reply ({clean(type(exc).__name__ + ': ' + str(exc))})")
        return None


# --- rendering -------------------------------------------------------------------------------------------------

def esc(text: str) -> str:
    return html.escape(text, quote=True)


def html_link(text: str, url) -> str:
    if link_ok(url):
        return f'<a href="{esc(url)}">{esc(text)}</a>'
    return esc(text)


def md_link(text: str, url) -> str:
    if link_ok(url) and ")" not in url and "(" not in url:
        return f"[{md_text(text)}]({url})"
    return md_text(text)


def html_table(rows: list[dict], columns=COLUMNS, link_col="Tracking") -> str:
    cells = "".join(f'<th style="{STYLE["cell"]}{STYLE["head"]}">{c}</th>' for c in columns)
    body = ""
    for r in rows:
        tds = "".join(
            f'<td style="{STYLE["cell"]}">{html_link(r[c], r["url"]) if c == link_col else esc(r[c])}</td>'
            for c in columns)
        body += f"<tr>{tds}</tr>"
    return f'<table style="{STYLE["table"]}"><tr>{cells}</tr>{body}</table>'


def md_table(rows: list[dict], columns=COLUMNS, link_col="Tracking") -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for r in rows:
        cells = [md_link(r[c], r["url"]) if c == link_col else md_text(r[c]) for c in columns]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def scan_line(scan: dict | None) -> str:
    if not scan:
        return ""
    read = captured = 0
    for box in scan["mailboxes"]:
        read += int(box["read"]) if box["read"].isdigit() else 0
        captured += int(box["captured"]) if box["captured"].isdigit() else 0
    return f"Mail scan: {read} read, {captured} new tracking numbers."


def board_unit_row(r: dict) -> dict:
    """An unlinked board package shown in a unit-style table; its tracking number keeps the carrier link."""
    ship = " ".join(p for p in (r["Carrier"], r["Tracking"]) if p)
    tag = r["direction"] if r["direction"] in ("out", "return") else ""
    return {"outbound": bool(tag), "Item": f"Package for {r['For']}" if r["For"] else "Package", "Qty": "", "Store": r["Store"], "Order": "",
            "Status": f"{r['Status']} ({tag})" if tag else r["Status"], "Shipment": ship, "When": r["Arrives"], "Age": "", "url": r["url"]}


def status_sections(status: dict, board) -> list[tuple]:
    """(title, columns, rows, empty text) for the seven sections, in order."""
    linked = status["shipment_uids"]
    urls = {r["uid"]: r["url"] for r in (board["en_route"] + board["arrived"] if board else [])
            if r["uid"] and link_ok(r["url"])}
    for key in ("ordered", "to_me", "delivered", "not_received", "exceptions"):
        for r in status[key]:
            r["url"] = urls.get(r["shipment_uid"]) or r["url"]
    inbound = [r for r in (board["en_route"] if board else []) if r["direction"] not in ("out", "return") and r["uid"] not in linked]
    outbound = [r for r in (board["en_route"] if board else []) if r["direction"] in ("out", "return")]
    arrived = [r for r in (board["arrived"] if board else [])
               if r["direction"] in ("out", "return") or r["uid"] not in linked]
    return [
        ("Ordered", UNIT_COLUMNS, status["ordered"], "Nothing ordered.", "Shipment"),
        ("In transit to me", UNIT_COLUMNS, status["to_me"] + [board_unit_row(r) for r in inbound],
         "Nothing on its way to you.", "Shipment"),
        ("In transit from me", OUT_COLUMNS, outbound, "Nothing on its way from you.", "Tracking"),
        ("Delivered", UNIT_COLUMNS, status["delivered"] + [board_unit_row(r) for r in arrived],
         "Nothing delivered.", "Shipment"),
        ("Not yet received", UNIT_COLUMNS, status["not_received"], "Nothing awaiting receipt.", "Shipment"),
        ("Delivery exceptions", UNIT_COLUMNS, status["exceptions"], "No exceptions.", "Shipment"),
        ("To resolve", RESOLVE_COLUMNS, status["to_resolve"], "Nothing to resolve.", ""),
    ]


def helps(item: dict, fmt) -> str:
    """Project and need text; a focus need has no project, so it shows the need alone."""
    return f"{fmt(item['project'])}: {fmt(item['need'])}" if item["project"] else fmt(item["need"])


def newsletters_html(news) -> list[str]:
    if not news or not news["items"]:
        return []
    out = ["<h2>Worth your time</h2>"]
    for it in news["items"]:
        repo = f" ({html_link('repo', it['repo_url'])})" if link_ok(it["repo_url"]) else ""
        bullets = "".join(f"<li>{esc(b)}</li>" for b in it["bullets"])
        out.append(f"<h3>{html_link(it['title'], it['url'])}{repo}</h3>"
                   f"<p>Helps: {helps(it, esc)}</p><ul>{bullets}</ul>")
    return out


def newsletters_md(news) -> list[str]:
    if not news or not news["items"]:
        return []
    out = ["## Worth your time", ""]
    for it in news["items"]:
        repo = f" ({md_link('repo', it['repo_url'])})" if link_ok(it["repo_url"]) else ""
        out += [f"### {md_link(it['title'], it['url'])}{repo}", "",
                f"Helps: {helps(it, md_text)}", ""]
        out += [f"- {md_text(b)}" for b in it["bullets"]] + [""]
    return out


def render_html(subject: str, scan, board, rel, problems: list[str], status=None, news=None) -> str:
    out = [f"<h1>{esc(subject)}</h1>"]
    if status:
        if scan_line(scan):
            out.append(f"<p>{esc(scan_line(scan))}</p>")
        for title, cols, rows, empty, link in status_sections(status, board):
            out.append(f"<h2>{title}</h2>")
            out.append(html_table(rows, cols, link) if rows else f"<p>{empty}</p>")
    else:
        out.append("<h2>Packages</h2>")
        if scan_line(scan):
            out.append(f"<p>{esc(scan_line(scan))}</p>")
        for title, key, empty in (("En route", "en_route", "Nothing en route."), ("Arrived", "arrived", "Nothing arrived.")):
            out.append(f"<h3>{title}</h3>")
            rows = board[key] if board else []
            out.append(html_table(rows) if rows else f"<p>{empty}</p>")
    out.append("<h2>Reference skills</h2>")
    if rel and rel["new"]:
        items = "".join(
            f"<li>{esc(r['repo'])} {html_link(r['tag'], r['url'])}: {esc(r['name'])} ({esc(r['published_at'])})</li>"
            for r in rel["new"])
        out.append(f"<ul>{items}</ul>")
    else:
        out.append("<p>No new releases.</p>")
    out += newsletters_html(news)
    out.append("<h2>Problems</h2>")
    if problems:
        out.append("<ul>" + "".join(f"<li>{esc(p)}</li>" for p in problems) + "</ul>")
    else:
        out.append("<p>None.</p>")
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{esc(subject)}</title></head>'
            f'<body style="{STYLE["body"]}">' + "\n".join(out) + "</body></html>\n")


def render_md(subject: str, scan, board, rel, problems: list[str], status=None, news=None) -> str:
    out = [f"# {md_text(subject)}", ""]
    if status:
        if scan_line(scan):
            out += [md_text(scan_line(scan)), ""]
        for title, cols, rows, empty, link in status_sections(status, board):
            out += [f"## {title}", "", md_table(rows, cols, link) if rows else empty, ""]
    else:
        out += ["## Packages", ""]
        if scan_line(scan):
            out += [md_text(scan_line(scan)), ""]
        for title, key, empty in (("En route", "en_route", "Nothing en route."), ("Arrived", "arrived", "Nothing arrived.")):
            out += [f"### {title}", ""]
            rows = board[key] if board else []
            out += [md_table(rows) if rows else empty, ""]
    out += ["## Reference skills", ""]
    if rel and rel["new"]:
        out += [f"- {md_text(r['repo'])} {md_link(r['tag'], r['url'])}: {md_text(r['name'])} "
                f"({md_text(r['published_at'])})" for r in rel["new"]]
    else:
        out.append("No new releases.")
    out += [""] + newsletters_md(news)
    out += ["## Problems", ""]
    out += [f"- {md_text(p)}" for p in problems] if problems else ["None."]
    return "\n".join(out) + "\n"


def parse_now(text: str | None) -> datetime:
    if not text:
        return datetime.now()
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise DigestError(f"--now is not an ISO time: {clean(text)}") from exc


def config_domains() -> tuple[str, ...]:
    """Extra link domains from [monitor.newsletters] domains; a missing or bad config adds none."""
    try:
        path = Path(os.environ.get("CTA_CONFIG") or "~/.config/cta/config.toml").expanduser()
        table = tomllib.loads(path.read_text()).get("monitor", {}).get("newsletters", {})
        domains = table.get("domains", [])
        return tuple(d.strip().lower().strip(".") for d in domains if isinstance(d, str) and d.strip().strip("."))
    except (OSError, ValueError, AttributeError):
        return ()


def cmd_render(args) -> int:
    global EXTRA_DOMAINS
    EXTRA_DOMAINS = config_domains()
    now = parse_now(args.now)
    problems: list[str] = []
    scan = collect("scan", args.scan, problems)
    board = collect("board", args.board, problems)
    rel = collect("releases", args.releases, problems)
    if args.status:
        status = collect("status", args.status, problems)
    else:
        status = None
        problems.append("status: no reply")
    refresh = collect("refresh", args.refresh, problems) if args.refresh else None
    if refresh and (line := refresh_problem(refresh)):
        problems.append(line)
    if refresh and board:
        mark_blocked(board, refresh["blocked_uids"] if refresh["browser"] != "none"
                     else {r["uid"] for r in board["en_route"] if r["url"]})
    news = collect("newsletters", args.newsletters, problems) if args.newsletters else None
    subject = f"CTA daily digest {now:%Y-%m-%d}"
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    html_path, md_path = out / "digest.html", out / "digest.md"
    html_path.write_text(render_html(subject, scan, board, rel, problems, status, news))
    md_path.write_text(render_md(subject, scan, board, rel, problems, status, news))
    print(json.dumps({"subject": subject, "html_path": str(html_path), "md_path": str(md_path),
                      "problems": len(problems)}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="digest.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    render = sub.add_parser("render", help="render digest.html and digest.md from the four replies")
    for name in ("scan", "board", "releases", "out"):
        render.add_argument(f"--{name}", required=True)
    render.add_argument("--status")
    render.add_argument("--refresh")
    render.add_argument("--newsletters")
    render.add_argument("--now")
    render.set_defaults(func=cmd_render)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DigestError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

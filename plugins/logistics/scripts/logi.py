#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Logistics CLI: detect, track, event, shipment, link, undo, query, export. Standard library only.

Usage: logi.py <command> ... (see --help). Every command prints one JSON document on stdout.

A shipment ref is its 32-hex uid or a tracking number (any case, spaces and dashes allowed).

Exit 0 done; 1 database or tool failure; 2 bad input. An error is `{"error": "<message>"}` on stderr.
Each command runs in one transaction: it all happens or none of it does.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import carriers  # noqa: E402
import logi_config  # noqa: E402
import logi_db  # noqa: E402
from logi_db import LogiDbError, LogiError  # noqa: E402

STATUSES = ("pre_transit", "in_transit", "out_for_delivery", "delivered", "exception", "returned", "unknown")
DIRECTIONS = ("in", "out", "return")
SOURCES = ("email", "carrier_page", "hand")
ETA_RANK = {"carrier_page": 3, "email": 2, "hand": 1}
CARRIER_CHOICES = (*carriers.CARRIERS, "other")
CSV_FORMULA_START = ("=", "+", "-", "@")
UID = re.compile(r"[0-9a-f]{32}")
FUTURE_LIMIT = timedelta(days=1)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # bad input is exit 2 with a JSON error, not usage text
        raise LogiError(message)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _when(text, what: str = "time"):
    """ISO 8601 text -> stored form: a date alone stays YYYY-MM-DD, a time is local with a T separator."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise LogiError(f"{what} must be an ISO 8601 date or time: {text!r}")
    raw = text.strip()
    try:
        if len(raw) == 10:
            return date.fromisoformat(raw).isoformat()
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise LogiError(f"{what} must be an ISO 8601 date or time (2026-11-29 or 2026-11-29T14:00): "
                        f"{text!r}") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.isoformat()


def _dt(text: str) -> datetime:
    """A stored date or time as a datetime (a date counts from local midnight)."""
    return datetime.fromisoformat(text)


def _event_time(text) -> str:
    """The event time: given or now; more than a day ahead is refused."""
    at = _when(text, "at") if text else _now()
    if _dt(at) > datetime.now() + FUTURE_LIMIT:
        raise LogiError("event time is in the future")
    return at


# ------------------------------------------------------------------ shipments

def _carrier_hint(conn, ref: str, carrier: str | None = None) -> list[sqlite3.Row]:
    if UID.fullmatch(ref):
        found = conn.execute("SELECT * FROM shipment WHERE uid=?", (ref,)).fetchall()
        if found:
            return found
    return conn.execute("SELECT * FROM shipment WHERE tracking_number=? AND (? IS NULL OR carrier=?) "
                        "ORDER BY id", (carriers.normalize(ref), carrier, carrier)).fetchall()


def _shipment(conn, ref: str) -> sqlite3.Row:
    """The shipment a uid or tracking number names; unknown or on two carriers is bad input."""
    found = _carrier_hint(conn, ref)
    if not found:
        raise LogiError(f"no shipment: {ref}")
    if len(found) > 1:
        names = ", ".join(f"{r['carrier']} ({r['uid']})" for r in found)
        raise LogiError(f"{ref} is on more than one carrier: {names}; pass the uid")
    return found[0]


def _url(row) -> str | None:
    return carriers.tracking_url(row["carrier"], row["tracking_number"])


def _eta_values(row, eta: str | None, source: str | None, older: bool = False) -> dict:
    """eta and eta_source to store: a higher-ranked source always wins, an equal one only if the event
    is not older than the last applied one, a lower one never."""
    if not eta:
        return {}
    stored = row["eta_source"] if row is not None else None
    if row is not None and row["eta"] and stored:
        new_rank, old_rank = ETA_RANK.get(source, 0), ETA_RANK.get(stored, 0)
        if new_rank < old_rank or (new_rank == old_rank and older):
            return {}
    return {"eta": eta, "eta_source": source}


def _apply_event(conn, shipment_id: int, values: dict) -> bool:
    """Insert the event; apply it to the shipment only if it is not older than the last applied event.

    `values` keys: at, status, location, detail, eta, source, source_ref. Returns whether it applied.
    """
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (shipment_id,)).fetchone()
    if row is None:
        raise LogiError(f"shipment {shipment_id} not found")
    at = values.get("at") or _now()
    status = values.get("status")
    if status is not None and status not in STATUSES:
        raise LogiError(f"status must be one of: {', '.join(STATUSES)}")
    logi_db.write(conn, "shipment_event", "insert", {
        "shipment_id": shipment_id, "at": at, "status": status, "location": values.get("location"),
        "detail": values.get("detail"), "source": values.get("source"),
        "source_ref": values.get("source_ref")})
    last = row["last_event_at"]
    if last is not None and _dt(at) < _dt(last):
        late = _eta_values(row, values.get("eta"), values.get("source"), older=True)
        if late:
            logi_db.write(conn, "shipment", "update", late, row["id"])
        return False
    change = {"last_event_at": at}
    if status:
        change["status"] = status
        change["status_detail"] = values.get("detail")
        if status == "delivered":
            change["delivered_at"] = at
    if values.get("location"):
        change["location"] = values["location"]
    change.update(_eta_values(row, values.get("eta"), values.get("source")))
    logi_db.write(conn, "shipment", "update", change, row["id"])
    return True


def _resolve_carrier(number: str, carrier: str | None) -> str:
    if carrier:
        return carrier
    found = carriers.candidates(number)
    if not found:
        raise LogiError("carrier not recognized; pass --carrier (ups|fedex|usps|dhl|ontrac|amazon|other)")
    if len(found) > 1:
        names = ", ".join(m.carrier for m in found)
        raise LogiError(f"{number} matches more than one carrier ({names}); pass --carrier")
    return found[0].carrier


def cmd_detect(conn, a) -> dict:
    return {"matches": [{"number": m.number, "carrier": m.carrier, "carrier_name": m.carrier_name,
                         "url": carriers.tracking_url(m.carrier, m.number)}
                        for m in carriers.detect(a.text)]}


def cmd_track_add(conn, a) -> dict:
    at = _event_time(a.at) if (a.status or a.at) else None
    eta = _when(a.eta, "eta")
    if a.status and a.status not in STATUSES:
        raise LogiError(f"status must be one of: {', '.join(STATUSES)}")
    settings = logi_config.load()
    recipient = a.recipient or logi_config.guess_recipient(settings, a.ship_to, a.mailbox)
    given = {"store": a.store, "order_number": a.order, "description": a.description,
             "source_mailbox": a.mailbox}
    if a.direction:
        given["direction"] = a.direction
    given = {k: v for k, v in given.items() if v is not None}
    out = []
    for raw in a.numbers:
        number = carriers.normalize(raw)
        if not number or len(number) > carriers.MAX_NUMBER_LEN:
            raise LogiError(f"not a tracking number: {raw!r}")
        carrier = _resolve_carrier(number, a.carrier)
        row = conn.execute("SELECT * FROM shipment WHERE carrier=? AND tracking_number=?",
                           (carrier, number)).fetchone()
        created = row is None
        if created:
            values = {"direction": "in", "carrier": carrier, "tracking_number": number,
                      "recipient": recipient, **given}
            row_id = logi_db.write(conn, "shipment", "insert", values)
        else:
            row_id = row["id"]
            change = dict(given)
            if a.recipient or (recipient and not row["recipient"]):
                change["recipient"] = recipient
            if change:
                logi_db.write(conn, "shipment", "update", change, row_id)
        if a.status:
            _apply_event(conn, row_id, {"at": at, "status": a.status, "location": a.location,
                                        "eta": eta, "source": a.source, "source_ref": a.source_ref})
        else:
            current = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
            change = _eta_values(current, eta, a.source)
            if a.location:
                change["location"] = a.location
            if change:
                logi_db.write(conn, "shipment", "update", change, row_id)
        final = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
        out.append({"uid": final["uid"], "tracking_number": number, "carrier": carrier,
                    "created": created, "url": _url(final)})
    return {"shipments": out}


def cmd_event_add(conn, a) -> dict:
    at = _event_time(a.at)
    row = _shipment(conn, a.ref)
    applied = _apply_event(conn, row["id"], {
        "at": at, "status": a.status, "location": a.location, "detail": a.detail,
        "eta": _when(a.eta, "eta"), "source": a.source, "source_ref": a.source_ref})
    uid = conn.execute("SELECT uid FROM shipment_event ORDER BY id DESC LIMIT 1").fetchone()["uid"]
    return {"event": uid, "applied": applied}


def _shipment_dict(row) -> dict:
    return dict(row)


def cmd_shipment_list(conn, a) -> dict:
    found = conn.execute(
        "SELECT * FROM shipment WHERE archived=? AND (? IS NULL OR status=?) AND (? IS NULL OR recipient=?) "
        "AND (? IS NULL OR store=?) AND (? IS NULL OR direction=?) ORDER BY id",
        (1 if a.archived else 0, a.status, a.status, a.recipient, a.recipient, a.store, a.store,
         a.direction, a.direction))
    return {"shipments": [{**_shipment_dict(r), "url": _url(r)} for r in found]}


def cmd_shipment_show(conn, a) -> dict:
    row = _shipment(conn, a.ref)
    events = conn.execute("SELECT * FROM shipment_event WHERE shipment_id=? ORDER BY at DESC, id DESC",
                          (row["id"],)).fetchall()
    return {"shipment": {**_shipment_dict(row), "url": _url(row), "events": [dict(e) for e in events]}}


def cmd_shipment_update(conn, a) -> dict:
    row = _shipment(conn, a.ref)
    change = {"recipient": a.recipient, "store": a.store, "order_number": a.order,
              "order_ref": a.order_ref, "description": a.description, "notes": a.notes,
              "eta": _when(a.eta, "eta"), "carrier": a.carrier}
    change = {k: v for k, v in change.items() if v is not None}
    if "eta" in change:
        change["eta_source"] = "hand"
    if not change:
        raise LogiError("nothing to update")
    logi_db.write(conn, "shipment", "update", change, row["id"])
    return cmd_shipment_show(conn, argparse.Namespace(ref=row["uid"]))


def cmd_shipment_archive(conn, a) -> dict:
    row = _shipment(conn, a.ref)
    logi_db.write(conn, "shipment", "update", {"archived": 1}, row["id"])
    return {"uid": row["uid"], "archived": True}


def cmd_link(conn, a) -> dict:
    found = _carrier_hint(conn, a.ref, a.carrier)
    if len(found) > 1:
        raise LogiError(f"{a.ref} is on more than one carrier; pass --carrier or the uid")
    if found:
        return {"url": _url(found[0])}
    if a.carrier:
        return {"url": carriers.tracking_url(a.carrier, a.ref)}
    guesses = carriers.candidates(a.ref)
    if len(guesses) > 1:
        raise LogiError(f"{a.ref} matches more than one carrier "
                        f"({', '.join(m.carrier for m in guesses)}); pass --carrier")
    return {"url": carriers.tracking_url(guesses[0].carrier, a.ref) if guesses else None}


# ------------------------------------------------------------------ undo, query, export

def cmd_undo(conn, a) -> dict:
    return {"undone": logi_db.undo(conn)}


def _one_select(sql: str) -> str:
    """The statement, if it is exactly one SELECT or WITH; else bad input."""
    stmt = sql.strip()
    if not stmt.endswith(";"):
        stmt += ";"
    first = next((i for i, ch in enumerate(stmt)
                  if ch == ";" and sqlite3.complete_statement(stmt[: i + 1])), None)
    if first is None or stmt[first + 1:].strip():
        raise LogiError("query takes exactly one statement")
    if not re.match(r"(select|with)\b", stmt, re.IGNORECASE):
        raise LogiError("query must begin with SELECT or WITH")
    return stmt[: first + 1]


def cmd_query(conn, a) -> dict:
    stmt = _one_select(a.sql)
    ro = logi_db.connect(readonly=True)  # mode=ro plus query_only: the real guard
    try:
        cur = ro.execute(stmt)
        columns = [d[0] for d in cur.description or ()]
        rows = [[v.hex() if isinstance(v, bytes) else v for v in r] for r in cur.fetchall()]
    except sqlite3.Error as exc:
        raise LogiError(f"query refused: {exc}") from None
    finally:
        ro.close()
    return {"columns": columns, "rows": rows}


def _csv_cell(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str) and value.startswith(CSV_FORMULA_START):
        return "'" + value  # a spreadsheet would run it as a formula
    return value


def _dump_sql(name: str) -> str:
    """`name` comes from sqlite_master, never from input; it is double-quoted all the same."""
    return "SELECT * FROM " + logi_db._quote(name)


def cmd_export(conn, a) -> dict:
    folder = Path(a.csv)
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name")]
    if folder.exists() and not folder.is_dir():
        raise LogiError(f"{folder} is not a folder")
    clash = next((n for n in names if os.path.lexists(folder / f"{n}.csv")), None)
    if clash:
        raise LogiError(f"export never overwrites: {folder / (clash + '.csv')} exists")
    folder.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name in names:
        cur = conn.execute(_dump_sql(name))
        path = folder / f"{name}.csv"
        try:  # mode "x" fails on an existing file and on a symlink; 0600 keeps the data private
            fh = open(path, "x", newline="", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600))
        except FileExistsError:
            raise LogiError(f"export never overwrites: {path} exists") from None
        with fh:
            writer = csv.writer(fh)
            writer.writerow([d[0] for d in cur.description])
            n = 0
            for row in cur:
                writer.writerow([_csv_cell(v) for v in row])
                n += 1
        counts[name] = n
    return {"dir": str(folder), "exported": counts}


# ------------------------------------------------------------------ monitor

def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


def _flags(row, now: datetime, stale_after: timedelta) -> list[str]:
    flags = []
    status = row["status"]
    if row["eta"] and status != "delivered" and _dt(row["eta"]).date() < now.date():
        flags.append("late")
    if status not in ("delivered", "returned"):
        seen = row["last_event_at"] or row["created_at"]
        if seen and now - _dt(seen) > stale_after:
            flags.append("stale")
    if status == "exception":
        flags.append("exception")
    return flags


def _monitor_row(row, now: datetime, stale_after: timedelta) -> dict:
    last = row["last_event_at"]
    return {"uid": row["uid"], "recipient": row["recipient"], "store": row["store"],
            "carrier": row["carrier"], "carrier_name": carriers.CARRIERS.get(row["carrier"]),
            "tracking_number": row["tracking_number"], "url": _url(row), "status": row["status"],
            "status_detail": row["status_detail"], "location": row["location"], "eta": row["eta"],
            "eta_source": row["eta_source"], "delivered_at": row["delivered_at"], "last_event_at": last,
            "age_hours": round(_hours(now - _dt(last)), 1) if last else None,
            "flags": _flags(row, now, stale_after)}


def cmd_monitor(conn, a) -> dict:
    settings = logi_config.load()
    now = _dt(_when(a.now, "now")) if a.now else datetime.now().replace(microsecond=0)
    stale_after = timedelta(days=settings.stale_after_days)
    window = timedelta(hours=settings.arrived_window_hours)
    direction = None if a.direction == "all" else a.direction
    numbers = {carriers.normalize(n) for n in a.number}
    stores = {s.casefold() for s in a.store}
    recipients = {r.casefold() for r in a.recipient}
    found = conn.execute("SELECT * FROM shipment WHERE archived=0 AND (? IS NULL OR direction=?) ORDER BY id",
                         (direction, direction)).fetchall()
    keep = [r for r in found
            if (not numbers or r["tracking_number"] in numbers)
            and (not stores or (r["store"] or "").casefold() in stores)
            and (not recipients or (r["recipient"] or "").casefold() in recipients)]
    en_route = [r for r in keep if r["status"] not in ("delivered", "returned")]
    en_route.sort(key=lambda r: r["last_event_at"] and _dt(r["last_event_at"]) or datetime.min, reverse=True)
    en_route.sort(key=lambda r: (r["eta"] is None, _dt(r["eta"]) if r["eta"] else datetime.min))
    arrived = [r for r in keep if r["status"] == "delivered" and r["delivered_at"]
               and now - _dt(r["delivered_at"]) <= window]
    arrived.sort(key=lambda r: _dt(r["delivered_at"]), reverse=True)
    return {"now": now.isoformat(timespec="seconds"), "window_hours": settings.arrived_window_hours,
            "en_route": [_monitor_row(r, now, stale_after) for r in en_route],
            "arrived": [_monitor_row(r, now, stale_after) for r in arrived]}


# ------------------------------------------------------------------ parser

# -- mail bookkeeping. A delegated mailbox never gets any action but keep: `mail done` is the gate.
OUTCOMES = ("captured", "updated", "no_tracking", "skipped")
DONE_ACTIONS = {"archived": "archive", "trashed": "trash", "kept": "keep"}
CAPTURED = ("captured", "updated")
SINCE_FLOOR_DAYS = 14


def _mailbox(label: str):
    return logi_config.mailbox(logi_config.load(), label)


def _mail_row(conn, label: str, message_id: str):
    return conn.execute("SELECT * FROM mail_seen WHERE mailbox=? AND message_id=?",
                        (label, message_id)).fetchone()


def _mail_action(mb, row) -> tuple[str, str]:
    if row is None or row["outcome"] not in CAPTURED:
        return "keep", "no tracking was captured from this message"
    action = logi_config.policy(mb)
    why = "delegated mailbox: never changed" if mb.delegated else f"after_capture is {action}"
    return action, why


def cmd_mailbox_list(conn, a) -> dict:
    return {"mailboxes": [{"label": m.label, "via": m.via, "url": m.url, "default_for": m.default_for,
                           "policy": logi_config.policy(m), "delegated": m.delegated}
                          for m in logi_config.load().mailboxes]}


def cmd_mail_check(conn, a) -> dict:
    _mailbox(a.mailbox)
    known = {r["message_id"] for r in conn.execute("SELECT message_id FROM mail_seen WHERE mailbox=?",
                                                   (a.mailbox,))}
    return {"new": [m for m in a.message_ids if m not in known],
            "seen": [m for m in a.message_ids if m in known]}


def cmd_mail_seen(conn, a) -> dict:
    _mailbox(a.mailbox)
    if not a.message_id.strip():
        raise LogiError("message id is empty")
    if _mail_row(conn, a.mailbox, a.message_id) is not None:
        return {"recorded": False}
    logi_db.write(conn, "mail_seen", "insert", {"mailbox": a.mailbox, "message_id": a.message_id,
                                                "seen_at": _now(), "outcome": a.outcome})
    return {"recorded": True}


def cmd_mail_since(conn, a) -> dict:
    _mailbox(a.mailbox)
    today = date.fromisoformat(_when(a.today, "today")) if a.today else date.today()
    floor = today - timedelta(days=SINCE_FLOOR_DAYS)
    latest = conn.execute("SELECT MAX(substr(seen_at, 1, 10)) AS d FROM mail_seen WHERE mailbox=?",
                          (a.mailbox,)).fetchone()["d"]
    since = max(date.fromisoformat(latest) - timedelta(days=1), floor) if latest else floor
    return {"since": since.isoformat()}


def cmd_mail_policy(conn, a) -> dict:
    mb = _mailbox(a.mailbox)
    if a.message_id is None:
        return {"mailbox": a.mailbox, "action": logi_config.policy(mb),
                "reason": "delegated mailbox: never changed" if mb.delegated else "after_capture setting"}
    action, reason = _mail_action(mb, _mail_row(conn, a.mailbox, a.message_id))
    return {"mailbox": a.mailbox, "action": action, "reason": reason}


def cmd_mail_actions(conn, a) -> dict:
    mb = _mailbox(a.mailbox)
    found = conn.execute("SELECT * FROM mail_seen WHERE mailbox=? AND action IS NULL AND outcome IN (?, ?) "
                         "ORDER BY id", (a.mailbox, *CAPTURED)).fetchall()
    return {"mailbox": a.mailbox,
            "actions": [{"message_id": r["message_id"], "action": _mail_action(mb, r)[0]} for r in found]}


def cmd_mail_done(conn, a) -> dict:
    mb = _mailbox(a.mailbox)
    row = _mail_row(conn, a.mailbox, a.message_id)
    if row is None:
        raise LogiError(f"message not recorded: {a.message_id}")
    if row["action"] is not None:
        raise LogiError(f"action already recorded: {row['action']}")
    allowed, _ = _mail_action(mb, row)
    if DONE_ACTIONS[a.action] != allowed:
        raise LogiError(f"policy for this message is {allowed}; refusing {a.action}")
    logi_db.write(conn, "mail_seen", "update", {"action": a.action}, row["id"])
    return {"mailbox": a.mailbox, "message_id": a.message_id, "action": a.action}


def build_parser() -> argparse.ArgumentParser:
    """One subparser per command; later command groups (monitor, mail, lifecycle) add theirs here."""
    root = _Parser(prog="logi", description="Package tracking and shipments.")
    top = root.add_subparsers(dest="command", required=True, parser_class=_Parser)

    def group(name: str):
        return top.add_parser(name).add_subparsers(dest="sub", required=True, parser_class=_Parser)

    # -- detect
    p = top.add_parser("detect")
    p.add_argument("text", help="free text; every tracking number in it is reported, nothing is written")
    p.set_defaults(fn=cmd_detect, no_db=True)

    # -- track, event
    track = group("track")
    p = track.add_parser("add")
    p.add_argument("numbers", nargs="+", metavar="number")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.add_argument("--recipient")
    p.add_argument("--store")
    p.add_argument("--order")
    p.add_argument("--description")
    p.add_argument("--direction", choices=DIRECTIONS)
    p.add_argument("--mailbox")
    p.add_argument("--ship-to", dest="ship_to", help="address text used to guess the recipient")
    p.add_argument("--eta")
    p.add_argument("--status")
    p.add_argument("--location")
    p.add_argument("--at")
    p.add_argument("--source", choices=SOURCES, default="hand")
    p.add_argument("--source-ref", dest="source_ref")
    p.set_defaults(fn=cmd_track_add)

    event = group("event")
    p = event.add_parser("add")
    p.add_argument("ref")
    p.add_argument("--status", required=True)
    p.add_argument("--location")
    p.add_argument("--detail")
    p.add_argument("--at")
    p.add_argument("--eta")
    p.add_argument("--source", choices=SOURCES, required=True)
    p.add_argument("--source-ref", dest="source_ref")
    p.set_defaults(fn=cmd_event_add)

    # -- shipment, link
    ship = group("shipment")
    p = ship.add_parser("list")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--recipient")
    p.add_argument("--store")
    p.add_argument("--direction", choices=DIRECTIONS)
    p.add_argument("--archived", action="store_true")
    p.set_defaults(fn=cmd_shipment_list)
    p = ship.add_parser("show")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_shipment_show)
    p = ship.add_parser("update")
    p.add_argument("ref")
    for flag in ("recipient", "store", "order", "description", "notes", "eta"):
        p.add_argument(f"--{flag}")
    p.add_argument("--order-ref", dest="order_ref")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.set_defaults(fn=cmd_shipment_update)
    p = ship.add_parser("archive")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_shipment_archive)

    p = top.add_parser("link")
    p.add_argument("ref", help="a shipment ref or a tracking number")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.set_defaults(fn=cmd_link)

    # -- monitor
    p = top.add_parser("monitor")
    p.add_argument("--number", action="append", default=[])
    p.add_argument("--store", action="append", default=[])
    p.add_argument("--recipient", action="append", default=[])
    p.add_argument("--direction", choices=(*DIRECTIONS, "all"), default="in")
    p.add_argument("--now", help="ISO 8601 time to treat as now (tests)")
    p.set_defaults(fn=cmd_monitor)

    # -- mailbox, mail
    mbx = group("mailbox")
    mbx.add_parser("list").set_defaults(fn=cmd_mailbox_list)
    mail = group("mail")
    p = mail.add_parser("check")
    p.add_argument("mailbox")
    p.add_argument("message_ids", nargs="+", metavar="message_id")
    p.set_defaults(fn=cmd_mail_check)
    p = mail.add_parser("seen")
    p.add_argument("mailbox")
    p.add_argument("message_id")
    p.add_argument("--outcome", required=True, choices=OUTCOMES)
    p.set_defaults(fn=cmd_mail_seen)
    p = mail.add_parser("since")
    p.add_argument("mailbox")
    p.add_argument("--today", help="ISO 8601 date to treat as today (tests)")
    p.set_defaults(fn=cmd_mail_since)
    p = mail.add_parser("policy")
    p.add_argument("mailbox")
    p.add_argument("message_id", nargs="?")
    p.set_defaults(fn=cmd_mail_policy)
    p = mail.add_parser("actions")
    p.add_argument("mailbox")
    p.set_defaults(fn=cmd_mail_actions)
    p = mail.add_parser("done")
    p.add_argument("mailbox")
    p.add_argument("message_id")
    p.add_argument("--action", required=True, choices=tuple(DONE_ACTIONS))
    p.set_defaults(fn=cmd_mail_done)

    # -- undo, query, export
    top.add_parser("undo").set_defaults(fn=cmd_undo)
    p = top.add_parser("query")
    p.add_argument("sql", help="one SELECT or WITH statement; read-only")
    p.set_defaults(fn=cmd_query)
    p = top.add_parser("export")
    p.add_argument("--csv", required=True, help="a folder; one CSV per table and view, never overwritten")
    p.set_defaults(fn=cmd_export)
    return root


def main(argv: list[str] | None = None) -> int:
    conn = None
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as exc:  # --help
            return int(exc.code or 0)
        if not getattr(args, "no_db", False):
            conn = logi_db.connect()
        result = args.fn(conn, args)
        if conn is not None:
            conn.commit()
    except LogiError as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except (LogiDbError, sqlite3.Error, OSError) as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": f"database error: {exc}"}), file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

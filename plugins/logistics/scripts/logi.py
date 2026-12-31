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
import informed  # noqa: E402
import logi_config  # noqa: E402
import logi_db  # noqa: E402
import purchase_event  # noqa: E402
from logi_db import LogiDbError, LogiError  # noqa: E402

CLOSED_STATUSES = ("delivered", "returned")  # a shipment in one of these is not moved by a package-less mail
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
    if row["tracking_number"] is None:
        return None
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


def _place(city: str | None, state: str | None) -> tuple[str | None, str | None]:
    """Validate a destination: a city name and a 2 to 3 letter state, never an address."""
    city = city.strip() if city else None
    state = state.strip().upper() if state else None
    if city and (len(city) > 60 or re.search(r"\d", city)):
        raise LogiError("destination city must be a city name, never an address")
    if state and not re.fullmatch(r"[A-Z]{2,3}", state):
        raise LogiError("destination state must be 2 or 3 letters")
    return city or None, state or None


def _check_page_location(source: str | None, location: str | None, detail: str | None = None) -> None:
    if source == "carrier_page" and location and re.search(r"\d", location):
        raise LogiError("a carrier page location is City, ST only, never a street or ZIP")
    if source == "carrier_page" and detail and re.search(r"\d", detail):
        raise LogiError("a carrier page detail holds no street, house number, ZIP or PIN")


def _apply_event(conn, shipment_id: int, values: dict) -> bool:
    """Insert the event; apply it to the shipment only if it is not older than the last applied event.

    `values` keys: at, status, location, detail, eta, source, source_ref. Returns whether it applied.
    """
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (shipment_id,)).fetchone()
    if row is None:
        raise LogiError(f"shipment {shipment_id} not found")
    at = values.get("at") or _now()
    _check_page_location(values.get("source"), values.get("location"), values.get("detail"))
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
        change["exception_kind"] = None  # a kind belongs to one exception; the caller sets a new one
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
                        for m in carriers.detect(a.text[:100_000])]}


def cmd_track_add(conn, a) -> dict:
    at = _event_time(a.at) if (a.status or a.at) else None
    eta = _when(a.eta, "eta")
    if a.status and a.status not in STATUSES:
        raise LogiError(f"status must be one of: {', '.join(STATUSES)}")
    _check_page_location(a.source, a.location)
    city, state = _place(a.destination_city, a.destination_state)
    settings = logi_config.load()
    recipient = a.recipient or logi_config.guess_recipient(settings, a.ship_to, a.mailbox)
    given = {"store": a.store, "order_number": a.order, "description": a.description,
             "source_mailbox": a.mailbox, "destination_city": city, "destination_state": state}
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


# -- USPS Informed Delivery digest. A catch-all: most of its packages are already tracked, so each number is
# looked up first and a known shipment is only filled in or moved forward, never added twice.
INFORMED_STATUS = {"today": "out_for_delivery", "soon": "in_transit", "awaiting": "pre_transit",
                   "outbound": "pre_transit"}
OPEN_RANK = {"unknown": 0, "pre_transit": 1, "in_transit": 2, "out_for_delivery": 3}
ZIP_PREFIX_LENGTHS = (8, 12)  # USPS prints some numbers with 420 and a 5 or 9 digit ZIP in front


def same_number(a: str, b: str) -> bool:
    if a == b:
        return True
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return (longer.startswith("420") and longer.endswith(shorter)
            and len(longer) - len(shorter) in ZIP_PREFIX_LENGTHS)


def find_known(conn, number: str):
    """The tracked shipment with this number, under any carrier, archived ones included; else None."""
    tail = number[-10:]
    found = conn.execute("SELECT * FROM shipment WHERE tracking_number LIKE ? ORDER BY id",
                         ("%" + tail,)).fetchall()
    return next((r for r in found if same_number(carriers.normalize(r["tracking_number"]), number)), None)


def _informed_package(conn, pkg: dict, at: str, a, recipient: str | None) -> dict:
    number = carriers.normalize(pkg["tracking_number"])
    status = INFORMED_STATUS[pkg["section"]]
    event = {"at": at, "status": status, "eta": pkg["eta"], "source": "email", "source_ref": a.message_id}
    row = find_known(conn, number)
    if row is None:
        values = {"direction": "out" if pkg["section"] == "outbound" else "in", "carrier": "usps",
                  "tracking_number": number, "recipient": recipient, "store": pkg["sender"],
                  "source_mailbox": a.mailbox}
        row_id = logi_db.write(conn, "shipment", "insert", {k: v for k, v in values.items() if v is not None})
        _apply_event(conn, row_id, event)
        result = "created"
    else:
        row_id = row["id"]
        if pkg["sender"] and not row["store"]:
            logi_db.write(conn, "shipment", "update", {"store": pkg["sender"]}, row_id)
        row = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
        if row["archived"] or row["status"] not in OPEN_RANK:
            result = "unchanged"  # delivered, returned, an exception or archived: the digest never overrides it
        elif OPEN_RANK[status] > OPEN_RANK[row["status"]]:
            result = "advanced" if _apply_event(conn, row_id, event) else "unchanged"
        else:
            eta = _eta_values(row, pkg["eta"], "email")
            if eta:
                logi_db.write(conn, "shipment", "update", eta, row_id)
            result = "eta" if eta else "unchanged"
    final = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
    return {"uid": final["uid"], "tracking_number": final["tracking_number"], "section": pkg["section"],
            "result": result, "status": final["status"], "url": _url(final)}


def cmd_informed_parse(conn, a) -> dict:
    try:
        return informed.parse(informed.read_html(a.file), _iso_date(a.date, "date"))
    except informed.DigestError as exc:
        raise LogiError(str(exc)) from None


def cmd_informed_sync(conn, a) -> dict:
    mb = _mailbox(a.mailbox)
    if not a.message_id.strip():
        raise LogiError("message id is empty")
    seen = _mail_row(conn, a.mailbox, a.message_id)
    if seen is not None and seen["outcome"] in CAPTURED:
        return {"synced": False, "reason": "this digest was already synced", "packages": []}
    at = _event_time(a.at)
    try:
        parsed = informed.parse(informed.read_html(a.file), _iso_date(a.date, "date"))
    except informed.DigestError as exc:
        raise LogiError(str(exc)) from None
    recipient = logi_config.guess_recipient(logi_config.load(), None, a.mailbox)
    rows = [_informed_package(conn, pkg, at, a, recipient) for pkg in parsed["packages"]]
    outcome = "captured" if any(r["result"] == "created" for r in rows) else "updated"
    if seen is None:
        logi_db.write(conn, "mail_seen", "insert", {"mailbox": a.mailbox, "message_id": a.message_id,
                                                    "seen_at": _now(), "outcome": outcome, "kind": "informed"})
    else:  # an older scan marked it no_tracking before digests were understood
        logi_db.write(conn, "mail_seen", "update", {"outcome": outcome, "kind": "informed"}, seen["id"])
    counts = {k: sum(1 for r in rows if r["result"] == k) for k in ("created", "advanced", "eta", "unchanged")}
    return {"synced": True, "outcome": outcome, "action": _mail_action(mb, _mail_row(conn, a.mailbox,
            a.message_id))[0], "counts": counts, "packages": rows}


LIFECYCLE_TO_SHIPMENT = {
    "SHIPPED": "pre_transit", "IN_TRANSIT": "in_transit", "OUT_FOR_DELIVERY": "out_for_delivery",
    "DELIVERED": "delivered", "RETURNED": "returned", "DELAYED": "exception", "ON_HOLD": "exception",
    "DELIVERY_ATTEMPTED": "exception", "AVAILABLE_FOR_PICKUP": "exception", "LOST": "exception",
    "DAMAGED": "exception"}
STATUS_EXCEPTION_KIND = {"DELAYED": "delayed", "ON_HOLD": "on_hold", "DELIVERY_ATTEMPTED": "attempted",
                         "AVAILABLE_FOR_PICKUP": "pickup", "LOST": "lost", "DAMAGED": "damaged"}


def find_shipment(conn, store, order_number, carrier, tracking_number, package_index):
    """The shipment an event refers to: by (carrier, number); else by the order, never guessing between packages.

    Order tiers: the event's package index when it gave one; else the order's one inbound shipment, when the
    event gave no index or that shipment's index is the same or NULL. When the event carries a number, an order
    tier only takes a shipment with no number or the same number. With several shipments, no index and no
    number, the order's single shipment still open (not delivered or returned) is taken; otherwise none.
    """
    if tracking_number:
        row = conn.execute("SELECT * FROM shipment WHERE carrier=? AND tracking_number=?",
                           (carrier, tracking_number)).fetchone()
        if row is not None:
            return row
    if store is None or order_number is None:
        return None
    if package_index is not None:
        row = conn.execute("SELECT * FROM shipment WHERE store=? AND order_number=? AND package_index=? "
                           "AND (? IS NULL OR tracking_number IS NULL OR tracking_number=?)",
                           (store, order_number, package_index, tracking_number, tracking_number)).fetchone()
        if row is not None:
            return row
    rows = conn.execute("SELECT * FROM shipment WHERE store=? AND order_number=? AND direction='in'",
                        (store, order_number)).fetchall()
    if len(rows) > 1 and package_index is None and not tracking_number:
        open_rows = [r for r in rows if r["status"] not in CLOSED_STATUSES]
        return open_rows[0] if len(open_rows) == 1 else None
    if len(rows) != 1:
        return None
    row = rows[0]
    if package_index is not None and row["package_index"] not in (None, package_index):
        return None
    if tracking_number and row["tracking_number"] not in (None, tracking_number):
        return None
    return row


def cmd_intake(conn, a) -> dict:
    try:
        event = purchase_event.load_event(a.file)
    except purchase_event.EventError as exc:
        raise LogiError(str(exc)) from None
    if event["channel"] != "email":
        raise LogiError("bad_value: channel (logistics takes email events only)")
    ship = event["shipment"]
    status = LIFECYCLE_TO_SHIPMENT.get(event["status"])
    if status is None:
        return {"event": event["id"], "shipment": None, "written": False}
    if ship is None:
        ship = {"carrier": None, "tracking_number": None, "package_index": None, "package_count": None,
                "eta": None, "items": None}
    seen = conn.execute("SELECT s.* FROM shipment_event e JOIN shipment s ON s.id = e.shipment_id "
                        "WHERE e.source_ref=? LIMIT 1", (event["id"],)).fetchone()
    if seen is not None:
        return {"event": event["id"], "shipment": {
            "uid": seen["uid"], "carrier": seen["carrier"], "tracking_number": seen["tracking_number"],
            "package_index": seen["package_index"], "created": False, "applied": False, "seen": True},
            "written": False}
    number = carriers.normalize(ship["tracking_number"]) if ship["tracking_number"] else None
    number = number or None
    if number and len(number) > carriers.MAX_NUMBER_LEN:
        raise LogiError("bad_value: shipment.tracking_number")
    carrier = (ship["carrier"] or "").strip().lower() or None
    if carrier not in carriers.CARRIERS:
        carrier = None
    if carrier is None and number:
        try:
            carrier = _resolve_carrier(number, None)
        except LogiError:
            carrier = None
    carrier = carrier or "other"
    index = ship["package_index"]
    row = find_shipment(conn, event["store"], event["order_number"], carrier, number, index)
    created = row is None
    if created:
        taken = 0
        if event["store"] is not None and event["order_number"] is not None:
            taken = conn.execute("SELECT COUNT(*) FROM shipment WHERE store=? AND order_number=? "
                                 "AND direction='in'", (event["store"], event["order_number"])).fetchone()[0]
            clash = index is not None and conn.execute(
                "SELECT 1 FROM shipment WHERE store=? AND order_number=? AND package_index=?",
                (event["store"], event["order_number"], index)).fetchone()
        else:
            clash = False
            if event["shipment"] is None and number is None:
                return {"event": event["id"], "shipment": None, "written": False}
        if taken and index is None and number is None:
            return {"event": event["id"], "shipment": None, "written": False}
        index = None if clash else (index if index is not None else (None if taken else 1))
    if a.dry_run:
        return {"event": event["id"], "dry_run": True, "shipment": {
            "uid": None if created else row["uid"], "carrier": carrier, "tracking_number": number,
            "package_index": index, "created": created, "applied": False}, "written": False}
    if created:
        recipient = logi_config.guess_recipient(logi_config.load(), None, event["mailbox"])
        values = {"direction": "in", "carrier": carrier, "tracking_number": number, "recipient": recipient,
                  "store": event["store"], "order_number": event["order_number"], "package_index": index,
                  "package_count": ship["package_count"], "source_mailbox": event["mailbox"]}
        row_id = logi_db.write(conn, "shipment", "insert", {k: v for k, v in values.items() if v is not None})
    else:
        row_id = row["id"]
        change = {}
        if number and row["tracking_number"] is None:
            change.update({"tracking_number": number, "carrier": carrier})
        if ship["package_count"] and row["package_count"] != ship["package_count"]:
            change["package_count"] = ship["package_count"]
        if change:
            logi_db.write(conn, "shipment", "update", change, row_id)
    applied = _apply_event(conn, row_id, {
        "at": event["at"], "status": status, "detail": event["detail"], "eta": ship["eta"],
        "source": "email", "source_ref": event["id"]})
    if applied:
        kind = event["exception"] or STATUS_EXCEPTION_KIND.get(event["status"])
        logi_db.write(conn, "shipment", "update", {"exception_kind": kind}, row_id)
    final = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
    return {"event": event["id"], "shipment": {
        "uid": final["uid"], "carrier": final["carrier"], "tracking_number": final["tracking_number"],
        "package_index": final["package_index"], "created": created, "applied": applied}, "written": True}


def cmd_events_dir(conn, a) -> dict:
    """Print the folder where event files are written for `inv.py intake --pending-dir`. Creates it (0700) when
    missing, so unlike the other lookups this is not read-only."""
    folder = purchase_event.events_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        raise LogiError("cannot create the events folder") from None
    tags, warnings = purchase_event.configured_tags()
    out = {"events_dir": str(folder), "tags": tags}
    if warnings:
        out["warnings"] = warnings
    return out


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
    city, state = _place(a.destination_city, a.destination_state)
    change = {"recipient": a.recipient, "store": a.store, "order_number": a.order,
              "order_ref": a.order_ref, "description": a.description, "notes": a.notes,
              "eta": _when(a.eta, "eta"), "carrier": a.carrier,
              "destination_city": city, "destination_state": state}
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
    package = (f"{row['package_index']} of {row['package_count']}"
               if row["package_index"] is not None and row["package_count"] is not None else None)
    return {"uid": row["uid"], "recipient": row["recipient"], "store": row["store"],
            "direction": row["direction"], "package": package,
            "carrier": row["carrier"], "carrier_name": carriers.CARRIERS.get(row["carrier"]),
            "tracking_number": row["tracking_number"], "url": _url(row), "status": row["status"],
            "status_detail": row["status_detail"], "location": row["location"], "eta": row["eta"],
            "eta_source": row["eta_source"], "delivered_at": row["delivered_at"], "last_event_at": last,
            "age_hours": round(_hours(now - _dt(last)), 1) if last else None,
            "flags": _flags(row, now, stale_after),
            "destination_city": row["destination_city"], "destination_state": row["destination_state"]}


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
    arrived = [r for r in keep if r["status"] == "delivered" and r["delivered_at"] and not r["received_at"]
               and now - _dt(r["delivered_at"]) <= window]
    arrived.sort(key=lambda r: _dt(r["delivered_at"]), reverse=True)
    board = {"now": now.isoformat(timespec="seconds"), "window_hours": settings.arrived_window_hours,
             "en_route": [_monitor_row(r, now, stale_after) for r in en_route],
             "arrived": [_monitor_row(r, now, stale_after) for r in arrived]}
    if not a.collector:
        return board
    return {"schema": "cta.logistics.board", "version": 1, "ok": True, "errors": [], **board}


def cmd_refresh_report(conn, a) -> dict:
    since = _when(a.since, "since")
    if len(since) <= 10:
        raise LogiError("--since needs a time, not a date")
    blocked = {carriers.normalize(n) for n in a.blocked}
    numbers = {carriers.normalize(n) for n in a.number}
    stores = {x.casefold() for x in a.store}
    recipients = {x.casefold() for x in a.recipient}
    refreshed = {r["shipment_id"] for r in conn.execute(
        "SELECT DISTINCT shipment_id FROM shipment_event WHERE source='carrier_page' AND created_at >= ?", (since,))}
    found = conn.execute("SELECT * FROM shipment WHERE archived=0 AND tracking_number IS NOT NULL "
                         "AND status NOT IN ('delivered', 'returned') ORDER BY id").fetchall()
    rows, counts = [], {"refreshed": 0, "unchanged": 0, "blocked": 0}
    for r in found:
        if _url(r) is None:
            continue
        if ((numbers and r["tracking_number"] not in numbers)
                or (stores and (r["store"] or "").casefold() not in stores)
                or (recipients and (r["recipient"] or "").casefold() not in recipients)):
            continue
        state = ("blocked" if a.browser == "none" or r["tracking_number"] in blocked
                 else "refreshed" if r["id"] in refreshed else "unchanged")
        counts[state] += 1
        rows.append({"uid": r["uid"], "tracking_number": r["tracking_number"], "carrier": r["carrier"],
                     "direction": r["direction"], "refresh": state})
    return {"schema": "cta.logistics.refresh", "version": 1, "ok": True, "errors": [], "browser": a.browser,
            "since": since, "rows": rows, "counts": counts}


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
    if "kind" in row.keys() and row["kind"] == "informed":
        if mb.delegated or mb.via != "gmail":
            return "keep", "delegated mailbox: never changed"
        return "trash", "an Informed Delivery digest is trashed once synced"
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


def _iso_date(text: str, what: str) -> date:
    """A plain YYYY-MM-DD date, nothing else."""
    raw = text.strip() if isinstance(text, str) else ""
    try:
        if len(raw) != 10:
            raise ValueError
        return date.fromisoformat(raw)
    except ValueError:
        raise LogiError(f"{what} must be a date as YYYY-MM-DD: {text!r}") from None


def cmd_mail_since(conn, a) -> dict:
    _mailbox(a.mailbox)
    today = date.fromisoformat(_when(a.today, "today")) if a.today else date.today()
    if a.from_date is not None:
        start = _iso_date(a.from_date, "from")
        if start > today:
            raise LogiError(f"from is after today: {start.isoformat()}")
        return {"since": start.isoformat()}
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


def _clean(text: str) -> str:
    """One error line: control characters removed, at most 200 characters."""
    return "".join(c for c in text if c.isprintable())[:200]


INFORMED_RESULTS = ("none", "failed")


def _informed_result(conn, mb, since: str, down: dict, given: dict):
    """The Informed Delivery step's result for one mailbox: a gmail mailbox must sync a digest or say why not."""
    if mb.via != "gmail" or mb.label in down:
        return None
    synced = conn.execute("SELECT 1 FROM mail_seen WHERE mailbox=? AND kind='informed' AND seen_at >= ?",
                          (mb.label, since)).fetchone()
    return "synced" if synced else given.get(mb.label, "not_run")


def cmd_mail_summary(conn, a) -> dict:
    since = _when(a.since, "since")
    down = {}
    for item in a.unreachable:
        label, _, reason = item.partition("=")
        _mailbox(label)
        down[label] = reason
    informed_given = {}
    for item in a.informed:
        label, _, result = item.partition("=")
        _mailbox(label)
        if result not in INFORMED_RESULTS:
            raise LogiError(f"informed result must be one of {', '.join(INFORMED_RESULTS)}: {_clean(result)}")
        informed_given[label] = result
    errors = [_clean(f"mailbox {label} unreachable: {reason}") for label, reason in down.items()]
    mailboxes = []
    for mb in logi_config.load().mailboxes:
        found = conn.execute("SELECT outcome, action FROM mail_seen WHERE mailbox=? AND seen_at >= ?",
                             (mb.label, since)).fetchall()
        entry = {"label": mb.label, "read": len(found)}
        entry.update({o: sum(1 for r in found if r["outcome"] == o) for o in OUTCOMES if o != "skipped"})
        entry["skipped"] = sum(1 for r in found if r["outcome"] == "skipped")
        entry.update({k: sum(1 for r in found if r["action"] == k) for k in DONE_ACTIONS})
        entry["reachable"] = mb.label not in down
        entry["informed"] = _informed_result(conn, mb, since, down, informed_given)
        if entry["informed"] == "not_run":
            errors.append(f"mailbox {mb.label}: Informed Delivery step not run")
        elif entry["informed"] == "failed":
            errors.append(f"mailbox {mb.label}: Informed Delivery digest did not parse")
        mailboxes.append(entry)
    return {"schema": "cta.logistics.scan", "version": 1, "ok": not errors, "errors": errors,
            "since": since, "mailboxes": mailboxes}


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


RELEASE_OUTCOMES = ("no_tracking", "skipped")


def cmd_mail_release(conn, a) -> dict:
    """Forget mail that gave no tracking so the next scan reads it again. Captured mail is never released."""
    _mailbox(a.mailbox)
    since = _iso_date(a.since, "since") if a.since is not None else None
    if since is None:
        raise LogiError("since is required (YYYY-MM-DD)")
    if since > date.today():
        raise LogiError(f"since is in the future: {since.isoformat()}")
    found = conn.execute("SELECT id, message_id FROM mail_seen WHERE mailbox=? AND outcome=? AND seen_at >= ? "
                         "ORDER BY id", (a.mailbox, a.outcome, since.isoformat())).fetchall()
    if not a.dry_run:
        for r in found:
            logi_db.write(conn, "mail_seen", "delete", {}, r["id"])
    return {"mailbox": a.mailbox, "since": since.isoformat(), "outcome": a.outcome,
            "released": len(found), "message_ids": [r["message_id"] for r in found],
            "search_from": since.isoformat()}


# ------------------------------------------------------------------ receive, ship, return, quote, reconcile

CONDITIONS = ("ok", "damaged", "missing_items", "wrong_item")
REFUND_STATUSES = ("pending", "refunded", "denied")
MONEY = re.compile(r"(~?)\$(\d+)(?:\.(\d{2}))?")  # same rule as the inventory plugin's parse_money
INVENTORY_ORDER_COLUMNS = {"uid", "label", "order_number", "received_on"}


def _money(text) -> tuple[int, bool]:
    """`"$18.99"` -> (1899, False); `"~$0.64"` -> (64, True). Anything else is bad input."""
    m = MONEY.fullmatch(text.strip()) if isinstance(text, str) else None
    if m is None:
        raise LogiError(f"not a money amount: {text!r} (use $18.99 or ~$18.99)")
    return int(m.group(2)) * 100 + int(m.group(3) or 0), bool(m.group(1))


def cmd_receive(conn, a) -> dict:
    row = _shipment(conn, a.ref)
    at = _event_time(a.at)
    change = {"received_at": at, "condition": a.condition}
    if a.notes is not None:
        change["notes"] = a.notes
    logi_db.write(conn, "shipment", "update", change, row["id"])
    if row["status"] != "delivered":
        _apply_event(conn, row["id"], {"at": at, "status": "delivered", "source": "hand"})
    return {"uid": row["uid"], "received_at": at, "condition": a.condition}


def cmd_ship_add(conn, a) -> dict:
    number = carriers.normalize(a.number)
    if not number or len(number) > carriers.MAX_NUMBER_LEN:
        raise LogiError(f"not a tracking number: {a.number!r}")
    carrier = _resolve_carrier(number, a.carrier)
    if conn.execute("SELECT 1 FROM shipment WHERE carrier=? AND tracking_number=?", (carrier, number)).fetchone():
        raise LogiError(f"shipment already exists: {number}")
    description = "; ".join(p for p in (f"To {a.to_label}" if a.to_label else None, a.description) if p) or None
    city, state = _place(a.destination_city, a.destination_state)
    values = {"direction": "out", "carrier": carrier, "tracking_number": number, "service": a.service,
              "description": description, "order_number": a.order, "recipient": a.to_label,
              "destination_city": city, "destination_state": state,
              "cost_cents": _money(a.cost)[0] if a.cost is not None else None}
    row_id = logi_db.write(conn, "shipment", "insert", {k: v for k, v in values.items() if v is not None})
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
    return {"uid": row["uid"], "tracking_number": number, "carrier": carrier, "url": _url(row)}


def cmd_return_add(conn, a) -> dict:
    original = _shipment(conn, a.of)
    if a.number:
        number = carriers.normalize(a.number)
        if not number or len(number) > carriers.MAX_NUMBER_LEN:
            raise LogiError(f"not a tracking number: {a.number!r}")
        carrier = _resolve_carrier(number, a.carrier)
    else:
        number, carrier = "RETURN-" + original["uid"][:8], a.carrier or "other"
    if conn.execute("SELECT 1 FROM shipment WHERE carrier=? AND tracking_number=?", (carrier, number)).fetchone():
        raise LogiError(f"shipment already exists: {number}")
    values = {"direction": "return", "carrier": carrier, "tracking_number": number,
              "return_of": original["uid"], "rma": a.rma, "return_by": _when(a.return_by, "return-by"),
              "refund_status": a.refund_status, "store": original["store"],
              "order_number": original["order_number"], "order_ref": original["order_ref"]}
    row_id = logi_db.write(conn, "shipment", "insert", {k: v for k, v in values.items() if v is not None})
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (row_id,)).fetchone()
    return {"uid": row["uid"], "return_of": original["uid"], "tracking_number": number, "carrier": carrier,
            "url": _url(row)}


def cmd_return_update(conn, a) -> dict:
    row = _shipment(conn, a.ref)
    if row["direction"] != "return":
        raise LogiError(f"not a return: {a.ref}")
    change = {"rma": a.rma, "return_by": _when(a.return_by, "return-by"), "refund_status": a.refund_status}
    if a.number:
        number = carriers.normalize(a.number)
        if not number or len(number) > carriers.MAX_NUMBER_LEN:
            raise LogiError(f"not a tracking number: {a.number!r}")
        change["tracking_number"] = number
        if not a.carrier and row["carrier"] == "other":
            guesses = carriers.candidates(number)
            if len(guesses) == 1:
                change["carrier"] = guesses[0].carrier
    if a.carrier:
        change["carrier"] = a.carrier
    change = {k: v for k, v in change.items() if v is not None}
    if not change:
        raise LogiError("nothing to update")
    logi_db.write(conn, "shipment", "update", change, row["id"])
    return cmd_shipment_show(conn, argparse.Namespace(ref=row["uid"]))


def cmd_quote_add(conn, a) -> dict:
    cents, tilde = _money(a.price)
    values = {"carrier": a.carrier, "service": a.service, "price_cents": cents,
              "is_estimate": 1 if (a.estimate or tilde) else 0, "days": a.days, "from_zip": a.from_zip,
              "to_zip": a.to_zip, "weight_oz": a.weight_oz, "dims": a.dims, "source_url": a.source_url,
              "quoted_at": _now()}
    row_id = logi_db.write(conn, "quote", "insert", {k: v for k, v in values.items() if v is not None})
    return {"uid": conn.execute("SELECT uid FROM quote WHERE id=?", (row_id,)).fetchone()["uid"],
            "price_cents": cents}


def cmd_quote_list(conn, a) -> dict:
    if a.last < 1:
        raise LogiError("--last must be at least 1")
    newest = conn.execute("SELECT from_zip, to_zip, weight_oz FROM quote ORDER BY id DESC LIMIT 1").fetchone()
    if newest is None:
        return {"quotes": []}
    found = conn.execute(
        "SELECT * FROM quote WHERE from_zip IS ? AND to_zip IS ? AND weight_oz IS ? "
        "ORDER BY price_cents, id LIMIT ?",
        (newest["from_zip"], newest["to_zip"], newest["weight_oz"], a.last)).fetchall()
    return {"quotes": [dict(r) for r in found]}


def _brief(row) -> dict:
    return {"uid": row["uid"], "tracking_number": row["tracking_number"], "carrier": row["carrier"],
            "order_number": row["order_number"], "order_ref": row["order_ref"]}


def _inventory_orders():
    """Rows of the inventory plugin's purchase_order, read-only; None if no database or an unexpected shape."""
    path = logi_db.inventory_db_path()
    if path is None:
        return None
    try:
        inv = logi_db.connect(path, readonly=True)
    except sqlite3.Error:
        return None
    try:
        cols = {r[0] for r in inv.execute("SELECT name FROM pragma_table_info('purchase_order')")}
        if not INVENTORY_ORDER_COLUMNS <= cols:
            return None
        return inv.execute("SELECT uid, label, order_number, received_on FROM purchase_order").fetchall()
    except sqlite3.Error:
        return None
    finally:
        inv.close()


def cmd_reconcile(conn, a) -> dict:
    since = _when(a.since, "since")
    found = conn.execute("SELECT * FROM shipment WHERE archived=0 AND (? IS NULL OR substr(created_at, 1, 10) >= ?)"
                         " ORDER BY id", (since, since)).fetchall()
    orders = _inventory_orders()
    out = {"inventory": orders is not None, "orders_without_shipment": [], "delivered_not_received": [
        _brief(r) for r in found if r["direction"] == "in" and r["status"] == "delivered" and not r["received_at"]],
        "shipments_without_order": [], "dangling_refs": [],
        "returns_open": [_brief(r) for r in found if r["direction"] == "return"
                         and r["refund_status"] in (None, "pending")]}
    if orders is None:
        return out
    uids = {o["uid"] for o in orders}
    numbers = {o["order_number"] for o in orders if o["order_number"]}
    ship_refs = {r["order_ref"] for r in found if r["order_ref"]}
    ship_numbers = {r["order_number"] for r in found if r["order_number"]}
    out["orders_without_shipment"] = [
        {"uid": o["uid"], "label": o["label"], "order_number": o["order_number"]} for o in orders
        if not o["received_on"] and o["uid"] not in ship_refs
        and not (o["order_number"] and o["order_number"] in ship_numbers)]
    out["dangling_refs"] = [_brief(r) for r in found if r["order_ref"] and r["order_ref"] not in uids]
    out["shipments_without_order"] = [
        _brief(r) for r in found if r["direction"] == "in" and not r["order_ref"]
        and not (r["order_number"] and r["order_number"] in numbers)]
    return out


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
    p.add_argument("--destination-city", dest="destination_city", help="city only, never an address")
    p.add_argument("--destination-state", dest="destination_state", help="2 or 3 letters, never an address")
    p.set_defaults(fn=cmd_track_add)

    p = top.add_parser("intake")
    p.add_argument("--file", required=True, help="path to a cta.purchase.event JSON file")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="validate and print, write nothing")
    p.set_defaults(fn=cmd_intake)

    inf = group("informed")
    p = inf.add_parser("parse")
    p.add_argument("--file", required=True, help="the digest: raw HTML, or a get_message JSON with htmlBody")
    p.add_argument("--date", required=True, help="the digest's date, YYYY-MM-DD")
    p.set_defaults(fn=cmd_informed_parse, no_db=True)
    p = inf.add_parser("sync")
    p.add_argument("mailbox")
    p.add_argument("message_id")
    p.add_argument("--file", required=True, help="the digest: raw HTML, or a get_message JSON with htmlBody")
    p.add_argument("--date", required=True, help="the digest's date, YYYY-MM-DD")
    p.add_argument("--at", required=True, help="the message's received time")
    p.set_defaults(fn=cmd_informed_sync)
    p = top.add_parser("events-dir")
    p.set_defaults(fn=cmd_events_dir, no_db=True)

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
    p.add_argument("--destination-city", dest="destination_city", help="city only, never an address")
    p.add_argument("--destination-state", dest="destination_state", help="2 or 3 letters, never an address")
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
    p.add_argument("--direction", choices=(*DIRECTIONS, "all"), default="all")
    p.add_argument("--now", help="ISO 8601 time to treat as now (tests)")
    p.add_argument("--collector", action="store_true", help="wrap the board as a cta.logistics.board object")
    p.set_defaults(fn=cmd_monitor)

    # -- refresh
    refresh = group("refresh")
    p = refresh.add_parser("report")
    p.add_argument("--since", required=True, help="ISO 8601 time the refresh started (the board's now)")
    p.add_argument("--browser", required=True, choices=("builtin", "chrome", "none"))
    p.add_argument("--blocked", action="append", default=[], help="tracking number a carrier page refused (repeatable)")
    p.add_argument("--number", action="append", default=[], help="only this number, as in monitor (repeatable)")
    p.add_argument("--store", action="append", default=[], help="only this store, as in monitor (repeatable)")
    p.add_argument("--recipient", action="append", default=[], help="only this recipient (repeatable)")
    p.set_defaults(fn=cmd_refresh_report)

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
    p.add_argument("--from", dest="from_date", help="search back to this YYYY-MM-DD date (after a release)")
    p.set_defaults(fn=cmd_mail_since)
    p = mail.add_parser("policy")
    p.add_argument("mailbox")
    p.add_argument("message_id", nargs="?")
    p.set_defaults(fn=cmd_mail_policy)
    p = mail.add_parser("actions")
    p.add_argument("mailbox")
    p.set_defaults(fn=cmd_mail_actions)
    p = mail.add_parser("summary")
    p.add_argument("--since", required=True, help="ISO 8601 time; counts mail_seen rows seen at or after it")
    p.add_argument("--unreachable", action="append", default=[], metavar="LABEL=reason")
    p.add_argument("--informed", action="append", default=[], metavar="LABEL=none|failed",
                   help="no new Informed Delivery digest to sync (none), or it did not parse (failed)")
    p.set_defaults(fn=cmd_mail_summary)
    p = mail.add_parser("done")
    p.add_argument("mailbox")
    p.add_argument("message_id")
    p.add_argument("--action", required=True, choices=tuple(DONE_ACTIONS))
    p.set_defaults(fn=cmd_mail_done)
    p = mail.add_parser("release")
    p.add_argument("mailbox")
    p.add_argument("--since", help="YYYY-MM-DD; releases rows seen on or after this date")
    p.add_argument("--outcome", choices=RELEASE_OUTCOMES, default="no_tracking")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="list what would be released, delete nothing")
    p.set_defaults(fn=cmd_mail_release)

    # -- receive, ship, return, quote, reconcile
    p = top.add_parser("receive")
    p.add_argument("ref")
    p.add_argument("--at")
    p.add_argument("--condition", choices=CONDITIONS, default="ok")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_receive)

    p = group("ship").add_parser("add")
    p.add_argument("number")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.add_argument("--to-label", dest="to_label", help="free text, e.g. a name; never an address")
    p.add_argument("--service")
    p.add_argument("--cost", help="$12.40 or ~$12.40")
    p.add_argument("--description")
    p.add_argument("--order")
    p.add_argument("--destination-city", dest="destination_city", help="city only, never an address")
    p.add_argument("--destination-state", dest="destination_state", help="2 or 3 letters, never an address")
    p.set_defaults(fn=cmd_ship_add)

    ret = group("return")
    p = ret.add_parser("add")
    p.add_argument("--of", required=True, help="the shipment being returned")
    p.add_argument("number", nargs="?")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.add_argument("--rma")
    p.add_argument("--return-by", dest="return_by")
    p.add_argument("--refund-status", dest="refund_status", choices=REFUND_STATUSES)
    p.set_defaults(fn=cmd_return_add)
    p = ret.add_parser("update")
    p.add_argument("ref")
    p.add_argument("--number")
    p.add_argument("--carrier", choices=CARRIER_CHOICES)
    p.add_argument("--rma")
    p.add_argument("--return-by", dest="return_by")
    p.add_argument("--refund-status", dest="refund_status", choices=REFUND_STATUSES)
    p.set_defaults(fn=cmd_return_update)

    quote = group("quote")
    p = quote.add_parser("add")
    p.add_argument("--carrier", required=True)
    p.add_argument("--service")
    p.add_argument("--price", required=True, help="$12.40 or ~$12.40")
    p.add_argument("--estimate", action="store_true", default=True)
    p.add_argument("--days", type=int)
    p.add_argument("--from-zip", dest="from_zip")
    p.add_argument("--to-zip", dest="to_zip")
    p.add_argument("--weight-oz", dest="weight_oz", type=float)
    p.add_argument("--dims", help="12x9x4")
    p.add_argument("--source-url", dest="source_url")
    p.set_defaults(fn=cmd_quote_add)
    p = quote.add_parser("list")
    p.add_argument("--last", type=int, default=20)
    p.set_defaults(fn=cmd_quote_list)

    p = top.add_parser("reconcile")
    p.add_argument("--since", help="only shipments created on or after this date")
    p.set_defaults(fn=cmd_reconcile)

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

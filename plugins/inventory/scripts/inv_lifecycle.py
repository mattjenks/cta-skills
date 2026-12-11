"""Unit lifecycle derivation and the owner's `inv.py unit` commands.

Standard library only. A unit's status is derived, never stored: the newest of its own unit events and the
mapped status of the logistics shipments linked to it. Logistics is read through a read-only connection and
never written (one writer per database). Owner commands write a chat event file into the purchases events
folder and apply it in-process through `inv_intake.apply_event`. Errors carry fixed codes, never input values.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import datetime

import inv_db
import inv_intake
import inv_tags
import purchase_event
from inv_db import InvError
from purchase_event import EventError, LIFECYCLE

SHIPMENT_TO_LIFECYCLE = {
    "pre_transit": "SHIPPED",
    "in_transit": "IN_TRANSIT",
    "out_for_delivery": "OUT_FOR_DELIVERY",
    "delivered": "DELIVERED",
    "returned": "RETURNED",
}  # `exception` maps by kind (EXCEPTION_TO_LIFECYCLE); `unknown` is ignored
EXCEPTION_TO_LIFECYCLE = {
    "delayed": "DELAYED",
    "on_hold": "ON_HOLD",
    "attempted": "DELIVERY_ATTEMPTED",
    "pickup": "AVAILABLE_FOR_PICKUP",
    "lost": "LOST",
    "damaged": "DAMAGED",
}
SCHEMA_ORG = {
    "ORDERED": "OrderProcessing",
    "PROCESSING": "OrderProcessing",
    "SHIPPED": "OrderInTransit",
    "IN_TRANSIT": "OrderInTransit",
    "OUT_FOR_DELIVERY": "OrderInTransit",
    "DELIVERED": "OrderDelivered",
    "RECEIVED": None,
    "DELAYED": "OrderProblem",
    "ON_HOLD": "OrderProblem",
    "DELIVERY_ATTEMPTED": "OrderProblem",
    "AVAILABLE_FOR_PICKUP": "OrderPickupAvailable",
    "LOST": "OrderProblem",
    "DAMAGED": "OrderProblem",
    "RETURNING": "OrderProblem",
    "RETURNED": "OrderReturned",
    "CANCELLED": "OrderCancelled",
}
TERMINAL = ("RECEIVED", "LOST", "CANCELLED", "RETURNED")
CLOSED = ("RECEIVED", "CANCELLED", "RETURNED")  # `unit list --open` hides these


def _key(at: str | None) -> str:
    """A sortable time: a bare date counts as midnight."""
    if not at:
        return ""
    return at + "T00:00:00" if len(at) == 10 else at


def mapped_status(ship: dict) -> str | None:
    if ship.get("status") == "exception":
        return EXCEPTION_TO_LIFECYCLE.get(ship.get("exception_kind"), "DELAYED")  # no kind: still shown
    return SHIPMENT_TO_LIFECYCLE.get(ship.get("status"))


def load_shipments(logi) -> dict[str, dict] | None:
    """Every shipment keyed by uid, from a read-only logistics connection; `{}` when there is no connection,
    `None` when the database cannot be read (callers treat it as no shipments and report it)."""
    if logi is None:
        return {}
    try:
        rows = logi.execute("SELECT uid, status, exception_kind, delivered_at, last_event_at, direction, "
                            "carrier, tracking_number, package_index, package_count, eta, received_at "
                            "FROM shipment").fetchall()
    except sqlite3.Error:
        return None
    return {r[0]: {"uid": r[0], "status": r[1], "exception_kind": r[2], "delivered_at": r[3],
                   "last_event_at": r[4], "direction": r[5], "carrier": r[6],
                   "tracking_number": r[7], "package_index": r[8], "package_count": r[9], "eta": r[10],
                   "received_at": r[11]}
            for r in rows}


def unit_status(conn, unit_id: int, shipments: dict[str, dict]) -> dict:
    """`{"status", "at", "source", "delivered_at", "shipment_uid"}` for one unit.

    Candidates are the unit's events (source "event") and each linked inbound shipment's mapped status at its
    `last_event_at` (source "shipment"); the newest wins and a tie goes to the unit event. Once the unit has a
    RECEIVED, LOST, CANCELLED or RETURNED event, inbound candidates at or after it are ignored. A linked
    `return` shipment overrides all of that (source "return") unless a unit event is later than it.
    """
    events = conn.execute("SELECT id, at, status FROM unit_event WHERE unit_id=? ORDER BY at, id",
                          (unit_id,)).fetchall()
    links = conn.execute("SELECT shipment_uid, role, created_at FROM unit_shipment WHERE unit_id=? ORDER BY id",
                         (unit_id,)).fetchall()
    own = [(_key(e["at"]), e["id"], e["status"], e["at"]) for e in events]
    newest_own = max(own, default=None)
    terminal_at = min((k for k, _, s, _ in own if s in TERMINAL), default=None)

    inbound, returned = [], []
    delivered_at = None
    first_inbound = None
    for link in links:
        ship = shipments.get(link["shipment_uid"])
        if ship is None:
            continue
        stamp = ship["last_event_at"] or ship["delivered_at"] or link["created_at"]
        if link["role"] == "return":
            status = "RETURNED" if ship["status"] in ("delivered", "returned") else "RETURNING"
            returned.append((_key(stamp), status, stamp, ship["uid"]))
            continue
        first_inbound = first_inbound or ship["uid"]
        delivered_at = delivered_at or ship["delivered_at"]
        status = mapped_status(ship)
        if status is None:
            continue
        key = _key(ship["last_event_at"] or ship["delivered_at"] or link["created_at"])
        if terminal_at is not None and key >= terminal_at:
            continue
        inbound.append((key, status, stamp, ship["uid"]))

    if delivered_at is None:
        delivered_at = max((e[3] for e in own if e[2] == "DELIVERED"), key=_key, default=None)

    def result(status, at, source, uid):
        return {"status": status, "at": at, "source": source, "delivered_at": delivered_at,
                "shipment_uid": uid or first_inbound}

    if returned:
        key, status, stamp, uid = max(returned)
        if newest_own is None or newest_own[0] <= key:
            return result(status, stamp, "return", uid)
    best = None  # (time, unit event wins ties, order, status, at, source, uid)
    for i, (key, _, status, at) in enumerate(own):
        cand = (key, 1, i, status, at, "event", None)
        best = max(best, cand) if best else cand
    for i, (key, status, stamp, uid) in enumerate(inbound):
        cand = (key, 0, -i, status, stamp, "shipment", uid)
        best = max(best, cand) if best else cand
    if best is None:
        return result(None, None, None, None)
    return result(best[3], best[4], best[5], best[6])


def effective_tags(conn, unit_ids: list[int]) -> dict[int, list[str]]:
    """Each unit's tags: its own `unit` rows if any, else its line's, else its order's (replace, never add).
    Every requested id is a key; an unknown id maps to `[]`."""
    ids = sorted(set(unit_ids))
    result: dict[int, list[str]] = {i: [] for i in unit_ids}
    if not ids:
        return result
    def tags_of(target: str, wanted: list[int]) -> dict[int, list[str]]:
        found: dict[int, list[str]] = {}
        if wanted:
            for r in conn.execute("SELECT target_id, tag FROM tag_link WHERE target=? AND target_id IN "
                                  "(SELECT value FROM json_each(?))", (target, json.dumps(wanted))):
                found.setdefault(r[0], []).append(r[1])
        return found

    parents = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT u.id, u.order_line_id, ol.order_id FROM unit u JOIN order_line ol ON ol.id = u.order_line_id "
        "WHERE u.id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
    unit_tags = tags_of("unit", ids)
    line_tags = tags_of("line", sorted({p[0] for p in parents.values()}))
    order_tags = tags_of("order", sorted({p[1] for p in parents.values()}))
    for uid in ids:
        line_id, order_id = parents.get(uid, (None, None))
        found = unit_tags.get(uid) or line_tags.get(line_id) or order_tags.get(order_id) or []
        result[uid] = sorted(found)
    return result


# ---------------------------------------------------------------- owner commands

def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def _event_id(conn, folder, channel: str = "chat", *, scatter: bool = False) -> str:
    """`<channel>:owner:<YYYYMMDDHHMMSS>-<n>`, n counting up past the files already there; never one intake saw.
    `scatter` starts n at a random number, so ids minted before any file exists still differ."""
    stamp = _stamp()
    n = secrets.randbelow(900000) + 100 if scatter else 1
    while (folder / f"{channel}_owner_{stamp}-{n}.json").exists():
        n += 1
    event_id = f"{channel}:owner:{stamp}-{n}"
    if conn.execute("SELECT 1 FROM intake_seen WHERE event_id=?", (event_id,)).fetchone() is not None:
        raise InvError("that owner event id was already applied; try again")
    return event_id


def _event_file(folder, event_id: str, doc: dict) -> None:
    """Write the event with a temp name, then rename, so the pending-dir scan never reads half a file."""
    final = folder / (event_id.replace(":", "_") + ".json")
    temp = folder / (event_id.replace(":", "_") + ".tmp")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(temp, final)
    except OSError:
        raise InvError("cannot write the event file") from None


def _when(text) -> str:
    if not text:
        return datetime.now().isoformat(timespec="seconds")
    raw = text.strip()
    return raw + "T00:00:00" if len(raw) == 10 else raw


def _owner_event(conn, kind: str, refs: list, *, at=None, status=None, detail=None, spool_label=None,
                 channel: str = "chat") -> dict:
    """Validate one owner event, apply it in-process, then write its file. Nothing is written on an error."""
    folder = purchase_event.events_dir()
    event_id = _event_id(conn, folder, channel)
    doc = {"schema": purchase_event.SCHEMA, "version": purchase_event.VERSION, "id": event_id,
           "channel": channel, "source_ref": "owner", "at": _when(at), "kind": kind, "units": refs}
    if status:
        doc["status"] = status
    if detail:
        doc["detail"] = detail
    try:
        event = purchase_event.validate(doc)
        result = inv_intake.apply_event(conn, event, None, spool_label=spool_label)
    except EventError as exc:
        raise InvError(str(exc)) from None
    _event_file(folder, event_id, doc)
    return result


def _shipment_refs(conn, shipment_uid: str) -> list:
    if not inv_db.UID_PATTERN.fullmatch(shipment_uid):
        raise InvError("--all-in-shipment needs a shipment uid")
    rows = conn.execute("SELECT u.uid FROM unit u JOIN unit_shipment s ON s.unit_id = u.id "
                        "WHERE s.shipment_uid=? AND s.role='inbound' ORDER BY u.id", (shipment_uid,)).fetchall()
    if not rows:
        raise InvError("no units are linked to that shipment")
    return [r[0] for r in rows]


def cmd_receive(conn, a) -> dict:
    refs = list(a.refs)
    if a.all_in_shipment:
        refs += [r for r in _shipment_refs(conn, a.all_in_shipment) if r not in refs]
    if not refs:
        raise InvError("receive needs a unit or --all-in-shipment")
    channel = a.via
    detail = (a.detail or "").replace("'", "").strip() or None
    if channel == "photo" and not detail:
        raise InvError("--via photo needs --detail")
    result = _owner_event(conn, "confirm", refs, at=a.at, spool_label=a.spool_label, detail=detail,
                          channel=channel)
    result["shipments_complete"] = complete_shipments(conn, result.get("units", []))
    return result


def complete_shipments(conn, unit_uids: list) -> list:
    """Inbound shipments, linked to these units, whose every linked unit is now RECEIVED and which logistics
    has not marked received yet. A received item is a delivered one, so the receive skill closes each of these
    with `logistics:receive`. Read-only: inventory never writes the logistics database."""
    if not unit_uids:
        return []
    marks = ",".join("?" * len(unit_uids))
    uids = [r[0] for r in conn.execute(
        "SELECT DISTINCT s.shipment_uid FROM unit_shipment s JOIN unit u ON u.id = s.unit_id "
        f"WHERE s.role='inbound' AND u.uid IN ({marks}) ORDER BY s.shipment_uid", list(unit_uids))]
    if not uids:
        return []
    logi = inv_intake._logistics_conn()
    try:
        shipments = load_shipments(logi) or {}
    finally:
        if logi is not None:
            logi.close()
    done = []
    for uid in uids:
        ship = shipments.get(uid)
        if ship is None or ship["direction"] != "in" or ship.get("received_at"):
            continue
        units = [r[0] for r in conn.execute(
            "SELECT unit_id FROM unit_shipment WHERE shipment_uid=? AND role='inbound'", (uid,))]
        if all(unit_status(conn, u, shipments)["status"] == "RECEIVED" for u in units):
            done.append(uid)
    return done


def cmd_report(conn, a) -> dict:
    if a.status not in inv_intake.REPORT_STATUSES:
        raise InvError("--status must be one of " + ", ".join(inv_intake.REPORT_STATUSES))
    return _owner_event(conn, "report", [a.ref], at=a.at, status=a.status, detail=a.detail)


def cmd_link(conn, a) -> dict:
    """Link a logistics `return` shipment to one unit. Not an event: the shipment itself carries the status."""
    if not inv_db.UID_PATTERN.fullmatch(a.ret):
        raise InvError("--return needs a shipment uid")
    rows = inv_intake.resolve_unit_ref(conn, a.ref)
    if len(rows) != 1:
        raise InvError("link needs exactly one unit")
    logi = inv_intake._logistics_conn()
    try:
        ship = (load_shipments(logi) or {}).get(a.ret)
    finally:
        if logi is not None:
            logi.close()
    if ship is None or ship["direction"] != "return":
        raise InvError("no return shipment with that uid in logistics")
    unit = rows[0]
    seen = conn.execute("SELECT 1 FROM unit_shipment WHERE unit_id=? AND shipment_uid=?",
                        (unit["id"], a.ret)).fetchone()
    if seen is None:
        inv_db.write(conn, "unit_shipment", "insert",
                     {"unit_id": unit["id"], "shipment_uid": a.ret, "role": "return"})
    status = unit_status(conn, unit["id"], {a.ret: ship})["status"]
    return {"unit": unit["uid"], "shipment": a.ret, "linked": seen is None, "status": status}


def _line_numbers(conn, order_id: int, cache: dict) -> dict:
    if order_id not in cache:
        cache[order_id] = {r["id"]: n for n, r in enumerate(inv_intake._order_lines(conn, order_id), 1)}
    return cache[order_id]


def cmd_list(conn, a) -> dict:
    if a.status is not None and a.status not in LIFECYCLE:
        raise InvError("--status must be a lifecycle status")
    wanted = inv_tags.filter_tags(a.tag)
    order_id = None
    if a.order:
        order = conn.execute("SELECT id FROM purchase_order WHERE label=?", (a.order,)).fetchone()
        if order is None:
            raise InvError("no such order")
        order_id = order["id"]
    rows = conn.execute(
        "SELECT u.id, u.uid, u.seq, l.id AS line_id, o.id AS order_id, o.label AS label, p.name AS product "
        "FROM unit u JOIN order_line l ON l.id = u.order_line_id JOIN purchase_order o ON o.id = l.order_id "
        "LEFT JOIN product p ON p.id = u.product_id WHERE (? IS NULL OR o.id = ?) "
        "ORDER BY o.id, l.id, u.seq", (order_id, order_id)).fetchall()
    logi = inv_intake._logistics_conn()
    try:
        shipments = load_shipments(logi)
        readable = logi is not None and shipments is not None
        shipments = shipments or {}
    finally:
        if logi is not None:
            logi.close()
    cache: dict = {}
    units = []
    tags = effective_tags(conn, [r["id"] for r in rows])
    for row in rows:
        if wanted and not set(wanted) & set(tags[row["id"]]):
            continue
        state = unit_status(conn, row["id"], shipments)
        if a.status and state["status"] != a.status:
            continue
        if a.open and state["status"] in CLOSED:
            continue
        n = _line_numbers(conn, row["order_id"], cache)[row["line_id"]]
        units.append({"uid": row["uid"], "ref": f"{row['label']}:{n}:{row['seq']}", "order": row["label"],
                      "product": row["product"], "status": state["status"], "at": state["at"],
                      "shipment": state["shipment_uid"], "delivered_at": state["delivered_at"],
                      "tags": tags[row["id"]]})
    return {"units": units, "logistics_available": readable}


def add_parser(top, parser_class) -> None:
    p = top.add_parser("unit")
    sub = p.add_subparsers(dest="usub", required=True, parser_class=parser_class)
    c = sub.add_parser("list")
    c.add_argument("--order", help="an order label")
    c.add_argument("--status", help="one lifecycle status")
    c.add_argument("--open", action="store_true", help="hide RECEIVED, CANCELLED and RETURNED")
    c.add_argument("--tag", action="append", help="only units with this effective tag; repeatable, any-of")
    c.set_defaults(fn=cmd_list)
    c = sub.add_parser("receive")
    c.add_argument("refs", nargs="*", help="<order label>:<line n>[:<seq>] or a unit uid")
    c.add_argument("--all-in-shipment", help="a logistics shipment uid")
    c.add_argument("--spool-label", help="a label for one filament unit; left out, spools get the next free numbers")
    c.add_argument("--at", help="when it arrived (ISO 8601); default now")
    c.add_argument("--via", choices=("chat", "photo"), default="chat", help="how the owner showed it arrived")
    c.add_argument("--detail", help="in your own words: kind of photo, item, count (never text copied from it)")
    c.set_defaults(fn=cmd_receive)
    c = sub.add_parser("report")
    c.add_argument("ref", help="<order label>:<line n>[:<seq>] or a unit uid")
    c.add_argument("--status", required=True)
    c.add_argument("--detail")
    c.add_argument("--at")
    c.set_defaults(fn=cmd_report)
    c = sub.add_parser("link")
    c.add_argument("ref", help="a single unit")
    c.add_argument("--return", dest="ret", required=True, help="a logistics return shipment uid")
    c.set_defaults(fn=cmd_link)

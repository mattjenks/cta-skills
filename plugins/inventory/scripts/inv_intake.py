"""Purchase-event intake for the inventory database: new orders, line matching, pending rows, shipment links.

Standard library only. Imported by inv.py. Events arrive as files in `cta.purchase.event` form; every error
raised from event content is a fixed code and field path, never an input value. Logistics is read through a
read-only connection and never written (one writer per database).

`intake_pending.line_index` holds the 1-based number of the order line for a held status, and the 1-based
position in the event's `lines` or `shipment.items` otherwise. `intake_pending.notes` holds JSON naming the
logistics shipment a pending row is about, so `resolve --line` can finish the link without the event file.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from datetime import datetime
from pathlib import Path

import inv_db
import inv_filament_line
import inv_lifecycle
import inv_tags
import purchase_event
from inv_db import InvError
from purchase_event import EventError, normalize_name

FILE_NAME = re.compile(r"[A-Za-z0-9._:-]{1,200}")
FILE_KINDS = ("order", "status", "receipt")  # confirm and report are applied in-process only
OWNER_KINDS = ("confirm", "report")  # chat only, applied in-process by the unit commands
REPORT_STATUSES = ("DAMAGED", "LOST", "RETURNING", "RETURNED", "CANCELLED", "ON_HOLD")
HELD = ("CANCELLED", "RECEIVED")
STATUS_ON_EXISTING = ("ORDERED", "PROCESSING")
SHIPMENT_STATUSES = ("SHIPPED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "RETURNED", "DELAYED", "ON_HOLD",
                     "DELIVERY_ATTEMPTED", "AVAILABLE_FOR_PICKUP", "LOST", "DAMAGED")  # logi.py's mapping keys


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- matching

def _order_lines(conn, order_id: int) -> list:
    return conn.execute(
        "SELECT l.id, l.qty, p.name AS name, p.sku AS sku, p.kind AS kind, "
        # A filament's color code and form are matched as name words: a store names the spool and the
        # refill of one color alike but for "spool" or "refill", and prints the code next to the color.
        "p.name || coalesce(' ' || f.color_code, '') || coalesce(' ' || f.form, '') AS match_name "
        "FROM order_line l JOIN product p ON p.id = l.product_id LEFT JOIN filament f ON f.product_id = p.id "
        "WHERE l.order_id=? ORDER BY l.id", (order_id,)).fetchall()


def match_order(conn, store: str | None, order_number: str | None, *, strict: bool = False) -> int | None:
    """An order of the store (org name, normalized) with this exact number, else the one order with it.
    `strict` (photo receipts) drops that number-only fallback: store plus exact number or nothing."""
    if not order_number:
        return None
    rows = conn.execute(
        "SELECT po.id, o.name FROM purchase_order po LEFT JOIN org o ON o.id = po.vendor_id "
        "WHERE po.order_number=? ORDER BY po.id", (order_number,)).fetchall()
    wanted = normalize_name(store or "")
    if wanted:
        for row in rows:
            if row["name"] and normalize_name(row["name"]) == wanted:
                return row["id"]
    if strict:
        return None
    return rows[0]["id"] if len(rows) == 1 else None


NOISE_WORDS = frozenset({"items", "item", "pack", "pcs"})
MEASURE = re.compile(r"\d+(\.\d+)?(mm|g|kg|pcs|x)?")


def _words(text: str, store_words: frozenset) -> set:
    """Name tokens that say what the item is: no filler, no store name, no size or count."""
    return {t for t in normalize_name(text).split()
            if t not in NOISE_WORDS and t not in store_words and not MEASURE.fullmatch(t)}


def _store_words(conn, order_id: int) -> frozenset:
    row = conn.execute("SELECT o.name FROM purchase_order po LEFT JOIN org o ON o.id = po.vendor_id "
                       "WHERE po.id=?", (order_id,)).fetchone()
    return frozenset(normalize_name(row["name"] or "").split()) if row else frozenset()


def _overlap_tier(conn, order_id: int, lines: list, name: str) -> list:
    """The one line sharing at least two words with the name and strictly more than every other line, else
    every line tied at the top (so a tie reads as ambiguous) or none."""
    store_words = _store_words(conn, order_id)
    wanted = _words(name, store_words)
    shared = [(len(wanted & _words(r["match_name"], store_words)), r) for r in lines]
    best = max((n for n, _ in shared), default=0)
    if best < 2:
        return []
    return [r for n, r in shared if n == best]


def _match_line(conn, order_id: int, line: dict, *, open_tier: bool = False) -> tuple[int | None, str | None]:
    """(order line id, None) when exactly one line fits, else (None, 'ambiguous' | 'no match').

    Tiers: sku; exact name; one name inside the other; shared words; then the order's only open line when
    `open_tier` (shipment linking only), else the order's only line."""
    lines = _order_lines(conn, order_id)
    if not lines:
        return None, "no match"
    sku = (line.get("sku") or "").strip().lower()
    name = normalize_name(line.get("name") or "")
    tiers = []  # (tier, is a name tier)
    if sku:
        tiers.append(([r for r in lines if (r["sku"] or "").strip().lower() == sku], False))
    if name:
        tiers.append(([r for r in lines if normalize_name(r["match_name"]) == name], True))
        tiers.append(([r for r in lines if normalize_name(r["match_name"]) and
                       (name in normalize_name(r["match_name"]) or normalize_name(r["match_name"]) in name)],
                      True))
        tiers.append((_overlap_tier(conn, order_id, lines, line.get("name") or ""), True))
    if open_tier:
        tiers.append(([r for r in lines if _unshipped(conn, r["id"])], False))
    else:
        tiers.append((lines if len(lines) == 1 else [], False))
    ambiguous = False
    for found, by_name in tiers:
        if len(found) == 1:
            return found[0]["id"], None
        if len(found) > 1 and by_name:
            return None, "ambiguous"  # a name tie is final: the open-line tier must not break it
        ambiguous = ambiguous or len(found) > 1
    return None, "ambiguous" if ambiguous else "no match"


def match_line(conn, order_id: int, line: dict) -> int | None:
    return _match_line(conn, order_id, line)[0]


# ---------------------------------------------------------------- logistics, read only

def _ship_dict(row) -> dict:
    return dict(zip(("uid", "store", "order_number", "carrier", "tracking_number", "package_index",
                     "direction", "status"), tuple(row)))


SHIP_COLUMNS = "uid, store, order_number, carrier, tracking_number, package_index, direction, status"


def _find_shipment(logi, store, order_number, tracking_number, package_index) -> dict | None:
    """The same lookup logi.py's find_shipment uses: by tracking number; else by store, order and package index
    (only when the event gave an index, any tracking number); else the order's one inbound shipment. An order
    tier takes a shipment only when its number is NULL or the event's, and the one-shipment tier only when the
    package indexes do not differ."""
    if logi is None:
        return None
    number = re.sub(r"[\s\-.]+", "", tracking_number).upper() if tracking_number else None
    try:
        if number:
            row = logi.execute(f"SELECT {SHIP_COLUMNS} FROM shipment WHERE tracking_number=? AND direction='in' "
                               "ORDER BY id", (number,)).fetchone()
            if row is not None:
                return _ship_dict(row)
        if not store or not order_number:
            return None
        rows = logi.execute(f"SELECT {SHIP_COLUMNS} FROM shipment WHERE order_number=? AND direction='in' "
                            "ORDER BY id", (order_number,)).fetchall()
    except sqlite3.Error:
        return None
    wanted = normalize_name(store)
    ships = [s for s in map(_ship_dict, rows) if s["store"] and normalize_name(s["store"]) == wanted]
    if package_index is not None:
        for ship in ships:
            if ship["package_index"] == package_index and ship["tracking_number"] in (None, number):
                return ship
    if len(ships) > 1 and package_index is None and not number:
        open_ships = [s for s in ships if s["status"] not in ("delivered", "returned")]
        return open_ships[0] if len(open_ships) == 1 else None
    if len(ships) != 1:
        return None
    ship = ships[0]
    if package_index is not None and ship["package_index"] not in (None, package_index):
        return None
    if number and ship["tracking_number"] not in (None, number):
        return None
    return ship


def _event_shipment(logi, event: dict) -> dict | None:
    """The shipment this event's mail already moved (by source_ref), else the one the event's keys name."""
    if logi is None:
        return None
    try:
        row = logi.execute(
            f"SELECT {', '.join('s.' + c.strip() for c in SHIP_COLUMNS.split(','))} FROM shipment_event e "
            "JOIN shipment s ON s.id = e.shipment_id WHERE e.source_ref=? AND s.direction='in' "
            "ORDER BY e.id LIMIT 1", (event["id"],)).fetchone()
    except sqlite3.Error:
        row = None
    if row is not None:
        return _ship_dict(row)
    ship = event["shipment"] or {}
    return _find_shipment(logi, event["store"], event["order_number"], ship.get("tracking_number"),
                          ship.get("package_index"))


def _shipments_of_order(logi, store, order_number) -> list[dict]:
    if logi is None or not store or not order_number:
        return []
    try:
        rows = logi.execute("SELECT uid, store, order_number, carrier, tracking_number, package_index, direction FROM shipment WHERE order_number=? "
                            "AND direction='in' ORDER BY package_index, id", (order_number,)).fetchall()
    except sqlite3.Error:
        return []
    wanted = normalize_name(store)
    out = [_ship_dict(r) for r in rows]
    return [s for s in out if s["store"] and normalize_name(s["store"]) == wanted]


# ---------------------------------------------------------------- writes

class _Out:
    """What one event did: units touched, pending ids, and whether anything was written."""

    def __init__(self):
        self.units: list[str] = []
        self.pending: list[int] = []
        self.skipped: list[str] = []
        self.lines: list[int] = []  # ids of the order lines a new order created, in event order
        self.matched: dict[int, int] = {}  # 0-based event line index -> the existing order line it matched
        self.wrote = False

    def unit(self, uid: str) -> None:
        if uid not in self.units:
            self.units.append(uid)


def _unit_uid(conn, row_id: int) -> str:
    return conn.execute("SELECT uid FROM unit WHERE id=?", (row_id,)).fetchone()[0]


def _order_uid(conn, row_id: int) -> str:
    return conn.execute("SELECT uid FROM purchase_order WHERE id=?", (row_id,)).fetchone()[0]


def _pend(conn, out: _Out, event_id, order_id, reason, *, line_index=None, name=None, qty=None,
          held_status=None, notes=None) -> None:
    # a plain (no note) row for a line is a duplicate of any unresolved row for it: one open row per line
    # whatever the event; a shipment note only matches the same note
    dup = conn.execute(
        "SELECT id FROM intake_pending WHERE resolved_at IS NULL AND order_id IS :o AND reason=:r AND "
        "line_index IS :i AND name IS :n AND held_status IS :h AND (:note IS NULL OR notes IS :note) ORDER BY id",
        {"o": order_id, "r": reason, "i": line_index, "n": name, "h": held_status, "note": notes}).fetchone()
    if dup is not None:
        pid = dup["id"]
    else:
        pid = inv_db.write(conn, "intake_pending", "insert", {
            "event_id": event_id, "line_index": line_index, "name": name, "qty": qty, "reason": reason,
            "order_id": order_id, "held_status": held_status, "notes": notes})
        out.wrote = True
    if pid not in out.pending:
        out.pending.append(pid)


def _adopt_pending(conn, out: _Out, event_id, order_id, reason, line_index, name, notes) -> bool:
    """Give the shipment note to this event's own unresolved row for the line, so one line holds one row."""
    row = conn.execute(
        "SELECT id FROM intake_pending WHERE resolved_at IS NULL AND event_id=? AND order_id IS ? AND reason=? "
        "AND line_index IS ? AND name IS ? AND notes IS NULL", (event_id, order_id, reason, line_index, name)).fetchone()
    if row is None:
        return False
    same = conn.execute(
        "SELECT 1 FROM intake_pending WHERE resolved_at IS NULL AND id<>? AND order_id IS ? AND reason=? AND "
        "line_index IS ? AND name IS ? AND notes IS ?", (row["id"], order_id, reason, line_index, name, notes)).fetchone()
    if same is None:  # a row already holds this note: do not make a second one
        inv_db.write(conn, "intake_pending", "update", {"notes": notes}, row["id"])
    return True


def _has_terminal(conn, unit_id: int) -> bool:
    return conn.execute("SELECT 1 FROM unit_event WHERE unit_id=? AND status IN (SELECT value FROM json_each(?))",
                        (unit_id, json.dumps(list(inv_lifecycle.TERMINAL)))).fetchone() is not None


def _all_received(conn, line_id: int) -> bool:
    """True when the line has units and the newest event of each is RECEIVED."""
    rows = conn.execute(
        "SELECT (SELECT status FROM unit_event e WHERE e.unit_id = u.id ORDER BY e.at DESC, e.id DESC LIMIT 1) "
        "FROM unit u WHERE u.order_line_id=?", (line_id,)).fetchall()
    return bool(rows) and all(r[0] == "RECEIVED" for r in rows)


def _unit_event(conn, out: _Out, unit_id: int, at: str, status: str, source: str, source_ref,
                detail=None) -> None:
    newest = conn.execute("SELECT status FROM unit_event WHERE unit_id=? ORDER BY at DESC, id DESC LIMIT 1",
                          (unit_id,)).fetchone()
    if newest is not None and (newest["status"] == status or (
            source == "email" and status == "ORDERED" and newest["status"] == "PROCESSING")):
        out.skipped.append(_unit_uid(conn, unit_id) + ": same status")
        return
    values = {"unit_id": unit_id, "at": at, "status": status, "source": source, "source_ref": source_ref}
    if detail:
        values["detail"] = detail
    inv_db.write(conn, "unit_event", "insert", values)
    out.wrote = True
    out.unit(_unit_uid(conn, unit_id))


def _find_org(conn, store: str) -> int:
    wanted = normalize_name(store)
    for row in conn.execute("SELECT id, name FROM org ORDER BY id"):
        if normalize_name(row["name"]) == wanted:
            return row["id"]
    return inv_db.write(conn, "org", "insert", {"name": store, "kind": "vendor"})


def _find_product(conn, name: str, sku, store: str | None = None) -> int:
    """A filament line's filament product (matched or new), else the product of that name or a new `goods`."""
    fields = inv_filament_line.parse(conn, name, store)
    if fields is not None:
        return inv_filament_line.find_or_create(conn, fields, name, sku)
    wanted = normalize_name(name)
    for row in conn.execute("SELECT id, name FROM product ORDER BY id"):
        if normalize_name(row["name"]) == wanted:
            return row["id"]
    values = {"kind": "goods", "name": name}
    if sku:
        values["sku"] = sku
    return inv_db.write(conn, "product", "insert", values)


def _cents(text):
    if text is None:
        return None, False
    return inv_db.parse_money(text)


def _create_order(conn, event: dict, out: _Out) -> int:
    in_store = event["in_store"] is True
    source = "receipt" if in_store else event["channel"]
    store = event["store"]
    values = {"label": normalize_name(store).replace(" ", "-") + "-" + event["order_number"],
              "vendor_id": _find_org(conn, store), "order_number": event["order_number"],
              "ordered_on": event["ordered_on"], "source": source}
    if in_store:
        values["received_on"] = event["at"][:10]
    estimate = False
    totals = event["totals"] or {}
    for key, column in (("subtotal", "list_total"), ("tax", "tax"), ("shipping", "shipping"),
                        ("discount", "discount"), ("total", "paid_total")):
        cents, tilde = _cents(totals.get(key))
        if cents is not None:
            values[column] = cents
            estimate = estimate or tilde
    values["is_estimate"] = int(estimate)
    values = {k: v for k, v in values.items() if v is not None}
    order_id = inv_db.write(conn, "purchase_order", "insert", values)
    out.wrote = True
    if in_store:
        status = "RECEIVED"
    elif event["status"] in ("PROCESSING", "CANCELLED"):
        status = event["status"]
    else:
        status = "ORDERED"
    for line in event["lines"] or []:
        product_id = _find_product(conn, line["name"], line["sku"], store)
        cents, tilde = _cents(line["unit_price"])
        lvalues = {"order_id": order_id, "product_id": product_id, "qty": line["qty"], "source": source,
                   "is_estimate": int(tilde)}
        if cents is not None:
            lvalues["list_unit"] = cents
        line_id = inv_db.write(conn, "order_line", "insert", lvalues)
        out.lines.append(line_id)
        for seq in range(1, line["qty"] + 1):
            unit_id = inv_db.write(conn, "unit", "insert",
                                   {"order_line_id": line_id, "seq": seq, "product_id": product_id})
            _unit_event(conn, out, unit_id, event["at"], status, "receipt" if in_store else event["channel"],
                        event["id"])
    return order_id


def _known(tags, config: dict) -> list[str]:
    """The event's tags that are in the configured list; the rest are dropped without a word."""
    return [t for t in tags or [] if t in config["tags"]]


def _tag_new_order(conn, event: dict, order_id: int, line_ids: list[int], config: dict) -> None:
    """Store defaults on the order (source config), then the event's order tags, then each line's own tags."""
    source = event["channel"]
    defaults = config["store_tags"].get(normalize_name(event["store"] or ""), [])
    inv_tags.add_tags(conn, "order", order_id, _known(defaults, config), "config")
    inv_tags.add_tags(conn, "order", order_id, _known(event.get("tags"), config), source)
    for line_id, line in zip(line_ids, event["lines"] or []):
        tags = _known(line.get("tags"), config)
        if tags:
            inv_tags.add_tags(conn, "line", line_id, tags, source)


def _tag_existing(conn, event: dict, order_id: int, matched: dict[int, int], config: dict) -> None:
    """Fill only gaps on an existing order: never change a tag already set, never touch the event outcome."""
    source = event["channel"]
    lines = event["lines"] or []
    line_ids = [r["id"] for r in _order_lines(conn, order_id)]
    order_tags = _known(event.get("tags"), config)
    order_bare = bool(order_tags) and not _own_tag_count(conn, order_id, line_ids)
    todo = []
    for index, line_id in matched.items():
        tags = _known(lines[index].get("tags"), config)
        unit_ids = [r["id"] for r in conn.execute("SELECT id FROM unit WHERE order_line_id=?", (line_id,))]
        if tags and not any(inv_lifecycle.effective_tags(conn, unit_ids).values()):
            todo.append((line_id, tags))
    if order_bare:
        inv_tags.add_tags(conn, "order", order_id, order_tags, source)
    for line_id, tags in todo:
        inv_tags.add_tags(conn, "line", line_id, tags, source)


def _own_tag_count(conn, order_id: int, line_ids: list[int]) -> int:
    """How many tag rows sit on the order, its lines and its units."""
    return conn.execute(
        "SELECT count(*) FROM tag_link WHERE (target='order' AND target_id=?) "
        "OR (target='line' AND target_id IN (SELECT value FROM json_each(?))) "
        "OR (target='unit' AND target_id IN (SELECT id FROM unit WHERE order_line_id IN "
        "(SELECT value FROM json_each(?))))",
        (order_id, json.dumps(line_ids), json.dumps(line_ids))).fetchone()[0]


def untagged_lines(conn, store_key: str | None) -> list[dict]:
    """One row per line of a non-exempt order with a unit that has no effective tags, unless every unit of the
    line is CANCELLED. Rows are shaped like the pending rows; `uid` is the line's uid (usable in `tag set`)."""
    rows = conn.execute(
        "SELECT l.id AS line_id, l.uid AS uid, o.label AS label, o.order_number AS order_number, "
        "o.created_at AS created_at, g.name AS store, p.name AS item FROM order_line l "
        "JOIN purchase_order o ON o.id = l.order_id LEFT JOIN org g ON g.id = o.vendor_id "
        "LEFT JOIN product p ON p.id = l.product_id WHERE o.tag_exempt = 0 ORDER BY o.id, l.id").fetchall()
    out = []
    for r in rows:
        if store_key and normalize_name(r["store"] or "") != store_key:
            continue
        unit_ids = [u["id"] for u in conn.execute("SELECT id FROM unit WHERE order_line_id=? ORDER BY seq",
                                                  (r["line_id"],))]
        if all(inv_lifecycle.unit_status(conn, i, {})["status"] == "CANCELLED" for i in unit_ids):
            continue  # also an empty line: nothing left to report on
        bare = sum(1 for tags in inv_lifecycle.effective_tags(conn, unit_ids).values() if not tags)
        if bare:
            out.append({"uid": r["uid"], "store": r["store"], "order": r["label"],
                        "order_number": r["order_number"], "item": r["item"], "qty": bare,
                        "reason": "untagged", "held_status": None, "created_at": r["created_at"]})
    return out


def _unshipped(conn, line_id: int) -> list:
    return conn.execute(
        "SELECT u.id, u.uid FROM unit u WHERE u.order_line_id=? AND NOT EXISTS "
        "(SELECT 1 FROM unit_shipment s WHERE s.unit_id = u.id AND s.role='inbound') AND NOT EXISTS "
        "(SELECT 1 FROM unit_event e WHERE e.unit_id = u.id AND e.status IN "
        "(SELECT value FROM json_each(?))) ORDER BY u.seq",
        (line_id, json.dumps(list(inv_lifecycle.TERMINAL)))).fetchall()


def _linked_lines(conn, order_id: int, shipment_uid: str) -> set:
    rows = conn.execute(
        "SELECT DISTINCT u.order_line_id FROM unit u JOIN order_line l ON l.id = u.order_line_id "
        "JOIN unit_shipment s ON s.unit_id = u.id WHERE l.order_id=? AND s.shipment_uid=?",
        (order_id, shipment_uid)).fetchall()
    return {r[0] for r in rows}


def _link_units(conn, out: _Out, line_id: int, shipment_uid: str, qty) -> int:
    units = _unshipped(conn, line_id)
    chosen = units if qty is None else units[:qty]
    for unit in chosen:
        inv_db.write(conn, "unit_shipment", "insert",
                     {"unit_id": unit["id"], "shipment_uid": shipment_uid, "role": "inbound"})
        out.wrote = True
        out.unit(unit["uid"])
    return len(chosen)


def _link_shipment(conn, out: _Out, event_id, order_id: int, shipment_uid: str, items, *,
                   several_shipments: bool = False, whole_lines: bool = False) -> None:
    """Link units of matched lines to a shipment; items name what it carries, none means the whole line.

    `whole_lines` (the shipment is the order's only package) links every open unit of each named line, whatever
    qty the email gave: a store counts a 30-pack as 1 while the line holds 30 units."""
    note = json.dumps({"shipment": shipment_uid})
    already = _linked_lines(conn, order_id, shipment_uid)
    if items:
        for i, item in enumerate(items, 1):
            line_id, reason = _match_line(conn, order_id, {"name": item["name"]}, open_tier=True)
            if line_id is None:
                if not _adopt_pending(conn, out, event_id, order_id, reason, i, item["name"], note):
                    _pend(conn, out, event_id, order_id, reason, line_index=i, name=item["name"],
                          qty=item["qty"], notes=note)
            elif line_id not in already:
                _link_units(conn, out, line_id, shipment_uid, None if whole_lines else item["qty"])
                already.add(line_id)
        return
    if already:
        return
    open_lines = [r for r in _order_lines(conn, order_id) if _unshipped(conn, r["id"])]
    if len(open_lines) > 1 or (open_lines and several_shipments):
        _pend(conn, out, event_id, order_id, "items not named", notes=note)
    elif open_lines:
        _link_units(conn, out, open_lines[0]["id"], shipment_uid, None)


def _link_event_shipment(conn, logi, out: _Out, event: dict, order_id: int) -> None:
    ship = event["shipment"]
    if event["status"] not in SHIPMENT_STATUSES:
        return  # logistics writes no shipment for an unshipped status, so there is nothing to link
    if not any(_unshipped(conn, r["id"]) for r in _order_lines(conn, order_id)):
        return  # nothing open on the order: every unit is received, lost, cancelled, returned or linked
    row = _event_shipment(logi, event)
    if row is None:
        if ship is not None:
            note = json.dumps({"package": ship["package_index"] or 1})
            _pend(conn, out, event["id"], order_id, "shipment not found", notes=note)
        return
    items = (ship or {}).get("items") or [{"name": l["name"], "qty": l["qty"]} for l in event["lines"] or []]
    only_package = bool(ship) and ship.get("package_count") == 1
    _link_shipment(conn, out, event["id"], order_id, row["uid"], items, whole_lines=only_package)


def _seen(conn, event_id: str, outcome: str) -> None:
    inv_db.write(conn, "intake_seen", "insert", {"event_id": event_id, "outcome": outcome})


def _result(event_id, outcome, order_uid, out: _Out) -> dict:
    return {"event": event_id, "outcome": outcome, "order": order_uid, "units": out.units,
            "pending": out.pending}


def apply_event(conn, event: dict, logi, *, spool_label=None) -> dict:
    """Apply one validated event. Records `intake_seen` on every path.

    Order, receipt and status events come from files. Confirm and report events are the owner's chat events
    and are applied only here, in-process; `spool_label` names the spool a received filament unit gets.
    """
    event_id = event["id"]
    if conn.execute("SELECT 1 FROM intake_seen WHERE event_id=?", (event_id,)).fetchone() is not None:
        return {"event": event_id, "outcome": "skipped", "order": None, "units": [], "pending": []}
    if event["kind"] in OWNER_KINDS:
        return _apply_owner(conn, event, spool_label)
    if event["kind"] not in FILE_KINDS:
        raise EventError("not_allowed: kind")
    out = _Out()
    order_id = match_order(conn, event["store"], event["order_number"], strict=event["channel"] == "photo")
    created = False
    if order_id is None:
        if event["kind"] == "status":
            _seen(conn, event_id, "skipped")
            return _result(event_id, "skipped", None, out)
        order_id = _create_order(conn, event, out)
        _tag_new_order(conn, event, order_id, out.lines, inv_db.tag_config())
        created = True
        _link_event_shipment(conn, logi, out, event, order_id)
        found = _shipments_of_order(logi, event["store"], event["order_number"])
        for ship in found:
            _link_shipment(conn, out, event_id, order_id, ship["uid"], None, several_shipments=len(found) > 1)
    else:
        _apply_to_existing(conn, logi, out, event, order_id)
        _tag_existing(conn, event, order_id, out.matched, inv_db.tag_config())
    outcome = "pending" if out.pending else ("recorded" if out.wrote or created else "skipped")
    _seen(conn, event_id, outcome)
    return _result(event_id, outcome, _order_uid(conn, order_id), out)


def resolve_unit_ref(conn, ref: str) -> list:
    """Unit rows for `<order label>:<n>` (every unit of the line), `<order label>:<n>:<seq>` or a uid."""
    if inv_db.UID_PATTERN.fullmatch(ref):
        return conn.execute("SELECT id, uid FROM unit WHERE uid=?", (ref,)).fetchall()
    parts = ref.split(":")
    if len(parts) not in (2, 3) or not parts[0] or not all(p.isdigit() for p in parts[1:]):
        return []
    order = conn.execute("SELECT id FROM purchase_order WHERE label=?", (parts[0],)).fetchone()
    if order is None:
        return []
    lines = _order_lines(conn, order["id"])
    n = int(parts[1])
    if not 1 <= n <= len(lines):
        return []
    if len(parts) == 2:
        return conn.execute("SELECT id, uid FROM unit WHERE order_line_id=? ORDER BY seq",
                            (lines[n - 1]["id"],)).fetchall()
    return conn.execute("SELECT id, uid FROM unit WHERE order_line_id=? AND seq=?",
                        (lines[n - 1]["id"], int(parts[2]))).fetchall()


def _spool_needed(conn, unit_ids: list) -> list:
    """Filament units with no spool yet, as (unit id, order line id, product id)."""
    needed = []
    for unit_id in unit_ids:
        row = conn.execute(
            "SELECT l.id AS line_id, l.product_id AS product_id, p.kind AS kind FROM unit u "
            "JOIN order_line l ON l.id = u.order_line_id JOIN product p ON p.id = l.product_id WHERE u.id=?",
            (unit_id,)).fetchone()
        if row is not None and row["kind"] == "filament" and conn.execute(
                "SELECT 1 FROM spool WHERE unit_id=?", (unit_id,)).fetchone() is None \
                and not _covered_by_loose_spool(conn, unit_id, row["line_id"]):
            needed.append((unit_id, row["line_id"], row["product_id"]))
    return needed


def _covered_by_loose_spool(conn, unit_id: int, line_id: int) -> bool:
    """Older data: spools on the line with no unit pair with the line's spoolless units, by seq and spool id."""
    bare = [r["id"] for r in conn.execute(
        "SELECT u.id FROM unit u WHERE u.order_line_id=? AND NOT EXISTS (SELECT 1 FROM spool s WHERE "
        "s.unit_id = u.id) ORDER BY u.seq", (line_id,))]
    loose = conn.execute("SELECT count(*) FROM spool WHERE order_line_id=? AND unit_id IS NULL",
                         (line_id,)).fetchone()[0]
    return unit_id in bare and bare.index(unit_id) < loose


def _require_spool_label(needed: list, spool_label) -> None:
    """A label the owner gave names one spool; with none, every spool is numbered in turn."""
    if spool_label and len(needed) > 1:
        raise InvError("--spool-label names one spool; leave it out to number several in turn")


def next_spool_number(conn) -> int:
    """One past the highest all-digit spool label; 1 for an empty table. Labels like `19-2` are ignored."""
    numbers = [int(r[0]) for r in conn.execute("SELECT label FROM spool")
               if r[0].isascii() and r[0].isdigit()]
    return max(numbers, default=0) + 1


def _create_spools(conn, needed: list, spool_label, received_on: str) -> list:
    """Create one on-hand spool per needed unit; returns the labels used."""
    labels = []
    number = next_spool_number(conn)
    for unit_id, line_id, product_id in needed:
        label = spool_label or str(number)
        number += 1
        inv_db.write(conn, "spool", "insert", {"label": label, "product_id": product_id,
                                               "order_line_id": line_id, "unit_id": unit_id,
                                               "status": "on_hand", "received_on": received_on})
        labels.append(label)
    return labels


def _apply_owner(conn, event: dict, spool_label) -> dict:
    """A chat confirm (RECEIVED) or report (one of REPORT_STATUSES) for the units it names."""
    event_id = event["id"]
    if event["channel"] != "chat" and not (event["channel"] == "photo" and event["kind"] == "confirm"):
        raise EventError("not_allowed: channel")
    status = event["status"]
    if event["kind"] == "report" and status not in REPORT_STATUSES:
        raise EventError("not_allowed: status")
    units: dict[int, str] = {}
    for i, ref in enumerate(event["units"] or []):
        rows = resolve_unit_ref(conn, ref)
        if not rows:
            raise EventError(f"unknown_unit: units[{i}]")
        for row in rows:
            units[row["id"]] = row["uid"]
    if not units:
        raise EventError("missing: units")
    out = _Out()
    label = (spool_label or "").strip() or None
    if status == "RECEIVED":
        needed = _spool_needed(conn, list(units))
        _require_spool_label(needed, label)
        spools = _create_spools(conn, needed, label, event["at"][:10])
        out.wrote = bool(needed)
    for unit_id in units:
        _unit_event(conn, out, unit_id, event["at"], status, "chat", event_id, event["detail"])
    outcome = "recorded" if out.wrote else "skipped"
    _seen(conn, event_id, outcome)
    result = _result(event_id, outcome, None, out)
    result["skipped"] = out.skipped  # units that already had this status; their detail was not recorded
    if status == "RECEIVED":
        result["spools"] = spools
    return result


def _apply_to_existing(conn, logi, out: _Out, event: dict, order_id: int) -> None:
    event_id = event["id"]
    order_lines = _order_lines(conn, order_id)
    number = {r["id"]: n for n, r in enumerate(order_lines, 1)}
    targets = []
    if event["lines"]:
        for i, line in enumerate(event["lines"], 1):
            line_id, reason = _match_line(conn, order_id, line)
            if line_id is None:
                _pend(conn, out, event_id, order_id, reason, line_index=i, name=line["name"], qty=line["qty"])
            else:
                out.matched[i - 1] = line_id
                if line_id not in targets:
                    targets.append(line_id)
    else:
        targets = [r["id"] for r in order_lines]
    status = "RECEIVED" if event["in_store"] is True else event["status"]
    if status == "RECEIVED" and event["channel"] == "photo":
        for line_id in targets:  # the owner's own receipt photo: open units become RECEIVED, nothing is held
            for unit in conn.execute("SELECT id FROM unit WHERE order_line_id=? ORDER BY seq", (line_id,)):
                if not _has_terminal(conn, unit["id"]):
                    _unit_event(conn, out, unit["id"], event["at"], "RECEIVED", "receipt", event_id,
                                event["detail"])
    elif status in HELD:
        for line_id in targets:
            if status == "RECEIVED" and _all_received(conn, line_id):
                continue  # already received, nothing to confirm
            qty = next(r["qty"] for r in order_lines if r["id"] == line_id)
            _pend(conn, out, event_id, order_id, "confirm status", line_index=number[line_id], qty=qty,
                  held_status=status)
    elif status in STATUS_ON_EXISTING and event["kind"] != "receipt":
        source = event["channel"]
        for line_id in targets:
            for unit in conn.execute("SELECT id FROM unit WHERE order_line_id=? ORDER BY seq", (line_id,)):
                if _has_terminal(conn, unit["id"]):
                    continue  # mail never moves a unit back out of RECEIVED, LOST, CANCELLED or RETURNED
                _unit_event(conn, out, unit["id"], event["at"], status, source, event_id)
    _link_event_shipment(conn, logi, out, event, order_id)


# ---------------------------------------------------------------- commands

def _logistics_conn():
    path = inv_db.logistics_db_path()
    if path is None:
        return None
    try:
        return inv_db.connect(path, readonly=True)
    except sqlite3.Error:
        return None


def _refuse_non_file(event: dict) -> dict:
    """File intake takes email order, status and receipt events only; owner events never come from a file."""
    if event["channel"] == "photo":
        raise EventError("not_allowed: channel")  # photo events come only through `receipt` and `unit receive`
    if event["kind"] not in FILE_KINDS:
        raise EventError("not_allowed: kind")
    if event["channel"] != "email":
        raise EventError("not_allowed: channel")
    return event


def _load_file_event(path) -> dict:
    return _refuse_non_file(purchase_event.load_event(path))


def _intake_file(conn, a) -> dict:
    try:
        event = _load_file_event(a.file)
    except EventError as exc:
        raise InvError(str(exc)) from None
    logi = _logistics_conn()
    try:
        return apply_event(conn, event, logi)
    except EventError as exc:
        raise InvError(str(exc)) from None
    finally:
        if logi is not None:
            logi.close()


def _intake_pending_dir(conn) -> dict:
    folder = purchase_event.events_dir()
    try:
        files = [p for p in folder.glob("*.json") if p.is_file() and not p.is_symlink()]
        files.sort(key=lambda p: (p.stat().st_mtime, p.name))
    except OSError:
        files = []
    logi = _logistics_conn()
    results, errors = [], []
    try:
        for index, path in enumerate(files):
            name = path.name if FILE_NAME.fullmatch(path.name) else f"#{index}"
            try:
                event = purchase_event.load_event(path)
                seen = conn.execute("SELECT 1 FROM intake_seen WHERE event_id=?", (event["id"],)).fetchone()
                if seen is not None:
                    continue  # includes the owner's own chat event files, already applied
                _refuse_non_file(event)
                results.append(apply_event(conn, event, logi))
                conn.commit()
            except EventError as exc:
                conn.rollback()
                errors.append({"file": name, "error": str(exc)})
            except Exception:  # one bad file never blocks the rest; the error text may hold input, so drop it
                conn.rollback()
                errors.append({"file": name, "error": "failed: intake"})
    finally:
        if logi is not None:
            logi.close()
    return {"processed": len(results), "results": results, "errors": errors}


def _order_line_by_number(conn, label: str, n: int):
    order = conn.execute("SELECT id FROM purchase_order WHERE label=?", (label,)).fetchone()
    if order is None:
        raise InvError("no such order")
    lines = _order_lines(conn, order["id"])
    if not 1 <= n <= len(lines):
        raise InvError("no such order line")
    return order["id"], lines[n - 1]


def _pending_row(conn, pending_id):
    """The row by integer id or by its 32-hex uid (the one `inv.py status` shows under To resolve)."""
    text = str(pending_id).strip()
    if inv_db.UID_PATTERN.fullmatch(text):
        row = conn.execute("SELECT * FROM intake_pending WHERE uid=?", (text,)).fetchone()
    elif text.isascii() and text.isdigit():
        row = conn.execute("SELECT * FROM intake_pending WHERE id=?", (int(text),)).fetchone()
    else:
        raise InvError("pending id must be a number or a 32-character uid")
    if row is None:
        raise InvError("no such pending row")
    if row["resolved_at"] is not None:
        raise InvError("pending row is already resolved")
    return row


def _close(conn, pending_id: int, resolution: str) -> None:
    inv_db.write(conn, "intake_pending", "update", {"resolved_at": _now(), "resolution": resolution}, pending_id)


def _resolve_line(conn, row, spec: str) -> dict:
    label, sep, number = spec.rpartition(":")
    if not sep or not label or not number.isdigit():
        raise InvError("--line needs <order label>:<n>")
    order_id, line = _order_line_by_number(conn, label, int(number))
    if row["order_id"] is not None and row["order_id"] != order_id:
        raise InvError("that line is on a different order")
    out = _Out()
    shipment_uid = None
    try:
        shipment_uid = (json.loads(row["notes"]) or {}).get("shipment") if row["notes"] else None
    except (ValueError, AttributeError):
        shipment_uid = None
    if row["reason"] == "confirm status":
        raise InvError("a held status is resolved with --apply or --dismiss, not --line")
    if not shipment_uid:
        raise InvError("this row names no shipment to link; use --dismiss")
    linked = _link_units(conn, out, line["id"], shipment_uid, row["qty"])
    _close(conn, row["id"], f"line {label}:{int(number)}")
    return {"pending": row["id"], "resolved": True, "linked": linked, "units": out.units}


def _resolve_apply(conn, row, spool_label) -> dict:
    if row["reason"] != "confirm status" or row["held_status"] not in HELD:
        raise InvError("--apply only applies to a pending row with reason 'confirm status'")
    lines = _order_lines(conn, row["order_id"]) if row["order_id"] is not None else []
    n = row["line_index"]
    if n is None or not 1 <= n <= len(lines):
        raise InvError("pending row names no order line")
    line = lines[n - 1]
    status = row["held_status"]
    units = conn.execute("SELECT id, uid FROM unit WHERE order_line_id=? ORDER BY seq", (line["id"],)).fetchall()
    needed = _spool_needed(conn, [u["id"] for u in units]) if status == "RECEIVED" else []
    _require_spool_label(needed, spool_label)
    out = _Out()
    now = _now()
    spools = _create_spools(conn, needed, spool_label, now[:10])
    for unit in units:
        _unit_event(conn, out, unit["id"], now, status, "chat", None)
    _close(conn, row["id"], f"applied {status}")
    return {"pending": row["id"], "resolved": True, "applied": status, "units": out.units, "spools": spools}


def cmd_resolve(conn, a) -> dict:
    chosen = [x for x in (a.line, a.dismiss, a.apply or None) if x]
    if len(chosen) != 1:
        raise InvError("resolve needs exactly one of --line, --dismiss, --apply")
    if a.spool_label and not a.apply:
        raise InvError("--spool-label goes with --apply")
    row = _pending_row(conn, a.pending_id)
    if a.line:
        return _resolve_line(conn, row, a.line)
    if a.dismiss:
        _close(conn, row["id"], "dismissed: " + a.dismiss.strip()[:200])
        return {"pending": row["id"], "resolved": True, "dismissed": True}
    return _resolve_apply(conn, row, a.spool_label)


def _photo_file_fd(path_text: str):
    """Open a receipt photo description: directly in photos_dir(), never a link, a pipe or a folder."""
    photos = purchase_event.photos_dir()
    if photos == purchase_event.events_dir().resolve():
        raise InvError("not_allowed: file")
    try:
        path = Path(os.path.abspath(os.path.expanduser(path_text)))
        if path.parent.resolve() != photos:
            raise InvError("not_allowed: file")
        # O_NONBLOCK only keeps a pipe from hanging the open; fstat then refuses it
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (OSError, ValueError):
        raise InvError("not_allowed: file") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InvError("not_allowed: file")
        with os.fdopen(fd, "rb") as fh:
            fd = None
            raw = fh.read(purchase_event.MAX_BYTES + 1)
    except OSError:
        raise InvError("not_allowed: file") from None
    finally:
        if fd is not None:
            os.close(fd)
    return raw


def cmd_receipt(conn, a) -> dict:
    """`receipt --where` mints an id and shows the photos folder; `receipt --file` applies one receipt event."""
    if bool(a.file) == bool(a.where):
        raise InvError("receipt needs --file or --where")
    if a.where:
        photos = purchase_event.photos_dir()
        if photos == purchase_event.events_dir().resolve():
            raise InvError("not_allowed: file")
        try:
            photos.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            raise InvError("cannot create the photos folder") from None
        return {"photos_dir": str(photos), "id": inv_lifecycle._event_id(conn, photos, "photo", scatter=True)}
    raw = _photo_file_fd(a.file)
    try:
        if len(raw) > purchase_event.MAX_BYTES:
            raise EventError("too_large: file")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (RecursionError, UnicodeDecodeError, ValueError):
            raise EventError("bad_json: file") from None
        event = purchase_event.validate(doc)
        if event["channel"] != "photo":
            raise EventError("not_allowed: channel")
        if event["kind"] != "receipt":
            raise EventError("not_allowed: kind")
        return apply_event(conn, event, None)
    except EventError as exc:
        raise InvError(str(exc)) from None


def cmd_intake(conn, a) -> dict:
    if getattr(a, "isub", None) == "resolve":
        return cmd_resolve(conn, a)
    if a.file and a.pending_dir:
        raise InvError("use --file or --pending-dir, not both")
    if a.file:
        return _intake_file(conn, a)
    if a.pending_dir:
        return _intake_pending_dir(conn)
    raise InvError("intake needs --file, --pending-dir or resolve")


def add_parser(top, parser_class) -> None:
    q = top.add_parser("receipt")
    q.add_argument("--file", help="one photo receipt event JSON file, directly in the photos folder")
    q.add_argument("--where", action="store_true", help="show the photos folder and a fresh event id")
    q.set_defaults(fn=cmd_receipt)
    p = top.add_parser("intake")
    p.add_argument("--file", help="one purchase-event JSON file (email events only)")
    p.add_argument("--pending-dir", action="store_true", help="every unseen file in the purchases events folder")
    p.set_defaults(fn=cmd_intake, isub=None)
    sub = p.add_subparsers(dest="isub", required=False, parser_class=parser_class)
    r = sub.add_parser("resolve")
    r.add_argument("pending_id", help="the row's integer id or its uid, as shown under To resolve")
    r.add_argument("--line", help="<order label>:<n>")
    r.add_argument("--dismiss", help="reason")
    r.add_argument("--apply", action="store_true", help="write the held status")
    r.add_argument("--spool-label")
    r.set_defaults(fn=cmd_intake)

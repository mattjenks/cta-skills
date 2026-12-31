"""`list`, `show`, `links` and `digest`: read orders back. Nothing here writes to the database."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import orders_capture
import orders_db
from orders_db import OrdersDbError, OrdersError

FILTER_SCHEMA = "cta.orders.filter"
FILTER_KEYS = ("person", "type", "since", "until", "design", "text")
# The filters each list takes. `since` and `until` are on the asked date; in `finished`, the finished date.
KINDS = {
    "open": ("person", "type", "since", "until"),
    "sales": ("person", "since", "until"),
    "gifts": ("person", "since", "until"),
    "rnd": ("person", "since", "until"),
    "due": ("person", "type"),
    "finished": ("person", "type", "since", "until", "design"),
    "missing": ("person", "type"),
    "design": ("design",),
    "search": ("person", "text"),
    "health": (),
}
ONE_TYPE = {"sales": "sale", "gifts": "gift", "rnd": "rnd"}
PAGE = 25
DUE_DAYS = 7
DIGEST_SCHEMA = "cta.orders.digest"
DIGEST_NEXT = 3  # later orders fill the digest up to this many rows
# `strip_contacts` leaves addresses alone, so the digest removes them first, in any letter case.
_ADDRESS_RE = re.compile(orders_db._URL_RE.pattern, re.IGNORECASE)
# Joiners, fillers and variation selectors: they draw nothing, but `isprintable` says they do.
_INVISIBLE_RE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
DESIGNS_SCHEMA = "cta.fabrication.files"
DESIGNS_AGE = timedelta(minutes=10)
# Fabrication's own link roles, which are not in `link_role`.
DESIGN_ROLES = {"original": "Source model", "part": "Part", "remix_of": "Remix of", "reference": "Reference"}


# ---------------------------------------------------------------- reading rows

_ORDERS_SQL = """
SELECT o.*,
  (SELECT on_date FROM status_change s WHERE s.order_id = o.id AND s.new_status = 'closed'
    ORDER BY s.id DESC LIMIT 1) AS closed_on,
  (SELECT on_date FROM status_change s WHERE s.order_id = o.id AND s.new_status = 'cancelled'
    ORDER BY s.id DESC LIMIT 1) AS cancelled_on,
  (SELECT on_date FROM status_change s WHERE s.order_id = o.id AND s.new_status = 'delivered'
    ORDER BY s.id DESC LIMIT 1) AS delivered_on
FROM print_order o ORDER BY o.id
"""
# Several orders' rows in one query each: the ids travel as one bound JSON list.
_ITEMS_SQL = "SELECT * FROM item WHERE order_id IN (SELECT value FROM json_each(?)) ORDER BY id"
_COLORED_SQL = ("SELECT DISTINCT c.item_id FROM item_color c JOIN item i ON i.id = c.item_id"
                " WHERE i.order_id IN (SELECT value FROM json_each(?))")
_DROPPED_SQL = ("SELECT order_id, detail, item_id FROM not_needed"
                " WHERE order_id IN (SELECT value FROM json_each(?))")
_DESIGNS_SQL = ("SELECT i.order_id, d.design_id, d.title FROM item_design d JOIN item i ON i.id = d.item_id"
                " WHERE i.order_id IN (SELECT value FROM json_each(?)) ORDER BY d.id")
# `?1` is the pattern, with `\` before each `%`, `_` and `\` of the text.
_SEARCH_SQL = r"""
SELECT id FROM print_order WHERE display_name LIKE ?1 ESCAPE '\' OR notes LIKE ?1 ESCAPE '\'
UNION SELECT order_id FROM item WHERE description LIKE ?1 ESCAPE '\' OR material LIKE ?1 ESCAPE '\'
  OR special_requirements LIKE ?1 ESCAPE '\'
UNION SELECT COALESCE(l.order_id, i.order_id) FROM link l LEFT JOIN item i ON i.id = l.item_id
  WHERE l.url LIKE ?1 ESCAPE '\' OR l.label LIKE ?1 ESCAPE '\'
"""
_BUILDS_SQL = """
SELECT i.order_id AS "order", i.id AS item, i.description,
  SUM(j.role = 'prototype') AS prototypes, SUM(j.role = 'reprint') AS reprints
FROM item_job j JOIN item i ON i.id = j.item_id
WHERE j.role IN ('prototype', 'reprint')
GROUP BY i.id ORDER BY i.order_id, i.id
"""


def _is_open(order) -> bool:
    return order["status"] not in ("closed", "cancelled")


def _overdue(order) -> bool:
    return (_is_open(order) and order["status"] != "delivered"
            and order["due_on"] is not None and order["due_on"] < date.today().isoformat())


def _by_order(conn, sql: str, ids: list[int]) -> dict[int, list]:
    found: dict[int, list] = {}
    for row in conn.execute(sql, (json.dumps(ids),)):
        found.setdefault(row["order_id"], []).append(row)
    return found


def _designs(conn, orders: list) -> dict[int, list[dict]]:
    """Each order's designs, each design once, in one query."""
    found = _by_order(conn, _DESIGNS_SQL, [o["id"] for o in orders])
    return {o["id"]: list({d["design_id"]: {"design_id": d["design_id"], "title": d["title"]}
                           for d in found.get(o["id"], [])}.values()) for o in orders}


def _has_design(designs: list[dict], design_id: str) -> bool:
    return any(d["design_id"] == design_id for d in designs)


def _missing(conn, orders: list) -> dict[int, list[dict]]:
    """The missing details of each of `orders`, one query per table."""
    ids = [o["id"] for o in orders]
    items = _by_order(conn, _ITEMS_SQL, ids)
    colored = {r[0] for r in conn.execute(_COLORED_SQL, (json.dumps(ids),))}
    dropped = _by_order(conn, _DROPPED_SQL, ids)
    return {o["id"]: orders_capture.missing_from_rows(
        o, items.get(o["id"], []), colored, {(r["detail"], r["item_id"]) for r in dropped.get(o["id"], [])})
        for o in orders}


# ---------------------------------------------------------------- filters

def _check_filters(conn, kind: str, given: dict) -> dict:
    """The filters of the request, each one checked. A filter the list does not take is refused."""
    if set(given) - {"schema", *FILTER_KEYS}:
        raise OrdersError(f"file: unknown key; allowed: {', '.join(FILTER_KEYS)}")
    filters = {k: v for k, v in given.items() if k != "schema" and v is not None}
    for name, value in filters.items():
        if name not in KINDS[kind]:
            raise OrdersError(f"{name}: the {kind} list does not use this filter")
        if not isinstance(value, str) or not value.strip():
            raise OrdersError(f"{name}: must be text")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise OrdersError(f"{name}: must be valid text") from None
        filters[name] = value.strip()
    for name in ("since", "until"):
        if name in filters:
            orders_db.iso_date(name, filters[name])
    # A retired type still names old orders, so it stays a filter.
    if "type" in filters and not conn.execute("SELECT 1 FROM order_type WHERE code=?", (filters["type"],)).fetchone():
        raise OrdersError("type: not a known type")
    if "person" in filters and not orders_capture.same_person(filters["person"], filters["person"]):
        raise OrdersError("person: must hold a name")
    if kind == "design" and "design" not in filters:
        raise OrdersError("design: required")
    if kind == "search" and not filters:
        raise OrdersError("text: give text or person")
    return filters


def _keep(orders: list, filters: dict, dated: str = "asked_on") -> list:
    """The orders that pass `person`, `type`, and `since` and `until` on the date column `dated`."""
    person, kind = filters.get("person"), filters.get("type")
    since, until = filters.get("since"), filters.get("until")
    kept = []
    for order in orders:
        if kind and order["type"] != kind:
            continue
        if since and not (order[dated] and order[dated] >= since):
            continue
        if until and not (order[dated] and order[dated] <= until):
            continue
        if person and not orders_capture.same_person(person, order["display_name"]):
            continue
        kept.append(order)
    return kept


# ---------------------------------------------------------------- lists

def _urgency(order) -> tuple:
    """Overdue first, then dated, both by due date; then undated."""
    group = 0 if _overdue(order) else 1 if order["due_on"] else 2
    return group, order["due_on"] or "", order["id"]


def _select(conn, kind: str, filters: dict, orders: list) -> tuple[list, dict, dict]:
    """The list's orders in order, the extra keys of the answer, and each order's extra row keys."""
    extra, more = {}, {}
    if kind == "finished":
        finished = _keep([o for o in orders if o["status"] == "closed"], filters, "closed_on")
        cancelled = _keep([o for o in orders if o["status"] == "cancelled"], filters, "cancelled_on")
        designs = _designs(conn, finished + cancelled)
        if "design" in filters:
            finished = [o for o in finished if _has_design(designs[o["id"]], filters["design"])]
            cancelled = [o for o in cancelled if _has_design(designs[o["id"]], filters["design"])]
        finished.sort(key=lambda o: o["closed_on"] or "", reverse=True)  # stable: ties stay by number
        more = {o["id"]: {"finished_on": o["closed_on"], "designs": designs[o["id"]]} for o in finished}
        return finished, {"cancelled": len(cancelled)}, more
    if kind == "design":
        designs = _designs(conn, orders)
        found = [o for o in orders if _has_design(designs[o["id"]], filters["design"])]
        more = {o["id"]: {"asked_on": o["asked_on"], "designs": designs[o["id"]]} for o in found}
        return found, extra, more
    if kind == "search":
        found = _keep(orders, filters)
        if "text" in filters:
            text = filters["text"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            ids = {r[0] for r in conn.execute(_SEARCH_SQL, (f"%{text}%",))}
            found = [o for o in found if o["id"] in ids]
        kept = [o for o in found if o["status"] != "cancelled"]
        extra = {"cancelled": len(found) - len(kept)}
        return kept[::-1], extra, {o["id"]: {"asked_on": o["asked_on"]} for o in kept}

    found = _keep([o for o in orders if _is_open(o)], filters)
    if kind in ONE_TYPE:
        found = [o for o in found if o["type"] == ONE_TYPE[kind]]
    if kind == "rnd":
        found.sort(key=lambda o: o["last_activity_at"] or "", reverse=True)
        more = {o["id"]: {"last_activity_at": o["last_activity_at"]} for o in found}
    elif kind == "missing":
        missing = _missing(conn, found)
        found = sorted((o for o in found if missing[o["id"]]),
                       key=lambda o: (o["display_name"].casefold(), o["id"]))
        more = {o["id"]: {"missing": missing[o["id"]]} for o in found}
    elif kind == "gifts":
        found.sort(key=lambda o: (*_urgency(o)[:2], "" if o["due_on"] else o["asked_on"], o["id"]))
        more = {o["id"]: {"occasion": o["occasion"], "asked_on": o["asked_on"]} for o in found}
    else:
        if kind == "due":
            extra = {"undated": sum(o["due_on"] is None for o in found)}
            last = (date.today() + timedelta(days=DUE_DAYS)).isoformat()
            found = [o for o in found
                     if o["status"] != "delivered" and o["due_on"] is not None and o["due_on"] <= last]
        found.sort(key=_urgency)
    return found, extra, more


def _rows(conn, orders: list, more: dict) -> list[dict]:
    items = _by_order(conn, _ITEMS_SQL, [o["id"] for o in orders])
    return [{"order": o["id"], "person": o["display_name"], "type": o["type"],
             "items": [i["description"] for i in items.get(o["id"], [])], "due_on": o["due_on"],
             "due_estimated": bool(o["due_estimated"]), "overdue": _overdue(o), "status": o["status"],
             "waiting_on": o["waiting_on"], **more.get(o["id"], {})} for o in orders]


def _health(conn, orders: list) -> tuple[list[dict], dict]:
    """The items with prototypes or reprints, and the figures over all orders."""
    current = [o for o in orders if _is_open(o)]
    delivered = [o for o in orders if o["status"] in ("delivered", "closed") and o["delivered_on"]]
    dated = [o for o in delivered if o["due_on"]]
    on_time = sum(o["delivered_on"] <= o["due_on"] for o in dated)
    days = [(date.fromisoformat(o["delivered_on"]) - date.fromisoformat(o["asked_on"])).days for o in delivered]
    figures = {
        "no_person": sum(not (o["contact_id"] or o["customer_number"]) for o in current),
        "missing_details": sum(map(bool, _missing(conn, current).values())),
        "on_time": {"on_time": on_time, "late": len(dated) - on_time, "undated": len(delivered) - len(dated),
                    "share": round(on_time / len(dated), 2) if dated else None},
        "median_days": statistics.median(days) if days else None,
    }
    return [dict(r) for r in conn.execute(_BUILDS_SQL)], figures


def run_list(conn, kind: str, given: dict, *, show_all: bool = False) -> dict:
    filters = _check_filters(conn, kind, given)
    orders = conn.execute(_ORDERS_SQL).fetchall()
    if kind == "health":
        found, extra = _health(conn, orders)
    else:
        found, extra, more = _select(conn, kind, filters, orders)
    page = found if show_all else found[:PAGE]
    rows = page if kind == "health" else _rows(conn, page, more)
    return {"list": kind, "total": len(found), "shown": len(rows), "rows": rows, **extra}


# ---------------------------------------------------------------- the digest file

def _plain(text: str) -> str:
    """One line with no web address and no contact details, for text that goes into an email."""
    # Hidden characters go first: they split a contact detail that the email would show joined again.
    text = "".join(c for c in _INVISIBLE_RE.sub("", text) if c.isprintable() or c.isspace())
    text = " ".join(text.split())
    text = _ADDRESS_RE.sub(orders_db.LEFT_OUT, text)
    return orders_db.strip_contacts(text)[0]


def _counted(item) -> str:
    name, quantity = _plain(item["description"]), item["quantity"]
    return f"{name} ({quantity})" if quantity and quantity > 1 else name


def digest(conn) -> dict:
    """Overdue orders and those due within `DUE_DAYS`, then later ones up to `DIGEST_NEXT` rows."""
    current = [o for o in conn.execute(_ORDERS_SQL) if _is_open(o)]
    dated = sorted((o for o in current if o["status"] != "delivered" and o["due_on"]), key=_urgency)
    last = (date.today() + timedelta(days=DUE_DAYS)).isoformat()
    due = [o for o in dated if o["due_on"] <= last]
    found = due + [o for o in dated if o["due_on"] > last][:max(0, DIGEST_NEXT - len(due))]
    page = found[:PAGE]
    items = _by_order(conn, _ITEMS_SQL, [o["id"] for o in page])
    labels = dict(conn.execute("SELECT code, label FROM order_status"))
    rows = [{"when": "overdue" if _overdue(o) else "week" if o["due_on"] <= last else "next",
             "person": _plain(o["display_name"]), "items": [_counted(i) for i in items.get(o["id"], [])],
             "due_on": o["due_on"], "due_estimated": bool(o["due_estimated"]),
             "status": labels.get(o["status"], "")} for o in page]
    return {"schema": DIGEST_SCHEMA, "version": 1, "ok": True, "errors": [], "rows": rows,
            "more": len(found) - len(page), "open": len(current),
            "undated": sum(o["due_on"] is None for o in current),
            "waiting_on_them": sum(o["waiting_on"] == "them" for o in current)}


# ---------------------------------------------------------------- one order

_ORDER_SQL = "SELECT * FROM print_order WHERE id=?"
_LINKS_SQL = ("SELECT l.id, l.url, l.label, l.role, l.item_id AS item, r.label AS role_label"
              " FROM link l LEFT JOIN link_role r ON r.code = l.role"
              " WHERE l.order_id = ?1 OR l.item_id IN (SELECT id FROM item WHERE order_id = ?1) ORDER BY l.id")
_COLORS_SQL = "SELECT part, color FROM item_color WHERE item_id=? ORDER BY id"
_ITEM_DESIGNS_SQL = "SELECT id, design_id, title FROM item_design WHERE item_id=? ORDER BY id"
_JOBS_SQL = "SELECT id, job_label, role, reason, checked FROM item_job WHERE item_id=? ORDER BY id"
_PHOTOS_SQL = "SELECT id, path, caption, item_id AS item FROM photo WHERE order_id=? ORDER BY id"
_HISTORY_SQL = "SELECT old_status, new_status, on_date, note FROM status_change WHERE order_id=? ORDER BY id"
_NOT_NEEDED_SQL = "SELECT id, detail, item_id AS item FROM not_needed WHERE order_id=? ORDER BY id"


def _order(conn, order_id: int):
    try:
        order = conn.execute(_ORDER_SQL, (order_id,)).fetchone()
    except OverflowError:  # a number too large for the database
        order = None
    if order is None:
        raise OrdersError("order: no such order")
    return order


def _all(conn, sql: str, key: int) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, (key,))]


def show(conn, order_id: int) -> dict:
    order = dict(_order(conn, order_id))
    items = _all(conn, "SELECT * FROM item WHERE order_id=? ORDER BY id", order_id)
    for item in items:
        item["colors"] = _all(conn, _COLORS_SQL, item["id"])
        item["designs"] = _all(conn, _ITEM_DESIGNS_SQL, item["id"])
        item["jobs"] = _all(conn, _JOBS_SQL, item["id"])
    links = _all(conn, _LINKS_SQL, order_id)
    for link in links:
        del link["role_label"]
    return {"order": order.pop("id"), "person": order.pop("display_name"), **order, "overdue": _overdue(order),
            "items": items, "links": links, "photos": _all(conn, _PHOTOS_SQL, order_id),
            "history": _all(conn, _HISTORY_SQL, order_id), "not_needed": _all(conn, _NOT_NEEDED_SQL, order_id),
            "missing": orders_capture.missing_details(conn, order_id),
            "safety": orders_capture.safety_notes(conn, order_id)}


def _optional_text(value) -> bool:
    return value is None or isinstance(value, str)


def _design_links(doc: dict) -> dict[str, list[dict]]:
    """Each design's links in a fabrication result file made in the last 10 minutes."""
    bad = OrdersError("designs-file: not a fabrication files result")
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(doc["created_at"])
    except (KeyError, TypeError, ValueError):  # TypeError: not text, or no time zone
        raise bad from None
    if abs(age) > DESIGNS_AGE:
        raise OrdersError("designs-file: older than 10 minutes; run the files command again")
    if doc.get("schema_version") != 1 or not isinstance(doc.get("designs"), list):
        raise bad
    found = {}
    for design in doc["designs"]:
        if not (isinstance(design, dict) and isinstance(design.get("design_id"), str)
                and isinstance(design.get("links"), list)):
            raise bad
        links = []
        for link in design["links"]:
            if not (isinstance(link, dict) and isinstance(link.get("url"), str)
                    and _optional_text(link.get("label")) and _optional_text(link.get("role"))):
                raise bad
            role = link.get("role")
            links.append({"url": link["url"], "label": link.get("label"), "role": DESIGN_ROLES.get(role, role),
                          "item": None, "design_id": design["design_id"]})
        found[design["design_id"]] = links
    return found


def links(conn, order_id: int, designs: dict[str, list[dict]] | None) -> dict:
    """The order's own links, then each of its designs'. `designs` is None without a result file."""
    _order(conn, order_id)
    found = [{"url": r["url"], "label": r["label"], "role": r["role_label"], "item": r["item"], "design_id": None}
             for r in _all(conn, _LINKS_SQL, order_id)]
    wanted = list(dict.fromkeys(r["design_id"] for r in conn.execute(_DESIGNS_SQL, (json.dumps([order_id]),))))
    for design_id in wanted:
        found += (designs or {}).get(design_id, [])
    answer = {"order": order_id, "links": found}
    if designs is None or set(wanted) - set(designs):
        answer["designs"] = "not checked"
    return answer


# ---------------------------------------------------------------- commands

def _reader():
    """A read-only connection. Before there is a database, an empty one in memory: reading creates no file."""
    if orders_db.db_path().exists():
        return orders_db.connect(readonly=True)
    return orders_db.connect(Path(":memory:"))

def cmd_list(args) -> dict:
    from orders import take_file  # here, because orders.py imports this module

    given = take_file(args.file, FILTER_SCHEMA) if args.file else {}
    with contextlib.closing(_reader()) as conn:
        return run_list(conn, args.kind, given, show_all=args.all)


def cmd_show(args) -> dict:
    with contextlib.closing(_reader()) as conn:
        return show(conn, args.order)


def cmd_links(args) -> dict:
    from orders import take_file

    designs = _design_links(take_file(args.designs_file, DESIGNS_SCHEMA)) if args.designs_file else None
    with contextlib.closing(_reader()) as conn:
        return links(conn, args.order, designs)


def cmd_digest(args) -> dict:
    out = Path(args.out)
    if not out.is_absolute() or out.suffix != ".json":
        raise OrdersError("out: must be an absolute path to a new .json file")
    try:
        with contextlib.closing(_reader()) as conn:
            data = json.dumps(digest(conn))
    except (sqlite3.Error, OSError):  # their messages can hold a path or a stored value
        raise OrdersDbError("database: cannot be read") from None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(out, flags, 0o600), "w", encoding="utf-8") as fh:
            fh.write(data + "\n")
    except OSError:
        raise OrdersError("out: cannot create the file; it must be new, in a folder that exists") from None
    return {"ok": True, "out": args.out}


def register(sub) -> None:
    parser = sub.add_parser("list", help="list or search orders")
    parser.add_argument("kind", choices=tuple(KINDS), metavar="kind")
    parser.add_argument("--file", help="filters")
    parser.add_argument("--all", action="store_true", help="every row, not the first 25")
    parser.set_defaults(func=cmd_list)

    parser = sub.add_parser("show", help="one order in full")
    parser.add_argument("order", type=int)
    parser.set_defaults(func=cmd_show)

    parser = sub.add_parser("links", help="an order's links and its designs'")
    parser.add_argument("order", type=int)
    parser.add_argument("--designs-file", help="a result file from fabrication")
    parser.set_defaults(func=cmd_links)

    parser = sub.add_parser("digest", help="write the file for the daily digest")
    parser.add_argument("--out", required=True, help="a new .json file")
    parser.set_defaults(func=cmd_digest)

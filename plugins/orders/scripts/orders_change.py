"""`update`, `split`, `design` and `close`: change an order that is already saved.

Each command is one write group, so one `undo` reverts it.
"""
from __future__ import annotations

import argparse
import contextlib
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import orders_db
from orders_capture import (
    DETAILS,
    ITEM_KEYS,
    _entries,
    _flag,
    _item,
    _known,
    _text,
    _url,
    _words,
    add_link,
    add_photo,
    clean_fields,
    missing_details,
    safety_notes,
)
from orders_db import OrdersError

UPDATE_SCHEMA = "cta.orders.update"
DESIGNS_SCHEMA = "cta.fabrication.files"
DESIGNS_AGE = timedelta(minutes=10)
MISSING = ("design", "final model", "print settings", "photo")
UNCHECKED = "could not check the designs"
SELL_ANSWERS = ("yes", "no", "needs_license", "not_checked")  # the codes fabrication writes
ORDER_TEXT = ("type", "arrived_by", "passed_on_by", "occasion", "notes")
ORDER_KEYS = ("person", *ORDER_TEXT, "asked_on", "due_on", "due_estimated")
UPDATE_KEYS = ("schema", *ORDER_KEYS, "status", "status_on", "status_note", "waiting_on", "items", "links",
               "photos", "not_needed", "jobs", "remove")
JOB_ROLES = ("prototype", "final", "reprint")
# The rows `remove` may name, each with the query for the ids one order has.
REMOVABLE = {
    "item": "SELECT id FROM item WHERE order_id=?",
    "link": "SELECT id FROM link WHERE order_id=?",
    "photo": "SELECT id FROM photo WHERE order_id=?",
    "item_design": "SELECT d.id FROM item_design d JOIN item i ON i.id = d.item_id WHERE i.order_id=?",
    "item_job": "SELECT j.id FROM item_job j JOIN item i ON i.id = j.item_id WHERE i.order_id=?",
    "not_needed": "SELECT id FROM not_needed WHERE order_id=?",
}
# What goes with a removed item.
ITEM_ROWS = {
    "item_color": "SELECT id FROM item_color WHERE item_id=?",
    "item_design": "SELECT id FROM item_design WHERE item_id=?",
    "item_job": "SELECT id FROM item_job WHERE item_id=?",
    "link": "SELECT id FROM link WHERE item_id=?",
    "photo": "SELECT id FROM photo WHERE item_id=?",
    "not_needed": "SELECT id FROM not_needed WHERE item_id=?",
}
CHOICES = {"type": "order_type", "arrived_by": "arrival", "waiting_on": "waiting_on"}
DONE = ("closed", "cancelled")
MAX_ID = 2**63 - 1


def _order(conn, order_id: int) -> dict:
    row = conn.execute("SELECT * FROM print_order WHERE id=?", (order_id,)).fetchone()
    if row is None:
        raise OrdersError("order: no such order")
    return dict(row)


def _order_fields(doc: dict, left_out: list[str]) -> dict:
    """The order columns the file gives. `null` clears the optional ones."""
    given = {c: _text(c, doc[c]) for c in ORDER_TEXT if c in doc}
    if "person" in doc:
        given["display_name"] = _text("person", doc["person"])
    fields, names = clean_fields("print_order", given)
    left_out += ["person" if name == "display_name" else name for name in names]
    if "asked_on" in doc:
        fields["asked_on"] = orders_db.iso_date("asked_on", doc["asked_on"], future=False)
    if "due_on" in doc:
        fields["due_on"] = None if doc["due_on"] is None else orders_db.iso_date("due_on", doc["due_on"])
    if "due_estimated" in doc:
        fields["due_estimated"] = _flag("due_estimated", doc["due_estimated"])
    for column, name in (("display_name", "person"), ("type", "type")):
        if column in fields and fields[column] is None:
            raise OrdersError(f"{name}: cannot be cleared")
    if "display_name" in fields and not _words(fields["display_name"]):  # as `add` treats it
        raise OrdersError("person: required")
    return fields


def _status_date(conn, order_id: int) -> str | None:
    """The date of the newest row in the order's history."""
    row = conn.execute("SELECT on_date FROM status_change WHERE order_id=? ORDER BY id DESC LIMIT 1",
                       (order_id,)).fetchone()
    return row[0] if row else None


def _status(doc: dict, order: dict, since: str | None,
            left_out: list[str]) -> tuple[str, str, str | None] | None:
    """The status to record as (code, date, note), or None when the order's history stays as it is."""
    if "status" not in doc:
        if "status_on" in doc or "status_note" in doc:
            raise OrdersError("status: required with status_on or status_note")
        return None
    status = _text("status", doc["status"])
    if status is None:
        raise OrdersError("status: cannot be cleared")
    if status == "closed":
        raise OrdersError("status: use close")
    on = (date.today().isoformat() if doc.get("status_on") is None
          else orders_db.iso_date("status_on", doc["status_on"], future=False))
    cleaned, names = clean_fields("status_change", {"note": _text("status_note", doc.get("status_note"))})
    left_out += ["status_note" for _ in names]
    redated = doc.get("status_on") is not None and on != since
    if status == order["status"] and cleaned["note"] is None and not redated:
        return None
    return status, on, cleaned["note"]


def _waiting_on(doc: dict, old: str, new: str) -> dict:
    """The `waiting_on` column to write, if any, when the status goes from `old` to `new`."""
    given = {"waiting_on": _text("waiting_on", doc["waiting_on"])} if "waiting_on" in doc else {}
    if given and given["waiting_on"] is None:
        raise OrdersError("waiting_on: cannot be cleared")
    if new in DONE:
        return {"waiting_on": "nobody"} if given or new != old else {}
    if old in DONE:
        return {"waiting_on": "me", **given}
    return given


# ---------------------------------------------------------------- items and what hangs on them

def _ids(conn, order_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM item WHERE order_id=? ORDER BY id", (order_id,))]


def _item_id(field: str, value, items: list[int]) -> int:
    """`value` when it is the id of one of `items`. With one item, None means that one."""
    if value is None and len(items) == 1:
        return items[0]
    if type(value) is not int or value not in items:
        raise OrdersError(f"{field}: no such item on this order")
    return value


def _item_or_order(field: str, value, items: list[int]) -> int | None:
    """Like `_item_id`, but None means the whole order."""
    return None if value is None else _item_id(field, value, items)


def _colors(conn, item_id: int, colors: list[dict]) -> bool:
    """Make `colors` the item's colors. True when that changed something."""
    have = conn.execute("SELECT id, part, color FROM item_color WHERE item_id=? ORDER BY id", (item_id,)).fetchall()
    if [(r["part"], r["color"]) for r in have] == [(c["part"], c["color"]) for c in colors]:
        return False
    for row in have:
        orders_db.write(conn, "item_color", "delete", {}, row["id"])
    for color in colors:
        orders_db.write(conn, "item_color", "insert", {"item_id": item_id, **color})
    return True


def _items(conn, order_id: int, entries: list[dict], removed: set[int], left_out: list[str]) -> bool:
    """Change the items that have an `id` and add the others. True when anything changed."""
    changed = False
    for entry in entries:
        given = {k: v for k, v in entry.items() if k != "id"}
        if entry.get("id") is None:
            row, colors = _item(given, left_out)
            item_id = orders_db.write(conn, "item", "insert", {"order_id": order_id, **row})
            _colors(conn, item_id, colors)
            changed = True
            continue
        item_id = _item_id("items.id", entry["id"], [i for i in _ids(conn, order_id) if i not in removed])
        # `_item` checks a whole item, so stand in a description and keep only what the file gives.
        row, colors = _item({"description": "item", **given}, left_out)
        have = conn.execute("SELECT * FROM item WHERE id=?", (item_id,)).fetchone()
        changes = {c: v for c, v in row.items() if c in given and v != have[c]}
        if changes:
            orders_db.write(conn, "item", "update", changes, item_id)
            changed = True
        if "colors" in given:
            changed = _colors(conn, item_id, colors) or changed
    return changed


def _links(conn, order_id: int, entries: list[dict], items: list[int], left_out: list[str]) -> bool:
    """Add the links. An address the order or item already has is skipped."""
    changed = False
    for entry in entries:
        cleaned, names = clean_fields("link", entry)
        left_out += names
        item_id = _item_or_order("links.item", entry.get("item"), items)
        if conn.execute("SELECT 1 FROM link WHERE order_id=? AND item_id IS ? AND url=?",
                        (order_id, item_id, _url(entry.get("url")))).fetchone():
            continue
        add_link(conn, order_id, item_id, cleaned)
        changed = True
    return changed


def _photos(conn, order_id: int, entries: list[dict], items: list[int], left_out: list[str],
            created: list[Path]) -> bool:
    have = {r[0] for r in conn.execute("SELECT id FROM photo WHERE order_id=?", (order_id,))}
    changed = False
    for entry in entries:
        cleaned, names = clean_fields("photo", entry)
        left_out += names
        item_id = _item_or_order("photos.item", entry.get("item"), items)
        photo_id, file = add_photo(conn, order_id, item_id, entry.get("path"), cleaned.get("caption"))
        if file:
            created.append(file)
        changed = changed or photo_id not in have
    return changed


def _not_needed(conn, order_id: int, entries: list[dict], items: list[int]) -> bool:
    changed = False
    for entry in entries:
        if entry.get("detail") not in DETAILS:
            raise OrdersError(f"not_needed.detail: must be one of {', '.join(DETAILS)}")
        row = {"order_id": order_id, "detail": entry["detail"],
               "item_id": _item_or_order("not_needed.item", entry.get("item"), items)}
        if conn.execute("SELECT 1 FROM not_needed WHERE order_id=? AND detail=? AND item_id IS ?",
                        (order_id, row["detail"], row["item_id"])).fetchone():
            continue
        orders_db.write(conn, "not_needed", "insert", row)
        changed = True
    return changed


def _jobs(conn, entries: list[dict], items: list[int], left_out: list[str]) -> bool:
    """Record print jobs. A label the item already has changes that row."""
    changed = False
    for entry in entries:
        item_id = _item_id("jobs.item", entry.get("item"), items)
        label = _text("jobs.label", entry.get("label"))
        if label is None:
            raise OrdersError("jobs.label: required")
        if orders_db.strip_contacts(label)[1]:
            raise OrdersError("jobs.label: contact details are not stored")
        have = conn.execute("SELECT * FROM item_job WHERE item_id=? AND job_label=?", (item_id, label)).fetchone()
        row = dict(have) if have else {"role": None, "reason": None, "checked": 0}
        given = {}
        if "role" in entry:
            given["role"] = _text("jobs.role", entry["role"])
        if "reason" in entry:
            cleaned, names = clean_fields("item_job", {"reason": _text("jobs.reason", entry["reason"])})
            given["reason"] = cleaned["reason"]
            left_out += names
        if "checked" in entry:
            given["checked"] = _flag("jobs.checked", entry["checked"]) or 0
        row.update(given)
        if row["role"] not in JOB_ROLES:
            raise OrdersError(f"jobs.role: must be one of {', '.join(JOB_ROLES)}")
        if row["role"] == "reprint" and not row["reason"]:
            raise OrdersError("jobs.reason: required for a reprint")
        if have is None:
            orders_db.write(conn, "item_job", "insert", {
                "item_id": item_id, "job_label": label, **{c: row[c] for c in ("role", "reason", "checked")}})
            changed = True
            continue
        changes = {c: v for c, v in given.items() if v != have[c]}
        if changes:
            orders_db.write(conn, "item_job", "update", changes, have["id"])
            changed = True
    return changed


# ---------------------------------------------------------------- remove

def _targets(conn, order_id: int, entries: list[dict]) -> list[tuple[str, int]]:
    """The (table, id) rows that `remove` names, each checked to be on this order."""
    found = []
    for entry in entries:
        table = entry.get("table")
        if not isinstance(table, str) or table not in REMOVABLE:
            raise OrdersError(f"remove.table: must be one of {', '.join(REMOVABLE)}")
        row_id = entry.get("id")
        if type(row_id) is not int or row_id not in {r[0] for r in conn.execute(REMOVABLE[table], (order_id,))}:
            raise OrdersError("remove.id: no such row on this order")
        found.append((table, row_id))
    return found


def _remove(conn, targets: list[tuple[str, int]]) -> bool:
    """Delete the rows, and everything under a removed item, through `write` so `undo` restores them.

    Photo files stay.
    """
    rows, items = [], []
    for table, row_id in targets:
        if table != "item":
            rows.append((table, row_id))
            continue
        items.append(("item", row_id))
        for child, query in ITEM_ROWS.items():
            rows += [(child, r[0]) for r in conn.execute(query, (row_id,))]
    for table, row_id in dict.fromkeys(rows + items):  # children first, each row once
        orders_db.write(conn, table, "delete", {}, row_id)
    return bool(targets)


# ---------------------------------------------------------------- update

def update(conn, order_id: int, doc: dict, created: list[Path]) -> dict:
    """Change one order. The caller commits.

    Photo files made here are appended to `created`, for the caller to remove if the save fails.
    """
    _known("file", doc, UPDATE_KEYS)
    order = _order(conn, order_id)
    left_out: list[str] = []
    fields = _order_fields(doc, left_out)
    status = _status(doc, order, _status_date(conn, order_id), left_out)
    fields.update(_waiting_on(doc, order["status"], status[0] if status else order["status"]))
    changes = {c: v for c, v in fields.items() if v != order[c]}
    changed = ["person" if c == "display_name" else c for c in changes]
    items = _entries("items", doc.get("items"), ("id", *ITEM_KEYS))
    links = _entries("links", doc.get("links"), ("url", "label", "role", "item"))
    photos = _entries("photos", doc.get("photos"), ("path", "caption", "item"))
    not_needed = _entries("not_needed", doc.get("not_needed"), ("detail", "item"))
    jobs = _entries("jobs", doc.get("jobs"), ("item", "label", "role", "reason", "checked"))
    targets = _targets(conn, order_id, _entries("remove", doc.get("remove"), ("table", "id")))
    removed = {row_id for table, row_id in targets if table == "item"}

    with orders_db.write_group(conn):
        for column, table in CHOICES.items():
            if changes.get(column) is not None:
                orders_db.choice(conn, table, changes[column])
        if changes:
            orders_db.write(conn, "print_order", "update", changes, order_id)
        if status:
            orders_db.set_status(conn, order_id, *status)
            changed.append("status")
        if _items(conn, order_id, items, removed, left_out):
            changed.append("items")
        ids = [i for i in _ids(conn, order_id) if i not in removed]
        if not ids:
            raise OrdersError("remove: an order keeps at least one item")
        # Before the adds, so a request can remove a row and add it again.
        did_remove = _remove(conn, targets)
        for name, did in (("links", _links(conn, order_id, links, ids, left_out)),
                          ("photos", _photos(conn, order_id, photos, ids, left_out, created)),
                          ("not_needed", _not_needed(conn, order_id, not_needed, ids)),
                          ("jobs", _jobs(conn, jobs, ids, left_out))):
            if did:
                changed.append(name)
        if did_remove:
            changed.append("remove")
        if changed:  # a write that changes nothing would take the place of the change `undo` reverts
            orders_db.touch(conn, order_id)
    return {"order": order_id, "changed": changed, "missing": missing_details(conn, order_id),
            "left_out": list(dict.fromkeys(left_out)), "safety": safety_notes(conn, order_id)}


def cmd_update(args) -> dict:
    from orders import take_file  # here, because orders.py imports this module

    doc = take_file(args.file, UPDATE_SCHEMA)
    created: list[Path] = []
    try:
        with contextlib.closing(orders_db.connect()) as conn, conn:  # commits on the way out
            return update(conn, args.order, doc, created)
    except BaseException:
        for file in created:
            file.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- split

def split(conn, order_id: int, chosen: list[int], waiting_on: str | None = None) -> dict:
    """Move some items to a new order that copies this one. The caller commits."""
    order = _order(conn, order_id)
    items = _ids(conn, order_id)
    moving = list(dict.fromkeys(chosen))
    if any(i not in items for i in moving):
        raise OrdersError("--items: no such item on this order")
    if len(moving) == len(items):
        raise OrdersError("--items: an order keeps at least one item")
    status = order["status"]
    since = _status_date(conn, order_id)
    copy = {c: v for c, v in order.items()
            if c not in ("id", "status", "created_at", "updated_at", "last_activity_at")}

    with orders_db.write_group(conn):
        if waiting_on is not None:
            copy["waiting_on"] = orders_db.choice(conn, "waiting_on", waiting_on)
        if status in DONE:
            copy["waiting_on"] = "nobody"
        new_id = orders_db.write(conn, "print_order", "insert", copy)
        # The history keeps the date the status was reached, so a finished order stays finished that day.
        orders_db.set_status(conn, new_id, status, since or date.today().isoformat(),
                             f"moved from order {order_id}")
        for item_id in moving:
            orders_db.write(conn, "item", "update", {"order_id": new_id}, item_id)
            for table in ("link", "photo", "not_needed"):
                for row in conn.execute(ITEM_ROWS[table], (item_id,)).fetchall():
                    orders_db.write(conn, table, "update", {"order_id": new_id}, row[0])
        for row in conn.execute("SELECT detail FROM not_needed WHERE order_id=? AND item_id IS NULL ORDER BY id",
                                (order_id,)).fetchall():
            orders_db.write(conn, "not_needed", "insert", {"order_id": new_id, "item_id": None, "detail": row[0]})
        orders_db.touch(conn, order_id)
    return {"order": order_id, "new_order": new_id}


def cmd_split(args) -> dict:
    with contextlib.closing(orders_db.connect()) as conn, conn:
        return split(conn, args.order, args.items, args.waiting_on)


# ---------------------------------------------------------------- design, close

def _fresh(doc: dict) -> bool:
    """True when the result file was made in the last ten minutes."""
    try:
        age = datetime.now(UTC) - datetime.fromisoformat(doc.get("created_at"))
    except (TypeError, ValueError):  # not a date, or one with no time zone
        return False
    return timedelta(0) <= age <= DESIGNS_AGE


def _design_id(entry) -> str:
    value = _text("designs.design_id", entry.get("design_id"))
    if value is None:
        raise OrdersError("designs.design_id: required")
    return value


def _sell_answer(entry: dict) -> tuple[str, bool]:
    """One entry's answer and `recheck`. Anything unreadable is `unknown`, never a yes."""
    sell = entry.get("sell")
    if isinstance(sell, dict):
        answer, recheck = sell.get("answer"), sell.get("recheck")
        if answer in SELL_ANSWERS and isinstance(recheck, bool):
            return answer, recheck
    return "unknown", False


def _sell(entries: list[dict], titles: dict[str, str]) -> list[dict]:
    """The designs not cleared to sell: every entry for a design must say yes, with no recheck."""
    found = []
    for design_id, title in titles.items():
        answers = [_sell_answer(e) for e in entries if e.get("design_id") == design_id] or [("unknown", False)]
        doubt = next((a for a in answers if a != ("yes", False)), None)
        if doubt:
            found.append({"design_id": design_id, "title": title, "answer": doubt[0], "recheck": doubt[1]})
    return found


def design(conn, order_id: int, item_id: int | None, doc: dict) -> dict:
    """Link every design in the result file to one item. The caller commits."""
    order = _order(conn, order_id)
    if order["status"] == "closed":
        raise OrdersError("order: closed; reopen it first")
    item_id = _item_id("--item", item_id, _ids(conn, order_id))
    if not _fresh(doc):
        raise OrdersError("created_at: the designs file is not from the last 10 minutes")
    entries = doc.get("designs")
    if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
        raise OrdersError("designs: must be a list of at least one design")
    if any(isinstance(e.get("missing"), list) and "design" in e["missing"] for e in entries):
        raise OrdersError("designs.design_id: unknown design")

    linked, retitled, left_out, titles = 0, False, [], {}
    with orders_db.write_group(conn):
        for entry in entries:
            design_id = _design_id(entry)
            row, names = clean_fields("item_design", {"title": _text("designs.title", entry.get("title"))})
            left_out += names
            have = conn.execute("SELECT id, title FROM item_design WHERE item_id=? AND design_id=?",
                                (item_id, design_id)).fetchone()
            titles[design_id] = row.get("title") or (have["title"] if have else None)
            if have is None:
                orders_db.write(conn, "item_design", "insert", {"item_id": item_id, "design_id": design_id, **row})
                linked += 1
            elif row["title"] not in (None, have["title"]):
                orders_db.write(conn, "item_design", "update", row, have["id"])
                retitled = True
        if linked or retitled:
            orders_db.touch(conn, order_id)
    done = {"order": order_id, "item": item_id, "linked": linked, "left_out": list(dict.fromkeys(left_out))}
    if order["type"] == "sale":
        done["sell"] = _sell(entries, titles)
    return done


def _problems(entries: list[dict]) -> list[str]:
    """What keeps one design from being closed, from its entries in the result file."""
    if not entries:
        return [UNCHECKED]
    found = []
    for entry in entries:
        missing = entry.get("missing")
        if not isinstance(missing, list) or any(m not in MISSING for m in missing):
            found.append(UNCHECKED)
        elif missing:
            found += missing
        elif entry.get("ready") is not True:
            found.append(UNCHECKED)
    return list(dict.fromkeys(found))


def close(conn, order_id: int, doc: dict | None, on: str) -> dict:
    """Close an order when every linked design is ready. The caller commits.

    `doc` is the result file, or None when there is none. A closed order is left as it is.
    """
    order = _order(conn, order_id)
    linked = conn.execute(
        "SELECT d.design_id, d.title FROM item_design d JOIN item i ON i.id = d.item_id WHERE i.order_id=?"
        " ORDER BY d.id", (order_id,)).fetchall()
    titles = {row["design_id"]: row["title"] for row in linked}
    done = {"closed": True, "designs": len(titles)}
    if order["status"] == "closed":
        return done

    entries = doc.get("designs") if doc and _fresh(doc) else None
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    missing = []
    for design_id, title in titles.items():
        what = _problems([e for e in entries if e.get("design_id") == design_id])
        if what:
            missing.append({"design_id": design_id, "title": title, "what": what})
    if missing:
        return {"closed": False, "missing": missing}

    with orders_db.write_group(conn):
        orders_db.write(conn, "print_order", "update", {"waiting_on": "nobody"}, order_id)
        orders_db.set_status(conn, order_id, "closed", on)  # also touches the order
    if order["type"] == "sale":
        done["sell"] = _sell(entries, titles)
    return done


def cmd_design(args) -> dict:
    from orders import take_file  # here, because orders.py imports this module

    doc = take_file(args.designs_file, DESIGNS_SCHEMA)
    with contextlib.closing(orders_db.connect()) as conn, conn:
        return design(conn, args.order, args.item, doc)


def cmd_close(args) -> dict:
    from orders import take_file  # here, because orders.py imports this module

    on = date.today().isoformat() if args.on is None else orders_db.iso_date("--on", args.on, future=False)
    path = args.designs_file
    if path is not None and os.path.isabs(path) and not os.path.lexists(path):
        path = None  # a file that was never written is the same as none
    doc = None if path is None else take_file(path, DESIGNS_SCHEMA)
    with contextlib.closing(orders_db.connect()) as conn, conn:
        return close(conn, args.order, doc, on)


# ---------------------------------------------------------------- command line

def _id(value: str) -> int:
    number = int(value)
    if not 0 < number <= MAX_ID:
        raise argparse.ArgumentTypeError("not an id")
    return number


def _ids_list(value: str) -> list[int]:
    return [_id(part) for part in value.split(",")]


def register(sub) -> None:
    parser = sub.add_parser("update", help="change an order")
    parser.add_argument("order", type=_id, metavar="ORDER")
    parser.add_argument("--file", required=True)
    parser.set_defaults(func=cmd_update)

    parser = sub.add_parser("split", help="move some items to a new order")
    parser.add_argument("order", type=_id, metavar="ORDER")
    parser.add_argument("--items", type=_ids_list, required=True, help="item ids, separated by commas")
    parser.add_argument("--waiting-on")
    parser.set_defaults(func=cmd_split)

    parser = sub.add_parser("design", help="link designs to an item")
    parser.add_argument("order", type=_id, metavar="ORDER")
    parser.add_argument("--designs-file", required=True)
    parser.add_argument("--item", type=_id)
    parser.set_defaults(func=cmd_design)

    parser = sub.add_parser("close", help="close a finished order")
    parser.add_argument("order", type=_id, metavar="ORDER")
    parser.add_argument("--designs-file")
    parser.add_argument("--on", help="the finished date, YYYY-MM-DD")
    parser.set_defaults(func=cmd_close)

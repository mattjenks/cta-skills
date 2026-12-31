"""`add`: save an order from one request file, and the rules on duplicates and missing details."""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
import tempfile
import unicodedata
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

import orders_db
from orders_db import OrdersError

SCHEMA = "cta.orders.add"
FILE_KEYS = ("schema", "person", "type", "arrived_by", "passed_on_by", "asked_on", "due_on", "due_estimated",
             "occasion", "notes", "items", "links", "photos", "not_needed")
ITEM_TEXT = ("description", "material", "finish", "intended_use", "special_requirements")
ITEM_SIZES = ("width_mm", "depth_mm", "height_mm")
ITEM_FLAGS = ("size_estimated", "for_child")
ITEM_KEYS = (*ITEM_TEXT, *ITEM_SIZES, *ITEM_FLAGS, "quantity", "colors")
MAX_NUMBER = 1_000_000_000
ITEM_DETAILS = ("quantity", "size", "colors", "material", "finish", "for_child")
DETAILS = ("arrived_by", "passed_on_by", "due_on", "occasion", *ITEM_DETAILS, "intended_use")
CHILD_NOTE = "This is for a child: check small parts, sharp edges and magnets."
SALE_NOTE = "US rules for children's products may apply."


STOP_WORDS = frozenset("a an and for in of please the to want wants with".split())
SAME_SHARE = 0.6
RECENT_DAYS = 30
MAX_URL = 2000
PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".heic", ".webp")
MAX_PHOTO_BYTES = 50 * 1024 * 1024


# ---------------------------------------------------------------- contact details

def clean_fields(table: str, values: dict) -> tuple[dict, list[str]]:
    """A copy of `values` with contact details cut out of free text, and the fields that had any."""
    cleaned, names = dict(values), []
    for column, value in values.items():
        if column in orders_db.FREE_TEXT[table] and isinstance(value, str):
            cleaned[column], hit = orders_db.strip_contacts(value)
            if hit:
                names.append(column)
    return cleaned, names


# ---------------------------------------------------------------- checking the request

def _known(where: str, entry, allowed: tuple[str, ...]) -> dict:
    """`entry` when it is an object with no key outside `allowed`."""
    if not isinstance(entry, dict):
        raise OrdersError(f"{where}: must be an object")
    if set(entry) - set(allowed):
        raise OrdersError(f"{where}: unknown key; allowed: {', '.join(allowed)}")
    return entry


def _entries(where: str, value, allowed: tuple[str, ...]) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise OrdersError(f"{where}: must be a list")
    return [_known(where, entry, allowed) for entry in value]


def _text(field: str, value) -> str | None:
    """Trimmed text, or None when there is none."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise OrdersError(f"{field}: must be text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise OrdersError(f"{field}: must be valid text") from None
    return value.strip() or None


def _flag(field: str, value) -> int | None:
    if value is not None and not isinstance(value, bool):
        raise OrdersError(f"{field}: must be true or false")
    return None if value is None else int(value)


def _number(field: str, value, kinds: tuple[type, ...]):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, kinds) or not 0 < value <= MAX_NUMBER:
        raise OrdersError(f"{field}: must be a number above 0")
    return value


def _item(entry: dict, left_out: list[str]) -> tuple[dict, list[dict]]:
    """The item's columns and its colors. Adds to `left_out` the fields that had contact details."""
    row, names = clean_fields("item", {c: _text(f"items.{c}", entry.get(c)) for c in ITEM_TEXT})
    left_out += names
    if row["description"] is None:
        raise OrdersError("items.description: required")
    row["quantity"] = _number("items.quantity", entry.get("quantity"), (int,))
    row.update({c: _number(f"items.{c}", entry.get(c), (int, float)) for c in ITEM_SIZES})
    row.update({c: _flag(f"items.{c}", entry.get(c)) for c in ITEM_FLAGS})
    colors = []
    for given in _entries("items.colors", entry.get("colors"), ("part", "color")):
        color = {c: _text(f"items.colors.{c}", given.get(c)) for c in ("part", "color")}
        if color["color"] is None:
            raise OrdersError("items.colors.color: required")
        color, names = clean_fields("item_color", color)
        left_out += names
        colors.append(color)
    return row, colors


def _position(field: str, value, count: int) -> int | None:
    """The index in `items` that a 1-based position names, or None for the whole order."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= count:
        raise OrdersError(f"{field}: no such item")
    return value - 1


def _not_needed(doc: dict, count: int) -> list[tuple[str, int | None]]:
    found = []
    for entry in _entries("not_needed", doc.get("not_needed"), ("detail", "item")):
        if entry.get("detail") not in DETAILS:
            raise OrdersError(f"not_needed.detail: must be one of {', '.join(DETAILS)}")
        found.append((entry["detail"], _position("not_needed.item", entry.get("item"), count)))
    return found


# ---------------------------------------------------------------- missing details, safety

def missing_details(conn, order_id: int) -> list[dict]:
    """The expected details the order lacks: the order's own first (`item` None), then each item's."""
    order = conn.execute("SELECT * FROM print_order WHERE id=?", (order_id,)).fetchone()
    items = conn.execute("SELECT * FROM item WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
    colored = {r[0] for r in conn.execute(
        "SELECT c.item_id FROM item_color c JOIN item i ON i.id = c.item_id WHERE i.order_id=?", (order_id,))}
    dropped = {(r["detail"], r["item_id"]) for r in conn.execute(
        "SELECT detail, item_id FROM not_needed WHERE order_id=?", (order_id,))}
    return missing_from_rows(order, items, colored, dropped)


def missing_from_rows(order, items, colored, dropped) -> list[dict]:
    """`missing_details` on rows already read: the order's row, its item rows in order, the ids of items
    with a color, and its `not_needed` (detail, item id) pairs."""
    dropped_anywhere = {detail for detail, _ in dropped}

    rnd = order["type"] == "rnd"
    expected = [] if rnd else ["arrived_by"]
    if order["arrived_by"] == "passed_on":
        expected.append("passed_on_by")
    if not rnd:
        expected.append("due_on")
    if order["type"] == "gift":
        expected.append("occasion")
    missing = [{"detail": d, "item": None} for d in expected if order[d] is None and d not in dropped_anywhere]

    for item in items:
        for detail in ("intended_use",) if rnd else ITEM_DETAILS:
            if detail == "size":
                known = any(item[c] is not None for c in ITEM_SIZES)
            elif detail == "colors":
                known = item["id"] in colored
            else:
                known = item[detail] is not None
            if not known and (detail, None) not in dropped and (detail, item["id"]) not in dropped:
                missing.append({"detail": detail, "item": item["id"]})
    return missing


def safety_notes(conn, order_id: int) -> list[str]:
    found = conn.execute(
        "SELECT o.type FROM print_order o JOIN item i ON i.order_id = o.id WHERE o.id=? AND i.for_child = 1",
        (order_id,)).fetchone()
    if not found:
        return []
    return [CHILD_NOTE, SALE_NOTE] if found["type"] == "sale" else [CHILD_NOTE]


# ---------------------------------------------------------------- duplicates

def _words(text: str) -> set[str]:
    """The words of `text` in one letter case, without the marks left where contact details were."""
    return set(re.findall(r"\w+", text.replace(orders_db.LEFT_OUT, " ").casefold()))


def same_person(a: str, b: str) -> bool:
    """Every word of the shorter name is in the longer, in any letter case."""
    shorter, longer = sorted((_words(a), _words(b)), key=len)
    return bool(shorter) and shorter <= longer


def _same_item(a: str, b: str) -> bool:
    first, second = (_words(text) - STOP_WORDS for text in (a, b))
    smaller = min(len(first), len(second))
    return smaller > 0 and len(first & second) / smaller >= SAME_SHARE


def _duplicates(conn, person: str, descriptions: list[str]) -> list[dict]:
    """Earlier orders for this person, open or recent, with an item that matches one of `descriptions`."""
    since = (date.today() - timedelta(days=RECENT_DAYS)).isoformat()
    earlier = conn.execute(
        "SELECT id, display_name, status, asked_on FROM print_order"
        " WHERE status IS NULL OR status NOT IN ('closed', 'cancelled') OR asked_on >= ? ORDER BY id",
        (since,)).fetchall()
    found = []
    for order in earlier:
        if not same_person(person, order["display_name"]):
            continue
        items = [r["description"] for r in conn.execute(
            "SELECT description FROM item WHERE order_id=? ORDER BY id", (order["id"],))]
        if any(_same_item(new, old) for new in descriptions for old in items):
            found.append({"order": order["id"], "person": order["display_name"], "items": items,
                          "status": order["status"], "asked_on": order["asked_on"]})
    return found


# ---------------------------------------------------------------- links

def _url(value) -> str:
    """`value` when it is a plain web address."""
    refused = OrdersError("links.url: must be an http or https address with a host and no user name,"
                          f" at most {MAX_URL} characters")
    if (not isinstance(value, str) or len(value) > MAX_URL
            or not value.lower().startswith(("http://", "https://"))
            or any(unicodedata.category(c) in ("Cc", "Cs") for c in value)):
        raise refused
    try:
        parts = urllib.parse.urlsplit(value)
        host = parts.hostname
    except ValueError:
        raise refused from None
    if not host or "@" in parts.netloc:
        raise refused
    return value


def add_link(conn, order_id: int, item_id: int | None, entry: dict) -> int:
    """Check and save one `{"url", "label", "role"}` entry. Returns the link's id."""
    _known("links", entry, ("url", "label", "role", "item"))
    row, _ = clean_fields("link", {"label": _text("links.label", entry.get("label"))})
    role = _text("links.role", entry.get("role"))
    if role is not None:
        orders_db.choice(conn, "link_role", role)
    return orders_db.write(conn, "link", "insert", {
        "order_id": order_id, "item_id": item_id, "url": _url(entry.get("url")), "role": role, **row})


# ---------------------------------------------------------------- photos

def _read_photo(path) -> tuple[bytes, str]:
    """The bytes and extension of a picture. Links are resolved first, then the file is checked."""
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise OrdersError("photos.path: must be an absolute path")
    try:
        real = Path(path).resolve(strict=True)
        suffix = real.suffix.lower()
        if suffix not in PHOTO_TYPES:
            raise OrdersError(f"photos.path: must be a {' '.join(PHOTO_TYPES)} file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(real, flags), "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise OrdersError("photos.path: not a regular file")
            data = fh.read(MAX_PHOTO_BYTES + 1)
    except (OSError, ValueError, RuntimeError):
        raise OrdersError("photos.path: cannot be read") from None
    if len(data) > MAX_PHOTO_BYTES:
        raise OrdersError("photos.path: larger than 50 MB")
    return data, suffix


def _write_private(target: Path, data: bytes) -> None:
    """Put `data` at `target` in one step, mode 600, in folders of mode 700."""
    for folder in (target.parent.parent, target.parent):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(data)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def add_photo(conn, order_id: int, item_id: int | None, path: str, caption: str | None) -> tuple[int, Path | None]:
    """Copy a picture into the order's folder and record it.

    Returns the photo's id, and the file this call created or None. A picture the order already has
    keeps its row and file. The caller removes the created file if its save fails later.
    """
    row, _ = clean_fields("photo", {"caption": _text("photos.caption", caption)})
    data, suffix = _read_photo(path)
    digest = hashlib.sha256(data).hexdigest()
    have = conn.execute("SELECT id, path FROM photo WHERE order_id=? AND sha256=?", (order_id, digest)).fetchone()
    relative = have["path"] if have else f"photos/{int(order_id)}/{digest[:16]}{suffix}"
    target = orders_db.orders_dir() / relative
    created = None
    if not target.is_file():
        _write_private(target, data)
        created = target
    if have:
        return have["id"], created
    try:
        photo_id = orders_db.write(conn, "photo", "insert", {
            "order_id": order_id, "item_id": item_id, "path": relative, "sha256": digest, **row})
    except BaseException:
        if created:
            created.unlink(missing_ok=True)
        raise
    return photo_id, created


# ---------------------------------------------------------------- add

def _order(doc: dict) -> tuple[dict, list[str], list[str]]:
    """The order's columns, the fields that had contact details, and the fields that were assumed."""
    given = {c: _text(c, doc.get(c)) for c in ("type", "arrived_by", "passed_on_by", "occasion", "notes")}
    order, left_out = clean_fields("print_order", {"display_name": _text("person", doc.get("person")), **given})
    left_out = ["person" if name == "display_name" else name for name in left_out]
    assumed = []
    if order["type"] is None:
        order["type"] = "rnd"
        assumed.append("type")
    if not _words(order["display_name"] or ""):
        order["display_name"] = orders_db.me() if order["type"] == "rnd" else None
    if order["display_name"] is None:
        raise OrdersError("person: required")
    order["asked_on"] = (date.today().isoformat() if doc.get("asked_on") is None
                         else orders_db.iso_date("asked_on", doc["asked_on"], future=False))
    order["due_on"] = None if doc.get("due_on") is None else orders_db.iso_date("due_on", doc["due_on"])
    order["due_estimated"] = _flag("due_estimated", doc.get("due_estimated"))
    return order, left_out, assumed


def add(conn, doc: dict, created: list[Path], *, new: bool = False) -> dict:
    """Save one order, unless an earlier one looks the same and `new` is False. The caller commits.

    Photo files made here are appended to `created`, for the caller to remove if the save fails.
    """
    _known("file", doc, FILE_KEYS)
    order, left_out, assumed = _order(doc)
    items = [_item(entry, left_out) for entry in _entries("items", doc.get("items"), ITEM_KEYS)]
    if not items:
        raise OrdersError("items: at least one is required")
    not_needed = _not_needed(doc, len(items))
    links = []
    for entry in _entries("links", doc.get("links"), ("url", "label", "role", "item")):
        cleaned, names = clean_fields("link", entry)
        left_out += names
        links.append((cleaned, _position("links.item", entry.get("item"), len(items))))

    photos = []
    for entry in _entries("photos", doc.get("photos"), ("path", "caption", "item")):
        cleaned, names = clean_fields("photo", entry)
        left_out += names
        photos.append((cleaned, _position("photos.item", entry.get("item"), len(items))))

    with orders_db.write_group(conn):
        orders_db.choice(conn, "order_type", order["type"])
        if order["arrived_by"] is not None:
            orders_db.choice(conn, "arrival", order["arrived_by"])
        if not new:
            duplicates = _duplicates(conn, order["display_name"], [row["description"] for row, _ in items])
            if duplicates:
                return {"saved": False, "possible_duplicates": duplicates}
        order_id = orders_db.write(conn, "print_order", "insert", {**order, "waiting_on": "me"})
        orders_db.set_status(conn, order_id, "requested", order["asked_on"])
        item_ids = []
        for row, colors in items:
            item_id = orders_db.write(conn, "item", "insert", {"order_id": order_id, **row})
            item_ids.append(item_id)
            for color in colors:
                orders_db.write(conn, "item_color", "insert", {"item_id": item_id, **color})

        def item_at(position):
            return None if position is None else item_ids[position]

        for entry, position in links:
            add_link(conn, order_id, item_at(position), entry)
        for entry, position in photos:
            _, file = add_photo(conn, order_id, item_at(position), entry.get("path"), entry.get("caption"))
            if file:
                created.append(file)
        for detail, position in not_needed:
            orders_db.write(conn, "not_needed", "insert",
                            {"order_id": order_id, "item_id": item_at(position), "detail": detail})
    return {"saved": True, "order": order_id, "missing": missing_details(conn, order_id),
            "left_out": list(dict.fromkeys(left_out)), "assumed": assumed, "safety": safety_notes(conn, order_id)}


def cmd_add(args) -> dict:
    from orders import take_file  # here, because orders.py imports this module

    doc = take_file(args.file, SCHEMA)
    created: list[Path] = []
    try:
        with contextlib.closing(orders_db.connect()) as conn, conn:  # commits on the way out
            return add(conn, doc, created, new=args.new)
    except BaseException:
        for file in created:
            file.unlink(missing_ok=True)
        raise


def register(sub) -> None:
    parser = sub.add_parser("add", help="save an order")
    parser.add_argument("--file", required=True)
    parser.add_argument("--new", action="store_true", help="save even when an earlier order looks the same")
    parser.set_defaults(func=cmd_add)

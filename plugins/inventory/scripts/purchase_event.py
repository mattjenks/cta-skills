"""The purchase event schema `cta.purchase.event` (version 1) and its validator.

Stdlib only. Readers write event JSON files; scripts take file paths and call `load_event`. Error
messages carry a fixed code and a schema field path, never a value taken from the input.
This file is kept byte-identical in the logistics and inventory plugins.
"""
import json
import os
import re
import tomllib
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = "cta.purchase.event"
VERSION = 1
KINDS = ("order", "status", "receipt", "confirm", "report")
CHANNELS = ("email", "chat", "photo")
LIFECYCLE = ("ORDERED", "PROCESSING", "SHIPPED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "RECEIVED",
             "DELAYED", "ON_HOLD", "DELIVERY_ATTEMPTED", "AVAILABLE_FOR_PICKUP", "LOST", "DAMAGED",
             "RETURNING", "RETURNED", "CANCELLED")
EXCEPTIONS = ("delayed", "on_hold", "attempted", "pickup", "lost", "damaged")

MAX_BYTES = 256 * 1024
FUTURE_LIMIT = timedelta(days=1)
TEXT_CAP = 200
DETAIL_CAP = 500
QTY_MAX = 999

TOP_KEYS = ("schema", "version", "id", "channel", "source_ref", "mailbox", "at", "kind", "store",
            "order_number", "ordered_on", "in_store", "status", "exception", "lines", "totals", "shipment",
            "units", "detail", "tags")
LINE_KEYS = ("name", "qty", "unit_price", "sku", "tags")
TOTALS_KEYS = ("subtotal", "tax", "shipping", "discount", "total")
SHIPMENT_KEYS = ("carrier", "tracking_number", "package_index", "package_count", "eta", "items")
ITEM_KEYS = ("name", "qty")
REQUIRED = ("schema", "version", "id", "channel", "at", "kind")

ID = re.compile(r"[a-z]+:[A-Za-z0-9._-]{1,64}:[A-Za-z0-9._-]{1,128}")
ORDER_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._#-]{0,63}")
MONEY = re.compile(r"(~?)\$(\d{1,9})(?:\.(\d{2}))?")  # same rule as logi.py and inv_db.parse_money
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
TAGS_MAX = 8
TAG_LIST_MAX = 16
DEFAULT_TAGS = ("personal", "business", "3d-printing", "household")
IMAGE_NAME = re.compile(r"[\w.-]+\.(jpe?g|png|hei[cf]|gif|webp|tiff?)\b", re.I)
PHOTO_KINDS = ("confirm", "receipt")
UNIT_REF = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._#-]{0,63}:\d{1,4}(?::\d{1,4})?|[0-9a-f]{32})")


class EventError(ValueError):
    """A bad event. The message is a fixed code and a field path, never an input value."""


def _fail(code: str, path: str):
    raise EventError(f"{code}: {path}")


def _config_path() -> Path:
    env = os.environ.get("CTA_CONFIG")
    return Path(env) if env else Path.home() / ".config/cta/config.toml"


def _configured_dir(section: str, env_name: str, default: Path) -> Path:
    env = os.environ.get(env_name)
    if env:
        return Path(env)
    try:
        data = tomllib.loads(_config_path().read_text())
        raw = data.get(section, {}).get("dir")
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return default
    if not isinstance(raw, str) or not raw:
        return default
    path = Path(raw).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        return default
    return path


def events_dir() -> Path:
    return _configured_dir("purchases", "CTA_PURCHASES_DIR",
                           Path.home() / ".local/share/cta/purchases/events")


def configured_tags() -> tuple[list[str], list[str]]:
    """The `[purchases] tags` list from the config as (tags, warnings). Warnings are fixed text, never a value."""
    defaults = list(DEFAULT_TAGS)
    try:
        raw = tomllib.loads(_config_path().read_text()).get("purchases", {}).get("tags")
    except (OSError, tomllib.TOMLDecodeError, AttributeError, UnicodeDecodeError):
        return defaults, []
    if raw is None:
        return defaults, []
    if not isinstance(raw, list):
        return defaults, ["purchases.tags: invalid, using defaults"]
    good = []
    for entry in raw:
        if isinstance(entry, str) and TAG.fullmatch(entry) and entry not in good:
            good.append(entry)
    dropped = len(raw) - len(good)
    if not good:
        return defaults, ["purchases.tags: invalid, using defaults"]
    warnings = [f"purchases.tags: {dropped} entries dropped"] if dropped else []
    return good[:TAG_LIST_MAX], warnings


def photos_dir() -> Path:
    """The folder next to the events folder where photos may be kept by the owner; never written by scripts."""
    return (events_dir() / ".." / "photos").resolve()


def normalize_name(text: str) -> str:
    text = re.sub("[™®©]", "", text)  # before NFKC, which would turn the trademark sign into "TM"
    text = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _text(value, path: str, cap: int = TEXT_CAP) -> str:
    if not isinstance(value, str):
        _fail("bad_value", path)
    clean = "".join(ch for ch in value if unicodedata.category(ch) != "Cc").strip()
    if "://" in clean or "www." in clean.lower():
        _fail("url_not_allowed", path)
    return clean[:cap]


def _opt_text(value, path: str, cap: int = TEXT_CAP):
    return None if value is None else _text(value, path, cap)


def _money(value, path: str):
    if value is None:
        return None
    if not isinstance(value, str) or MONEY.fullmatch(value.strip()) is None:
        _fail("bad_value", path)
    return value.strip()


def _qty(value, path: str):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= QTY_MAX:
        _fail("bad_value", path)
    return value


def _when(value, path: str, *, date_only: bool = False, future_ok: bool = False):
    """ISO date or local time text; unless `future_ok` (an ETA), more than a day ahead is refused."""
    if value is None:
        return None
    if not isinstance(value, str):
        _fail("bad_value", path)
    raw = value.strip()
    try:
        if len(raw) == 10:
            stamp = datetime.combine(date.fromisoformat(raw), datetime.min.time())
            out = raw
        elif date_only:
            raise ValueError
        else:
            stamp = datetime.fromisoformat(raw)
            if stamp.tzinfo is not None:
                stamp = stamp.astimezone().replace(tzinfo=None)
            out = stamp.isoformat()
    except ValueError:
        _fail("bad_value", path)
    if not future_ok and stamp > datetime.now() + FUTURE_LIMIT:
        _fail("future", path)
    return out


def _keys(obj, allowed: tuple, path: str) -> dict:
    if not isinstance(obj, dict):
        _fail("bad_value", path)
    if any(k not in allowed for k in obj):
        _fail("unknown_key", path)
    return obj


def _tags(value, path: str):
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > TAGS_MAX:
        _fail("bad_value", path)
    out = []
    for tag in value:
        if not isinstance(tag, str) or TAG.fullmatch(tag) is None:
            _fail("bad_value", path)
        if tag not in out:
            out.append(tag)
    return out


def _lines(value, path: str):
    if value is None:
        return None
    if not isinstance(value, list):
        _fail("bad_value", path)
    out = []
    for i, raw in enumerate(value):
        p = f"{path}[{i}]"
        line = _keys(raw, LINE_KEYS, p)
        name = _text(line.get("name"), f"{p}.name")
        if not name:
            _fail("bad_value", f"{p}.name")
        item = {"name": name, "qty": _qty(line.get("qty", 1), f"{p}.qty"),
                "unit_price": _money(line.get("unit_price"), f"{p}.unit_price"),
                "sku": _opt_text(line.get("sku"), f"{p}.sku")}
        tags = _tags(line.get("tags"), f"{p}.tags")
        if tags is not None:
            item["tags"] = tags
        out.append(item)
    return out


def _totals(value, path: str):
    if value is None:
        return None
    totals = _keys(value, TOTALS_KEYS, path)
    return {k: _money(totals.get(k), f"{path}.{k}") for k in TOTALS_KEYS}


def _index(value, path: str):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= QTY_MAX:
        _fail("bad_value", path)
    return value


def _shipment(value, path: str):
    if value is None:
        return None
    ship = _keys(value, SHIPMENT_KEYS, path)
    items = ship.get("items")
    if items is not None:
        if not isinstance(items, list):
            _fail("bad_value", f"{path}.items")
        checked = []
        for i, raw in enumerate(items):
            p = f"{path}.items[{i}]"
            item = _keys(raw, ITEM_KEYS, p)
            name = _text(item.get("name"), f"{p}.name")
            if not name:
                _fail("bad_value", f"{p}.name")
            qty = item.get("qty")  # null means all remaining
            checked.append({"name": name, "qty": None if qty is None else _qty(qty, f"{p}.qty")})
        items = checked
    return {"carrier": _opt_text(ship.get("carrier"), f"{path}.carrier"),
            "tracking_number": _opt_text(ship.get("tracking_number"), f"{path}.tracking_number"),
            "package_index": _index(ship.get("package_index"), f"{path}.package_index"),
            "package_count": _index(ship.get("package_count"), f"{path}.package_count"),
            "eta": _when(ship.get("eta"), f"{path}.eta", future_ok=True),
            "items": items}


def _units(value, path: str):
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        _fail("bad_value", path)
    out = []
    for i, ref in enumerate(value):
        if not isinstance(ref, str) or UNIT_REF.fullmatch(ref) is None:
            _fail("bad_value", f"{path}[{i}]")
        out.append(ref)
    return out


def _no_image_names(out: dict):
    """A photo event keeps a short description only; an image file name in any text field is refused."""
    fields = [(k, out[k]) for k in ("source_ref", "mailbox", "store", "detail")]
    for i, line in enumerate(out["lines"] or []):
        fields += [(f"lines[{i}].name", line["name"]), (f"lines[{i}].sku", line["sku"])]
    for path, text in fields:
        if text and IMAGE_NAME.search(text):
            _fail("image_ref_not_allowed", path)


def validate(doc: dict) -> dict:
    """Check one event and return the normalized dict (every top-level key present)."""
    doc = _keys(doc, TOP_KEYS, "event")
    for key in REQUIRED:
        if doc.get(key) is None:
            _fail("missing", key)
    if doc["schema"] != SCHEMA:
        _fail("bad_value", "schema")
    if isinstance(doc["version"], bool) or doc["version"] != VERSION:
        _fail("bad_value", "version")
    channel, kind = doc["channel"], doc["kind"]
    if channel not in CHANNELS:
        _fail("bad_value", "channel")
    if kind not in KINDS:
        _fail("bad_value", "kind")
    event_id = doc["id"]
    if not isinstance(event_id, str) or ID.fullmatch(event_id) is None or not event_id.startswith(channel + ":"):
        _fail("bad_value", "id")

    out = {"schema": SCHEMA, "version": VERSION, "id": event_id, "channel": channel, "kind": kind,
           "source_ref": _opt_text(doc.get("source_ref"), "source_ref"),
           "mailbox": _opt_text(doc.get("mailbox"), "mailbox"),
           "at": _when(doc["at"], "at"),
           "store": _opt_text(doc.get("store"), "store")}
    number = doc.get("order_number")
    if number is not None and (not isinstance(number, str) or ORDER_NUMBER.fullmatch(number) is None):
        _fail("bad_value", "order_number")
    out["order_number"] = number
    out["ordered_on"] = _when(doc.get("ordered_on"), "ordered_on", date_only=True)
    in_store = doc.get("in_store")
    if in_store is not None and not isinstance(in_store, bool):
        _fail("bad_value", "in_store")
    out["in_store"] = in_store
    if channel == "photo" and (kind not in PHOTO_KINDS or (kind == "receipt" and in_store is not True)):
        _fail("not_allowed", "channel")
    status, exception = doc.get("status"), doc.get("exception")
    if status is not None and status not in LIFECYCLE:
        _fail("bad_value", "status")
    if exception is not None and exception not in EXCEPTIONS:
        _fail("bad_value", "exception")
    out["status"], out["exception"] = status, exception
    out["lines"] = _lines(doc.get("lines"), "lines")
    out["totals"] = _totals(doc.get("totals"), "totals")
    out["shipment"] = _shipment(doc.get("shipment"), "shipment")
    out["units"] = _units(doc.get("units"), "units")
    out["detail"] = _opt_text(doc.get("detail"), "detail", DETAIL_CAP)
    out["tags"] = _tags(doc.get("tags"), "tags")
    if channel == "photo":
        _no_image_names(out)

    if out["units"] is not None and kind not in ("confirm", "report"):
        _fail("not_allowed", "units")
    if kind in ("order", "receipt", "status"):
        if not out["store"] or not normalize_name(out["store"]):
            _fail("missing", "store")
        if not number:
            _fail("missing", "order_number")
    if kind == "confirm":
        if not out["units"]:
            _fail("missing", "units")
        out["status"] = "RECEIVED"
    if kind == "receipt" and out["in_store"] is True and not out["lines"]:
        _fail("missing", "lines")
    return out


def load_event(path: str | Path) -> dict:
    """Read at most 256 KiB of JSON from `path`, validate it and return the normalized event."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
    except OSError:
        _fail("unreadable", "file")
    if len(raw) > MAX_BYTES:
        _fail("too_large", "file")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (RecursionError, UnicodeDecodeError, ValueError):
        _fail("bad_json", "file")
    return validate(doc)

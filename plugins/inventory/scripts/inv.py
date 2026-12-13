#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Inventory CLI: catalog, spools, stock, orders, jobs, usage, maintenance, links, edit, delete, undo, reports, query, import, export. Standard library only.

Usage: inv.py <command> ... (see --help). Every command prints one JSON document on stdout.

A record is named `<type>:<label>` (`spool:24`, `product:<name>`, `org:<name>`, `order:P`, `job:<slug>`,
`printer:P2S`) or by its 32-hex uid. A printer is also found by its name, in any case (`printer:Forge`). A spool argument is a label (`24`) or a ref, never a row id.

Exit 0 done; 1 database or tool failure; 2 bad input. An error is `{"error": "<message>"}` on stderr.
Each command runs in one transaction: it all happens or none of it does.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inv_db  # noqa: E402
import inv_intake  # noqa: E402
import inv_lifecycle  # noqa: E402
import inv_tags  # noqa: E402
from purchase_event import normalize_name  # noqa: E402
from inv_db import InvDbError, InvError  # noqa: E402

SOURCES = ("hand", "rfid", "slicer", "printer_screen", "import")
SPOOL_COLUMNS = ("location", "tare_g", "received_on", "opened_on", "emptied_on", "rfid_uid", "notes")
FILAMENT_FIELDS = {  # CLI option -> filament column
    "material": "material", "line": "line", "color_name": "color_name", "color_code": "color_code",
    "color_hex": "color_hex", "diameter_mm": "diameter_mm", "net_weight_g": "net_weight_g",
    "form": "form", "abrasive": "abrasive", "has_rfid": "has_rfid", "printer_note": "printer_note",
    "slug": "slug", "shore_hardness": "shore_hardness",
}
SHORE_PATTERN = re.compile(r"\d{1,3}[AD]")
SLUG_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # bad input is exit 2 with a JSON error, not usage text
        raise InvError(message)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


DATE_COLUMNS = frozenset({"at", "started_at", "finished_at", "ordered_on", "received_on", "opened_on",
                          "emptied_on", "return_by", "expected_on"})


def _when(text, what: str = "time"):
    """ISO 8601 text -> stored form: a date alone stays YYYY-MM-DD, a time gets a T separator."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise InvError(f"{what} must be an ISO 8601 date or time: {text!r}")
    raw = text.strip()
    try:
        if len(raw) == 10:
            return date.fromisoformat(raw).isoformat()
        return datetime.fromisoformat(raw).isoformat()
    except ValueError:
        raise InvError(f"{what} must be an ISO 8601 date or time (2026-11-29 or 2026-11-29T14:00): "
                       f"{text!r}") from None


def _row(conn, table: str, row_id: int) -> dict:
    return inv_db._row(conn, table, row_id)


def _ref(conn, kind: str, arg: str) -> tuple[int, str]:
    """A label or a ref of the given type -> (id, uid)."""
    if inv_db.UID_PATTERN.fullmatch(arg) or arg.partition(":")[0] in inv_db.TYPED_REFS:
        table, row_id, uid = inv_db.resolve(conn, arg)
    else:
        table, row_id, uid = inv_db.resolve(conn, f"{kind}:{arg}")
    expected = inv_db.TYPED_REFS[kind][0]
    if table != expected:
        raise InvError(f"{arg!r} is a {table}, not a {expected}")
    return row_id, uid


def _non_negative(text: str, what: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise InvError(f"{what} must be a number: {text!r}") from None
    if not value >= 0 or value == float("inf"):
        raise InvError(f"{what} must be zero or more: {text!r}")
    return value


def _tidy(value: float) -> float | int:
    return int(value) if float(value).is_integer() else value


# ------------------------------------------------------------------ init, org, product

def cmd_init(conn, a) -> dict:
    return {"db": str(inv_db.db_path()),
            "user_version": conn.execute("PRAGMA user_version").fetchone()[0]}


def cmd_org_add(conn, a) -> dict:
    values = {"name": a.name, "kind": a.kind, "url": a.url, "notes": a.notes}
    return _row(conn, "org", inv_db.write(conn, "org", "insert", values))


def cmd_org_list(conn, a) -> dict:
    return {"orgs": [dict(r) for r in conn.execute("SELECT * FROM org ORDER BY name")]}


def _slugify(*parts) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", " ".join(p for p in parts if p).lower()).strip("-")
    return words


def _check_slug(slug: str, proposal: str = "") -> str:
    if not isinstance(slug, str) or not SLUG_PATTERN.fullmatch(slug):
        hint = f"; try --slug {proposal}" if proposal else ""
        raise InvError(f"slug must be lowercase words joined by hyphens (sunlu-pla-black): {slug!r}{hint}")
    return slug


def _check_shore(value):
    """Uppercase and validate a Shore hardness (75A, 68D); blank is None."""
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if not SHORE_PATTERN.fullmatch(text) or int(text[:-1]) > 100:
        raise InvError(f"shore hardness is a number from 0 to 100 then A or D (75A, 68D): {value!r}")
    return f"{int(text[:-1])}{text[-1]}"


def cmd_product_add(conn, a) -> dict:
    manufacturer = _ref(conn, "org", a.manufacturer)[0] if a.manufacturer else None
    if a.kind == "filament":
        if a.material is None:
            raise InvError("a filament product needs --material")
        maker = conn.execute("SELECT name FROM org WHERE id=?", (manufacturer,)).fetchone() if manufacturer else None
        shore = _check_shore(a.shore_hardness)
        a.shore_hardness = shore
        proposal = _slugify(maker[0] if maker else None, a.material, shore, a.line, a.color_name)
        if a.slug is None:
            raise InvError(f"a filament needs --slug (lowercase words joined by hyphens); proposed: {proposal}")
        _check_slug(a.slug, proposal)
    values = {"kind": a.kind, "name": a.name, "manufacturer_id": manufacturer, "sku": a.sku,
              "product_url": a.url, "unit": a.unit, "notes": a.notes}
    product_id = inv_db.write(conn, "product", "insert", values)
    out = _row(conn, "product", product_id)
    fields = {col: getattr(a, opt) for opt, col in FILAMENT_FIELDS.items() if getattr(a, opt) is not None}
    if a.kind == "filament":
        fields["product_id"] = product_id
        out["filament"] = _row(conn, "filament", inv_db.write(conn, "filament", "insert", fields))
    elif fields:
        raise InvError("filament options need --kind filament")
    return out


def cmd_product_list(conn, a) -> dict:
    sql = ("SELECT p.*, f.material, f.line, f.color_name, f.diameter_mm, f.shore_hardness FROM product p "
           "LEFT JOIN filament f ON f.product_id = p.id WHERE (? IS NULL OR p.kind = ?) ORDER BY p.name")
    return {"products": [dict(r) for r in conn.execute(sql, (a.kind, a.kind))]}


# ------------------------------------------------------------------ spools

def cmd_spool_add(conn, a) -> dict:
    values: dict[str, Any] = {"label": a.label, "status": a.status, "source": a.source}
    if a.product:
        values["product_id"] = _ref(conn, "product", a.product)[0]
    for col in SPOOL_COLUMNS:
        value = getattr(a, col)
        if value is not None:
            values[col] = _when(value, "--" + col.replace("_", "-")) if col in DATE_COLUMNS else value
    return _row(conn, "spool", inv_db.write(conn, "spool", "insert", values))


def cmd_spool_list(conn, a) -> dict:
    sql = ("SELECT s.*, p.name AS product, f.material, f.diameter_mm, f.shore_hardness FROM spool s "
           "LEFT JOIN product p ON p.id = s.product_id LEFT JOIN filament f ON f.product_id = s.product_id "
           "WHERE (? IS NULL OR s.status = ?) ORDER BY s.id")
    return {"spools": [dict(r) for r in conn.execute(sql, (a.status, a.status))]}


def _links(conn, uid: str) -> list[dict]:
    out = []
    for lk in inv_db._links_of(conn, uid):
        outgoing = lk["from_uid"] == uid
        other = lk["to_uid"] if outgoing else lk["from_uid"]
        rec = conn.execute("SELECT table_name FROM record WHERE uid=?", (other,)).fetchone()
        out.append({"id": lk["id"], "kind": lk["kind"], "direction": "out" if outgoing else "in",
                    "other_uid": other, "other_table": rec[0] if rec else None, "notes": lk["notes"]})
    return out


def cmd_spool_show(conn, a) -> dict:
    spool_id, uid = _ref(conn, "spool", a.spool)
    row = _row(conn, "spool", spool_id)
    row.update(dict(conn.execute("SELECT f.material, f.diameter_mm, f.shore_hardness FROM (SELECT ? AS pid) x "
                                 "LEFT JOIN filament f ON f.product_id = x.pid", (row["product_id"],)).fetchone()))
    weighings = conn.execute("SELECT * FROM weighing WHERE spool_id=? ORDER BY at DESC, id DESC LIMIT 5",
                             (spool_id,))
    product = conn.execute("SELECT name FROM product WHERE id=?", (row["product_id"],)).fetchone()
    return {"spool": row, "product": product[0] if product else None,
            "weighings": [dict(w) for w in weighings], "links": _links(conn, uid)}


def cmd_spool_move(conn, a) -> dict:
    spool_id, _ = _ref(conn, "spool", a.spool)
    inv_db.write(conn, "spool", "update", {"location": a.location}, spool_id)
    return _row(conn, "spool", spool_id)


def cmd_spool_status(conn, a) -> dict:
    spool_id, _ = _ref(conn, "spool", a.spool)
    inv_db.write(conn, "spool", "update", {"status": a.status}, spool_id)
    return _row(conn, "spool", spool_id)


def cmd_spool_weigh(conn, a) -> dict:
    spool_id, _ = _ref(conn, "spool", a.spool)
    grams = _non_negative(a.grams, "weight")
    values = {"spool_id": spool_id, "at": _when(a.at, "--at") or _now(), "remaining_g": grams, "method": a.method,
              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
    return _row(conn, "weighing", inv_db.write(conn, "weighing", "insert", values))


# ------------------------------------------------------------------ stock

def _maintenance(conn, arg: str) -> int:
    """A maintenance event has no label: it is named by its row id or its uid."""
    if arg.isdigit():
        row = conn.execute("SELECT id FROM maintenance WHERE id=?", (int(arg),)).fetchone()
        if row is None:
            raise InvError(f"no maintenance with id {arg}")
        return row[0]
    table, row_id, _ = inv_db.resolve(conn, arg)
    if table != "maintenance":
        raise InvError(f"{arg!r} is a {table}, not a maintenance event")
    return row_id


def _stock_move(conn, a, reason: str, sign: int) -> dict:
    product_id, _ = _ref(conn, "product", a.product)
    qty = _non_negative(a.qty, "quantity")
    if qty == 0 and reason != "count":
        raise InvError("quantity must be more than zero")
    values = {"product_id": product_id, "at": _when(a.at, "--at") or _now(), "qty": sign * qty, "reason": reason,
              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
    if getattr(a, "maintenance", None) is not None:
        values["maintenance_id"] = _maintenance(conn, a.maintenance)
    return _row(conn, "stock_move", inv_db.write(conn, "stock_move", "insert", values))


def cmd_stock_receive(conn, a) -> dict:
    return _stock_move(conn, a, "received", 1)


def cmd_stock_use(conn, a) -> dict:
    return _stock_move(conn, a, a.reason, -1)


def cmd_stock_count(conn, a) -> dict:
    return _stock_move(conn, a, "count", 1)


def cmd_stock_list(conn, a) -> dict:
    """On hand = the last count, plus the moves after it."""
    stock = []
    for p in conn.execute("SELECT id, uid, name, unit FROM product ORDER BY name"):
        total, seen = 0.0, False
        moves = conn.execute("SELECT qty, reason FROM stock_move WHERE product_id=? ORDER BY at, id", (p["id"],))
        for m in moves:
            seen = True
            total = m["qty"] if m["reason"] == "count" else total + m["qty"]
        if seen:
            stock.append({"name": p["name"], "uid": p["uid"], "unit": p["unit"], "on_hand": _tidy(total)})
    return {"stock": stock}


# ------------------------------------------------------------------ orders

def _money(text: str | None, what: str) -> tuple[int | None, bool]:
    if text is None:
        return None, False
    try:
        return inv_db.parse_money(text)
    except InvError as exc:
        raise InvError(f"{what}: {exc}") from None


def _int(text: str, what: str, minimum: int = 0) -> int:
    try:
        value = int(text)
    except ValueError:
        raise InvError(f"{what} must be a whole number: {text!r}") from None
    if value < minimum:
        raise InvError(f"{what} must be {minimum} or more: {text!r}")
    return value


def cmd_order_add(conn, a) -> dict:
    values: dict[str, Any] = {"label": a.label, "order_number": a.order_number, "ordered_on": _when(a.ordered_on, "--ordered-on"),
                              "received_on": _when(a.received_on, "--received-on"),
                              "expected_on": _when(a.expected_on, "--expected-on"), "payment_note": a.payment_note,
                              "return_by": _when(a.return_by, "--return-by"), "source": a.source, "notes": a.notes}
    if a.vendor:
        values["vendor_id"] = _ref(conn, "org", a.vendor)[0]
    estimate = False
    for opt, col in (("list_total", "list_total"), ("tax", "tax"), ("shipping", "shipping"),
                     ("discount", "discount"), ("paid_total", "paid_total")):
        cents, tilde = _money(getattr(a, opt), "--" + opt.replace("_", "-"))
        if cents is not None:
            values[col] = cents
            estimate = estimate or tilde
    values["is_estimate"] = int(estimate or a.estimate)
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "purchase_order", inv_db.write(conn, "purchase_order", "insert", values))


def cmd_order_line(conn, a) -> dict:
    order_id, _ = _ref(conn, "order", a.order)
    product_id, _ = _ref(conn, "product", a.product)
    values: dict[str, Any] = {"order_id": order_id, "product_id": product_id,
                              "qty": _int(a.qty, "quantity", 1), "is_gift": int(a.gift),
                              "source": a.source, "notes": a.notes}
    estimate = False
    for opt, col in (("list", "list_unit"), ("tax", "tax"), ("paid", "paid")):
        cents, tilde = _money(getattr(a, opt), "--" + opt)
        if cents is not None:
            values[col] = cents
            estimate = estimate or tilde
    values["is_estimate"] = int(estimate or a.estimate)
    values = {k: v for k, v in values.items() if v is not None}
    line_id = inv_db.write(conn, "order_line", "insert", values)
    received_on = conn.execute("SELECT received_on FROM purchase_order WHERE id=?", (order_id,)).fetchone()[0]
    status, at = ("RECEIVED", _when(received_on, "received_on")) if received_on else ("ORDERED", _now())
    if len(at) == 10:
        at += "T00:00:00"
    unit_ids = []
    for seq in range(1, values["qty"] + 1):  # one unit per piece bought
        unit_id = inv_db.write(conn, "unit", "insert", {"order_line_id": line_id, "seq": seq,
                                                        "product_id": product_id})
        inv_db.write(conn, "unit_event", "insert", {"unit_id": unit_id, "at": at, "status": status,
                                                    "source": "hand"})
        unit_ids.append(unit_id)
    spools = []
    labels = [x.strip() for x in a.spool_labels.split(",")] if a.spool_labels else []
    if any(not x for x in labels):
        raise InvError("--spool-labels needs labels separated by commas, none empty")
    if len(set(labels)) != len(labels):
        raise InvError("--spool-labels repeats a label")
    for i, label in enumerate(labels):
        spool = {"label": label, "product_id": product_id, "order_line_id": line_id,
                 "status": "on_order", "source": a.source}
        if i < len(unit_ids):
            spool["unit_id"] = unit_ids[i]  # the spool is the piece in the same position
        spools.append(_row(conn, "spool", inv_db.write(conn, "spool", "insert", spool)))
    return {"line": _row(conn, "order_line", line_id), "spools": spools}


def cmd_order_show(conn, a) -> dict:
    order_id, uid = _ref(conn, "order", a.order)
    lines = [dict(r) for r in conn.execute(
        "SELECT l.*, p.name AS product FROM order_line l JOIN product p ON p.id = l.product_id "
        "WHERE l.order_id=? ORDER BY l.id", (order_id,))]
    spools = [dict(r) for r in conn.execute(
        "SELECT s.* FROM spool s JOIN order_line l ON l.id = s.order_line_id "
        "WHERE l.order_id=? ORDER BY s.id", (order_id,))]
    return {"order": _row(conn, "purchase_order", order_id), "lines": lines, "spools": spools,
            "links": _links(conn, uid)}


def cmd_order_list(conn, a) -> dict:
    wanted = inv_tags.filter_tags(a.tag)
    orders = [dict(r) for r in conn.execute("SELECT * FROM purchase_order ORDER BY id")]
    own = inv_tags.order_own_tags(conn, [o["id"] for o in orders])
    if wanted:
        by_order: dict[int, list[int]] = {}
        for r in conn.execute("SELECT u.id, l.order_id FROM unit u JOIN order_line l ON l.id = u.order_line_id"):
            by_order.setdefault(r[1], []).append(r[0])
        hit = inv_tags.tagged_units(conn, [i for ids in by_order.values() for i in ids], wanted)
        orders = [o for o in orders if set(own[o["id"]]) & set(wanted)
                  or any(i in hit for i in by_order.get(o["id"], []))]
    for o in orders:
        o["tags"] = own[o["id"]]
    return {"orders": orders}


# ------------------------------------------------------------------ printers, ams

def cmd_printer_add(conn, a) -> dict:
    name = a.name.strip() if a.name is not None else None
    values = {"label": a.label, "name": name or None, "model": a.model, "notes": a.notes}
    if a.nozzle_mm is not None:
        values["nozzle_mm"] = _non_negative(a.nozzle_mm, "nozzle size")
    if a.product:
        values["product_id"] = _ref(conn, "product", a.product)[0]
    if a.order_line:
        line_id = _line_ref(conn, a.order_line)
        line_product = conn.execute("SELECT product_id FROM order_line WHERE id=?", (line_id,)).fetchone()[0]
        if "product_id" in values and values["product_id"] != line_product:
            raise InvError("that order line is for a different product")
        values["order_line_id"] = line_id
        values.setdefault("product_id", line_product)
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "printer", inv_db.write(conn, "printer", "insert", values))


def cmd_printer_list(conn, a) -> dict:
    sql = ("SELECT p.*, pr.name AS product, l.list_unit AS list_cents, l.paid AS paid_cents FROM printer p "
           "LEFT JOIN product pr ON pr.id = p.product_id LEFT JOIN order_line l ON l.id = p.order_line_id "
           "ORDER BY p.id")
    return {"printers": [dict(r) for r in conn.execute(sql)]}


def _ams(conn, arg: str) -> int:
    """An AMS unit has no label: it is named by its row id or its uid."""
    if arg.isdigit():
        row = conn.execute("SELECT id FROM ams_unit WHERE id=?", (int(arg),)).fetchone()
        if row is None:
            raise InvError(f"no ams unit with id {arg}")
        return row[0]
    table, row_id, _ = inv_db.resolve(conn, arg)
    if table != "ams_unit":
        raise InvError(f"{arg!r} is a {table}, not an ams unit")
    return row_id


def cmd_ams_add(conn, a) -> dict:
    values: dict[str, Any] = {"printer_id": _ref(conn, "printer", a.printer)[0], "model": a.model,
                              "notes": a.notes}
    if a.slots is not None:
        values["slots"] = _int(a.slots, "slots", 1)
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "ams_unit", inv_db.write(conn, "ams_unit", "insert", values))


# ------------------------------------------------------------------ jobs, usage, maintenance

JOB_TEXT = ("project_ref", "file_ref", "variant", "process_profile", "filament_profile", "started_at",
            "finished_at", "result", "lesson_ref", "photo_refs", "notes")
JOB_REAL = ("nozzle_mm", "est_minutes", "est_grams", "actual_minutes", "actual_grams", "purge_g",
            "support_g", "tower_g")
JOB_STATUS = ("printing", "completed", "failed", "cancelled")
DATE_PRECISION = ("exact", "day", "before")


def _job_values(conn, a) -> dict:
    values: dict[str, Any] = {}
    for col in JOB_TEXT:
        if getattr(a, col) is not None:
            values[col] = _when(getattr(a, col), "--" + col.replace("_", "-")) if col in DATE_COLUMNS \
                else getattr(a, col)
    for col in JOB_REAL:
        if getattr(a, col) is not None:
            values[col] = _non_negative(getattr(a, col), col.replace("_", " "))
    for col in ("quantity", "filament_changes"):
        if getattr(a, col) is not None:
            values[col] = _int(getattr(a, col), col.replace("_", " "), 1 if col == "quantity" else 0)
    for col in ("status", "date_precision", "figures_source"):
        if getattr(a, col) is not None:
            values[col] = getattr(a, col)
    if a.printer:
        values["printer_id"] = _ref(conn, "printer", a.printer)[0]
    if a.estimate:
        values["is_estimate"] = 1
    return values


def _give_job_a_time(values: dict) -> None:
    """An undated job would be skipped by v_spool_remaining (its time is NULL), hiding its usage."""
    if not values.get("started_at") and not values.get("finished_at"):
        values["started_at" if values.get("status") == "printing" else "finished_at"] = _now()


def cmd_job_add(conn, a) -> dict:
    values = _job_values(conn, a)
    values["label"] = a.label
    values["source"] = a.source
    _give_job_a_time(values)
    return _row(conn, "print_job", inv_db.write(conn, "print_job", "insert", values))


def cmd_job_update(conn, a) -> dict:
    job_id, _ = _ref(conn, "job", a.job)
    values = _job_values(conn, a)
    inv_db.write(conn, "print_job", "update", values, job_id)
    return _row(conn, "print_job", job_id)


def cmd_job_show(conn, a) -> dict:
    job_id, uid = _ref(conn, "job", a.job)
    usage = [dict(r) for r in conn.execute(
        "SELECT u.*, s.label AS spool, f.slug AS filament FROM usage u JOIN filament f ON f.id = u.filament_id "
        "LEFT JOIN spool s ON s.id = u.spool_id WHERE u.job_id=? ORDER BY u.id", (job_id,))]
    return {"job": _row(conn, "print_job", job_id), "usage": usage, "links": _links(conn, uid)}


def cmd_job_list(conn, a) -> dict:
    sql = ("SELECT j.*, p.label AS printer, p.name AS printer_name FROM print_job j LEFT JOIN printer p ON p.id = j.printer_id "
           "WHERE (? IS NULL OR j.status = ?) ORDER BY COALESCE(j.started_at, j.finished_at, j.created_at), j.id")
    return {"jobs": [dict(r) for r in conn.execute(sql, (a.status, a.status))]}


def _fill_filament(conn, values: dict) -> None:
    """Usage names a filament. A spool alone fills it in; both must agree."""
    spool_id, filament_id = values.get("spool_id"), values.get("filament_id")
    if spool_id is None and filament_id is None:
        raise InvError("usage needs --filament or --spool")
    if spool_id is None:
        return
    row = conn.execute("SELECT f.id FROM spool s JOIN filament f ON f.product_id = s.product_id WHERE s.id=?",
                       (spool_id,)).fetchone()
    if row is None:
        raise InvError("that spool has no filament; name one with --filament")
    if filament_id is not None and filament_id != row[0]:
        raise InvError("the spool is not a spool of that filament")
    values["filament_id"] = row[0]


def cmd_usage_add(conn, a) -> dict:
    job_id, _ = _ref(conn, "job", a.job)
    values: dict[str, Any] = {"job_id": job_id,
                              "grams": _non_negative(a.grams, "grams"), "confidence": a.confidence,
                              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
    if a.spool:
        values["spool_id"] = _ref(conn, "spool", a.spool)[0]
    if a.filament:
        values["filament_id"] = _ref(conn, "filament", a.filament)[0]
    _fill_filament(conn, values)
    if a.plate is not None:
        values["plate_no"] = _int(a.plate, "plate", 1)
    if a.slot is not None:
        values["slot"] = _int(a.slot, "slot", 0)
    if a.ams is not None:
        values["ams_unit_id"] = _ams(conn, a.ams)
    if a.slot_hex is not None:
        values["slot_color_hex"] = a.slot_hex
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "usage", inv_db.write(conn, "usage", "insert", values))


def cmd_maintenance_add(conn, a) -> dict:
    values: dict[str, Any] = {"printer_id": _ref(conn, "printer", a.printer)[0], "at": _when(a.at, "--at") or _now(),
                              "kind": a.kind, "source": a.source, "notes": a.notes,
                              "lesson_ref": a.lesson_ref}
    if a.job:
        values["job_id"] = _ref(conn, "job", a.job)[0]
    values["tasks"] = a.tasks
    for opt, col in (("hands_on_min", "hands_on_minutes"), ("machine_min", "machine_minutes")):
        if getattr(a, opt) is not None:
            values[col] = _non_negative(getattr(a, opt), "--" + opt.replace("_", "-"))
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "maintenance", inv_db.write(conn, "maintenance", "insert", values))


def cmd_maintenance_list(conn, a) -> dict:
    sql = ("SELECT m.*, p.label AS printer, p.name AS printer_name FROM maintenance m "
           "JOIN printer p ON p.id = m.printer_id "
           "WHERE (? IS NULL OR p.label = ? OR p.name = ? COLLATE NOCASE) ORDER BY m.at, m.id")
    out = []
    for r in conn.execute(sql, (a.printer, a.printer, a.printer)).fetchall():
        parts = conn.execute(
            "SELECT p.name AS product, -SUM(s.qty) AS qty FROM stock_move s JOIN product p ON p.id = s.product_id "
            "WHERE s.maintenance_id=? GROUP BY p.id ORDER BY p.name", (r["id"],))
        out.append({**dict(r), "parts": [{"product": x["product"], "qty": _tidy(x["qty"])} for x in parts]})
    return {"maintenance": out}


# ------------------------------------------------------------------ undo, edit, delete, show, link

def cmd_undo(conn, a) -> dict:
    return {"undone": inv_db.undo(conn)}


def _target(conn, ref: str) -> tuple[str, int, str]:
    return inv_db.resolve(conn, ref)


def _coerce(field: str, declared: str | None, text: str):
    """The text of --set as the column's declared type: INTEGER an int, REAL a finite float, else text."""
    if declared == "INTEGER":
        if not re.fullmatch(r"[+-]?\d+", text.strip()):
            raise InvError(f"{field} must be a whole number: {text!r}")
        return int(text)
    if declared == "REAL":
        try:
            number = float(text)
        except ValueError:
            raise InvError(f"{field} must be a number: {text!r}") from None
        if number != number or number in (float("inf"), float("-inf")):
            raise InvError(f"{field} must be a finite number: {text!r}")
        return number
    return text


def cmd_edit(conn, a) -> dict:
    table, row_id, _ = _target(conn, a.ref)
    types = {r[0]: r[1] for r in conn.execute("SELECT name, type FROM pragma_table_info(?)", (table,))}
    values: dict[str, Any] = {}
    for item in a.set:
        field, sep, value = item.partition("=")
        if not sep or not field:
            raise InvError(f"--set needs field=value: {item!r}")
        values[field] = _coerce(field, types.get(field), value) if value != "" else None
        if field in DATE_COLUMNS:
            values[field] = _when(values[field], field)
        if table == "filament" and field == "slug":
            _check_slug(values[field])
        if table == "filament" and field == "shore_hardness":
            values[field] = _check_shore(values[field])
    if table == "print_job" and ("started_at" in values or "finished_at" in values):
        merged = {**_row(conn, table, row_id), **values}
        if not merged["started_at"] and not merged["finished_at"]:
            raise InvError("a job keeps a time: set started_at or finished_at instead of clearing both")
    inv_db.write(conn, table, "update", values, row_id)
    return {"table": table, "row": _row(conn, table, row_id)}


def cmd_delete(conn, a) -> dict:
    table, row_id, uid = _target(conn, a.ref)
    inv_db.write(conn, table, "delete", {}, row_id)
    return {"deleted": {"table": table, "id": row_id, "uid": uid}}


def cmd_show(conn, a) -> dict:
    table, row_id, uid = _target(conn, a.ref)
    return {"record": {"uid": uid, "table_name": table}, "row": _row(conn, table, row_id),
            "links": _links(conn, uid)}


def cmd_link_add(conn, a) -> dict:
    _, _, from_uid = _target(conn, a.ref_from)
    _, _, to_uid = _target(conn, a.ref_to)
    values = {"from_uid": from_uid, "to_uid": to_uid, "kind": a.kind, "notes": a.notes}
    return _row(conn, "link", inv_db.write(conn, "link", "insert", values))


def cmd_link_remove(conn, a) -> dict:
    _, _, from_uid = _target(conn, a.ref_from)
    _, _, to_uid = _target(conn, a.ref_to)
    row = conn.execute("SELECT id FROM link WHERE from_uid=? AND to_uid=? AND kind=?",
                       (from_uid, to_uid, a.kind)).fetchone()
    if row is None:
        raise InvError("no such link")
    inv_db.write(conn, "link", "delete", {}, row[0])
    return {"removed": {"id": row[0], "from_uid": from_uid, "to_uid": to_uid, "kind": a.kind}}


def cmd_link_list(conn, a) -> dict:
    _, _, uid = _target(conn, a.ref)
    return {"links": _links(conn, uid)}


# ------------------------------------------------------------------ reports, query

def _grams(value: float | None) -> float | int | None:
    return None if value is None else _tidy(round(value, 2))


def cmd_report_onhand(conn, a) -> dict:
    rows = conn.execute("SELECT p.name, p.uid, p.unit, v.qty FROM v_stock_on_hand v "
                        "JOIN product p ON p.id = v.product_id ORDER BY p.name")
    return {"onhand": [{"name": r["name"], "uid": r["uid"], "unit": r["unit"], "qty": _tidy(r["qty"])}
                       for r in rows]}


def cmd_report_low(conn, a) -> dict:
    below = _non_negative(a.below_g, "--below-g")
    rows = conn.execute(
        "SELECT r.label, r.remaining_g, r.as_of, r.method FROM v_spool_remaining r "
        "JOIN spool s ON s.id = r.spool_id WHERE s.status IN ('on_hand', 'in_use') AND r.remaining_g < ? "
        "ORDER BY r.remaining_g, r.spool_id", (below,))
    return {"below_g": _tidy(below),
            "low": [{**dict(r), "remaining_g": _grams(r["remaining_g"])} for r in rows]}


def cmd_report_job_cost(conn, a) -> dict:
    job_id = _ref(conn, "job", a.job)[0] if a.job else None
    rows = conn.execute("SELECT job_id, label, filament_cents, unpriced_g FROM v_job_cost "
                        "WHERE (? IS NULL OR job_id = ?) ORDER BY job_id", (job_id, job_id))
    return {"jobs": [{**dict(r), "unpriced_g": _grams(r["unpriced_g"])} for r in rows]}


def cmd_report_filament(conn, a) -> dict:
    filament_id = _ref(conn, "filament", a.filament)[0] if a.filament else None
    rows = conn.execute("SELECT filament_id, slug, on_hand_g FROM v_filament_on_hand "
                        "WHERE (? IS NULL OR filament_id = ?) ORDER BY slug, filament_id",
                        (filament_id, filament_id))
    return {"filaments": [{**dict(r), "on_hand_g": _grams(r["on_hand_g"])} for r in rows]}


def cmd_report_spool(conn, a) -> dict:
    spool_id = _ref(conn, "spool", a.spool)[0]
    row = conn.execute(
        "SELECT r.spool_id, r.label, r.remaining_g, r.as_of, r.method, c.cents_per_kg "
        "FROM v_spool_remaining r JOIN v_spool_cost c ON c.spool_id = r.spool_id WHERE r.spool_id = ?",
        (spool_id,)).fetchone()
    out = dict(row)
    out["remaining_g"] = _grams(out["remaining_g"])
    out["cents_per_kg"] = _grams(out["cents_per_kg"])
    return {"spool": out}


def _one_select(sql: str) -> str:
    """The statement, if it is exactly one SELECT or WITH; else bad input."""
    stmt = sql.strip()
    if not stmt.endswith(";"):
        stmt += ";"
    first = next((i for i, ch in enumerate(stmt)
                  if ch == ";" and sqlite3.complete_statement(stmt[: i + 1])), None)
    if first is None or stmt[first + 1:].strip():
        raise InvError("query takes exactly one statement")
    if not re.match(r"(select|with)\b", stmt, re.IGNORECASE):
        raise InvError("query must begin with SELECT or WITH")
    return stmt[: first + 1]


# ---------------------------------------------------------------- status report

STATUS_BUCKETS = {
    "ORDERED": "ordered", "PROCESSING": "ordered",
    "SHIPPED": "to_me", "IN_TRANSIT": "to_me", "OUT_FOR_DELIVERY": "to_me",
    "DELAYED": "exceptions", "ON_HOLD": "exceptions", "DELIVERY_ATTEMPTED": "exceptions",
    "AVAILABLE_FOR_PICKUP": "exceptions", "LOST": "exceptions", "DAMAGED": "exceptions",
    "RETURNING": "exceptions",
}
BUCKET_NAMES = ("ordered", "to_me", "delivered", "not_received", "exceptions", "to_resolve", "received_recent")


def _parse_time(text) -> datetime | None:
    if not text:
        return None
    raw = text + "T00:00:00" if len(text) == 10 else text
    try:
        return datetime.fromisoformat(raw).replace(tzinfo=None)
    except ValueError:
        return None


def _age_hours(now: datetime, text) -> float | None:
    then = _parse_time(text)
    return None if then is None else round((now - then).total_seconds() / 3600, 1)


def _status_bucket(state: dict, age: float | None, window: float) -> str | None:
    status = state["status"]
    if status in STATUS_BUCKETS:
        return STATUS_BUCKETS[status]
    if status == "DELIVERED":
        return "not_received" if age is not None and age > window else "delivered"
    if status == "RETURNED" and state["source"] == "shipment":
        return "exceptions"  # a return the owner never asked for: the inbound shipment came back
    if status == "RECEIVED":
        return "received_recent" if age is not None and age <= 24 else None
    return None  # CANCELLED, or a RETURNED set by a unit event or a return shipment


def _status_row(group: dict, state: dict, ship: dict, now: datetime, age_text) -> dict:
    index, count = ship.get("package_index"), ship.get("package_count")
    package = f"{index} of {count}" if index is not None and count is not None else None
    return {"store": group["store"], "order": group["order"], "order_number": group["order_number"],
            "item": group["item"], "qty": len(group["units"]), "status": state["status"],
            "schema_org": inv_lifecycle.SCHEMA_ORG.get(state["status"]),
            "shipment_uid": state["shipment_uid"], "carrier": ship.get("carrier"),
            "tracking_number": ship.get("tracking_number"), "package": package, "eta": ship.get("eta"),
            "delivered_at": state["delivered_at"], "age_hours": _age_hours(now, age_text),
            "units": group["units"]}


def _fold_ordered_into_latest(groups: dict, buckets: dict) -> None:
    """One order line shows once, at its latest status. Units of a line still ORDERED or PROCESSING move into
    the line's newest group past that (shipped, delivered, an exception, received), so an order whose shipping
    email linked only some units is not listed as both ordered and in transit. Lines with no later group, and
    units that match no line, keep their own rows. The database keeps every unit's own status."""
    latest: dict = {}
    for (bucket, line_id, _, _), group in groups.items():
        if bucket == "ordered":
            continue
        when = _parse_time(group["state"]["at"]) or datetime.min
        if line_id not in latest or when > latest[line_id][0]:
            latest[line_id] = (when, group)
    for (bucket, line_id, _, _), group in list(groups.items()):
        if bucket == "ordered" and line_id in latest:
            latest[line_id][1]["units"].extend(group["units"])
            buckets["ordered"].remove(group)


def _status_pending(conn, store_key: str | None, order_ids: set | None = None) -> list:
    rows = conn.execute(
        "SELECT p.uid, p.name, p.qty, p.reason, p.held_status, p.created_at, p.order_id, o.label AS label, "
        "o.order_number AS order_number, g.name AS store FROM intake_pending p "
        "LEFT JOIN purchase_order o ON o.id = p.order_id LEFT JOIN org g ON g.id = o.vendor_id "
        "WHERE p.resolved_at IS NULL ORDER BY p.id").fetchall()
    out = []
    for r in rows:
        if store_key and normalize_name(r["store"] or "") != store_key:
            continue
        if order_ids is not None and r["order_id"] not in order_ids:
            continue
        out.append({"uid": r["uid"], "store": r["store"], "order": r["label"], "order_number": r["order_number"],
                    "item": r["name"], "qty": r["qty"], "reason": r["reason"], "held_status": r["held_status"],
                    "created_at": r["created_at"]})
    # an untagged line matches no `--tag` filter, so it is listed only on an unfiltered report
    return out if order_ids is not None else out + inv_intake.untagged_lines(conn, store_key)


def _status_report(conn, store, now: datetime, tags: list[str] | None = None) -> dict:
    window = inv_db.receipt_window_hours()
    store_key = normalize_name(store) if store else None
    logi = inv_intake._logistics_conn()
    try:
        loaded = inv_lifecycle.load_shipments(logi)
        shipments = loaded or {}
    finally:
        if logi is not None:
            logi.close()
    readable = logi is not None and loaded is not None
    errors = []
    if logi is None:
        errors.append("logistics unavailable: statuses come from the units' own events")
    elif loaded is None:
        errors.append("logistics.db unreadable: statuses come from the units' own events")
    units = conn.execute(
        "SELECT u.id, u.uid, l.id AS line_id, o.id AS order_id, o.label AS label, o.order_number AS order_number, "
        "g.name AS store, p.name AS item FROM unit u JOIN order_line l ON l.id = u.order_line_id "
        "JOIN purchase_order o ON o.id = l.order_id LEFT JOIN org g ON g.id = o.vendor_id "
        "LEFT JOIN product p ON p.id = u.product_id ORDER BY o.id, l.id, u.seq").fetchall()
    buckets: dict[str, list] = {name: [] for name in BUCKET_NAMES}
    groups: dict[tuple, dict] = {}
    kept = inv_tags.tagged_units(conn, [r["id"] for r in units], tags) if tags else None
    for row in units:
        if store_key and normalize_name(row["store"] or "") != store_key:
            continue
        if kept is not None and row["id"] not in kept:
            continue
        state = inv_lifecycle.unit_status(conn, row["id"], shipments)
        if state["status"] is None:
            continue
        age_text = state["delivered_at"] or state["at"] if state["status"] == "DELIVERED" else state["at"]
        age = _age_hours(now, age_text)
        bucket = _status_bucket(state, age, window)
        if bucket is None:
            continue
        key = (bucket, row["line_id"], state["status"], state["shipment_uid"])
        if key not in groups:
            groups[key] = {"store": row["store"], "order": row["label"], "order_number": row["order_number"],
                           "item": row["item"], "units": [], "state": state, "age_text": age_text}
            buckets[bucket].append(groups[key])
        groups[key]["units"].append(row["uid"])
    _fold_ordered_into_latest(groups, buckets)
    for name, items in buckets.items():
        buckets[name] = [_status_row(g, g["state"], shipments.get(g["state"]["shipment_uid"]) or {}, now,
                                     g["age_text"]) for g in items]
    pending_orders = {r["order_id"] for r in units if r["id"] in kept} if kept is not None else None
    buckets["to_resolve"] = _status_pending(conn, store_key, pending_orders)
    uids = sorted({r["shipment_uid"] for rows in buckets.values() for r in rows if r.get("shipment_uid")})
    return {"now": now.isoformat(timespec="seconds"), "window_hours": window, "logistics": readable,
            "errors": errors, "shipment_uids": uids, **buckets}


def cmd_status(conn, a) -> dict:
    when = _when(a.now, "--now") if a.now else None
    now = _parse_time(when) if when else datetime.now().replace(microsecond=0)
    if now is None:
        raise InvError("--now must be an ISO 8601 date or time")
    report = _status_report(conn, a.store, now, inv_tags.filter_tags(a.tag))
    if not a.collector:
        return report
    report.pop("received_recent")
    return {"schema": "cta.inventory.status", "version": 1, "ok": True, **report}


def cmd_query(conn, a) -> dict:
    stmt = _one_select(a.sql)
    ro = inv_db.connect(readonly=True)  # mode=ro plus query_only: the real guard
    try:
        cur = ro.execute(stmt)
        columns = [d[0] for d in cur.description or ()]
        rows = [[v.hex() if isinstance(v, bytes) else v for v in r] for r in cur.fetchall()]
    except sqlite3.Error as exc:
        raise InvError(f"query refused: {exc}") from None
    finally:
        ro.close()
    return {"columns": columns, "rows": rows}


# ------------------------------------------------------------------ import

# section -> (table, {field: (ref kind, column)}); a field not listed here must be a column of the table.
IMPORT_TABLES = {
    "orgs": ("org", {}),
    "products": ("product", {"manufacturer": ("org", "manufacturer_id")}),
    "orders": ("purchase_order", {"vendor": ("org", "vendor_id")}),
    "spools": ("spool", {"product": ("product", "product_id"), "order_line": ("order_line", "order_line_id")}),
    "weighings": ("weighing", {"spool": ("spool", "spool_id")}),
    "printers": ("printer", {"product": ("product", "product_id"), "order_line": ("order_line", "order_line_id")}),
    "jobs": ("print_job", {"printer": ("printer", "printer_id")}),
    "usage": ("usage", {"job": ("job", "job_id"), "spool": ("spool", "spool_id"),
                        "filament": ("filament", "filament_id"), "ams": ("ams", "ams_unit_id")}),
    "stock_moves": ("stock_move", {"product": ("product", "product_id"),
                                   "order_line": ("order_line", "order_line_id"), "job": ("job", "job_id")}),
    "maintenance": ("maintenance", {"printer": ("printer", "printer_id"), "job": ("job", "job_id")}),
}
LINE_REFS = {"product": ("product", "product_id")}
SQL_TYPES = {"INTEGER": (int,), "REAL": (int, float), "TEXT": (str,)}
CSV_FORMULA_START = ("=", "+", "-", "@")


def _line_ref(conn, text: str) -> int:
    """An order line is named by its uid or `<order label>:<n>` (n counts from 1 within the order)."""
    if inv_db.UID_PATTERN.fullmatch(text):
        table, row_id, _ = inv_db.resolve(conn, text)
        if table != "order_line":
            raise InvError(f"{text!r} is a {table}, not an order line")
        return row_id
    order, sep, n = text.rpartition(":")
    if not sep or not order or not n.isdigit() or int(n) < 1:
        raise InvError(f"not an order line: {text!r} (use <order label>:<n> or a uid)")
    order_id = _ref(conn, "order", order)[0]
    ids = [r[0] for r in conn.execute("SELECT id FROM order_line WHERE order_id=? ORDER BY id", (order_id,))]
    if int(n) > len(ids):
        raise InvError(f"order {order!r} has {len(ids)} lines, not {n}")
    return ids[int(n) - 1]


def _import_ref(conn, kind: str, text) -> int:
    if not isinstance(text, str) or not text:
        raise InvError(f"a {kind} reference must be a non-empty string: {text!r}")
    if kind == "order_line":
        return _line_ref(conn, text)
    if kind == "ams":
        return _ams(conn, text)
    return _ref(conn, kind, text)[0]


def _import_values(conn, table: str, rec: dict, refs: dict, nested: tuple = ()) -> dict:
    """One import record -> column values. Unknown fields, ids and timestamps are refused."""
    types = {r[0]: r[1] for r in conn.execute("SELECT name, type FROM pragma_table_info(?)", (table,))}
    ref_columns = {col for _, col in refs.values()}
    values: dict[str, Any] = {}
    for key, val in rec.items():
        if key in nested:
            continue
        if key in refs:
            if val is not None:
                kind, col = refs[key]
                values[col] = _import_ref(conn, kind, val)
        elif key in types and key not in ("id", "created_at", "updated_at") and key not in ref_columns:
            if val is None:
                continue
            ok_types = SQL_TYPES.get(types[key], (str,))
            if isinstance(val, bool) or not isinstance(val, ok_types):
                raise InvError(f"{key} must be {types[key].lower()}: {val!r}")
            if key == "uid" and not inv_db.UID_PATTERN.fullmatch(val):
                raise InvError("uid must be 32 lowercase hex characters")
            values[key] = _when(val, key) if key in DATE_COLUMNS else val
        else:
            raise InvError(f"unknown field {key!r}")
    if "source" in types:
        values.setdefault("source", "import")
    return values


def _import_nested(conn, rec: dict, key: str, table: str, refs: dict, parent: dict) -> None:
    items = rec.get(key)
    if items is None:
        return
    shape = dict if key == "filament" else list
    if not isinstance(items, shape):
        raise InvError(f"{key} must be {'an object' if shape is dict else 'a list'}")
    for i, item in enumerate([items] if key == "filament" else items):
        try:
            if not isinstance(item, dict):
                raise InvError("must be an object")
            values = _import_values(conn, table, item, refs)
            values.update(parent)
            if table == "filament":
                _check_slug(values.get("slug") or "")
                if "shore_hardness" in values:
                    values["shore_hardness"] = _check_shore(values["shore_hardness"])
            inv_db._write(conn, table, "insert", values, allow_uid=True)
        except InvError as exc:
            raise InvError((key if key == "filament" else f"{key}[{i}]") + f": {exc}") from None


def _import_record(conn, section: str, rec: dict) -> None:
    table, refs = IMPORT_TABLES[section]
    nested = {"products": ("filament",), "orders": ("lines",)}.get(section, ())
    values = _import_values(conn, table, rec, refs, nested)
    if table == "print_job":
        _give_job_a_time(values)
    elif table == "usage":
        _fill_filament(conn, values)
    row_id = inv_db._write(conn, table, "insert", values, allow_uid=True)
    if section == "products":
        _import_nested(conn, rec, "filament", "filament", {}, {"product_id": row_id})
    elif section == "orders":
        _import_nested(conn, rec, "lines", "order_line", LINE_REFS, {"order_id": row_id})


def _import_link(conn, rec: dict) -> None:
    extra = set(rec) - {"from", "to", "kind", "notes"}
    if extra:
        raise InvError(f"unknown field {sorted(extra)[0]!r}")
    for key in ("from", "to", "kind"):
        if not isinstance(rec.get(key), str) or not rec[key]:
            raise InvError(f"{key} is required")
    values = {"from_uid": inv_db.resolve(conn, rec["from"])[2], "to_uid": inv_db.resolve(conn, rec["to"])[2],
              "kind": rec["kind"], "notes": rec.get("notes")}
    inv_db._write(conn, "link", "insert", values)


def cmd_import(conn, a) -> dict:
    try:
        raw = Path(a.file).read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise InvError(f"cannot read {a.file}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise InvError(f"{a.file} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise InvError("import file must be a JSON object of lists")
    unknown = [k for k in data if k not in IMPORT_TABLES and k != "links"]
    if unknown:
        raise InvError(f"unknown section {unknown[0]!r} (one of {', '.join([*IMPORT_TABLES, 'links'])})")
    digest = hashlib.sha256(raw).hexdigest()
    if conn.execute("SELECT 1 FROM import_run WHERE sha256=?", (digest,)).fetchone():
        raise InvError(f"already imported: {Path(a.file).name} has the same contents as an earlier import")
    counts: dict[str, int] = {}
    for section in (*IMPORT_TABLES, "links"):  # dependency order
        items = data.get(section)
        if items is None:
            continue
        if not isinstance(items, list):
            raise InvError(f"{section} must be a list")
        for i, rec in enumerate(items):
            try:
                if not isinstance(rec, dict):
                    raise InvError("must be an object")
                if section == "links":
                    _import_link(conn, rec)
                else:
                    _import_record(conn, section, rec)
            except InvError as exc:
                name = next((k for k in ("label", "name") if isinstance(rec, dict) and k in rec), None)
                who = f" ({name} {rec[name]!r})" if name else ""
                raise InvError(f"import {section}[{i}]{who}: {exc}") from None
        counts[section] = len(items)
    inv_db.write(conn, "import_run", "insert", {"sha256": digest, "file_name": Path(a.file).name})
    return {"imported": counts}


# ------------------------------------------------------------------ export

def _csv_cell(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str) and value.startswith(CSV_FORMULA_START):
        return "'" + value  # a spreadsheet would run it as a formula
    return value


def _dump_sql(name: str) -> str:
    """`name` comes from sqlite_master, never from input; it is double-quoted all the same."""
    return "SELECT * FROM " + inv_db._quote(name)


def cmd_export(conn, a) -> dict:
    folder = Path(a.csv)
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name")]
    if folder.exists() and not folder.is_dir():
        raise InvError(f"{folder} is not a folder")
    clash = next((n for n in names if os.path.lexists(folder / f"{n}.csv")), None)
    if clash:
        raise InvError(f"export never overwrites: {folder / (clash + '.csv')} exists")
    folder.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name in names:
        cur = conn.execute(_dump_sql(name))
        path = folder / f"{name}.csv"
        try:  # mode "x" fails on an existing file and on a symlink; 0600 keeps the data private
            fh = open(path, "x", newline="", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600))
        except FileExistsError:
            raise InvError(f"export never overwrites: {path} exists") from None
        with fh:
            writer = csv.writer(fh)
            writer.writerow([d[0] for d in cur.description])
            n = 0
            for row in cur:
                writer.writerow([_csv_cell(v) for v in row])
                n += 1
        counts[name] = n
    return {"dir": str(folder), "exported": counts}


# ------------------------------------------------------------------ parser

def _common_fact(p, *, at: bool = True) -> None:
    if at:
        p.add_argument("--at", help="ISO 8601 local time; default now")
    p.add_argument("--estimate", action="store_true", help="the number is an estimate")
    p.add_argument("--source", choices=SOURCES, default="hand")
    p.add_argument("--notes")


def build_parser() -> argparse.ArgumentParser:
    root = _Parser(prog="inv.py", description="Inventory database CLI")
    top = root.add_subparsers(dest="cmd", required=True, parser_class=_Parser)

    def group(name: str):
        g = top.add_parser(name)
        return g.add_subparsers(dest="sub", required=True, parser_class=_Parser)

    top.add_parser("init").set_defaults(fn=cmd_init)
    top.add_parser("undo").set_defaults(fn=cmd_undo)

    org = group("org")
    p = org.add_parser("add")
    p.add_argument("--name", required=True)
    p.add_argument("--kind", default="vendor")
    p.add_argument("--url")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_org_add)
    org.add_parser("list").set_defaults(fn=cmd_org_list)

    prod = group("product")
    p = prod.add_parser("add")
    p.add_argument("--name", required=True)
    p.add_argument("--kind", required=True)
    p.add_argument("--manufacturer", help="an org name or ref")
    p.add_argument("--sku")
    p.add_argument("--url")
    p.add_argument("--unit", default="each")
    p.add_argument("--notes")
    for opt in FILAMENT_FIELDS:
        p.add_argument("--" + opt.replace("_", "-"), dest=opt)
    p.set_defaults(fn=cmd_product_add)
    p = prod.add_parser("list")
    p.add_argument("--kind")
    p.set_defaults(fn=cmd_product_list)

    spool = group("spool")
    p = spool.add_parser("add")
    p.add_argument("--label", required=True)
    p.add_argument("--product", help="a product name or ref")
    p.add_argument("--status", default="on_hand")
    p.add_argument("--source", choices=SOURCES, default="hand")
    for col in SPOOL_COLUMNS:
        p.add_argument("--" + col.replace("_", "-"), dest=col)
    p.set_defaults(fn=cmd_spool_add)
    p = spool.add_parser("list")
    p.add_argument("--status")
    p.set_defaults(fn=cmd_spool_list)
    p = spool.add_parser("show")
    p.add_argument("spool", help="a label or a spool ref")
    p.set_defaults(fn=cmd_spool_show)
    p = spool.add_parser("move")
    p.add_argument("spool")
    p.add_argument("location")
    p.set_defaults(fn=cmd_spool_move)
    p = spool.add_parser("status")
    p.add_argument("spool")
    p.add_argument("status")
    p.set_defaults(fn=cmd_spool_status)
    p = spool.add_parser("weigh")
    p.add_argument("spool")
    p.add_argument("grams", help="remaining grams, zero or more")
    p.add_argument("--method", default="scale", choices=("scale", "rfid", "reported", "estimate"))
    _common_fact(p)
    p.set_defaults(fn=cmd_spool_weigh)

    stock = group("stock")
    for name, fn in (("receive", cmd_stock_receive), ("use", cmd_stock_use), ("count", cmd_stock_count)):
        p = stock.add_parser(name)
        p.add_argument("product", help="a product name or ref")
        p.add_argument("qty")
        if name == "use":
            p.add_argument("--reason", choices=("used", "lost"), default="used")
            p.add_argument("--maintenance", help="the maintenance event these parts went into: its id or uid")
        _common_fact(p)
        p.set_defaults(fn=fn)
    stock.add_parser("list").set_defaults(fn=cmd_stock_list)

    order = group("order")
    p = order.add_parser("add")
    p.add_argument("--label", required=True)
    p.add_argument("--vendor", help="an org name or ref")
    for opt in ("order_number", "ordered_on", "received_on", "expected_on", "payment_note", "return_by"):
        p.add_argument("--" + opt.replace("_", "-"), dest=opt)
    for opt in ("list_total", "tax", "shipping", "discount", "paid_total"):
        p.add_argument("--" + opt.replace("_", "-"), dest=opt, help="$18.99, or ~$18.99 for an estimate")
    _common_fact(p, at=False)
    p.set_defaults(fn=cmd_order_add)
    p = order.add_parser("line")
    p.add_argument("order", help="an order label or ref")
    p.add_argument("--product", required=True, help="a product name or ref")
    p.add_argument("--qty", default="1")
    p.add_argument("--list", help="list price per unit, $18.99 or ~$18.99")
    p.add_argument("--tax")
    p.add_argument("--paid")
    p.add_argument("--gift", action="store_true")
    p.add_argument("--spool-labels", help="a,b,c: create one spool per label, tied to this line")
    _common_fact(p, at=False)
    p.set_defaults(fn=cmd_order_line)
    p = order.add_parser("show")
    p.add_argument("order")
    p.set_defaults(fn=cmd_order_show)
    p = order.add_parser("list")
    p.add_argument("--tag", action="append", help="only orders with this tag, own or on a unit; repeatable, any-of")
    p.set_defaults(fn=cmd_order_list)

    printer = group("printer")
    p = printer.add_parser("add")
    p.add_argument("--label", required=True)
    p.add_argument("--name", help="the printer's own name, unique in any case; works as a ref like the label")
    p.add_argument("--model")
    p.add_argument("--nozzle-mm", dest="nozzle_mm")
    p.add_argument("--product", help="the equipment product it is: a name or ref")
    p.add_argument("--order-line", dest="order_line", help="the order line it was bought on: <order label>:<n> or a uid")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_printer_add)
    printer.add_parser("list").set_defaults(fn=cmd_printer_list)

    ams = group("ams")
    p = ams.add_parser("add")
    p.add_argument("--printer", required=True, help="a printer label, name or ref")
    p.add_argument("--model")
    p.add_argument("--slots")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_ams_add)

    job = group("job")

    def job_options(p) -> None:
        p.add_argument("--printer", help="a printer label, name or ref")
        for col in JOB_TEXT:
            p.add_argument("--" + col.replace("_", "-"), dest=col)
        for col in JOB_REAL + ("quantity", "filament_changes"):
            p.add_argument("--" + col.replace("_", "-"), dest=col)
        p.add_argument("--status", choices=JOB_STATUS)
        p.add_argument("--date-precision", dest="date_precision", choices=DATE_PRECISION)
        p.add_argument("--figures-source", dest="figures_source", choices=SOURCES)
        p.add_argument("--estimate", action="store_true")

    p = job.add_parser("add")
    p.add_argument("--label", required=True, help="a slug such as 2026-11-29-widget")
    p.add_argument("--source", choices=SOURCES, default="hand")
    job_options(p)
    p.set_defaults(fn=cmd_job_add)
    p = job.add_parser("update")
    p.add_argument("job", help="a job label or ref")
    job_options(p)
    p.set_defaults(fn=cmd_job_update)
    p = job.add_parser("show")
    p.add_argument("job")
    p.set_defaults(fn=cmd_job_show)
    p = job.add_parser("list")
    p.add_argument("--status", choices=JOB_STATUS)
    p.set_defaults(fn=cmd_job_list)

    usage = group("usage")
    p = usage.add_parser("add")
    p.add_argument("--job", required=True, help="a job label or ref")
    p.add_argument("--filament", help="a filament slug or ref")
    p.add_argument("--spool", help="a spool label or ref; alone, it names the filament too")
    p.add_argument("--grams", required=True)
    p.add_argument("--plate")
    p.add_argument("--ams", help="an ams unit id or uid")
    p.add_argument("--slot")
    p.add_argument("--slot-hex", dest="slot_hex")
    p.add_argument("--confidence", choices=("confirmed", "assumed", "unknown"), default="confirmed")
    _common_fact(p, at=False)
    p.set_defaults(fn=cmd_usage_add)

    maint = group("maintenance")
    p = maint.add_parser("add")
    p.add_argument("--printer", required=True, help="a printer label, name or ref")
    p.add_argument("--kind", required=True,
                   choices=("calibrate", "oil", "nozzle_change", "clean", "repair", "other"))
    p.add_argument("--job", help="the print that prompted it")
    p.add_argument("--lesson-ref", dest="lesson_ref")
    p.add_argument("--tasks", help="what was done, comma separated")
    p.add_argument("--hands-on-min", dest="hands_on_min", help="minutes of your own time")
    p.add_argument("--machine-min", dest="machine_min", help="minutes the machine ran or was down")
    p.add_argument("--at")
    p.add_argument("--source", choices=SOURCES, default="hand")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_maintenance_add)
    p = maint.add_parser("list")
    p.add_argument("--printer", help="a printer label, name or ref")
    p.set_defaults(fn=cmd_maintenance_list)

    p = top.add_parser("edit")
    p.add_argument("ref")
    p.add_argument("--set", nargs="+", required=True, metavar="FIELD=VALUE")
    p.set_defaults(fn=cmd_edit)
    p = top.add_parser("delete")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_delete)
    p = top.add_parser("show")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_show)

    link = group("link")
    for name, fn in (("add", cmd_link_add), ("remove", cmd_link_remove)):
        p = link.add_parser(name)
        p.add_argument("ref_from")
        p.add_argument("ref_to")
        p.add_argument("--kind", required=True)
        if name == "add":
            p.add_argument("--notes")
        p.set_defaults(fn=fn)
    p = link.add_parser("list")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_link_list)
    report = group("report")
    report.add_parser("onhand").set_defaults(fn=cmd_report_onhand)
    p = report.add_parser("low")
    p.add_argument("--below-g", dest="below_g", default="150")
    p.set_defaults(fn=cmd_report_low)
    p = report.add_parser("job-cost")
    p.add_argument("job", nargs="?", help="a job label or ref; default every job")
    p.set_defaults(fn=cmd_report_job_cost)
    p = report.add_parser("spool")
    p.add_argument("spool")
    p.set_defaults(fn=cmd_report_spool)
    p = report.add_parser("filament")
    p.add_argument("filament", nargs="?", help="a filament slug or ref; default every filament")
    p.set_defaults(fn=cmd_report_filament)

    p = top.add_parser("query")
    p.add_argument("sql", help="one SELECT or WITH statement; read-only")
    p.set_defaults(fn=cmd_query)
    p = top.add_parser("status")
    p.add_argument("--store", help="only this store (matched after normalizing)")
    p.add_argument("--now", help="the time to measure ages from (ISO 8601); default now")
    p.add_argument("--collector", action="store_true", help="the cta.inventory.status envelope for the digest")
    p.add_argument("--tag", action="append", help="only units with this effective tag; repeatable, any-of")
    p.set_defaults(fn=cmd_status)
    p = top.add_parser("import")
    p.add_argument("file", help="a JSON file; all of it is imported or none of it")
    p.set_defaults(fn=cmd_import)
    inv_intake.add_parser(top, _Parser)
    inv_lifecycle.add_parser(top, _Parser)
    inv_tags.add_parser(top, _Parser)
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
        conn = inv_db.connect()
        result = args.fn(conn, args)
        conn.commit()
    except InvError as exc:
        if conn is not None:
            conn.rollback()
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except (InvDbError, sqlite3.Error, OSError) as exc:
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

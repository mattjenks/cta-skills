#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Inventory CLI: catalog, spools, stock, orders, jobs, usage, maintenance, links, edit, delete, undo. Standard library only.

Usage: inv.py <command> ... (see --help). Every command prints one JSON document on stdout.

A record is named `<type>:<label>` (`spool:24`, `product:<name>`, `org:<name>`, `order:P`, `job:<slug>`,
`printer:P2S`) or by its 32-hex uid. A spool argument is a label (`24`) or a ref, never a row id.

Exit 0 done; 1 database or tool failure; 2 bad input. An error is `{"error": "<message>"}` on stderr.
Each command runs in one transaction: it all happens or none of it does.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inv_db  # noqa: E402
from inv_db import InvDbError, InvError  # noqa: E402

SOURCES = ("hand", "rfid", "slicer", "printer_screen", "import")
SPOOL_COLUMNS = ("location", "tare_g", "received_on", "opened_on", "emptied_on", "rfid_uid", "notes")
FILAMENT_FIELDS = {  # CLI option -> filament column
    "material": "material", "line": "line", "color_name": "color_name", "color_code": "color_code",
    "color_hex": "color_hex", "diameter_mm": "diameter_mm", "net_weight_g": "net_weight_g",
    "form": "form", "abrasive": "abrasive", "has_rfid": "has_rfid", "printer_note": "printer_note",
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # bad input is exit 2 with a JSON error, not usage text
        raise InvError(message)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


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


def cmd_product_add(conn, a) -> dict:
    manufacturer = _ref(conn, "org", a.manufacturer)[0] if a.manufacturer else None
    values = {"kind": a.kind, "name": a.name, "manufacturer_id": manufacturer, "sku": a.sku,
              "product_url": a.url, "unit": a.unit, "notes": a.notes}
    product_id = inv_db.write(conn, "product", "insert", values)
    out = _row(conn, "product", product_id)
    fields = {col: getattr(a, opt) for opt, col in FILAMENT_FIELDS.items() if getattr(a, opt) is not None}
    if a.kind == "filament":
        if "material" not in fields:
            raise InvError("a filament product needs --material")
        fields["product_id"] = product_id
        out["filament"] = _row(conn, "filament", inv_db.write(conn, "filament", "insert", fields))
    elif fields:
        raise InvError("filament options need --kind filament")
    return out


def cmd_product_list(conn, a) -> dict:
    sql = ("SELECT p.*, f.material, f.line, f.color_name FROM product p "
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
            values[col] = value
    return _row(conn, "spool", inv_db.write(conn, "spool", "insert", values))


def cmd_spool_list(conn, a) -> dict:
    sql = ("SELECT s.*, p.name AS product FROM spool s LEFT JOIN product p ON p.id = s.product_id "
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
    values = {"spool_id": spool_id, "at": a.at or _now(), "remaining_g": grams, "method": a.method,
              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
    return _row(conn, "weighing", inv_db.write(conn, "weighing", "insert", values))


# ------------------------------------------------------------------ stock

def _stock_move(conn, a, reason: str, sign: int) -> dict:
    product_id, _ = _ref(conn, "product", a.product)
    qty = _non_negative(a.qty, "quantity")
    if qty == 0 and reason != "count":
        raise InvError("quantity must be more than zero")
    values = {"product_id": product_id, "at": a.at or _now(), "qty": sign * qty, "reason": reason,
              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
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
    values: dict[str, Any] = {"label": a.label, "order_number": a.order_number, "ordered_on": a.ordered_on,
                              "received_on": a.received_on, "payment_note": a.payment_note,
                              "return_by": a.return_by, "source": a.source, "notes": a.notes}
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
    spools = []
    labels = [x.strip() for x in a.spool_labels.split(",")] if a.spool_labels else []
    if any(not x for x in labels):
        raise InvError("--spool-labels needs labels separated by commas, none empty")
    if len(set(labels)) != len(labels):
        raise InvError("--spool-labels repeats a label")
    for label in labels:
        spool = {"label": label, "product_id": product_id, "order_line_id": line_id,
                 "status": "on_order", "source": a.source}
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
    return {"orders": [dict(r) for r in conn.execute("SELECT * FROM purchase_order ORDER BY id")]}


# ------------------------------------------------------------------ printers, ams

def cmd_printer_add(conn, a) -> dict:
    values = {"label": a.label, "model": a.model, "notes": a.notes}
    if a.nozzle_mm is not None:
        values["nozzle_mm"] = _non_negative(a.nozzle_mm, "nozzle size")
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "printer", inv_db.write(conn, "printer", "insert", values))


def cmd_printer_list(conn, a) -> dict:
    return {"printers": [dict(r) for r in conn.execute("SELECT * FROM printer ORDER BY id")]}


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
            values[col] = getattr(a, col)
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


def cmd_job_add(conn, a) -> dict:
    values = _job_values(conn, a)
    values["label"] = a.label
    values["source"] = a.source
    return _row(conn, "print_job", inv_db.write(conn, "print_job", "insert", values))


def cmd_job_update(conn, a) -> dict:
    job_id, _ = _ref(conn, "job", a.job)
    values = _job_values(conn, a)
    inv_db.write(conn, "print_job", "update", values, job_id)
    return _row(conn, "print_job", job_id)


def cmd_job_show(conn, a) -> dict:
    job_id, uid = _ref(conn, "job", a.job)
    usage = [dict(r) for r in conn.execute(
        "SELECT u.*, s.label AS spool FROM usage u JOIN spool s ON s.id = u.spool_id "
        "WHERE u.job_id=? ORDER BY u.id", (job_id,))]
    return {"job": _row(conn, "print_job", job_id), "usage": usage, "links": _links(conn, uid)}


def cmd_job_list(conn, a) -> dict:
    sql = ("SELECT j.*, p.label AS printer FROM print_job j LEFT JOIN printer p ON p.id = j.printer_id "
           "WHERE (? IS NULL OR j.status = ?) ORDER BY COALESCE(j.started_at, j.finished_at, j.created_at), j.id")
    return {"jobs": [dict(r) for r in conn.execute(sql, (a.status, a.status))]}


def cmd_usage_add(conn, a) -> dict:
    job_id, _ = _ref(conn, "job", a.job)
    spool_id, _ = _ref(conn, "spool", a.spool)
    values: dict[str, Any] = {"job_id": job_id, "spool_id": spool_id,
                              "grams": _non_negative(a.grams, "grams"), "confidence": a.confidence,
                              "is_estimate": int(a.estimate), "source": a.source, "notes": a.notes}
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
    values: dict[str, Any] = {"printer_id": _ref(conn, "printer", a.printer)[0], "at": a.at or _now(),
                              "kind": a.kind, "source": a.source, "notes": a.notes,
                              "lesson_ref": a.lesson_ref}
    if a.job:
        values["job_id"] = _ref(conn, "job", a.job)[0]
    values = {k: v for k, v in values.items() if v is not None}
    return _row(conn, "maintenance", inv_db.write(conn, "maintenance", "insert", values))


def cmd_maintenance_list(conn, a) -> dict:
    sql = ("SELECT m.*, p.label AS printer FROM maintenance m JOIN printer p ON p.id = m.printer_id "
           "WHERE (? IS NULL OR p.label = ?) ORDER BY m.at, m.id")
    return {"maintenance": [dict(r) for r in conn.execute(sql, (a.printer, a.printer))]}


# ------------------------------------------------------------------ undo, edit, delete, show, link

def cmd_undo(conn, a) -> dict:
    return {"undone": inv_db.undo(conn)}


def _target(conn, ref: str) -> tuple[str, int, str]:
    return inv_db.resolve(conn, ref)


def cmd_edit(conn, a) -> dict:
    table, row_id, _ = _target(conn, a.ref)
    values: dict[str, Any] = {}
    for item in a.set:
        field, sep, value = item.partition("=")
        if not sep or not field:
            raise InvError(f"--set needs field=value: {item!r}")
        values[field] = value if value != "" else None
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
        _common_fact(p)
        p.set_defaults(fn=fn)
    stock.add_parser("list").set_defaults(fn=cmd_stock_list)

    order = group("order")
    p = order.add_parser("add")
    p.add_argument("--label", required=True)
    p.add_argument("--vendor", help="an org name or ref")
    for opt in ("order_number", "ordered_on", "received_on", "payment_note", "return_by"):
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
    order.add_parser("list").set_defaults(fn=cmd_order_list)

    printer = group("printer")
    p = printer.add_parser("add")
    p.add_argument("--label", required=True)
    p.add_argument("--model")
    p.add_argument("--nozzle-mm", dest="nozzle_mm")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_printer_add)
    printer.add_parser("list").set_defaults(fn=cmd_printer_list)

    ams = group("ams")
    p = ams.add_parser("add")
    p.add_argument("--printer", required=True, help="a printer label or ref")
    p.add_argument("--model")
    p.add_argument("--slots")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_ams_add)

    job = group("job")

    def job_options(p) -> None:
        p.add_argument("--printer", help="a printer label or ref")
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
    p.add_argument("--spool", required=True, help="a spool label or ref")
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
    p.add_argument("--printer", required=True)
    p.add_argument("--kind", required=True,
                   choices=("calibrate", "oil", "nozzle_change", "clean", "repair", "other"))
    p.add_argument("--job", help="the print that prompted it")
    p.add_argument("--lesson-ref", dest="lesson_ref")
    p.add_argument("--at")
    p.add_argument("--source", choices=SOURCES, default="hand")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_maintenance_add)
    p = maint.add_parser("list")
    p.add_argument("--printer")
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

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Inventory CLI: catalog, spools, stock, links, edit, delete and undo. Standard library only.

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

"""Tags on orders, lines and units: the `inv.py tag` commands and the `--tag` filter helpers.

Standard library only. Every write goes through `inv_db.write` (so `undo` and `change_log` work). Errors carry
fixed text, never the tag, ref or name that was given.
"""
from __future__ import annotations

import inv_db
import inv_intake
import inv_lifecycle
import purchase_event
from inv_db import InvError

SOURCES = ("chat", "hand")  # what the owner's own commands may record
_TABLE_TARGET = {"purchase_order": "order", "order_line": "line", "unit": "unit"}
_UID_SQL = {
    "order": "SELECT id FROM purchase_order WHERE uid=?",
    "line": "SELECT id FROM order_line WHERE uid=?",
    "unit": "SELECT id FROM unit WHERE uid=?",
}
_NO_TARGET = "no such order, line or unit"


def resolve_target(conn, ref: str) -> tuple[str, int]:
    """(`order` | `line` | `unit`, row id) for a uid, `<label>:<n>:<seq>`, `<label>:<n>` or an order label."""
    if inv_db.UID_PATTERN.fullmatch(ref):
        rec = conn.execute("SELECT table_name FROM record WHERE uid=?", (ref,)).fetchone()
        target = _TABLE_TARGET.get(rec[0]) if rec else None
        row = conn.execute(_UID_SQL[target], (ref,)).fetchone() if target else None
        if row is None:
            raise InvError(_NO_TARGET)
        return target, row[0]
    parts = ref.split(":")
    if len(parts) in (2, 3) and parts[0] and all(p.isdigit() for p in parts[1:]):
        if len(parts) == 3:
            units = inv_intake.resolve_unit_ref(conn, ref)
            if len(units) == 1:
                return "unit", units[0]["id"]
        else:
            order = conn.execute("SELECT id FROM purchase_order WHERE label=?", (parts[0],)).fetchone()
            if order is not None:
                lines = inv_intake._order_lines(conn, order["id"])
                n = int(parts[1])
                if 1 <= n <= len(lines):
                    return "line", lines[n - 1]["id"]
        raise InvError(_NO_TARGET)
    order = conn.execute("SELECT id FROM purchase_order WHERE label=?", (ref,)).fetchone()
    if order is None:
        raise InvError(_NO_TARGET)
    return "order", order["id"]


def check_tags(tags: list[str], config: dict) -> list[str]:
    """The tags deduped in order; each must be well formed and in the configured list."""
    out: list[str] = []
    for tag in tags:
        if not purchase_event.TAG.fullmatch(tag) or tag not in config["tags"]:
            raise InvError("unknown tag; run tag list")
        if tag not in out:
            out.append(tag)
    return out


def _own(conn, target: str, target_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT tag FROM tag_link WHERE target=? AND target_id=? ORDER BY tag", (target, target_id))]


def add_tags(conn, target: str, target_id: int, tags: list[str], source: str) -> list[str]:
    """Insert the tag rows that are missing; return the target's own tags, sorted."""
    have = set(_own(conn, target, target_id))
    for tag in tags:
        if tag not in have:
            inv_db.write(conn, "tag_link", "insert",
                         {"target": target, "target_id": target_id, "tag": tag, "source": source})
            have.add(tag)
    return sorted(have)


def set_tags(conn, target: str, target_id: int, tags: list[str], source: str) -> list[str]:
    """Make `tags` the target's own tags: delete the other rows, then add the missing ones."""
    for row in conn.execute("SELECT id, tag FROM tag_link WHERE target=? AND target_id=? ORDER BY id",
                            (target, target_id)).fetchall():
        if row["tag"] not in tags:
            inv_db.write(conn, "tag_link", "delete", {}, row_id=row["id"])
    return add_tags(conn, target, target_id, tags, source)


def tagged_units(conn, unit_ids: list[int], wanted: list[str]) -> set[int]:
    """The unit ids whose effective tags include any of `wanted`."""
    want = set(wanted)
    return {i for i, tags in inv_lifecycle.effective_tags(conn, unit_ids).items() if want & set(tags)}


def filter_tags(tags: list[str] | None) -> list[str] | None:
    """The checked `--tag` values, or None when no filter was given."""
    return check_tags(tags, inv_db.tag_config()) if tags else None


def order_own_tags(conn, order_ids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {i: [] for i in order_ids}
    for r in conn.execute("SELECT target_id, tag FROM tag_link WHERE target='order' ORDER BY tag"):
        if r[0] in out:
            out[r[0]].append(r[1])
    return out


def cmd_set(conn, a) -> dict:
    if a.source not in SOURCES:
        raise InvError("--source must be chat or hand")
    config = inv_db.tag_config()
    tags = check_tags(a.tags, config)
    target, target_id = resolve_target(conn, a.ref)
    own = set_tags(conn, target, target_id, tags, a.source)
    return {"target": target, "ref": a.ref, "tags": own, "warnings": config["warnings"]}


def cmd_clear(conn, a) -> dict:
    target, target_id = resolve_target(conn, a.ref)
    return {"target": target, "ref": a.ref, "tags": set_tags(conn, target, target_id, [], "hand"),
            "warnings": inv_db.tag_config()["warnings"]}


def cmd_list(conn, a) -> dict:
    config = inv_db.tag_config()
    return {"tags": config["tags"], "store_tags": config["store_tags"], "warnings": config["warnings"]}


def add_parser(top, parser_class) -> None:
    p = top.add_parser("tag")
    sub = p.add_subparsers(dest="tsub", required=True, parser_class=parser_class)
    c = sub.add_parser("set")
    c.add_argument("ref", help="an order label, <label>:<n>, <label>:<n>:<seq> or a uid")
    c.add_argument("tags", nargs="+", help="configured tags; they replace the target's own tags")
    c.add_argument("--source", default="hand", help="chat or hand (default hand)")
    c.set_defaults(fn=cmd_set)
    c = sub.add_parser("clear")
    c.add_argument("ref", help="an order label, <label>:<n>, <label>:<n>:<seq> or a uid")
    c.set_defaults(fn=cmd_clear)
    sub.add_parser("list").set_defaults(fn=cmd_list)

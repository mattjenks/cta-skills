"""Migration 005: tag_link, tag_exempt, tag config and effective tags."""
import sqlite3
import uuid

import pytest

import inv_db
import inv_lifecycle
from inv_db import InvError


def _v4_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for version, script in inv_db._migration_files():
        if version <= 4:
            conn.executescript(script.read_text())
    conn.execute("PRAGMA user_version = 4")
    return conn


def _rec(conn, table):
    uid = uuid.uuid4().hex
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
    return uid


def _order_sql(conn, number):
    return conn.execute("INSERT INTO purchase_order(uid, label, order_number) VALUES (?, ?, ?)",
                        (_rec(conn, "purchase_order"), number, number)).lastrowid


def test_migration_marks_existing_orders_exempt(tmp_path):
    conn = _v4_db(tmp_path / "old.db")
    old = _order_sql(conn, "EX-1001")
    conn.commit()
    assert inv_db.migrate(conn) == 5
    assert conn.execute("SELECT tag_exempt FROM purchase_order WHERE id=?", (old,)).fetchone()[0] == 1
    new = _order_sql(conn, "EX-1002")
    assert conn.execute("SELECT tag_exempt FROM purchase_order WHERE id=?", (new,)).fetchone()[0] == 0


def _tag(conn, target, target_id, tag, source="config"):
    return inv_db.write(conn, "tag_link", "insert",
                        {"target": target, "target_id": target_id, "tag": tag, "source": source})


def test_tag_link_checks():
    conn = inv_db.connect()
    with pytest.raises(InvError):
        _tag(conn, "shelf", 1, "business")
    with pytest.raises(InvError):
        _tag(conn, "order", 1, "business", source="mail")
    _tag(conn, "order", 1, "business")
    with pytest.raises(InvError):
        _tag(conn, "order", 1, "business", source="chat")
    _tag(conn, "order", 1, "anything")


def test_tag_link_undo():
    conn = inv_db.connect()
    row_id = _tag(conn, "order", 1, "business")
    uid = conn.execute("SELECT uid FROM tag_link WHERE id=?", (row_id,)).fetchone()[0]
    inv_db.undo(conn)
    assert conn.execute("SELECT count(*) FROM tag_link").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM record WHERE uid=?", (uid,)).fetchone()[0] == 0


def test_tag_config_defaults():
    assert inv_db.tag_config() == {
        "tags": ["personal", "business", "3d-printing", "household"], "store_tags": {}, "warnings": []}


def test_tag_config_store_tags(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[purchases.store_tags]\n"Example Store™" = ["3d-printing", "office"]\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    got = inv_db.tag_config()
    assert got["store_tags"] == {"example store": ["3d-printing"]}
    assert len(got["warnings"]) == 1
    assert "office" not in got["warnings"][0] and "Example" not in got["warnings"][0]


def test_tag_config_drops_bad_entries(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[purchases.store_tags]\nalex = "business"\n"!!!" = ["business"]\n'
                   'sam = ["business"]\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    got = inv_db.tag_config()
    assert got["store_tags"] == {"sam": ["business"]}
    assert got["warnings"] == ["purchases.store_tags: 2 entries dropped"]


def test_effective_tags_inheritance():
    conn = inv_db.connect()
    order = inv_db.write(conn, "purchase_order", "insert", {"label": "EX-1001"})
    product = inv_db.write(conn, "product", "insert", {"kind": "goods", "name": "Widget"})
    line1 = inv_db.write(conn, "order_line", "insert", {"order_id": order, "product_id": product, "qty": 3})
    line2 = inv_db.write(conn, "order_line", "insert", {"order_id": order, "product_id": product, "qty": 1})
    units = [inv_db.write(conn, "unit", "insert", {"order_line_id": line1, "seq": s}) for s in (1, 2, 3)]
    units.append(inv_db.write(conn, "unit", "insert", {"order_line_id": line2, "seq": 1}))
    order2 = inv_db.write(conn, "purchase_order", "insert", {"label": "EX-1002"})
    line3 = inv_db.write(conn, "order_line", "insert", {"order_id": order2, "product_id": product, "qty": 1})
    bare = inv_db.write(conn, "unit", "insert", {"order_line_id": line3, "seq": 1})
    _tag(conn, "order", order, "business")
    _tag(conn, "unit", units[1], "household")
    _tag(conn, "line", line2, "personal")
    got = inv_lifecycle.effective_tags(conn, units + [bare, 9999])
    assert got[units[0]] == ["business"] and got[units[2]] == ["business"]
    assert got[units[1]] == ["household"]
    assert got[units[3]] == ["personal"]
    assert got[bare] == [] and got[9999] == []
    assert inv_lifecycle.effective_tags(conn, []) == {}

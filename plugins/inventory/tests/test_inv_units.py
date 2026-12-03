"""Migration 004: units, unit events, intake ledger tables and the backfill of existing orders."""
import sqlite3
import uuid

import pytest

import inv_db


def _v3_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for version, script in inv_db._migration_files():
        if version <= 3:
            conn.executescript(script.read_text())
    conn.execute("PRAGMA user_version = 3")
    return conn


def _rec(conn, table):
    uid = uuid.uuid4().hex
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
    return uid


def _product(conn):
    return conn.execute("INSERT INTO product(uid, kind, name) VALUES (?, 'consumable', 'Glue')",
                        (_rec(conn, "product"),)).lastrowid


def _order(conn, number="EX-1001", vendor=None, received_on=None, ordered_on=None, label=None):
    return conn.execute(
        "INSERT INTO purchase_order(uid, label, vendor_id, order_number, ordered_on, received_on) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (_rec(conn, "purchase_order"), label or number, vendor, number, ordered_on, received_on)).lastrowid


def _line(conn, order_id, product_id, qty):
    return conn.execute("INSERT INTO order_line(uid, order_id, product_id, qty) VALUES (?, ?, ?, ?)",
                        (_rec(conn, "order_line"), order_id, product_id, qty)).lastrowid


def _org(conn, name="Example Store"):
    return conn.execute("INSERT INTO org(uid, name) VALUES (?, ?)", (_rec(conn, "org"), name)).lastrowid


def _units(conn, line_id):
    return conn.execute("SELECT * FROM unit WHERE order_line_id=? ORDER BY seq", (line_id,)).fetchall()


def _events(conn, unit_id):
    return conn.execute("SELECT * FROM unit_event WHERE unit_id=? ORDER BY id", (unit_id,)).fetchall()


def test_backfill_units_per_qty(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    line = _line(conn, _order(conn, received_on="2026-11-03"), _product(conn), 3)
    conn.commit()
    assert inv_db.migrate(conn) == 5
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    units = _units(conn, line)
    assert [u["seq"] for u in units] == [1, 2, 3]
    for u in units:
        events = _events(conn, u["id"])
        assert len(events) == 1
        assert (events[0]["status"], events[0]["source"], events[0]["at"]) == (
            "RECEIVED", "import", "2026-11-03T00:00:00")
        assert conn.execute("SELECT table_name FROM record WHERE uid=?", (u["uid"],)).fetchone()[0] == "unit"
        assert conn.execute("SELECT table_name FROM record WHERE uid=?",
                            (events[0]["uid"],)).fetchone()[0] == "unit_event"


def test_backfill_unreceived_is_ordered(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    p = _product(conn)
    dated = _line(conn, _order(conn, "EX-1", ordered_on="2026-11-01"), p, 1)
    undated = _line(conn, _order(conn, "EX-2"), p, 1)
    conn.commit()
    inv_db.migrate(conn)
    e = _events(conn, _units(conn, dated)[0]["id"])[0]
    assert (e["status"], e["at"], e["source"]) == ("ORDERED", "2026-11-01T00:00:00", "import")
    created = conn.execute("SELECT po.created_at FROM purchase_order po WHERE order_number='EX-2'").fetchone()[0]
    assert _events(conn, _units(conn, undated)[0]["id"])[0]["at"] == created


def test_backfill_links_spools_in_order(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    line = _line(conn, _order(conn), _product(conn), 2)
    ids = [conn.execute("INSERT INTO spool(uid, label, order_line_id) VALUES (?, ?, ?)",
                        (_rec(conn, "spool"), label, line)).lastrowid for label in ("1", "2")]
    loose = conn.execute("INSERT INTO spool(uid, label) VALUES (?, '3')", (_rec(conn, "spool"),)).lastrowid
    conn.commit()
    inv_db.migrate(conn)
    seqs = [conn.execute("SELECT u.seq FROM spool s JOIN unit u ON u.id = s.unit_id WHERE s.id=?",
                         (i,)).fetchone()[0] for i in ids]
    assert seqs == [1, 2]
    assert conn.execute("SELECT unit_id FROM spool WHERE id=?", (loose,)).fetchone()[0] is None


def test_duplicate_order_numbers_block_migration(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    vendor = _org(conn)
    _order(conn, "EX-1001", vendor=vendor, label="a")
    _order(conn, "EX-1001", vendor=vendor, label="b")
    conn.commit()
    with pytest.raises(inv_db.InvDbError, match="EX-1001"):
        inv_db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM purchase_order").fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_same_number_other_vendor_or_no_vendor_is_allowed(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    _order(conn, "EX-1", vendor=_org(conn, "A"), label="a")
    _order(conn, "EX-1", vendor=_org(conn, "B"), label="b")
    _order(conn, "EX-1", label="c")
    _order(conn, "EX-1", label="d")
    conn.commit()
    assert inv_db.migrate(conn) == 5


def test_new_enums_accepted():
    conn = inv_db.connect()
    inv_db.write(conn, "product", "insert", {"kind": "goods", "name": "Widget"})
    oid = inv_db.write(conn, "purchase_order", "insert", {"label": "o", "source": "email"})
    pid = inv_db.write(conn, "product", "insert", {"kind": "goods", "name": "Gadget"})
    inv_db.write(conn, "order_line", "insert", {"order_id": oid, "product_id": pid, "source": "receipt"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "purchase_order", "insert", {"label": "p", "source": "carrier"})


def _fresh_unit(conn):
    p = inv_db.write(conn, "product", "insert", {"kind": "goods", "name": "Widget"})
    o = inv_db.write(conn, "purchase_order", "insert", {"label": "o1"})
    line = inv_db.write(conn, "order_line", "insert", {"order_id": o, "product_id": p, "qty": 1})
    return line, inv_db.write(conn, "unit", "insert", {"order_line_id": line, "seq": 1, "product_id": p})


def test_unit_seq_unique():
    conn = inv_db.connect()
    line, _ = _fresh_unit(conn)
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "unit", "insert", {"order_line_id": line, "seq": 1})
    inv_db.write(conn, "unit", "insert", {"order_line_id": line, "seq": 2})


def test_unit_event_rejects_unknown_status_and_source():
    conn = inv_db.connect()
    _, unit = _fresh_unit(conn)
    base = {"unit_id": unit, "at": "2026-11-01T10:00:00", "status": "SHIPPED", "source": "email"}
    inv_db.write(conn, "unit_event", "insert", base)
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "unit_event", "insert", {**base, "status": "LOST_AT_SEA"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "unit_event", "insert", {**base, "source": "rfid"})


def test_undo_unit_event():
    conn = inv_db.connect()
    _, unit = _fresh_unit(conn)
    eid = inv_db.write(conn, "unit_event", "insert",
                       {"unit_id": unit, "at": "2026-11-01T10:00:00", "status": "SHIPPED", "source": "chat"})
    uid = conn.execute("SELECT uid FROM unit_event WHERE id=?", (eid,)).fetchone()[0]
    conn.commit()
    assert inv_db.undo(conn)["table_name"] == "unit_event"
    assert conn.execute("SELECT count(*) FROM unit_event").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM record WHERE uid=?", (uid,)).fetchone()[0] == 0


def test_intake_tables_are_writable():
    conn = inv_db.connect()
    inv_db.write(conn, "intake_seen", "insert", {"event_id": "email:box:1", "outcome": "recorded"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "intake_seen", "insert", {"event_id": "email:box:1", "outcome": "skipped"})
    inv_db.write(conn, "intake_pending", "insert", {"event_id": "email:box:2", "held_status": "CANCELLED"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "intake_pending", "insert", {"event_id": "email:box:3", "held_status": "LOST"})


def test_logistics_db_path(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "logi"))
    assert inv_db.logistics_db_path() is None
    (tmp_path / "logi").mkdir()
    (tmp_path / "logi" / "logistics.db").write_bytes(b"")
    assert inv_db.logistics_db_path() == tmp_path / "logi" / "logistics.db"


REBUILT = {"org": "SELECT count(*) FROM org", "product": "SELECT count(*) FROM product",
           "purchase_order": "SELECT count(*) FROM purchase_order", "order_line": "SELECT count(*) FROM order_line",
           "spool": "SELECT count(*) FROM spool"}
VIEWS = {"v_job_cost": "SELECT * FROM v_job_cost", "v_filament_cost": "SELECT * FROM v_filament_cost",
         "v_filament_on_hand": "SELECT * FROM v_filament_on_hand", "v_spool_cost": "SELECT * FROM v_spool_cost",
         "v_spool_remaining": "SELECT * FROM v_spool_remaining", "v_stock_on_hand": "SELECT * FROM v_stock_on_hand"}


def test_rebuild_keeps_rows_indexes_and_views(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    vendor = _org(conn)
    product = _product(conn)
    line = _line(conn, _order(conn, "EX-1", vendor=vendor), product, 2)
    _line(conn, _order(conn, "EX-2", vendor=vendor), product, 1)
    conn.execute("INSERT INTO spool(uid, label, order_line_id) VALUES (?, '1', ?)", (_rec(conn, "spool"), line))
    conn.commit()
    before = {name: conn.execute(sql).fetchone()[0] for name, sql in REBUILT.items()}
    assert before == {"org": 1, "product": 1, "purchase_order": 2, "order_line": 2, "spool": 1}
    inv_db.migrate(conn)
    assert {name: conn.execute(sql).fetchone()[0] for name, sql in REBUILT.items()} == before
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('index', 'view')")}
    assert {"idx_order_line_order", "ux_order_vendor_number"} <= names
    assert set(VIEWS) <= names
    for sql in VIEWS.values():
        conn.execute(sql).fetchall()  # each view still compiles against the rebuilt tables


def test_backfill_keeps_a_t_date_received_on(tmp_path):
    conn = _v3_db(tmp_path / "old.db")
    line = _line(conn, _order(conn, received_on="2026-11-03T10:00:00"), _product(conn), 1)
    conn.commit()
    inv_db.migrate(conn)
    event = _events(conn, _units(conn, line)[0]["id"])[0]
    assert (event["status"], event["at"]) == ("RECEIVED", "2026-11-03T10:00:00")


def test_migration_raise_messages_are_literals():
    # SQLite before 3.47 (CI's) accepts only a string literal as a RAISE message.
    import re
    for path in sorted(inv_db.MIGRATIONS_DIR.glob("*.sql")):
        for call in re.findall(r"RAISE\s*\(([^;]*?)\)\s*;", path.read_text(), flags=re.S):
            assert re.fullmatch(r"\s*\w+\s*,\s*'[^']*'\s*", call), f"{path.name}: RAISE({call})"

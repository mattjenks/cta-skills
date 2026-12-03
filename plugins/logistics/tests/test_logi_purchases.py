import csv
import json
import sqlite3

import pytest

import logi
import logi_db
from datetime import datetime, timedelta


def _v1_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript((logi_db.MIGRATIONS_DIR / "001-initial.sql").read_text() + "\nPRAGMA user_version = 1;")
    return conn


def _insert(conn, table, uid, **cols):
    """Insert through logi_db's own statement builder (names double-quoted, values bound)."""
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
    names = ["uid", *cols]
    conn.execute(logi_db._insert_sql(table, names), [uid, *cols.values()])


def test_migration_keeps_rows(tmp_path):
    conn = _v1_db(tmp_path / "old.db")
    _insert(conn, "shipment", "u1", direction="in", carrier="ups", tracking_number="1Z999AA10123456784",
            store="Example Store")
    _insert(conn, "shipment", "u2", direction="out", carrier="usps", tracking_number="9400111899223197428490")
    conn.execute("UPDATE shipment SET id=7 WHERE uid='u2'")
    _insert(conn, "shipment_event", "e1", shipment_id=1, at="2026-11-29T08:00:00", status="in_transit")
    _insert(conn, "shipment_event", "e2", shipment_id=7, at="2026-11-29T09:00:00", status="delivered")
    conn.commit()
    before = [tuple(r) for r in conn.execute("SELECT id, uid, tracking_number FROM shipment ORDER BY id")]
    events = [tuple(r) for r in conn.execute("SELECT id, uid, shipment_id FROM shipment_event ORDER BY id")]
    assert logi_db.migrate(conn) == 2
    after = [tuple(r) for r in conn.execute("SELECT id, uid, tracking_number FROM shipment ORDER BY id")]
    assert after == before
    assert [tuple(r) for r in conn.execute("SELECT id, uid, shipment_id FROM shipment_event ORDER BY id")] == events
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='idx_shipment_event_shipment_at'").fetchone()


def _row(**extra):
    row = {"direction": "in", "carrier": "other", "store": "Example Store", "order_number": "EX-1001"}
    row.update(extra)
    return row


def test_null_number_rows_unique_by_package():
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    with pytest.raises(logi_db.LogiError, match="UNIQUE"):
        logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    logi_db.write(conn, "shipment", "insert", _row(package_index=2, package_count=2))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO record(uid, table_name) VALUES ('x', 'shipment')")
        conn.execute("INSERT INTO shipment(uid, direction, carrier, store, order_number, package_index) "
                     "VALUES ('x', 'in', 'other', 'Example Store', 'EX-1001', 1)")


def test_numbered_rows_still_unique_by_carrier_number():
    conn = logi_db.connect()
    row = _row(tracking_number="1Z999AA10123456784", carrier="ups")
    logi_db.write(conn, "shipment", "insert", row)
    with pytest.raises(logi_db.LogiError):
        logi_db.write(conn, "shipment", "insert", row)


def test_monitor_row_without_number():
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (rid,)).fetchone()
    assert logi._url(row) is None
    out = logi._monitor_row(row, datetime(2026, 11, 30, 12), timedelta(days=7))
    assert out["url"] is None and out["tracking_number"] is None
    assert out["package"] == "1 of 2" and out["direction"] == "in"


def test_monitor_row_with_number_has_no_package():
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _row(carrier="ups", tracking_number="1Z999AA10123456784"))
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (rid,)).fetchone()
    out = logi._monitor_row(row, datetime(2026, 11, 30, 12), timedelta(days=7))
    assert out["package"] is None and out["tracking_number"] == "1Z999AA10123456784"


def test_exception_kind_check():
    conn = logi_db.connect()
    with pytest.raises(logi_db.LogiError):
        logi_db.write(conn, "shipment", "insert", _row(package_index=1, exception_kind="gone"))
    logi_db.write(conn, "shipment", "insert", _row(package_index=1, exception_kind="delayed"))


def _null_number_shipment():
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    conn.commit()
    conn.close()


def test_show_without_number(capsys):
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    uid = conn.execute("SELECT uid FROM shipment WHERE id=?", (rid,)).fetchone()["uid"]
    conn.commit()
    assert logi.main(["shipment", "show", uid]) == 0
    assert '"url": null' in capsys.readouterr().out


def test_brief_without_number():
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2))
    row = conn.execute("SELECT * FROM shipment WHERE id=?", (rid,)).fetchone()
    assert logi._brief(row)["tracking_number"] is None


def test_reconcile_lists_shipment_without_number(capsys):
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "insert", _row(package_index=1, package_count=2, status="delivered"))
    conn.commit()
    conn.close()
    assert logi.main(["reconcile"]) == 0  # no inventory database here, so only delivered_not_received is filled
    out = json.loads(capsys.readouterr().out)
    assert [r["tracking_number"] for r in out["delivered_not_received"]] == [None]
    assert out["delivered_not_received"][0]["order_number"] == "EX-1001"


def test_export_with_shipment_without_number(capsys, tmp_path):
    _null_number_shipment()
    folder = tmp_path / "out"
    assert logi.main(["export", "--csv", str(folder)]) == 0
    assert json.loads(capsys.readouterr().out)["exported"]["shipment"] == 1
    with open(folder / "shipment.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1 and rows[0]["tracking_number"] == "" and rows[0]["order_number"] == "EX-1001"

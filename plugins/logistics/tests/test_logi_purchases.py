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
    assert logi_db.migrate(conn) == 3
    after = [tuple(r) for r in conn.execute("SELECT id, uid, tracking_number FROM shipment ORDER BY id")]
    assert after == before
    dest = {r["uid"]: (r["destination_city"], r["destination_state"])
            for r in conn.execute("SELECT uid, destination_city, destination_state FROM shipment")}
    assert dest == {"u1": (None, None), "u2": (None, None)}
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


def _event_file(tmp_path, name="ev.json", **over):
    doc = {"schema": "cta.purchase.event", "version": 1, "id": "email:alex:m1", "channel": "email",
           "at": "2026-11-29T08:00:00", "kind": "status", "store": "Example Store", "order_number": "EX-1001",
           "status": "SHIPPED", "shipment": {"carrier": "fedex", "package_index": 1, "package_count": 2}}
    doc.update(over)
    path = tmp_path / name
    path.write_text(json.dumps(doc))
    return str(path)


def _intake(capsys, path, *extra):
    code = logi.main(["intake", "--file", path, *extra])
    out = capsys.readouterr()
    return code, (json.loads(out.out) if out.out else None)


def _shipments():
    conn = logi_db.connect()
    rows = conn.execute("SELECT * FROM shipment ORDER BY id").fetchall()
    conn.close()
    return rows


def test_intake_creates_numberless_shipment(capsys, tmp_path):
    code, out = _intake(capsys, _event_file(tmp_path))
    assert code == 0 and out["event"] == "email:alex:m1"
    assert out["shipment"]["created"] is True and out["shipment"]["tracking_number"] is None
    row, = _shipments()
    assert (row["status"], row["package_count"], row["package_index"], row["carrier"]) == ("pre_transit", 2, 1, "fedex")
    conn = logi_db.connect()
    assert conn.execute("SELECT source FROM shipment_event").fetchone()["source"] == "email"


def test_intake_fills_number_later(capsys, tmp_path):
    _, first = _intake(capsys, _event_file(tmp_path))
    ship = {"carrier": "ups", "tracking_number": "1Z999AA10123456784", "package_index": 1, "package_count": 2}
    code, second = _intake(capsys, _event_file(tmp_path, "b.json", id="email:alex:m2", status="IN_TRANSIT",
                                               at="2026-11-29T09:00:00", shipment=ship))
    assert code == 0 and second["shipment"]["uid"] == first["shipment"]["uid"]
    assert second["shipment"]["created"] is False and second["shipment"]["applied"] is True
    row, = _shipments()
    assert (row["tracking_number"], row["carrier"], row["status"]) == ("1Z999AA10123456784", "ups", "in_transit")


def test_intake_delayed_sets_exception(capsys, tmp_path):
    _intake(capsys, _event_file(tmp_path, status="DELAYED"))
    row, = _shipments()
    assert (row["status"], row["exception_kind"]) == ("exception", "delayed")


def test_intake_unshipped_status_writes_nothing(capsys, tmp_path):
    code, out = _intake(capsys, _event_file(tmp_path, "c.json", status="ORDERED"))
    assert code == 0 and out["shipment"] is None and _shipments() == []


def test_intake_unknown_carrier_is_other(capsys, tmp_path):
    ship = {"carrier": "Example Freight", "tracking_number": "EXF123456", "package_index": 1}
    code, out = _intake(capsys, _event_file(tmp_path, shipment=ship))
    assert code == 0 and out["shipment"]["carrier"] == "other"
    assert _shipments()[0]["carrier"] == "other"


def test_intake_rejects_bad_file(capsys, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    code, _ = _intake(capsys, str(bad))
    assert code == 2 and _shipments() == []


def test_intake_refuses_chat_channel(capsys, tmp_path):
    code, _ = _intake(capsys, _event_file(tmp_path, id="chat:alex:m1", channel="chat"))
    assert code == 2 and _shipments() == []


def test_intake_refuses_photo_channel(capsys, tmp_path):
    path = _event_file(tmp_path, id="photo:alex:p1", channel="photo", kind="receipt", in_store=True,
                       lines=[{"name": "Widget", "qty": 1}])
    code, _ = _intake(capsys, path)
    assert code == 2 and _shipments() == []


def test_intake_accepts_email_event_with_tags(capsys, tmp_path):
    code, _ = _intake(capsys, _event_file(tmp_path, tags=["business"]))
    assert code == 0 and len(_shipments()) == 1


def test_intake_dry_run_writes_nothing(capsys, tmp_path):
    code, out = _intake(capsys, _event_file(tmp_path), "--dry-run")
    assert code == 0 and out["shipment"]["created"] is True and _shipments() == []


def test_intake_same_event_twice_skipped(capsys, tmp_path):
    path = _event_file(tmp_path)
    _, first = _intake(capsys, path)
    code, second = _intake(capsys, path)
    assert code == 0 and second["shipment"]["uid"] == first["shipment"]["uid"]
    assert second["shipment"]["applied"] is False and second["shipment"]["seen"] is True
    assert second["shipment"]["created"] is False
    assert len(_shipments()) == 1
    conn = logi_db.connect()
    assert conn.execute("SELECT COUNT(*) FROM shipment_event WHERE source_ref='email:alex:m1'").fetchone()[0] == 1


def test_events_dir_command_prints_and_creates_folder(capsys, tmp_path):
    folder = tmp_path / "purchases-events"
    assert not folder.exists()
    code = logi.main(["events-dir"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out == {"events_dir": str(folder), "tags": ["personal", "business", "3d-printing", "household"]}
    assert folder.is_dir() and (folder.stat().st_mode & 0o777) == 0o700
    assert logi.main(["events-dir"]) == 0  # an existing folder is fine


def test_events_dir_command_follows_configured_dir(capsys, tmp_path, monkeypatch):
    monkeypatch.delenv("CTA_PURCHASES_DIR")
    cfg = tmp_path / "cfg.toml"
    cfg.write_text('[purchases]\ndir = "' + str(tmp_path / "chosen") + '"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert logi.main(["events-dir"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "events_dir": str(tmp_path / "chosen"), "tags": ["personal", "business", "3d-printing", "household"]}


def test_event_add_clears_stale_exception_kind(capsys):
    logi.main(["track", "add", "1Z999AA10123456784", "--carrier", "ups"])
    capsys.readouterr()
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "update", {"status": "exception", "exception_kind": "delayed"}, 1)
    conn.commit()
    conn.close()
    assert logi.main(["event", "add", "1Z999AA10123456784", "--status", "in_transit", "--source", "hand",
                      "--at", "2026-12-02T08:00:00"]) == 0
    capsys.readouterr()
    row, = _shipments()
    assert (row["status"], row["exception_kind"]) == ("in_transit", None)


def test_event_add_exception_without_kind_drops_old_kind(capsys):
    logi.main(["track", "add", "1Z999AA10123456784", "--carrier", "ups"])
    capsys.readouterr()
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "update", {"status": "exception", "exception_kind": "lost",
                                               "last_event_at": "2026-12-01T08:00:00"}, 1)
    conn.commit()
    conn.close()
    assert logi.main(["event", "add", "1Z999AA10123456784", "--status", "exception", "--source", "hand",
                      "--at", "2026-12-02T08:00:00"]) == 0
    capsys.readouterr()
    row, = _shipments()
    assert (row["status"], row["exception_kind"]) == ("exception", None)

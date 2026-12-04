import stat
from pathlib import Path

import pytest

import logi_db

TABLES = {"record", "change_log", "shipment", "shipment_event", "mail_seen", "quote"}


def _tables(conn):
    return {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _shipment(**extra):
    row = {"direction": "in", "carrier": "ups", "tracking_number": "1Z999AA10123456784"}
    row.update(extra)
    return row


def test_dir_from_env(tmp_path):
    assert logi_db.logistics_dir() == tmp_path / "logistics"
    assert logi_db.db_path() == tmp_path / "logistics" / "logistics.db"


def test_dir_from_config_rejects_relative_and_dotdot(tmp_path, monkeypatch):
    monkeypatch.delenv("CTA_LOGISTICS_DIR")
    default = Path.home() / ".local/share/cta/logistics"
    cfg = tmp_path / "config.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    good = tmp_path / "chosen"
    cfg.write_text(f'[logistics]\ndir = "{good}"\n')
    assert logi_db.logistics_dir() == good
    cfg.write_text('[logistics]\ndir = "relative/path"\n')
    assert logi_db.logistics_dir() == default
    cfg.write_text(f'[logistics]\ndir = "{tmp_path}/a/../b"\n')
    assert logi_db.logistics_dir() == default


def test_connect_migrates_to_version_3():
    conn = logi_db.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert TABLES <= _tables(conn)
    cols = {r["name"] for r in conn.execute("SELECT name FROM pragma_table_info('shipment')")}
    assert {"destination_city", "destination_state"} <= cols


def test_destination_is_null_then_written():
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _shipment())
    row = conn.execute("SELECT destination_city, destination_state FROM shipment WHERE id=?", (rid,)).fetchone()
    assert tuple(row) == (None, None)
    logi_db.write(conn, "shipment", "update", {"destination_city": "Springfield", "destination_state": "IL"}, rid)
    row = conn.execute("SELECT destination_city, destination_state FROM shipment WHERE id=?", (rid,)).fetchone()
    assert tuple(row) == ("Springfield", "IL")


def test_unique_carrier_number():
    conn = logi_db.connect()
    logi_db.write(conn, "shipment", "insert", _shipment())
    with pytest.raises(logi_db.LogiError):
        logi_db.write(conn, "shipment", "insert", _shipment())


def test_bad_status_rejected():
    conn = logi_db.connect()
    with pytest.raises(logi_db.LogiError):
        logi_db.write(conn, "shipment", "insert", _shipment(status="lost"))


def test_write_then_undo_restores():
    conn = logi_db.connect()
    rid = logi_db.write(conn, "shipment", "insert", _shipment())
    logi_db.write(conn, "shipment", "update", {"status": "in_transit"}, rid)
    assert conn.execute("SELECT status FROM shipment WHERE id=?", (rid,)).fetchone()[0] == "in_transit"
    logi_db.undo(conn)
    assert conn.execute("SELECT status FROM shipment WHERE id=?", (rid,)).fetchone()[0] == "unknown"
    logi_db.undo(conn)
    assert conn.execute("SELECT COUNT(*) FROM shipment").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM record").fetchone()[0] == 0


def test_inventory_db_path_none_when_missing(tmp_path):
    assert logi_db.inventory_db_path() is None
    (tmp_path / "inventory").mkdir()
    (tmp_path / "inventory" / "inventory.db").write_bytes(b"")
    assert logi_db.inventory_db_path() == tmp_path / "inventory" / "inventory.db"


def test_folder_mode_0700(tmp_path):
    logi_db.connect()
    mode = stat.S_IMODE((tmp_path / "logistics").stat().st_mode)
    assert mode == 0o700

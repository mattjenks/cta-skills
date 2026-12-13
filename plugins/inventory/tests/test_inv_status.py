"""`inv.py status` buckets, the receipt window and the digest collector envelope."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

import inv
import inv_db
import inv_intake
import purchase_event

LOGI_DB_SCRIPT = Path(__file__).resolve().parents[2] / "logistics" / "scripts" / "logi_db.py"
NOW = "2026-11-25T12:00:00"


@pytest.fixture
def logi(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("logi_db_for_status_tests", LOGI_DB_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "logistics"))
    conn = mod.connect(tmp_path / "logistics" / "logistics.db")

    class Helper:
        def add(self, **values):
            row = {"direction": "in", "carrier": "other", "store": "Example Store", "order_number": "EX-1001",
                   "package_index": 1, "status": "in_transit", "last_event_at": "2026-11-24T09:00:00"}
            row.update(values)
            mod.write(conn, "shipment", "insert", row)
            conn.commit()
            return conn.execute("SELECT uid FROM shipment ORDER BY id DESC LIMIT 1").fetchone()[0]

    return Helper()


@pytest.fixture
def db():
    conn = inv_db.connect()
    yield conn
    conn.close()


def run(capsys, *args):
    code = inv.main(list(args))
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out else None), captured.err


def _order(db, qty=1, name="Widget, blue", store="Example Store", number="EX-1001", event_id="email:box:1"):
    event = {"schema": "cta.purchase.event", "version": 1, "id": event_id, "channel": "email",
             "at": "2026-11-20T10:00:00", "kind": "order", "store": store, "order_number": number,
             "lines": [{"name": name, "qty": qty, "unit_price": "$12.00"}]}
    inv_intake.apply_event(db, purchase_event.validate(event), None)
    db.commit()


def _units(db):
    return db.execute("SELECT id, uid FROM unit ORDER BY id").fetchall()


def _link(db, unit_id, uid, role="inbound"):
    inv_db.write(db, "unit_shipment", "insert", {"unit_id": unit_id, "shipment_uid": uid, "role": role})
    db.commit()


def _event(db, unit_id, status, at):
    inv_db.write(db, "unit_event", "insert", {"unit_id": unit_id, "at": at, "status": status, "source": "chat"})
    db.commit()


def _resolve(out):
    """The to_resolve rows that are pending rows (the untagged lines are listed alongside)."""
    return [r for r in out["to_resolve"] if r["reason"] != "untagged"]


def _status(capsys, *args):
    code, out, err = run(capsys, "status", "--now", NOW, *args)
    assert code == 0, err
    return out


def _delivered_hours_ago(db, logi, hours):
    _order(db)
    stamp = f"2026-11-25T{12 - hours:02d}:00:00" if hours <= 12 else None
    if stamp is None:
        day, hour = divmod(12 - hours, 24)
        stamp = f"2026-11-{25 + day:02d}T{hour:02d}:00:00"
    uid = logi.add(status="delivered", delivered_at=stamp, last_event_at=stamp)
    _link(db, _units(db)[0]["id"], uid)


def test_buckets_by_status(db, logi, capsys):
    _order(db, qty=1, name="A", number="EX-1001", event_id="email:box:1")
    _order(db, qty=1, name="B", number="EX-1002", event_id="email:box:2")
    _order(db, qty=1, name="C", number="EX-1003", event_id="email:box:3")
    _order(db, qty=1, name="D", number="EX-1004", event_id="email:box:4")
    units = _units(db)
    _link(db, units[1]["id"], logi.add(order_number="EX-1002", status="out_for_delivery"))
    _link(db, units[2]["id"], logi.add(order_number="EX-1003", status="exception", exception_kind="delayed"))
    _event(db, units[3]["id"], "RECEIVED", "2026-11-25T06:00:00")
    out = _status(capsys)
    assert [r["item"] for r in out["ordered"]] == ["A"]
    assert [r["status"] for r in out["to_me"]] == ["OUT_FOR_DELIVERY"]
    assert out["to_me"][0]["schema_org"] == "OrderInTransit"
    assert [r["status"] for r in out["exceptions"]] == ["DELAYED"]
    assert [r["item"] for r in out["received_recent"]] == ["D"]
    assert out["delivered"] == [] and out["not_received"] == [] and _resolve(out) == []
    row = out["ordered"][0]
    assert row["store"] == "Example Store" and row["order_number"] == "EX-1001" and row["qty"] == 1
    assert row["units"] == [units[0]["uid"]]


def test_window_default_48(db, logi, capsys):
    _delivered_hours_ago(db, logi, 47)
    out = _status(capsys)
    assert out["window_hours"] == 48.0
    assert len(out["delivered"]) == 1 and out["not_received"] == []
    assert out["delivered"][0]["age_hours"] == 47.0


def test_window_default_48_past(db, logi, capsys):
    _delivered_hours_ago(db, logi, 49)
    out = _status(capsys)
    assert len(out["not_received"]) == 1 and out["delivered"] == []


def test_window_from_config(db, logi, capsys, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text("[inventory]\nreceipt_window_hours = 24\n")
    monkeypatch.setenv("CTA_CONFIG", str(config))
    _delivered_hours_ago(db, logi, 30)
    out = _status(capsys)
    assert out["window_hours"] == 24.0
    assert len(out["not_received"]) == 1


@pytest.mark.parametrize("text", ["receipt_window_hours = 0", "receipt_window_hours = -5",
                                  'receipt_window_hours = "soon"', "receipt_window_hours = true"])
def test_window_bad_config_falls_back(text, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text("[inventory]\n" + text + "\n")
    monkeypatch.setenv("CTA_CONFIG", str(config))
    assert inv_db.receipt_window_hours() == 48.0


def test_grouping_counts_units(db, logi, capsys):
    _order(db, qty=4)
    uid = logi.add(status="in_transit")
    for unit in _units(db):
        _link(db, unit["id"], uid)
    out = _status(capsys)
    assert len(out["to_me"]) == 1
    assert out["to_me"][0]["qty"] == 4 and len(out["to_me"][0]["units"]) == 4
    assert out["to_me"][0]["shipment_uid"] == uid


def test_partly_linked_line_shows_once_at_its_latest_status(db, logi, capsys):
    # The shipping email linked one unit of a 30-unit line; the line is in transit, not also ordered.
    _order(db, qty=30)
    uid = logi.add(status="in_transit")
    _link(db, _units(db)[0]["id"], uid)
    out = _status(capsys)
    assert out["ordered"] == []
    assert len(out["to_me"]) == 1 and out["to_me"][0]["qty"] == 30 and out["to_me"][0]["shipment_uid"] == uid


def test_line_with_nothing_shipped_stays_ordered(db, logi, capsys):
    _order(db, qty=3)
    out = _status(capsys)
    assert len(out["ordered"]) == 1 and out["ordered"][0]["qty"] == 3 and out["to_me"] == []


def test_ordered_units_of_another_line_are_not_folded(db, logi, capsys):
    _order(db, qty=1)
    _order(db, qty=2, name="Gadget, red", number="EX-2002", event_id="email:box:2")
    uid = logi.add(status="in_transit")
    _link(db, _units(db)[0]["id"], uid)
    out = _status(capsys)
    assert [r["qty"] for r in out["ordered"]] == [2] and [r["qty"] for r in out["to_me"]] == [1]


def test_ordered_units_fold_into_the_newest_later_group(db, logi, capsys):
    _order(db, qty=3)
    units = _units(db)
    old = logi.add(status="in_transit", last_event_at="2026-11-23T09:00:00", package_index=1)
    new = logi.add(status="out_for_delivery", last_event_at="2026-11-25T09:00:00", package_index=2)
    _link(db, units[0]["id"], old)
    _link(db, units[1]["id"], new)
    out = _status(capsys)
    rows = {r["shipment_uid"]: r["qty"] for r in out["to_me"]}
    assert out["ordered"] == [] and rows == {old: 1, new: 2}


def test_collector_envelope_keys(db, logi, capsys):
    _order(db, qty=2)
    uid = logi.add(status="in_transit")
    _link(db, _units(db)[0]["id"], uid)
    out = _status(capsys, "--collector")
    assert out["schema"] == "cta.inventory.status" and out["version"] == 1 and out["ok"] is True
    assert out["errors"] == [] and out["logistics"] is True
    assert out["now"] == NOW and out["window_hours"] == 48.0
    assert out["shipment_uids"] == [uid]
    assert "received_recent" not in out
    for name in ("ordered", "to_me", "delivered", "not_received", "exceptions", "to_resolve"):
        assert name in out


def test_collector_without_logistics(db, capsys):
    _order(db)
    out = _status(capsys, "--collector")
    assert out["logistics"] is False and out["ok"] is True
    assert out["errors"] and "logistics" in out["errors"][0]
    assert len(out["ordered"]) == 1


def test_store_filter(db, capsys):
    _order(db, store="Example Store", number="EX-1001", event_id="email:box:1")
    _order(db, store="Other Shop", number="EX-2002", event_id="email:box:2")
    assert len(_status(capsys)["ordered"]) == 2
    order_id = db.execute("SELECT id FROM purchase_order WHERE order_number='EX-1001'").fetchone()[0]
    inv_db.write(db, "intake_pending", "insert", {"event_id": "email:box:8", "name": "Kept", "qty": 1,
                                                 "reason": "no_match", "order_id": order_id})
    inv_db.write(db, "intake_pending", "insert", {"event_id": "email:box:9", "name": "Dropped", "qty": 1,
                                                 "reason": "no_match"})
    db.commit()
    assert len(_resolve(_status(capsys))) == 2
    out = _status(capsys, "--store", "EXAMPLE STORE")
    assert [r["store"] for r in out["ordered"]] == ["Example Store"]
    assert [r["item"] for r in _resolve(out)] == ["Kept"]


def test_inbound_returned_shows_as_exception(db, logi, capsys):
    _order(db, qty=2)
    units = _units(db)
    _link(db, units[0]["id"], logi.add(status="returned"))
    _event(db, units[1]["id"], "RETURNED", "2026-11-24T08:00:00")
    out = _status(capsys)
    assert [r["status"] for r in out["exceptions"]] == ["RETURNED"]
    assert out["exceptions"][0]["units"] == [units[0]["uid"]]


def test_return_shipment_and_cancelled_in_no_bucket(db, logi, capsys):
    _order(db, qty=2)
    units = _units(db)
    _link(db, units[0]["id"], logi.add(direction="return", status="delivered"), "return")
    _event(db, units[1]["id"], "CANCELLED", "2026-11-24T08:00:00")
    out = _status(capsys)
    for name in ("ordered", "to_me", "delivered", "not_received", "exceptions", "received_recent"):
        assert out[name] == []


def test_to_resolve_lists_open_pending(db, capsys):
    _order(db)
    inv_db.write(db, "intake_pending", "insert", {"event_id": "email:box:9", "name": "Gadget", "qty": 1,
                                                 "reason": "no_match"})
    db.commit()
    out = _status(capsys)
    assert [r["item"] for r in _resolve(out)] == ["Gadget"]
    assert _resolve(out)[0]["reason"] == "no_match"


def test_collector_unreadable_logistics_db(db, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "bad-logistics"
    folder.mkdir()
    sqlite3.connect(folder / "logistics.db").close()  # a database with no shipment table
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(folder))
    _order(db)
    out = _status(capsys, "--collector")
    assert out["logistics"] is False and out["ok"] is True
    assert out["errors"] and "unreadable" in out["errors"][0]
    assert len(out["ordered"]) == 1


def test_kindless_exception_maps_to_delayed():
    from inv_lifecycle import mapped_status
    for kind in (None, "mystery"):
        assert mapped_status({"status": "exception", "exception_kind": kind}) == "DELAYED"
    assert mapped_status({"status": "exception", "exception_kind": "lost"}) == "LOST"


def test_kindless_exception_lands_in_exceptions(db, logi, capsys):
    _order(db)
    _link(db, _units(db)[0]["id"], logi.add(status="exception", exception_kind=None))
    out = _status(capsys)
    assert [r["status"] for r in out["exceptions"]] == ["DELAYED"]
    assert out["ordered"] == []

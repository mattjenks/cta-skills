"""inv.py intake: matching order lines by words and open lines, and finding the shipment by every key."""
import importlib.util
import json
from pathlib import Path

import pytest

import inv_db
import inv_intake

LOGI_DB_SCRIPT = Path(__file__).resolve().parents[2] / "logistics" / "scripts" / "logi_db.py"
LABEL = "example-store-EX-2001"
FOUR_LINES = [{"name": "Example Desk Lamp", "qty": 1}, {"name": "Example Cable Organizer Set", "qty": 1},
              {"name": "Example Wall Hook Rail", "qty": 1},
              {"name": "Example Air Purifier with HEPA, 500 sq ft, White", "qty": 1}]


def _event(**over):
    base = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:1", "channel": "email",
            "at": "2026-11-20T10:00:00", "kind": "order", "store": "Example Store", "order_number": "EX-2001",
            "lines": FOUR_LINES}
    base.update(over)
    return base


def _status(n, status, **over):
    base = {"kind": "status", "id": f"email:box:{n}", "status": status, "lines": None, "totals": None}
    base.update(over)
    return _event(**base)


@pytest.fixture
def logi(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("logi_db_for_match_tests", LOGI_DB_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    folder = tmp_path / "logistics"
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(folder))
    conn = mod.connect(folder / "logistics.db")

    class Made:
        def add(self, **values):
            row = {"direction": "in", "carrier": "other", "store": "Example Store", "order_number": "EX-2001",
                   "package_index": 1}
            row.update(values)
            mod.write(conn, "shipment", "insert", row)
            conn.commit()
            return conn.execute("SELECT uid, id FROM shipment ORDER BY id DESC LIMIT 1").fetchone()

        def event(self, ship, source_ref):
            mod.write(conn, "shipment_event", "insert", {"shipment_id": ship["id"], "at": "2026-11-21T09:00:00",
                                                         "status": "in_transit", "source": "email",
                                                         "source_ref": source_ref})
            conn.commit()

    return Made()


@pytest.fixture
def db():
    conn = inv_db.connect()
    yield conn
    conn.close()


def intake(db, event):
    logi = inv_intake._logistics_conn()
    try:
        return inv_intake.apply_event(db, inv_intake.purchase_event.validate(event), logi)
    finally:
        if logi is not None:
            logi.close()


def _links(db):
    return db.execute("SELECT l.id AS line_id, s.shipment_uid FROM unit_shipment s JOIN unit u ON u.id = s.unit_id "
                      "JOIN order_line l ON l.id = u.order_line_id ORDER BY s.id").fetchall()


def _pending(db):
    return [dict(r) for r in db.execute("SELECT * FROM intake_pending ORDER BY id")]


def _line_ids(db):
    return [r[0] for r in db.execute("SELECT id FROM order_line ORDER BY id")]


def _receive(db, line_ids):
    for line_id in line_ids:
        for unit in db.execute("SELECT id FROM unit WHERE order_line_id=?", (line_id,)).fetchall():
            inv_db.write(db, "unit_event", "insert", {"unit_id": unit["id"], "at": "2026-11-22T10:00:00",
                                                      "status": "RECEIVED", "source": "hand"})


def _four_lines_three_received(db):
    intake(db, _event())
    lines = _line_ids(db)
    _receive(db, lines[:3])
    return lines


def test_delivered_line_name_links_shipment(db, logi):
    lines = _four_lines_three_received(db)
    ship = logi.add(status="delivered", delivered_at="2026-11-23T10:00:00", last_event_at="2026-11-23T10:00:00")
    event = _status(2, "DELIVERED", lines=[{"name": "Example - Air Purifier with HEP...", "qty": 1}])
    result = intake(db, event)
    assert [(r["line_id"], r["shipment_uid"]) for r in _links(db)] == [(lines[3], ship["uid"])]
    unit_id = db.execute("SELECT id FROM unit WHERE order_line_id=?", (lines[3],)).fetchone()[0]
    shipments = inv_intake.inv_lifecycle.load_shipments(inv_intake._logistics_conn())
    assert inv_intake.inv_lifecycle.unit_status(db, unit_id, shipments)["status"] == "DELIVERED"
    assert result["outcome"] == "recorded"
    assert _pending(db) == []


def test_out_for_delivery_no_items_links_only_open_line(db, logi):
    lines = _four_lines_three_received(db)
    ship = logi.add()
    event = _status(2, "OUT_FOR_DELIVERY", shipment={"carrier": "other", "package_index": 1})
    intake(db, event)
    assert [(r["line_id"], r["shipment_uid"]) for r in _links(db)] == [(lines[3], ship["uid"])]
    assert _pending(db) == []


def test_shared_words_tie_stays_pending(db, logi):
    intake(db, _event(lines=[{"name": "Example PLA Basic Black", "qty": 1},
                             {"name": "Example PLA Basic White", "qty": 1}]))
    logi.add()
    result = intake(db, _status(2, "DELIVERED", lines=[{"name": "Example PLA Basic...", "qty": 1}]))
    assert result["outcome"] == "pending"
    pending = _pending(db)
    assert [p["reason"] for p in pending] == ["ambiguous"]
    assert json.loads(pending[0]["notes"])["shipment"]
    assert _links(db) == []


def test_all_received_writes_nothing(db, logi):
    intake(db, _event())
    _receive(db, _line_ids(db))
    logi.add()
    result = intake(db, _status(2, "DELIVERED", shipment={"carrier": "other", "package_index": 1,
                                                          "items": [{"name": "Example Desk Lamp", "qty": 1}]}))
    assert result["outcome"] == "skipped"
    assert _links(db) == [] and _pending(db) == []


def test_event_shipment_by_source_ref(db, logi):
    first = logi.add(package_index=1)
    logi.add(package_index=2)
    logi.event(first, "email:box:9")
    event = inv_intake.purchase_event.validate(_status(9, "DELIVERED"))
    found = inv_intake._event_shipment(inv_intake._logistics_conn(), event)
    assert found["uid"] == first["uid"]


def test_event_shipment_only_one_of_order(db, logi):
    only = logi.add()
    event = inv_intake.purchase_event.validate(_status(9, "DELIVERED"))
    found = inv_intake._event_shipment(inv_intake._logistics_conn(), event)
    assert found["uid"] == only["uid"]


def test_tracked_store_shipment_found_by_order(db, logi):
    tracked = logi.add(tracking_number="TRK100200300", carrier="other")
    found = inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, None)
    assert found["uid"] == tracked["uid"]


def test_conflicting_number_not_linked(db, logi):
    logi.add(tracking_number="TRK100200300", carrier="other")
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001",
                                     "TRK999888777", None) is None


def test_package_two_not_linked_to_package_one(db, logi):
    logi.add(package_index=1)
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, 2) is None


def test_find_shipment_two_shipments_one_open(db, logi):
    logi.add(package_index=1, status="delivered")
    open_one = logi.add(package_index=2, status="pre_transit")
    found = inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, None)
    assert found["uid"] == open_one["uid"]


def test_find_shipment_two_open_or_two_closed_is_none(db, logi):
    first = logi.add(package_index=1, status="pre_transit")
    logi.add(package_index=2, status="in_transit")
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, None) is None
    logi.event(first, "email:box:77")
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, 3) is None


def test_find_shipment_all_closed_is_none(db, logi):
    logi.add(package_index=1, status="delivered")
    logi.add(package_index=2, status="returned")
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001", None, None) is None


def test_find_shipment_open_tier_keeps_number_guard(db, logi):
    logi.add(package_index=1, status="delivered")
    logi.add(package_index=2, status="pre_transit", tracking_number="TRK100200300", carrier="other")
    assert inv_intake._find_shipment(inv_intake._logistics_conn(), "Example Store", "EX-2001",
                                     "TRK999888777", None) is None


TWO_PLA = [{"name": "Example PLA Basic Black", "qty": 1}, {"name": "Example PLA Basic White", "qty": 1}]


def test_tie_with_one_tied_line_linked_stays_ambiguous(db, logi):
    intake(db, _event(lines=TWO_PLA))
    black, white = _line_ids(db)
    ship = logi.add()
    unit = db.execute("SELECT id FROM unit WHERE order_line_id=?", (white,)).fetchone()[0]
    inv_db.write(db, "unit_shipment", "insert", {"unit_id": unit, "shipment_uid": ship["uid"], "role": "inbound"})
    result = intake(db, _status(2, "DELIVERED", lines=[{"name": "Example PLA Basic...", "qty": 1}]))
    assert result["outcome"] == "pending"
    assert [p["reason"] for p in _pending(db)] == ["ambiguous"]
    assert [r["line_id"] for r in _links(db)] == [white]


def test_second_mail_on_ambiguous_line_keeps_one_row(db, logi):
    intake(db, _event(lines=TWO_PLA))
    logi.add()
    name = [{"name": "Example PLA Basic...", "qty": 1}]
    intake(db, _status(2, "SHIPPED", lines=name))
    intake(db, _status(3, "OUT_FOR_DELIVERY", lines=name))
    pending = _pending(db)
    assert len(pending) == 1 and pending[0]["reason"] == "ambiguous" and pending[0]["resolved_at"] is None
    assert json.loads(pending[0]["notes"])["shipment"]
    assert _links(db) == []


def test_receipt_unmatched_line_does_not_use_open_line(db, logi):
    intake(db, _event(lines=[{"name": "Example Desk Lamp", "qty": 1}, {"name": "Example Wall Hook Rail", "qty": 1}]))
    lamp, rail = _line_ids(db)
    _receive(db, [lamp])
    intake(db, {"schema": "cta.purchase.event", "version": 1, "id": "photo:owner:20261202T9", "channel": "photo",
                "at": "2026-11-24T10:00:00", "kind": "receipt", "store": "Example Store",
                "order_number": "EX-2001", "in_store": True, "detail": "receipt photo",
                "lines": [{"name": "Unrelated Gadget", "qty": 1}]})
    statuses = db.execute("SELECT e.status FROM unit_event e JOIN unit u ON u.id = e.unit_id "
                          "WHERE u.order_line_id=?", (rail,)).fetchall()
    assert "RECEIVED" not in [r[0] for r in statuses]

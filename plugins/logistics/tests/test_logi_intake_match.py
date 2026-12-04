import json

import logi
import logi_db

NUM_A = "1Z999AA10123456784"
NUM_B = "1Z999AA10123456795"
STORE = "Example Store"


def _event(tmp_path, n, order="EX-1001", status="DELIVERED", at="2026-11-29T08:00:00", **over):
    doc = {"schema": "cta.purchase.event", "version": 1, "id": f"email:alex:m{n}", "channel": "email",
           "at": at, "kind": "status", "store": STORE, "order_number": order, "status": status}
    doc.update(over)
    path = tmp_path / f"ev{n}.json"
    path.write_text(json.dumps(doc))
    return str(path)


def _intake(capsys, path):
    code = logi.main(["intake", "--file", path])
    out = capsys.readouterr()
    assert code == 0, out.err
    return json.loads(out.out)


def _shipments():
    conn = logi_db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM shipment ORDER BY id")]
    finally:
        conn.close()


def _seed(order, **cols):
    conn = logi_db.connect()
    values = {"direction": "in", "carrier": "other", "store": STORE, "order_number": order, **cols}
    logi_db.write(conn, "shipment", "insert", values)
    conn.commit()
    conn.close()


def test_status_without_shipment_moves_the_orders_shipment(capsys, tmp_path):
    _intake(capsys, _event(tmp_path, 1, status="OUT_FOR_DELIVERY",
                           shipment={"carrier": "fedex", "tracking_number": None}))
    out = _intake(capsys, _event(tmp_path, 2, at="2026-11-30T09:00:00"))
    row, = _shipments()
    assert row["status"] == "delivered" and row["delivered_at"] == "2026-11-30T09:00:00"
    assert out["written"] is True


def test_status_without_shipment_creates_when_none(capsys, tmp_path):
    out = _intake(capsys, _event(tmp_path, 1))
    row, = _shipments()
    assert (row["package_index"], row["status"]) == (1, "delivered")
    assert out["written"] is True


def test_order_lookup_ignores_tracking_number(capsys, tmp_path):
    assert logi.main(["track", "add", NUM_A]) == 0
    uid = json.loads(capsys.readouterr().out)["shipments"][0]["uid"]
    assert logi.main(["shipment", "update", uid, "--order", "EX-2002", "--store", STORE]) == 0
    capsys.readouterr()
    _intake(capsys, _event(tmp_path, 1, order="EX-2002"))
    row, = _shipments()
    assert row["status"] == "delivered" and row["tracking_number"] == NUM_A


def test_two_shipments_no_package_writes_nothing(capsys, tmp_path):
    _seed("EX-1001", package_index=1, package_count=2)
    _seed("EX-1001", package_index=2, package_count=2)
    out = _intake(capsys, _event(tmp_path, 1))
    assert out["written"] is False and out["shipment"] is None
    assert all(r["status"] != "delivered" for r in _shipments())


def test_unshipped_status_writes_nothing(capsys, tmp_path):
    out = _intake(capsys, _event(tmp_path, 1, status="ORDERED"))
    assert out["written"] is False and _shipments() == []


def test_conflicting_number_creates_new_shipment(capsys, tmp_path):
    _seed("EX-1001", carrier="ups", tracking_number=NUM_A, package_index=1)
    _intake(capsys, _event(tmp_path, 1, shipment={"carrier": "ups", "tracking_number": NUM_B}))
    first, second = _shipments()
    assert first["tracking_number"] == NUM_A and first["status"] != "delivered"
    assert second["tracking_number"] == NUM_B and second["status"] == "delivered"


def test_package_two_creates_second_shipment(capsys, tmp_path):
    _seed("EX-1001", package_index=1, package_count=2)
    _intake(capsys, _event(tmp_path, 1, shipment={"carrier": None, "package_index": 2}))
    first, second = _shipments()
    assert first["status"] != "delivered"
    assert (second["package_index"], second["status"]) == (2, "delivered")


def test_taken_package_index_does_not_fail(capsys, tmp_path):
    _seed("EX-1001", carrier="ups", tracking_number=NUM_A, package_index=1)
    out = _intake(capsys, _event(tmp_path, 1, shipment={"carrier": "ups", "tracking_number": NUM_B,
                                                        "package_index": 1}))
    first, second = _shipments()
    assert first["tracking_number"] == NUM_A and first["status"] != "delivered"
    assert second["tracking_number"] == NUM_B and second["package_index"] is None
    assert out["written"] is True


def test_no_package_index_does_not_default_to_one(capsys, tmp_path):
    _seed("EX-1001", package_index=1, package_count=2)
    _seed("EX-1001", package_index=2, package_count=2)
    out = _intake(capsys, _event(tmp_path, 1, shipment={"carrier": "fedex", "package_index": None}))
    assert out["written"] is False
    assert all(r["status"] != "delivered" for r in _shipments())


def test_two_shipments_one_open_moves_the_open_one(capsys, tmp_path):
    _seed("EX-1001", package_index=1, status="delivered")
    _seed("EX-1001", package_index=2, status="pre_transit")
    out = _intake(capsys, _event(tmp_path, 1))
    one, two = _shipments()
    assert (one["status"], two["status"]) == ("delivered", "delivered")
    assert out["written"] is True
    assert len(_shipments()) == 2
    events = logi_db.connect().execute("SELECT shipment_id FROM shipment_event").fetchall()
    assert [r[0] for r in events] == [two["id"]]


def test_two_open_shipments_write_nothing(capsys, tmp_path):
    _seed("EX-1001", package_index=1, status="pre_transit")
    _seed("EX-1001", package_index=2, status="in_transit")
    out = _intake(capsys, _event(tmp_path, 1))
    assert out["written"] is False
    assert [s["status"] for s in _shipments()] == ["pre_transit", "in_transit"]


def test_two_closed_shipments_write_nothing_and_create_nothing(capsys, tmp_path):
    _seed("EX-1001", package_index=1, status="delivered")
    _seed("EX-1001", package_index=2, status="delivered")
    out = _intake(capsys, _event(tmp_path, 1))
    assert out["written"] is False
    assert len(_shipments()) == 2


def test_open_tier_keeps_the_number_guard(capsys, tmp_path):
    _seed("EX-1001", package_index=1, status="delivered")
    _seed("EX-1001", package_index=2, status="pre_transit", carrier="ups", tracking_number=NUM_A)
    row = logi.find_shipment(logi_db.connect(), STORE, "EX-1001", "ups", NUM_B, None)
    assert row is None

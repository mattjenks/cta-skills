"""Unit lifecycle derivation and the `inv.py unit` owner commands."""
import importlib.util
import json
from pathlib import Path

import pytest

import inv
import inv_db
import inv_intake
import inv_lifecycle
import purchase_event

LOGI_DB_SCRIPT = Path(__file__).resolve().parents[2] / "logistics" / "scripts" / "logi_db.py"


@pytest.fixture
def events_dir(tmp_path, monkeypatch):
    folder = tmp_path / "events"
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(folder))
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "no-logistics"))
    return folder


@pytest.fixture
def logi(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("logi_db_for_lifecycle_tests", LOGI_DB_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "logistics"))
    conn = mod.connect(tmp_path / "logistics" / "logistics.db")

    class Helper:
        def add(self, **values):
            row = {"direction": "in", "carrier": "other", "store": "Example Store", "order_number": "EX-1001",
                   "package_index": 1, "status": "in_transit", "last_event_at": "2026-11-21T09:00:00"}
            row.update(values)
            mod.write(conn, "shipment", "insert", row)
            conn.commit()
            return conn.execute("SELECT uid FROM shipment ORDER BY id DESC LIMIT 1").fetchone()[0]

        def set(self, uid, **values):
            row_id = conn.execute("SELECT id FROM shipment WHERE uid=?", (uid,)).fetchone()[0]
            mod.write(conn, "shipment", "update", values, row_id)
            conn.commit()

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


def _order(db, qty=2, name="Widget, blue", kind=None):
    event = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:1", "channel": "email",
             "at": "2026-11-20T10:00:00", "kind": "order", "store": "Example Store", "order_number": "EX-1001",
             "lines": [{"name": name, "qty": qty, "unit_price": "$12.00"}]}
    inv_intake.apply_event(db, purchase_event.validate(event), None)
    if kind:
        db.execute("UPDATE product SET kind=?", (kind,))
    db.commit()
    return db.execute("SELECT label FROM purchase_order").fetchone()[0]


def _units(db):
    return db.execute("SELECT id, uid FROM unit ORDER BY id").fetchall()


def _link(db, unit_id, uid, role="inbound"):
    inv_db.write(db, "unit_shipment", "insert", {"unit_id": unit_id, "shipment_uid": uid, "role": role})
    db.commit()


def _event(db, unit_id, status, at):
    inv_db.write(db, "unit_event", "insert", {"unit_id": unit_id, "at": at, "status": status, "source": "chat"})
    db.commit()


def _status(db, logi_conn_unused=None, index=0):
    logi = inv_intake._logistics_conn()
    try:
        return inv_lifecycle.unit_status(db, _units(db)[index]["id"], inv_lifecycle.load_shipments(logi))
    finally:
        if logi is not None:
            logi.close()


# ---------------------------------------------------------------- derivation

def test_status_follows_shipment(db, logi):
    _order(db)
    _link(db, _units(db)[0]["id"], logi.add(status="in_transit"))
    got = _status(db)
    assert (got["status"], got["source"]) == ("IN_TRANSIT", "shipment")


def test_received_sticky_over_later_delivered(db, logi):
    _order(db)
    uid = logi.add(status="in_transit")
    _link(db, _units(db)[0]["id"], uid)
    _event(db, _units(db)[0]["id"], "RECEIVED", "2026-11-22T08:00:00")
    logi.set(uid, status="delivered", delivered_at="2026-11-23T08:00:00", last_event_at="2026-11-23T08:00:00")
    got = _status(db)
    assert (got["status"], got["delivered_at"]) == ("RECEIVED", "2026-11-23T08:00:00")


def test_sticky_tie_ignores_inbound_at_same_time(db, logi):
    _order(db)
    uid = logi.add(status="delivered", delivered_at="2026-11-22T08:00:00", last_event_at="2026-11-22T08:00:00")
    _link(db, _units(db)[0]["id"], uid)
    _event(db, _units(db)[0]["id"], "RECEIVED", "2026-11-22T08:00:00")
    got = _status(db)
    assert (got["status"], got["source"]) == ("RECEIVED", "event")


def test_return_shipment_makes_returning_then_returned(db, logi):
    _order(db)
    unit = _units(db)[0]
    _event(db, unit["id"], "RECEIVED", "2026-11-22T08:00:00")
    ret = logi.add(direction="return", status="in_transit", last_event_at="2026-11-25T08:00:00")
    _link(db, unit["id"], ret, "return")
    assert _status(db)["status"] == "RETURNING"
    logi.set(ret, status="delivered", last_event_at="2026-11-27T08:00:00")
    assert _status(db)["status"] == "RETURNED"


def test_later_unit_event_beats_return_shipment(db, logi):
    _order(db)
    unit = _units(db)[0]
    ret = logi.add(direction="return", status="in_transit", last_event_at="2026-11-25T08:00:00")
    _link(db, unit["id"], ret, "return")
    _event(db, unit["id"], "DAMAGED", "2026-11-26T08:00:00")
    assert _status(db)["status"] == "DAMAGED"


@pytest.mark.parametrize("kind,want", [("delayed", "DELAYED"), ("on_hold", "ON_HOLD"),
                                       ("attempted", "DELIVERY_ATTEMPTED"), ("pickup", "AVAILABLE_FOR_PICKUP"),
                                       ("lost", "LOST"), ("damaged", "DAMAGED")])
def test_delayed_kind_maps(db, logi, kind, want):
    _order(db)
    _link(db, _units(db)[0]["id"], logi.add(status="exception", exception_kind=kind))
    assert _status(db)["status"] == want


def test_unknown_shipment_status_is_ignored(db, logi):
    _order(db)
    _link(db, _units(db)[0]["id"], logi.add(status="unknown"))
    assert _status(db)["status"] == "ORDERED"


def test_no_logistics_falls_back_to_events(db):
    _order(db)
    _link(db, _units(db)[0]["id"], "a" * 32)
    assert inv_lifecycle.load_shipments(None) == {}
    got = _status(db)
    assert (got["status"], got["source"]) == ("ORDERED", "event")


def test_unit_event_wins_a_tie(db, logi):
    _order(db)
    unit = _units(db)[0]
    _link(db, unit["id"], logi.add(status="in_transit", last_event_at="2026-11-20T10:00:00"))
    assert _status(db)["source"] == "event"


def test_schema_org_map_covers_lifecycle():
    assert set(inv_lifecycle.SCHEMA_ORG) == set(purchase_event.LIFECYCLE)
    assert inv_lifecycle.SCHEMA_ORG["RECEIVED"] is None
    assert inv_lifecycle.SCHEMA_ORG["AVAILABLE_FOR_PICKUP"] == "OrderPickupAvailable"


# ---------------------------------------------------------------- owner commands

def test_receive_writes_chat_event_file(db, events_dir, capsys):
    label = _order(db)
    code, out, _ = run(capsys, "unit", "receive", f"{label}:1:1")
    assert code == 0 and len(out["units"]) == 1
    files = list(events_dir.glob("chat_owner_*.json"))
    assert len(files) == 1
    event = purchase_event.load_event(files[0])
    assert (event["channel"], event["kind"], event["status"]) == ("chat", "confirm", "RECEIVED")
    assert event["id"].startswith("chat:owner:")
    row = db.execute("SELECT status, source, source_ref FROM unit_event WHERE status='RECEIVED'").fetchone()
    assert (row["source"], row["source_ref"]) == ("chat", event["id"])


def test_receive_whole_line_and_second_command_gets_next_id(db, events_dir, capsys, monkeypatch):
    label = _order(db)
    monkeypatch.setattr(inv_lifecycle, "_stamp", lambda: "20261125100000")
    assert run(capsys, "unit", "receive", f"{label}:1:1")[0] == 0
    assert run(capsys, "unit", "receive", f"{label}:1")[0] == 0
    names = sorted(p.name for p in events_dir.glob("*.json"))
    assert names == ["chat_owner_20261125100000-1.json", "chat_owner_20261125100000-2.json"]
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 2


def test_receive_filament_numbers_spool_itself(db, events_dir, capsys):
    label = _order(db, qty=2, kind="filament")
    for existing in ("7", "19-2", "H3C-C"):
        inv_db.write(db, "spool", "insert", {"label": existing, "status": "on_hand"})
    db.commit()
    code, out, err = run(capsys, "unit", "receive", f"{label}:1")
    assert code == 0, err
    assert out["spools"] == ["8", "9"]
    got = sorted(r[0] for r in db.execute("SELECT label FROM spool WHERE unit_id IS NOT NULL"))
    assert got == ["8", "9"]


def test_receive_one_label_for_several_spools_refused(db, events_dir, capsys):
    label = _order(db, qty=2, kind="filament")
    code, _, err = run(capsys, "unit", "receive", f"{label}:1", "--spool-label", "S-7")
    assert code == 2 and "names one spool" in err
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 0


def test_receive_creates_spool_on_hand(db, events_dir, capsys):
    label = _order(db, qty=1, kind="filament")
    code, _, _ = run(capsys, "unit", "receive", f"{label}:1", "--spool-label", "S-7", "--at", "2026-11-24")
    assert code == 0
    spool = db.execute("SELECT * FROM spool").fetchone()
    unit = _units(db)[0]
    line = db.execute("SELECT id, product_id FROM order_line").fetchone()
    assert (spool["label"], spool["status"], spool["unit_id"], spool["order_line_id"], spool["product_id"],
            spool["received_on"]) == ("S-7", "on_hand", unit["id"], line["id"], line["product_id"], "2026-11-24")


def test_unknown_ref_writes_nothing(db, events_dir, capsys):
    label = _order(db)
    before = db.execute("SELECT count(*) FROM unit_event").fetchone()[0]
    code, _, err = run(capsys, "unit", "receive", f"{label}:1:1", "NoSuch-1:1:1")
    assert code == 2 and "NoSuch" not in err
    assert db.execute("SELECT count(*) FROM unit_event").fetchone()[0] == before
    assert not list(events_dir.glob("*"))


def test_receive_future_at_refused(db, events_dir, capsys):
    label = _order(db)
    code, _, err = run(capsys, "unit", "receive", f"{label}:1:1", "--at", "2099-01-01T00:00:00")
    assert code == 2 and "future" in err and "2099" not in err
    assert not list(events_dir.glob("*"))
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 0


def test_owner_id_already_seen_is_refused(db, events_dir, capsys, monkeypatch):
    label = _order(db)
    monkeypatch.setattr(inv_lifecycle, "_stamp", lambda: "20261125100000")
    inv_db.write(db, "intake_seen", "insert", {"event_id": "chat:owner:20261125100000-1", "outcome": "recorded"})
    db.commit()
    code, _, err = run(capsys, "unit", "receive", f"{label}:1:1")
    assert code == 2 and "already applied" in err
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 0


def test_receive_all_in_shipment(db, events_dir, capsys, logi):
    _order(db)
    uid = logi.add()
    for unit in _units(db):
        _link(db, unit["id"], uid)
    code, out, _ = run(capsys, "unit", "receive", "--all-in-shipment", uid)
    assert code == 0 and len(out["units"]) == 2
    assert run(capsys, "unit", "receive", "--all-in-shipment", "b" * 32)[0] == 2


def test_receive_reports_shipment_complete_only_when_every_unit_is_received(db, events_dir, capsys, logi):
    label = _order(db)
    uid = logi.add()
    for unit in _units(db):
        _link(db, unit["id"], uid)
    code, out, _ = run(capsys, "unit", "receive", f"{label}:1:1")
    assert code == 0 and out["shipments_complete"] == []
    code, out, _ = run(capsys, "unit", "receive", f"{label}:1:2")
    assert code == 0 and out["shipments_complete"] == [uid]


def test_receive_skips_a_shipment_logistics_already_received(db, events_dir, capsys, logi):
    label = _order(db, qty=1)
    uid = logi.add(status="delivered", received_at="2026-11-22T10:00:00")
    _link(db, _units(db)[0]["id"], uid)
    code, out, _ = run(capsys, "unit", "receive", f"{label}:1:1")
    assert code == 0 and out["shipments_complete"] == []


def test_receive_never_reports_an_outbound_or_return_shipment(db, events_dir, capsys, logi):
    label = _order(db, qty=1)
    uid = logi.add(direction="out")
    _link(db, _units(db)[0]["id"], uid)
    assert run(capsys, "unit", "receive", f"{label}:1:1")[1]["shipments_complete"] == []


def test_receive_without_logistics_reports_no_shipments(db, events_dir, capsys):
    label = _order(db, qty=1)
    _link(db, _units(db)[0]["id"], "a" * 32)
    code, out, _ = run(capsys, "unit", "receive", f"{label}:1:1")
    assert code == 0 and out["shipments_complete"] == []


def test_unit_report_damaged(db, events_dir, capsys):
    label = _order(db)
    code, out, _ = run(capsys, "unit", "report", f"{label}:1:2", "--status", "DAMAGED", "--detail", "dented box")
    assert code == 0 and len(out["units"]) == 1
    row = db.execute("SELECT status, detail, source FROM unit_event WHERE status='DAMAGED'").fetchone()
    assert (row["detail"], row["source"]) == ("dented box", "chat")
    event = purchase_event.load_event(next(events_dir.glob("*.json")))
    assert event["kind"] == "report" and event["status"] == "DAMAGED"
    assert run(capsys, "unit", "report", f"{label}:1:2", "--status", "RECEIVED")[0] == 2
    code, out, _ = run(capsys, "unit", "report", f"{label}:1:2", "--status", "DAMAGED", "--detail", "again")
    assert code == 0 and out["skipped"] == [out["skipped"][0].split(":")[0] + ": same status"]
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='DAMAGED'").fetchone()[0] == 1


def test_unit_link_return_then_returning(db, events_dir, capsys, logi):
    label = _order(db)
    ret = logi.add(direction="return", status="in_transit", last_event_at="2026-11-25T08:00:00")
    code, out, _ = run(capsys, "unit", "link", f"{label}:1:1", "--return", ret)
    assert code == 0 and out["status"] == "RETURNING"
    assert db.execute("SELECT role FROM unit_shipment WHERE shipment_uid=?", (ret,)).fetchone()[0] == "return"
    inbound = logi.add(package_index=2)
    assert run(capsys, "unit", "link", f"{label}:1:1", "--return", inbound)[0] == 2


def test_unit_list_open_filter(db, events_dir, capsys):
    label = _order(db)
    assert run(capsys, "unit", "receive", f"{label}:1:1")[0] == 0
    code, out, _ = run(capsys, "unit", "list", "--order", label)
    assert [u["status"] for u in out["units"]] == ["RECEIVED", "ORDERED"]
    assert out["units"][0]["ref"] == f"{label}:1:1" and out["logistics_available"] is False
    code, out, _ = run(capsys, "unit", "list", "--open")
    assert [u["ref"] for u in out["units"]] == [f"{label}:1:2"]
    code, out, _ = run(capsys, "unit", "list", "--status", "RECEIVED")
    assert len(out["units"]) == 1
    assert run(capsys, "unit", "list", "--status", "NOPE")[0] == 2


def test_file_intake_still_refuses_owner_events(db, events_dir, capsys):
    label = _order(db)
    assert run(capsys, "unit", "receive", f"{label}:1:1")[0] == 0
    path = next(events_dir.glob("*.json"))
    code, _, err = run(capsys, "intake", "--file", str(path))
    assert code == 2 and "not_allowed" in err
    code, out, _ = run(capsys, "intake", "--pending-dir")
    assert code == 0 and out["errors"] == []  # its own applied file is skipped quietly
    other = events_dir / "chat_owner_x.json"
    doc = json.loads(path.read_text())
    doc["id"] = "chat:owner:99999999999999-1"
    other.write_text(json.dumps(doc))
    code, out, _ = run(capsys, "intake", "--pending-dir")
    assert [e["error"] for e in out["errors"]] == ["not_allowed: kind"]
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 1


def _email_status(db, status, at, event_id):
    event = {"schema": "cta.purchase.event", "version": 1, "id": event_id, "channel": "email", "at": at,
             "kind": "status", "store": "Example Store", "order_number": "EX-1001", "status": status}
    inv_intake.apply_event(db, purchase_event.validate(event), None)
    db.commit()


def test_email_status_after_received_leaves_unit_received(db, events_dir, capsys):
    label = _order(db, qty=1)
    assert run(capsys, "unit", "receive", f"{label}:1:1")[0] == 0
    later = "2026-12-01T09:00:00"
    _email_status(db, "PROCESSING", later, "email:box:2")
    assert _status(db)["status"] == "RECEIVED"
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='PROCESSING'").fetchone()[0] == 0


def test_email_status_never_follows_any_terminal_event(db, events_dir, capsys):
    label = _order(db, qty=1)
    assert run(capsys, "unit", "report", f"{label}:1:1", "--status", "LOST")[0] == 0
    _email_status(db, "PROCESSING", "2026-12-01T09:00:00", "email:box:2")
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='PROCESSING'").fetchone()[0] == 0
    assert _status(db)["status"] == "LOST"


def test_owner_can_reconfirm_after_damaged(db, events_dir, capsys):
    label = _order(db, qty=1)
    ref = f"{label}:1:1"
    assert run(capsys, "unit", "receive", ref)[0] == 0
    assert run(capsys, "unit", "report", ref, "--status", "DAMAGED")[0] == 0
    code, out, _ = run(capsys, "unit", "receive", ref)
    assert code == 0 and out["skipped"] == []
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 2
    code, out, _ = run(capsys, "unit", "receive", ref)  # newest is already RECEIVED: still a no-op
    assert len(out["skipped"]) == 1


def test_email_ordered_does_not_step_back_from_processing(db, events_dir, capsys):
    _order(db, qty=1)
    _email_status(db, "PROCESSING", "2026-11-21T09:00:00", "email:box:2")
    _email_status(db, "ORDERED", "2026-11-22T09:00:00", "email:box:3")
    assert _status(db)["status"] == "PROCESSING"
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='ORDERED'").fetchone()[0] == 1


def test_receive_via_photo_records_detail(db, events_dir, capsys):
    label = _order(db)
    code, out, err = run(capsys, "unit", "receive", f"{label}:1:1", "--via", "photo",
                         "--detail", "packing slip, 1 widget")
    assert code == 0, err
    files = list(events_dir.glob("photo_owner_*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["channel"] == "photo"
    row = db.execute("SELECT source, source_ref, detail FROM unit_event WHERE status='RECEIVED'").fetchone()
    assert row["source"] == "chat" and row["detail"] == "packing slip, 1 widget"
    assert row["source_ref"].startswith("photo:owner:")


def test_receive_via_photo_drops_single_quote(db, events_dir, capsys):
    label = _order(db)
    code, _, err = run(capsys, "unit", "receive", f"{label}:1:1", "--via", "photo", "--detail", "alex's slip")
    assert code == 0, err
    assert db.execute("SELECT detail FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == "alexs slip"


def test_receive_via_photo_needs_detail(db, events_dir, capsys):
    label = _order(db)
    code, _, err = run(capsys, "unit", "receive", f"{label}:1:1", "--via", "photo")
    assert code == 2 and "--via photo needs --detail" in err
    assert not list(events_dir.glob("*"))
    assert db.execute("SELECT count(*) FROM unit_event WHERE status='RECEIVED'").fetchone()[0] == 0


def test_unit_report_refuses_photo(db, events_dir):
    label = _order(db)
    with pytest.raises(inv_db.InvError, match="not_allowed: channel"):
        inv_lifecycle._owner_event(db, "report", [f"{label}:1:1"], status="LOST", channel="photo")
    assert not list(events_dir.glob("*"))

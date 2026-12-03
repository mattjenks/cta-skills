"""inv.py receipt: in-store receipt photos described by the owner's assistant."""
import json
import os

import pytest

import inv
import inv_db
import inv_intake
import purchase_event


def run(capsys, *args):
    code = inv.main(list(args))
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out else None), captured.err


@pytest.fixture
def db():
    conn = inv_db.connect()
    yield conn
    conn.close()


@pytest.fixture
def photos(tmp_path, monkeypatch):
    events = tmp_path / "events"
    events.mkdir()
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(events))
    folder = purchase_event.photos_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _receipt(**over):
    base = {"schema": "cta.purchase.event", "version": 1, "id": "photo:owner:20261202T1", "channel": "photo",
            "at": "2026-12-02T10:00:00", "kind": "receipt", "store": "Example Store",
            "order_number": "EX-2001", "in_store": True, "detail": "receipt photo, two items",
            "lines": [{"name": "Widget, blue", "qty": 2, "unit_price": "$12.00"},
                      {"name": "Gadget", "qty": 1, "unit_price": "$20.00"}]}
    base.update(over)
    return base


def _put(folder, doc, name=None):
    path = folder / (name or doc["id"].replace(":", "_") + ".json")
    path.write_text(json.dumps(doc))
    return path


def _email_order(db, **over):
    doc = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:1", "channel": "email",
           "at": "2026-11-20T10:00:00", "kind": "order", "store": "Example Store", "order_number": "EX-2001",
           "lines": [{"name": "Widget, blue", "qty": 2}, {"name": "Gadget", "qty": 1}]}
    doc.update(over)
    inv_intake.apply_event(db, purchase_event.validate(doc), None)
    db.commit()


COUNTS = {
    "purchase_order": "SELECT count(*) FROM purchase_order", "order_line": "SELECT count(*) FROM order_line",
    "unit": "SELECT count(*) FROM unit", "unit_event": "SELECT count(*) FROM unit_event",
    "intake_pending": "SELECT count(*) FROM intake_pending"}


def _count(db, table):
    return db.execute(COUNTS[table]).fetchone()[0]


def test_receipt_new_order_all_received(db, photos, capsys):
    code, out, err = run(capsys, "receipt", "--file", str(_put(photos, _receipt())))
    assert code == 0, err
    assert out["outcome"] == "recorded"
    check = inv_db.connect()
    assert check.execute("SELECT source FROM purchase_order").fetchone()[0] == "receipt"
    rows = check.execute("SELECT status, source FROM unit_event").fetchall()
    assert len(rows) == 3 and {(r[0], r[1]) for r in rows} == {("RECEIVED", "receipt")}


def test_receipt_existing_order_open_units_only(db, photos, capsys):
    _email_order(db)
    run(capsys, "unit", "report", "example-store-EX-2001:1:2", "--status", "CANCELLED")
    code, out, err = run(capsys, "receipt", "--file", str(_put(photos, _receipt())))
    assert code == 0, err
    check = inv_db.connect()
    got = check.execute(
        "SELECT u.order_line_id, u.seq, e.status, e.source, e.detail FROM unit u JOIN unit_event e "
        "ON e.unit_id = u.id WHERE e.id = (SELECT max(id) FROM unit_event WHERE unit_id = u.id) "
        "ORDER BY u.order_line_id, u.seq").fetchall()
    assert [(r["seq"], r["status"]) for r in got] == [(1, "RECEIVED"), (2, "CANCELLED"), (1, "RECEIVED")]
    assert got[0]["source"] == "receipt" and got[0]["detail"] == "receipt photo, two items"
    assert _count(check, "purchase_order") == 1 and _count(check, "intake_pending") == 0


def test_photo_receipt_twice_new_id_no_duplicate(db, photos, capsys):
    assert run(capsys, "receipt", "--file", str(_put(photos, _receipt())))[0] == 0
    before = {t: _count(inv_db.connect(), t) for t in ("purchase_order", "order_line", "unit", "unit_event",
                                                      "intake_pending")}
    again = _receipt(id="photo:owner:20261202T2")
    again["lines"][0]["tags"] = ["household"]
    code, out, err = run(capsys, "receipt", "--file", str(_put(photos, again)))
    assert code == 0, err
    assert out["outcome"] == "skipped" and out["pending"] == []
    check = inv_db.connect()
    assert {t: _count(check, t) for t in before} == before
    tag = check.execute("SELECT tag, source FROM tag_link WHERE target='line'").fetchall()
    assert [(r[0], r[1]) for r in tag] == [("household", "photo")]


def test_receipt_same_id_twice_skipped(db, photos, capsys):
    path = _put(photos, _receipt())
    assert run(capsys, "receipt", "--file", str(path))[1]["outcome"] == "recorded"
    code, out, _ = run(capsys, "receipt", "--file", str(path))
    assert code == 0 and out["outcome"] == "skipped"
    assert _count(inv_db.connect(), "unit_event") == 3


def test_receipt_other_store_same_number_new_order(db, photos, capsys):
    _email_order(db)
    code, out, err = run(capsys, "receipt", "--file", str(_put(photos, _receipt(store="Sample Shop"))))
    assert code == 0, err
    check = inv_db.connect()
    assert _count(check, "purchase_order") == 2
    statuses = check.execute(
        "SELECT o.source, e.status FROM unit_event e JOIN unit u ON u.id = e.unit_id "
        "JOIN order_line l ON l.id = u.order_line_id JOIN purchase_order o ON o.id = l.order_id "
        "WHERE o.source = 'email'").fetchall()
    assert {r[1] for r in statuses} == {"ORDERED"}


def test_receipt_where_ids_differ(db, photos, capsys):
    a = run(capsys, "receipt", "--where")
    b = run(capsys, "receipt", "--where")
    assert a[0] == 0 and b[0] == 0
    assert a[1]["photos_dir"] == b[1]["photos_dir"] == str(photos)
    assert a[1]["id"] != b[1]["id"]
    assert a[1]["id"].startswith("photo:owner:") and b[1]["id"].startswith("photo:owner:")


def test_receipt_where_creates_folder_private(db, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(tmp_path / "ev" / "events"))
    code, out, _ = run(capsys, "receipt", "--where")
    assert code == 0
    assert (tmp_path / "ev" / "photos").is_dir()
    assert (tmp_path / "ev" / "photos").stat().st_mode & 0o777 == 0o700


def test_receipt_refused_when_photos_dir_is_events_dir(db, photos, monkeypatch, capsys):
    events = purchase_event.events_dir()
    monkeypatch.setattr(purchase_event, "photos_dir", lambda: events)
    path = _put(events, _receipt())
    code, _, err = run(capsys, "receipt", "--file", str(path))
    assert code == 2 and "not_allowed: file" in err
    assert _count(inv_db.connect(), "purchase_order") == 0


def test_receipt_file_outside_photos_dir_refused(db, photos, tmp_path, capsys):
    outside = [_put(purchase_event.events_dir(), _receipt(), "in_events.json"),
               _put(tmp_path, _receipt(), "elsewhere.json")]
    real = _put(tmp_path, _receipt(), "real.json")
    link = photos / "link.json"
    link.symlink_to(real)
    fifo = photos / "pipe.json"
    os.mkfifo(fifo)
    nested = photos / "sub"
    nested.mkdir()
    deeper = _put(nested, _receipt(), "deep.json")
    for path in outside + [link, fifo, deeper]:
        code, _, err = run(capsys, "receipt", "--file", str(path))
        assert code == 2 and "not_allowed: file" in err, path
        assert str(path) not in err and path.name not in err
    assert _count(inv_db.connect(), "purchase_order") == 0


def test_receipt_refuses_email_channel_and_order_kind(db, photos, capsys):
    email = _receipt(id="email:box:5", channel="email")
    code, _, err = run(capsys, "receipt", "--file", str(_put(photos, email)))
    assert code == 2 and "not_allowed: channel" in err
    order = _receipt(id="photo:owner:20261202T3", kind="order")
    code, _, err = run(capsys, "receipt", "--file", str(_put(photos, order)))
    assert code == 2 and "not_allowed" in err
    confirm = {"schema": "cta.purchase.event", "version": 1, "id": "photo:owner:20261202T4", "channel": "photo",
               "at": "2026-12-02T10:00:00", "kind": "confirm", "units": ["example-store-EX-2001:1:1"],
               "detail": "slip"}
    code, _, err = run(capsys, "receipt", "--file", str(_put(photos, confirm)))
    assert code == 2 and "not_allowed: kind" in err
    assert _count(inv_db.connect(), "purchase_order") == 0


def test_receipt_needs_exactly_one_of_file_and_where(db, photos, capsys):
    assert run(capsys, "receipt")[0] == 2
    assert run(capsys, "receipt", "--where", "--file", "x")[0] == 2


def test_receipt_line_tags_applied(db, photos, capsys):
    doc = _receipt()
    doc["lines"][0]["tags"] = ["household"]
    code, _, err = run(capsys, "receipt", "--file", str(_put(photos, doc)))
    assert code == 0, err
    rows = inv_db.connect().execute("SELECT target, tag, source FROM tag_link").fetchall()
    assert [tuple(r) for r in rows] == [("line", "household", "photo")]


def test_email_receipt_after_photo_receipt_skipped(db, photos, capsys):
    _email_order(db)
    assert run(capsys, "receipt", "--file", str(_put(photos, _receipt())))[0] == 0
    email = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:9", "channel": "email",
             "at": "2026-12-02T11:00:00", "kind": "receipt", "store": "Example Store",
             "order_number": "EX-2001", "in_store": True,
             "lines": [{"name": "Widget, blue", "qty": 2}, {"name": "Gadget", "qty": 1}]}
    conn = inv_db.connect()
    out = inv_intake.apply_event(conn, purchase_event.validate(email), None)
    conn.commit()
    assert out["outcome"] == "skipped" and out["pending"] == []
    assert _count(conn, "intake_pending") == 0

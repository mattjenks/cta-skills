"""Migration 005: tag_link, tag_exempt, tag config and effective tags."""
import json
import sqlite3
import uuid

import pytest

import inv
import inv_db
import inv_intake
import inv_lifecycle
import inv_tags
import purchase_event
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
    assert inv_db.migrate(conn) == 7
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


# ---------------------------------------------------------------- tag commands and filters

@pytest.fixture
def db():
    conn = inv_db.connect()
    yield conn
    conn.close()


def run(capsys, *args):
    code = inv.main(list(args))
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out else None), captured.err


def _order(db, number="EX-1001", store="Example Store", event_id="email:box:1"):
    event = {"schema": "cta.purchase.event", "version": 1, "id": event_id, "channel": "email",
             "at": "2026-11-20T10:00:00", "kind": "order", "store": store, "order_number": number,
             "lines": [{"name": "Widget, blue", "qty": 2, "unit_price": "$12.00"},
                       {"name": "Gadget", "qty": 1, "unit_price": "$20.00"}]}
    inv_intake.apply_event(db, purchase_event.validate(event), None)
    db.commit()
    return db.execute("SELECT id FROM purchase_order ORDER BY id DESC LIMIT 1").fetchone()[0]


def _rows(db):
    return [tuple(r) for r in db.execute("SELECT target, tag, source FROM tag_link ORDER BY id")]


def _unit_tags(capsys, *args):
    code, out, _ = run(capsys, "unit", "list", *args)
    assert code == 0
    return {u["ref"]: u["tags"] for u in out["units"]}


def test_tag_set_order_line_unit(db, capsys):
    _order(db)
    ref = "example-store-EX-1001"
    code, out, _ = run(capsys, "tag", "set", ref, "business")
    assert code == 0 and out["target"] == "order" and out["tags"] == ["business"] and out["warnings"] == []
    code, out, _ = run(capsys, "tag", "set", ref + ":1", "personal")
    assert code == 0 and out["target"] == "line" and out["tags"] == ["personal"]
    code, out, _ = run(capsys, "tag", "set", ref + ":1:2", "household")
    assert code == 0 and out["target"] == "unit" and out["tags"] == ["household"]
    uids = db.execute("SELECT (SELECT uid FROM order_line ORDER BY id LIMIT 1), "
                      "(SELECT uid FROM unit ORDER BY id LIMIT 1), "
                      "(SELECT uid FROM purchase_order LIMIT 1)").fetchone()
    code, out, _ = run(capsys, "tag", "set", uids[0], "business")
    assert code == 0 and out["target"] == "line"
    code, out, _ = run(capsys, "tag", "set", uids[1], "business")
    assert code == 0 and out["target"] == "unit"
    code, out, _ = run(capsys, "tag", "set", uids[2], "3d-printing")
    assert code == 0 and out["target"] == "order"


def test_add_tags_only_inserts_missing(db):
    order_id = _order(db)
    inv_tags.add_tags(db, "order", order_id, ["business"], "hand")
    before = db.execute("SELECT count(*) FROM change_log").fetchone()[0]
    got = inv_tags.add_tags(db, "order", order_id, ["personal", "business"], "hand")
    assert got == ["business", "personal"]
    assert db.execute("SELECT count(*) FROM change_log").fetchone()[0] == before + 1


def test_tag_set_replaces_and_clear_falls_back(db, capsys):
    _order(db)
    ref = "example-store-EX-1001"
    run(capsys, "tag", "set", ref, "household")
    run(capsys, "tag", "set", ref + ":1:1", "business")
    code, out, _ = run(capsys, "tag", "set", ref + ":1:1", "personal")
    assert out["tags"] == ["personal"]
    assert _unit_tags(capsys)[ref + ":1:1"] == ["personal"]
    code, out, _ = run(capsys, "tag", "clear", ref + ":1:1")
    assert code == 0 and out["target"] == "unit" and out["tags"] == []
    assert _unit_tags(capsys)[ref + ":1:1"] == ["household"]


@pytest.mark.parametrize("bad", ["Business", "3d printing", "business,personal", "office"])
def test_tag_set_refuses_bad_spelling_without_echo(db, capsys, bad):
    _order(db)
    code, out, err = run(capsys, "tag", "set", "example-store-EX-1001", bad)
    assert code == 2 and out is None
    assert bad not in err and "example-store-EX-1001" not in err
    assert db.execute("SELECT count(*) FROM tag_link").fetchone()[0] == 0


def test_unknown_ref_exit_2_no_echo(db, capsys):
    _order(db)
    code, out, err = run(capsys, "tag", "set", "nope-EX-9:1", "business")
    assert code == 2 and "nope" not in err and "EX-9" not in err
    assert db.execute("SELECT count(*) FROM tag_link").fetchone()[0] == 0


def test_tag_source_default_hand_and_chat(db, capsys):
    _order(db)
    run(capsys, "tag", "set", "example-store-EX-1001", "business")
    assert _rows(db) == [("order", "business", "hand")]
    run(capsys, "tag", "set", "example-store-EX-1001:1", "personal", "--source", "chat")
    assert _rows(db)[-1] == ("line", "personal", "chat")


def test_tag_set_then_undo_restores_previous(db, capsys):
    _order(db)
    ref = "example-store-EX-1001"
    run(capsys, "tag", "set", ref, "business", "personal")
    before = sorted(_rows(db))
    run(capsys, "tag", "set", ref, "household")
    assert [r[1] for r in _rows(db)] == ["household"]
    for _ in range(3):
        assert run(capsys, "undo")[0] == 0
    assert sorted(_rows(db)) == before


def test_removed_config_tag_still_shown(db, capsys, tmp_path, monkeypatch):
    _order(db)
    ref = "example-store-EX-1001"
    run(capsys, "tag", "set", ref + ":1", "business")
    cfg = tmp_path / "config.toml"
    cfg.write_text('[purchases]\ntags = ["personal"]\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert _unit_tags(capsys)[ref + ":1:1"] == ["business"]
    code, out, err = run(capsys, "unit", "list", "--tag", "business")
    assert code == 2 and "business" not in err


def test_tag_list_prints_config(capsys, tmp_path, monkeypatch):
    code, out, _ = run(capsys, "tag", "list")
    assert code == 0
    assert out == {"tags": ["personal", "business", "3d-printing", "household"], "store_tags": {},
                   "warnings": []}
    cfg = tmp_path / "config.toml"
    cfg.write_text('[purchases.store_tags]\n"Example Store" = ["business"]\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    code, out, _ = run(capsys, "tag", "list")
    assert out["store_tags"] == {"example store": ["business"]}


def test_unit_list_tag_any_of(db, capsys):
    _order(db)
    ref = "example-store-EX-1001"
    run(capsys, "tag", "set", ref, "household")
    run(capsys, "tag", "set", ref + ":1:1", "business")
    run(capsys, "tag", "set", ref + ":1:2", "personal")
    assert sorted(_unit_tags(capsys, "--tag", "business")) == [ref + ":1:1"]
    assert sorted(_unit_tags(capsys, "--tag", "business", "--tag", "personal")) == [ref + ":1:1", ref + ":1:2"]
    assert sorted(_unit_tags(capsys, "--tag", "household")) == [ref + ":2:1"]
    assert len(_unit_tags(capsys)) == 3


def test_order_list_tag_filter(db, capsys):
    _order(db)
    _order(db, number="EX-1002", event_id="email:box:2")
    _order(db, number="EX-1003", event_id="email:box:3")
    run(capsys, "tag", "set", "example-store-EX-1001", "business")
    run(capsys, "tag", "set", "example-store-EX-1002:1:1", "business")
    run(capsys, "tag", "set", "example-store-EX-1003", "personal")
    code, out, _ = run(capsys, "order", "list", "--tag", "business")
    assert code == 0
    assert [o["label"] for o in out["orders"]] == ["example-store-EX-1001", "example-store-EX-1002"]
    assert out["orders"][0]["tags"] == ["business"] and out["orders"][1]["tags"] == []
    code, out, _ = run(capsys, "order", "list")
    assert len(out["orders"]) == 3 and out["orders"][2]["tags"] == ["personal"]
    assert run(capsys, "order", "list", "--tag", "Business")[0] == 2


def test_status_tag_filter(db, capsys):
    _order(db)
    _order(db, number="EX-2001", store="Other Store", event_id="email:box:2")
    run(capsys, "tag", "set", "example-store-EX-1001", "business")
    run(capsys, "tag", "set", "other-store-EX-2001", "personal")
    now = "2026-11-25T12:00:00"
    code, out, _ = run(capsys, "status", "--now", now)
    assert {r["store"] for r in out["ordered"]} == {"Example Store", "Other Store"}
    code, out, _ = run(capsys, "status", "--now", now, "--tag", "business")
    assert code == 0 and {r["store"] for r in out["ordered"]} == {"Example Store"}
    code, out, _ = run(capsys, "status", "--now", now, "--tag", "business", "--store", "Other Store")
    assert out["ordered"] == []
    code, out, _ = run(capsys, "status", "--now", now, "--collector", "--tag", "business")
    assert code == 0 and out["schema"] == "cta.inventory.status" and out["ok"] is True
    assert {r["store"] for r in out["ordered"]} == {"Example Store"}
    assert run(capsys, "status", "--tag", "nope")[0] == 2


# ---------------------------------------------------------------- tags at intake; untagged lines

def _config(tmp_path, monkeypatch, text):
    cfg = tmp_path / "config.toml"
    cfg.write_text(text)
    monkeypatch.setenv("CTA_CONFIG", str(cfg))


def _ev(**over):
    base = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:1", "channel": "email",
            "at": "2026-11-20T10:00:00", "kind": "order", "store": "Example Store", "order_number": "EX-1001",
            "lines": [{"name": "Widget, blue", "qty": 2, "unit_price": "$12.00"},
                      {"name": "Gadget", "qty": 1, "unit_price": "$20.00"}]}
    base.update(over)
    return base


def _apply(db, **over):
    result = inv_intake.apply_event(db, purchase_event.validate(_ev(**over)), None)
    db.commit()
    return result


def _status_event(**over):
    return _ev(id="email:box:2", kind="status", status="ORDERED", **over)


def _effective(db):
    ids = [r[0] for r in db.execute("SELECT id FROM unit ORDER BY id")]
    return [inv_lifecycle.effective_tags(db, ids)[i] for i in ids]


def _untagged(capsys, *args):
    code, out, _ = run(capsys, "status", "--now", "2026-11-25T12:00:00", *args)
    assert code == 0
    return [r for r in out["to_resolve"] if r["reason"] == "untagged"]


def test_store_default_tags_order(db, tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, '[purchases.store_tags]\n"Example Store" = ["3d-printing"]\n')
    _apply(db)
    assert _rows(db) == [("order", "3d-printing", "config")]
    assert _effective(db) == [["3d-printing"]] * 3


def test_store_default_matches_normalized_name(db, tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, '[purchases.store_tags]\n"EXAMPLE STORE" = ["3d-printing"]\n')
    _apply(db, store="Example Store™")
    assert _rows(db) == [("order", "3d-printing", "config")]


def test_store_default_and_event_order_tags_union(db, tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, '[purchases.store_tags]\n"Example Store" = ["3d-printing"]\n')
    _apply(db, tags=["business"])
    assert sorted(_rows(db)) == [("order", "3d-printing", "config"), ("order", "business", "email")]


def test_event_order_and_line_tags(db):
    _apply(db, tags=["business"], lines=[
        {"name": "Widget, blue", "qty": 2}, {"name": "Gadget", "qty": 1, "tags": ["household"]}])
    assert _effective(db) == [["business"], ["business"], ["household"]]
    assert _rows(db) == [("order", "business", "email"), ("line", "household", "email")]


def test_photo_channel_is_the_line_source(db):
    _apply(db, channel="photo", kind="receipt", id="photo:box:1", in_store=True, tags=["business"], lines=[
        {"name": "Widget, blue", "qty": 1, "tags": ["household"]}])
    assert sorted(_rows(db)) == [("line", "household", "photo"), ("order", "business", "photo")]


def test_unconfigured_event_tag_dropped_silently(db, capsys):
    result = _apply(db, lines=[{"name": "Widget, blue", "qty": 1, "tags": ["office"]}])
    assert result["outcome"] == "recorded"
    assert db.execute("SELECT count(*) FROM tag_link").fetchone()[0] == 0
    assert len(_untagged(capsys)) == 1


def test_existing_order_tag_write_keeps_outcome_skipped(db):
    _apply(db)
    result = _apply(db, id="email:box:2", kind="status", status="ORDERED",
                    lines=[{"name": "Widget, blue", "qty": 2, "tags": ["business"]}])
    assert result["outcome"] == "skipped"
    assert _rows(db) == [("line", "business", "email")]


def test_existing_order_tags_never_changed(db, capsys):
    _apply(db)
    run(capsys, "tag", "set", "example-store-EX-1001", "personal")
    _apply(db, id="email:box:2", kind="status", status="ORDERED", tags=["household"], lines=[
        {"name": "Widget, blue", "qty": 2, "tags": ["business"]}])
    assert _effective(db) == [["personal"]] * 3
    assert ("order", "household", "email") not in _rows(db)
    assert db.execute("SELECT count(*) FROM tag_link WHERE tag='business'").fetchone()[0] == 0


def test_existing_untagged_line_gains_event_tags(db, capsys):
    _apply(db)
    run(capsys, "tag", "set", "example-store-EX-1001:2", "personal")
    _apply(db, id="email:box:2", kind="status", status="ORDERED", lines=[
        {"name": "Widget, blue", "qty": 2, "tags": ["business"]}, {"name": "Gadget", "qty": 1, "tags": ["business"]}])
    assert _effective(db) == [["business"], ["business"], ["personal"]]


def test_existing_untagged_order_gains_event_order_tags(db):
    _apply(db)
    _apply(db, id="email:box:2", kind="status", status="ORDERED", tags=["household"])
    assert _rows(db) == [("order", "household", "email")]


def test_untagged_listed_and_cleared(db, capsys):
    _apply(db)
    rows = _untagged(capsys)
    assert len(rows) == 2
    first = rows[0]
    assert first["qty"] == 2 and first["item"] == "Widget, blue" and first["held_status"] is None
    assert first["store"] == "Example Store" and first["order_number"] == "EX-1001"
    assert first["order"] == "example-store-EX-1001" and first["created_at"]
    run(capsys, "tag", "set", first["uid"], "business")
    assert [r["item"] for r in _untagged(capsys)] == ["Gadget"]


def test_exempt_order_not_listed(db, capsys):
    _apply(db)
    db.execute("UPDATE purchase_order SET tag_exempt = 1")
    db.commit()
    assert _untagged(capsys) == []


def test_cancelled_line_not_listed_untagged(db, capsys):
    _apply(db)
    for uid in [r[0] for r in db.execute("SELECT id FROM unit WHERE order_line_id=(SELECT min(id) FROM order_line)")]:
        inv_db.write(db, "unit_event", "insert", {"unit_id": uid, "at": "2026-11-21T10:00:00",
                                                  "status": "CANCELLED", "source": "chat"})
    last = db.execute("SELECT id FROM unit ORDER BY id DESC LIMIT 1").fetchone()[0]
    inv_db.write(db, "unit_event", "insert", {"unit_id": last, "at": "2026-11-21T10:00:00",
                                              "status": "RECEIVED", "source": "chat"})
    db.commit()
    assert [r["item"] for r in _untagged(capsys)] == ["Gadget"]


def test_untagged_store_filter(db, capsys):
    _apply(db)
    assert len(_untagged(capsys, "--store", "Example Store")) == 2
    assert _untagged(capsys, "--store", "Other Store") == []

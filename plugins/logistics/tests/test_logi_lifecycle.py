import json
import sqlite3

import pytest

import logi
import logi_db

N1 = "1Z999AA10123456784"
N2 = "1Z999AA10123456795"


def run(capsys, *argv):
    code = logi.main(list(argv))
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out.strip() else None), (json.loads(cap.err) if cap.err.strip() else None)


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return out


def show(capsys, ref):
    return ok(capsys, "shipment", "show", ref)["shipment"]


def make_inventory(tmp_path, orders, short=False):
    folder = tmp_path / "inventory"
    folder.mkdir(exist_ok=True)
    conn = sqlite3.connect(folder / "inventory.db")
    if short:  # an inventory database missing the columns reconcile reads
        conn.execute("CREATE TABLE purchase_order (uid, label)")
    else:
        conn.execute("CREATE TABLE purchase_order (uid, label, order_number, received_on)")
        conn.executemany("INSERT INTO purchase_order VALUES (?, ?, ?, ?)", orders)
    conn.commit()
    conn.close()
    return folder / "inventory.db"


def test_receive_marks_delivered_and_condition(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-28T08:00")
    out = ok(capsys, "receive", N1, "--at", "2026-11-29T10:00", "--condition", "damaged", "--notes", "dented")
    assert out["received_at"] == "2026-11-29T10:00:00" and out["condition"] == "damaged"
    s = show(capsys, N1)
    assert s["status"] == "delivered" and s["delivered_at"] == "2026-11-29T10:00:00"
    assert s["received_at"] == "2026-11-29T10:00:00" and s["condition"] == "damaged" and s["notes"] == "dented"
    assert s["events"][0]["status"] == "delivered" and s["events"][0]["source"] == "hand"
    assert s["events"][0]["at"] == "2026-11-29T10:00:00"


def test_receive_defaults_and_no_extra_event_when_delivered(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "delivered", "--at", "2026-11-28T08:00")
    ok(capsys, "receive", N1)
    s = show(capsys, N1)
    assert s["condition"] == "ok" and s["received_at"]
    assert len(s["events"]) == 1


def test_receive_bad_condition_is_bad_input(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups")
    code, _, err = run(capsys, "receive", N1, "--condition", "melted")
    assert code == 2 and "error" in err


def test_ship_add_is_outbound_and_parses_cost(capsys):
    out = ok(capsys, "ship", "add", N1, "--carrier", "ups", "--to-label", "Sam", "--service", "Ground",
             "--cost", "$12.40", "--description", "mug", "--order", "A-1")
    s = show(capsys, out["uid"])
    assert s["direction"] == "out" and s["cost_cents"] == 1240 and s["service"] == "Ground"
    assert s["description"].startswith("To Sam") and "mug" in s["description"] and s["order_number"] == "A-1"
    ok(capsys, "ship", "add", N2, "--carrier", "ups", "--cost", "~$3.5" + "0")
    assert show(capsys, N2)["cost_cents"] == 350
    code, _, _ = run(capsys, "ship", "add", "1Z999AA10123456806", "--carrier", "ups", "--cost", "cheap")
    assert code == 2


def test_return_links_original_and_placeholder_number(capsys):
    orig = ok(capsys, "track", "add", N1, "--carrier", "ups", "--store", "EXAMPLE")["shipments"][0]["uid"]
    out = ok(capsys, "return", "add", "--of", N1, "--rma", "R-9", "--return-by", "2026-12-20")
    s = show(capsys, out["uid"])
    assert s["direction"] == "return" and s["return_of"] == orig and s["carrier"] == "other"
    assert s["tracking_number"] == "RETURN-" + orig[:8] and s["rma"] == "R-9"
    assert s["return_by"] == "2026-12-20"
    up = ok(capsys, "return", "update", out["uid"], "--number", N2, "--carrier", "ups",
            "--refund-status", "pending")
    assert up["shipment"]["tracking_number"] == N2 and up["shipment"]["carrier"] == "ups"
    assert up["shipment"]["refund_status"] == "pending" and up["shipment"]["return_of"] == orig


def test_return_with_number(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups")
    out = ok(capsys, "return", "add", "--of", N1, N2, "--carrier", "ups")
    assert show(capsys, out["uid"])["tracking_number"] == N2


def test_quote_list_cheapest_first(capsys):
    ok(capsys, "quote", "add", "--carrier", "usps", "--service", "old", "--price", "$1.00",
       "--from-zip", "11111", "--to-zip", "22222", "--weight-oz", "8")
    for service, price in (("b", "$9.00"), ("a", "$4.50"), ("c", "$6.25")):
        ok(capsys, "quote", "add", "--carrier", "ups", "--service", service, "--price", price,
           "--from-zip", "11111", "--to-zip", "33333", "--weight-oz", "8", "--dims", "12x9x4", "--days", "3")
    out = ok(capsys, "quote", "list")
    assert [q["service"] for q in out["quotes"]] == ["a", "c", "b"]
    assert out["quotes"][0]["price_cents"] == 450 and out["quotes"][0]["is_estimate"] == 1
    assert len(ok(capsys, "quote", "list", "--last", "2")["quotes"]) == 2
    ok(capsys, "quote", "add", "--carrier", "ups", "--price", "$2.00")
    assert ok(capsys, "quote", "list")["quotes"][0]["is_estimate"] == 1


def test_quote_no_estimate_is_rejected(capsys):
    try:
        code = logi.main(["quote", "add", "--carrier", "ups", "--price", "$2.00", "--no-estimate"])
    except SystemExit as e:
        code = e.code
    capsys.readouterr()
    assert code == 2


def test_reconcile_without_inventory(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "delivered", "--at", "2026-11-28T08:00")
    out = ok(capsys, "reconcile")
    assert set(out) == {"inventory", "orders_without_shipment", "delivered_not_received",
                        "shipments_without_order", "dangling_refs", "returns_open"}
    assert out["inventory"] is False and out["orders_without_shipment"] == []
    assert out["shipments_without_order"] == [] and out["dangling_refs"] == []
    assert [r["tracking_number"] for r in out["delivered_not_received"]] == [N1]


def test_reconcile_matches_orders(capsys, tmp_path):
    u1, u2 = "a" * 32, "b" * 32
    make_inventory(tmp_path, [(u1, "P-1", "A-1", None), (u2, "P-2", "A-2", None), ("c" * 32, "P-3", "A-3", None),
                              ("d" * 32, "P-4", "A-4", "2026-11-01")])
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--order", "A-1")
    s2 = ok(capsys, "track", "add", N2, "--carrier", "ups")["shipments"][0]["uid"]
    ok(capsys, "shipment", "update", s2, "--order-ref", u2)
    ok(capsys, "track", "add", "1Z999AA10123456806", "--carrier", "ups", "--order", "ZZ-9")
    out = ok(capsys, "reconcile")
    assert out["inventory"] is True
    assert [o["label"] for o in out["orders_without_shipment"]] == ["P-3"]
    assert [r["tracking_number"] for r in out["shipments_without_order"]] == ["1Z999AA10123456806"]
    assert out["dangling_refs"] == []


def test_reconcile_reports_dangling_ref(capsys, tmp_path):
    make_inventory(tmp_path, [])
    s = ok(capsys, "track", "add", N1, "--carrier", "ups")["shipments"][0]["uid"]
    ok(capsys, "shipment", "update", s, "--order-ref", "f" * 32)
    out = ok(capsys, "reconcile")
    assert [r["uid"] for r in out["dangling_refs"]] == [s]
    assert out["shipments_without_order"] == []


def test_reconcile_returns_open(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups")
    a = ok(capsys, "return", "add", "--of", N1, "--refund-status", "pending")["uid"]
    b = ok(capsys, "return", "add", "--of", N1, N2, "--carrier", "ups", "--refund-status", "refunded")["uid"]
    out = ok(capsys, "reconcile")
    assert [r["uid"] for r in out["returns_open"]] == [a] and b not in str(out["returns_open"])


def test_reconcile_missing_column_degrades(capsys, tmp_path):
    make_inventory(tmp_path, [], short=True)
    out = ok(capsys, "reconcile")
    assert out["inventory"] is False


def test_reconcile_opens_inventory_readonly(capsys, tmp_path):
    path = make_inventory(tmp_path, [("a" * 32, "P-1", "A-1", None)])
    ok(capsys, "track", "add", N1, "--carrier", "ups")
    before = (path.stat().st_mtime_ns, path.read_bytes())
    ok(capsys, "reconcile")
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before
    assert not list(path.parent.glob("inventory.db-*"))
    conn = logi_db.connect()
    assert conn.execute("SELECT COUNT(*) FROM change_log WHERE table_name='purchase_order'").fetchone()[0] == 0
    conn.close()


def sqlite_count():
    conn = logi_db.connect()
    try:
        return conn.execute("SELECT count(*) FROM shipment").fetchone()[0]
    finally:
        conn.close()


def test_ship_add_sets_recipient_and_destination(capsys):
    out = ok(capsys, "ship", "add", N1, "--carrier", "ups", "--to-label", "Sam Rivera",
             "--destination-city", "Springfield", "--destination-state", "il")
    s = show(capsys, out["uid"])
    assert (s["recipient"], s["destination_city"], s["destination_state"]) == ("Sam Rivera", "Springfield", "IL")
    assert s["description"].startswith("To Sam Rivera")


@pytest.mark.parametrize("flag,value", [("--destination-city", "12 Main Street"),
                                        ("--destination-state", "Illinois1"), ("--destination-state", "T")])
def test_ship_add_rejects_address_like_destination(capsys, flag, value):
    code, _, err = run(capsys, "ship", "add", N1, "--carrier", "ups", flag, value)
    assert code == 2 and err["error"]
    assert sqlite_count() == 0

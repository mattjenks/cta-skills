import json

import logi
import logi_db

NOW = "2026-11-30T12:00:00"
N1, N2, N3 = "1Z999AA10123456784", "1Z999AA10123456795", "1Z999AA10123456806"


def run(capsys, *argv):
    code = logi.main(list(argv))
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out.strip() else None), (json.loads(cap.err) if cap.err.strip() else None)


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return out


def add(capsys, number, *extra):
    return ok(capsys, "track", "add", number, "--carrier", "ups", *extra)


def mon(capsys, *extra, now=NOW):
    return ok(capsys, "monitor", "--now", now, *extra)


def nums(rows):
    return [r["tracking_number"] for r in rows]


def sql(stmt, *params):
    conn = logi_db.connect()
    try:
        conn.execute(stmt, params)
        conn.commit()
    finally:
        conn.close()


def test_en_route_before_arrived_and_sorted_by_eta(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00", "--eta", "2026-12-03")
    add(capsys, N2, "--status", "in_transit", "--at", "2026-11-29T09:00", "--eta", "2026-12-02")
    add(capsys, N3, "--status", "in_transit", "--at", "2026-11-29T10:00")
    add(capsys, "9400111899223197428490", "--carrier", "usps", "--status", "delivered", "--at", "2026-11-30T09:00")
    out = mon(capsys)
    assert set(out) == {"now", "window_hours", "en_route", "arrived"}
    assert out["now"] == NOW and out["window_hours"] == 24.0
    assert nums(out["en_route"]) == [N2, N1, N3]
    assert nums(out["arrived"]) == ["9400111899223197428490"]
    row = out["en_route"][0]
    assert set(row) == {"uid", "recipient", "store", "carrier", "carrier_name", "tracking_number", "url",
                        "status", "status_detail", "location", "eta", "eta_source", "delivered_at",
                        "last_event_at", "age_hours", "flags", "direction", "package",
                        "destination_city", "destination_state"}
    assert row["age_hours"] == 27.0


def test_en_route_ties_by_latest_event_first(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00")
    add(capsys, N2, "--status", "in_transit", "--at", "2026-11-29T09:00")
    assert nums(mon(capsys)["en_route"]) == [N2, N1]


def test_arrived_window_boundary(capsys):
    add(capsys, N1, "--status", "delivered", "--at", "2026-11-29T12:00:00")
    add(capsys, N2, "--status", "delivered", "--at", "2026-11-29T11:59:59")
    assert nums(mon(capsys)["arrived"]) == [N1]


def test_date_only_delivered_counts_from_midnight(capsys):
    add(capsys, N1, "--status", "delivered", "--at", "2026-11-30")
    assert nums(mon(capsys)["arrived"]) == [N1]
    assert mon(capsys, now="2026-12-01T00:00:00")["arrived"][0]["delivered_at"] == "2026-11-30"
    assert mon(capsys, now="2026-12-01T00:00:01")["arrived"] == []


def test_received_package_leaves_the_board_inside_the_window(capsys):
    add(capsys, N1, "--status", "delivered", "--at", "2026-11-30T09:00")
    add(capsys, N2, "--status", "delivered", "--at", "2026-11-30T09:00")
    ok(capsys, "receive", N1, "--condition", "ok", "--at", "2026-11-30T10:00")
    out = mon(capsys)
    assert out["en_route"] == []
    assert nums(out["arrived"]) == [N2]
    assert nums(mon(capsys, "--direction", "all", "--collector")["arrived"]) == [N2]


def test_window_from_config(capsys, tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[logistics]\narrived_window_hours = 12\n")
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    add(capsys, N1, "--status", "delivered", "--at", "2026-11-29T23:59:59")
    add(capsys, N2, "--status", "delivered", "--at", "2026-11-30T01:00")
    out = mon(capsys)
    assert out["window_hours"] == 12.0
    assert nums(out["arrived"]) == [N2]


def test_filter_by_number_store_recipient(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00", "--store", "Acme", "--recipient", "alex")
    add(capsys, N2, "--status", "in_transit", "--at", "2026-11-29T08:00", "--store", "Acme", "--recipient", "sam")
    add(capsys, N3, "--status", "in_transit", "--at", "2026-11-29T08:00", "--store", "Other", "--recipient", "sam")
    assert sorted(nums(mon(capsys, "--store", "ACME")["en_route"])) == sorted([N1, N2])
    assert nums(mon(capsys, "--recipient", "SAM", "--store", "acme")["en_route"]) == [N2]
    assert sorted(nums(mon(capsys, "--store", "acme", "--store", "other")["en_route"])) == sorted([N1, N2, N3])
    assert nums(mon(capsys, "--number", "1z 999-aa1 01 2345 6784")["en_route"]) == [N1]
    assert sorted(nums(mon(capsys, "--number", N1, "--number", N3)["en_route"])) == sorted([N1, N3])
    assert mon(capsys, "--number", N1, "--store", "other")["en_route"] == []


def test_flags_late_stale_exception(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00", "--eta", "2026-11-29")
    add(capsys, N2, "--status", "in_transit", "--at", "2026-11-26T11:59:59")
    add(capsys, N3, "--status", "exception", "--at", "2026-11-29T08:00", "--eta", "2026-11-30")
    add(capsys, "9400111899223197428490", "--carrier", "usps")
    sql("UPDATE shipment SET created_at=? WHERE tracking_number=?", "2026-11-20T00:00:00", "9400111899223197428490")
    by = {r["tracking_number"]: r["flags"] for r in mon(capsys)["en_route"]}
    assert by[N1] == ["late"]
    assert by[N2] == ["stale"]
    assert by[N3] == ["exception"]
    assert by["9400111899223197428490"] == ["stale"]
    fresh = mon(capsys, now="2026-11-29T11:59:59")
    assert {r["tracking_number"]: r["flags"] for r in fresh["en_route"]}[N2] == []


def test_delivered_never_late(capsys):
    add(capsys, N1, "--status", "delivered", "--at", "2026-11-30T08:00", "--eta", "2026-11-28")
    assert mon(capsys)["arrived"][0]["flags"] == []


def test_returned_not_listed(capsys):
    add(capsys, N1, "--status", "returned", "--at", "2026-11-30T08:00")
    out = mon(capsys)
    assert out["en_route"] == [] and out["arrived"] == []


def test_archived_hidden(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00")
    ok(capsys, "shipment", "archive", N1)
    assert mon(capsys)["en_route"] == []


def test_rows_carry_carrier_url(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00")
    ok(capsys, "track", "add", "ZZ12345", "--carrier", "other")
    rows = {r["tracking_number"]: r for r in mon(capsys)["en_route"]}
    assert rows[N1]["url"].startswith("https://") and rows[N1]["carrier_name"]
    assert rows["ZZ12345"]["url"] is None


def test_default_board_covers_every_direction(capsys):
    add(capsys, N1, "--status", "in_transit", "--at", "2026-11-29T08:00")
    add(capsys, N2, "--status", "in_transit", "--at", "2026-11-29T08:00", "--direction", "out")
    assert sorted(nums(mon(capsys)["en_route"])) == sorted([N1, N2])
    assert nums(mon(capsys, "--direction", "in")["en_route"]) == [N1]
    assert nums(mon(capsys, "--direction", "out")["en_route"]) == [N2]
    assert sorted(nums(mon(capsys, "--direction", "all")["en_route"])) == sorted([N1, N2])

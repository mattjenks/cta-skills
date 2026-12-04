import json
from datetime import datetime, timedelta

import pytest

import logi
import logi_db

UPS = "1Z999AA10123456784"
AMBIGUOUS = "4201028200009261290113185417468510"  # validates for fedex and usps


def run(capsys, *argv):
    code = logi.main(list(argv))
    cap = capsys.readouterr()
    out = json.loads(cap.out) if cap.out.strip() else None
    err = json.loads(cap.err) if cap.err.strip() else None
    return code, out, err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return out


def rows(sql, *params):
    conn = logi_db.connect()
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def test_track_add_two_numbers(capsys):
    out = ok(capsys, "track", "add", UPS, "9400111899223197428490", "--carrier", "usps")
    assert [s["created"] for s in out["shipments"]] == [True, True]
    assert [s["carrier"] for s in out["shipments"]] == ["usps", "usps"]
    assert out["shipments"][0]["url"].startswith("https://tools.usps.com/")
    assert len(rows("SELECT * FROM shipment")) == 2


def test_track_add_normalizes_and_dedupes(capsys):
    first = ok(capsys, "track", "add", UPS)
    second = ok(capsys, "track", "add", "1z 999 aa1 01 2345 6784", "--description", "widgets")
    assert second["shipments"][0]["created"] is False
    assert second["shipments"][0]["uid"] == first["shipments"][0]["uid"]
    r = rows("SELECT tracking_number, description FROM shipment")
    assert r == [{"tracking_number": UPS, "description": "widgets"}]


def test_ambiguous_carrier_exits_2_with_candidates(capsys):
    code, out, err = run(capsys, "track", "add", AMBIGUOUS)
    assert code == 2
    assert "fedex" in err["error"] and "usps" in err["error"]
    assert rows("SELECT * FROM shipment") == []


def test_ambiguous_resolved_by_flag(capsys):
    out = ok(capsys, "track", "add", AMBIGUOUS, "--carrier", "usps")
    assert out["shipments"][0]["carrier"] == "usps"
    assert len(rows("SELECT * FROM shipment")) == 1


def test_unknown_number_needs_carrier(capsys):
    code, out, err = run(capsys, "track", "add", "NOTATRACKINGNUMBER")
    assert code == 2
    assert "carrier not recognized; pass --carrier (ups|fedex|usps|dhl|ontrac|amazon|other)" in err["error"]


def test_other_carrier_has_null_url(capsys):
    out = ok(capsys, "track", "add", "LOCAL-123", "--carrier", "other")
    assert out["shipments"][0]["url"] is None
    assert out["shipments"][0]["carrier"] == "other"
    assert ok(capsys, "link", "LOCAL123", "--carrier", "other") == {"url": None}


def test_old_event_does_not_roll_back(capsys):
    ok(capsys, "track", "add", UPS)
    ok(capsys, "event", "add", UPS, "--status", "delivered", "--at", "2026-12-02T15:00",
       "--source", "carrier_page", "--location", "Porch")
    out = ok(capsys, "event", "add", UPS, "--status", "in_transit", "--at", "2026-12-01T09:00",
             "--source", "email", "--location", "Depot")
    assert out["applied"] is False
    s = rows("SELECT status, location, delivered_at, last_event_at FROM shipment")[0]
    assert s == {"status": "delivered", "location": "Porch", "delivered_at": "2026-12-02T15:00:00",
                 "last_event_at": "2026-12-02T15:00:00"}
    assert rows("SELECT count(*) AS n FROM shipment_event")[0]["n"] == 2


def test_eta_source_rank(capsys):
    ok(capsys, "track", "add", UPS)
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--eta", "2026-12-05",
       "--source", "carrier_page", "--at", "2026-12-01T08:00")
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--eta", "2026-12-09",
       "--source", "email", "--at", "2026-12-01T09:00")
    s = rows("SELECT eta, eta_source FROM shipment")[0]
    assert s == {"eta": "2026-12-05", "eta_source": "carrier_page"}
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--eta", "2026-12-06",
       "--source", "carrier_page", "--at", "2026-12-01T10:00")
    assert rows("SELECT eta FROM shipment")[0]["eta"] == "2026-12-06"


def test_recipient_from_ship_to_hint(capsys, tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.toml"
    cfg.write_text('[[logistics.people]]\nlabel = "alex"\nmatch = ["Alex E"]\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    ok(capsys, "track", "add", UPS, "--ship-to", "Alex E, 1 Main St")
    assert rows("SELECT recipient FROM shipment")[0]["recipient"] == "alex"


def test_query_refuses_write(capsys):
    ok(capsys, "track", "add", UPS)
    out = ok(capsys, "query", "SELECT carrier FROM shipment")
    assert out["rows"] == [["ups"]]
    code, _, err = run(capsys, "query", "DELETE FROM shipment")
    assert code == 2
    code, _, err = run(capsys, "query", "SELECT 1; DELETE FROM shipment")
    assert code == 2
    assert len(rows("SELECT * FROM shipment")) == 1


def test_export_never_overwrites(capsys, tmp_path):
    ok(capsys, "track", "add", UPS, "--description", "=SUM(1)")
    folder = tmp_path / "out"
    out = ok(capsys, "export", "--csv", str(folder))
    assert out["exported"]["shipment"] == 1
    text = (folder / "shipment.csv").read_text()
    assert "'=SUM(1)" in text and ",=SUM(1)" not in text
    code, _, err = run(capsys, "export", "--csv", str(folder))
    assert code == 2 and "never overwrites" in err["error"]


def test_undo_reverts_track_add(capsys):
    ok(capsys, "track", "add", UPS)
    assert len(rows("SELECT * FROM shipment")) == 1
    ok(capsys, "undo")
    assert rows("SELECT * FROM shipment") == []


def test_detect_writes_nothing(capsys):
    out = ok(capsys, "detect", f"Your parcel {UPS} shipped")
    assert out["matches"][0]["number"] == UPS
    assert out["matches"][0]["carrier"] == "ups"
    assert out["matches"][0]["url"].startswith("https://")
    assert rows("SELECT * FROM shipment") == []
    assert rows("SELECT * FROM change_log") == []


def test_future_event_rejected(capsys):
    ok(capsys, "track", "add", UPS)
    future = (datetime.now() + timedelta(days=2)).isoformat(timespec="minutes")
    code, _, err = run(capsys, "event", "add", UPS, "--status", "delivered", "--at", future,
                       "--source", "email")
    assert code == 2 and "future" in err["error"]
    assert rows("SELECT * FROM shipment_event") == []
    code, _, err = run(capsys, "track", "add", "9400111899223197428490", "--carrier", "usps",
                       "--status", "in_transit", "--at", future)
    assert code == 2
    assert len(rows("SELECT * FROM shipment")) == 1


def test_shipment_show_list_update_archive(capsys):
    ok(capsys, "track", "add", UPS, "--status", "in_transit", "--at", "2026-12-01T08:00")
    ok(capsys, "event", "add", UPS, "--status", "out_for_delivery", "--at", "2026-12-01T09:00",
       "--source", "carrier_page")
    shown = ok(capsys, "shipment", "show", "1z999aa10123456784")["shipment"]
    assert shown["status"] == "out_for_delivery"
    assert [e["status"] for e in shown["events"]] == ["out_for_delivery", "in_transit"]
    assert shown["url"].startswith("https://www.ups.com/")
    ok(capsys, "shipment", "update", shown["uid"], "--store", "Example Store", "--notes", "n")
    assert len(ok(capsys, "shipment", "list", "--store", "Example Store")["shipments"]) == 1
    ok(capsys, "shipment", "archive", shown["uid"])
    assert ok(capsys, "shipment", "list")["shipments"] == []
    assert len(ok(capsys, "shipment", "list", "--archived")["shipments"]) == 1


def test_ref_on_two_carriers_asks_for_uid(capsys):
    ok(capsys, "track", "add", AMBIGUOUS, "--carrier", "usps")
    ok(capsys, "track", "add", AMBIGUOUS, "--carrier", "fedex")
    code, _, err = run(capsys, "shipment", "show", AMBIGUOUS)
    assert code == 2 and "uid" in err["error"]


def test_older_carrier_page_eta_beats_email_eta(capsys):
    ok(capsys, "track", "add", UPS)
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--eta", "2026-12-09",
       "--source", "email", "--at", "2026-12-01T12:00")
    ok(capsys, "event", "add", UPS, "--status", "pre_transit", "--eta", "2026-12-05",
       "--source", "carrier_page", "--at", "2026-12-01T08:00")
    s = rows("SELECT eta, eta_source, status FROM shipment")[0]
    assert s == {"eta": "2026-12-05", "eta_source": "carrier_page", "status": "in_transit"}


def test_older_same_rank_eta_does_not_replace(capsys):
    ok(capsys, "track", "add", UPS)
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--eta", "2026-12-09",
       "--source", "email", "--at", "2026-12-01T12:00")
    ok(capsys, "event", "add", UPS, "--status", "pre_transit", "--eta", "2026-12-05",
       "--source", "email", "--at", "2026-12-01T08:00")
    assert rows("SELECT eta FROM shipment")[0]["eta"] == "2026-12-09"


def test_track_add_future_at_without_status_rejected(capsys):
    future = (datetime.now() + timedelta(days=2)).isoformat(timespec="minutes")
    code, _, err = run(capsys, "track", "add", UPS, "--at", future)
    assert code == 2 and "future" in err["error"]
    assert rows("SELECT * FROM shipment") == []


def test_track_add_destination_kept_on_rerun(capsys):
    ok(capsys, "track", "add", UPS, "--direction", "out", "--destination-city", "Springfield",
       "--destination-state", "IL")
    ok(capsys, "track", "add", UPS, "--description", "widgets")
    assert rows("SELECT destination_city, destination_state FROM shipment") == [
        {"destination_city": "Springfield", "destination_state": "IL"}]


def test_shipment_update_sets_recipient_and_destination(capsys):
    uid = ok(capsys, "track", "add", UPS)["shipments"][0]["uid"]
    ok(capsys, "shipment", "update", uid, "--recipient", "Alex Chen", "--destination-city", "Springfield",
       "--destination-state", "IL")
    s = ok(capsys, "shipment", "show", uid)["shipment"]
    assert (s["recipient"], s["destination_city"], s["destination_state"]) == ("Alex Chen", "Springfield", "IL")


def test_shipment_update_destination_city_alone_ok_street_rejected(capsys):
    uid = ok(capsys, "track", "add", UPS)["shipments"][0]["uid"]
    ok(capsys, "shipment", "update", uid, "--destination-city", "Springfield")
    assert rows("SELECT destination_city, destination_state FROM shipment") == [
        {"destination_city": "Springfield", "destination_state": None}]
    code, _, err = run(capsys, "shipment", "update", uid, "--destination-city", "12 Main Street")
    assert code == 2 and err["error"]
    assert rows("SELECT destination_city FROM shipment") == [{"destination_city": "Springfield"}]


@pytest.mark.parametrize("argv", [
    ["event", "add", UPS, "--status", "in_transit", "--location", "12 Main St", "--source", "carrier_page"],
    ["event", "add", UPS, "--status", "in_transit", "--location", "Springfield, IL 62704", "--source",
     "carrier_page"],
    ["track", "add", UPS, "--status", "in_transit", "--location", "500 Oak Ave", "--source", "carrier_page"],
])
def test_carrier_page_location_with_digits_rejected(capsys, argv):
    if argv[0] == "event":
        ok(capsys, "track", "add", UPS)
    code, _, err = run(capsys, *argv)
    assert code == 2 and err["error"]
    assert rows("SELECT * FROM shipment_event") == []


def test_carrier_page_location_city_state_ok_and_email_unaffected(capsys):
    ok(capsys, "track", "add", UPS)
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--location", "Springfield, IL",
       "--source", "carrier_page")
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--location", "Dock 4", "--source", "email",
       "--at", "2026-01-01T00:00")
    assert len(rows("SELECT * FROM shipment_event")) == 2


def test_carrier_page_detail_with_digits_rejected_email_unaffected(capsys):
    ok(capsys, "track", "add", UPS)
    code, _, err = run(capsys, "event", "add", UPS, "--status", "in_transit", "--detail",
                       "Left at 500 Oak Ave", "--source", "carrier_page")
    assert code == 2 and err["error"]
    assert rows("SELECT * FROM shipment_event") == []
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--detail", "Arrived at facility",
       "--source", "carrier_page")
    ok(capsys, "event", "add", UPS, "--status", "in_transit", "--detail", "Box 12", "--source", "email",
       "--at", "2026-01-01T00:00")
    assert len(rows("SELECT * FROM shipment_event")) == 2


def test_track_add_no_status_carrier_page_street_location_rejected(capsys):
    ok(capsys, "track", "add", UPS)
    code, _, err = run(capsys, "track", "add", UPS, "--location", "500 Oak Ave", "--source", "carrier_page")
    assert code == 2 and err["error"]
    assert rows("SELECT location FROM shipment") == [{"location": None}]

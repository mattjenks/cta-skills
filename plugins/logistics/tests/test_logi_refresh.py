import json

import pytest

import logi
import logi_db

N1, N2, N3 = "1Z999AA10123456784", "1Z999AA10123456795", "1Z999AA10123456806"
SINCE = "2026-11-30T06:00:00"


def run(capsys, *argv):
    code = logi.main(list(argv))
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out.strip() else None), (json.loads(cap.err) if cap.err.strip() else None)


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return out


def set_event_created(carrier_at, created_at):
    conn = logi_db.connect()
    try:
        conn.execute("UPDATE shipment_event SET created_at=? WHERE at=? AND source='carrier_page'",
                     (created_at, carrier_at))
        conn.commit()
    finally:
        conn.close()


def add_board(capsys):
    for n, at in ((N1, "08"), (N2, "09"), (N3, "10")):
        ok(capsys, "track", "add", n, "--carrier", "ups", "--status", "in_transit", "--at", f"2026-11-29T{at}:00")


def page_event(capsys, number, at, created):
    ok(capsys, "event", "add", number, "--status", "in_transit", "--at", at, "--source", "carrier_page")
    set_event_created(at, created)


def report(capsys, *extra, browser="builtin"):
    return ok(capsys, "refresh", "report", "--since", SINCE, "--browser", browser, *extra)


def test_states(capsys):
    add_board(capsys)
    page_event(capsys, N1, "2026-11-29T20:00:00", "2026-11-30T09:00:00")
    page_event(capsys, N2, "2026-11-30T09:00:00", "2026-11-30T05:00:00")
    out = report(capsys, "--blocked", "1z-999aa1 0123456806")
    assert out["schema"] == "cta.logistics.refresh" and out["version"] == 1
    assert out["ok"] is True and out["errors"] == []
    assert out["browser"] == "builtin" and out["since"] == SINCE
    assert {r["tracking_number"]: r["refresh"] for r in out["rows"]} == {N1: "refreshed", N2: "unchanged", N3: "blocked"}
    assert out["counts"] == {"refreshed": 1, "unchanged": 1, "blocked": 1}
    assert set(out["rows"][0]) == {"uid", "tracking_number", "carrier", "direction", "refresh"}


def test_blocked_beats_refreshed_and_unknown_number_ignored(capsys):
    add_board(capsys)
    page_event(capsys, N1, "2026-11-29T20:00:00", "2026-11-30T09:00:00")
    out = report(capsys, "--blocked", N1, "--blocked", "1ZNOTONBOARD0000001")
    state = {r["tracking_number"]: r["refresh"] for r in out["rows"]}
    assert state[N1] == "blocked" and len(out["rows"]) == 3


def test_browser_none_blocks_every_row_even_with_no_rows(capsys):
    add_board(capsys)
    out = report(capsys, browser="none")
    assert [r["refresh"] for r in out["rows"]] == ["blocked"] * 3
    assert out["counts"] == {"refreshed": 0, "unchanged": 0, "blocked": 3}


def test_browser_none_empty_database(capsys):
    out = report(capsys, browser="none")
    assert out["rows"] == [] and out["browser"] == "none" and out["ok"] is True
    assert out["counts"] == {"refreshed": 0, "unchanged": 0, "blocked": 0}


def test_excludes_delivered_archived_and_numberless(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "delivered", "--at", "2026-11-29T08:00")
    ok(capsys, "track", "add", N2, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T09:00")
    ok(capsys, "shipment", "archive", N2)
    conn = logi_db.connect()
    try:
        logi_db.write(conn, "shipment", "insert", {"direction": "in", "carrier": "ups", "status": "pre_transit"})
        conn.commit()
    finally:
        conn.close()
    ok(capsys, "track", "add", N3, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T10:00")
    out = report(capsys)
    assert [r["tracking_number"] for r in out["rows"]] == [N3]


@pytest.mark.parametrize("argv", [
    ["--since", SINCE],
    ["--since", SINCE, "--browser", "firefox"],
    ["--browser", "builtin"],
    ["--since", "soon", "--browser", "builtin"],
    ["--since", "2026-11-30", "--browser", "builtin"],
])
def test_missing_or_bad_args_exit_2(capsys, argv):
    code, _, err = run(capsys, "refresh", "report", *argv)
    assert code == 2 and err["error"]


def test_row_without_carrier_url_is_left_out(capsys):
    ok(capsys, "track", "add", "ABC12345", "--carrier", "other", "--status", "in_transit", "--at", "2026-11-29T08:00")
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T09:00")
    out = report(capsys)
    assert [r["tracking_number"] for r in out["rows"]] == [N1]
    assert sum(out["counts"].values()) == 1


def test_filters_limit_rows_and_counts(capsys):
    add_board(capsys)
    ok(capsys, "shipment", "update", N2, "--store", "Example Store")
    out = report(capsys, "--number", "1z-999aa1 0123456795")
    assert [r["tracking_number"] for r in out["rows"]] == [N2]
    assert out["counts"] == {"refreshed": 0, "unchanged": 1, "blocked": 0}
    out = report(capsys, "--store", "example store")
    assert [r["tracking_number"] for r in out["rows"]] == [N2]

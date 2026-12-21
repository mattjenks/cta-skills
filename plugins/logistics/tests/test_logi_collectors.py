import json

import logi
import logi_db

CONFIG = """
[logistics]
[[logistics.mailboxes]]
label = "alex"
via = "gmail"
after_capture = "archive"

[[logistics.mailboxes]]
label = "sam"
via = "browser"
url = "https://mail.google.com/mail/u/0/d/EXAMPLE"
delegated = true
"""

NOW = "2026-11-30T12:00:00"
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


def seed_mail(rows):
    conn = logi_db.connect()
    try:
        for i, (mailbox, seen_at, outcome, action) in enumerate(rows):
            logi_db.write(conn, "mail_seen", "insert", {"mailbox": mailbox, "message_id": f"m{i}",
                                                        "seen_at": seen_at, "outcome": outcome, "action": action})
        conn.commit()
    finally:
        conn.close()


def use_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    monkeypatch.setenv("CTA_CONFIG", str(path))


def test_mail_summary_counts_since(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    seed_mail([
        ("alex", "2026-11-30T07:00:00", "captured", "archived"),
        ("alex", "2026-11-30T08:00:00", "updated", "trashed"),
        ("alex", "2026-11-30T09:00:00", "no_tracking", None),
        ("alex", "2026-11-30T10:00:00", "skipped", "kept"),
        ("alex", "2026-11-30T05:59:59", "captured", "archived"),  # before since
        ("sam", "2026-11-30T11:00:00", "captured", "kept"),
    ])
    out = ok(capsys, "mail", "summary", "--since", SINCE, "--informed", "alex=none")
    assert out["schema"] == "cta.logistics.scan" and out["version"] == 1
    assert out["ok"] is True and out["errors"] == [] and out["since"] == SINCE
    by = {m["label"]: m for m in out["mailboxes"]}
    assert list(by) == ["alex", "sam"]
    assert by["alex"] == {"label": "alex", "read": 4, "captured": 1, "updated": 1, "no_tracking": 1,
                          "skipped": 1, "archived": 1, "trashed": 1, "kept": 1, "reachable": True,
                          "informed": "none"}
    assert by["sam"]["read"] == 1 and by["sam"]["captured"] == 1 and by["sam"]["kept"] == 1
    assert by["sam"]["archived"] == 0 and by["sam"]["reachable"] is True


def test_mail_summary_unreachable_sets_not_ok(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    out = ok(capsys, "mail", "summary", "--since", SINCE, "--unreachable", "sam=login\nexpired",
             "--informed", "alex=none")
    assert out["ok"] is False
    by = {m["label"]: m for m in out["mailboxes"]}
    assert by["sam"]["reachable"] is False and by["alex"]["reachable"] is True
    assert len(out["errors"]) == 1 and "sam" in out["errors"][0] and "login" in out["errors"][0]
    assert "\n" not in out["errors"][0] and len(out["errors"][0]) <= 200


def seed_informed(mailbox, seen_at):
    conn = logi_db.connect()
    try:
        logi_db.write(conn, "mail_seen", "insert", {"mailbox": mailbox, "message_id": "usps1", "seen_at": seen_at,
                                                    "outcome": "captured", "action": "trashed", "kind": "informed"})
        conn.commit()
    finally:
        conn.close()


def test_mail_summary_reports_a_synced_informed_digest(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    seed_informed("alex", "2026-11-30T07:00:00")
    out = ok(capsys, "mail", "summary", "--since", SINCE)
    by = {m["label"]: m for m in out["mailboxes"]}
    assert out["ok"] is True and by["alex"]["informed"] == "synced" and by["sam"]["informed"] is None


def test_mail_summary_flags_a_skipped_informed_step(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    seed_informed("alex", "2026-11-29T07:00:00")  # yesterday's sync does not count
    out = ok(capsys, "mail", "summary", "--since", SINCE)
    assert out["ok"] is False
    assert {m["label"]: m["informed"] for m in out["mailboxes"]} == {"alex": "not_run", "sam": None}
    assert len(out["errors"]) == 1 and "alex" in out["errors"][0] and "Informed Delivery" in out["errors"][0]


def test_mail_summary_reports_a_failed_informed_parse(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    out = ok(capsys, "mail", "summary", "--since", SINCE, "--informed", "alex=failed")
    assert out["ok"] is False and out["mailboxes"][0]["informed"] == "failed"
    assert len(out["errors"]) == 1 and "did not parse" in out["errors"][0]


def test_mail_summary_rejects_a_bad_informed_value(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    code, _, err = run(capsys, "mail", "summary", "--since", SINCE, "--informed", "alex=maybe")
    assert code == 2 and "informed" in json.dumps(err)


def test_mail_summary_skips_informed_for_an_unreachable_mailbox(capsys, tmp_path, monkeypatch):
    use_config(tmp_path, monkeypatch)
    out = ok(capsys, "mail", "summary", "--since", SINCE, "--unreachable", "alex=down")
    assert out["mailboxes"][0]["informed"] is None and len(out["errors"]) == 1


def add_board(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T08:00")
    ok(capsys, "track", "add", N2, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T09:00")
    ok(capsys, "track", "add", N3, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T10:00")


def test_monitor_collector_wraps_board(capsys):
    add_board(capsys)
    out = ok(capsys, "monitor", "--now", NOW, "--collector")
    assert out["schema"] == "cta.logistics.board" and out["version"] == 1
    assert out["ok"] is True and out["errors"] == []
    assert {"now", "window_hours", "en_route", "arrived"} <= set(out)
    assert len(out["en_route"]) == 3


def test_monitor_collector_has_no_refresh_state(capsys):
    add_board(capsys)
    out = ok(capsys, "monitor", "--now", NOW, "--collector")
    assert all("refresh" not in r for r in out["en_route"])


def test_monitor_refresh_flags_are_gone(capsys):
    add_board(capsys)
    for flags in (["--blocked", N1], ["--refreshed-since", SINCE]):
        code, _, _ = run(capsys, "monitor", "--collector", *flags)
        assert code == 2


def test_monitor_plain_output_unchanged(capsys):
    add_board(capsys)
    out = ok(capsys, "monitor", "--now", NOW)
    assert set(out) == {"now", "window_hours", "en_route", "arrived"}
    assert all("refresh" not in r for r in out["en_route"])


def test_monitor_rows_carry_destination(capsys):
    ok(capsys, "track", "add", N1, "--carrier", "ups", "--direction", "out", "--destination-city", "Portland",
       "--destination-state", "OR", "--status", "in_transit", "--at", "2026-11-29T08:00")
    ok(capsys, "track", "add", N2, "--carrier", "ups", "--status", "in_transit", "--at", "2026-11-29T09:00")
    out = ok(capsys, "monitor", "--now", NOW, "--direction", "all")
    by = {r["tracking_number"]: r for r in out["en_route"]}
    assert (by[N1]["destination_city"], by[N1]["destination_state"]) == ("Portland", "OR")
    assert (by[N2]["destination_city"], by[N2]["destination_state"]) == (None, None)

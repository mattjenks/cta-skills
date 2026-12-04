import json
from datetime import date, timedelta

import pytest

import logi
import logi_db

CONFIG = """
[logistics]
[[logistics.mailboxes]]
label = "alex"
via = "gmail"
default_for = "alex"
after_capture = "archive"

[[logistics.mailboxes]]
label = "sam"
via = "browser"
url = "https://mail.google.com/mail/u/0/d/EXAMPLE"
after_capture = "trash"
delegated = true

[[logistics.mailboxes]]
label = "roam"
via = "browser"
url = "https://mail.google.com/mail/u/0/d/EXAMPLE2"

[[logistics.mailboxes]]
label = "trashy"
via = "gmail"
after_capture = "trash"
"""


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    monkeypatch.setenv("CTA_CONFIG", str(path))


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


def seen(capsys, mailbox, mid, outcome="captured"):
    return ok(capsys, "mail", "seen", mailbox, mid, "--outcome", outcome)


def put(mailbox, mid, seen_at, outcome="captured", action=None):
    conn = logi_db.connect()
    try:
        logi_db.write(conn, "mail_seen", "insert", {"mailbox": mailbox, "message_id": mid,
                      "seen_at": seen_at, "outcome": outcome, "action": action})
        conn.commit()
    finally:
        conn.close()


def test_mailbox_list(capsys):
    out = ok(capsys, "mailbox", "list")
    assert [m["label"] for m in out["mailboxes"]] == ["alex", "sam", "roam", "trashy"]
    sam = out["mailboxes"][1]
    assert sam == {"label": "sam", "via": "browser", "url": "https://mail.google.com/mail/u/0/d/EXAMPLE",
                   "default_for": None, "policy": "keep", "delegated": True}
    assert out["mailboxes"][0]["policy"] == "archive"


def test_check_splits_new_and_seen(capsys):
    seen(capsys, "alex", "m1")
    out = ok(capsys, "mail", "check", "alex", "m1", "m2")
    assert out == {"new": ["m2"], "seen": ["m1"]}


def test_seen_is_idempotent(capsys):
    assert seen(capsys, "alex", "m1") == {"recorded": True}
    assert seen(capsys, "alex", "m1", "skipped") == {"recorded": False}
    r = rows("SELECT outcome FROM mail_seen")
    assert r == [{"outcome": "captured"}]


def test_policy_keep_until_captured(capsys):
    assert ok(capsys, "mail", "policy", "alex")["action"] == "archive"
    assert ok(capsys, "mail", "policy", "alex", "m1")["action"] == "keep"
    seen(capsys, "alex", "m1", "no_tracking")
    assert ok(capsys, "mail", "policy", "alex", "m1")["action"] == "keep"


def test_policy_archive_after_captured(capsys):
    seen(capsys, "alex", "m1")
    seen(capsys, "alex", "m2", "updated")
    for m in ("m1", "m2"):
        out = ok(capsys, "mail", "policy", "alex", m)
        assert out["mailbox"] == "alex" and out["action"] == "archive" and out["reason"]
    seen(capsys, "trashy", "m1")
    assert ok(capsys, "mail", "policy", "trashy", "m1")["action"] == "trash"


def test_browser_mailbox_without_delegated_flag_is_keep(capsys):
    seen(capsys, "roam", "m1")
    assert ok(capsys, "mail", "policy", "roam", "m1")["action"] == "keep"
    code, _, err = run(capsys, "mail", "done", "roam", "m1", "--action", "archived")
    assert code == 2 and err["error"]


def test_delegated_trash_config_is_keep_and_done_refuses(capsys):
    seen(capsys, "sam", "m1")
    assert ok(capsys, "mail", "policy", "sam", "m1")["action"] == "keep"
    for action in ("trashed", "archived"):
        code, _, err = run(capsys, "mail", "done", "sam", "m1", "--action", action)
        assert code == 2 and err["error"]
    assert rows("SELECT action FROM mail_seen") == [{"action": None}]
    assert ok(capsys, "mail", "done", "sam", "m1", "--action", "kept")["action"] == "kept"


def test_done_records_and_refuses_mismatch(capsys):
    seen(capsys, "alex", "m1")
    code, _, _ = run(capsys, "mail", "done", "alex", "m1", "--action", "trashed")
    assert code == 2
    assert rows("SELECT action FROM mail_seen") == [{"action": None}]
    ok(capsys, "mail", "done", "alex", "m1", "--action", "archived")
    assert rows("SELECT action FROM mail_seen") == [{"action": "archived"}]


def test_done_refuses_unrecorded_message(capsys):
    code, _, err = run(capsys, "mail", "done", "alex", "nope", "--action", "kept")
    assert code == 2 and err["error"]
    assert rows("SELECT * FROM mail_seen") == []


def test_since_window_floor_14_days(capsys):
    today = date(2026, 12, 1)
    base = ("mail", "since", "alex", "--today", today.isoformat())
    assert ok(capsys, *base) == {"since": "2026-11-17"}
    put("alex", "old", "2026-10-01T09:00:00")
    assert ok(capsys, *base) == {"since": "2026-11-17"}
    put("alex", "new", "2026-11-25T09:00:00")
    assert ok(capsys, *base) == {"since": "2026-11-24"}


def test_unknown_mailbox_exit_2(capsys):
    for argv in (("mail", "check", "zed", "m1"), ("mail", "seen", "zed", "m1", "--outcome", "captured"),
                 ("mail", "policy", "zed"), ("mail", "actions", "zed"), ("mail", "since", "zed"),
                 ("mail", "done", "zed", "m1", "--action", "kept")):
        code, _, err = run(capsys, *argv)
        assert code == 2 and "zed" in err["error"], argv
    assert rows("SELECT * FROM mail_seen") == []


def test_actions_lists_only_captured_without_action(capsys):
    seen(capsys, "alex", "c1")
    seen(capsys, "alex", "u1", "updated")
    seen(capsys, "alex", "n1", "no_tracking")
    seen(capsys, "alex", "d1")
    ok(capsys, "mail", "done", "alex", "d1", "--action", "archived")
    out = ok(capsys, "mail", "actions", "alex")
    assert out == {"mailbox": "alex", "actions": [{"message_id": "c1", "action": "archive"},
                                                  {"message_id": "u1", "action": "archive"}]}
    seen(capsys, "sam", "s1")
    assert ok(capsys, "mail", "actions", "sam")["actions"] == [{"message_id": "s1", "action": "keep"}]


def _release_rows():
    put("alex", "old", "2026-11-20T09:00:00", "no_tracking")
    put("alex", "mid", "2026-12-02T09:00:00", "no_tracking")
    put("alex", "cap", "2026-12-02T10:00:00", "captured")


def test_release_clears_no_tracking_since(capsys):
    _release_rows()
    out = ok(capsys, "mail", "release", "alex", "--since", "2026-12-01")
    assert out == {"mailbox": "alex", "since": "2026-12-01", "outcome": "no_tracking", "released": 1,
                   "message_ids": ["mid"], "search_from": "2026-12-01"}
    assert sorted(r["message_id"] for r in rows("SELECT message_id FROM mail_seen")) == ["cap", "old"]
    assert ok(capsys, "mail", "check", "alex", "old", "mid", "cap") == {"new": ["mid"], "seen": ["old", "cap"]}
    assert rows("SELECT op FROM change_log WHERE table_name='mail_seen' AND op='delete'") == [{"op": "delete"}]


def test_release_dry_run_deletes_nothing(capsys):
    _release_rows()
    out = ok(capsys, "mail", "release", "alex", "--since", "2026-11-01", "--dry-run")
    assert out["released"] == 2 and sorted(out["message_ids"]) == ["mid", "old"]
    assert len(rows("SELECT * FROM mail_seen")) == 3
    assert rows("SELECT * FROM change_log WHERE op='delete'") == []


def test_release_skipped_only_when_named(capsys):
    put("alex", "s1", "2026-12-02T09:00:00", "skipped")
    put("alex", "n1", "2026-12-02T09:00:00", "no_tracking")
    assert ok(capsys, "mail", "release", "alex", "--since", "2026-12-01")["message_ids"] == ["n1"]
    out = ok(capsys, "mail", "release", "alex", "--since", "2026-12-01", "--outcome", "skipped")
    assert out["message_ids"] == ["s1"] and out["outcome"] == "skipped"
    assert rows("SELECT * FROM mail_seen") == []


def test_release_other_mailbox_untouched(capsys):
    put("alex", "a1", "2026-12-02T09:00:00", "no_tracking")
    put("trashy", "t1", "2026-12-02T09:00:00", "no_tracking")
    ok(capsys, "mail", "release", "alex", "--since", "2026-12-01")
    assert rows("SELECT message_id FROM mail_seen") == [{"message_id": "t1"}]


def test_mail_since_from_overrides(capsys):
    base = ("mail", "since", "alex", "--today", "2026-12-03")
    assert ok(capsys, *base, "--from", "2026-11-20") == {"since": "2026-11-20"}
    code, _, err = run(capsys, *base, "--from", "2026-12-09")
    assert code == 2 and err["error"]
    code, _, err = run(capsys, *base, "--from", "11/20/2026")
    assert code == 2 and err["error"]


@pytest.mark.parametrize("argv", [
    ("mail", "release", "alex"),
    ("mail", "release", "alex", "--since", "2999-01-01"),
    ("mail", "release", "alex", "--since", "12/01/2026"),
    ("mail", "release", "alex", "--since", "2026-12-01", "--outcome", "captured"),
    ("mail", "release", "alex", "--since", "2026-12-01", "--outcome", "updated"),
])
def test_release_rejects_bad_input(capsys, argv):
    _release_rows()
    code, _, err = run(capsys, *argv)
    assert code == 2 and err["error"]
    assert len(rows("SELECT * FROM mail_seen")) == 3


def test_release_unknown_mailbox_exits_2(capsys):
    code, _, err = run(capsys, "mail", "release", "zed", "--since", "2026-12-01")
    assert code == 2 and "zed" in err["error"]

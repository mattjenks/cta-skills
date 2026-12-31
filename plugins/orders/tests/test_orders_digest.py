"""`digest --out`: the file the daily digest renders. Dates are days from today."""
import json
import stat

import pytest

import orders_db
from test_orders_lists import day, make, run

ROW_KEYS = {"when", "person", "items", "due_on", "due_estimated", "status"}
KEYS = {"schema", "version", "ok", "errors", "rows", "more", "open", "undated", "waiting_on_them"}


def digest(capsys, tmp_path) -> dict:
    out = tmp_path / "orders.json"
    code, answer = run(capsys, "digest", "--out", str(out))
    assert (code, answer) == (0, {"ok": True, "out": str(out)})
    return json.loads(out.read_text())


def whens(doc: dict) -> list[tuple[str, str]]:
    return [(row["due_on"], row["when"]) for row in doc["rows"]]


def test_rows_run_overdue_then_week_then_next(conn, capsys, tmp_path):
    make(conn, due=8)                                                        # 1
    make(conn, due=7, status="printing", items=("wall hook",), due_estimated=1)  # 2
    make(conn, due=0)                                                        # 3
    make(conn, due=-1)                                                       # 4
    orders_db.write(conn, "item", "insert", {"order_id": 2, "description": "clip", "quantity": 2})
    orders_db.write(conn, "item", "insert", {"order_id": 2, "description": "tag", "quantity": 1})
    conn.commit()
    doc = digest(capsys, tmp_path)
    assert set(doc) == KEYS
    assert (doc["schema"], doc["version"], doc["ok"], doc["errors"]) == ("cta.orders.digest", 1, True, [])
    assert whens(doc) == [(day(-1), "overdue"), (day(0), "week"), (day(7), "week")]  # three due rows: no `next`
    assert doc["rows"][2] == {
        "when": "week", "person": "Sam Rivera", "items": ["wall hook", "clip (2)", "tag"],
        "due_on": day(7), "due_estimated": True, "status": "Printing"}


def test_today_plus_eight_is_next(conn, capsys, tmp_path):
    make(conn, due=8)
    assert whens(digest(capsys, tmp_path)) == [(day(8), "next")]


@pytest.mark.parametrize("due,later", [(0, 3), (1, 2), (2, 1), (3, 0), (4, 0)])
def test_next_fills_up_to_three_rows(conn, capsys, tmp_path, due, later):
    for _ in range(due):
        make(conn, due=1)
    for offset in (40, 10, 30, 20):
        make(conn, due=offset)
    rows = digest(capsys, tmp_path)["rows"]
    assert [r["due_on"] for r in rows if r["when"] == "next"] == [day(n) for n in (10, 20, 30)][:later]
    assert len(rows) == due + later


def test_delivered_order_is_counted_but_not_listed(conn, capsys, tmp_path):
    for due in (-3, 2, 20):
        make(conn, due=due, status="delivered")
    doc = digest(capsys, tmp_path)
    assert (doc["rows"], doc["open"]) == ([], 3)


def test_closed_and_cancelled_orders_are_left_out(conn, capsys, tmp_path):
    for status in ("closed", "cancelled"):
        make(conn, due=-1, status=status, waiting_on="them")
        make(conn, status=status)
    doc = digest(capsys, tmp_path)
    assert (doc["rows"], doc["open"], doc["undated"], doc["waiting_on_them"]) == ([], 0, 0, 0)


def test_counts(conn, capsys, tmp_path):
    make(conn, due=1, waiting_on="them")
    make(conn)
    make(conn, status="delivered", waiting_on="them")
    make(conn, due=60, waiting_on="nobody")
    make(conn, status="closed")
    doc = digest(capsys, tmp_path)
    assert (doc["open"], doc["undated"], doc["waiting_on_them"], doc["more"]) == (4, 2, 2, 0)


def test_more_than_25_rows(conn, capsys, tmp_path):
    for _ in range(27):
        make(conn, due=-1)
    doc = digest(capsys, tmp_path)
    assert (len(doc["rows"]), doc["more"], doc["open"]) == (25, 2, 27)


def test_no_database_gives_zero_counts_and_creates_nothing(capsys, tmp_path):
    doc = digest(capsys, tmp_path)
    assert doc == {"schema": "cta.orders.digest", "version": 1, "ok": True, "errors": [], "rows": [], "more": 0,
                   "open": 0, "undated": 0, "waiting_on_them": 0}
    assert not orders_db.orders_dir().exists()


PHONE, EMAIL, STREET = "555-123-4567", "sam@example.com", "12 Example Street"
SECRET = f"{PHONE} {EMAIL} {STREET}"


@pytest.mark.parametrize("text", [
    f"hook {PHONE} {EMAIL}",
    "hook https://wa.me/15551234567",
    "hook (555) 123\n4567",
    "hook www.example.com/?e=sam@example.com",
    "hook HTTPS://WA.ME/15551234567",
    "hook 555\u200b-123-4567 sam\u200b@example.com",
    "hook ht\u200btps://wa.me/15551234567 sam\x00@example.com",
    "hook 555 \u200b 123 \u200b 4567",
    "hook sam\ufe0f@example.com",
    "hook sam@exam\u034fple.com",
    "hook sam\u3164@example.com",
])
def test_no_contact_detail_or_note_leaves_the_database(conn, capsys, tmp_path, text):
    # Straight into the tables: `write` would refuse these.
    conn.execute("INSERT INTO print_order (display_name, asked_on, due_on, status, notes, occasion)"
                 " VALUES (?, ?, ?, 'requested', ?, ?)", (f"Sam {text}", day(), day(1), SECRET, SECRET))
    conn.execute("INSERT INTO item (order_id, description, special_requirements) VALUES (1, ?, ?)", (text, SECRET))
    conn.execute("INSERT INTO link (order_id, url, label) VALUES (1, ?, ?)",
                 ("https://example.com/inspired", SECRET))
    conn.execute("INSERT INTO photo (order_id, path, caption) VALUES (1, 'a.jpg', ?)", (SECRET,))
    conn.commit()
    doc = digest(capsys, tmp_path)
    assert set(doc) == KEYS and [set(r) for r in doc["rows"]] == [ROW_KEYS]
    assert doc["rows"][0]["items"][0].startswith("hook ") and "[left out]" in doc["rows"][0]["items"][0]
    body = json.dumps(doc).lower()
    for leaked in ("555", "123", "4567", "@", "example street", "http", "www.", "wa.me", "example.com", "a.jpg"):
        assert leaked not in body.replace(day(1), "").replace(day(), ""), leaked


@pytest.mark.parametrize("name", ["relative.json", "orders.txt", "existing.json", "link.json", "no/orders.json"])
def test_out_must_be_a_new_absolute_json_path(capsys, tmp_path, monkeypatch, name):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "existing.json").write_text("kept")
    (tmp_path / "link.json").symlink_to(tmp_path / "target.json")
    given = name if name == "relative.json" else str(tmp_path / name)
    code, answer = run(capsys, "digest", "--out", given)
    assert code == 2
    assert str(tmp_path) not in answer["error"] and name not in answer["error"]
    assert (tmp_path / "existing.json").read_text() == "kept"
    for absent in ("relative.json", "orders.txt", "target.json", "no"):
        assert not (tmp_path / absent).exists()


def test_the_new_file_has_mode_600(capsys, tmp_path):
    digest(capsys, tmp_path)
    assert stat.S_IMODE((tmp_path / "orders.json").stat().st_mode) == 0o600


def test_an_unreadable_value_is_not_repeated(conn, capsys, tmp_path):
    conn.execute("INSERT INTO print_order (display_name, asked_on, status)"
                 " VALUES (CAST(x'53616dff' AS TEXT), ?, 'requested')", (day(),))
    conn.commit()
    code, answer = run(capsys, "digest", "--out", str(tmp_path / "orders.json"))
    assert (code, answer) == (1, {"error": "database: cannot be read"})
    assert not (tmp_path / "orders.json").exists()

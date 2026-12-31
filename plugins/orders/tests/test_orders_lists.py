import json
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import pytest

import orders
import orders_capture
import orders_db


def day(offset: int = 0) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def make(conn, person="Sam Rivera", kind="sale", *, items=("widget",), status="requested", asked=0, due=None,
         on=0, **fields) -> int:
    """One order with its items. `asked`, `due` and `on` (the status date) are days from today."""
    order = orders_db.write(conn, "print_order", "insert", {
        "type": kind, "display_name": person, "asked_on": day(asked), "due_on": None if due is None else day(due),
        "waiting_on": "me", **fields})
    for description in items:
        orders_db.write(conn, "item", "insert", {"order_id": order, "description": description})
    orders_db.set_status(conn, order, status, day(on))
    conn.commit()
    return order


def move(conn, order: int, status: str, on: int = 0) -> None:
    orders_db.set_status(conn, order, status, day(on))
    conn.commit()


def put(conn, table: str, **values) -> int:
    row = orders_db.write(conn, table, "insert", values)
    conn.commit()
    return row


def item_of(conn, order: int) -> int:
    return conn.execute("SELECT MIN(id) FROM item WHERE order_id=?", (order,)).fetchone()[0]


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = orders.main(list(argv))
    printed = capsys.readouterr()
    return code, json.loads(printed.out if code == 0 else printed.err)


def listed(capsys, tmp_path, kind: str, *flags: str, **filters) -> dict:
    if filters:
        path = tmp_path / "filter.json"
        path.write_text(json.dumps({"schema": "cta.orders.filter", **filters}))
        flags = (*flags, "--file", str(path))
    code, answer = run(capsys, "list", kind, *flags)
    assert code == 0, answer
    return answer


def numbers(answer: dict) -> list[int]:
    return [row["order"] for row in answer["rows"]]


# ---- the open lists

def test_open_puts_overdue_first_then_dates_then_undated(conn, capsys, tmp_path):
    make(conn)                                   # 1 undated
    make(conn, due=10)                           # 2
    make(conn, due=-2)                           # 3 overdue
    make(conn, due=-5)                           # 4 overdue
    make(conn, kind="gift", due=10)              # 5 ties with 2
    make(conn, due=-9, status="closed")          # 6
    make(conn, due=-9, status="cancelled")       # 7
    answer = listed(capsys, tmp_path, "open")
    assert numbers(answer) == [4, 3, 2, 5, 1]
    assert (answer["list"], answer["total"], answer["shown"]) == ("open", 5, 5)
    assert "undated" not in answer and "cancelled" not in answer
    assert answer["rows"][0] == {
        "order": 4, "person": "Sam Rivera", "type": "sale", "items": ["widget"], "due_on": day(-5),
        "due_estimated": False, "overdue": True, "status": "requested", "waiting_on": "me"}


def test_sales_holds_only_open_sales(conn, capsys, tmp_path):
    make(conn)                                   # 1
    make(conn, kind="gift", due=1)               # 2
    make(conn, due=-1)                           # 3
    make(conn, due=1, status="closed")           # 4
    assert numbers(listed(capsys, tmp_path, "sales")) == [3, 1]


def test_gifts_are_dated_then_undated_by_asked_on(conn, capsys, tmp_path):
    make(conn, kind="gift", asked=-1, occasion="birthday")   # 1 undated
    make(conn, kind="gift", asked=-9)                        # 2 undated, asked earlier
    make(conn, kind="gift", due=20)                          # 3
    make(conn, kind="gift", due=4)                           # 4
    make(conn, kind="sale", due=1)                           # 5
    answer = listed(capsys, tmp_path, "gifts")
    assert numbers(answer) == [4, 3, 2, 1]
    assert (answer["rows"][3]["occasion"], answer["rows"][3]["asked_on"]) == ("birthday", day(-1))


def test_rnd_is_newest_activity_first(conn, capsys, tmp_path):
    for stamp in ("2026-01-02T00:00:00", "2026-03-01T00:00:00", "2026-02-01T00:00:00"):
        order = make(conn, kind="rnd")           # 1, 2, 3
        orders_db.write(conn, "print_order", "update", {"last_activity_at": stamp}, order)
    make(conn, kind="sale")                      # 4
    conn.commit()
    answer = listed(capsys, tmp_path, "rnd")
    assert numbers(answer) == [2, 3, 1]
    assert answer["rows"][0]["last_activity_at"] == "2026-03-01T00:00:00"


def test_delivered_and_late_is_not_overdue(conn, capsys, tmp_path):
    make(conn, due=-1, status="delivered")                   # 1
    make(conn, due=-1)                                       # 2 overdue, same date
    make(conn, kind="gift", due=-3, status="delivered")      # 3
    make(conn, kind="gift", due=-1)                          # 4 overdue
    answer = listed(capsys, tmp_path, "open")
    assert numbers(answer) == [2, 4, 3, 1]
    assert [r["overdue"] for r in answer["rows"]] == [True, True, False, False]
    assert numbers(listed(capsys, tmp_path, "gifts")) == [4, 3]


# ---- due

def test_due_takes_overdue_and_the_next_seven_days(conn, capsys, tmp_path):
    make(conn, due=7)                            # 1
    make(conn, due=8)                            # 2
    make(conn, due=0)                            # 3
    make(conn, due=-30)                          # 4
    make(conn, due=1, status="delivered")        # 5
    make(conn)                                   # 6 undated
    make(conn, status="closed")                  # 7
    make(conn, status="delivered")               # 8
    answer = listed(capsys, tmp_path, "due")
    assert numbers(answer) == [4, 3, 1]
    assert (answer["total"], answer["undated"]) == (3, 2)        # 6 and the delivered 8


# ---- finished

def test_finished_is_newest_first_and_counts_cancelled(conn, capsys, tmp_path):
    make(conn, status="closed", on=-5)           # 1
    make(conn, status="closed", on=-1)           # 2
    make(conn, kind="gift", status="closed", on=-20)         # 3
    make(conn, status="cancelled", on=-2)        # 4
    make(conn, "Dana Lee", status="cancelled", on=-2)        # 5
    make(conn)                                   # 6
    move(conn, 3, "requested", -10)
    move(conn, 3, "closed", 0)                   # the latest closed row dates it
    answer = listed(capsys, tmp_path, "finished")
    assert numbers(answer) == [3, 2, 1]
    assert [r["finished_on"] for r in answer["rows"]] == [day(), day(-1), day(-5)]
    assert answer["cancelled"] == 2
    filtered = listed(capsys, tmp_path, "finished", person="Sam", since=day(-3), until=day())
    assert numbers(filtered) == [3, 2] and filtered["cancelled"] == 1


def test_finished_filters_by_design_and_counts_cancelled_the_same_way(conn, capsys, tmp_path):
    make(conn, status="closed")                  # 1
    make(conn, status="closed")                  # 2 other design
    make(conn, status="cancelled")               # 3
    make(conn, status="cancelled")               # 4 no design
    for order, design_id in ((1, "d-one"), (2, "d-two"), (3, "d-one")):
        put(conn, "item_design", item_id=item_of(conn, order), design_id=design_id, title="Dragon lamp")
    answer = listed(capsys, tmp_path, "finished", design="d-one")
    assert (numbers(answer), answer["total"], answer["cancelled"]) == ([1], 1, 1)


def test_finished_rows_carry_dates_and_designs(conn, capsys, tmp_path):
    make(conn, status="closed", on=-2, items=("lamp", "stand"))  # 1
    make(conn, status="closed", on=-3)                           # 2 no design
    for item in (1, 2):
        put(conn, "item_design", item_id=item, design_id="d-one", title="Dragon lamp")
    rows = listed(capsys, tmp_path, "finished")["rows"]
    assert [(r["finished_on"], r["designs"]) for r in rows] == [
        (day(-2), [{"design_id": "d-one", "title": "Dragon lamp"}]), (day(-3), [])]


def test_reopened_order_leaves_the_finished_list(conn, capsys, tmp_path):
    make(conn, status="closed")                  # 1
    move(conn, 1, "printing")
    answer = listed(capsys, tmp_path, "finished")
    assert (numbers(answer), answer["total"], answer["cancelled"]) == ([], 0, 0)


# ---- missing, design, search, health

def test_missing_lists_open_orders_by_person(conn, capsys, tmp_path):
    make(conn, "Zelda Quill", "rnd")             # 1 lacks intended_use
    make(conn, "Dana Lee", "rnd")                # 2
    make(conn, "Sam Rivera", "rnd")              # 3 dropped
    make(conn, "Dana Lee", "sale", due=3)        # 4
    make(conn, "Dana Lee", "rnd", status="closed")           # 5
    put(conn, "not_needed", order_id=3, item_id=None, detail="intended_use")
    answer = listed(capsys, tmp_path, "missing")
    assert numbers(answer) == [2, 4, 1]
    for row in answer["rows"]:
        assert row["missing"] == orders_capture.missing_details(conn, row["order"])


def test_design_lists_every_order_with_it(conn, capsys, tmp_path):
    make(conn, status="closed", asked=-40)                   # 1
    make(conn)                                               # 2
    make(conn, "Dana Lee", "gift", status="cancelled")       # 3
    for order in (1, 3):
        put(conn, "item_design", item_id=item_of(conn, order), design_id="2026-12-01-dragon-lamp",
            title="Dragon lamp")
    answer = listed(capsys, tmp_path, "design", design="2026-12-01-dragon-lamp")
    assert numbers(answer) == [1, 3]
    assert [(r["person"], r["type"], r["asked_on"], r["status"]) for r in answer["rows"]] == [
        ("Sam Rivera", "sale", day(-40), "closed"), ("Dana Lee", "gift", day(), "cancelled")]
    assert answer["rows"][0]["designs"] == [{"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp"}]


def test_search_covers_names_items_notes_and_links(conn, capsys, tmp_path):
    make(conn, "Lampton Lee")                                # 1 name
    make(conn, items=("dragon LAMP",), status="closed")      # 2 item
    make(conn, notes="a lamp for the desk")                  # 3 note
    make(conn)                                               # 4 order link
    make(conn)                                               # 5 item link label
    make(conn)                                               # 6 no match
    make(conn, items=("cancelled lamp",), status="cancelled")        # 7 counted, not listed
    put(conn, "link", order_id=4, url="https://example.com/lamp")
    put(conn, "link", item_id=item_of(conn, 5), url="https://example.com/1", label="Lamp idea")
    assert numbers(listed(capsys, tmp_path, "search", text="lamp")) == [5, 4, 3, 2, 1]
    assert numbers(listed(capsys, tmp_path, "search", person="lee")) == [1]
    assert numbers(listed(capsys, tmp_path, "search", text="lamp", person="Sam")) == [5, 4, 3, 2]


def test_search_takes_percent_and_underscore_as_text(conn, capsys, tmp_path):
    make(conn, items=("100% infill",))           # 1
    make(conn, items=("1000 infill",))           # 2
    make(conn, items=("part_a",))                # 3
    make(conn, items=("partxa",))                # 4
    make(conn, items=("a\\b",))                  # 5
    assert numbers(listed(capsys, tmp_path, "search", text="100%")) == [1]
    assert numbers(listed(capsys, tmp_path, "search", text="t_a")) == [3]
    assert numbers(listed(capsys, tmp_path, "search", text="a\\b")) == [5]


def test_health_figures(conn, capsys, tmp_path):
    make(conn, kind="rnd", contact_id="c1")                  # 1 linked, missing intended_use
    make(conn, kind="rnd", customer_number="7")              # 2 linked, nothing missing
    put(conn, "not_needed", order_id=2, item_id=None, detail="intended_use")
    make(conn, due=5)                                        # 3 no person, missing
    make(conn, asked=-10, due=-4, status="delivered", on=-6)     # 4 on time, 4 days
    make(conn, asked=-20, due=-12, status="delivered", on=-10)   # 5 late, 10 days
    make(conn, asked=-9, status="delivered", on=-1)              # 6 undated, 8 days
    move(conn, 5, "closed")
    item = item_of(conn, 2)
    for label, role, reason in (("a", "prototype", None), ("b", "prototype", None), ("c", "reprint", "warped"),
                                ("d", "final", None)):
        put(conn, "item_job", item_id=item, job_label=label, role=role, reason=reason)
    answer = listed(capsys, tmp_path, "health")
    assert answer["no_person"] == 3                          # 3, 4, 6 and not the closed 5
    assert answer["missing_details"] == 4                    # 1, 3, 4, 6
    assert answer["on_time"] == {"on_time": 1, "late": 1, "undated": 1, "share": 0.5}
    assert answer["median_days"] == 8
    assert answer["rows"] == [{"order": 2, "item": item, "description": "widget", "prototypes": 2, "reprints": 1}]
    assert (answer["total"], answer["shown"]) == (1, 1)


def test_health_of_nothing(conn, capsys, tmp_path):
    answer = listed(capsys, tmp_path, "health")
    assert answer["on_time"] == {"on_time": 0, "late": 0, "undated": 0, "share": None}
    assert answer["median_days"] is None and answer["total"] == 0


# ---- every list

def test_long_list_shows_25_and_the_total(conn, capsys, tmp_path):
    for _ in range(140):
        make(conn)
    answer = listed(capsys, tmp_path, "open")
    assert (answer["total"], answer["shown"], numbers(answer)) == (140, 25, list(range(1, 26)))
    everything = listed(capsys, tmp_path, "open", "--all")
    assert (everything["total"], everything["shown"], len(everything["rows"])) == (140, 140, 140)


@pytest.mark.parametrize("kind", ["open", "sales", "gifts", "rnd", "due", "finished", "missing", "health"])
def test_empty_answer_has_total_zero(conn, capsys, tmp_path, kind):
    answer = listed(capsys, tmp_path, kind)
    assert (answer["list"], answer["total"], answer["shown"], answer["rows"]) == (kind, 0, 0, [])


def test_filters_narrow_an_open_list(conn, capsys, tmp_path):
    make(conn, asked=-30)                        # 1
    make(conn, kind="gift")                      # 2
    make(conn, "Samantha Lee")                   # 3
    assert numbers(listed(capsys, tmp_path, "open", person="sam")) == [1, 2]
    assert numbers(listed(capsys, tmp_path, "open", type="gift")) == [2]
    assert numbers(listed(capsys, tmp_path, "open", since=day(-1))) == [2, 3]
    assert numbers(listed(capsys, tmp_path, "open", until=day(-1))) == [1]


@pytest.mark.parametrize("kind,filters,field", [
    ("open", {"text": "secret"}, "text"), ("sales", {"type": "gift"}, "type"), ("health", {"person": "Sam"}, "person"),
    ("design", {"design": "x", "since": "2026-01-01"}, "since")])
def test_filter_a_list_does_not_use_is_refused(conn, capsys, tmp_path, kind, filters, field):
    path = tmp_path / "filter.json"
    path.write_text(json.dumps({"schema": "cta.orders.filter", **filters}))
    code, answer = run(capsys, "list", kind, "--file", str(path))
    assert code == 2 and answer["error"].startswith(f"{field}:") and "secret" not in answer["error"]


@pytest.mark.parametrize("kind,filters,field", [
    ("open", {"secret": 1}, "file"), ("open", {"since": "secret"}, "since"), ("open", {"type": "secret"}, "type"),
    ("open", {"person": 5}, "person"), ("open", {"person": "--"}, "person"), ("design", {}, "design"),
    ("search", {}, "text")])
def test_bad_filters_are_refused(conn, capsys, tmp_path, kind, filters, field):
    path = tmp_path / "filter.json"
    path.write_text(json.dumps({"schema": "cta.orders.filter", **filters}))
    code, answer = run(capsys, "list", kind, "--file", str(path))
    assert code == 2 and answer["error"].startswith(f"{field}:") and "secret" not in answer["error"]


def test_lists_write_nothing(conn, capsys, tmp_path, monkeypatch):
    make(conn, due=-1)
    opened = []
    real = orders_db.connect

    def spy(*args, **kwargs):
        db = real(*args, **kwargs)
        opened.append((kwargs.get("readonly"), db))

        class Held:  # keeps the connection open so its change count can be read
            def __getattr__(self, name):
                return getattr(db, name)

            def close(self):
                pass

        return Held()

    monkeypatch.setattr(orders_db, "connect", spy)
    for argv in (("list", "open"), ("list", "missing"), ("list", "health"), ("list", "finished")):
        assert run(capsys, *argv)[0] == 0
    assert len(opened) == 4
    for readonly, db in opened:
        with closing(db):
            assert readonly is True and db.total_changes == 0


# ---- one order

def designs_file(tmp_path, designs: list[dict], *, minutes_old: int = 0, **fields):
    path = tmp_path / "designs.json"
    made = datetime.now(timezone.utc) - timedelta(minutes=minutes_old)
    path.write_text(json.dumps({"schema": "cta.fabrication.files", "schema_version": 1,
                                "created_at": made.isoformat(timespec="seconds"), "designs": designs, **fields}))
    return path


def design(design_id: str, *links) -> dict:
    return {"design_id": design_id, "title": "Dragon lamp", "license": None,
            "links": [{"url": url, "label": None, "role": role} for url, role in links],
            "final": [], "candidates": [], "missing": [], "ready": True}


@pytest.fixture
def linked(conn) -> int:
    """An order with its own link, an item link and two designs."""
    order = make(conn, due=-1, notes="for the desk", items=("dragon lamp", "stand"))
    item = item_of(conn, order)
    put(conn, "item_color", item_id=item, part="body", color="green")
    put(conn, "item_job", item_id=item, job_label="2026-11-29-widget", role="final")
    put(conn, "link", order_id=order, url="https://example.com/idea", role="inspiration")
    put(conn, "link", order_id=order, item_id=item, url="https://example.com/ref", label="size")
    for design_id in ("d-one", "d-two"):
        put(conn, "item_design", item_id=item, design_id=design_id, title="Dragon lamp")
    put(conn, "not_needed", order_id=order, item_id=None, detail="arrived_by")
    return order


def test_show_gives_the_order_in_full(conn, capsys, linked):
    code, answer = run(capsys, "show", str(linked))
    assert code == 0, answer
    assert (answer["order"], answer["person"], answer["type"], answer["status"], answer["notes"]) == (
        linked, "Sam Rivera", "sale", "requested", "for the desk")
    assert answer["overdue"] is True and answer["due_on"] == day(-1)
    first, second = answer["items"]
    assert (first["description"], second["description"]) == ("dragon lamp", "stand")
    assert first["colors"] == [{"part": "body", "color": "green"}]
    assert first["designs"] == [{"id": 1, "design_id": "d-one", "title": "Dragon lamp"},
                                {"id": 2, "design_id": "d-two", "title": "Dragon lamp"}]
    assert first["jobs"] == [
        {"id": 1, "job_label": "2026-11-29-widget", "role": "final", "reason": None, "checked": None}]
    assert [link["url"] for link in answer["links"]] == ["https://example.com/idea", "https://example.com/ref"]
    assert answer["photos"] == []
    assert [h["new_status"] for h in answer["history"]] == ["requested"]
    assert answer["not_needed"] == [{"id": 1, "detail": "arrived_by", "item": None}]
    assert answer["missing"] == orders_capture.missing_details(conn, linked)


def test_links_without_a_result_file_say_designs_are_not_checked(capsys, linked):
    code, answer = run(capsys, "links", str(linked))
    assert code == 0, answer
    assert answer["designs"] == "not checked"
    assert [(link["url"], link["role"], link["design_id"]) for link in answer["links"]] == [
        ("https://example.com/idea", "Inspiration", None), ("https://example.com/ref", None, None)]


def test_links_adds_each_designs_links_with_their_roles(capsys, tmp_path, linked):
    path = designs_file(tmp_path, [
        design("d-two", ("https://example.com/2", "reference")),
        design("d-other", ("https://example.com/other", "original")),
        design("d-one", ("https://example.com/m", "original"), ("https://example.com/p", "part"),
               ("https://example.com/r", "remix_of"), ("https://example.com/x", "something_new"))])
    code, answer = run(capsys, "links", str(linked), "--designs-file", str(path))
    assert code == 0, answer
    assert "designs" not in answer
    assert [(link["url"], link["role"], link["design_id"]) for link in answer["links"]][2:] == [
        ("https://example.com/m", "Source model", "d-one"), ("https://example.com/p", "Part", "d-one"),
        ("https://example.com/r", "Remix of", "d-one"), ("https://example.com/x", "something_new", "d-one"),
        ("https://example.com/2", "Reference", "d-two")]
    assert not path.exists()


def test_links_says_not_checked_when_the_file_leaves_a_design_out(capsys, tmp_path, linked):
    path = designs_file(tmp_path, [design("d-one")])
    code, answer = run(capsys, "links", str(linked), "--designs-file", str(path))
    assert code == 0 and answer["designs"] == "not checked"


@pytest.mark.parametrize("fields", [
    {"minutes_old": 11}, {"created_at": "secret"}, {"created_at": "2026-12-31T10:00:00"}, {"schema_version": 2},
    {"designs": "secret"}, {"designs": ["secret"]}, {"designs": [{"design_id": "d-one", "links": "secret"}]},
    {"designs": [{"design_id": "d-one", "links": [{"url": 5}]}]}])
def test_links_refuses_a_bad_or_old_result_file(capsys, tmp_path, linked, fields):
    path = designs_file(tmp_path, fields.pop("designs", []), **fields)
    code, answer = run(capsys, "links", str(linked), "--designs-file", str(path))
    assert code == 2 and answer["error"].startswith("designs-file:") and "secret" not in answer["error"]


@pytest.mark.parametrize("command", ["show", "links"])
def test_unknown_order_is_refused(conn, capsys, command):
    for number in ("99", "9" * 30):
        code, answer = run(capsys, command, number)
        assert code == 2 and answer["error"] == "order: no such order"


# ---- before there is a database

@pytest.mark.parametrize("kind,filters", [
    *((kind, {}) for kind in ("open", "sales", "gifts", "rnd", "due", "finished", "missing", "health")),
    ("design", {"design": "d-one"}), ("search", {"text": "lamp"})])
def test_list_with_no_database_is_empty_and_creates_nothing(capsys, tmp_path, monkeypatch, kind, filters):
    monkeypatch.chdir(tmp_path)
    answer = listed(capsys, tmp_path, kind, **filters)
    assert (answer["total"], answer["rows"]) == (0, [])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("command", ["show", "links"])
def test_one_order_with_no_database_is_unknown_and_creates_nothing(capsys, tmp_path, monkeypatch, command):
    monkeypatch.chdir(tmp_path)
    code, answer = run(capsys, command, "1")
    assert code == 2 and answer["error"] == "order: no such order"
    assert list(tmp_path.iterdir()) == []


def test_show_gives_each_row_the_id_that_remove_needs(conn, capsys, tmp_path, linked):
    put(conn, "photo", order_id=linked, path="photos/1/a.jpg", sha256="a")
    code, answer = run(capsys, "show", str(linked))
    assert code == 0, answer
    item = answer["items"][0]
    rows = [("link", answer["links"]), ("photo", answer["photos"]), ("item_design", item["designs"]),
            ("item_job", item["jobs"]), ("not_needed", answer["not_needed"])]
    path = tmp_path / "update.json"
    path.write_text(json.dumps({"schema": "cta.orders.update",
                                "remove": [{"table": table, "id": found[0]["id"]} for table, found in rows]}))
    code, answer = run(capsys, "update", str(linked), "--file", str(path))
    assert code == 0 and answer["changed"] == ["remove"], answer


def test_search_counts_the_cancelled_orders_that_match(conn, capsys, tmp_path):
    make(conn, items=("lamp",))                                      # 1
    make(conn, items=("lamp",), status="cancelled")                  # 2
    make(conn, "Dana Lee", items=("lamp",), status="cancelled")      # 3
    make(conn, items=("stand",), status="cancelled")                 # 4
    answer = listed(capsys, tmp_path, "search", text="lamp")
    assert (numbers(answer), answer["total"], answer["cancelled"]) == ([1], 1, 2)
    answer = listed(capsys, tmp_path, "search", text="lamp", person="Dana")
    assert (numbers(answer), answer["total"], answer["cancelled"]) == ([], 0, 1)
    assert listed(capsys, tmp_path, "search", person="Sam")["cancelled"] == 2
    assert listed(capsys, tmp_path, "search", text="vase")["cancelled"] == 0


@pytest.mark.parametrize("column", ["material", "special_requirements"])
def test_search_reads_the_item_details(conn, capsys, tmp_path, column):
    make(conn)                                                       # 1
    make(conn)                                                       # 2 no match
    orders_db.write(conn, "item", "update", {column: "glow PETG"}, item_of(conn, 1))
    conn.commit()
    assert numbers(listed(capsys, tmp_path, "search", text="petg")) == [1]

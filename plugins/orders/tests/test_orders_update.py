import json
from datetime import date, timedelta

import orders
import orders_db
import pytest

TABLES = ("print_order", "item", "item_color", "item_design", "item_job", "link", "photo", "status_change",
          "not_needed")


def run(capsys, *argv) -> tuple[int, dict]:
    """One command. Returns the exit code and the answer or the error."""
    code = orders.main([str(a) for a in argv])
    printed = capsys.readouterr()
    return code, json.loads(printed.out if code == 0 else printed.err)


def send(tmp_path, capsys, schema: str, fields: dict, *argv) -> tuple[int, dict]:
    path = tmp_path / "request.json"
    path.write_text(json.dumps({"schema": schema, **fields}))
    return run(capsys, *argv, path)


def add(tmp_path, capsys, *items: str, **fields) -> int:
    code, answer = send(tmp_path, capsys, "cta.orders.add", {
        "person": "Sam Rivera", "type": "sale", "items": [{"description": d} for d in items or ("dragon lamp",)],
        **fields}, "add", "--new", "--file")
    assert code == 0, answer
    return answer["order"]


def update(tmp_path, capsys, order: int, **fields) -> tuple[int, dict]:
    return send(tmp_path, capsys, "cta.orders.update", fields, "update", order, "--file")


def rows(conn, sql: str, *params) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def order_row(conn, order: int) -> dict:
    return rows(conn, "SELECT * FROM print_order WHERE id=?", order)[0]


def history(conn, order: int) -> list[dict]:
    return rows(conn, "SELECT old_status, new_status, on_date, note FROM status_change WHERE order_id=? ORDER BY id",
                order)


def snapshot(conn) -> dict:
    """Every row of every table except the change log."""
    return {t: rows(conn, f"SELECT * FROM {t} ORDER BY id") for t in TABLES}


def today(days_ago: int = 0) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


# ---------------------------------------------------------------- order fields and status

def test_type_change_keeps_history_and_links(conn, tmp_path, capsys):
    order = add(tmp_path, capsys, occasion="birthday", links=[{"url": "https://example.com/m/1", "item": 1}])
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, type="rnd")
    assert code == 0, answer
    assert answer["order"] == order and answer["changed"] == ["type"]
    assert answer["missing"] == [{"detail": "intended_use", "item": before["item"][0]["id"]}]
    assert answer["left_out"] == [] and answer["safety"] == []
    after = snapshot(conn)
    assert order_row(conn, order)["type"] == "rnd" and order_row(conn, order)["occasion"] == "birthday"
    for table in ("item", "link", "status_change"):
        assert after[table] == before[table]


def test_fields_change_and_null_clears(conn, tmp_path, capsys):
    order = add(tmp_path, capsys, occasion="birthday", due_on="2099-03-03")
    code, answer = update(tmp_path, capsys, order, person="Dana Lee", occasion=None, due_on=None,
                          due_estimated=True, notes="call 804-555-0100")
    assert code == 0, answer
    assert answer["left_out"] == ["notes"]
    assert sorted(answer["changed"]) == ["due_estimated", "due_on", "notes", "occasion", "person"]
    row = order_row(conn, order)
    assert (row["display_name"], row["occasion"], row["due_on"], row["due_estimated"], row["notes"]) == (
        "Dana Lee", None, None, 1, "call [left out]")


@pytest.mark.parametrize("fields,field", [
    ({"person": None}, "person"), ({"person": " "}, "person"), ({"type": None}, "type"),
    ({"type": "loan_zz"}, "order_type"), ({"asked_on": None}, "asked_on"), ({"asked_on": "2099-01-01"}, "asked_on"),
    ({"due_on": "soon_zz"}, "due_on"), ({"colour_zz": "x"}, "file"), ({"waiting_on": "zz"}, "waiting_on"),
    ({"status": "lost_zz"}, "order_status"), ({"status": None}, "status"),
    ({"status": "ready", "status_on": "2099-01-01"}, "status_on"), ({"status_on": "2026-12-01"}, "status"),
    ({"status_note": "x"}, "status")])
def test_bad_update_is_refused_and_changes_nothing(conn, tmp_path, capsys, fields, field):
    order = add(tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, **{"notes": "new", **fields})
    assert code == 2 and answer["error"].startswith(field), answer
    assert "zz" not in answer["error"]
    assert snapshot(conn) == before


@pytest.mark.parametrize("order", [99, 10**30, 0])
def test_unknown_order_is_refused(tmp_path, capsys, order):
    code, answer = update(tmp_path, capsys, order, notes="x")
    assert code == 2 and answer["error"].lower().startswith("order"), answer


def test_every_status_change_is_kept_with_its_date(conn, tmp_path, capsys):
    order = add(tmp_path, capsys, asked_on=today(9))
    steps = [("designing", today(5)), ("delivered", today(3)), ("requested", today(2)), ("on_hold", None)]
    for status, on in steps:
        fields = {"status": status} if on is None else {"status": status, "status_on": on}
        code, answer = update(tmp_path, capsys, order, **fields, status_note="note")
        assert code == 0 and "status" in answer["changed"], answer
    assert [(h["new_status"], h["on_date"], h["note"]) for h in history(conn, order)[1:]] == [
        ("designing", today(5), "note"), ("delivered", today(3), "note"), ("requested", today(2), "note"),
        ("on_hold", today(), "note")]
    assert order_row(conn, order)["status"] == "on_hold"


def test_the_same_status_again_adds_no_history(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, status="requested")
    assert code == 0 and answer["changed"] == [], answer
    assert len(history(conn, order)) == 1


def test_status_closed_is_refused_by_update(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, status="closed")
    assert (code, answer) == (2, {"error": "status: use close"})
    assert order_row(conn, order)["status"] == "requested" and len(history(conn, order)) == 1


def test_waiting_on_rules(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)

    def waiting(**fields) -> str:
        code, answer = update(tmp_path, capsys, order, **fields)
        assert code == 0, answer
        return order_row(conn, order)["waiting_on"]

    assert waiting(waiting_on="them") == "them"
    assert waiting(status="designing") == "them"
    assert waiting(status="cancelled") == "nobody"
    assert waiting(waiting_on="them") == "nobody"
    assert waiting(status="printing") == "me"
    assert waiting(status="cancelled", waiting_on="them") == "nobody"
    assert waiting(status="printing", waiting_on="them") == "them"


# ---------------------------------------------------------------- items, links, photos, not needed

def item_ids(conn, order: int) -> list[int]:
    return [r["id"] for r in rows(conn, "SELECT id FROM item WHERE order_id=? ORDER BY id", order)]


def picture(tmp_path, name: str = "lamp.jpg", data: bytes = b"picture"):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_items_change_and_a_new_one_is_added(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [first] = item_ids(conn, order)
    code, answer = update(tmp_path, capsys, order, items=[
        {"id": first, "quantity": 2, "material": "PLA", "colors": [{"part": "body", "color": "green"}]},
        {"description": "stand sam@example.com"}])
    assert code == 0, answer
    assert answer["changed"] == ["items"] and answer["left_out"] == ["description"]
    assert rows(conn, "SELECT description, quantity, material FROM item ORDER BY id") == [
        {"description": "dragon lamp", "quantity": 2, "material": "PLA"},
        {"description": "stand [left out]", "quantity": None, "material": None}]
    assert rows(conn, "SELECT item_id, part, color FROM item_color") == [
        {"item_id": first, "part": "body", "color": "green"}]


def test_item_values_are_cleared_and_colors_replaced(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [first] = item_ids(conn, order)
    update(tmp_path, capsys, order, items=[{"id": first, "quantity": 2, "colors": [{"color": "red"}]}])
    code, answer = update(tmp_path, capsys, order, items=[{"id": first, "quantity": None}])
    assert code == 0 and answer["changed"] == ["items"], answer
    assert rows(conn, "SELECT quantity FROM item") == [{"quantity": None}]
    assert rows(conn, "SELECT color FROM item_color") == [{"color": "red"}]
    assert update(tmp_path, capsys, order, items=[{"id": first, "colors": [{"color": "blue"}]}])[0] == 0
    assert rows(conn, "SELECT color FROM item_color") == [{"color": "blue"}]
    assert update(tmp_path, capsys, order, items=[{"id": first, "colors": None}])[0] == 0
    assert rows(conn, "SELECT color FROM item_color") == []


@pytest.mark.parametrize("entry,field", [
    ({"id": 999}, "items.id"), ({"id": "one_zz"}, "items.id"), ({"id": True}, "items.id"),
    ({"description": None, "id": "FIRST"}, "items.description"), ({"quantity": 2}, "items.description"),
    ({"id": "FIRST", "colour_zz": 1}, "items")])
def test_bad_item_entry_is_refused(conn, tmp_path, capsys, entry, field):
    order = add(tmp_path, capsys)
    if entry.get("id") == "FIRST":
        entry = {**entry, "id": item_ids(conn, order)[0]}
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, notes="new", items=[entry])
    assert code == 2 and answer["error"].startswith(field) and "zz" not in answer["error"], answer
    assert snapshot(conn) == before


def test_another_orders_item_cannot_be_changed(conn, tmp_path, capsys):
    order, other = add(tmp_path, capsys), add(tmp_path, capsys, "widget")
    [theirs] = item_ids(conn, other)
    code, answer = update(tmp_path, capsys, order, items=[{"id": theirs, "quantity": 5}])
    assert code == 2 and answer["error"].startswith("items.id"), answer
    for key, entry in (("links", {"url": "https://example.com/m/1"}), ("not_needed", {"detail": "size"}),
                       ("photos", {"path": picture(tmp_path)}), ("jobs", {"label": "widget-1", "role": "final"})):
        code, answer = update(tmp_path, capsys, order, **{key: [{**entry, "item": theirs}]})
        assert code == 2 and answer["error"].startswith(f"{key}.item"), answer
    assert rows(conn, "SELECT id FROM link UNION ALL SELECT id FROM photo UNION ALL SELECT id FROM item_job") == []


def test_links_photos_and_not_needed_are_added(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [first] = item_ids(conn, order)
    fields = {"links": [{"url": "https://example.com/m/1", "label": "sam@example.com", "item": first}],
              "photos": [{"path": picture(tmp_path), "caption": "call 804-555-0100"}],
              "not_needed": [{"detail": "size", "item": first}, {"detail": "due_on"}]}
    code, answer = update(tmp_path, capsys, order, **fields)
    assert code == 0, answer
    assert answer["changed"] == ["links", "photos", "not_needed"]
    assert answer["left_out"] == ["label", "caption"]
    assert {(m["detail"], m["item"]) for m in answer["missing"]}.isdisjoint({("size", first), ("due_on", None)})
    assert rows(conn, "SELECT item_id, label FROM link") == [{"item_id": first, "label": "[left out]"}]
    assert rows(conn, "SELECT item_id, caption FROM photo") == [{"item_id": None, "caption": "call [left out]"}]
    code, answer = update(tmp_path, capsys, order, photos=fields["photos"], not_needed=fields["not_needed"])
    assert code == 0 and answer["changed"] == [], answer
    assert len(rows(conn, "SELECT id FROM not_needed")) == 2 and len(rows(conn, "SELECT id FROM photo")) == 1


def test_bad_detail_is_refused(tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, not_needed=[{"detail": "mood_zz"}])
    assert code == 2 and answer["error"].startswith("not_needed.detail") and "zz" not in answer["error"], answer


def test_photo_file_is_removed_when_the_update_fails(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, photos=[{"path": picture(tmp_path)}],
                          jobs=[{"label": "widget-1", "role": "reprint"}])
    assert code == 2, answer
    assert rows(conn, "SELECT id FROM photo") == []
    assert list((orders_db.orders_dir() / "photos").rglob("*.jpg")) == []


# ---------------------------------------------------------------- jobs

@pytest.mark.parametrize("reason", [None, "  "])
def test_reprint_without_reason_is_refused(conn, tmp_path, capsys, reason):
    order = add(tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, jobs=[{"label": "widget-1", "role": "reprint", "reason": reason}])
    assert (code, answer) == (2, {"error": "jobs.reason: required for a reprint"})
    assert snapshot(conn) == before


def test_job_saved_as_not_checked(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, jobs=[{"label": "2026-11-29-widget", "role": "prototype"}])
    assert code == 0 and answer["changed"] == ["jobs"], answer
    assert rows(conn, "SELECT item_id, job_label, role, reason, checked FROM item_job") == [
        {"item_id": item_ids(conn, order)[0], "job_label": "2026-11-29-widget", "role": "prototype", "reason": None,
         "checked": 0}]


def test_the_same_job_again_changes_its_row(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    update(tmp_path, capsys, order, jobs=[{"label": "widget-1", "role": "final", "checked": True}])
    code, answer = update(tmp_path, capsys, order, jobs=[
        {"label": "widget-1", "role": "reprint", "reason": "cracked, call 804-555-0100"}])
    assert code == 0 and answer["left_out"] == ["reason"], answer
    assert rows(conn, "SELECT role, reason, checked FROM item_job") == [
        {"role": "reprint", "reason": "cracked, call [left out]", "checked": 1}]
    code, answer = update(tmp_path, capsys, order, jobs=[{"label": "widget-1"}])
    assert code == 0 and answer["changed"] == [], answer


@pytest.mark.parametrize("entry,field", [
    ({"role": "final"}, "jobs.label"), ({"label": "widget-1"}, "jobs.role"),
    ({"label": "widget-1", "role": "draft_zz"}, "jobs.role"),
    ({"label": "widget-1", "role": "final", "checked": "yes_zz"}, "jobs.checked")])
def test_bad_job_is_refused(tmp_path, capsys, entry, field):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, jobs=[entry])
    assert code == 2 and answer["error"].startswith(field) and "zz" not in answer["error"], answer


def test_job_needs_an_item_when_there_are_two(tmp_path, capsys):
    order = add(tmp_path, capsys, "dragon lamp", "widget")
    code, answer = update(tmp_path, capsys, order, jobs=[{"label": "widget-1", "role": "final"}])
    assert code == 2 and answer["error"].startswith("jobs.item"), answer


# ---------------------------------------------------------------- remove

def full_order(conn, tmp_path, capsys) -> tuple[int, int, int]:
    """An order with two items. The first has one of every kind of row under it. Returns order and item ids."""
    order = add(tmp_path, capsys, "dragon lamp", "widget", occasion="birthday", notes="likes green")
    first, second = item_ids(conn, order)
    code, answer = update(
        tmp_path, capsys, order,
        items=[{"id": first, "colors": [{"color": "green"}]}],
        links=[{"url": "https://example.com/m/1", "item": first}, {"url": "https://example.com/m/2"}],
        photos=[{"path": picture(tmp_path), "item": first},
                {"path": picture(tmp_path, "whole.jpg", b"whole"), "item": None}],
        jobs=[{"item": first, "label": "widget-1", "role": "final"}],
        not_needed=[{"detail": "size", "item": first}, {"detail": "due_on"}])
    assert code == 0, answer
    orders_db.write(conn, "item_design", "insert", {"item_id": first, "design_id": "2026-12-01-dragon-lamp",
                                                    "title": "Dragon lamp"})
    conn.commit()
    return order, first, second


def photo_file(conn, item: int):
    return orders_db.orders_dir() / rows(conn, "SELECT path FROM photo WHERE item_id=?", item)[0]["path"]


CHILDREN = ("item_color", "item_design", "item_job", "link", "photo", "not_needed")


def test_remove_item_and_undo_restores_every_child(conn, tmp_path, capsys):
    order, first, second = full_order(conn, tmp_path, capsys)
    file = photo_file(conn, first)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, remove=[{"table": "item", "id": first}])
    assert code == 0 and answer["changed"] == ["remove"], answer
    assert [r["id"] for r in rows(conn, "SELECT id FROM item")] == [second]
    for table in CHILDREN:
        assert rows(conn, f"SELECT * FROM {table}") == [r for r in before[table] if r.get("item_id") != first]
    assert file.is_file()
    assert run(capsys, "undo")[0] == 0
    assert snapshot(conn) == before


@pytest.mark.parametrize("table", ["link", "photo", "item_design", "item_job", "not_needed"])
def test_remove_one_row_and_undo(conn, tmp_path, capsys, table):
    order, first, _ = full_order(conn, tmp_path, capsys)
    file = photo_file(conn, first)
    before = snapshot(conn)
    [row, *_] = [r for r in before[table] if r.get("item_id") == first]
    entry = {"table": table, "id": row["id"]}
    code, answer = update(tmp_path, capsys, order, remove=[entry, entry])
    assert code == 0 and answer["changed"] == ["remove"], answer
    assert snapshot(conn)[table] == [r for r in before[table] if r["id"] != row["id"]]
    assert file.is_file()
    run(capsys, "undo")
    assert snapshot(conn) == before


def test_remove_an_item_and_one_of_its_rows(conn, tmp_path, capsys):
    order, first, _ = full_order(conn, tmp_path, capsys)
    link = rows(conn, "SELECT id FROM link WHERE item_id=?", first)[0]["id"]
    code, answer = update(tmp_path, capsys, order, remove=[{"table": "item", "id": first},
                                                           {"table": "link", "id": link}])
    assert code == 0, answer


@pytest.mark.parametrize("table", ["item", "link", "photo", "item_design", "item_job", "not_needed"])
def test_remove_refuses_another_orders_row(conn, tmp_path, capsys, table):
    _, first, _ = full_order(conn, tmp_path, capsys)
    order = add(tmp_path, capsys, "vase")
    before = snapshot(conn)
    theirs = next(r["id"] for r in before[table] if table == "item" or r.get("item_id") == first)
    for row_id in (theirs, 9999, 10**30):
        code, answer = update(tmp_path, capsys, order, notes="new", remove=[{"table": table, "id": row_id}])
        assert (code, answer) == (2, {"error": "remove.id: no such row on this order"})
    assert snapshot(conn) == before


@pytest.mark.parametrize("entry,field", [({"table": "print_order", "id": 1}, "remove.table"),
                                         ({"table": "zz", "id": 1}, "remove.table"),
                                         ({"table": "link", "id": "1"}, "remove.id"),
                                         ({"table": "link"}, "remove.id")])
def test_bad_remove_entry_is_refused(tmp_path, capsys, entry, field):
    order = add(tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, remove=[entry])
    assert code == 2 and answer["error"].startswith(field), answer


def test_remove_refuses_the_last_item(conn, tmp_path, capsys):
    order, first, second = full_order(conn, tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, remove=[{"table": "item", "id": i} for i in (first, second)])
    assert (code, answer) == (2, {"error": "remove: an order keeps at least one item"})
    assert snapshot(conn) == before


def test_the_only_item_can_be_replaced(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [first] = item_ids(conn, order)
    code, answer = update(tmp_path, capsys, order, items=[{"description": "vase"}],
                          remove=[{"table": "item", "id": first}])
    assert code == 0, answer
    assert [r["description"] for r in rows(conn, "SELECT description FROM item")] == ["vase"]


@pytest.mark.parametrize("key,entry", [
    ("items", {}), ("links", {"url": "https://example.com/m/3"}), ("not_needed", {"detail": "finish"}),
    ("jobs", {"label": "widget-2", "role": "final"})])
def test_nothing_is_added_to_an_item_being_removed(conn, tmp_path, capsys, key, entry):
    order, first, _ = full_order(conn, tmp_path, capsys)
    code, answer = update(tmp_path, capsys, order, remove=[{"table": "item", "id": first}],
                          **{key: [{**entry, ("id" if key == "items" else "item"): first}]})
    assert code == 2 and answer["error"].startswith(f"{key}."), answer


# ---------------------------------------------------------------- split

def split(capsys, order: int, *argv) -> tuple[int, dict]:
    return run(capsys, "split", order, *argv)


def test_split_moves_items_with_everything_and_undo_puts_it_back(conn, tmp_path, capsys):
    order, first, second = full_order(conn, tmp_path, capsys)
    update(tmp_path, capsys, order, status="printing", status_on=today(3))
    file = photo_file(conn, first)
    before = snapshot(conn)
    code, answer = split(capsys, order, "--items", str(first))
    new = answer.get("new_order")
    assert (code, answer) == (0, {"order": order, "new_order": new}) and new > order
    assert item_ids(conn, order) == [second] and item_ids(conn, new) == [first]

    old_row, new_row = order_row(conn, order), order_row(conn, new)
    copied = ("type", "display_name", "arrived_by", "passed_on_by", "asked_on", "due_on", "due_estimated",
              "occasion", "status", "waiting_on", "notes", "contact_id", "customer_number")
    assert {c: new_row[c] for c in copied} == {c: old_row[c] for c in copied}
    assert history(conn, new) == [{"old_status": None, "new_status": "printing", "on_date": today(3),
                                   "note": f"moved from order {order}"}]
    assert len(history(conn, order)) == 2

    after = snapshot(conn)
    for table in ("item_color", "item_design", "item_job"):
        assert after[table] == before[table]
    for table in ("link", "photo"):
        assert [r["order_id"] for r in after[table]] == [new if r["item_id"] == first else order
                                                         for r in before[table]]
    assert sorted((r["order_id"], r["detail"], r["item_id"] or 0) for r in after["not_needed"]) == sorted(
        [(new, "size", first), (order, "due_on", 0), (new, "due_on", 0)])
    assert file.is_file()

    assert run(capsys, "undo")[0] == 0
    assert snapshot(conn) == before


@pytest.mark.parametrize("argv,field", [
    (["--items", "FIRST,SECOND"], "--items"), (["--items", "9999"], "--items"), (["--items", "THEIRS"], "--items"),
    (["--items", "zz"], "--items"), (["--items", ""], "--items"),
    (["--items", "FIRST", "--waiting-on", "zz"], "waiting_on")])
def test_bad_split_is_refused(conn, tmp_path, capsys, argv, field):
    order, first, second = full_order(conn, tmp_path, capsys)
    [theirs] = item_ids(conn, add(tmp_path, capsys, "vase"))
    before = snapshot(conn)
    argv = [a.replace("FIRST", str(first)).replace("SECOND", str(second)).replace("THEIRS", str(theirs))
            for a in argv]
    code, answer = split(capsys, order, *argv)
    assert code == 2 and answer["error"].startswith(field) and "zz" not in answer["error"], answer
    assert snapshot(conn) == before


def test_split_takes_waiting_on(conn, tmp_path, capsys):
    order, first, _ = full_order(conn, tmp_path, capsys)
    code, answer = split(capsys, order, "--items", str(first), "--waiting-on", "them")
    assert code == 0, answer
    assert order_row(conn, answer["new_order"])["waiting_on"] == "them"
    assert order_row(conn, order)["waiting_on"] == "me"


def test_split_of_a_cancelled_order_waits_on_nobody(conn, tmp_path, capsys):
    order, first, _ = full_order(conn, tmp_path, capsys)
    update(tmp_path, capsys, order, status="cancelled")
    code, answer = split(capsys, order, "--items", str(first), "--waiting-on", "them")
    assert code == 0, answer
    assert order_row(conn, answer["new_order"])["waiting_on"] == "nobody"


# ---------------------------------------------------------------- remove and add in one request

def undo_restores(conn, capsys, before: dict) -> None:
    assert run(capsys, "undo")[0] == 0
    assert snapshot(conn) == before


def test_a_photo_moves_between_items_in_one_request(conn, tmp_path, capsys):
    order, first, second = full_order(conn, tmp_path, capsys)
    photo = rows(conn, "SELECT id FROM photo WHERE item_id=?", first)[0]["id"]
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, photos=[{"path": picture(tmp_path), "item": second}],
                          remove=[{"table": "photo", "id": photo}])
    assert code == 0 and answer["changed"] == ["photos", "remove"], answer
    assert len(rows(conn, "SELECT id FROM photo")) == 2
    assert photo_file(conn, second).is_file()
    undo_restores(conn, capsys, before)


def test_a_removed_items_picture_goes_to_another_item(conn, tmp_path, capsys):
    order, first, second = full_order(conn, tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, photos=[{"path": picture(tmp_path), "item": second}],
                          remove=[{"table": "item", "id": first}])
    assert code == 0 and answer["changed"] == ["photos", "remove"], answer
    assert [r["id"] for r in rows(conn, "SELECT id FROM item")] == [second]
    assert photo_file(conn, second).is_file()
    undo_restores(conn, capsys, before)


@pytest.mark.parametrize("key,table,entry", [
    ("not_needed", "not_needed", {"detail": "size"}),
    ("jobs", "item_job", {"label": "widget-1", "role": "final"})])
def test_a_row_removed_and_added_again_stays(conn, tmp_path, capsys, key, table, entry):
    order, first, _ = full_order(conn, tmp_path, capsys)
    [old] = [r for r in snapshot(conn)[table] if r["item_id"] == first]
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, remove=[{"table": table, "id": old["id"]}],
                          **{key: [{**entry, "item": first}]})
    assert code == 0 and answer["changed"] == [key, "remove"], answer
    assert len([r for r in snapshot(conn)[table] if r["item_id"] == first]) == 1
    undo_restores(conn, capsys, before)


# ---------------------------------------------------------------- repeats

def test_the_same_address_is_saved_once(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [first] = item_ids(conn, order)
    whole = {"url": "https://example.com/m/1"}
    on_item = {**whole, "item": first}
    code, answer = update(tmp_path, capsys, order, links=[whole, whole, on_item])
    assert code == 0 and answer["changed"] == ["links"], answer
    code, answer = update(tmp_path, capsys, order, links=[whole, on_item])
    assert code == 0 and answer["changed"] == [], answer
    assert rows(conn, "SELECT item_id FROM link ORDER BY id") == [{"item_id": None}, {"item_id": first}]


def test_the_same_status_with_another_date_is_kept(conn, tmp_path, capsys):
    order = add(tmp_path, capsys, asked_on=today(9))
    update(tmp_path, capsys, order, status="delivered", status_on=today(2))
    code, answer = update(tmp_path, capsys, order, status="delivered", status_on=today(4))
    assert code == 0 and answer["changed"] == ["status"], answer
    assert history(conn, order)[-1]["on_date"] == today(4) and len(history(conn, order)) == 3
    for fields in ({"status_on": today(4)}, {}):
        code, answer = update(tmp_path, capsys, order, status="delivered", **fields)
        assert code == 0 and answer["changed"] == [], answer
    assert len(history(conn, order)) == 3


@pytest.mark.parametrize("label", ["call 804-555-0100", "sam@example.com"])
def test_job_label_with_contact_details_is_refused(conn, tmp_path, capsys, label):
    order = add(tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, jobs=[{"label": label, "role": "final"}])
    assert (code, answer) == (2, {"error": "jobs.label: contact details are not stored"})
    assert snapshot(conn) == before


def test_the_same_change_again_leaves_undo_on_the_real_change(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    assert update(tmp_path, capsys, order, occasion="birthday")[0] == 0
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, occasion="birthday")
    assert code == 0 and answer["changed"] == [], answer
    assert snapshot(conn) == before  # last_activity_at too
    assert run(capsys, "undo")[0] == 0
    assert order_row(conn, order)["occasion"] is None


@pytest.mark.parametrize("person", ["804-555-0100", "sam@example.com", "sam@example.com, 804-555-0100"])
def test_a_person_that_is_only_a_contact_detail_is_refused(conn, tmp_path, capsys, person):
    order = add(tmp_path, capsys)
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, person=person, occasion="birthday")
    assert (code, answer) == (2, {"error": "person: required"})
    assert snapshot(conn) == before


@pytest.mark.parametrize("status", [None, "cancelled"])
def test_waiting_on_cannot_be_cleared(conn, tmp_path, capsys, status):
    order = add(tmp_path, capsys)
    if status:
        assert update(tmp_path, capsys, order, status=status)[0] == 0
    before = snapshot(conn)
    code, answer = update(tmp_path, capsys, order, waiting_on=None)
    assert (code, answer) == (2, {"error": "waiting_on: cannot be cleared"})
    assert snapshot(conn) == before


def test_a_real_change_moves_the_last_activity(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    conn.execute("UPDATE print_order SET last_activity_at='2026-01-01T00:00:00'")
    conn.commit()
    assert update(tmp_path, capsys, order, occasion="birthday")[0] == 0
    assert order_row(conn, order)["last_activity_at"] > "2026-01-02"

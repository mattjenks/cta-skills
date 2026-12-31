import json
from datetime import UTC, date, datetime, timedelta

import orders
import pytest

LAMP = "2026-12-01-dragon-lamp"
STAND = "2026-12-02-stand"
UNCHECKED = ["could not check the designs"]


def run(capsys, *argv) -> tuple[int, dict]:
    """One command. Returns the exit code and the answer or the error."""
    code = orders.main([str(a) for a in argv])
    printed = capsys.readouterr()
    return code, json.loads(printed.out if code == 0 else printed.err)


def add(tmp_path, capsys, *items: str) -> int:
    path = tmp_path / "request.json"
    path.write_text(json.dumps({"schema": "cta.orders.add", "person": "Sam Rivera", "type": "sale",
                                "items": [{"description": d} for d in items or ("dragon lamp",)]}))
    code, answer = run(capsys, "add", "--new", "--file", path)
    assert code == 0, answer
    return answer["order"]


def design_entry(design_id: str = LAMP, title: str = "Dragon lamp", missing: tuple = (), **fields) -> dict:
    return {"design_id": design_id, "title": title, "missing": list(missing), "ready": not missing, **fields}


def result_file(tmp_path, *designs: dict, age_minutes: float = 0, **fields):
    """A result file as the fabrication `files show` command writes it."""
    made = datetime.now(UTC) - timedelta(minutes=age_minutes)
    path = tmp_path / "designs.json"
    path.write_text(json.dumps({"schema": "cta.fabrication.files", "schema_version": 1,
                                "created_at": made.isoformat(timespec="seconds"), "designs": list(designs),
                                **fields}))
    return path


def rows(conn, sql: str, *params) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def item_ids(conn, order: int) -> list[int]:
    return [r["id"] for r in rows(conn, "SELECT id FROM item WHERE order_id=? ORDER BY id", order)]


def state(conn) -> list:
    return [rows(conn, "SELECT * FROM print_order ORDER BY id"), rows(conn, "SELECT * FROM status_change ORDER BY id")]


def linked(conn) -> list[dict]:
    return rows(conn, "SELECT item_id, design_id, title FROM item_design ORDER BY id")


def design(tmp_path, capsys, order: int, *designs: dict) -> None:
    code, answer = run(capsys, "design", order, "--designs-file", result_file(tmp_path, *designs or (design_entry(),)))
    assert code == 0, answer


# ---------------------------------------------------------------- design

def test_design_links_every_design_with_its_title(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    [item] = item_ids(conn, order)
    path = result_file(tmp_path, design_entry(), design_entry(STAND, "Stand sam@example.com", ("photo",)))
    code, answer = run(capsys, "design", order, "--designs-file", path)
    assert (code, answer) == (0, {"order": order, "item": item, "linked": 2, "left_out": ["title"]})
    assert linked(conn) == [{"item_id": item, "design_id": LAMP, "title": "Dragon lamp"},
                            {"item_id": item, "design_id": STAND, "title": "Stand [left out]"}]
    assert not path.exists()


def test_design_again_adds_nothing_and_undo_unlinks(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    code, answer = run(capsys, "design", order, "--designs-file", result_file(tmp_path, design_entry(title="Lamp")))
    assert code == 0 and answer["linked"] == 0, answer
    assert [d["title"] for d in linked(conn)] == ["Lamp"]
    run(capsys, "undo")
    assert [d["title"] for d in linked(conn)] == ["Dragon lamp"]
    run(capsys, "undo")
    assert linked(conn) == []


def test_design_names_the_item_when_there_are_two(conn, tmp_path, capsys):
    order = add(tmp_path, capsys, "dragon lamp", "widget")
    second = item_ids(conn, order)[1]
    code, answer = run(capsys, "design", order, "--designs-file", result_file(tmp_path, design_entry()))
    assert code == 2 and answer["error"].startswith("--item"), answer
    code, answer = run(capsys, "design", order, "--item", second, "--designs-file",
                       result_file(tmp_path, design_entry()))
    assert code == 0, answer
    assert [d["item_id"] for d in linked(conn)] == [second]


@pytest.mark.parametrize("designs,fields,field", [
    ([], {}, "designs"), ([{"title": "Dragon lamp"}], {}, "designs.design_id"),
    ([design_entry(title=7)], {}, "designs.title"), ([design_entry()], {"designs": "zz"}, "designs"),
    ([design_entry()], {"age_minutes": 11}, "created_at"), ([design_entry()], {"age_minutes": -11}, "created_at"),
    ([design_entry()], {"created_at": "zz"}, "created_at")])
def test_bad_designs_file_is_refused(conn, tmp_path, capsys, designs, fields, field):
    order = add(tmp_path, capsys)
    path = result_file(tmp_path, *designs, age_minutes=fields.get("age_minutes", 0))
    changes = {k: v for k, v in fields.items() if k != "age_minutes"}
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))
    code, answer = run(capsys, "design", order, "--designs-file", path)
    assert code == 2 and answer["error"].startswith(field) and "zz" not in answer["error"], answer
    assert linked(conn) == []


# ---------------------------------------------------------------- close

def test_close_without_design(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    code, answer = run(capsys, "close", order)
    assert (code, answer) == (0, {"closed": True, "designs": 0})
    assert rows(conn, "SELECT status, waiting_on FROM print_order") == [{"status": "closed", "waiting_on": "nobody"}]
    assert state(conn)[1][-1]["on_date"] == date.today().isoformat()


def test_close_with_ready_designs(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order, design_entry(), design_entry(STAND, "Stand"))
    path = result_file(tmp_path, design_entry(), design_entry(STAND, "Stand"), age_minutes=9)
    code, answer = run(capsys, "close", order, "--designs-file", path)
    assert (code, answer) == (0, {"closed": True, "designs": 2})
    assert not path.exists()


@pytest.mark.parametrize("case", ["no option", "no file", "old", "future", "bad date", "lacks a design",
                                  "not a list", "missing", "not ready", "ready is a word"])
def test_close_refused(conn, tmp_path, capsys, case):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    before = state(conn)
    made = {"old": lambda: result_file(tmp_path, design_entry(), age_minutes=11),
            "future": lambda: result_file(tmp_path, design_entry(), age_minutes=-2),
            "bad date": lambda: result_file(tmp_path, design_entry(), created_at="2026-12-31T20:15:00"),
            "lacks a design": lambda: result_file(tmp_path, design_entry(STAND, "Stand")),
            "not a list": lambda: result_file(tmp_path, designs="zz"),
            "missing": lambda: result_file(tmp_path, design_entry(missing=("final model",), ready=True)),
            "not ready": lambda: result_file(tmp_path, design_entry(ready=False)),
            "ready is a word": lambda: result_file(tmp_path, design_entry(ready="false")),
            "no file": lambda: tmp_path / "gone.json"}
    argv = [] if case == "no option" else ["--designs-file", made[case]()]
    code, answer = run(capsys, "close", order, *argv)
    what = ["final model"] if case == "missing" else UNCHECKED
    assert (code, answer) == (0, {"closed": False,
                                  "missing": [{"design_id": LAMP, "title": "Dragon lamp", "what": what}]})
    assert state(conn) == before


def test_close_names_what_is_missing(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order, design_entry(), design_entry(STAND, "Stand"))
    path = result_file(tmp_path, design_entry(missing=("photo",)), design_entry(STAND, "Stand"))
    code, answer = run(capsys, "close", order, "--designs-file", path)
    assert (code, answer) == (0, {"closed": False,
                                  "missing": [{"design_id": LAMP, "title": "Dragon lamp", "what": ["photo"]}]})


def test_close_refuses_a_file_of_another_kind(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    before = state(conn)
    path = result_file(tmp_path, design_entry(), schema="cta.orders.add")
    code, answer = run(capsys, "close", order, "--designs-file", path)
    assert code == 2 and answer["error"].startswith("schema"), answer
    assert state(conn) == before and path.exists()


def test_close_dates_and_undo(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    run(capsys, "close", order, "--on", "2026-12-24")
    assert state(conn)[1][-1]["new_status"] == "closed" and state(conn)[1][-1]["on_date"] == "2026-12-24"
    assert run(capsys, "undo")[0] == 0
    assert rows(conn, "SELECT status, waiting_on FROM print_order") == [{"status": "requested", "waiting_on": "me"}]
    assert len(state(conn)[1]) == 1


@pytest.mark.parametrize("on", ["2099-01-01", "zz"])
def test_close_refuses_a_bad_date(conn, tmp_path, capsys, on):
    order = add(tmp_path, capsys)
    before = state(conn)
    code, answer = run(capsys, "close", order, "--on", on)
    assert code == 2 and answer["error"].startswith("--on") and "zz" not in answer["error"], answer
    assert state(conn) == before


def test_closing_twice_adds_no_history(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    run(capsys, "close", order, "--designs-file", result_file(tmp_path, design_entry()))
    before = state(conn)
    code, answer = run(capsys, "close", order)
    assert (code, answer) == (0, {"closed": True, "designs": 1})
    assert state(conn) == before


# ---------------------------------------------------------------- designs that are refused

def test_design_refuses_a_closed_order(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    assert run(capsys, "close", order)[0] == 0
    before = state(conn)
    code, answer = run(capsys, "design", order, "--designs-file", result_file(tmp_path, design_entry()))
    assert (code, answer) == (2, {"error": "order: closed; reopen it first"})
    assert linked(conn) == [] and state(conn) == before


def test_design_refuses_an_unknown_design(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    before = state(conn)
    path = result_file(tmp_path, design_entry(), design_entry("2026-12-03-zz", None, ("design",)))
    code, answer = run(capsys, "design", order, "--designs-file", path)
    assert (code, answer) == (2, {"error": "designs.design_id: unknown design"})
    assert linked(conn) == [] and state(conn) == before


def test_design_that_changes_nothing_leaves_undo_on_the_link(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    before = state(conn), linked(conn)
    design(tmp_path, capsys, order)
    assert (state(conn), linked(conn)) == before  # last_activity_at too
    assert run(capsys, "undo")[0] == 0
    assert linked(conn) == []


def test_a_new_design_title_alone_moves_the_last_activity(conn, tmp_path, capsys):
    order = add(tmp_path, capsys)
    design(tmp_path, capsys, order)
    conn.execute("UPDATE print_order SET last_activity_at='2026-01-01T00:00:00'")
    conn.commit()
    design(tmp_path, capsys, order, design_entry(title="Lamp"))
    assert state(conn)[0][0]["last_activity_at"] > "2026-01-02"

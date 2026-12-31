import json
import sqlite3
import stat
from pathlib import Path

import pytest

import orders
import orders_db


# ---- locations

def test_orders_dir_prefers_the_variable_then_the_config(monkeypatch, tmp_path):
    assert orders_db.orders_dir() == tmp_path / "orders"
    assert orders_db.db_path() == tmp_path / "orders" / "orders.db"
    monkeypatch.delenv("CTA_ORDERS_DIR")
    assert orders_db.orders_dir() == Path.home() / ".local/share/cta/orders"
    (tmp_path / "config.toml").write_text(f'[orders]\ndir = "{(tmp_path / "set").as_posix()}"\n')
    assert orders_db.orders_dir() == tmp_path / "set"


@pytest.mark.parametrize("value", ['"relative"', '"/tmp/../x"', "7", '"~nosuchuser_zz/x"'])
def test_orders_dir_refuses_an_unusable_setting(monkeypatch, tmp_path, value):
    monkeypatch.delenv("CTA_ORDERS_DIR")
    (tmp_path / "config.toml").write_text(f"[orders]\ndir = {value}\n")
    with pytest.raises(orders_db.OrdersError):
        orders_db.orders_dir()


def test_me(tmp_path):
    assert orders_db.me() is None
    (tmp_path / "config.toml").write_text('[orders]\nme = "Zelda Quill"\n')
    assert orders_db.me() == "Zelda Quill"


# ---- connection and schema

def test_connect_makes_a_private_folder_and_the_lists(conn):
    assert stat.S_IMODE(orders_db.orders_dir().stat().st_mode) == 0o700
    lists = {
        "order_type": "SELECT code, label FROM order_type ORDER BY sort",
        "order_status": "SELECT code, label FROM order_status ORDER BY sort",
        "waiting_on": "SELECT code, label FROM waiting_on ORDER BY sort",
        "arrival": "SELECT code, label FROM arrival ORDER BY sort",
        "link_role": "SELECT code, label FROM link_role ORDER BY sort",
    }
    pairs = lambda table: [tuple(r) for r in conn.execute(lists[table])]
    assert pairs("order_type") == [("sale", "Sale"), ("gift", "Gift"), ("rnd", "R&D")]
    assert pairs("order_status") == [
        ("requested", "Requested"), ("designing", "Designing"), ("prototyping", "Prototyping"),
        ("approved", "Approved"), ("printing", "Printing"), ("finishing", "Finishing"), ("ready", "Ready"),
        ("delivered", "Delivered"), ("closed", "Closed"), ("on_hold", "On hold"), ("cancelled", "Cancelled")]
    assert pairs("waiting_on") == [("me", "Me"), ("them", "Them"), ("nobody", "Nobody")]
    assert pairs("arrival") == [
        ("text", "Text"), ("in_person", "In person"), ("phone", "Phone"), ("email", "Email"),
        ("passed_on", "Passed on by someone"), ("own_idea", "My own idea")]
    assert pairs("link_role") == [
        ("inspiration", "Inspiration"), ("reference", "Reference"), ("source_model", "Source model")]


def test_readonly_connection_cannot_write(conn):
    ro = orders_db.connect(readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("DELETE FROM order_type")
    ro.close()


def test_every_foreign_key_is_indexed_and_nothing_cascades(conn):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        leading = {conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (i[0],)).fetchone()[0]
                   for i in conn.execute("SELECT name FROM pragma_index_list(?)", (table,)).fetchall()}
        for fk in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,)):
            assert fk["from"] in leading, (table, fk["from"])
            assert fk["on_delete"] == "NO ACTION", (table, fk["from"])


def test_indexes_and_unique_rules(conn):
    found = set()
    for table in ("print_order", "item_design", "item_job", "photo", "status_change"):
        for index in conn.execute("SELECT * FROM pragma_index_list(?)", (table,)).fetchall():
            columns = conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index["name"],))
            found.add((table, tuple(r[0] for r in columns), index["unique"]))
    wanted = {
        ("print_order", ("status", "due_on"), 0), ("print_order", ("display_name",), 0),
        ("print_order", ("contact_id",), 0), ("print_order", ("customer_number",), 0),
        ("item_design", ("design_id",), 0), ("status_change", ("order_id", "new_status", "id"), 0),
        ("status_change", ("new_status", "on_date"), 0), ("item_design", ("item_id", "design_id"), 1),
        ("item_job", ("item_id", "job_label"), 1), ("photo", ("order_id", "sha256"), 1)}
    assert wanted - found == set()


# ---- contact details

@pytest.mark.parametrize("text,out,hit", [
    ("call 804-555-0100", "call [left out]", True), ("(804) 555-0100", "[left out]", True),
    ("+44 20 7946 0958 ok", "[left out] ok", True), ("sam@example.com", "[left out]", True),
    ("555-0100", "[left out]", True), ("8045550100", "[left out]", True),
    ("1-804-555-0100.", "[left out].", True), ("804.555.0100 x12", "[left out]", True),
    ("https://example.com/m/8045550100", "https://example.com/m/8045550100", False),
    ("by 2026-12-31", "by 2026-12-31", False), ("120 x 80 x 40 mm", "120 x 80 x 40 mm", False),
    ("2026-11-29-widget", "2026-11-29-widget", False), ("order 12", "order 12", False)])
def test_strip_contacts(text, out, hit):
    assert orders_db.strip_contacts(text) == (out, hit)


# ---- writes

def test_write_logs_each_row(conn, order):
    orders_db.write(conn, "print_order", "update", {"notes": "blue"}, order)
    orders_db.write(conn, "print_order", "delete", {}, order)
    log = conn.execute("SELECT * FROM change_log ORDER BY id").fetchall()
    assert [r["op"] for r in log] == ["insert", "update", "delete"]
    assert [r["batch"] for r in log] == [1, 2, 3]
    assert '"notes": "blue"' in log[1]["after_json"] and log[2]["after_json"] is None


def test_write_group_gives_one_batch(conn):
    with orders_db.write_group(conn):
        order = orders_db.write(conn, "print_order", "insert", {"display_name": "Dana Lee", "asked_on": "2026-12-01"})
        with orders_db.write_group(conn):
            orders_db.write(conn, "item", "insert", {"order_id": order, "description": "widget"})
    assert [r[0] for r in conn.execute("SELECT batch FROM change_log")] == [1, 1]


@pytest.mark.parametrize("table,op,values,row_id", [
    ("change_log", "insert", {}, None), ("order_type", "delete", {}, 1),
    ("print_order", "upsert", {}, 1), ("print_order", "update", {"nope": 1}, 1),
    ("print_order", "update", {"notes": "x"}, None), ("print_order", "update", {}, 1),
    ("print_order", "update", {"id": 9}, 1), ("print_order", "update", {"created_at": "2026-01-01"}, 1),
    ("print_order", "update", {"notes": "x"}, 99), ("print_order", "delete", {}, 99)])
def test_write_refuses_bad_input(conn, order, table, op, values, row_id):
    with pytest.raises(orders_db.OrdersError):
        orders_db.write(conn, table, op, values, row_id)


def test_write_cannot_set_status_directly(conn, order):
    with pytest.raises(orders_db.OrdersError):
        orders_db.write(conn, "print_order", "update", {"status": "closed"}, order)


def test_reprint_needs_a_reason(conn, item):
    for reason in (None, "  ", "\n"):
        with pytest.raises(orders_db.OrdersError):
            orders_db.write(conn, "item_job", "insert",
                            {"item_id": item, "job_label": "a", "role": "reprint", "reason": reason})
    assert orders_db.write(conn, "item_job", "insert",
                           {"item_id": item, "job_label": "a", "role": "reprint", "reason": "cracked"})


def test_an_unknown_job_role_is_refused(conn, item):
    with pytest.raises(orders_db.OrdersError):
        orders_db.write(conn, "item_job", "insert", {"item_id": item, "job_label": "a", "role": "draft"})


@pytest.mark.parametrize("column,value", [("quantity", 0), ("quantity", 1.5), ("width_mm", -1), ("depth_mm", "wide")])
def test_item_values_are_typed(conn, item, column, value):
    with pytest.raises(orders_db.OrdersError):
        orders_db.write(conn, "item", "update", {column: value}, item)


def test_a_parent_with_children_is_not_deleted(conn, order, item):
    with pytest.raises(orders_db.OrdersError):
        orders_db.write(conn, "print_order", "delete", {}, order)


def test_write_refuses_contact_details_in_every_free_text_column(conn):
    assert {"notes", "display_name", "passed_on_by"} <= orders_db.FREE_TEXT["print_order"]
    for table, columns in orders_db.FREE_TEXT.items():
        known = {r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))}
        assert columns <= known, table
        for column in columns:
            with pytest.raises(orders_db.OrdersError) as error:
                orders_db.write(conn, table, "insert", {column: "sam@example.com"})
            assert column in str(error.value) and "example.com" not in str(error.value)


# ---- choices, dates, status

def test_status_and_history_always_agree(conn, order):
    for s in ("designing", "printing", "on_hold", "requested"):
        orders_db.set_status(conn, order, s, "2026-12-01")
    last = conn.execute("SELECT new_status FROM status_change WHERE order_id=? ORDER BY id DESC", (order,)).fetchone()[0]
    assert last == conn.execute("SELECT status FROM print_order WHERE id=?", (order,)).fetchone()[0] == "requested"


def test_set_status_records_the_change_as_one_batch(conn, order):
    orders_db.set_status(conn, order, "designing", "2026-12-02", "started")
    change = conn.execute("SELECT * FROM status_change").fetchone()
    assert (change["old_status"], change["new_status"], change["on_date"], change["note"]) == (
        "requested", "designing", "2026-12-02", "started")
    assert conn.execute("SELECT last_activity_at FROM print_order").fetchone()[0]
    assert conn.execute("SELECT COUNT(DISTINCT batch) FROM change_log WHERE batch > 1").fetchone()[0] == 1


@pytest.mark.parametrize("order_id,status,on_date,note", [
    (99, "closed", "2026-12-01", None), (None, "nope", "2026-12-01", None),
    (None, "closed", "today", None), (None, "closed", "2026-12-01", "call 804-555-0100")])
def test_set_status_refused_leaves_nothing(conn, order, order_id, status, on_date, note):
    with pytest.raises(orders_db.OrdersError):
        orders_db.set_status(conn, order_id or order, status, on_date, note)
    assert conn.execute("SELECT status FROM print_order").fetchone()[0] == "requested"
    assert conn.execute("SELECT COUNT(*) FROM status_change").fetchone()[0] == 0


def test_touch_sets_the_last_activity(conn, order):
    orders_db.touch(conn, order)
    assert conn.execute("SELECT last_activity_at FROM print_order").fetchone()[0].startswith("20")


def test_retired_choice_is_refused_but_readable(conn, order):
    assert orders_db.choice(conn, "order_type", "sale") == "sale"
    conn.execute("UPDATE order_type SET retired_on='2026-12-01' WHERE code='sale'")
    with pytest.raises(orders_db.OrdersError):
        orders_db.choice(conn, "order_type", "sale")
    assert conn.execute("SELECT t.label FROM print_order o JOIN order_type t ON t.code=o.type").fetchone()[0] == "Sale"


@pytest.mark.parametrize("table,code", [("order_type", "secret-word"), ("print_order", "sale"), ("order_type", None)])
def test_choice_refuses_without_repeating_the_value(conn, table, code):
    with pytest.raises(orders_db.OrdersError) as error:
        orders_db.choice(conn, table, code)
    assert "secret-word" not in str(error.value)


def test_iso_date():
    assert orders_db.iso_date("due_on", "2099-01-31") == "2099-01-31"
    assert orders_db.iso_date("asked_on", "2026-01-31", future=False) == "2026-01-31"


@pytest.mark.parametrize("value,future", [
    ("2026-02-30", True), ("20261231", True), ("2026-1-1", True), ("2026-W01-1", True), ("soon", True),
    (None, True), (20261231, True), ("2099-01-31", False)])
def test_iso_date_refuses(value, future):
    with pytest.raises(orders_db.OrdersError) as error:
        orders_db.iso_date("due_on", value, future=future)
    assert "due_on" in str(error.value) and str(value) not in str(error.value)


# ---- undo

ALL_ROWS = {
    "print_order": "SELECT * FROM print_order ORDER BY id",
    "item": "SELECT * FROM item ORDER BY id",
    "status_change": "SELECT * FROM status_change ORDER BY id",
    "change_log": "SELECT * FROM change_log ORDER BY id",
}


def rows(conn, table):
    return [dict(r) for r in conn.execute(ALL_ROWS[table])]


def new_order(conn):
    with orders_db.write_group(conn):
        order = orders_db.write(conn, "print_order", "insert",
                                {"display_name": "Dana Lee", "asked_on": "2026-12-01", "status": "requested"})
        orders_db.write(conn, "item", "insert", {"order_id": order, "description": "widget"})
    return order


def test_undo_reverts_one_group_and_keeps_the_log(conn):
    order = new_order(conn)
    assert orders_db.undo(conn) == {"batch": 1, "rows": 2}
    assert rows(conn, "print_order") == rows(conn, "item") == []
    log = rows(conn, "change_log")
    assert [(r["batch"], r["undo_of"], r["undone_by"]) for r in log] == [
        (1, None, 2), (1, None, 2), (2, 1, None), (2, 1, None)]
    assert new_order(conn) > order  # the number is never used again


def test_undo_restores_updates_and_deletes_exactly(conn, order, item):
    before = rows(conn, "print_order"), rows(conn, "item")
    with orders_db.write_group(conn):
        orders_db.set_status(conn, order, "cancelled", "2026-12-02")
        orders_db.write(conn, "item", "delete", {}, item)
    orders_db.undo(conn)
    assert (rows(conn, "print_order"), rows(conn, "item")) == before
    assert rows(conn, "status_change") == []


def test_second_undo_reverts_the_change_before(conn):
    order = new_order(conn)
    orders_db.write(conn, "print_order", "update", {"notes": "blue"}, order)
    assert orders_db.undo(conn) == {"batch": 2, "rows": 1}
    assert rows(conn, "print_order")[0]["notes"] is None
    assert orders_db.undo(conn) == {"batch": 1, "rows": 2}
    assert rows(conn, "print_order") == []
    with pytest.raises(orders_db.OrdersError):
        orders_db.undo(conn)


# ---- command line

def test_init_makes_the_database(capsys):
    assert orders.main(["init"]) == 0
    assert json.loads(capsys.readouterr().out) == {"database": str(orders_db.db_path()), "schema_version": 1}
    assert orders.main(["init"]) == 0  # safe to repeat


def test_undo_command_commits(capsys, conn):
    new_order(conn)
    conn.commit()
    assert orders.main(["undo"]) == 0
    assert json.loads(capsys.readouterr().out) == {"batch": 1, "rows": 2}
    assert rows(conn, "print_order") == []
    assert orders.main(["undo"]) == 2
    assert json.loads(capsys.readouterr().err) == {"error": "nothing to undo"}


def test_a_database_failure_exits_1(capsys):
    orders_db.orders_dir().mkdir()
    orders_db.db_path().write_bytes(b"not a database " * 500)
    assert orders.main(["undo"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)


@pytest.mark.parametrize("argv,named", [
    (["init", "--name=Zelda Quill"], "--name"), (["init", "Zelda Quill"], "unexpected"),
    (["Zelda Quill"], "command"), ([], "command")])
def test_a_bad_option_is_named_without_its_value(capsys, argv, named):
    assert orders.main(argv) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert named in error and "Zelda" not in error


@pytest.mark.parametrize("argv", [["--count", "Zelda"], ["--kind", "Zelda"], ["--count"], ["--co", "1"]])
def test_parser_errors_never_repeat_a_value(argv):
    parser = orders_db.OrdersParser()
    parser.add_argument("--count", type=int)
    parser.add_argument("--kind", choices=["a"])
    parser.add_argument("--color")
    with pytest.raises(orders_db.OrdersError) as error:
        parser.parse_args(argv)
    assert "Zelda" not in str(error.value)


# ---- result files

GOOD = {"schema": "cta.example", "designs": []}


def put(path, content=None):
    path.write_text(json.dumps(GOOD) if content is None else content)
    return path


def test_take_file_reads_then_deletes(tmp_path):
    path = put(tmp_path / "result.json")
    assert orders.take_file(str(path), "cta.example") == GOOD
    assert not path.exists()


@pytest.mark.parametrize("name,content", [
    ("wrong.json", '{"schema": "cta.other"}'), ("list.json", "[1]"), ("broken.json", "{"),
    ("deep.json", "[" * 100_000), ("big.json", json.dumps({**GOOD, "pad": "x" * 1_000_000})),
    ("result.txt", None)])
def test_take_file_refuses_and_keeps_the_file(tmp_path, name, content):
    path = put(tmp_path / name, content)
    with pytest.raises(orders_db.OrdersError) as error:
        orders.take_file(str(path), "cta.example")
    assert path.exists() and name not in str(error.value)


def test_take_file_refuses_a_symlink_a_folder_and_a_relative_path(tmp_path, monkeypatch):
    target = put(tmp_path / "result.json")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    (tmp_path / "folder.json").mkdir()
    monkeypatch.chdir(tmp_path)
    for path in (str(link), str(tmp_path / "folder.json"), "result.json", str(tmp_path / "missing.json")):
        with pytest.raises(orders_db.OrdersError):
            orders.take_file(path, "cta.example")
    assert target.exists() and link.is_symlink()

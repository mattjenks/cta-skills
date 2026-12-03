import json
import re

import pytest

import inv
import inv_db


@pytest.fixture
def cli(capsys):
    """Run inv.main and return (exit code, parsed stdout or None, parsed stderr or raw text)."""
    def run(*argv):
        capsys.readouterr()
        code = inv.main([str(a) for a in argv])
        out, err = capsys.readouterr()
        parsed_out = json.loads(out) if out.strip() else None
        err = err.strip()
        parsed_err = json.loads(err) if err.startswith("{") else err
        return code, parsed_out, parsed_err
    return run


_COUNTS = {
    "spool": "SELECT count(*) FROM spool",
    "record": "SELECT count(*) FROM record",
    "change_log": "SELECT count(*) FROM change_log",
    "product": "SELECT count(*) FROM product",
    "filament": "SELECT count(*) FROM filament",
    "weighing": "SELECT count(*) FROM weighing",
    "link": "SELECT count(*) FROM link",
}


def _count(table):
    conn = inv_db.connect()
    try:
        return conn.execute(_COUNTS[table]).fetchone()[0]
    finally:
        conn.close()


def _filament(cli, name="Basic Jade"):
    code, out, _ = cli("product", "add", "--kind", "filament", "--name", name, "--material", "PLA",
                       "--color-name", "Jade White", "--unit", "g",
                       "--slug", name.lower().replace(" ", "-"))
    assert code == 0
    return out


def _spool(cli, label="19a", product="Basic Jade"):
    code, out, err = cli("spool", "add", "--label", label, "--product", f"product:{product}")
    assert code == 0, err
    return out


# ------------------------------------------------------------------ catalog and spools

def test_spool_add_and_show(cli):
    prod = _filament(cli)
    assert re.fullmatch(r"[0-9a-f]{32}", prod["uid"])
    _spool(cli)
    code, out, _ = cli("spool", "show", "19a")
    assert code == 0
    assert out["spool"]["label"] == "19a"
    assert out["spool"]["status"] == "on_hand"
    assert out["spool"]["product_id"] == prod["id"]
    assert re.fullmatch(r"[0-9a-f]{32}", out["spool"]["uid"])
    code, out, _ = cli("spool", "list")
    assert [s["label"] for s in out["spools"]] == ["19a"]


def test_product_filament_writes_both_rows(cli):
    _filament(cli)
    assert _count("product") == 1
    assert _count("filament") == 1
    code, out, err = cli("product", "add", "--kind", "filament", "--name", "Bad", "--material", "PLA",
                         "--form", "bogus", "--slug", "bad")
    assert code == 2
    assert _count("product") == 1
    assert _count("filament") == 1
    assert _count("record") == 2


def test_org_add_list(cli):
    code, out, _ = cli("org", "add", "--name", "Acme", "--kind", "both")
    assert code == 0
    code, out, _ = cli("org", "list")
    assert [o["name"] for o in out["orgs"]] == ["Acme"]


def test_duplicate_label_exits_2_and_changes_nothing(cli):
    _filament(cli)
    _spool(cli, "24")
    before = (_count("spool"), _count("record"), _count("change_log"))
    code, out, err = cli("spool", "add", "--label", "24", "--product", "product:Basic Jade")
    assert code == 2
    assert "error" in err
    assert (_count("spool"), _count("record"), _count("change_log")) == before


def test_unknown_spool_label_exits_2(cli):
    assert cli("spool", "show", "99")[0] == 2
    assert cli("spool", "weigh", "99", "100")[0] == 2
    assert cli("spool", "move", "99", "shelf")[0] == 2
    assert cli("spool", "status", "99", "used_up")[0] == 2


def test_weigh_records_method_and_source(cli):
    _filament(cli)
    _spool(cli)
    code, out, err = cli("spool", "weigh", "19a", "812.5", "--method", "reported",
                         "--source", "printer_screen", "--estimate")
    assert code == 0, err
    conn = inv_db.connect()
    row = conn.execute("SELECT * FROM weighing").fetchone()
    assert row["remaining_g"] == 812.5
    assert row["method"] == "reported"
    assert row["source"] == "printer_screen"
    assert row["is_estimate"] == 1


def test_negative_weight_exits_2(cli):
    _filament(cli)
    _spool(cli)
    code, _, _ = cli("spool", "weigh", "19a", "-5")
    assert code == 2
    assert _count("weighing") == 0


def test_spool_move_and_status(cli):
    _filament(cli)
    _spool(cli)
    assert cli("spool", "move", "19a", "cabinet")[0] == 0
    assert cli("spool", "status", "19a", "in_use")[0] == 0
    out = cli("spool", "show", "19a")[1]["spool"]
    assert (out["location"], out["status"]) == ("cabinet", "in_use")
    assert cli("spool", "status", "19a", "lent")[0] == 2


# ------------------------------------------------------------------ stock

def test_stock_receive_and_use(cli):
    code, _, _ = cli("product", "add", "--kind", "consumable", "--name", "Magnet", "--unit", "each")
    assert code == 0
    assert cli("stock", "receive", "product:Magnet", "100")[0] == 0
    assert cli("stock", "use", "product:Magnet", "4", "--reason", "lost")[0] == 0
    code, out, _ = cli("stock", "list")
    assert code == 0
    assert [(s["name"], s["on_hand"]) for s in out["stock"]] == [("Magnet", 96)]
    assert cli("stock", "count", "product:Magnet", "90")[0] == 0
    assert cli("stock", "use", "product:Magnet", "1")[0] == 0
    assert cli("stock", "list")[1]["stock"][0]["on_hand"] == 89
    assert cli("stock", "use", "product:Magnet", "-1")[0] == 2


# ------------------------------------------------------------------ money

def test_parse_money():
    assert inv_db.parse_money("$18.99") == (1899, False)
    assert inv_db.parse_money("~$0.64") == (64, True)
    assert inv_db.parse_money("$18") == (1800, False)
    for bad in ("18.999", "$18.999", "", "abc", "$-1"):
        with pytest.raises(inv_db.InvError):
            inv_db.parse_money(bad)


# ------------------------------------------------------------------ write()

def test_write_rejects_unknown_table():
    conn = inv_db.connect()
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "sqlite_master", "insert", {"name": "x"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, 'org"; DROP TABLE org; --', "insert", {"name": "x"})


def test_write_refuses_change_log():
    conn = inv_db.connect()
    for op in ("insert", "update", "delete"):
        with pytest.raises(inv_db.InvError):
            inv_db.write(conn, "change_log", op, {"op": "insert"}, row_id=1)
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 0


def test_write_rejects_unknown_column():
    conn = inv_db.connect()
    a = inv_db.write(conn, "spool", "insert", {"label": "1"})
    b = inv_db.write(conn, "spool", "insert", {"label": "2"})
    conn.commit()
    evil = "status='used_up' WHERE 1=1 --"
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "spool", "update", {evil: "x"}, row_id=a)
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "spool", "insert", {"label": "3", evil: "x"})
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "spool", "update", {"nonexistent": 1}, row_id=a)
    rows = conn.execute("SELECT id, status FROM spool ORDER BY id").fetchall()
    assert [(r["id"], r["status"]) for r in rows] == [(a, "on_hand"), (b, "on_hand")]
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 2


def test_write_refuses_uid_and_identity_columns():
    conn = inv_db.connect()
    with pytest.raises(inv_db.InvError):
        inv_db.write(conn, "spool", "insert", {"label": "1", "uid": "a" * 32})
    rid = inv_db.write(conn, "spool", "insert", {"label": "1"})
    for col in ("uid", "id", "created_at"):
        with pytest.raises(inv_db.InvError):
            inv_db.write(conn, "spool", "update", {col: "x"}, row_id=rid)


def test_write_logs_before_and_after():
    conn = inv_db.connect()
    rid = inv_db.write(conn, "spool", "insert", {"label": "1"})
    inv_db.write(conn, "spool", "update", {"status": "in_use"}, row_id=rid)
    rows = conn.execute("SELECT * FROM change_log ORDER BY id").fetchall()
    assert [r["op"] for r in rows] == ["insert", "update"]
    assert rows[0]["before_json"] is None
    assert json.loads(rows[0]["after_json"])["label"] == "1"
    assert json.loads(rows[1]["before_json"])["status"] == "on_hand"
    assert json.loads(rows[1]["after_json"])["status"] == "in_use"
    uid = json.loads(rows[0]["after_json"])["uid"]
    assert conn.execute("SELECT table_name FROM record WHERE uid=?", (uid,)).fetchone()[0] == "spool"


def test_undo_checks_columns():
    conn = inv_db.connect()
    rid = inv_db.write(conn, "spool", "insert", {"label": "1"})
    inv_db.write(conn, "spool", "update", {"status": "in_use"}, row_id=rid)
    conn.execute("UPDATE change_log SET before_json=? WHERE id=2",
                 (json.dumps({"status='x' WHERE 1=1 --": "y"}),))
    conn.commit()
    with pytest.raises(inv_db.InvError):
        inv_db.undo(conn)
    assert conn.execute("SELECT status FROM spool").fetchone()[0] == "in_use"
    assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 2
    conn.execute("UPDATE change_log SET table_name='change_log' WHERE id=2")
    conn.commit()
    with pytest.raises(inv_db.InvError):
        inv_db.undo(conn)


# ------------------------------------------------------------------ resolve, edit, undo

def test_resolve_typed_and_uid(cli):
    prod = _filament(cli)
    spool = _spool(cli, "24")
    conn = inv_db.connect()
    table, rid, uid = inv_db.resolve(conn, "spool:24")
    assert (table, rid, uid) == ("spool", spool["id"], spool["uid"])
    assert inv_db.resolve(conn, spool["uid"]) == ("spool", spool["id"], spool["uid"])
    assert inv_db.resolve(conn, "product:Basic Jade")[0] == "product"
    assert inv_db.resolve(conn, prod["uid"])[0] == "product"
    for bad in ("spool:nope", "widget:1", "24", "a" * 32, "spool:24' OR '1'='1"):
        with pytest.raises(inv_db.InvError):
            inv_db.resolve(conn, bad)


def test_uid_stable_when_label_edited(cli):
    _filament(cli)
    spool = _spool(cli, "24")
    code, out, err = cli("edit", "spool:24", "--set", "label=24b")
    assert code == 0, err
    shown = cli("show", "spool:24b")[1]
    assert shown["record"]["uid"] == spool["uid"]
    assert shown["row"]["label"] == "24b"
    assert cli("show", "spool:24")[0] == 2


def test_edit_refuses_uid(cli):
    _filament(cli)
    spool = _spool(cli, "24")
    for field in ("uid", "id", "created_at"):
        code, _, _ = cli("edit", "spool:24", "--set", f"{field}=zzz")
        assert code == 2
    assert cli("show", "spool:24")[1]["row"]["uid"] == spool["uid"]
    assert cli("edit", "spool:24", "--set", "nope=1")[0] == 2
    assert cli("edit", "spool:24", "--set", "novalue")[0] == 2


def test_undo_reverts_insert_update_delete(cli):
    _filament(cli)
    _spool(cli, "1")
    base = cli("show", "spool:1")[1]["row"]
    # update
    assert cli("spool", "status", "1", "used_up")[0] == 0
    code, out, _ = cli("undo")
    assert code == 0 and out["undone"]["op"] == "update"
    assert cli("show", "spool:1")[1]["row"]["status"] == "on_hand"
    # delete
    assert cli("delete", "spool:1")[0] == 0
    assert cli("show", "spool:1")[0] == 2
    code, out, _ = cli("undo")
    assert out["undone"]["op"] == "delete"
    restored = cli("show", "spool:1")[1]["row"]
    assert restored == base
    # insert
    code, out, _ = cli("undo")
    assert out["undone"]["op"] == "insert"
    assert cli("show", "spool:1")[0] == 2
    assert _count("spool") == 0
    conn = inv_db.connect()
    assert conn.execute("SELECT count(*) FROM record WHERE table_name='spool'").fetchone()[0] == 0


def test_undo_empty_exits_2(cli):
    code, _, err = cli("undo")
    assert code == 2
    assert err["error"] == "nothing to undo"


# ------------------------------------------------------------------ links

def test_link_add_show_remove(cli):
    _filament(cli)
    _spool(cli, "1")
    _spool(cli, "2")
    code, out, err = cli("link", "add", "spool:1", "spool:2", "--kind", "see_also")
    assert code == 0, err
    assert cli("link", "add", "spool:1", "spool:2", "--kind", "see_also")[0] == 2
    assert cli("link", "add", "spool:1", "spool:1", "--kind", "see_also")[0] == 2
    code, out, _ = cli("link", "list", "spool:2")
    assert [(l["kind"], l["direction"]) for l in out["links"]] == [("see_also", "in")]
    shown = cli("show", "spool:1")[1]
    assert [l["kind"] for l in shown["links"]] == ["see_also"]
    assert cli("link", "remove", "spool:1", "spool:2", "--kind", "see_also")[0] == 0
    assert cli("link", "list", "spool:1")[1]["links"] == []
    assert cli("link", "remove", "spool:1", "spool:2", "--kind", "see_also")[0] == 2


def test_delete_cascades_links_and_undo_restores_them(cli):
    _filament(cli)
    _spool(cli, "1")
    _spool(cli, "2")
    assert cli("link", "add", "spool:1", "spool:2", "--kind", "see_also")[0] == 0
    assert cli("delete", "spool:1")[0] == 0
    assert _count("link") == 0
    assert cli("link", "list", "spool:2")[1]["links"] == []
    assert cli("undo")[0] == 0
    links = cli("link", "list", "spool:2")[1]["links"]
    assert [(l["kind"], l["direction"]) for l in links] == [("see_also", "in")]
    assert cli("show", "spool:1")[0] == 0


def test_delete_referenced_row_exits_2(cli):
    _filament(cli)
    _spool(cli, "1")
    assert cli("delete", "product:Basic Jade")[0] == 2
    assert cli("show", "product:Basic Jade")[0] == 0


def _unit_rows(line_id):
    conn = inv_db.connect()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT u.seq, e.status, e.source, e.at FROM unit u JOIN unit_event e ON e.unit_id = u.id "
            "WHERE u.order_line_id=? ORDER BY u.seq", (line_id,))]
    finally:
        conn.close()


def test_hand_order_line_creates_one_unit_per_piece(cli):
    assert cli("product", "add", "--kind", "goods", "--name", "Widget")[0] == 0
    assert cli("order", "add", "--label", "H1")[0] == 0
    code, out, err = cli("order", "line", "H1", "--product", "Widget", "--qty", "3")
    assert code == 0, err
    rows = _unit_rows(out["line"]["id"])
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert {(r["status"], r["source"]) for r in rows} == {("ORDERED", "hand")}


def test_hand_order_line_on_received_order_is_received(cli):
    assert cli("product", "add", "--kind", "goods", "--name", "Widget")[0] == 0
    assert cli("order", "add", "--label", "H2", "--received-on", "2026-11-20")[0] == 0
    code, out, err = cli("order", "line", "H2", "--product", "Widget", "--qty", "2")
    assert code == 0, err
    rows = _unit_rows(out["line"]["id"])
    assert [(r["status"], r["source"], r["at"][:10]) for r in rows] == [("RECEIVED", "hand", "2026-11-20")] * 2


def _receive_both(cli, label):
    return cli("unit", "receive", f"{label}:1:1", f"{label}:1:2")


def test_order_line_spools_link_to_units_and_receive_needs_no_label(cli):
    _filament(cli)
    assert cli("order", "add", "--label", "H3")[0] == 0
    code, out, err = cli("order", "line", "H3", "--product", "Basic Jade", "--qty", "2",
                         "--spool-labels", "A,B")
    assert code == 0, err
    conn = inv_db.connect()
    pairs = conn.execute("SELECT s.label, u.seq FROM spool s JOIN unit u ON u.id = s.unit_id "
                         "ORDER BY u.seq").fetchall()
    conn.close()
    assert [tuple(r) for r in pairs] == [("A", 1), ("B", 2)]
    code, _, err = _receive_both(cli, "H3")
    assert code == 0, err
    assert _count("spool") == 2


def test_receive_treats_unlinked_line_spools_as_covering_units(cli):
    _filament(cli)
    assert cli("order", "add", "--label", "H4")[0] == 0
    cli("order", "line", "H4", "--product", "Basic Jade", "--qty", "2", "--spool-labels", "A,B")
    conn = inv_db.connect()
    conn.execute("UPDATE spool SET unit_id = NULL")  # data made before spools were linked
    conn.commit()
    conn.close()
    code, _, err = _receive_both(cli, "H4")
    assert code == 0, err
    assert _count("spool") == 2

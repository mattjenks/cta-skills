import json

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


def _query(sql, params=()):
    conn = inv_db.connect()
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def _product(cli, name="Basic Jade"):
    code, out, err = cli("product", "add", "--kind", "filament", "--name", name, "--material", "PLA",
                         "--unit", "g", "--slug", name.lower().replace(" ", "-"))
    assert code == 0, err
    return out


def _printer(cli, label="P2S"):
    code, out, err = cli("printer", "add", "--label", label, "--model", "Bambu Lab P2S", "--nozzle-mm", "0.4")
    assert code == 0, err
    return out


def _job(cli, label="2026-11-29-widget", *extra):
    code, out, err = cli("job", "add", "--label", label, *extra)
    assert code == 0, err
    return out


def _spool(cli, label="1"):
    code, out, err = cli("spool", "add", "--label", label, "--product", "Basic Jade")
    assert code == 0, err
    return out


# ------------------------------------------------------------------ orders

def test_order_with_lines_and_spools(cli):
    _product(cli, "Basic Jade")
    _product(cli, "Matte Ivory")
    code, order, err = cli("order", "add", "--label", "P", "--order-number", "1001",
                           "--ordered-on", "2026-11-01", "--list-total", "$60.00", "--paid-total", "$54.00")
    assert code == 0, err
    assert order["label"] == "P" and order["list_total"] == 6000 and order["paid_total"] == 5400
    code, line1, err = cli("order", "line", "order:P", "--product", "product:Basic Jade", "--qty", "2",
                           "--list", "$18.99", "--tax", "$1.50", "--paid", "$17.00",
                           "--spool-labels", "a,b")
    assert code == 0, err
    assert line1["line"]["qty"] == 2 and line1["line"]["list_unit"] == 1899
    assert line1["line"]["tax"] == 150 and line1["line"]["paid"] == 1700
    assert [s["label"] for s in line1["spools"]] == ["a", "b"]
    code, line2, err = cli("order", "line", "P", "--product", "Matte Ivory", "--qty", "1",
                           "--list", "$20.00", "--gift", "--spool-labels", "c")
    assert code == 0, err
    assert line2["line"]["is_gift"] == 1
    spools = _query("SELECT label, order_line_id, product_id FROM spool ORDER BY label")
    assert [s["label"] for s in spools] == ["a", "b", "c"]
    assert spools[0]["order_line_id"] == line1["line"]["id"] == spools[1]["order_line_id"]
    assert spools[2]["order_line_id"] == line2["line"]["id"]
    assert spools[0]["product_id"] == line1["line"]["product_id"]
    code, shown, _ = cli("order", "show", "P")
    assert code == 0
    assert len(shown["lines"]) == 2 and [s["label"] for s in shown["spools"]] == ["a", "b", "c"]
    code, listed, _ = cli("order", "list")
    assert [o["label"] for o in listed["orders"]] == ["P"]


def test_order_line_spool_label_clash_changes_nothing(cli):
    _product(cli)
    _spool(cli, "a")
    cli("order", "add", "--label", "P")
    code, _, err = cli("order", "line", "P", "--product", "Basic Jade", "--qty", "2", "--spool-labels", "b,a")
    assert code == 2
    assert _query("SELECT count(*) AS n FROM order_line")[0]["n"] == 0
    assert _query("SELECT count(*) AS n FROM spool")[0]["n"] == 1


def test_estimate_flag_from_tilde(cli):
    _product(cli)
    code, order, _ = cli("order", "add", "--label", "Q", "--list-total", "~$10.00")
    assert code == 0 and order["list_total"] == 1000 and order["is_estimate"] == 1
    code, order, _ = cli("order", "add", "--label", "R", "--list-total", "$10.00")
    assert order["is_estimate"] == 0
    code, line, _ = cli("order", "line", "Q", "--product", "Basic Jade", "--qty", "1", "--list", "~$0.64")
    assert code == 0 and line["line"]["list_unit"] == 64 and line["line"]["is_estimate"] == 1
    code, line, _ = cli("order", "line", "Q", "--product", "Basic Jade", "--qty", "1", "--list", "$0.64")
    assert line["line"]["is_estimate"] == 0
    code, _, _ = cli("order", "line", "Q", "--product", "Basic Jade", "--qty", "1", "--list", "cheap")
    assert code == 2


# ------------------------------------------------------------------ printers, jobs

def test_printer_and_ams(cli):
    _printer(cli)
    code, ams, err = cli("ams", "add", "--printer", "P2S", "--model", "AMS 2 Pro", "--slots", "4")
    assert code == 0, err
    assert ams["slots"] == 4
    code, listed, _ = cli("printer", "list")
    assert [p["label"] for p in listed["printers"]] == ["P2S"]
    code, _, _ = cli("printer", "add", "--label", "P2S")
    assert code == 2


def test_job_lifecycle(cli):
    _printer(cli)
    job = _job(cli, "2026-11-29-widget", "--printer", "P2S", "--status", "printing",
               "--started-at", "2026-11-29T10:00", "--est-minutes", "90", "--est-grams", "40")
    assert job["status"] == "printing" and job["finished_at"] is None and job["date_precision"] == "exact"
    code, upd, err = cli("job", "update", "2026-11-29-widget", "--status", "completed",
                         "--finished-at", "2026-11-29T11:35", "--actual-minutes", "95",
                         "--actual-grams", "41.5", "--figures-source", "printer_screen")
    assert code == 0, err
    assert upd["status"] == "completed" and upd["actual_grams"] == 41.5
    assert upd["figures_source"] == "printer_screen"
    code, shown, _ = cli("job", "show", "job:2026-11-29-widget")
    assert shown["job"]["actual_minutes"] == 95 and shown["usage"] == []
    code, listed, _ = cli("job", "list", "--status", "completed")
    assert [j["label"] for j in listed["jobs"]] == ["2026-11-29-widget"]
    code, listed, _ = cli("job", "list", "--status", "failed")
    assert listed["jobs"] == []
    code, _, _ = cli("job", "update", "2026-11-29-widget", "--status", "bogus")
    assert code == 2
    code, _, _ = cli("job", "update", "2026-11-29-widget", "--date-precision", "week")
    assert code == 2
    code, upd, _ = cli("job", "update", "2026-11-29-widget", "--date-precision", "day")
    assert code == 0 and upd["date_precision"] == "day"
    code, _, _ = cli("job", "update", "2026-11-29-widget", "--date-precision", "before")
    assert code == 2  # a date is a plain date; "before" is not a precision


def test_job_label_unique(cli):
    _job(cli, "dup")
    code, _, err = cli("job", "add", "--label", "dup")
    assert code == 2
    assert _query("SELECT count(*) AS n FROM print_job")[0]["n"] == 1


def test_job_undo(cli):
    _job(cli, "gone")
    assert cli("undo")[0] == 0
    assert _query("SELECT count(*) AS n FROM print_job")[0]["n"] == 0


# ------------------------------------------------------------------ usage

def test_usage_add_and_show(cli):
    _product(cli)
    _printer(cli)
    cli("ams", "add", "--printer", "P2S", "--slots", "4")
    _spool(cli, "7")
    _job(cli, "j1")
    ams_id = _query("SELECT id FROM ams_unit")[0]["id"]
    code, usage, err = cli("usage", "add", "--job", "j1", "--spool", "7", "--grams", "12.5", "--plate", "1",
                           "--ams", str(ams_id), "--slot", "3",
                           "--slot-hex", "#00AE42", "--confidence", "assumed")
    assert code == 0, err
    assert usage["grams"] == 12.5 and usage["confidence"] == "assumed"
    assert usage["slot"] == 3 and usage["slot_color_hex"] == "#00AE42" and usage["plate_no"] == 1
    assert usage["ams_unit_id"] == ams_id
    code, shown, _ = cli("job", "show", "j1")
    assert [u["grams"] for u in shown["usage"]] == [12.5]


def test_usage_needs_existing_job_and_spool(cli):
    _product(cli)
    _spool(cli, "7")
    _job(cli, "j1")
    code, _, _ = cli("usage", "add", "--job", "nope", "--spool", "7", "--grams", "5")
    assert code == 2
    code, _, _ = cli("usage", "add", "--job", "j1", "--spool", "99", "--grams", "5")
    assert code == 2
    code, _, _ = cli("usage", "add", "--job", "j1", "--spool", "7", "--grams", "-5")
    assert code == 2
    assert _query("SELECT count(*) AS n FROM usage")[0]["n"] == 0


def test_usage_confidence_enum(cli):
    _product(cli)
    _spool(cli, "7")
    _job(cli, "j1")
    for value in ("confirmed", "assumed", "unknown"):
        code, out, err = cli("usage", "add", "--job", "j1", "--spool", "7", "--grams", "1",
                             "--confidence", value)
        assert code == 0, err
    code, _, _ = cli("usage", "add", "--job", "j1", "--spool", "7", "--grams", "1", "--confidence", "sure")
    assert code == 2
    assert _query("SELECT count(*) AS n FROM usage")[0]["n"] == 3


# ------------------------------------------------------------------ maintenance

def test_maintenance_links_job(cli):
    _printer(cli)
    _job(cli, "j1")
    code, out, err = cli("maintenance", "add", "--printer", "P2S", "--kind", "calibrate", "--job", "j1",
                         "--at", "2026-11-29T12:00")
    assert code == 0, err
    job_id = _query("SELECT id FROM print_job")[0]["id"]
    assert out["job_id"] == job_id and out["kind"] == "calibrate"
    code, listed, _ = cli("maintenance", "list", "--printer", "P2S")
    assert [m["kind"] for m in listed["maintenance"]] == ["calibrate"]
    code, _, _ = cli("maintenance", "add", "--printer", "P2S", "--kind", "polish")
    assert code == 2
    code, _, _ = cli("maintenance", "add", "--printer", "P2S", "--kind", "oil", "--job", "missing")
    assert code == 2


# ------------------------------------------------------------------ printer names

def _named(cli, label, name, model="Forge X1"):
    return cli("printer", "add", "--label", label, "--model", model, "--name", name)


def test_printer_add_with_name_and_list(cli):
    code, out, err = _named(cli, "X1", "Forge")
    assert code == 0, err
    assert out["name"] == "Forge"
    _printer(cli)  # no name stays valid
    code, listed, _ = cli("printer", "list")
    assert [(p["label"], p["name"]) for p in listed["printers"]] == [("X1", "Forge"), ("P2S", None)]


def test_printer_blank_name_is_none_and_names_are_stripped(cli):
    code, out, err = _named(cli, "X1", "")
    assert code == 0, err
    code, out, err = _named(cli, "X2", "   ")
    assert code == 0, err
    code, listed, _ = cli("printer", "list")
    assert [(p["label"], p["name"]) for p in listed["printers"]] == [("X1", None), ("X2", None)]
    code, out, err = _named(cli, "X3", " Hammer ")
    assert code == 0, err
    assert out["name"] == "Hammer"


def test_printer_ref_by_name_any_case(cli):
    _named(cli, "X1", "Forge")
    code, ams, err = cli("ams", "add", "--printer", "forge", "--slots", "4")
    assert code == 0, err
    assert ams["printer_id"] == _query("SELECT id FROM printer")[0]["id"]
    code, out, err = cli("edit", "printer:FORGE", "--set", "notes=bench")
    assert code == 0, err
    assert out["row"]["notes"] == "bench"
    code, out, err = cli("edit", "printer:X1", "--set", "name=Anvil")
    assert code == 0, err
    assert out["row"]["name"] == "Anvil"
    code, _, _ = cli("ams", "add", "--printer", "x1", "--slots", "4")  # labels stay case-sensitive
    assert code == 2


def test_printer_duplicate_name_rejected(cli):
    _named(cli, "X1", "Forge")
    code, _, err = _named(cli, "X2", "forge")
    assert code == 2 and err
    assert _query("SELECT count(*) AS n FROM printer")[0]["n"] == 1
    _named(cli, "X2", "Anvil")
    code, _, err = cli("edit", "printer:X2", "--set", "name=FORGE")
    assert code == 2 and "error" in err


def test_printer_name_equal_to_other_label_rejected(cli):
    _printer(cli)
    code, _, err = _named(cli, "X1", "P2S")
    assert code == 2 and err
    _named(cli, "X1", "Forge")
    code, _, _ = cli("edit", "printer:X1", "--set", "name=p2s")
    assert code == 2
    assert _query("SELECT name FROM printer WHERE label='X1'")[0]["name"] == "Forge"


def test_printer_label_equal_to_other_name_rejected(cli):
    _named(cli, "X1", "Forge")
    code, _, err = cli("printer", "add", "--label", "forge")
    assert code == 2 and err
    _printer(cli)
    code, _, _ = cli("edit", "printer:P2S", "--set", "label=Forge")
    assert code == 2


def test_listings_show_printer_name(cli):
    _named(cli, "X1", "Forge")
    _job(cli, "j1", "--printer", "Forge")
    cli("maintenance", "add", "--printer", "Forge", "--kind", "oil")
    code, jobs, _ = cli("job", "list")
    assert (jobs["jobs"][0]["printer"], jobs["jobs"][0]["printer_name"]) == ("X1", "Forge")
    code, maint, _ = cli("maintenance", "list", "--printer", "forge")
    assert (maint["maintenance"][0]["printer"], maint["maintenance"][0]["printer_name"]) == ("X1", "Forge")


def test_migration_006_leaves_existing_printers_unnamed(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for version, script in inv_db._migration_files():
        if version <= 5:
            conn.executescript(script.read_text())
    conn.execute("PRAGMA user_version = 5")
    conn.execute("INSERT INTO record(uid, table_name) VALUES ('a', 'printer')")
    conn.execute("INSERT INTO printer(uid, label) VALUES ('a', 'P2S')")
    conn.commit()
    assert inv_db.migrate(conn) == 8
    assert conn.execute("SELECT name FROM printer").fetchone()[0] is None

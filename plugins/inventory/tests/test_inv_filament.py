"""Usage by filament, equipment, maintenance time, migration 003 and the review fixes that ride with it."""
import json
import sqlite3
import uuid

import pytest

import inv
import inv_db

SLUG = "acme-pla-black"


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


def ok(cli, *argv):
    code, out, err = cli(*argv)
    assert code == 0, err
    return out


def _query(sql, params=()):
    conn = inv_db.connect()
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def _count(table):
    return _query(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def _filament(cli, name="Acme PLA Black", slug=SLUG, net="1000"):
    return ok(cli, "product", "add", "--kind", "filament", "--name", name, "--material", "PLA",
              "--unit", "g", "--net-weight-g", net, "--slug", slug)


def _spool(cli, label="1", product="Acme PLA Black"):
    return ok(cli, "spool", "add", "--label", label, "--product", product)


def _job(cli, label="j1", finished="2026-11-05T12:00:00"):
    return ok(cli, "job", "add", "--label", label, "--finished-at", finished)


def _write_json(tmp_path, data, name="in.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ------------------------------------------------------------------ slug

def test_filament_slug_required_and_unique(cli):
    ok(cli, "org", "add", "--name", "Acme", "--kind", "manufacturer")
    args = ("product", "add", "--kind", "filament", "--name", "Acme PLA Black", "--material", "PLA",
            "--manufacturer", "Acme", "--line", "Basic", "--color-name", "Jet Black", "--unit", "g")
    code, out, err = cli(*args)
    assert code == 2 and out is None
    assert "acme-pla-basic-jet-black" in err["error"]  # the proposal
    assert _count("product") == 0 and _count("filament") == 0 and _count("record") == 1
    for bad in ("Bad Slug", "-x", "x-", "a--b", "UPPER", ""):
        code, _, err = cli(*args, "--slug", bad)
        assert code == 2, bad
    assert _count("product") == 0
    made = ok(cli, *args, "--slug", "acme-pla-basic-jet-black")
    assert made["filament"]["slug"] == "acme-pla-basic-jet-black"
    code, _, err = cli(*args, "--slug", "acme-pla-basic-jet-black")
    assert code == 2
    assert _count("product") == 1 and _count("filament") == 1


def test_filament_ref_by_slug(cli):
    made = _filament(cli)
    by_slug = ok(cli, "show", f"filament:{SLUG}")
    assert by_slug["row"]["slug"] == SLUG
    assert by_slug["record"]["uid"] == made["filament"]["uid"]
    assert ok(cli, "show", made["filament"]["uid"])["row"]["slug"] == SLUG
    code, _, _ = cli("show", "filament:no-such-slug")
    assert code == 2


# ------------------------------------------------------------------ usage

def test_usage_by_filament_without_spool(cli):
    made = _filament(cli)
    _job(cli)
    usage = ok(cli, "usage", "add", "--job", "j1", "--filament", SLUG, "--grams", "20")
    assert usage["spool_id"] is None and usage["filament_id"] == made["filament"]["id"]
    shown = ok(cli, "job", "show", "j1")
    assert [(u["grams"], u["spool"]) for u in shown["usage"]] == [(20, None)]


def test_usage_spool_fills_filament(cli):
    made = _filament(cli)
    _spool(cli)
    _job(cli)
    usage = ok(cli, "usage", "add", "--job", "j1", "--spool", "1", "--grams", "20")
    assert usage["filament_id"] == made["filament"]["id"] and usage["spool_id"] is not None
    both = ok(cli, "usage", "add", "--job", "j1", "--spool", "1", "--filament", f"filament:{SLUG}",
              "--grams", "5")
    assert both["filament_id"] == made["filament"]["id"]


def test_usage_spool_filament_mismatch_exits_2(cli):
    _filament(cli)
    _filament(cli, name="Acme PLA White", slug="acme-pla-white")
    _spool(cli)
    _job(cli)
    code, _, err = cli("usage", "add", "--job", "j1", "--spool", "1", "--filament", "acme-pla-white",
                       "--grams", "5")
    assert code == 2 and "error" in err
    code, _, _ = cli("usage", "add", "--job", "j1", "--grams", "5")  # neither
    assert code == 2
    ok(cli, "spool", "add", "--label", "bare")  # a spool with no filament cannot fill one
    code, _, _ = cli("usage", "add", "--job", "j1", "--spool", "bare", "--grams", "5")
    assert code == 2
    assert _count("usage") == 0


# ------------------------------------------------------------------ views

def test_spool_remaining_ignores_unspooled_usage(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "1000", "--at", "2026-11-01T10:00:00")
    _job(cli)
    ok(cli, "usage", "add", "--job", "j1", "--filament", SLUG, "--grams", "100")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 1000
    ok(cli, "usage", "add", "--job", "j1", "--spool", "1", "--grams", "30")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 970


def test_filament_on_hand_subtracts_unspooled_usage(cli):
    _filament(cli)
    _spool(cli, "1")
    _spool(cli, "2")
    _spool(cli, "3")
    ok(cli, "spool", "weigh", "1", "1000", "--at", "2026-11-01T10:00:00")
    ok(cli, "spool", "weigh", "2", "500", "--at", "2026-11-02T10:00:00")
    ok(cli, "spool", "weigh", "3", "10", "--at", "2026-11-01T10:00:00")
    ok(cli, "spool", "status", "3", "used_up")  # not open: not counted
    _job(cli, "before", "2026-10-30T12:00:00")
    _job(cli, "after", "2026-11-05T12:00:00")
    ok(cli, "usage", "add", "--job", "before", "--filament", SLUG, "--grams", "50")  # older than the weigh-ins
    ok(cli, "usage", "add", "--job", "after", "--filament", SLUG, "--grams", "120")
    ok(cli, "usage", "add", "--job", "after", "--spool", "1", "--grams", "30")
    rows = _query("SELECT filament_id, slug, on_hand_g FROM v_filament_on_hand")
    assert [(r["slug"], r["on_hand_g"]) for r in rows] == [(SLUG, 970 + 500 - 120)]
    out = ok(cli, "report", "filament")
    assert [(f["slug"], f["on_hand_g"]) for f in out["filaments"]] == [(SLUG, 1350)]
    assert ok(cli, "report", "filament", SLUG)["filaments"][0]["on_hand_g"] == 1350
    assert cli("report", "filament", "no-such-slug")[0] == 2


def _priced_spool(cli, order, label, price, product="Acme PLA Black"):
    ok(cli, "order", "line", order, "--product", product, "--qty", "1", "--list", price,
       "--spool-labels", label)


def test_job_cost_filament_average_fallback(cli):
    _filament(cli)
    ok(cli, "order", "add", "--label", "P")
    _priced_spool(cli, "P", "1", "$20.00")  # 2000 cents per kg
    _priced_spool(cli, "P", "2", "$30.00")  # 3000
    _job(cli)
    ok(cli, "usage", "add", "--job", "j1", "--spool", "1", "--grams", "100")  # 200 cents at its own price
    ok(cli, "usage", "add", "--job", "j1", "--filament", SLUG, "--grams", "100")  # 250 at the average
    job = ok(cli, "report", "job-cost", "j1")["jobs"][0]
    assert job["filament_cents"] == 450 and job["unpriced_g"] == 0
    cost = _query("SELECT filament_cents, unpriced_g FROM v_job_cost WHERE label='j1'")[0]
    assert cost == {"filament_cents": 450, "unpriced_g": 0}


def test_job_cost_null_when_unpriced(cli):
    _filament(cli)
    _filament(cli, name="Acme PLA Red", slug="acme-pla-red")
    ok(cli, "order", "add", "--label", "P")
    _priced_spool(cli, "P", "1", "$20.00")
    _job(cli)
    ok(cli, "usage", "add", "--job", "j1", "--spool", "1", "--grams", "100")
    assert ok(cli, "report", "job-cost", "j1")["jobs"][0]["filament_cents"] == 200
    ok(cli, "usage", "add", "--job", "j1", "--filament", "acme-pla-red", "--grams", "40")  # no price at all
    job = ok(cli, "report", "job-cost", "j1")["jobs"][0]
    assert job["filament_cents"] is None and job["unpriced_g"] == 40


# ------------------------------------------------------------------ equipment, orders, maintenance

def test_equipment_product_and_printer_price(cli):
    ok(cli, "product", "add", "--kind", "equipment", "--name", "Test Printer", "--unit", "each")
    ok(cli, "product", "add", "--kind", "consumable", "--name", "Glue", "--unit", "each")
    ok(cli, "order", "add", "--label", "Q")
    ok(cli, "order", "line", "Q", "--product", "Test Printer", "--list", "$500.00", "--paid", "$450.00")
    ok(cli, "order", "line", "Q", "--product", "Glue", "--list", "$5.00")
    code, _, _ = cli("printer", "add", "--label", "PX", "--product", "Test Printer", "--order-line", "Q:2")
    assert code == 2  # line 2 is a different product
    assert _count("printer") == 0
    made = ok(cli, "printer", "add", "--label", "PX", "--model", "Test", "--product", "Test Printer",
              "--order-line", "Q:1")
    assert made["product_id"] and made["order_line_id"]
    row = ok(cli, "printer", "list")["printers"][0]
    assert (row["product"], row["list_cents"], row["paid_cents"]) == ("Test Printer", 50000, 45000)


def test_maintenance_hands_on_time_and_parts(cli):
    ok(cli, "printer", "add", "--label", "P2S", "--model", "X", "--nozzle-mm", "0.4")
    ok(cli, "product", "add", "--kind", "consumable", "--name", "Rail Oil", "--unit", "each")
    ok(cli, "stock", "receive", "Rail Oil", "5")
    m = ok(cli, "maintenance", "add", "--printer", "P2S", "--kind", "oil", "--tasks", "oil rails,clean bed",
           "--hands-on-min", "20", "--machine-min", "35.5", "--at", "2026-11-29T12:00")
    assert (m["tasks"], m["hands_on_minutes"], m["machine_minutes"]) == ("oil rails,clean bed", 20, 35.5)
    use = ok(cli, "stock", "use", "Rail Oil", "1", "--maintenance", m["id"])
    assert use["maintenance_id"] == m["id"]
    listed = ok(cli, "maintenance", "list", "--printer", "P2S")["maintenance"][0]
    assert listed["hands_on_minutes"] == 20 and listed["parts"] == [{"product": "Rail Oil", "qty": 1}]
    assert cli("maintenance", "add", "--printer", "P2S", "--kind", "oil", "--hands-on-min", "-3")[0] == 2
    assert cli("maintenance", "add", "--printer", "P2S", "--kind", "oil", "--machine-min", "lots")[0] == 2
    assert cli("stock", "use", "Rail Oil", "1", "--maintenance", "999")[0] == 2
    assert _count("maintenance") == 1 and _count("stock_move") == 2


def test_order_expected_on_is_iso(cli):
    order = ok(cli, "order", "add", "--label", "P", "--expected-on", "2026-11-30")
    assert order["expected_on"] == "2026-11-30"
    order = ok(cli, "order", "add", "--label", "Q", "--expected-on", "2026-12-01 09:00")
    assert order["expected_on"] == "2026-12-01T09:00:00"
    code, _, _ = cli("order", "add", "--label", "R", "--expected-on", "soon")
    assert code == 2
    assert _count("purchase_order") == 2


# ------------------------------------------------------------------ migration 003

def _v2_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for version, script in inv_db._migration_files():
        if version <= 2:
            conn.executescript(script.read_text())
    conn.execute("PRAGMA user_version = 2")
    return conn


def _rec(conn, table):
    uid = uuid.uuid4().hex
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
    return uid


def test_migration_003_keeps_existing_rows(tmp_path):
    conn = _v2_db(tmp_path / "old.db")
    p1 = conn.execute("INSERT INTO product(uid, kind, name, unit) VALUES (?, 'filament', 'A', 'g')",
                      (_rec(conn, "product"),)).lastrowid
    p2 = conn.execute("INSERT INTO product(uid, kind, name, unit) VALUES (?, 'filament', 'B', 'g')",
                      (_rec(conn, "product"),)).lastrowid
    pc = conn.execute("INSERT INTO product(uid, kind, name) VALUES (?, 'consumable', 'Glue')",
                      (_rec(conn, "product"),)).lastrowid
    f1 = conn.execute("INSERT INTO filament(uid, product_id, material, net_weight_g) VALUES (?, ?, 'PLA', 1000)",
                      (_rec(conn, "filament"), p1)).lastrowid
    f2 = conn.execute("INSERT INTO filament(uid, product_id, material, net_weight_g) VALUES (?, ?, 'PETG', 1000)",
                      (_rec(conn, "filament"), p2)).lastrowid
    s1 = conn.execute("INSERT INTO spool(uid, label, product_id) VALUES (?, '1', ?)",
                      (_rec(conn, "spool"), p1)).lastrowid
    s2 = conn.execute("INSERT INTO spool(uid, label, product_id) VALUES (?, '2', ?)",
                      (_rec(conn, "spool"), p2)).lastrowid
    job = conn.execute("INSERT INTO print_job(uid, label, finished_at) VALUES (?, 'j', '2026-11-05')",
                       (_rec(conn, "print_job"),)).lastrowid
    for spool, grams in ((s1, 10), (s2, 20), (s1, 5)):
        conn.execute("INSERT INTO usage(uid, job_id, spool_id, grams, notes) VALUES (?, ?, ?, ?, 'keep')",
                     (_rec(conn, "usage"), job, spool, grams))
    conn.execute("INSERT INTO stock_move(uid, product_id, at, qty, reason) VALUES (?, ?, '2026-11-01', 3, 'received')",
                 (_rec(conn, "stock_move"), pc))
    conn.commit()
    before_usage = [dict(r) for r in conn.execute("SELECT * FROM usage ORDER BY id")]
    before_product = [dict(r) for r in conn.execute("SELECT * FROM product ORDER BY id")]

    assert inv_db.migrate(conn) == 7
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    after = [dict(r) for r in conn.execute("SELECT * FROM usage ORDER BY id")]
    assert [r["shore_hardness"] for r in conn.execute("SELECT shore_hardness FROM filament")] == [None, None]
    assert [r["filament_id"] for r in after] == [f1, f2, f1]
    for old, new in zip(before_usage, after):
        assert {k: v for k, v in new.items() if k != "filament_id"} == old
    assert [dict(r) for r in conn.execute("SELECT * FROM product ORDER BY id")] == before_product
    conn.execute("INSERT INTO product(uid, kind, name) VALUES (?, 'equipment', 'Cabinet')", (_rec(conn, "product"),))
    # the rebuilt tables still reference the right parents
    assert conn.execute("SELECT count(*) FROM v_spool_remaining").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM v_stock_on_hand").fetchone()[0] == 1
    assert inv_db.migrate(conn) == 7


def test_migration_aborts_on_foreign_key_violation(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001-ok.sql").write_text("CREATE TABLE parent (id INTEGER PRIMARY KEY);\n"
                                       "CREATE TABLE child (id INTEGER PRIMARY KEY, p INTEGER REFERENCES parent(id));\n")
    (folder / "002-bad.sql").write_text("INSERT INTO child(p) VALUES (99);\n")
    monkeypatch.setattr(inv_db, "MIGRATIONS_DIR", folder)
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("PRAGMA foreign_keys=ON")
    with pytest.raises(inv_db.InvDbError, match="foreign"):
        inv_db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM child").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert not conn.in_transaction


# ------------------------------------------------------------------ edit and import fixes

def test_edit_set_number_columns(cli):
    _filament(cli)
    _spool(cli)
    _job(cli)
    ok(cli, "edit", "spool:1", "--set", "tare_g=250")
    assert _query("SELECT typeof(tare_g) AS t, tare_g FROM spool") == [{"t": "real", "tare_g": 250.0}]
    ok(cli, "edit", "job:j1", "--set", "quantity=3", "est_grams=12.5")
    row = _query("SELECT typeof(quantity) AS q, quantity, typeof(est_grams) AS g, est_grams FROM print_job")[0]
    assert row == {"q": "integer", "quantity": 3, "g": "real", "est_grams": 12.5}
    for bad in ("quantity=abc", "quantity=1.5", "est_grams=heavy", "est_grams=nan", "quantity=1e3"):
        code, _, err = cli("edit", "job:j1", "--set", bad)
        assert code == 2, bad
    assert _query("SELECT quantity FROM print_job")[0]["quantity"] == 3
    ok(cli, "edit", "spool:1", "--set", "tare_g=")  # clearing a nullable number is allowed
    assert _query("SELECT tare_g FROM spool")[0]["tare_g"] is None
    ok(cli, "edit", "spool:1", "--set", "location=shelf 3")  # text stays text
    assert _query("SELECT location FROM spool")[0]["location"] == "shelf 3"


def test_edit_cannot_clear_job_time(cli):
    ok(cli, "job", "add", "--label", "j1", "--finished-at", "2026-11-05")
    code, _, err = cli("edit", "job:j1", "--set", "finished_at=")
    assert code == 2 and "time" in err["error"]
    assert _query("SELECT finished_at FROM print_job")[0]["finished_at"] == "2026-11-05"
    ok(cli, "edit", "job:j1", "--set", "started_at=2026-11-04T09:00")
    ok(cli, "edit", "job:j1", "--set", "finished_at=")  # it keeps started_at, so it keeps a time
    assert _query("SELECT started_at, finished_at FROM print_job") == [
        {"started_at": "2026-11-04T09:00:00", "finished_at": None}]
    code, _, _ = cli("edit", "job:j1", "--set", "started_at=")
    assert code == 2


def test_import_undated_job_gets_time(cli, tmp_path):
    data = {"jobs": [{"label": "done"}, {"label": "running", "status": "printing"},
                     {"label": "dated", "finished_at": "2026-11-05"}]}
    ok(cli, "import", _write_json(tmp_path, data))
    jobs = {r["label"]: r for r in _query("SELECT label, started_at, finished_at FROM print_job")}
    assert jobs["done"]["finished_at"] and jobs["done"]["started_at"] is None
    assert jobs["running"]["started_at"] and jobs["running"]["finished_at"] is None
    assert jobs["dated"] == {"label": "dated", "started_at": None, "finished_at": "2026-11-05"}


def test_import_same_file_twice_exits_2(cli, tmp_path):
    data = {"products": [{"name": "Glue", "kind": "consumable", "unit": "each"}]}
    path = _write_json(tmp_path, data)
    ok(cli, "import", path)
    runs = _query("SELECT sha256, file_name FROM import_run")
    assert len(runs) == 1 and len(runs[0]["sha256"]) == 64 and runs[0]["file_name"] == "in.json"
    before = (_count("product"), _count("record"), _count("change_log"), _count("import_run"))
    code, _, err = cli("import", path)
    assert code == 2 and "already imported" in err["error"]
    assert (_count("product"), _count("record"), _count("change_log"), _count("import_run")) == before
    copy = _write_json(tmp_path, data, "copy.json")  # the same bytes under another name
    assert cli("import", copy)[0] == 2
    other = _write_json(tmp_path, {"products": [{"name": "Tape", "kind": "consumable"}]}, "other.json")
    ok(cli, "import", other)
    assert _count("import_run") == 2


def test_import_nested_error_keeps_reason(cli, tmp_path):
    data = {"products": [{"name": "A", "kind": "filament",
                          "filament": {"material": "PLA", "slug": "a-b", "bogus": 1}}]}
    code, _, err = cli("import", _write_json(tmp_path, data))
    assert code == 2
    assert "products[0]" in err["error"] and "filament" in err["error"] and "bogus" in err["error"]
    data = {"products": [{"name": "A", "kind": "filament", "filament": {"material": "PLA"}}]}
    code, _, err = cli("import", _write_json(tmp_path, data, "b.json"))
    assert code == 2 and "slug" in err["error"]
    data = {"orders": [{"label": "P", "lines": [{"product": "nope"}]}]}
    code, _, err = cli("import", _write_json(tmp_path, data, "c.json"))
    assert code == 2 and "lines[0]" in err["error"] and "nope" in err["error"]
    assert _count("product") == 0 and _count("import_run") == 0


# ------------------------------------------------------------------ shore hardness

def _tpu(cli, *extra, slug="acme-tpu-75a-black", name="Acme TPU Black"):
    return cli("product", "add", "--kind", "filament", "--name", name, "--material", "TPU", "--unit", "g",
               "--diameter-mm", "2.85", "--slug", slug, *extra)


def test_shore_hardness_add_normalizes_case_and_space(cli):
    code, out, err = _tpu(cli, "--shore-hardness", " 75a ")
    assert code == 0, err
    assert out["filament"]["shore_hardness"] == "75A"
    code, out, err = _tpu(cli, "--shore-hardness", "68d", slug="acme-tpu-68d", name="Acme TPU D")
    assert code == 0 and out["filament"]["shore_hardness"] == "68D"


def test_shore_hardness_drops_leading_zeros(cli):
    code, out, err = _tpu(cli, "--shore-hardness", "075a")
    assert code == 0, err
    assert out["filament"]["shore_hardness"] == "75A"


def test_shore_hardness_blank_is_none(cli):
    code, out, err = _tpu(cli, "--shore-hardness", "  ")
    assert code == 0, err
    assert out["filament"]["shore_hardness"] is None


@pytest.mark.parametrize("bad", ["101A", "75", "A", "75B", "7 5A", "1234A", "75AA", "-5A"])
def test_shore_hardness_bad_value_exits_2_on_add(cli, bad):
    code, _, err = _tpu(cli, "--shore-hardness", bad)
    assert code == 2 and "shore" in err["error"].lower()
    assert _count("filament") == 0


def test_shore_hardness_edit_sets_clears_and_rejects(cli):
    _tpu(cli)
    ref = "filament:acme-tpu-75a-black"
    out = ok(cli, "edit", ref, "--set", "shore_hardness=95a")
    assert out["row"]["shore_hardness"] == "95A"
    code, _, err = cli("edit", ref, "--set", "shore_hardness=101A")
    assert code == 2 and "shore" in err["error"].lower()
    code, _, _ = cli("edit", ref, "--set", "shore_hardness=soft")
    assert code == 2
    assert ok(cli, "show", ref)["row"]["shore_hardness"] == "95A"
    out = ok(cli, "edit", ref, "--set", "shore_hardness=")
    assert out["row"]["shore_hardness"] is None


def test_shore_hardness_check_constraint_rejects_junk():
    conn = inv_db.connect()
    pid = conn.execute("INSERT INTO product(uid, kind, name, unit) VALUES (?, 'filament', 'X', 'g')",
                       (_rec(conn, "product"),)).lastrowid
    for bad in ("soft", "75", "A", "1234A", "7A5A"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO filament(uid, product_id, material, slug, shore_hardness) "
                         "VALUES (?, ?, 'TPU', 'x-tpu', ?)", (_rec(conn, "filament"), pid, bad))
    conn.execute("INSERT INTO filament(uid, product_id, material, slug, shore_hardness) "
                 "VALUES (?, ?, 'TPU', 'x-tpu', '95A')", (_rec(conn, "filament"), pid))
    conn.close()


def test_import_checks_shore_hardness_like_the_cli(cli, tmp_path):
    data = {"products": [{"name": "Acme TPU", "kind": "filament",
                          "filament": {"material": "TPU", "slug": "acme-tpu", "shore_hardness": "150A"}}]}
    code, _, err = cli("import", _write_json(tmp_path, data))
    assert code == 2 and "shore" in err["error"].lower()
    assert _count("product") == 0 and _count("import_run") == 0
    data = {"products": [{"name": "Acme TPU", "kind": "filament",
                          "filament": {"material": "TPU", "slug": "acme-tpu", "shore_hardness": "75a"}}]}
    ok(cli, "import", _write_json(tmp_path, data, "b.json"))
    assert _query("SELECT shore_hardness FROM filament") == [{"shore_hardness": "75A"}]


def test_slug_proposal_includes_hardness_after_material(cli):
    ok(cli, "org", "add", "--name", "Acme")
    code, _, err = cli("product", "add", "--kind", "filament", "--name", "Acme TPU Black", "--material", "TPU",
                       "--manufacturer", "Acme", "--shore-hardness", "75a", "--color-name", "Black")
    assert code == 2 and "acme-tpu-75a-black" in err["error"]
    code, _, err = cli("product", "add", "--kind", "filament", "--name", "Acme PLA Black", "--material", "PLA",
                       "--manufacturer", "Acme", "--color-name", "Black")
    assert code == 2 and "acme-pla-black" in err["error"]


def test_listings_show_material_diameter_and_hardness(cli):
    _tpu(cli, "--shore-hardness", "75A")
    _filament(cli)
    ok(cli, "product", "add", "--kind", "consumable", "--name", "Nozzle", "--unit", "each")
    ok(cli, "spool", "add", "--label", "1", "--product", "Acme TPU Black")
    ok(cli, "spool", "add", "--label", "2", "--product", "Nozzle")
    products = {p["name"]: p for p in ok(cli, "product", "list")["products"]}
    assert (products["Acme TPU Black"]["diameter_mm"], products["Acme TPU Black"]["shore_hardness"]) == (2.85, "75A")
    assert products["Acme PLA Black"]["shore_hardness"] is None
    spools = {s["label"]: s for s in ok(cli, "spool", "list")["spools"]}
    assert (spools["1"]["material"], spools["1"]["diameter_mm"], spools["1"]["shore_hardness"]) == ("TPU", 2.85, "75A")
    assert (spools["2"]["material"], spools["2"]["diameter_mm"], spools["2"]["shore_hardness"]) == (None, None, None)
    shown = ok(cli, "spool", "show", "1")["spool"]
    assert (shown["material"], shown["diameter_mm"], shown["shore_hardness"]) == ("TPU", 2.85, "75A")
    shown = ok(cli, "spool", "show", "2")["spool"]
    assert (shown["material"], shown["diameter_mm"], shown["shore_hardness"]) == (None, None, None)

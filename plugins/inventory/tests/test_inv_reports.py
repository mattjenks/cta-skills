import csv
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


def _count(table):
    return _query(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def ok(cli, *argv):
    code, out, err = cli(*argv)
    assert code == 0, err
    return out


def _filament(cli, name="Basic Jade", net="1000"):
    return ok(cli, "product", "add", "--kind", "filament", "--name", name, "--material", "PLA",
              "--unit", "g", "--net-weight-g", net, "--slug", name.lower().replace(" ", "-"))


def _spool(cli, label="1", product="Basic Jade"):
    return ok(cli, "spool", "add", "--label", label, "--product", product)


def _job(cli, label="j1", finished="2026-11-05T12:00:00"):
    return ok(cli, "job", "add", "--label", label, "--finished-at", finished)


def _usage(cli, job, spool, grams):
    return ok(cli, "usage", "add", "--job", job, "--spool", spool, "--grams", grams)


# ------------------------------------------------------------------ views and reports

def test_remaining_after_weighing(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "1000", "--at", "2026-11-01T10:00:00")
    _job(cli)
    _usage(cli, "j1", "1", "120")
    out = ok(cli, "report", "spool", "1")
    assert out["spool"]["remaining_g"] == 880
    assert out["spool"]["as_of"] == "2026-11-01T10:00:00"
    assert out["spool"]["method"] == "scale"


def test_backdated_usage_ignored(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "700", "--at", "2026-11-10T09:00:00")
    _job(cli, "old", "2026-11-05T12:00:00")
    _job(cli, "sameday", "2026-11-10")  # a date alone sorts before any time that day
    _usage(cli, "old", "1", "200")
    _usage(cli, "sameday", "1", "50")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 700
    _job(cli, "new", "2026-11-11T08:00:00")
    _usage(cli, "new", "1", "30")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 670


def test_undated_job_usage_lowers_remaining(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "1000", "--at", "2026-11-01T10:00:00")
    ok(cli, "job", "add", "--label", "undated")  # no --started-at, no --finished-at
    _usage(cli, "undated", "1", "100")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 900
    ok(cli, "job", "add", "--label", "undated2", "--status", "printing")
    _usage(cli, "undated2", "1", "50")
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 850
    jobs = {r["label"]: r for r in _query("SELECT label, started_at, finished_at FROM print_job")}
    assert jobs["undated"]["finished_at"] and jobs["undated"]["started_at"] is None
    assert jobs["undated2"]["started_at"] and jobs["undated2"]["finished_at"] is None


def test_latest_weighing_wins_by_time_then_id(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "900", "--at", "2026-11-03T10:00:00")
    ok(cli, "spool", "weigh", "1", "800", "--at", "2026-11-02T10:00:00")  # entered later, measured earlier
    assert ok(cli, "report", "spool", "1")["spool"]["remaining_g"] == 900


def test_remaining_nominal_without_weighing(cli):
    _filament(cli)
    _spool(cli)
    _job(cli)
    _usage(cli, "j1", "1", "100")
    spool = ok(cli, "report", "spool", "1")["spool"]
    assert spool["remaining_g"] == 900
    assert spool["method"] == "nominal"
    assert spool["as_of"] is None
    assert spool["cents_per_kg"] is None  # no order line


def test_job_cost(cli):
    _filament(cli)
    ok(cli, "order", "add", "--label", "P")
    ok(cli, "order", "line", "P", "--product", "Basic Jade", "--list", "$15.29", "--spool-labels", "1")
    _job(cli)
    _usage(cli, "j1", "1", "264.6")
    assert ok(cli, "report", "spool", "1")["spool"]["cents_per_kg"] == 1529
    jobs = ok(cli, "report", "job-cost", "j1")["jobs"]
    assert jobs == [{"job_id": jobs[0]["job_id"], "label": "j1", "filament_cents": 405,
                              "unpriced_g": 0}]
    assert [j["label"] for j in ok(cli, "report", "job-cost")["jobs"]] == ["j1"]
    code, _, err = cli("report", "job-cost", "nope")
    assert code == 2 and "nope" in err["error"]


def test_low_report_threshold(cli):
    _filament(cli)
    for label, grams in (("1", "100"), ("2", "200")):
        _spool(cli, label)
        ok(cli, "spool", "weigh", label, grams, "--at", "2026-11-01T10:00:00")
    _spool(cli, "3")
    ok(cli, "spool", "weigh", "3", "10", "--at", "2026-11-01T10:00:00")
    ok(cli, "spool", "status", "3", "used_up")
    assert [s["label"] for s in ok(cli, "report", "low")["low"]] == ["1"]
    wider = ok(cli, "report", "low", "--below-g", "250")
    assert [s["label"] for s in wider["low"]] == ["1", "2"]
    assert wider["below_g"] == 250


def test_onhand_report(cli):
    ok(cli, "product", "add", "--kind", "consumable", "--name", "Glue", "--unit", "each")
    ok(cli, "stock", "receive", "Glue", "5", "--at", "2026-11-01T10:00:00")
    ok(cli, "stock", "count", "Glue", "4", "--at", "2026-11-02T10:00:00")
    ok(cli, "stock", "use", "Glue", "1", "--at", "2026-11-03T10:00:00")
    ok(cli, "stock", "receive", "Glue", "2", "--at", "2026-11-01T11:00:00")  # before the count
    rows = ok(cli, "report", "onhand")["onhand"]
    assert [(r["name"], r["qty"]) for r in rows] == [("Glue", 3)]


# ------------------------------------------------------------------ query

def test_query_selects(cli):
    _filament(cli)
    _spool(cli)
    out = ok(cli, "query", "SELECT label FROM spool;")
    assert out["columns"] == ["label"] and out["rows"] == [["1"]]
    out = ok(cli, "query", "  with x as (select 2 as n) select n from x")
    assert out["rows"] == [[2]]


@pytest.mark.parametrize("sql", [
    "DELETE FROM spool",
    "UPDATE spool SET label='x'",
    "ATTACH 'x' AS y",
    "PRAGMA journal_mode=DELETE",
    "SELECT 1; DELETE FROM spool",
    "WITH x AS (SELECT 1) DELETE FROM spool",
])
def test_query_refuses_writes(cli, sql):
    _filament(cli)
    _spool(cli)
    before = _count("spool")
    code, out, err = cli("query", sql)
    assert code == 2 and "error" in err
    assert _count("spool") == before == 1
    assert _query("SELECT label FROM spool")[0]["label"] == "1"
    assert _query("PRAGMA journal_mode")[0]["journal_mode"] == "wal"


# ------------------------------------------------------------------ import

def _write_json(tmp_path, data, name="in.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


def _small_import():
    return {
        "orgs": [{"name": "Acme"}],
        "products": [{"name": "Basic Jade", "kind": "filament", "unit": "g", "manufacturer": "Acme",
                      "filament": {"material": "PLA", "net_weight_g": 1000, "slug": "basic-jade"}}],
        "spools": [{"label": "1", "product": "Basic Jade"}, {"label": "2", "product": "Basic Jade"},
                   {"label": "3", "product": "Basic Jade"}],
    }


def test_import_all_sections(cli, tmp_path):
    uid = "a" * 32
    data = {
        "orgs": [{"name": "Acme", "kind": "both", "uid": uid}],
        "products": [{"name": "Basic Jade", "kind": "filament", "unit": "g", "manufacturer": "Acme",
                      "filament": {"material": "PLA", "net_weight_g": 1000, "slug": "basic-jade"}},
                     {"name": "Glue", "kind": "consumable"}],
        "orders": [{"label": "P", "vendor": "org:Acme", "list_total": 1529,
                    "lines": [{"product": "Basic Jade", "qty": 1, "list_unit": 1529}]}],
        "spools": [{"label": "1", "product": "Basic Jade", "order_line": "P:1"}],
        "weighings": [{"spool": "1", "at": "2026-11-01T10:00:00", "remaining_g": 1000}],
        "printers": [{"label": "P2S", "model": "Bambu Lab P2S", "nozzle_mm": 0.4}],
        "jobs": [{"label": "j1", "printer": "P2S", "finished_at": "2026-11-05T12:00:00"}],
        "usage": [{"job": "j1", "spool": "1", "grams": 264.6}],
        "stock_moves": [{"product": "Glue", "at": "2026-11-01T10:00:00", "qty": 3, "reason": "received"}],
        "maintenance": [{"printer": "P2S", "at": "2026-11-02T10:00:00", "kind": "clean", "job": "j1"}],
        "links": [{"from": "spool:1", "to": "job:j1", "kind": "used_in"}],
    }
    out = ok(cli, "import", _write_json(tmp_path, data))
    assert out["imported"]["spools"] == 1 and out["imported"]["links"] == 1
    assert _query("SELECT uid FROM org")[0]["uid"] == uid
    assert _query("SELECT source FROM spool")[0]["source"] == "import"
    assert _query("SELECT order_line_id FROM spool")[0]["order_line_id"] is not None
    assert ok(cli, "report", "job-cost", "j1")["jobs"][0]["filament_cents"] == 405
    assert _count("link") == 1
    assert _query("SELECT count(*) AS n FROM record")[0]["n"] == 14  # 13 rows and the import_run


def test_import_all_or_nothing(cli, tmp_path):
    data = _small_import()
    data["spools"][2]["status"] = "bogus"
    code, _, err = cli("import", _write_json(tmp_path, data))
    assert code == 2
    assert "spools[2]" in err["error"] and "'3'" in err["error"]
    for table in ("org", "product", "filament", "spool", "record", "change_log"):
        assert _count(table) == 0, table


def test_import_twice_exits_2(cli, tmp_path):
    path = _write_json(tmp_path, _small_import())
    ok(cli, "import", path)
    before = (_count("spool"), _count("record"), _count("change_log"))
    code, _, err = cli("import", path)
    assert code == 2 and "already imported" in err["error"]
    assert (_count("spool"), _count("record"), _count("change_log")) == before


def test_import_unknown_field_exits_2(cli, tmp_path):
    data = _small_import()
    data["orgs"][0]["bogus"] = 1
    code, _, err = cli("import", _write_json(tmp_path, data))
    assert code == 2 and "bogus" in err["error"]
    assert _count("org") == 0
    code, _, err = cli("import", _write_json(tmp_path, {"widgets": []}, "b.json"))
    assert code == 2 and "widgets" in err["error"]
    code, _, err = cli("import", tmp_path / "missing.json")
    assert code == 2


def test_import_refuses_non_column_and_bad_types(cli, tmp_path):
    for bad in ({"name": "A", "id": 5}, {"name": "A", "created_at": "x"}, {"name": 5}):
        code, _, err = cli("import", _write_json(tmp_path, {"orgs": [bad]}))
        assert code == 2, bad
    assert _count("org") == 0


# ------------------------------------------------------------------ export

def _export_files(folder):
    return sorted(p.name for p in folder.iterdir())


def test_export_writes_every_table(cli, tmp_path):
    ok(cli, "import", _write_json(tmp_path, _small_import()))
    out_dir = tmp_path / "out"
    out = ok(cli, "export", "--csv", out_dir)
    names = {r["name"] for r in _query(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")}
    assert {n + ".csv" for n in names} == set(_export_files(out_dir))
    assert {"spool", "record", "change_log", "v_spool_remaining", "v_stock_on_hand"} <= names
    assert out["exported"]["spool"] == 3
    with open(out_dir / "spool.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["label"] for r in rows] == ["1", "2", "3"]


def test_export_refuses_existing_file(cli, tmp_path):
    out_dir = tmp_path / "out"
    ok(cli, "export", "--csv", out_dir)
    before = (out_dir / "ams_unit.csv").stat().st_mtime_ns
    code, _, err = cli("export", "--csv", out_dir)
    assert code == 2 and "ams_unit.csv" in err["error"]
    assert (out_dir / "ams_unit.csv").stat().st_mtime_ns == before


def test_export_refuses_symlink(cli, tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    target = tmp_path / "elsewhere.txt"
    (out_dir / "spool.csv").symlink_to(target)
    code, _, err = cli("export", "--csv", out_dir)
    assert code == 2
    assert not target.exists()
    assert _export_files(out_dir) == ["spool.csv"]  # nothing half-written


def test_export_neutralizes_formulas(cli, tmp_path):
    for name in ("=1+1", "+x", "-x", "@x", "plain"):
        ok(cli, "org", "add", f"--name={name}")
    out_dir = tmp_path / "out"
    ok(cli, "export", "--csv", out_dir)
    with open(out_dir / "org.csv", newline="") as fh:
        names = [r["name"] for r in csv.DictReader(fh)]
    assert names == ["'=1+1", "'+x", "'-x", "'@x", "plain"]


# ------------------------------------------------------------------ times are ISO 8601

def test_weigh_bad_at_exits_2_and_stores_nothing(cli):
    _filament(cli)
    _spool(cli)
    for bad in ("yesterday", "2026-13-40", "11/29/2026", ""):
        code, _, err = cli("spool", "weigh", "1", "500", "--at", bad)
        assert code == 2, bad
        assert "error" in err
    assert _count("weighing") == 0


def test_space_separated_time_is_stored_with_t(cli):
    _filament(cli)
    _spool(cli)
    ok(cli, "spool", "weigh", "1", "500", "--at", "2026-11-29 14:00")
    ok(cli, "spool", "weigh", "1", "490", "--at", "2026-11-30")  # a date alone stays a date
    assert [r["at"] for r in _query("SELECT at FROM weighing ORDER BY id")] == ["2026-11-29T14:00:00", "2026-11-30"]
    ok(cli, "job", "add", "--label", "j", "--started-at", "2026-11-29 15:30:10")
    assert _query("SELECT started_at FROM print_job")[0]["started_at"] == "2026-11-29T15:30:10"


@pytest.mark.parametrize("argv", [
    ("stock", "receive", "Glue", "1", "--at", "soon"),
    ("job", "add", "--label", "j", "--finished-at", "later"),
    ("job", "add", "--label", "j", "--started-at", "2026-99-01"),
    ("order", "add", "--label", "P", "--ordered-on", "last week"),
    ("order", "add", "--label", "P", "--received-on", "x"),
    ("order", "add", "--label", "P", "--return-by", "x"),
    ("spool", "add", "--label", "9", "--received-on", "x"),
    ("maintenance", "add", "--printer", "P2S", "--kind", "clean", "--at", "noon"),
])
def test_bad_time_inputs_exit_2(cli, argv):
    ok(cli, "product", "add", "--kind", "consumable", "--name", "Glue", "--unit", "each")
    ok(cli, "printer", "add", "--label", "P2S", "--model", "X", "--nozzle-mm", "0.4")
    code, _, err = cli(*argv)
    assert code == 2, err
    for table in ("stock_move", "print_job", "purchase_order", "spool", "maintenance"):
        assert _count(table) == 0, table


def test_job_update_and_edit_check_times(cli):
    _filament(cli)
    ok(cli, "job", "add", "--label", "j", "--finished-at", "2026-11-05")
    assert cli("job", "update", "j", "--finished-at", "nope")[0] == 2
    assert cli("edit", "job:j", "--set", "finished_at=nope")[0] == 2
    ok(cli, "edit", "job:j", "--set", "finished_at=2026-11-06 08:00")
    assert _query("SELECT finished_at FROM print_job")[0]["finished_at"] == "2026-11-06T08:00:00"


def test_import_bad_date_exits_2(cli, tmp_path):
    data = {"products": [{"name": "Basic Jade", "kind": "filament", "unit": "g",
                          "filament": {"material": "PLA", "net_weight_g": 1000, "slug": "basic-jade"}}],
            "spools": [{"label": "1", "product": "Basic Jade"}],
            "weighings": [{"spool": "1", "at": "yesterday", "remaining_g": 1000}]}
    code, _, err = cli("import", _write_json(tmp_path, data))
    assert code == 2 and "weighings[0]" in err["error"]
    for table in ("product", "spool", "weighing", "record"):
        assert _count(table) == 0, table
    data["weighings"][0]["at"] = "2026-11-01 10:00"
    ok(cli, "import", _write_json(tmp_path, data))
    assert _query("SELECT at FROM weighing")[0]["at"] == "2026-11-01T10:00:00"

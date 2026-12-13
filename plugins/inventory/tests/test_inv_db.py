import re
import sqlite3
import uuid
from pathlib import Path

import pytest

import inv_db

TABLES = ["org", "product", "filament", "spool", "weighing", "stock_move", "purchase_order",
          "order_line", "printer", "ams_unit", "print_job", "usage", "maintenance", "change_log",
          "record", "link", "tag_link"]


def _tables(conn):
    return [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]


def test_every_table_exists():
    conn = inv_db.connect()
    assert set(TABLES) <= set(_tables(conn))


def test_every_table_has_uid():
    conn = inv_db.connect()
    for table in _tables(conn):
        cols = [r["name"] for r in conn.execute("SELECT * FROM pragma_table_info(?)", (table,))]
        if table in ("record", "link", "change_log"):
            assert "uid" not in cols or table == "record", table
            continue
        assert "uid" in cols, table
        fks = [(r["from"], r["table"], r["to"]) for r in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,))]
        assert ("uid", "record", "uid") in fks, table
        for col in ("id", "created_at", "updated_at", "notes"):
            assert col in cols, (table, col)


def _register(conn, table="org"):
    uid = uuid.uuid4().hex
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
    return uid


def test_link_rejects_self_and_unknown_uid():
    conn = inv_db.connect()
    a, b = _register(conn), _register(conn)
    conn.execute("INSERT INTO link(from_uid, to_uid, kind) VALUES (?, ?, 'see_also')", (a, b))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO link(from_uid, to_uid, kind) VALUES (?, ?, 'see_also')", (a, b))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO link(from_uid, to_uid, kind) VALUES (?, ?, 'see_also')", (a, a))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO link(from_uid, to_uid, kind) VALUES (?, ?, 'see_also')",
                     (a, uuid.uuid4().hex))


def test_link_cascades_on_record_delete():
    conn = inv_db.connect()
    a, b = _register(conn), _register(conn)
    conn.execute("INSERT INTO link(from_uid, to_uid, kind) VALUES (?, ?, 'see_also')", (a, b))
    conn.execute("DELETE FROM record WHERE uid=?", (a,))
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 0


def test_connect_creates_db_at_inventory_dir(tmp_path):
    conn = inv_db.connect()
    path = tmp_path / "inventory" / "inventory.db"
    assert path.is_file()
    assert inv_db.db_path() == path
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    assert (tmp_path / "inventory").stat().st_mode & 0o777 == 0o700


def test_inv_dir_from_config(tmp_path, monkeypatch):
    monkeypatch.delenv("CTA_INVENTORY_DIR")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    cfg = tmp_path / "config.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    default = home / ".local/share/cta/inventory"
    assert inv_db.inventory_dir() == default
    cfg.write_text('[inventory]\ndir = "~/x"\n')
    assert inv_db.inventory_dir() == home / "x"
    cfg.write_text('[inventory]\ndir = "rel/x"\n')
    assert inv_db.inventory_dir() == default
    cfg.write_text('[inventory]\ndir = "/data/../x"\n')
    assert inv_db.inventory_dir() == default
    cfg.write_text('[inventory]\ndir = "/data/inv"\n')
    assert inv_db.inventory_dir() == Path("/data/inv")


def test_env_overrides_config(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[inventory]\ndir = "/data/inv"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert inv_db.inventory_dir() == tmp_path / "inventory"


def test_pragmas():
    conn = inv_db.connect()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert conn.row_factory is sqlite3.Row


def test_migrate_is_idempotent():
    conn = inv_db.connect()
    assert inv_db.migrate(conn) == 8
    assert inv_db.migrate(conn) == 8
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    assert inv_db.connect().execute("PRAGMA user_version").fetchone()[0] == 8


def test_readonly_refuses_write():
    inv_db.connect().close()
    ro = inv_db.connect(readonly=True)
    assert ro.execute("PRAGMA query_only").fetchone()[0] == 1
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO record(uid, table_name) VALUES ('x', 'org')")


def test_readonly_never_migrates(tmp_path):
    path = tmp_path / "bare.db"
    sqlite3.connect(path).close()
    ro = inv_db.connect(path, readonly=True)
    assert ro.execute("PRAGMA user_version").fetchone()[0] == 0
    assert _tables(ro) == []


def test_readonly_path_with_query_chars(tmp_path):
    odd = tmp_path / "a?b#c"
    path = odd / "inventory.db"
    inv_db.connect(path).close()
    ro = inv_db.connect(path, readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO record(uid, table_name) VALUES ('x', 'org')")


def test_no_secret_columns():
    conn = inv_db.connect()
    bad = re.compile(r"access|password|token|secret|serial|ip_?addr|card", re.I)
    for table in _tables(conn):
        for r in conn.execute("SELECT * FROM pragma_table_info(?)", (table,)):
            assert not bad.search(r["name"]), (table, r["name"])


def test_enum_check():
    conn = inv_db.connect()
    uid = _register(conn, "spool")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO spool(uid, label, status) VALUES (?, '1', 'lent')", (uid,))
    conn.execute("INSERT INTO spool(uid, label, status) VALUES (?, '1', 'on_hand')", (uid,))


def test_unique_labels():
    conn = inv_db.connect()
    inserts = {
        "spool": "INSERT INTO spool(uid, label) VALUES (?, 'x')",
        "purchase_order": "INSERT INTO purchase_order(uid, label) VALUES (?, 'x')",
        "print_job": "INSERT INTO print_job(uid, label) VALUES (?, 'x')",
        "printer": "INSERT INTO printer(uid, label) VALUES (?, 'x')",
        "org": "INSERT INTO org(uid, name) VALUES (?, 'x')",
    }
    for table, sql in inserts.items():
        a, b = _register(conn, table), _register(conn, table)
        conn.execute(sql, (a,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, (b,))


def test_inv_error_types():
    assert issubclass(inv_db.InvError, Exception)
    assert issubclass(inv_db.InvDbError, Exception)
    assert not issubclass(inv_db.InvError, inv_db.InvDbError)


# ------------------------------------------------------------------ migration 008


def _v7_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for version, script in inv_db._migration_files():
        if version <= 7:
            conn.executescript(script.read_text())
    conn.execute("PRAGMA user_version = 7")
    return conn


def test_migration_008_turns_before_into_day(tmp_path):
    conn = _v7_db(tmp_path / "old.db")
    rows = []
    for label, precision in (("a", "before"), ("b", "day"), ("c", "exact")):
        uid = uuid.uuid4().hex
        conn.execute("INSERT INTO record(uid, table_name) VALUES (?, 'print_job')", (uid,))
        rows.append(conn.execute(
            "INSERT INTO print_job(uid, label, finished_at, date_precision) VALUES (?, ?, '2026-11-24', ?)",
            (uid, label, precision)).lastrowid)
    def rec(table):
        uid = uuid.uuid4().hex
        conn.execute("INSERT INTO record(uid, table_name) VALUES (?, ?)", (uid, table))
        return uid
    prod = conn.execute("INSERT INTO product(uid, kind, name, unit) VALUES (?, 'filament', 'P', 'g')",
                        (rec("product"),)).lastrowid
    fil = conn.execute("INSERT INTO filament(uid, product_id, material, net_weight_g) VALUES (?, ?, 'PLA', 1000)",
                       (rec("filament"), prod)).lastrowid
    use = conn.execute("INSERT INTO usage(uid, job_id, filament_id, grams) VALUES (?, ?, ?, 12)",
                       (rec("usage"), rows[0], fil)).lastrowid
    conn.commit()
    columns = [tuple(r)[1:] for r in conn.execute("PRAGMA table_info(print_job)")]
    assert inv_db.migrate(conn) == 8
    assert [tuple(r)[1:] for r in conn.execute("PRAGMA table_info(print_job)")] == columns
    unique = {r["name"] for r in conn.execute("PRAGMA index_list(print_job)") if r["unique"]}
    assert len(unique) == 2
    assert conn.execute("SELECT j.label FROM usage u JOIN print_job j ON j.id = u.job_id WHERE u.id = ?",
                        (use,)).fetchone()["label"] == "a"
    got = {r["label"]: (r["id"], r["finished_at"], r["date_precision"])
           for r in conn.execute("SELECT id, label, finished_at, date_precision FROM print_job")}
    assert got == {"a": (rows[0], "2026-11-24", "day"), "b": (rows[1], "2026-11-24", "day"),
                   "c": (rows[2], "2026-11-24", "exact")}
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT label FROM v_job_cost ORDER BY label").fetchall()[0]["label"] == "a"
    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    assert views == {"v_spool_remaining", "v_filament_on_hand", "v_filament_cost", "v_job_cost",
                     "v_stock_on_hand", "v_spool_cost"}
    uid = uuid.uuid4().hex
    conn.execute("INSERT INTO record(uid, table_name) VALUES (?, 'print_job')", (uid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO print_job(uid, label, date_precision) VALUES (?, 'd', 'before')", (uid,))

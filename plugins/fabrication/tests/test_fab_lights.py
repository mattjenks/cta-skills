import json

import fab_db


def test_migration_4_seeds_yizhet():
    conn = fab_db.connect()
    assert fab_db.migrate(conn) == 10
    assert "light_source" in fab_db.TABLES
    rows = conn.execute("SELECT * FROM light_source").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["name"] == "Yizhet LED balloon light FSK-001"
    assert row["diameter_mm"] == 14
    assert row["length_mm"] == 38
    assert row["weight_g"] == 3.6
    assert row["battery"] == "3 x LR41"
    assert json.loads(row["sources_json"]) == {
        k: "listed" for k in ("diameter_mm", "length_mm", "battery", "switch", "weight_g", "hanging_point")}
    assert row["bore_mm"] is None
    assert row["confidence"] == "assumed"


# ------------------------------------------------------------------ light commands
import io
import sys

import fab

SEED = "Yizhet LED balloon light FSK-001"


def run(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, **kw):
    code, out, err = run(capsys, monkeypatch, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def test_light_add_and_show_by_name(capsys, monkeypatch):
    added = ok(capsys, monkeypatch, "light", "add", "--name", "Test light", "--diameter-mm", "10",
               "--measured", "diameter_mm")["light"]
    assert added["diameter_mm"] == 10
    shown = ok(capsys, monkeypatch, "light", "show", "Test light")["light"]
    assert shown["sources"] == {"diameter_mm": "measured"}
    assert json.loads(shown["sources_json"]) == shown["sources"]


def test_add_marks_unmeasured_facts_listed(capsys, monkeypatch):
    light = ok(capsys, monkeypatch, "light", "add", "--name", "Other", "--diameter-mm", "10",
               "--length-mm", "20", "--measured", "length_mm")["light"]
    assert light["sources"] == {"diameter_mm": "listed", "length_mm": "measured"}


def test_update_marks_measured_only_named_fact(capsys, monkeypatch):
    light = ok(capsys, monkeypatch, "light", "update", "1", "--diameter-mm", "14.2",
               "--measured", "diameter_mm")["light"]
    assert light["diameter_mm"] == 14.2
    assert light["sources"]["diameter_mm"] == "measured"
    assert light["sources"]["length_mm"] == "listed"


def test_update_without_measured_marks_listed(capsys, monkeypatch):
    ok(capsys, monkeypatch, "light", "update", "1", "--diameter-mm", "14.2", "--measured", "diameter_mm")
    light = ok(capsys, monkeypatch, "light", "update", "1", "--diameter-mm", "14.5")["light"]
    assert light["sources"]["diameter_mm"] == "listed"


def test_bad_measured_key_exit_2(capsys, monkeypatch):
    code, _, err = run(capsys, monkeypatch, "light", "add", "--name", "X", "--diameter-mm", "10",
                       "--measured", "colour")
    assert code == 2 and "colour" in err
    code, _, _ = run(capsys, monkeypatch, "light", "add", "--name", "Y", "--stdin-json",
                     stdin=json.dumps({"sources_json": '{"diameter_mm":"measured"}'}))
    assert code == 2
    assert fab_db.connect().execute("SELECT COUNT(*) FROM light_source").fetchone()[0] == 1


def test_measured_fact_must_be_given(capsys, monkeypatch):
    ok(capsys, monkeypatch, "light", "add", "--name", "Bare", "--diameter-mm", "10")
    code, _, _ = run(capsys, monkeypatch, "light", "update", "2", "--measured", "length_mm")
    assert code == 2


def test_number_ranges_exit_2(capsys, monkeypatch):
    for opt, bad in (("--diameter-mm", "0"), ("--diameter-mm", "501"), ("--length-mm", "-1"),
                     ("--weight-g", "5001"), ("--weight-g", "abc")):
        code, _, _ = run(capsys, monkeypatch, "light", "add", "--name", "R", opt, bad)
        assert code == 2, (opt, bad)
    code, _, _ = run(capsys, monkeypatch, "light", "update", "1", "--bore-mm", "101")
    assert code == 2


def test_bore_recorded(capsys, monkeypatch):
    light = ok(capsys, monkeypatch, "light", "update", "1", "--bore-mm", "14.3",
               "--bore-job", "coupon-1")["light"]
    assert light["bore_mm"] == 14.3
    assert light["bore_job"] == "coupon-1"


def test_light_undo_and_export(capsys, monkeypatch):
    ok(capsys, monkeypatch, "light", "update", "1", "--diameter-mm", "14.2", "--measured", "diameter_mm")
    ok(capsys, monkeypatch, "undo")
    light = ok(capsys, monkeypatch, "light", "show", "1")["light"]
    assert light["diameter_mm"] == 14
    assert light["sources"]["diameter_mm"] == "listed"
    code, out, _ = run(capsys, monkeypatch, "export", "--table", "light_source")
    assert code == 0 and "FSK-001" in out


def test_duplicate_name_exit_1(capsys, monkeypatch):
    code, _, _ = run(capsys, monkeypatch, "light", "add", "--name", SEED)
    assert code == 1
    assert fab_db.connect().execute("SELECT COUNT(*) FROM light_source").fetchone()[0] == 1


def test_light_list(capsys, monkeypatch):
    ok(capsys, monkeypatch, "light", "add", "--name", "Second", "--weight-g", "5")
    lights = ok(capsys, monkeypatch, "light", "list")["lights"]
    assert [l["name"] for l in lights] == [SEED, "Second"]
    assert all("sources" in l for l in lights)

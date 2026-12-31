"""`sell show | set | list`: whether a design may be sold, as the owner answered it."""

import io
import json
import sqlite3
import sys
from datetime import date

import pytest

import fab
import fab_db
import fab_sell

DID = "2026-12-01-dragon-lamp"
OTHER = "2026-12-02-desk-tray"
THIRD = "2026-12-03-wall-hook"


def run(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = run(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 0, err
    return json.loads(out)


def refused(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = run(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 2 and out == "", (out, err)
    return json.loads(err)["error"]


def add_design(capsys, monkeypatch, design_id=DID, title="Dragon lamp"):
    ok(capsys, monkeypatch, "design", "add", "--id", design_id, "--title", title, "--kind", "toy")


def sell(capsys, monkeypatch, answer, design_id=DID, note=None):
    argv = ["sell", "set", "--design", design_id, "--answer", answer]
    if note is not None:
        argv.append("--stdin-json")
    return ok(capsys, monkeypatch, *argv, stdin=None if note is None else {"note": note})


def shown(capsys, monkeypatch, design_id=DID):
    return ok(capsys, monkeypatch, "sell", "show", "--design", design_id)


def row(design_id=DID):
    conn = fab_db.connect()
    try:
        return dict(conn.execute("SELECT * FROM design WHERE design_id=?", (design_id,)).fetchone())
    finally:
        conn.close()


def execute(sql, params=()):
    conn = fab_db.connect()
    try:
        with conn:
            conn.execute(sql, params)
    finally:
        conn.close()


@pytest.fixture
def design(capsys, monkeypatch):
    add_design(capsys, monkeypatch)
    ok(capsys, monkeypatch, "design", "update", DID, "--license", "CC-BY",
       "--source-url", "https://example.com/m/1")


def test_existing_designs_start_not_checked(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    for version, mig in fab_db._migration_files():
        if version <= 11:
            conn.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("INSERT INTO design (design_id, title, kind) VALUES (?, 'Dragon lamp', 'toy')", (DID,))
    conn.commit()
    conn.close()
    new = fab_db.connect(path)
    assert new.execute("PRAGMA user_version").fetchone()[0] == 12
    found = new.execute("SELECT sell_answer, sell_checked_on, sell_note, sell_basis FROM design").fetchone()
    assert tuple(found) == ("not_checked", None, None, None)


def test_database_refuses_an_unknown_answer(design):
    with pytest.raises(sqlite3.IntegrityError):
        execute("UPDATE design SET sell_answer='maybe' WHERE design_id=?", (DID,))


def test_set_saves_answer_date_note_and_basis(design, capsys, monkeypatch):
    ok(capsys, monkeypatch, "design", "link", "add", DID, "--url", "https://example.com/m/2",
       "--label", "Base")
    out = sell(capsys, monkeypatch, "yes", note="bought the license")
    assert out == {
        "design_id": DID, "title": "Dragon lamp", "answer": "yes",
        "checked_on": date.today().isoformat(), "note": "bought the license", "recheck": False,
        "changed": [], "license": "CC-BY", "source_url": "https://example.com/m/1",
        "links": [{"url": "https://example.com/m/2", "label": "Base", "role": "part"}]}
    assert shown(capsys, monkeypatch) == out
    assert json.loads(row()["sell_basis"]) == {
        "license": "CC-BY", "source_url": "https://example.com/m/1",
        "links": [["part", "https://example.com/m/2"]]}


def test_set_replaces_the_whole_answer(design, capsys, monkeypatch):
    sell(capsys, monkeypatch, "yes", note="bought the license")
    out = sell(capsys, monkeypatch, "no")
    assert (out["answer"], out["note"]) == ("no", None)


def test_not_checked_clears_the_rest(design, capsys, monkeypatch):
    sell(capsys, monkeypatch, "yes", note="bought the license")
    assert "note" in refused(capsys, monkeypatch, "sell", "set", "--design", DID, "--answer",
                             "not_checked", "--stdin-json", stdin={"note": "why"})
    assert row()["sell_answer"] == "yes"
    sell(capsys, monkeypatch, "not_checked")
    found = row()
    assert found["sell_answer"] == "not_checked"
    assert (found["sell_checked_on"], found["sell_note"], found["sell_basis"]) == (None, None, None)


@pytest.mark.parametrize("argv, expected", [
    (("design", "update", DID, "--license", "CC-BY-NC"), ["license"]),
    (("design", "update", DID, "--source-url", "https://example.com/m/9"), ["source"]),
    (("design", "link", "add", DID, "--url", "https://example.com/m/2"), ["links"]),
    (("design", "link", "add", DID, "--url", "https://example.com/m/2", "--role", "reference"), []),
])
def test_changed_names_what_differs(design, capsys, monkeypatch, argv, expected):
    sell(capsys, monkeypatch, "yes")
    ok(capsys, monkeypatch, *argv)
    out = shown(capsys, monkeypatch)
    assert (out["changed"], out["recheck"], out["answer"]) == (expected, bool(expected), "yes")


def test_changing_the_license_back_ends_recheck(design, capsys, monkeypatch):
    sell(capsys, monkeypatch, "yes")
    ok(capsys, monkeypatch, "design", "update", DID, "--license", "CC-BY-NC")
    assert shown(capsys, monkeypatch)["recheck"] is True
    ok(capsys, monkeypatch, "design", "update", DID, "--license", "CC-BY")
    assert shown(capsys, monkeypatch)["recheck"] is False


def test_not_checked_never_needs_recheck(design, capsys, monkeypatch):
    ok(capsys, monkeypatch, "design", "update", DID, "--license", "CC-BY-NC")
    out = shown(capsys, monkeypatch)
    assert (out["answer"], out["recheck"], out["changed"]) == ("not_checked", False, [])


@pytest.mark.parametrize("basis", [None, "not json", "[]", "{}"])
def test_unreadable_basis_needs_recheck(design, capsys, monkeypatch, basis):
    sell(capsys, monkeypatch, "yes")
    execute("UPDATE design SET sell_basis=? WHERE design_id=?", (basis, DID))
    out = shown(capsys, monkeypatch)
    assert (out["changed"], out["recheck"]) == (["license", "source", "links"], True)


@pytest.mark.parametrize("key", ["sell_answer", "sell_checked_on", "sell_note", "sell_basis"])
def test_design_add_and_update_refuse_sell_fields(design, capsys, monkeypatch, key):
    before = row()
    assert key in refused(capsys, monkeypatch, "design", "update", DID, "--stdin-json",
                          stdin={key: "yes"})
    assert key in refused(capsys, monkeypatch, "design", "add", "--id", OTHER, "--title", "Tray",
                          "--kind", "toy", "--stdin-json", stdin={key: "yes"})
    assert row() == before


@pytest.mark.parametrize("note", ["x" * 501, "bell\x07", 5])
def test_note_is_checked(design, capsys, monkeypatch, note):
    assert "note" in refused(capsys, monkeypatch, "sell", "set", "--design", DID, "--answer", "yes",
                             "--stdin-json", stdin={"note": note})
    assert row()["sell_answer"] == "not_checked"


def test_answer_is_checked(design, capsys, monkeypatch):
    for argv in (("sell", "set", "--design", DID, "--answer", "maybe"),
                 ("sell", "list", "--answer", "maybe")):
        assert "answer" in refused(capsys, monkeypatch, *argv)
    for argv in (("sell", "set", "--design", OTHER, "--answer", "yes"),
                 ("sell", "show", "--design", OTHER)):
        assert "no design" in refused(capsys, monkeypatch, *argv)
    assert row()["sell_answer"] == "not_checked"


def test_list_puts_recheck_first(capsys, monkeypatch):
    for design_id in (DID, OTHER, THIRD):
        add_design(capsys, monkeypatch, design_id)
    sell(capsys, monkeypatch, "yes", THIRD)
    ok(capsys, monkeypatch, "design", "update", THIRD, "--license", "CC-BY-NC")
    counts = {"yes": 1, "no": 0, "needs_license": 0, "not_checked": 2}
    out = ok(capsys, monkeypatch, "sell", "list")
    assert (out["total"], out["counts"]) == (3, counts)
    assert [d["design_id"] for d in out["designs"]] == [THIRD, DID, OTHER]
    assert out["designs"][0] == {
        "design_id": THIRD, "title": "Dragon lamp", "status": row(THIRD)["status"], "answer": "yes",
        "checked_on": date.today().isoformat(), "recheck": True}
    for argv, ids in ((("--answer", "not_checked"), [DID, OTHER]), (("--recheck",), [THIRD])):
        out = ok(capsys, monkeypatch, "sell", "list", *argv)
        assert (out["total"], out["counts"]) == (len(ids), counts)
        assert [d["design_id"] for d in out["designs"]] == ids


def test_undo_restores_the_earlier_answer(design, capsys, monkeypatch):
    first = sell(capsys, monkeypatch, "yes", note="first")
    sell(capsys, monkeypatch, "no", note="second")
    ok(capsys, monkeypatch, "undo")
    assert shown(capsys, monkeypatch) == first


def test_basis_trims_and_sorts_the_source_links(design):
    execute("UPDATE design SET license='  CC-BY  ', source_url='   ' WHERE design_id=?", (DID,))
    for role, url in (("remix_of", "https://example.com/m/4"), ("part", "https://example.com/m/3"),
                      ("original", "https://example.com/m/2"), ("reference", "https://example.com/m/1")):
        execute("INSERT INTO design_link (design_id, url, role) VALUES (?, ?, ?)", (DID, url, role))
    conn = fab_db.connect()
    try:
        found = fab_sell.basis(conn, dict(conn.execute("SELECT * FROM design").fetchone()))
    finally:
        conn.close()
    assert found == {"license": "CC-BY", "source_url": None, "links": [
        ["original", "https://example.com/m/2"], ["part", "https://example.com/m/3"],
        ["remix_of", "https://example.com/m/4"]]}

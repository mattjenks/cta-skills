"""assembly setup, new, run and find, with a fake CAD interpreter (no build123d needed)."""
import hashlib
import io
import json
import sys
import textwrap
import types
from pathlib import Path

import pytest

import fab
import fab_cad
import fab_db

DID = "2026-12-07-test-hinge"
PARTS = [{"name": "clearance", "unit": "mm", "default": 0.3, "min": 0.1, "max": 1.0, "doc": "gap"},
         {"name": "pin_d", "unit": "mm", "default": 4, "min": 2, "max": 8, "doc": "pin"}]
PREAMBLE = """\
#!{python}
import json, os, sys
payload = json.loads(sys.argv[-1])
out = payload["out"]
with open({log!r}, "a") as fh:
    fh.write(json.dumps(payload) + "\\n")
def emit(result):
    print("FAB_RESULT " + payload["nonce"] + " " + json.dumps({{"op": payload["mode"], **result}}))
PARAMS = {params!r}
def write_part(name="p"):
    for ext in ("step", "stl"):
        with open(os.path.join(out, name + "." + ext), "w") as fh:
            fh.write("x")
    return {{"step": os.path.join(out, name + ".step"), "stl": os.path.join(out, name + ".stl"),
             "bbox": [1.0, 2.0, 3.0], "volume": 6.0}}
"""
GOOD_BODY = """
if payload["mode"] == "contract":
    emit({"ok": True, "kind": "hinge", "params": PARAMS})
else:
    emit({"ok": True, "kind": "hinge", "params": PARAMS, "parts": {"p": write_part()}})
"""
FAIL_BODY = """
if payload["mode"] == "contract":
    emit({"ok": True, "kind": "hinge", "params": PARAMS})
else:
    write_part()
    emit({"ok": False, "reason": "boom"})
"""


@pytest.fixture(autouse=True)
def no_sandbox(monkeypatch):
    monkeypatch.setattr(fab_cad, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(fab_cad, "SANDBOX_EXEC", Path("/nonexistent/sandbox-exec"))


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "calls.log"

    def make(body: str = GOOD_BODY) -> Path:
        script = tmp_path / "fake-python"
        script.write_text(PREAMBLE.format(python=sys.executable, log=str(log), params=PARTS)
                          + textwrap.dedent(body))
        script.chmod(0o755)
        monkeypatch.setenv(fab_cad.ENV_NAME, str(script))
        return log
    return make


def run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv, **kw):
    code, out, err = run(capsys, *argv, **kw)
    assert code == 0, err
    return json.loads(out)


def ws() -> Path:
    return fab_db.workspace().resolve()


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute(statement, params)]
    finally:
        conn.close()


@pytest.fixture
def design(capsys):
    ok(capsys, "design", "add", "--id", DID, "--title", "Test Hinge", "--kind", "toy")


def new(capsys, slug="snap-hinge", kind="hinge", *extra):
    return ok(capsys, "assembly", "new", "--design", DID, "--kind", kind, "--slug", slug, *extra)


def record(slug="snap-hinge", kind="hinge", text="# recorded\n", superseded=False, name="Snap hinge",
           notes=None, sha=None):
    """Insert a recorded assembly the way `assembly record` will, with its folder."""
    folder = ws() / "assemblies" / slug
    folder.mkdir(parents=True)
    (folder / "part.py").write_text(text)
    (folder / "README.md").write_text("recorded readme\n")
    conn = fab_db.connect()
    try:
        with fab_db.write_group(conn):
            aid = fab_db.write(conn, "assembly", "insert", {
                "slug": slug, "kind": kind, "name": name, "notes": notes,
                "path": f"assemblies/{slug}",
                "code_sha256": sha or hashlib.sha256(text.encode()).hexdigest()})
            for p in PARTS:
                fab_db.write(conn, "assembly_param", "insert", {
                    "assembly_id": aid, "name": p["name"], "unit": p["unit"],
                    "default_value": p["default"], "min_value": p["min"], "max_value": p["max"],
                    "doc": p["doc"]})
            if superseded:
                other = fab_db.write(conn, "assembly", "insert", {
                    "slug": slug + "-2", "kind": "other", "name": "n", "path": "x", "code_sha256": "0"})
                fab_db.write(conn, "assembly", "update", {"superseded_by": other}, aid)
        conn.commit()
    finally:
        conn.close()
    return aid


def param_fact(capsys, monkeypatch, name, value, assembly="snap-hinge", extra=()):
    ok(capsys, "fact", "add", "--stdin-json", monkeypatch=monkeypatch,
       stdin={"kind": "parameter", "config_key": name, "value": value, "unit": "mm",
              "conditions": [{"key": "assembly", "value": assembly}, *extra]})


# --- setup --------------------------------------------------------------------------------------

def test_setup_calls_fab_cad(capsys, monkeypatch):
    monkeypatch.setattr(fab_cad, "setup", lambda: {"python": "/x/python", "build123d": "0.14.0"})
    assert ok(capsys, "assembly", "setup") == {"python": "/x/python", "build123d": "0.14.0"}


# --- new ----------------------------------------------------------------------------------------

def test_new_from_template(capsys, design):
    out = new(capsys)
    assert out == {"path": f"cad/{DID}/snap-hinge"}
    folder = ws() / out["path"]
    text = (folder / "part.py").read_text()
    assert 'KIND = "hinge"' in text and "def build(" in text and "PARAMS" in text
    assert (folder / "README.md").is_file()
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0
    assert sql("SELECT COUNT(*) AS n FROM design_assembly")[0]["n"] == 0


def test_new_refuses_existing(capsys, design):
    new(capsys)
    code, _, err = run(capsys, "assembly", "new", "--design", DID, "--kind", "hinge",
                       "--slug", "snap-hinge")
    assert code == 2 and "exists" in err


def test_new_refuses_bad_slug_kind_and_design(capsys, design):
    for args in (("--slug", "Bad Slug", "--kind", "hinge"), ("--slug", "x" * 41, "--kind", "hinge"),
                 ("--slug", "ok", "--kind", "gizmo")):
        code, _, _ = run(capsys, "assembly", "new", "--design", DID, *args)
        assert code == 2
    code, _, _ = run(capsys, "assembly", "new", "--design", "2026-12-07-missing", "--kind", "hinge",
                     "--slug", "ok")
    assert code == 2


def test_design_id_traversal_refused(capsys, design, tmp_path):
    before = sorted(p.name for p in tmp_path.iterdir())
    for cmd in (("new", "--kind", "hinge", "--slug", "a"), ("run", "--slug", "a"),
                ("run", "--path", "cad/x/a")):
        code, _, _ = run(capsys, "assembly", cmd[0], "--design", "../../x", *cmd[1:])
        assert code == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert not (ws() / "cad" / "x").exists() and not (ws().parent / "x").exists()


def test_new_from_recorded_copies_code_and_readme(capsys, design):
    record(text="KIND = 'hinge'\n# mine\n")
    out = new(capsys, "copy-hinge", "hinge", "--from", "snap-hinge")
    folder = ws() / out["path"]
    assert (folder / "part.py").read_text() == "KIND = 'hinge'\n# mine\n"
    assert (folder / "README.md").read_text() == "recorded readme\n"


def test_new_from_unknown_or_escaping_path_refused(capsys, design, tmp_path):
    code, _, err = run(capsys, "assembly", "new", "--design", DID, "--kind", "hinge", "--slug", "a",
                       "--from", "nope")
    assert code == 2
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "part.py").write_text("x")
    record()
    conn = fab_db.connect()
    conn.execute("UPDATE assembly SET path = ?", (str(outside),))
    conn.commit()
    conn.close()
    code, _, _ = run(capsys, "assembly", "new", "--design", DID, "--kind", "hinge", "--slug", "b",
                     "--from", "snap-hinge")
    assert code == 2
    assert not (ws() / "cad" / DID / "b").exists()


# --- run ----------------------------------------------------------------------------------------

def test_run_path_writes_design_assembly(capsys, fake, design):
    log = fake()
    new(capsys)
    out = ok(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert out["values"]["clearance"] == {"value": 0.3, "source": "default",
                                          "note": "default, untested"}
    assert "p" in out["parts"]
    folder = ws() / "cad" / DID / "snap-hinge" / "out-1"
    assert (folder / "p.stl").is_file()
    rows = sql("SELECT * FROM design_assembly")
    assert len(rows) == 1 and rows[0]["assembly_id"] is None and rows[0]["design_id"] == DID
    assert rows[0]["id"] == out["design_assembly"]
    assert json.loads(rows[0]["values_json"])["pin_d"]["source"] == "default"
    sha = hashlib.sha256((ws() / "cad" / DID / "snap-hinge" / "part.py").read_bytes()).hexdigest()
    assert rows[0]["code_sha256"] == sha
    out2 = ok(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert (ws() / "cad" / DID / "snap-hinge" / "out-2").is_dir() and out2["design_assembly"] != out["design_assembly"]
    assert len(log.read_text().splitlines()) == 4  # contract + build, twice


def test_run_path_must_sit_directly_under_design_folder(capsys, fake, design):
    fake()
    new(capsys)
    for bad in (f"cad/{DID}/snap-hinge/out-1", "cad/other/snap-hinge", f"cad/{DID}", "../x",
                f"cad/{DID}/Bad_Slug"):
        (ws() / bad).mkdir(parents=True, exist_ok=True) if not bad.startswith("..") else None
        code, _, _ = run(capsys, "assembly", "run", "--path", bad, "--design", DID)
        assert code == 2, bad
    assert sql("SELECT COUNT(*) AS n FROM design_assembly")[0]["n"] == 0


def test_run_refuses_symlinked_part(capsys, fake, design, tmp_path):
    fake()
    folder = ws() / "cad" / DID / "snap-hinge"
    folder.mkdir(parents=True)
    real = tmp_path / "real.py"
    real.write_text("x")
    (folder / "part.py").symlink_to(real)
    code, _, err = run(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert code == 2 and "symlink" in err


def test_run_slug_uses_fact_then_default(capsys, monkeypatch, fake, design):
    fake()
    record()
    param_fact(capsys, monkeypatch, "clearance", "0.5")
    out = ok(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID)
    assert out["values"]["clearance"]["source"] == "fact"
    assert out["values"]["clearance"]["value"] == 0.5 and "fact" in out["values"]["clearance"]
    assert out["values"]["pin_d"] == {"value": 4, "source": "default", "note": "default, untested"}
    row = sql("SELECT * FROM design_assembly")[0]
    assert row["assembly_id"] is not None
    assert (ws() / "cad" / DID / "snap-hinge" / "out-1").is_dir()


def test_run_set_overrides_fact(capsys, monkeypatch, fake, design):
    log = fake()
    record()
    param_fact(capsys, monkeypatch, "clearance", "0.5")
    out = ok(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID,
             "--set", "clearance=0.7", "--set", "pin_d=5")
    assert out["values"]["clearance"] == {"value": 0.7, "source": "set"}
    assert out["values"]["pin_d"]["source"] == "set"
    build = json.loads(log.read_text().splitlines()[-1])
    assert build["values"] == {"clearance": 0.7, "pin_d": 5.0}


def test_set_out_of_range_refused(capsys, fake, design):
    log = fake()
    record()
    for bad in ("clearance=5", "clearance=0.01", "pin_d=nan", "pin_d=inf", "nope=1"):
        code, _, err = run(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID,
                           "--set", bad)
        assert code == 2, bad
    assert not log.exists()  # the runner never started
    assert sql("SELECT COUNT(*) AS n FROM design_assembly")[0]["n"] == 0


def test_set_not_a_number_refused(capsys, fake, design):
    log = fake()
    record()
    for bad in ("clearance=abc", "clearance", "=1", "clearance="):
        code, _, _ = run(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID,
                         "--set", bad)
        assert code == 2, bad
    assert not log.exists()


def test_run_refuses_changed_code(capsys, fake, design):
    log = fake()
    record(sha="0" * 64)
    code, _, err = run(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID)
    assert code == 2 and "part.py changed since it was recorded" in err
    assert not log.exists()


def test_run_refuses_superseded(capsys, fake, design):
    fake()
    record(superseded=True)
    code, _, err = run(capsys, "assembly", "run", "--slug", "snap-hinge", "--design", DID)
    assert code == 2 and "superseded" in err


def test_run_unknown_slug_refused(capsys, fake, design):
    fake()
    code, _, _ = run(capsys, "assembly", "run", "--slug", "nope", "--design", DID)
    assert code == 2


def test_run_needs_exactly_one_of_slug_or_path(capsys, fake, design):
    fake()
    assert run(capsys, "assembly", "run", "--design", DID)[0] == 2
    assert run(capsys, "assembly", "run", "--design", DID, "--slug", "a", "--path", "b")[0] == 2


def test_run_failure_removes_outputs(capsys, fake, design):
    fake(FAIL_BODY)
    new(capsys)
    code, _, err = run(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert code == 2 and "boom" in err
    assert not (ws() / "cad" / DID / "snap-hinge" / "out-1").exists()
    assert sql("SELECT COUNT(*) AS n FROM design_assembly")[0]["n"] == 0


def test_run_contract_failure_leaves_no_folder(capsys, fake, design):
    fake("emit({'ok': False, 'reason': 'bad contract'})")
    new(capsys)
    code, _, err = run(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert code == 2 and "bad contract" in err
    assert not (ws() / "cad" / DID / "snap-hinge" / "out-1").exists()


def test_run_missing_environment_is_a_db_error(capsys, monkeypatch, design):
    monkeypatch.setenv(fab_cad.ENV_NAME, "/nonexistent/python")
    new(capsys)
    code, _, err = run(capsys, "assembly", "run", "--path", f"cad/{DID}/snap-hinge", "--design", DID)
    assert code == 1 and "assembly setup" in err


# --- find ---------------------------------------------------------------------------------------

def test_find_empty_note(capsys):
    out = ok(capsys, "assembly", "find", "--kind", "hinge")
    assert out["assemblies"] == [] and out["note"] == "no recorded assembly fits"


def test_find_lists_values_and_jobs(capsys, monkeypatch):
    aid = record(notes="prints flat")
    record("other-hinge", "hinge", superseded=True)
    record("a-spring", "spring")
    param_fact(capsys, monkeypatch, "clearance", "0.45")
    conn = fab_db.connect()
    conn.execute("INSERT INTO job_context (id, job_label) VALUES (1, 'a')")
    conn.execute("INSERT INTO job_context (id, job_label) VALUES (2, 'b')")
    conn.execute("INSERT INTO job_assembly (job_context_id, assembly_id, how) VALUES (1, ?, 'stated')", (aid,))
    conn.execute("INSERT INTO job_assembly (job_context_id, assembly_id, how) VALUES (2, ?, 'stated')", (aid,))
    conn.commit()
    conn.close()
    out = ok(capsys, "assembly", "find", "--kind", "hinge")
    assert "note" not in out
    [row] = [r for r in out["assemblies"] if r["slug"] == "snap-hinge"]
    assert [r["slug"] for r in out["assemblies"]] == ["snap-hinge"]
    assert row["name"] == "Snap hinge" and row["notes"] == "prints flat"
    assert row["path"] == "assemblies/snap-hinge" and row["jobs"] == 2
    assert row["values"]["clearance"]["value"] == "0.45"
    assert {p["name"] for p in row["params"]} == {"clearance", "pin_d"}


def test_find_text_filter_escapes_wildcards(capsys):
    record(notes="prints flat")
    record("plain", "hinge", name="Plain")
    assert [r["slug"] for r in ok(capsys, "assembly", "find", "--kind", "hinge",
                                  "--text", "flat")["assemblies"]] == ["snap-hinge"]
    assert ok(capsys, "assembly", "find", "--kind", "hinge", "--text", "%")["assemblies"] == []


def test_find_needs_valid_kind(capsys):
    assert run(capsys, "assembly", "find", "--kind", "gizmo")[0] == 2
    assert run(capsys, "assembly", "find")[0] == 2

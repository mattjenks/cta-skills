"""assembly record and the job links it feeds."""
import json

import pytest

import fab_db
from test_fab_assembly_cli import (DID, GOOD_BODY, design, fake, new, no_sandbox, ok,  # noqa: F401
                                   record as record_row, run, sql, ws)
import test_fab_job_context as jobctx
from test_fab_job_context import env  # noqa: F401

SLUG = "snap-hinge"
JOB = "J1"


def add_job(job=JOB, status="sent", outcome="succeeded", printer="Vulcan", nozzle=0.4,
            materials=("PLA",)):
    conn = fab_db.connect()
    try:
        ctx = conn.execute(
            "INSERT INTO job_context (design_id, job_label, printer, nozzle_mm, status, source, outcome) "
            "VALUES (?,?,?,?,?, 'file', ?)", (DID, job, printer, nozzle, status, outcome)).lastrowid
        for i, m in enumerate(materials, 1):
            conn.execute("INSERT INTO job_material (job_context_id, slot, material, roles, head) "
                         "VALUES (?,?,?,?,?)", (ctx, str(i), m, "model", "1"))
        conn.execute("INSERT INTO job_material (job_context_id, slot, material, roles, head) "
                     "VALUES (?,?,?,?,?)", (ctx, "9", "PVA", "support", "1"))
        conn.commit()
    finally:
        conn.close()
    return ctx


@pytest.fixture
def ran(capsys, design, fake):  # noqa: F811
    fake(GOOD_BODY)
    new(capsys, SLUG)
    out = ok(capsys, "assembly", "run", "--design", DID, "--path", f"cad/{DID}/{SLUG}",
             "--set", "clearance=0.35")
    return out


def rec(capsys, *extra, job=JOB, slug=SLUG, confirmed=True):
    argv = ["assembly", "record", "--design", DID, "--path", f"cad/{DID}/{slug}", "--job", job,
            "--name", "Snap hinge", *extra]
    if confirmed:
        argv.append("--confirmed")
    return run(capsys, *argv)


def test_record_needs_confirmed(capsys, ran):
    add_job()
    code, _, err = rec(capsys, confirmed=False)
    assert code == 2 and "yes is required" in err
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0
    assert not (ws() / "assemblies" / SLUG).exists()


def test_record_needs_sent_successful_job(capsys, ran):
    add_job("OPEN", status="opened")
    add_job("BAD", outcome="failed")
    add_job("NONE", outcome=None)
    for job in ("OPEN", "BAD", "NONE", "MISSING"):
        code, _, _ = rec(capsys, job=job)
        assert code == 2
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0
    assert not (ws() / "assemblies" / SLUG).exists()
    add_job("FIX", outcome="succeeded_with_fixes")
    code, _, err = rec(capsys, job="FIX")
    assert code == 0, err


def test_record_needs_a_run_of_this_path(capsys, design, fake):  # noqa: F811
    fake(GOOD_BODY)
    new(capsys, SLUG)
    add_job()
    code, _, err = rec(capsys)
    assert code == 2 and "assembly run" in err


def test_record_writes_assembly_params_facts_evidence(capsys, monkeypatch, ran):
    ctx = add_job(materials=("PLA", "PETG", "PLA"))
    out = ok(capsys, "assembly", "record", "--design", DID, "--path", f"cad/{DID}/{SLUG}",
             "--job", JOB, "--name", "Snap hinge", "--confirmed")
    assert out["slug"] == SLUG and out["path"] == f"assemblies/{SLUG}"
    folder = ws() / "assemblies" / SLUG
    assert sorted(p.name for p in folder.iterdir()) == ["README.md", "part.py"]
    (asm,) = sql("SELECT * FROM assembly")
    assert (asm["kind"], asm["name"], asm["source_design_id"], asm["path"]) == (
        "hinge", "Snap hinge", DID, f"assemblies/{SLUG}")
    assert asm["code_sha256"] == sql("SELECT code_sha256 FROM design_assembly")[0]["code_sha256"]
    assert [p["name"] for p in sql("SELECT name FROM assembly_param ORDER BY id")] == [
        "clearance", "pin_d"]
    assert sql("SELECT assembly_id FROM design_assembly")[0]["assembly_id"] == asm["id"]
    (link,) = sql("SELECT * FROM job_assembly")
    assert (link["job_context_id"], link["assembly_id"], link["how"]) == (ctx, asm["id"], "detected")
    facts = sql("SELECT * FROM fact WHERE kind='parameter' ORDER BY config_key")
    assert [(f["config_key"], float(f["value"]), f["maturity"], f["origin"]) for f in facts] == [
        ("clearance", 0.35, "observation", "personal_test"),
        ("pin_d", 4.0, "observation", "personal_test")]
    for f in facts:
        conds = sorted((c["key"], c["role"], c["value"]) for c in sql(
            "SELECT key, role, value FROM fact_condition WHERE fact_id=?", (f["id"],)))
        assert conds == [("assembly", None, SLUG), ("material", "model", "PETG"),
                         ("material", "model", "PLA"), ("nozzle_mm", None, "0.4"),
                         ("printer", None, "Vulcan")]
    assert len(sql("SELECT * FROM job_fact WHERE job_context_id=?", (ctx,))) == 2
    ev = sql("SELECT * FROM evidence")
    assert len(ev) == 2
    assert all(e["direction"] == "supports" and e["printer"] == "Vulcan" and "." in e["created_at"]
               for e in ev)
    found = ok(capsys, "recall", "--assembly", SLUG)
    got = json.dumps(found)
    assert "observation" in got and "clearance" in got


def test_record_refuses_existing_slug(capsys, ran):
    add_job()
    assert rec(capsys)[0] == 0
    add_job("J2")
    code, _, err = rec(capsys, job="J2")
    assert code == 2 and "exists" in err
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 1


def test_record_refuses_existing_folder(capsys, ran):
    add_job()
    (ws() / "assemblies" / SLUG).mkdir(parents=True)
    code, _, err = rec(capsys)
    assert code == 2 and "exists" in err
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0


def test_record_refuses_symlinked_readme_and_wrong_folder(capsys, ran, tmp_path):
    add_job()
    readme = ws() / "cad" / DID / SLUG / "README.md"
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    readme.unlink()
    readme.symlink_to(outside)
    code, _, err = rec(capsys)
    assert code == 2 and "symlink" in err
    assert not (ws() / "assemblies" / SLUG).exists()
    code, _, _ = run(capsys, "assembly", "record", "--design", DID, "--path", "assemblies/x",
                     "--job", JOB, "--name", "n", "--confirmed")
    assert code == 2


def test_record_removes_copy_when_contract_fails(capsys, monkeypatch, ran):
    import fab_cad
    add_job()
    monkeypatch.setattr(fab_cad, "run", lambda *a, **k: {"ok": False, "reason": "nope"})
    code, _, err = rec(capsys)
    assert code == 2 and "nope" in err
    assert not (ws() / "assemblies" / SLUG).exists()
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0


def test_record_refuses_changed_part(capsys, ran):
    add_job()
    part = ws() / "cad" / DID / SLUG / "part.py"
    part.write_text(part.read_text() + "\n# edited\n")
    code, _, err = rec(capsys)
    assert code == 2 and "changed" in err
    assert not (ws() / "assemblies" / SLUG).exists()


def test_record_supersedes_from(capsys, ran):
    record_row(slug="old-hinge")
    add_job()
    code, _, err = rec(capsys, "--from", "old-hinge", "--supersedes")
    assert code == 0, err
    old, new_ = sql("SELECT * FROM assembly ORDER BY id")
    assert new_["derived_from"] == old["id"] and old["superseded_by"] == new_["id"]


def test_record_from_without_supersedes_keeps_old(capsys, ran):
    record_row(slug="old-hinge")
    add_job()
    assert rec(capsys, "--from", "old-hinge")[0] == 0
    old, new_ = sql("SELECT * FROM assembly ORDER BY id")
    assert new_["derived_from"] == old["id"] and old["superseded_by"] is None


def test_record_supersedes_needs_from(capsys, ran):
    add_job()
    code, _, err = rec(capsys, "--supersedes")
    assert code == 2 and "--from" in err
    assert sql("SELECT COUNT(*) AS n FROM assembly")[0]["n"] == 0


def test_record_undo_is_one_step(capsys, ran):
    add_job()
    before = {t: sql(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]  # noqa: S608
              for t in ("assembly", "assembly_param", "fact", "fact_condition", "job_fact",
                        "evidence", "job_assembly")}
    assert rec(capsys)[0] == 0
    ok(capsys, "undo")
    after = {t: sql(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]  # noqa: S608
             for t in before}
    assert after == before
    assert sql("SELECT assembly_id FROM design_assembly")[0]["assembly_id"] is None


def test_open_job_links_assemblies(env, capsys, monkeypatch):  # noqa: F811
    conn = fab_db.connect()
    aid = conn.execute("INSERT INTO assembly (slug, kind, name, path, code_sha256) "
                       "VALUES ('snap-hinge','hinge','n','assemblies/snap-hinge','0')").lastrowid
    for assembly_id in (aid, aid, None):
        conn.execute("INSERT INTO design_assembly (design_id, assembly_id, part_path, values_json, "
                     "code_sha256, outputs_json) VALUES (?,?,?,?,?,?)",
                     (jobctx.DID, assembly_id, "p", "{}", "0", "{}"))
    conn.commit()
    conn.close()
    code, out, err = jobctx.open_job(capsys, monkeypatch)
    assert code == 0, err
    (link,) = sql("SELECT * FROM job_assembly")
    assert (link["assembly_id"], link["how"]) == (aid, "detected")
    got = jobctx.ok(capsys, monkeypatch, "job", "context", "--design", jobctx.DID, "--job", "J1")
    assert got["context"]["assemblies"] == ["snap-hinge"]

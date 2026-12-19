"""Open to send (`slice open --job`), the sent-file check and the after-print answers (task 7)."""
import hashlib
import io
import json
import subprocess
import sys

import pytest

import fab
import fab_db
from test_fab_slice_presets import build_3mf, project_settings

DID = "2026-12-17-test-grinch"
OUT = f"print-profiles/{DID}/{DID}_optimized_p2s.3mf"


def cli(capsys, monkeypatch, *argv, stdin=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(
            stdin if isinstance(stdin, str) else json.dumps(stdin)))
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, monkeypatch, *argv, stdin=None):
    code, out, err = cli(capsys, monkeypatch, *argv, stdin=stdin)
    assert code == 0, err
    return json.loads(out)


def sql(statement, params=()):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute(statement, params)]
    finally:
        conn.close()


def sliced_settings(top_z="0.16", **over):
    return project_settings(support_top_z_distance=top_z, nozzle_diameter=["0.4"],
                            filament_settings_id=["Bambu PLA Basic @BBL P2S"],
                            filament_type=["PLA"], **over)


@pytest.fixture
def env(capsys, monkeypatch):
    ws = fab_db.workspace()
    code, _, err = cli(capsys, monkeypatch, "design", "add", "--id", DID, "--title", "Grinch",
                       "--kind", "toy")
    assert code == 0, err
    (ws / "print-profiles" / DID).mkdir(parents=True)
    build_3mf(ws / OUT, settings=sliced_settings())
    fact = ok(capsys, monkeypatch, "fact", "add", "--stdin-json", stdin={
        "kind": "setting", "config_key": "support_top_z_distance", "value": "0.16",
        "origin": "personal_test"})["fact"]
    applied = [{"key": "support_top_z_distance", "value": "0.16", "fact": fact["id"],
                "config_key": "support_top_z_distance", "source": f"fact #{fact['id']}"}]
    conn = fab_db.connect()
    conn.execute(
        "INSERT INTO slice (design_id, label, printer, model, output_path, overrides_json, status) "
        "VALUES (?,?,?,?,?,?,'ok')",
        (DID, "optimized", "Vulcan", "N7", OUT, json.dumps({"applied": applied})))
    conn.commit()
    conn.close()
    calls = []
    monkeypatch.setattr(subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0))
    return {"ws": ws, "fact": fact["id"], "calls": calls}


def open_job(capsys, monkeypatch, job="J1", *extra):
    return cli(capsys, monkeypatch, "slice", "open", "--design", DID, "--label", "optimized",
               "--job", job, "--role", "test", *extra)


def sent(capsys, monkeypatch, *extra, job="J1"):
    return cli(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", job, *extra)


def counts():
    return {t: sql(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]  # noqa: S608 - fixed names in a test
            for t in ("design_job", "job_context", "job_fact", "job_material")}


def test_open_without_job_writes_nothing(env, capsys, monkeypatch):
    before = sql("SELECT COUNT(*) AS n FROM change_log")[0]["n"]
    out = ok(capsys, monkeypatch, "slice", "open", "--design", DID, "--label", "optimized")
    assert "opened" in out and len(env["calls"]) == 1
    assert sum(counts().values()) == 0
    assert sql("SELECT COUNT(*) AS n FROM change_log")[0]["n"] == before


def test_open_to_send_creates_job(env, capsys, monkeypatch):
    code, out, err = open_job(capsys, monkeypatch)
    assert code == 0, err
    (link,) = sql("SELECT * FROM design_job")
    assert (link["design_id"], link["job_label"], link["role"], link["unverified"]) == (DID, "J1", "test", 1)
    (ctx,) = sql("SELECT * FROM job_context")
    data = (env["ws"] / OUT).read_bytes()
    assert (ctx["status"], ctx["file_path"], ctx["job_label"]) == ("opened", OUT, "J1")
    assert ctx["file_sha256"] == hashlib.sha256(data).hexdigest()
    (jf,) = sql("SELECT * FROM job_fact")
    assert (jf["fact_id"], jf["value_applied"]) == (env["fact"], "0.16")


def test_open_refuses_a_job_without_a_role(env, capsys, monkeypatch):
    code, _, _ = cli(capsys, monkeypatch, "slice", "open", "--design", DID, "--label", "optimized",
                     "--job", "J1")
    assert code == 2 and env["calls"] == [] and sum(counts().values()) == 0


def test_undo_open_removes_job(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    assert counts()["job_fact"] == 1
    ok(capsys, monkeypatch, "undo")
    assert sum(counts().values()) == 0


def test_sent_reports_changed_top_z(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    build_3mf(env["ws"] / OUT, settings=sliced_settings(top_z="0"))
    out = ok(capsys, monkeypatch, *("job", "sent", "--design", DID, "--job", "J1"))
    (diff,) = out["differences"]
    assert diff["fact"] == env["fact"] and diff["config_key"] == "support_top_z_distance"
    assert (diff["applied"], diff["sent"]) == ("0.16", "0") and "label" in diff
    assert out["unchanged"] is False
    (ctx,) = sql("SELECT * FROM job_context")
    assert (ctx["status"], ctx["source"], ctx["printer"], ctx["nozzle_mm"]) == ("sent", "file", "Vulcan", 0.4)
    (mat,) = sql("SELECT * FROM job_material")
    assert (mat["material"], mat["slot"], mat["head"]) == ("PLA", "1", "1")
    assert "model" in mat["roles"]


def test_unchanged_file_flags_unchanged(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    out = ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1")
    assert out["unchanged"] is True and out["differences"] == []


def test_missing_file_asks(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    (env["ws"] / OUT).unlink()
    code, out, err = sent(capsys, monkeypatch)
    assert code == 0, err
    assert json.loads(out)["asks"]
    (ctx,) = sql("SELECT * FROM job_context")
    assert ctx["status"] == "opened" and counts()["job_material"] == 0


def test_model_only_file_asks(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    build_3mf(env["ws"] / OUT, settings=None)
    code, out, err = sent(capsys, monkeypatch)
    assert code == 0, err
    assert "no settings" in json.loads(out)["asks"]
    (ctx,) = sql("SELECT * FROM job_context")
    assert ctx["status"] == "opened" and counts()["job_material"] == 0


def test_sent_takes_a_replacement_path(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    build_3mf(env["ws"] / "models-moved.3mf", settings=sliced_settings(top_z="0.1"))
    out = ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1",
             "--path", "models-moved.3mf")
    assert out["differences"][0]["sent"] == "0.1"
    assert sql("SELECT file_path FROM job_context")[0]["file_path"] == "models-moved.3mf"


def test_sent_refuses_path_outside_workspace(env, capsys, monkeypatch, tmp_path):
    open_job(capsys, monkeypatch)
    outside = build_3mf(tmp_path / "elsewhere.3mf", settings=sliced_settings())
    code, _, _ = sent(capsys, monkeypatch, "--path", str(outside))
    assert code == 2
    link = env["ws"] / "link.3mf"
    link.symlink_to(outside)
    code, _, _ = sent(capsys, monkeypatch, "--path", "link.3mf")
    assert code == 2
    conn = fab_db.connect()  # a stored path pointing outside is refused too
    conn.execute("UPDATE job_context SET file_path=?", (str(outside),))
    conn.commit()
    conn.close()
    code, _, _ = sent(capsys, monkeypatch)
    assert code == 2
    assert sql("SELECT status FROM job_context")[0]["status"] == "opened"


def test_sent_refuses_other_suffixes(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    (env["ws"] / "model.stl").write_bytes(b"solid x\nendsolid x\n")
    code, _, _ = sent(capsys, monkeypatch, "--path", "model.stl")
    assert code == 2


def test_answer_refuses_forbidden_key(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    before = sql("SELECT COUNT(*) AS n FROM fact")[0]["n"]
    code, _, err = cli(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1",
                       "--stdin-json", stdin=[{"config_key": "machine_start_gcode",
                                               "action": "new_fact", "value": "G28"}])
    assert code == 2 and "forbidden" in err
    assert sql("SELECT COUNT(*) AS n FROM fact")[0]["n"] == before


def test_answer_writes_facts_and_records_matt(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    (env["ws"] / OUT).unlink()
    ok(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1", "--stdin-json", stdin=[
        {"config_key": "wall_loops", "action": "new_fact", "value": "4"},
        {"config_key": "support_top_z_distance", "action": "update_fact", "fact": env["fact"],
         "value": "0"},
        {"config_key": "layer_height", "action": "one_off", "value": "0.12"},
        {"config_key": "sparse_infill_density", "action": "skip"}])
    new = sql("SELECT * FROM fact WHERE config_key='wall_loops' ORDER BY id DESC")[0]
    assert (new["origin"], new["maturity"], new["value"]) == ("personal_test", "observation", "4")
    assert sql("SELECT value FROM fact WHERE id=?", (env["fact"],))[0]["value"] == "0.16"
    (repl,) = sql("SELECT * FROM fact WHERE superseded_by IS NULL AND config_key="
                  "'support_top_z_distance'")
    assert repl["value"] == "0" and repl["id"] != env["fact"]
    ctx = sql("SELECT * FROM job_context")[0]
    assert ctx["source"] == "matt" and ctx["status"] == "sent" and "layer_height" in ctx["notes"]
    ok(capsys, monkeypatch, "undo")
    assert sql("SELECT COUNT(*) AS n FROM fact WHERE id=?", (new["id"],))[0]["n"] == 0
    assert sql("SELECT value FROM fact WHERE id=?", (env["fact"],))[0]["value"] == "0.16"


def test_answer_refuses_bad_action(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    code, _, _ = cli(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1",
                     "--stdin-json", stdin=[{"config_key": "wall_loops", "action": "drop"}])
    assert code == 2


def test_pending_and_context(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    (pending,) = ok(capsys, monkeypatch, "job", "pending")["pending"]
    assert (pending["design_id"], pending["job_label"]) == (DID, "J1")
    ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1")
    assert ok(capsys, monkeypatch, "job", "pending")["pending"] == []
    shown = ok(capsys, monkeypatch, "job", "context", "--design", DID, "--job", "J1")["context"]
    assert shown["status"] == "sent" and shown["facts"][0]["fact_id"] == env["fact"]
    assert shown["materials"][0]["material"] == "PLA"


def test_sent_for_an_unknown_job_is_refused(env, capsys, monkeypatch):
    code, _, _ = sent(capsys, monkeypatch, job="nope")
    assert code == 2


def test_unreadable_3mf_asks(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    (env["ws"] / OUT).write_bytes(b"this is not a zip file")
    code, out, err = sent(capsys, monkeypatch)
    assert code == 0, err
    assert json.loads(out)["asks"]
    assert sql("SELECT status FROM job_context")[0]["status"] == "opened"
    assert counts()["job_material"] == 0


def test_new_fact_defaults_to_printer_and_nozzle(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1")
    ok(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1", "--stdin-json",
       stdin=[{"config_key": "wall_loops", "action": "new_fact", "value": "4"}])
    fact = sql("SELECT id FROM fact WHERE config_key='wall_loops' ORDER BY id DESC")[0]["id"]
    rows = sql("SELECT key, value FROM fact_condition WHERE fact_id=? ORDER BY key", (fact,))
    assert rows == [{"key": "nozzle_mm", "value": "0.4"}, {"key": "printer", "value": "Vulcan"}]


def test_update_fact_refuses_a_mismatched_key(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    code, _, err = cli(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1",
                       "--stdin-json", stdin=[{"config_key": "wall_loops", "action": "update_fact",
                                               "fact": env["fact"], "value": "9"}])
    assert code == 2 and "not about" in err
    assert sql("SELECT value FROM fact WHERE id=?", (env["fact"],))[0]["value"] == "0.16"
    assert sql("SELECT status FROM job_context")[0]["status"] == "opened"


def test_sent_returns_the_stored_source(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    ok(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1", "--stdin-json",
       stdin=[{"config_key": "wall_loops", "action": "skip"}])
    out = ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1")
    assert out["source"] == "both"


def test_unchanged_ignores_the_path(env, capsys, monkeypatch):
    open_job(capsys, monkeypatch)
    data = (env["ws"] / OUT).read_bytes()
    (env["ws"] / "copy.3mf").write_bytes(data)
    out = ok(capsys, monkeypatch, "job", "sent", "--design", DID, "--job", "J1",
             "--path", "copy.3mf")
    assert out["unchanged"] is True


def _technique_slice(label="tech"):
    marks = {"detected": ["Alpha Fill"], "stated": ["Beta Wrap"]}
    conn = fab_db.connect()
    for name in ("Alpha Fill", "Beta Wrap"):
        conn.execute("INSERT INTO technique (name) VALUES (?)", (name,))
    conn.execute(
        "INSERT INTO slice (design_id, label, printer, model, output_path, presets_json, "
        "overrides_json, status) VALUES (?,?,?,?,?,?,?,'ok')",
        (DID, label, "Vulcan", "N7", OUT,
         json.dumps({"techniques": ["Alpha Fill", "Beta Wrap"], "technique_marks": marks}),
         json.dumps({"applied": []})))
    conn.commit()
    conn.close()


def test_open_job_writes_one_row_per_technique(env, capsys, monkeypatch):
    _technique_slice()
    code, _, err = cli(capsys, monkeypatch, "slice", "open", "--design", DID, "--label", "tech",
                       "--job", "J1", "--role", "test")
    assert code == 0, err
    rows = sql("SELECT t.name, j.how FROM job_technique j JOIN technique t ON t.id = j.technique_id "
               "ORDER BY t.name")
    assert rows == [{"name": "Alpha Fill", "how": "detected"}, {"name": "Beta Wrap", "how": "stated"}]
    ctx = sql("SELECT id FROM job_context")[0]["id"]
    assert {r["job_context_id"] for r in sql("SELECT job_context_id FROM job_technique")} == {ctx}
    ok(capsys, monkeypatch, "undo")
    assert sql("SELECT COUNT(*) AS n FROM job_technique")[0]["n"] == 0
    assert sum(counts().values()) == 0


def test_test_open_writes_no_technique_rows(env, capsys, monkeypatch):
    _technique_slice()
    ok(capsys, monkeypatch, "slice", "open", "--design", DID, "--label", "tech")
    assert sql("SELECT COUNT(*) AS n FROM job_technique")[0]["n"] == 0


def _validated_fact(capsys, monkeypatch):
    fact = ok(capsys, monkeypatch, "fact", "add", "--stdin-json", stdin={
        "kind": "setting", "config_key": "bridge_speed", "value": "3", "origin": "personal_test",
        "notes": "first note",
        "conditions": [{"key": "printer", "value": "Vulcan"}, {"key": "nozzle_mm", "value": "0.4"}]})["fact"]
    conn = fab_db.connect()
    conn.execute("UPDATE fact SET maturity='validated', evidence_text='held twice' WHERE id=?",
                 (fact["id"],))
    ctx = conn.execute("INSERT INTO job_context (design_id, job_label) VALUES (?,?)",
                       (DID, "J0")).lastrowid
    conn.execute("INSERT INTO evidence (job_context_id, fact_id, direction) VALUES (?,?,?)",
                 (ctx, fact["id"], "supports"))
    conn.commit()
    conn.close()
    return fact["id"]


def test_update_fact_supersedes_instead_of_overwriting(env, capsys, monkeypatch):
    old = _validated_fact(capsys, monkeypatch)
    open_job(capsys, monkeypatch)
    before = sql("SELECT * FROM fact WHERE id=?", (old,))[0]
    out = ok(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1", "--stdin-json",
             stdin=[{"config_key": "bridge_speed", "action": "update_fact", "fact": old, "value": "4"}])
    (new,) = sql("SELECT * FROM fact WHERE config_key='bridge_speed' AND id != ?", (old,))
    assert out["replaced"] == [{"old": old, "new": new["id"]}]
    after = sql("SELECT * FROM fact WHERE id=?", (old,))[0]
    changed = {k for k in before if before[k] != after[k]} - {"updated_at"}
    assert changed == {"superseded_by"} and after["superseded_by"] == new["id"]
    assert (new["value"], new["maturity"], new["superseded_by"]) == ("4", "observation", None)
    assert f"fact {old}" in new["notes"] and "J1" in new["notes"]
    conds = "SELECT key, value FROM fact_condition WHERE fact_id=? ORDER BY key"
    assert sql(conds, (new["id"],)) == sql(conds, (old,)) != []
    assert sql("SELECT COUNT(*) AS n FROM evidence WHERE fact_id=?", (new["id"],))[0]["n"] == 0
    assert sql("SELECT COUNT(*) AS n FROM evidence WHERE fact_id=?", (old,))[0]["n"] == 1
    live = [r["id"] for r in sql("SELECT id FROM fact WHERE config_key='bridge_speed' "
                                 "AND superseded_by IS NULL")]
    assert live == [new["id"]]
    ok(capsys, monkeypatch, "undo")
    assert sql("SELECT * FROM fact WHERE id=?", (old,))[0]["superseded_by"] is None
    assert sql("SELECT COUNT(*) AS n FROM fact WHERE config_key='bridge_speed'")[0]["n"] == 1
    assert sql("SELECT COUNT(*) AS n FROM fact_condition WHERE fact_id=?", (new["id"],))[0]["n"] == 0
    assert len(sql(conds, (old,))) == 2


def test_update_fact_refuses_a_superseded_fact(env, capsys, monkeypatch):
    old = _validated_fact(capsys, monkeypatch)
    open_job(capsys, monkeypatch)
    item = [{"config_key": "bridge_speed", "action": "update_fact", "fact": old, "value": "4"}]
    ok(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1", "--stdin-json", stdin=item)
    code, _, err = cli(capsys, monkeypatch, "job", "answer", "--design", DID, "--job", "J1",
                       "--stdin-json", stdin=item)
    assert code == 2 and "superseded" in err

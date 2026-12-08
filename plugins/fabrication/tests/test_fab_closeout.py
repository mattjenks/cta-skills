import io
import json
import sys

import fab
import fab_db

DID = "2026-12-07-test-dragon"


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys, design_id=DID):
    return ok(capsys, "design", "add", "--id", design_id, "--title", "Test Dragon", "--kind", "toy")


def add_asset(capsys, name, kind, view="none", approved=False, design=DID):
    path = fab_db.workspace() / name
    path.write_bytes(name.encode())
    argv = ["asset", "add", "--design", design, "--kind", kind, "--path", name, "--view", view]
    if approved:
        argv.append("--approved")
    return ok(capsys, *argv)["asset_id"]


def link_job(capsys):
    ok(capsys, "job", "link", "--design", DID, "--job", "job-1", "--role", "final", "--unverified")


def answer(capsys):
    ok(capsys, "closeout", "record", DID, "--one-shot", "yes", "--hand-tools", "no")


def status():
    conn = fab_db.connect()
    try:
        return dict(conn.execute("SELECT status, closed_at FROM design WHERE design_id=?", (DID,)).fetchone())
    finally:
        conn.close()


def test_close_requires_front_back_right(capsys):
    add_design(capsys)
    link_job(capsys)
    answer(capsys)
    add_asset(capsys, "f.jpg", "final_photo", "front")
    add_asset(capsys, "r.jpg", "final_photo", "right")
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "back" in err
    assert status()["status"] == "idea"
    add_asset(capsys, "b.jpg", "final_photo", "back")
    out = ok(capsys, "closeout", "check", DID)
    assert out["missing_views"] == [] and out["ready"] is True
    out = ok(capsys, "closeout", "close", DID)
    assert out["design"]["status"] == "closed"
    st = status()
    assert st["status"] == "closed" and st["closed_at"]
    code, _, _ = run(capsys, "closeout", "close", DID)
    assert code == 2


def test_close_dropped_refused(capsys):
    add_design(capsys)
    for view, n in (("front", "a"), ("back", "b"), ("right", "c")):
        add_asset(capsys, n + ".jpg", "final_photo", view)
    link_job(capsys)
    answer(capsys)
    assert ok(capsys, "closeout", "check", DID)["ready"] is True
    ok(capsys, "design", "drop", DID, "--reason", "no")
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "dropped" in err
    assert status()["status"] == "dropped"


def test_close_requires_job_and_answers(capsys):
    add_design(capsys)
    for view, n in (("front", "a"), ("back", "b"), ("right", "c")):
        add_asset(capsys, n + ".jpg", "final_photo", view)
    out = ok(capsys, "closeout", "check", DID)
    assert out["ready"] is False and out["jobs"] == [] and out["one_shot"] is None
    assert out["hand_tools"] is None
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "job" in err and "one-shot" in err and "hand-tools" in err
    link_job(capsys)
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "job" not in err
    ok(capsys, "closeout", "record", DID, "--one-shot", "no", "--hand-tools", "yes", "--note", "two tries")
    out = ok(capsys, "closeout", "check", DID)
    assert out["one_shot"] == 0 and out["hand_tools"] == 1 and out["ready"] is True
    assert len(out["jobs"]) == 1
    ok(capsys, "closeout", "close", DID)


def test_record_rejects_bad_answer(capsys):
    add_design(capsys)
    code, _, err = run(capsys, "closeout", "record", DID, "--one-shot", "maybe", "--hand-tools", "no")
    assert code == 2 and "--one-shot" in err
    assert ok(capsys, "closeout", "check", DID)["one_shot"] is None
    code, _, _ = run(capsys, "closeout", "record", "2026-12-07-nope", "--one-shot", "yes",
                     "--hand-tools", "no")
    assert code == 2


def test_record_stdin_json_note_verbatim(capsys, monkeypatch):
    add_design(capsys)
    note = 'said "hi" and $(echo x)\nsecond line `x`'
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"one_shot": "yes", "hand_tools": "no", "note": note})))
    ok(capsys, "closeout", "record", DID, "--stdin-json")
    conn = fab_db.connect()
    try:
        row = conn.execute("SELECT one_shot, hand_tools, one_shot_note FROM design WHERE design_id=?",
                           (DID,)).fetchone()
    finally:
        conn.close()
    assert row["one_shot"] == 1 and row["hand_tools"] == 0 and row["one_shot_note"] == note


def test_record_stdin_json_strict(capsys, monkeypatch):
    add_design(capsys)
    for payload in ({"one_shot": "yes", "hand_tools": "no", "bogus": "x"},
                    {"one_shot": "yes", "hand_tools": "no", "note": ["a"]},
                    {"one_shot": "yes"}):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code, _, _ = run(capsys, "closeout", "record", DID, "--stdin-json")
        assert code == 2
    assert ok(capsys, "closeout", "check", DID)["one_shot"] is None


def test_gallery_set_order_and_labels(capsys):
    add_design(capsys)
    fin = add_asset(capsys, "fin.jpg", "final_photo", "front")
    proto = add_asset(capsys, "proto.jpg", "prototype_photo", "front")
    old = add_asset(capsys, "c1.jpg", "concept", "front", approved=True)
    new = add_asset(capsys, "c2.jpg", "concept", "front", approved=True)
    add_asset(capsys, "c3.jpg", "concept", "front")  # newest but not approved
    back = add_asset(capsys, "c4.jpg", "concept", "back", approved=True)
    idea = add_asset(capsys, "idea.jpg", "idea_photo")
    ref = add_asset(capsys, "ref.jpg", "reference")
    add_asset(capsys, "mesh.jpg", "render", "front", approved=True)  # not in the set
    out = ok(capsys, "closeout", "check", DID)
    ids = [g["asset_id"] for g in out["gallery_set"]]
    assert ids == [idea, ref, new, back, proto, fin]
    assert old not in ids
    last = out["gallery_set"][-1]
    assert last["keywords"] == [DID, "final_photo", "front"]
    assert last["description"] == "Test Dragon: final_photo front"
    assert last["exported"] is False and last["path"] == "fin.jpg" and last["kind"] == "final_photo"
    assert out["gallery_set"][0]["keywords"] == [DID, "idea_photo"]
    assert out["gallery_set"][0]["description"] == "Test Dragon: idea_photo none"
    conn = fab_db.connect()
    conn.execute("UPDATE asset SET gallery_at='2026-12-07T10:00:00' WHERE id=?", (fin,))
    conn.commit()
    conn.close()
    out = ok(capsys, "closeout", "check", DID)
    assert out["gallery_set"][-1]["exported"] is True

import io
import json
import sys
from pathlib import Path

import fab
import fab_db

INVENTORY_SCRIPTS = Path(__file__).resolve().parents[2] / "inventory" / "scripts"

DID = "2026-12-07-test-dragon"


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


def add_design(capsys, design_id=DID, audience="adult", age_min=None):
    argv = ["design", "add", "--id", design_id, "--title", "Test Dragon", "--kind", "toy"]
    if audience:
        argv += ["--audience", audience]
    if age_min is not None:
        argv += ["--age-min", str(age_min)]
    return ok(capsys, *argv)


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
                    {"note": "x"}, {}):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code, _, _ = run(capsys, "closeout", "record", DID, "--stdin-json")
        assert code == 2
    assert ok(capsys, "closeout", "check", DID)["one_shot"] is None


def test_gallery_set_is_final_photos_only(capsys):
    add_design(capsys)
    fin = add_asset(capsys, "fin.jpg", "final_photo", "front")
    add_asset(capsys, "proto.jpg", "prototype_photo", "front")  # work in progress: stays in the database
    add_asset(capsys, "c2.jpg", "concept", "front", approved=True)
    add_asset(capsys, "idea.jpg", "idea_photo")
    add_asset(capsys, "ref.jpg", "reference")
    add_asset(capsys, "mesh.jpg", "render", "front", approved=True)
    back = add_asset(capsys, "fin-back.jpg", "final_photo", "back")
    out = ok(capsys, "closeout", "check", DID)
    ids = [g["asset_id"] for g in out["gallery_set"]]
    assert ids == [fin, back]
    first = out["gallery_set"][0]
    assert first["keywords"] == [DID, "final_photo", "front"]
    assert first["description"] == "Test Dragon: final_photo front"
    assert first["exported"] is False and first["path"] == "fin.jpg" and first["kind"] == "final_photo"
    conn = fab_db.connect()
    conn.execute("UPDATE asset SET gallery_at='2026-12-07T10:00:00' WHERE id=?", (fin,))
    conn.commit()
    conn.close()
    out = ok(capsys, "closeout", "check", DID)
    assert out["gallery_set"][0]["exported"] is True


def test_gallery_set_empty_without_final_photos(capsys):
    add_design(capsys)
    add_asset(capsys, "proto.jpg", "prototype_photo", "front")
    add_asset(capsys, "idea.jpg", "idea_photo")
    assert ok(capsys, "closeout", "check", DID)["gallery_set"] == []


# ------------------------------------------------------------------ job candidates

SID = "2026-12-07-small-dragon"


def make_jobs(jobs):
    sys.path.insert(0, str(INVENTORY_SCRIPTS))
    try:
        import inv_db
        inv = inv_db.connect()
        for values in jobs:
            inv_db.write(inv, "print_job", "insert", values)
        inv.commit()
        inv.close()
    finally:
        sys.path.remove(str(INVENTORY_SCRIPTS))


def test_job_candidates_matching_and_roles(capsys):
    add_design(capsys, SID)
    make_jobs([
        {"label": "Small-Dragon-final", "finished_at": "2026-12-08T10:00:00"},
        {"label": "run-a", "project_ref": "small-dragon", "started_at": "2026-12-09T10:00:00"},
        {"label": "run-b", "file_ref": "models/small-dragon.3mf"},
        {"label": "run-c", "file_ref": "2026-12-07-small-dragon/plate.3mf"},
        {"label": "small-dragon-prototype-1", "finished_at": "2026-12-07T09:00:00"},
        {"label": "small-dragon-test-2", "finished_at": "2026-12-07T11:00:00"},
        {"label": "small-dragon-bad", "status": "failed", "finished_at": "2026-12-10T11:00:00"},
        {"label": "small-dragon-early", "finished_at": "2026-12-01T10:00:00"},
        {"label": "small-dragon-live", "status": "printing"},
        {"label": "small-dragon-dropped", "status": "cancelled"},
        {"label": "small-dragon-linked"},
        {"label": "other-model"},
    ])
    ok(capsys, "job", "link", "--design", SID, "--job", "small-dragon-linked", "--role", "final")
    out = ok(capsys, "job", "candidates", "--design", SID)
    assert out["design_id"] == SID and out["inventory"] is True
    got = {c["label"]: c for c in out["candidates"]}
    assert set(got) == {"Small-Dragon-final", "run-a", "run-b", "run-c", "small-dragon-prototype-1",
                        "small-dragon-test-2", "small-dragon-bad"}
    assert got["Small-Dragon-final"]["role"] == "final"
    assert got["Small-Dragon-final"]["date"] == "2026-12-08"
    assert got["run-a"]["date"] == "2026-12-09" and got["run-b"]["date"] is None
    assert got["run-c"]["file_ref"] == "2026-12-07-small-dragon/plate.3mf"
    assert got["small-dragon-prototype-1"]["role"] == "prototype"
    assert got["small-dragon-test-2"]["role"] == "test"
    assert got["small-dragon-bad"]["role"] == "test" and got["small-dragon-bad"]["status"] == "failed"
    assert set(got["run-a"]) == {"label", "date", "status", "role", "file_ref"}


def test_job_candidates_without_inventory(capsys):
    add_design(capsys, SID)
    out = ok(capsys, "job", "candidates", "--design", SID)
    assert out == {"design_id": SID, "candidates": [], "rejected": [], "inventory": False}


def test_job_candidates_unknown_design(capsys):
    code, _, _ = run(capsys, "job", "candidates", "--design", "2026-12-07-nope")
    assert code == 2


# ------------------------------------------------------------------ asset candidates

def make_photo(rel, design=SID):
    path = fab_db.workspace() / "previews" / design / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(rel.encode())
    return path


def test_asset_candidates_kind_and_view(capsys):
    add_design(capsys, SID)
    make_photo("finished/front.jpg")
    make_photo("prototype-2/print/print-2_1.jpg")
    make_photo("print-1/finished-side.jpg")
    make_photo("print/printer-screen.jpg")
    make_photo("print/bottom.png")
    make_photo(f"{SID}-preview-front.png")
    make_photo("print/notes.txt")
    make_photo("registered/print-back.jpg")
    make_photo("print/wip-front.jpg")
    make_photo("print-2/progress/layer-40.jpg")
    ok(capsys, "asset", "add", "--design", SID, "--kind", "final_photo", "--view", "back",
       "--path", f"previews/{SID}/registered/print-back.jpg")
    out = ok(capsys, "asset", "candidates", "--design", SID)
    assert out["design_id"] == SID and out["skipped"] == 1
    got = {c["path"]: (c["kind"], c["view"]) for c in out["candidates"]}
    base = f"previews/{SID}/"
    assert got == {
        base + "finished/front.jpg": ("final_photo", "front"),
        base + "prototype-2/print/print-2_1.jpg": ("prototype_photo", "none"),
        base + "print-1/finished-side.jpg": ("final_photo", "right"),
        base + "print/printer-screen.jpg": ("other", "none"),
        base + "print/bottom.png": ("final_photo", "underside"),
        base + "print/wip-front.jpg": ("prototype_photo", "front"),
        base + "print-2/progress/layer-40.jpg": ("prototype_photo", "none"),
    }


def test_asset_candidates_missing_folder(capsys):
    add_design(capsys, SID)
    assert ok(capsys, "asset", "candidates", "--design", SID) == {
        "design_id": SID, "candidates": [], "rejected": [], "skipped": 0}


def test_asset_candidates_view_words(capsys):
    add_design(capsys, SID)
    for name in ("print-three-quarter.jpg", "print-three_quarter.heic", "print-detail.webp",
                 "print-top.jpeg", "print-left-front.jpg"):
        make_photo(name)
    got = {Path(c["path"]).name: c["view"]
           for c in ok(capsys, "asset", "candidates", "--design", SID)["candidates"]}
    assert got == {"print-three-quarter.jpg": "three_quarter", "print-three_quarter.heic": "three_quarter",
                   "print-detail.webp": "detail", "print-top.jpeg": "top", "print-left-front.jpg": "front"}


# ------------------------------------------------------------------ closeout accept, check, close

def stored(column):
    conn = fab_db.connect()
    try:
        return dict(conn.execute("SELECT * FROM design WHERE design_id=?", (DID,)).fetchone())[column]
    finally:
        conn.close()


def test_accept_records_missing_views_and_job(capsys):
    add_design(capsys)
    add_asset(capsys, "f.jpg", "final_photo", "front")
    out = ok(capsys, "closeout", "accept", DID)
    assert out["accepted_missing"] == ["back", "right", "job"]
    assert json.loads(out["design"]["accepted_missing"]) == ["back", "right", "job"]
    assert stored("history_note") is None


def test_accept_leaves_job_out_when_linked(capsys):
    add_design(capsys)
    link_job(capsys)
    assert ok(capsys, "closeout", "accept", DID)["accepted_missing"] == ["front", "back", "right"]


def test_accept_note_via_stdin_json(capsys, monkeypatch):
    add_design(capsys)
    note = 'no photos of "it" $(x)\nsecond'
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"note": note})))
    ok(capsys, "closeout", "accept", DID, "--stdin-json")
    assert stored("history_note") == note
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"bogus": "x"})))
    code, _, _ = run(capsys, "closeout", "accept", DID, "--stdin-json")
    assert code == 2


def test_accept_nothing_missing_refused(capsys):
    add_design(capsys)
    for view, n in (("front", "a"), ("back", "b"), ("right", "c")):
        add_asset(capsys, n + ".jpg", "final_photo", view)
    link_job(capsys)
    code, _, _ = run(capsys, "closeout", "accept", DID)
    assert code == 2
    assert stored("accepted_missing") == "[]"


def test_accept_closed_or_dropped_refused(capsys):
    add_design(capsys)
    ok(capsys, "closeout", "accept", DID)
    answer(capsys)
    ok(capsys, "closeout", "close", DID)
    code, _, err = run(capsys, "closeout", "accept", DID)
    assert code == 2 and "closed" in err
    add_design(capsys, SID)
    ok(capsys, "design", "drop", SID, "--reason", "no")
    code, _, err = run(capsys, "closeout", "accept", SID)
    assert code == 2 and "dropped" in err


def test_accept_undo(capsys):
    add_design(capsys)
    ok(capsys, "closeout", "accept", DID)
    assert stored("accepted_missing") != "[]"
    ok(capsys, "undo")
    assert stored("accepted_missing") == "[]"


def test_check_reports_accepted_gaps_and_ready(capsys):
    add_design(capsys)
    out = ok(capsys, "closeout", "check", DID)
    assert out["accepted_missing"] == [] and out["history_incomplete"] is False
    add_asset(capsys, "f.jpg", "final_photo", "front")
    ok(capsys, "closeout", "accept", DID)
    out = ok(capsys, "closeout", "check", DID)
    assert out["accepted_missing"] == ["back", "right", "job"] and out["history_incomplete"] is True
    assert out["missing_views"] == ["back", "right"] and out["ready"] is False
    answer(capsys)
    assert ok(capsys, "closeout", "check", DID)["ready"] is True


def test_close_with_accepted_gaps(capsys):
    add_design(capsys)
    add_asset(capsys, "f.jpg", "final_photo", "front")
    ok(capsys, "closeout", "accept", DID)
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "one-shot" in err and "hand-tools" in err
    assert "missing final photo" not in err and "no job" not in err
    answer(capsys)
    assert ok(capsys, "closeout", "close", DID)["design"]["status"] == "closed"


def test_accepted_gap_covers_only_that_view(capsys):
    add_design(capsys)
    add_asset(capsys, "f.jpg", "final_photo", "front")
    add_asset(capsys, "b.jpg", "final_photo", "back")
    link_job(capsys)
    ok(capsys, "closeout", "accept", DID)  # accepts right only
    conn = fab_db.connect()
    conn.execute("DELETE FROM asset WHERE view='back'")
    conn.commit()
    conn.close()
    answer(capsys)
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "back" in err and "right" not in err
    assert status()["status"] == "idea"


def test_close_job_gap_needs_job_accepted(capsys):
    add_design(capsys)
    for view, n in (("front", "a"), ("back", "b"), ("right", "c")):
        add_asset(capsys, n + ".jpg", "final_photo", view)
    answer(capsys)
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "job" in err
    ok(capsys, "closeout", "accept", DID)
    assert ok(capsys, "closeout", "close", DID)["design"]["status"] == "closed"


# ------------------------------------------------------------------ closeout default

def dflt(capsys, design=DID):
    return ok(capsys, "closeout", "default", design)


def link(capsys, label, role="final", design=DID):
    ok(capsys, "job", "link", "--design", design, "--job", label, "--role", role)


def test_default_hand_tools_no_and_one_shot_no_without_job(capsys):
    add_design(capsys)
    out = dflt(capsys)
    assert out["hand_tools"] == 0 and out["one_shot"] == 0
    assert out["defaulted"] == ["one_shot", "hand_tools"] and out["rule"]
    assert json.loads(out["design"]["defaulted_answers"]) == ["one_shot", "hand_tools"]
    assert ok(capsys, "closeout", "check", DID)["defaulted_answers"] == ["one_shot", "hand_tools"]


def test_default_one_shot_yes_when_first_job_completed(capsys):
    add_design(capsys)
    make_jobs([{"label": "dragon-a", "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "dragon-a")
    assert dflt(capsys)["one_shot"] == 1


def test_default_one_shot_no_when_first_job_failed(capsys):
    add_design(capsys)
    make_jobs([{"label": "j-fail", "status": "failed", "finished_at": "2026-12-08T10:00:00"},
               {"label": "j-ok", "finished_at": "2026-12-09T10:00:00"}])
    link(capsys, "j-ok")
    link(capsys, "j-fail")  # linked second, but earlier by inventory date
    assert dflt(capsys)["one_shot"] == 0


def test_default_one_shot_no_with_earlier_prototype(capsys):
    add_design(capsys)
    make_jobs([{"label": "j-ok", "finished_at": "2026-12-09T10:00:00"},
               {"label": "j-proto", "finished_at": "2026-12-07T10:00:00"}])
    link(capsys, "j-ok")
    link(capsys, "j-proto", "prototype")
    assert dflt(capsys)["one_shot"] == 0


def test_default_one_shot_no_for_test_role_and_unknown_job(capsys):
    add_design(capsys)
    make_jobs([{"label": "j-a", "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "j-a", "test")
    assert dflt(capsys)["one_shot"] == 0
    other = "2026-12-07-other-thing"
    add_design(capsys, other)
    ok(capsys, "job", "link", "--design", other, "--job", "ghost-job", "--role", "final", "--unverified")
    assert dflt(capsys, other)["one_shot"] == 0


def test_default_one_shot_no_without_inventory(capsys):
    add_design(capsys)
    ok(capsys, "job", "link", "--design", DID, "--job", "j-x", "--role", "final", "--unverified")
    assert dflt(capsys)["one_shot"] == 0


def test_default_never_changes_given_answer(capsys):
    add_design(capsys)
    make_jobs([{"label": "dragon-a", "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "dragon-a")
    ok(capsys, "closeout", "record", DID, "--one-shot", "no", "--hand-tools", "yes")
    out = dflt(capsys)
    assert out["one_shot"] == 0 and out["hand_tools"] == 1 and out["defaulted"] == []


def test_default_recomputes_a_defaulted_answer_and_allows_closed(capsys):
    add_design(capsys)
    ok(capsys, "closeout", "accept", DID)
    assert dflt(capsys)["one_shot"] == 0
    ok(capsys, "closeout", "close", DID)
    make_jobs([{"label": "dragon-a", "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "dragon-a")
    out = dflt(capsys)
    assert out["one_shot"] == 1 and out["defaulted"] == ["one_shot", "hand_tools"]


def test_default_dropped_refused(capsys):
    add_design(capsys)
    ok(capsys, "design", "drop", DID, "--reason", "no")
    code, _, err = run(capsys, "closeout", "default", DID)
    assert code == 2 and "dropped" in err


def test_record_after_close_clears_defaulted(capsys):
    add_design(capsys)
    ok(capsys, "closeout", "accept", DID)
    dflt(capsys)
    ok(capsys, "closeout", "close", DID)
    ok(capsys, "closeout", "record", DID, "--one-shot", "no", "--hand-tools", "yes")
    out = ok(capsys, "closeout", "check", DID)
    assert out["one_shot"] == 0 and out["hand_tools"] == 1 and out["defaulted_answers"] == []
    assert status()["status"] == "closed"


# ------------------------------------------------------------------ review round 1

def test_record_one_answer_keeps_the_other_defaulted(capsys):
    add_design(capsys)
    dflt(capsys)
    ok(capsys, "closeout", "record", DID, "--one-shot", "yes")
    out = ok(capsys, "closeout", "check", DID)
    assert out["one_shot"] == 1 and out["hand_tools"] == 0 and out["defaulted_answers"] == ["hand_tools"]
    assert dflt(capsys)["one_shot"] == 1  # given, so it stays


def test_record_hand_tools_alone(capsys):
    add_design(capsys)
    dflt(capsys)
    ok(capsys, "closeout", "record", DID, "--hand-tools", "yes")
    out = ok(capsys, "closeout", "check", DID)
    assert out["hand_tools"] == 1 and out["one_shot"] == 0 and out["defaulted_answers"] == ["one_shot"]


def test_record_needs_one_answer(capsys):
    add_design(capsys)
    code, _, _ = run(capsys, "closeout", "record", DID)
    assert code == 2


def test_job_candidates_reject_unsafe_labels(capsys):
    add_design(capsys, SID)
    make_jobs([{"label": "small-dragon-it's"}, {"label": "small-dragon-a\x07b"},
               {"label": "small-dragon-ok"}])
    out = ok(capsys, "job", "candidates", "--design", SID)
    assert [c["label"] for c in out["candidates"]] == ["small-dragon-ok"]
    assert sorted(r["label"] for r in out["rejected"]) == ["small-dragon-a\x07b", "small-dragon-it's"]
    assert all(r["reason"] for r in out["rejected"])


def test_asset_candidates_reject_unsafe_paths(capsys):
    add_design(capsys, SID)
    make_photo("print-it's-front.jpg")
    make_photo("print-ok-front.jpg")
    out = ok(capsys, "asset", "candidates", "--design", SID)
    assert [Path(c["path"]).name for c in out["candidates"]] == ["print-ok-front.jpg"]
    assert [Path(r["path"]).name for r in out["rejected"]] == ["print-it's-front.jpg"]
    assert out["rejected"][0]["reason"]


def test_asset_candidates_side_before_top(capsys):
    add_design(capsys, SID)
    make_photo("finished-side-top.jpg")
    assert ok(capsys, "asset", "candidates", "--design", SID)["candidates"][0]["view"] == "right"


def test_asset_candidates_ignore_symlink_outside_workspace(capsys, tmp_path):
    add_design(capsys, SID)
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"x")
    folder = fab_db.workspace() / "previews" / SID
    folder.mkdir(parents=True)
    (folder / "print-front.jpg").symlink_to(outside)
    assert ok(capsys, "asset", "candidates", "--design", SID)["candidates"] == []


def test_default_undated_known_job_sorts_first(capsys):
    add_design(capsys)
    make_jobs([{"label": "j-undated", "status": "failed"},
               {"label": "j-dated", "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "j-dated")
    link(capsys, "j-undated")
    assert dflt(capsys)["one_shot"] == 0  # the undated failed job decides the first print


def test_default_undated_completed_job_is_first(capsys):
    add_design(capsys)
    make_jobs([{"label": "j-undated"}, {"label": "j-dated", "status": "failed",
                                        "finished_at": "2026-12-08T10:00:00"}])
    link(capsys, "j-dated")
    link(capsys, "j-undated")
    assert dflt(capsys)["one_shot"] == 1


# ---- toy rules gate close-out

def make_ready(capsys, audience, age_min=None):
    add_design(capsys, audience=audience, age_min=age_min)
    link_job(capsys)
    answer(capsys)
    for view, n in (("front", "f"), ("back", "b"), ("right", "r")):
        add_asset(capsys, n + ".jpg", "final_photo", view)


def test_child_toy_not_ready_until_rules_answered(capsys):
    make_ready(capsys, "child", 5)
    out = ok(capsys, "closeout", "check", DID)
    assert out["ready"] is False and len(out["toy_open"]) == 9  # 10 apply; age-intent is answered
    for slug in out["toy_open"]:
        ok(capsys, "toy", "record", DID, slug, "--result", "pass")
    out = ok(capsys, "closeout", "check", DID)
    assert out["toy_open"] == [] and out["ready"] is True


def test_close_refuses_with_open_toy_rules(capsys):
    make_ready(capsys, "child", 5)
    toy_open = ok(capsys, "closeout", "check", DID)["toy_open"]
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "open toy rules: " + ", ".join(toy_open) + ": use toy record" in err
    assert status()["status"] == "idea"


def test_override_with_note_lets_close(capsys):
    make_ready(capsys, "child", 5)
    for slug in ok(capsys, "closeout", "check", DID)["toy_open"]:
        ok(capsys, "toy", "record", DID, slug, "--result", "override", "--note", "Checked by hand")
    assert ok(capsys, "closeout", "close", DID)["design"]["status"] == "closed"


def test_adult_toy_closeout_unchanged(capsys):
    make_ready(capsys, "adult")
    out = ok(capsys, "closeout", "check", DID)
    assert out["toy_open"] == [] and out["ready"] is True


def test_retired_rule_with_fail_no_longer_blocks(capsys):
    make_ready(capsys, "child", 5)
    for slug in ok(capsys, "closeout", "check", DID)["toy_open"]:
        ok(capsys, "toy", "record", DID, slug, "--result", "pass")
    ok(capsys, "toy", "record", DID, "points-edges", "--result", "fail")
    assert ok(capsys, "closeout", "check", DID)["toy_open"] == ["points-edges"]
    ok(capsys, "toy", "rule", "retire", "points-edges")
    out = ok(capsys, "closeout", "check", DID)
    assert out["toy_open"] == [] and out["ready"] is True
    conn = fab_db.connect()
    try:
        rows = [r["result"] for r in conn.execute(
            "SELECT c.result FROM design_toy_check c JOIN toy_rule r ON r.id=c.rule_id "
            "WHERE c.design_id=? AND r.slug='points-edges' ORDER BY c.id", (DID,))]
        total = conn.execute("SELECT COUNT(*) FROM design_toy_check WHERE design_id=?",
                             (DID,)).fetchone()[0]
    finally:
        conn.close()
    assert rows == ["pass", "fail"] and total == 10  # retiring a rule keeps its rows


def test_toy_without_audience_blocks_on_age_intent(capsys):
    make_ready(capsys, None)
    out = ok(capsys, "closeout", "check", DID)
    assert out["toy_open"] == ["age-intent"] and out["ready"] is False
    code, _, err = run(capsys, "closeout", "close", DID)
    assert code == 2 and "age-intent" in err

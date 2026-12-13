import json
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

import fab
import fab_db
import fab_photos
from fab_db import FabError
from fab_photos import PhotoItem

DID = "2026-12-07-monkey-bamboo"
US = "\x1f"


def pid(n):
    return f"{n:08X}-0000-0000-0000-{n:012X}/L0/001"


def item(n, caption="", when="2026-12-01T10:00:00", filename=None, video=False):
    return PhotoItem(id=pid(n), filename=filename or f"IMG_{n}.JPG", date=datetime.fromisoformat(when),
                     caption=caption, is_video=video)


class FakePhotos:
    def __init__(self, album=(), selection=(), zero=(), many=(), fail_call=None):
        self.fail_call = fail_call
        self.album = list(album)
        self.sel = list(selection)
        self.zero = set(zero)
        self.many = set(many)
        self.imported = []
        self.in_gallery = set()
        self.ensured = []
        self.exports = []

    def album_items(self, album):
        return list(self.album)

    def selection(self):
        return list(self.sel)

    def export_one(self, id, dest):
        self.exports.append(id)
        if id in getattr(self, "raises", {}):
            raise self.raises[id]
        if id in self.zero or id in self.many:
            return None
        tmp = Path(tempfile.mkdtemp(dir=dest))
        out = tmp / "evil.JPG"
        out.write_bytes(b"\xff\xd8\xff" + id.encode())
        return out

    def ensure_album(self, album):
        self.ensured.append(album)

    def album_ids(self, album):
        return set(self.in_gallery)

    def import_to_album(self, album, files, keywords, descriptions):
        if self.fail_call is not None and len(self.imported) + 1 == self.fail_call:
            self.imported.append("failed")
            raise fab_db.FabDbError("osascript exit 1: boom")
        self.imported.append({"album": album, "files": list(files), "keywords": keywords,
                              "descriptions": descriptions})
        return [pid(900 + len(self.imported) * 10 + i) for i in range(len(files))]


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def ok(capsys, *argv):
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        photos = FakePhotos(**kw)
        monkeypatch.setattr(fab_photos, "get_photos", lambda: photos)
        return photos
    return install


def import_args(*ids, design=DID, kind="toy"):
    argv = ["ideas", "import", "--design", design, "--kind", kind]
    for i in ids:
        argv += ["--photo", i]
    return argv


def assets(design=DID):
    conn = fab_db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM asset WHERE design_id=? ORDER BY id", (design,))]
    finally:
        conn.close()


def design_row(design=DID):
    conn = fab_db.connect()
    try:
        return dict(conn.execute("SELECT * FROM design WHERE design_id=?", (design,)).fetchone())
    finally:
        conn.close()


def test_group_ideas_caption_then_time():
    groups = fab_photos.group_ideas([
        item(1, "Monkey Bamboo", "2026-12-01T09:00:00"),
        item(2, " monkey bamboo", "2026-12-02T09:00:00"),
        item(3, "", "2026-12-03T10:00:00"), item(4, "", "2026-12-03T10:20:00"),
        item(5, "", "2026-12-03T11:00:00")])
    assert [g["title"] for g in groups] == ["Monkey Bamboo", None, None]
    assert [[i.id for i in g["items"]] for g in groups] == [[pid(1), pid(2)], [pid(3), pid(4)], [pid(5)]]


def test_osascript_command_keeps_values_in_argv(monkeypatch):
    caption = 'x" & (do shell script "rm -rf ~") & "'
    assert fab_photos.build_command([caption])[:2] == ["osascript", "-"]
    assert fab_photos.build_command([caption])[2] == caption
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["input"] = cmd, kw.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout="COUNT" + US + "0\n", stderr="")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(fab_photos.subprocess, "run", fake_run)
    fab_photos.OsascriptPhotos().album_items(caption)
    assert seen["cmd"][2] == caption
    assert caption not in seen["input"] and "rm -rf" not in seen["input"]
    with pytest.raises(fab_db.FabDbError):  # the stub prints no ids
        fab_photos.OsascriptPhotos().import_to_album(caption, [Path("/tmp/a.jpg")], [["k"]], [caption])
    assert seen["cmd"].count(caption) == 2 and caption not in seen["input"]


def test_ideas_import_is_idempotent(capsys, fake):
    photos = fake(album=[item(1, "Monkey Bamboo"), item(2, "")])
    first = ok(capsys, *import_args(pid(1), pid(2)))
    assert len(first["written"]) == 2 and first["failed"] == []
    second = ok(capsys, *import_args(pid(1), pid(2)))
    assert len(second["written"]) == 0 and len(second["skipped"]) == 2
    rows = assets()
    assert len(rows) == 2 and {r["photos_id"] for r in rows} == {pid(1), pid(2)}
    assert all(r["kind"] == "idea_photo" and r["source"] == "photos" for r in rows)
    assert photos.exports == [pid(1), pid(2)]
    assert design_row()["status"] == "idea"


def test_gallery_export_skips_already_exported(capsys, fake):
    fake()
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    ws = fab_db.workspace()
    for n, view in enumerate(("front", "back", "right")):
        (ws / f"f{n}.jpg").write_bytes(b"x%d" % n)
        ok(capsys, "asset", "add", "--design", DID, "--kind", "final_photo", "--path", f"f{n}.jpg",
           "--view", view)
    for name, kind in (("wip.jpg", "prototype_photo"), ("idea.jpg", "idea_photo")):  # never exported
        (ws / name).write_bytes(b"w")
        ok(capsys, "asset", "add", "--design", DID, "--kind", kind, "--path", name)
    photos = fake()
    first = ok(capsys, "gallery", "export", DID)
    assert first["imported"] == 3
    second = ok(capsys, "gallery", "export", DID)
    assert second["imported"] == 0
    assert len(photos.imported) == 3 and all(len(c["files"]) == 1 for c in photos.imported)
    assert photos.imported[0]["album"] == "3D Print Gallery" and photos.ensured[0] == "3D Print Gallery"
    assert [c["keywords"] for c in photos.imported] == [[[DID, "final_photo", v]] for v in
                                                         ("front", "back", "right")]
    assert photos.imported[0]["descriptions"][0] == "Dragon: final_photo front"
    assert all(bool(a["gallery_at"]) == (a["kind"] == "final_photo") for a in assets())


def test_gallery_export_skips_ids_already_in_album(capsys, fake):
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    (fab_db.workspace() / "a.jpg").write_bytes(b"a")
    ok(capsys, "asset", "add", "--design", DID, "--kind", "final_photo", "--view", "front",
       "--path", "a.jpg", "--photos-id", pid(7))
    photos = fake()
    photos.in_gallery = {pid(7)}
    out = ok(capsys, "gallery", "export", DID)
    assert out["imported"] == 0 and out["already_in_album"] == 1 and photos.imported == []


def test_export_names_are_generated(capsys, fake):
    fake(album=[item(1, "Monkey", filename="../../evil.jpg")])
    out = ok(capsys, *import_args(pid(1)))
    assert out["written"][0]["path"] == f"reference-images/{DID}/{DID}-idea_photo-1.jpg"
    folder = fab_db.workspace() / "reference-images" / DID
    assert [p.name for p in folder.iterdir()] == [f"{DID}-idea_photo-1.jpg"]


def row(n, caption="", date="2026-12-01T10:00:00"):
    return US.join([pid(n), f"{n}.jpg", date, caption, "0"])


def listing(count, *rows):
    return "\n".join([f"COUNT{US}{count}", *rows]) + "\n"


def test_parse_items_accepts_correct_listing():
    items = fab_photos.parse_items(listing(2, row(1, "fine"), row(2)))
    assert [i.id for i in items] == [pid(1), pid(2)] and items[0].caption == "fine"
    assert fab_photos.parse_items(listing(0)) == []


def test_parse_items_rejects_forged_row():
    # header says one item; its caption survived a CRLF and carried a fully valid second row
    text = listing(1, US.join([pid(1), "1.jpg", "2026-12-01T10:00:00", "cap", "0"]), row(3))
    with pytest.raises(fab_db.FabDbError) as exc:
        fab_photos.parse_items(text)
    assert "cap" not in str(exc.value) and pid(3) not in str(exc.value)


def test_parse_items_rejects_bad_listings():
    for text in ("", listing(1, row(1))[len(f"COUNT{US}1\n"):], listing(2, row(1)),
                 listing(1, row(1), row(2)), listing(2, row(1), row(1)),
                 listing(1, US.join(["not-an-id", "c.jpg", "2026-12-01T10:00:00", "", "0"])),
                 listing(1, US.join([pid(3), "d.jpg", "yesterday", "", "0"])),
                 f"COUNT{US}x\n", listing(1, row(1)) + "junk\n"):
        with pytest.raises(fab_db.FabDbError) as exc:
            fab_photos.parse_items(text)
        assert "junk" not in str(exc.value)


def test_photos_ids_reject_trailing_newline(capsys, fake):
    fake(album=[item(1, "a")])
    code, _, _ = run(capsys, *import_args(pid(1) + "\n"))
    assert code == 2
    with pytest.raises(FabError):
        fab_photos.OsascriptPhotos().export_one(pid(1) + "\n", Path("/nonexistent"))
    assert fab_photos.parse_ids(pid(1) + "\n" + pid(2)) == [pid(1), pid(2)]
    assert not fab_photos.PHOTOS_ID_RE.fullmatch(pid(1) + "\n")
    assert not fab_photos.PHOTOS_ID_RE.fullmatch(pid(1).replace("001", "\u0661\u0662\u0663"))
    assert not fab.PHOTOS_ID_RE.fullmatch(pid(1) + "\n")


def test_applescript_clean_is_delimiter_based():
    assert "characters of t" not in fab_photos.ALBUM_ITEMS and "id of c" not in fab_photos.ALBUM_ITEMS
    assert "text item delimiters" in fab_photos._HANDLERS and "grapheme" in fab_photos._HANDLERS.lower()
    for script in (fab_photos.ALBUM_ITEMS, fab_photos.SELECTION):
        assert "COUNT" in script


def test_gallery_failure_keeps_earlier_stamps_and_rerun_resumes(capsys, fake):
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    ws = fab_db.workspace()
    for n, view in enumerate(("front", "back", "right")):
        (ws / f"f{n}.jpg").write_bytes(b"x%d" % n)
        ok(capsys, "asset", "add", "--design", DID, "--kind", "final_photo", "--path", f"f{n}.jpg",
           "--view", view)
    photos = fake(fail_call=2)
    code, _, err = run(capsys, "gallery", "export", DID)
    assert code == 1
    stamps = [a["gallery_at"] for a in assets()]
    assert stamps[0] and not stamps[1] and not stamps[2]
    photos.fail_call = None
    out = ok(capsys, "gallery", "export", DID)
    assert out["imported"] == 2
    assert [c["files"][0].name for c in photos.imported[2:]] == ["f1.jpg", "f2.jpg"]
    assert all(a["gallery_at"] for a in assets())


def test_import_script_skips_duplicate_check_and_handles_empty():
    script = fab_photos.IMPORT_TO_ALBUM
    assert "skip check duplicates true" in script and "skip check duplicates false" not in script
    assert "fab-import-empty" in script


def test_import_empty_result_is_reported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(fab_photos.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="execution error: fab-import-empty (-2700)"))
    with pytest.raises(fab_db.FabDbError, match="a.jpg"):
        fab_photos.OsascriptPhotos().import_to_album("A", [Path("/tmp/a.jpg")], [["k"]], ["d"])


def test_export_one_rejects_non_jpeg_and_cleans_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    content = {"b": b"\xff\xd8\xffok"}

    def fake_run(cmd, **kw):
        (Path(cmd[3]) / "a.jpg").write_bytes(content["b"])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(fab_photos.subprocess, "run", fake_run)
    dest = tmp_path / "dest"
    dest.mkdir()
    stale = dest / ".fab-export-old"
    stale.mkdir()
    (stale / "x").write_bytes(b"x")
    keep = dest / "other"
    keep.mkdir()
    photos = fab_photos.OsascriptPhotos()
    got = photos.export_one(pid(1), dest)
    assert got is not None and got.parent.name.startswith(".fab-export-") and not stale.exists()
    assert keep.exists()
    content["b"] = b"GIF89a"
    assert photos.export_one(pid(1), dest) is None
    content["b"] = b""
    assert photos.export_one(pid(1), dest) is None
    assert [p.name for p in dest.iterdir()] == ["other"]


def test_video_extensions_cover_common_formats():
    for ext in (".3gp", ".mpg", ".mpeg", ".mts", ".m2ts", ".webm"):
        assert f'"{ext}"' in fab_photos._HANDLERS


def test_export_one_failure_continues(capsys, fake):
    photos = fake(album=[item(1, "a"), item(2, "b"), item(3, "c")], zero={pid(1)}, many={pid(2)})
    out = ok(capsys, *import_args(pid(1), pid(2), pid(3)))
    assert {f["id"] for f in out["failed"]} == {pid(1), pid(2)}
    assert [w["photos_id"] for w in out["written"]] == [pid(3)]
    assert photos.exports == [pid(1), pid(2), pid(3)]


def test_export_one_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    names = {"n": []}

    def fake_run(cmd, **kw):
        for name in names["n"]:
            (Path(cmd[3]) / name).write_bytes(b"\xff\xd8\xffx")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(fab_photos.subprocess, "run", fake_run)
    dest = tmp_path / "dest"
    dest.mkdir()
    photos = fab_photos.OsascriptPhotos()
    names["n"] = ["a.jpg"]
    one = photos.export_one(pid(1), dest)
    assert one is not None and one.read_bytes() == b"\xff\xd8\xffx" and one.parent.parent == dest
    names["n"] = ["a.jpg", "a.mov"]
    assert photos.export_one(pid(1), dest) is None
    names["n"] = []
    assert photos.export_one(pid(1), dest) is None
    assert list(dest.iterdir()) == []  # each call clears earlier export dirs


def test_selection_export_failure_continues(capsys, fake):
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    fake(selection=[item(1), item(2), item(3)], zero={pid(2)})
    out = ok(capsys, "photos", "selection", "--design", DID, "--kind", "final_photo")
    assert [f["id"] for f in out["failed"]] == [pid(2)]
    rows = assets()
    assert [r["photos_id"] for r in rows] == [pid(1), pid(3)]
    assert all(r["view"] == "none" and r["kind"] == "final_photo" for r in rows)
    assert rows[0]["path"] == f"previews/{DID}/{DID}-final_photo-1.jpg"
    assert rows[1]["path"] == f"previews/{DID}/{DID}-final_photo-2.jpg"


def test_videos_skipped(capsys, fake):
    fake(album=[item(1, "a"), item(2, "b", filename="clip.MOV", video=True)])
    scan = ok(capsys, "ideas", "scan")
    assert [i["id"] for g in scan["groups"] for i in g["items"]] == [pid(1)]
    assert [s["id"] for s in scan["skipped"]] == [pid(2)]
    out = ok(capsys, *import_args(pid(1), pid(2)))
    assert len(out["written"]) == 1 and [s["id"] for s in out["skipped"]] == [pid(2)]


def test_ideas_scan_drops_registered_and_numbers(capsys, fake):
    fake(album=[item(1, "a", "2026-12-01T10:00:00"), item(2, "b", "2026-12-02T10:00:00")])
    ok(capsys, *import_args(pid(1)))
    scan = ok(capsys, "ideas", "scan")
    assert [g["n"] for g in scan["groups"]] == [1]
    assert scan["groups"][0]["title"] == "b"
    assert set(scan["groups"][0]["items"][0]) == {"id", "filename", "date", "caption"}


def test_ideas_import_title_from_caption_not_argv(capsys, fake):
    caption = "Bob's $(touch pwned) dragon"
    fake(album=[item(1, "", "2026-12-01T09:00:00"), item(2, caption, "2026-12-01T10:00:00")])
    code, _, err = run(capsys, *import_args(pid(1), pid(2)), "--title", "x")
    assert code == 2
    ok(capsys, *import_args(pid(1), pid(2)))
    assert design_row()["title"] == caption


def test_ideas_import_title_falls_back_to_slug(capsys, fake):
    fake(album=[item(1, "")])
    ok(capsys, *import_args(pid(1)))
    assert design_row()["title"] == "monkey-bamboo"


def test_ideas_import_rejects_bad_ids_and_unknown_photos(capsys, fake):
    fake(album=[item(1, "a")])
    code, _, _ = run(capsys, *import_args("../etc/passwd"))
    assert code == 2
    code, _, _ = run(capsys, *import_args(pid(5)))
    assert code == 2
    assert not (fab_db.workspace() / "reference-images").exists()


def test_non_macos_raises_clear_error(capsys, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    code, _, err = run(capsys, "ideas", "scan")
    assert code == 1 and "macOS" in err


def test_permission_hint(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(fab_photos.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="execution error: Not authorized (-1743)"))
    with pytest.raises(fab_db.FabDbError, match="Automation"):
        fab_photos.OsascriptPhotos().selection()


def test_missing_album_is_bad_input(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(fab_photos.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="execution error: fab-no-album (-2700)"))
    with pytest.raises(FabError):
        fab_photos.OsascriptPhotos().album_items("Nope")


def test_export_error_for_one_photo_continues(capsys, fake):
    photos = fake(album=[item(1, "a"), item(2, "b"), item(3, "c")])
    photos.raises = {pid(2): fab_db.FabDbError("osascript exit 1: boom")}
    out = ok(capsys, *import_args(pid(1), pid(2), pid(3)))
    assert [f["id"] for f in out["failed"]] == [pid(2)]
    assert [w["photos_id"] for w in out["written"]] == [pid(1), pid(3)]
    assert [r["photos_id"] for r in assets()] == [pid(1), pid(3)]


def test_selection_os_error_for_one_photo_continues(capsys, fake):
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    photos = fake(selection=[item(1), item(2), item(3)])
    photos.raises = {pid(2): OSError("disk full")}
    out = ok(capsys, "photos", "selection", "--design", DID, "--kind", "final_photo")
    assert [f["id"] for f in out["failed"]] == [pid(2)]
    assert [r["photos_id"] for r in assets()] == [pid(1), pid(3)]


def test_permission_denial_still_stops_the_run(capsys, fake):
    photos = fake(album=[item(1, "a"), item(2, "b"), item(3, "c")])
    photos.raises = {pid(2): fab_db.FabDbError(
        f"osascript exit 1: Not authorized (-1743); {fab_photos.PERMISSION_HINT}")}
    code, _, err = run(capsys, *import_args(pid(1), pid(2), pid(3)))
    assert code == 1 and "Automation" in err
    assert photos.exports == [pid(1), pid(2)]


def test_import_script_metadata_errors_do_not_lose_the_id():
    script = fab_photos.IMPORT_TO_ALBUM
    assert "try\n      set keywords of m to kwList\n    end try" in script
    assert "try\n      set description of m to descText\n    end try" in script
    assert script.index("end try") < script.index("return id of m")

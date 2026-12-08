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
    def __init__(self, album=(), selection=(), zero=(), many=()):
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
        if id in self.zero or id in self.many:
            return None
        tmp = Path(tempfile.mkdtemp(dir=dest))
        out = tmp / "evil.JPG"
        out.write_bytes(id.encode())
        return out

    def ensure_album(self, album):
        self.ensured.append(album)

    def album_ids(self, album):
        return set(self.in_gallery)

    def import_to_album(self, album, files, keywords, descriptions):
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
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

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
    photos = fake()
    first = ok(capsys, "gallery", "export", DID)
    assert first["imported"] == 3
    second = ok(capsys, "gallery", "export", DID)
    assert second["imported"] == 0
    assert len(photos.imported) == 1
    call = photos.imported[0]
    assert call["album"] == "3D Print Gallery" and photos.ensured[0] == "3D Print Gallery"
    assert call["keywords"] == [[DID, "final_photo", "front"], [DID, "final_photo", "back"],
                                [DID, "final_photo", "right"]]
    assert call["descriptions"][0] == "Dragon: final_photo front"
    assert all(a["gallery_at"] for a in assets())


def test_gallery_export_skips_ids_already_in_album(capsys, fake):
    ok(capsys, "design", "add", "--id", DID, "--title", "Dragon", "--kind", "toy")
    (fab_db.workspace() / "a.jpg").write_bytes(b"a")
    ok(capsys, "asset", "add", "--design", DID, "--kind", "idea_photo", "--path", "a.jpg",
       "--photos-id", pid(7))
    photos = fake()
    photos.in_gallery = {pid(7)}
    out = ok(capsys, "gallery", "export", DID)
    assert out["imported"] == 0 and photos.imported == []


def test_export_names_are_generated(capsys, fake):
    fake(album=[item(1, "Monkey", filename="../../evil.jpg")])
    out = ok(capsys, *import_args(pid(1)))
    assert out["written"][0]["path"] == f"reference-images/{DID}/{DID}-idea_photo-1.jpg"
    folder = fab_db.workspace() / "reference-images" / DID
    assert [p.name for p in folder.iterdir()] == [f"{DID}-idea_photo-1.jpg"]


def test_parsed_output_rejects_forged_rows(capsys):
    good = US.join([pid(1), "a.jpg", "2026-12-01T10:00:00", "fine", "0"])
    forged = US.join([pid(2), "b.jpg", "2026-12-01T10:00:00", "cap\n" + "FAKE-ID" + US + "x", "0"])
    bad_id = US.join(["not-an-id", "c.jpg", "2026-12-01T10:00:00", "", "0"])
    bad_date = US.join([pid(3), "d.jpg", "yesterday", "", "0"])
    items = fab_photos.parse_items("\n".join([good, forged, bad_id, bad_date]))
    assert [i.id for i in items] == [pid(1)]
    assert items[0].caption == "fine" and items[0].is_video is False
    assert "dropped" in capsys.readouterr().err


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
            (Path(cmd[3]) / name).write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(fab_photos.subprocess, "run", fake_run)
    dest = tmp_path / "dest"
    dest.mkdir()
    photos = fab_photos.OsascriptPhotos()
    names["n"] = ["a.jpg"]
    one = photos.export_one(pid(1), dest)
    assert one is not None and one.read_bytes() == b"x" and one.parent.parent == dest
    names["n"] = ["a.jpg", "a.mov"]
    assert photos.export_one(pid(1), dest) is None
    names["n"] = []
    assert photos.export_one(pid(1), dest) is None
    assert [p for p in dest.iterdir()] == [one.parent]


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

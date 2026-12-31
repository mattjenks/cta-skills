import json
import sqlite3
import zipfile
from datetime import date, timedelta

import pytest

import fab
import fab_db

DID = "2026-12-01-widget"
TODAY = date.today().isoformat()


def run(capsys, *argv):
    code = fab.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def add_design(capsys, design_id=DID):
    return run(capsys, "design", "add", "--id", design_id, "--title", "Widget", "--kind", "toy")


def note(err):
    lines = [json.loads(x) for x in err.splitlines() if x.startswith('{"backup"')]
    return lines[0]["backup"] if lines else None


def use_bk(tmp_path, monkeypatch):
    bk = tmp_path / "bk"
    monkeypatch.setenv("CTA_FABRICATION_BACKUP_DIR", str(bk))
    return bk


def write_config(tmp_path, monkeypatch, text):
    cfg = tmp_path / "config.toml"
    cfg.write_text(text)
    monkeypatch.setenv("CTA_CONFIG", str(cfg))


def test_write_makes_dated_copy(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    code, _, err = add_design(capsys)
    assert code == 0
    copy = bk / f"fab-{TODAY}.zip"
    assert copy.is_file()
    assert note(err) == str(copy)
    assert copy.stat().st_mode & 0o777 == 0o600
    with zipfile.ZipFile(copy) as zf:
        zf.extract("fab.db", tmp_path / "restored")
    conn = sqlite3.connect(tmp_path / "restored" / "fab.db")
    try:
        assert [r[0] for r in conn.execute("SELECT design_id FROM design")] == [DID]
    finally:
        conn.close()


def test_read_makes_no_copy(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    assert run(capsys, "init")[0] == 0
    assert not bk.exists()
    for argv in (("design", "list"), ("recall",), ("feedback", "--since", "2026-01-01")):
        code, _, err = run(capsys, *argv)
        assert code == 0, err
    assert not bk.exists()


def test_failed_command_makes_no_copy(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    assert add_design(capsys)[0] == 0
    for path in bk.iterdir():
        path.unlink()
    code, _, _ = add_design(capsys)
    assert code == 2
    assert list(bk.iterdir()) == []


def test_backup_failure_keeps_write(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    bk.write_text("not a folder")
    code, _, err = add_design(capsys)
    assert code == 0
    assert '"failed:' in err
    conn = fab_db.connect(readonly=True)
    try:
        assert conn.execute("SELECT design_id FROM design").fetchall()[0][0] == DID
    finally:
        conn.close()


def test_no_folder_skips(capsys):
    code, _, err = add_design(capsys)
    assert code == 0
    assert note(err) == "skipped: no backup folder configured"


def test_telemetry_folder_parent(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, f'[telemetry]\nbackup_dir = "{tmp_path}/CTA/telemetry"\n')
    code, _, err = add_design(capsys)
    assert code == 0, err
    assert (tmp_path / "CTA" / "fabrication" / f"fab-{TODAY}.zip").is_file()


def test_fabrication_backup_dir_wins(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch,
                 f'[fabrication]\nbackup_dir = "{tmp_path}/own"\n'
                 f'[telemetry]\nbackup_dir = "{tmp_path}/CTA/telemetry"\n')
    code, _, _ = add_design(capsys)
    assert code == 0
    assert (tmp_path / "own" / f"fab-{TODAY}.zip").is_file()
    assert not (tmp_path / "CTA").exists()


def test_env_wins_over_config(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    write_config(tmp_path, monkeypatch, f'[fabrication]\nbackup_dir = "{tmp_path}/own"\n')
    add_design(capsys)
    assert (bk / f"fab-{TODAY}.zip").is_file()
    assert not (tmp_path / "own").exists()


def test_relative_config_rejected(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, '[fabrication]\nbackup_dir = "relative/dir"\n')
    code, _, err = add_design(capsys)
    assert code == 0
    assert '"failed:' in err


def test_backup_is_a_zip_kept_seven_days(tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    bk.mkdir()
    day = date(2026, 12, 20)
    old, edge, recent, later = (day - timedelta(days=n) for n in (8, 7, 1, -2))
    names = [f"fab-{old}.db", f"fab-{old}.zip", f"fab-{edge}.db", f"fab-{recent}.zip",
             f"fab-{later}.zip", "fab-old.db", "fab-2026-99-99.db", f"inventory-{old}.db",
             "notes.txt"]
    for name in names:
        (bk / name).write_text("x")
    fab_db.connect().close()
    target = fab_db.backup(day=day)
    assert target == bk / f"fab-{day}.zip"
    assert sorted(p.name for p in bk.iterdir()) == sorted([*names[2:], target.name])
    with zipfile.ZipFile(target) as zf:
        assert zf.namelist() == ["fab.db"] and zf.testzip() is None
        assert zf.getinfo("fab.db").compress_type == zipfile.ZIP_DEFLATED
    assert fab_db.backup(day=day) == target  # a second run the same day replaces the zip


def test_a_failed_backup_deletes_nothing(tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    bk.mkdir()
    day = date(2026, 12, 20)
    old = bk / f"fab-{day - timedelta(days=8)}.zip"
    old.write_text("x")
    fab_db.connect().close()

    def full(src, dst):
        raise OSError("full")
    monkeypatch.setattr(fab_db.os, "replace", full)
    with pytest.raises(fab_db.FabDbError):
        fab_db.backup(day=day)
    assert old.is_file()


def test_backup_temporary_name_holds_the_process_id(tmp_path, monkeypatch):
    use_bk(tmp_path, monkeypatch)
    fab_db.connect().close()
    seen = []
    real = fab_db.os.replace

    def spy(src, dst):
        seen.append(str(src))
        real(src, dst)
    monkeypatch.setattr(fab_db.os, "replace", spy)
    fab_db.backup()
    assert f".{fab_db.os.getpid()}." in seen[0] and seen[0].endswith(".tmp")


def _assert_write_kept_with_failed_note(capsys, code, out, err):
    assert code == 0, err
    assert json.loads(out)["design"]["design_id"] == DID
    assert note(err).startswith("failed:")
    conn = fab_db.connect(readonly=True)
    try:
        assert [r[0] for r in conn.execute("SELECT design_id FROM design")] == [DID]
    finally:
        conn.close()


def test_unknown_user_telemetry_path_keeps_write(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, '[telemetry]\nbackup_dir = "~nosuchuser/CTA/telemetry"\n')
    code, out, err = add_design(capsys)
    _assert_write_kept_with_failed_note(capsys, code, out, err)


def test_nul_in_backup_path_keeps_write(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, f'[fabrication]\nbackup_dir = "{tmp_path}/bk\\u0000x"\n')
    code, out, err = add_design(capsys)
    _assert_write_kept_with_failed_note(capsys, code, out, err)


def test_unexpected_backup_error_keeps_write(capsys, monkeypatch):
    def boom():
        raise ZeroDivisionError("odd")
    monkeypatch.setattr(fab_db, "backup_dir", boom)
    code, out, err = add_design(capsys)
    _assert_write_kept_with_failed_note(capsys, code, out, err)


def test_backup_cleanup_error_does_not_replace_failure(tmp_path, monkeypatch):
    import pathlib
    bk = tmp_path / "bk"
    monkeypatch.setenv("CTA_FABRICATION_BACKUP_DIR", str(bk))
    assert fab.main(["init"]) == 0
    real = pathlib.Path.unlink

    def flaky(self, *a, **k):
        if self.name.endswith(".tmp"):
            raise PermissionError("no")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "unlink", flaky)
    monkeypatch.setattr(fab_db.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(fab_db.FabDbError):
        fab_db.backup()

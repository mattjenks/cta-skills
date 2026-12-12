import json
import sqlite3
from datetime import date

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
    copy = bk / f"fab-{TODAY}.db"
    assert copy.is_file()
    assert note(err) == str(copy)
    conn = sqlite3.connect(copy)
    try:
        assert conn.execute("SELECT design_id FROM design").fetchall() == [(DID,)]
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
    assert (tmp_path / "CTA" / "fabrication" / f"fab-{TODAY}.db").is_file()


def test_fabrication_backup_dir_wins(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch,
                 f'[fabrication]\nbackup_dir = "{tmp_path}/own"\n'
                 f'[telemetry]\nbackup_dir = "{tmp_path}/CTA/telemetry"\n')
    code, _, _ = add_design(capsys)
    assert code == 0
    assert (tmp_path / "own" / f"fab-{TODAY}.db").is_file()
    assert not (tmp_path / "CTA").exists()


def test_env_wins_over_config(capsys, tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    write_config(tmp_path, monkeypatch, f'[fabrication]\nbackup_dir = "{tmp_path}/own"\n')
    add_design(capsys)
    assert (bk / f"fab-{TODAY}.db").is_file()
    assert not (tmp_path / "own").exists()


def test_relative_config_rejected(capsys, tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, '[fabrication]\nbackup_dir = "relative/dir"\n')
    code, _, err = add_design(capsys)
    assert code == 0
    assert '"failed:' in err


def test_prune_keeps_30(tmp_path, monkeypatch):
    bk = use_bk(tmp_path, monkeypatch)
    bk.mkdir()
    for i in range(31):
        (bk / f"fab-2026-01-{i + 1:02d}.db").write_text("x")
    (bk / "notes.txt").write_text("keep")
    fab_db.connect().close()
    fab_db.backup(day=date(2026, 12, 12))
    dated = sorted(p.name for p in bk.glob("fab-*.db"))
    assert len(dated) == 30
    assert "fab-2026-01-01.db" not in dated and "fab-2026-12-12.db" in dated
    assert (bk / "notes.txt").read_text() == "keep"

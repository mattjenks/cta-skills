import json
import os
import re
import shutil
import sqlite3
import subprocess
from datetime import date, datetime
from pathlib import Path

import pytest

import backup as backup_mod
from backup import backup

DAY = date(2026, 3, 10)


def make(path, content: bytes, day: date):
    path.write_bytes(content)
    ts = datetime(day.year, day.month, day.day, 12).timestamp()
    os.utime(path, (ts, ts))
    return path


@pytest.fixture
def dirs(tmp_path):
    src = tmp_path / "archive"
    dest = tmp_path / "backup"
    src.mkdir()
    return src, dest


def test_copies_day_and_backfills(dirs):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"old", date(2026, 3, 8))
    make(src / "otel-20260310T010000.jsonl", b"today", DAY)
    make(src / "otel-20260311T010000.jsonl", b"future", date(2026, 3, 11))
    assert backup(src, dest, DAY) == 2
    assert (dest / "otel-20260308T010000.jsonl").read_bytes() == b"old"
    assert (dest / "otel-20260310T010000.jsonl").read_bytes() == b"today"
    assert not (dest / "otel-20260311T010000.jsonl").exists()


def test_skips_already_copied(dirs):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"old", date(2026, 3, 8))
    assert backup(src, dest, DAY) == 1
    assert backup(src, dest, DAY) == 0


def test_no_files_returns_zero_and_exits_0(dirs, capsys, monkeypatch):
    src, dest = dirs
    assert backup(src, dest, DAY) == 0
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    assert backup_mod.main(["--day", "2026-03-10"]) == 0
    assert "nothing to back up" in capsys.readouterr().out


def test_checksum_mismatch_raises(dirs, monkeypatch):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"0123456789", date(2026, 3, 8))
    real = shutil.copy2

    def truncating(s, d, **kw):
        real(s, d, **kw)
        with open(d, "r+b") as fh:
            fh.truncate(4)
        return d

    monkeypatch.setattr(backup_mod.shutil, "copy2", truncating)
    with pytest.raises(backup_mod.BackupError):
        backup(src, dest, DAY)
    assert [p.name for p in dest.iterdir()] == []  # no partial file left
    assert (src / "otel-20260308T010000.jsonl").read_bytes() == b"0123456789"


def test_live_snapshot_dated_and_replaced(dirs):
    src, dest = dirs
    live = make(src / "otel.jsonl", b"v1\n", DAY)
    assert backup(src, dest, DAY) == 1
    snap = dest / "otel-live-2026-03-10.jsonl"
    assert snap.read_bytes() == b"v1\n"
    live.write_bytes(b"v2-longer\n")
    assert backup(src, dest, DAY) == 1  # same day re-run replaces the snapshot
    assert snap.read_bytes() == b"v2-longer\n"
    assert live.read_bytes() == b"v2-longer\n"  # source untouched
    assert backup(src, dest, date(2026, 3, 11)) == 1
    assert (dest / "otel-live-2026-03-11.jsonl").exists() and snap.exists()


def test_cli_without_backup_dir_exits_1(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "none.toml"))
    assert backup_mod.main([]) == 1
    assert "backup_dir not configured" in capsys.readouterr().err


def test_live_snapshot_tolerates_append_during_copy(dirs, monkeypatch):
    src, dest = dirs
    live = make(src / "otel.jsonl", b'{"a":1}\n{"b":2}\n', DAY)
    real = shutil.copy2

    def copy_then_append(s, d, **kw):
        real(s, d, **kw)
        with open(s, "ab") as fh:  # collector keeps writing, mid-line
            fh.write(b'{"c":3}\n{"d":')

    monkeypatch.setattr(backup_mod.shutil, "copy2", copy_then_append)
    assert backup(src, dest, DAY) == 1
    snap = (dest / "otel-live-2026-03-10.jsonl").read_bytes()
    assert snap == b'{"a":1}\n{"b":2}\n'
    assert live.read_bytes().endswith(b'{"d":')


def test_live_snapshot_trims_partial_trailing_line(dirs):
    src, dest = dirs
    make(src / "otel.jsonl", b'{"a":1}\n{"b"', DAY)
    backup(src, dest, DAY)
    assert (dest / "otel-live-2026-03-10.jsonl").read_bytes() == b'{"a":1}\n'


@pytest.fixture(autouse=True)
def isolated_reports(monkeypatch, tmp_path):
    """Never reach the real local reports folder: point it at an empty tmp path."""
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: tmp_path / "no-local-reports")


@pytest.fixture(autouse=True)
def not_macos(monkeypatch):
    """No real notification from any test unless it opts in with a fake runner."""
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Linux")


@pytest.fixture(autouse=True)
def isolated_inventory(monkeypatch, tmp_path):
    """Never reach the real inventory: point it at an empty tmp folder."""
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(tmp_path / "no-local-research"))
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(tmp_path / "no-local-inventory"))
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(tmp_path / "no-local-fabrication"))
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "no-local-logistics"))
    monkeypatch.setenv("CTA_ORDERS_DIR", str(tmp_path / "no-local-orders"))
    monkeypatch.setattr(backup_mod, "RETRY_SECONDS", 0)
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "no-config.toml"))


class FakeRun:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))


def test_failure_notifies_on_macos(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "none.toml"))
    run = FakeRun()
    assert backup_mod.main([], run=run) == 1
    assert len(run.calls) == 1
    cmd, kw = run.calls[0]
    assert cmd[:2] == ["osascript", "-e"]
    assert "CTA telemetry backup failed: backup_dir not configured" in cmd[2]
    assert kw["stdout"] == subprocess.DEVNULL and kw["stderr"] == subprocess.DEVNULL


def test_copy_failure_notifies_with_reason(dirs, monkeypatch):
    src, dest = dirs
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise backup_mod.BackupError("checksum mismatch copying x")

    monkeypatch.setattr(backup_mod, "backup", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert "CTA telemetry backup failed: checksum mismatch copying x" in run.calls[0][0][2]


def test_failure_off_macos_does_not_notify(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "none.toml"))
    run = FakeRun()
    assert backup_mod.main([], run=run) == 1
    assert run.calls == []


def test_success_does_not_notify(dirs, monkeypatch):
    src, dest = dirs
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []


def test_config_notes_go_to_stderr(monkeypatch, tmp_path, capsys):
    bad = tmp_path / "config.toml"
    bad.write_text("this is = = not toml\n", encoding="utf-8")
    monkeypatch.setenv("CTA_CONFIG", str(bad))
    assert backup_mod.main([], run=FakeRun()) == 1
    err = capsys.readouterr().err
    assert "config unreadable" in err
    assert "backup_dir not configured" in err


def test_prunes_live_snapshots_keeping_newest_seven(dirs):
    src, dest = dirs
    dest.mkdir()
    for d in range(1, 10):  # 2026-03-01 .. 2026-03-09
        (dest / f"otel-live-2026-03-{d:02d}.jsonl").write_bytes(b"x\n")
    rotated = dest / "otel-20260301T010000.jsonl"
    rotated.write_bytes(b"rotated\n")
    other = dest / "notes.txt"
    other.write_bytes(b"keep\n")
    make(src / "otel.jsonl", b"live\n", DAY)
    backup(src, dest, DAY)
    lives = sorted(p.name for p in dest.glob("otel-live-*.jsonl"))
    assert lives == [f"otel-live-2026-03-{d:02d}.jsonl" for d in range(4, 11)]
    assert rotated.exists() and other.exists()


def test_failed_run_does_not_prune(dirs, monkeypatch):
    src, dest = dirs
    dest.mkdir()
    for d in range(1, 10):
        (dest / f"otel-live-2026-03-{d:02d}.jsonl").write_bytes(b"x\n")
    make(src / "otel.jsonl", b"live\n", DAY)
    monkeypatch.setattr(backup_mod.shutil, "copy2", lambda s, d, **kw: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        backup(src, dest, DAY)
    assert len(list(dest.glob("otel-live-*.jsonl"))) == 9


def test_unexpected_error_notifies(monkeypatch):
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")

    def broken():
        raise RuntimeError("config loader exploded")

    monkeypatch.setattr(backup_mod, "configured_dest", broken)
    run = FakeRun()
    assert backup_mod.main([], run=run) == 1
    assert "CTA telemetry backup failed: RuntimeError: config loader exploded" in run.calls[0][0][2]


# ---- learn reports backup ----

KINDS = ("json", "md", "html", "delivery.json")


def make_reports(src, dates, index=None):
    src.mkdir(parents=True, exist_ok=True)
    for d in dates:
        for kind in KINDS:
            (src / f"{d}.{kind}").write_text(f"{d} {kind}", encoding="utf-8")
    (src / "index.json").write_text(
        json.dumps([{"date": d} for d in dates] if index is None else index), encoding="utf-8")


def names(path):
    return sorted(p.name for p in path.iterdir())


def test_reports_backup_keeps_newest_five(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    dates = [f"2026-01-{d:02d}" for d in range(1, 8)]
    make_reports(src, dates)
    n = backup_mod.backup_reports(src, dest)
    assert n == 5 * 4 + 1
    expected = sorted([f"{d}.{k}" for d in dates[2:] for k in KINDS] + ["index.json"])
    assert names(dest) == expected
    assert (dest / "2026-01-07.md").read_text() == "2026-01-07 md"
    assert backup_mod.backup_reports(src, dest) == 0  # same size and hash: skipped


def test_reports_backup_prunes_older_dates_at_dest(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    local = ["2026-02-01", "2026-02-08", "2026-02-15", "2026-02-22", "2026-03-01"]
    make_reports(src, local)
    dest.mkdir()
    for k in KINDS:
        (dest / f"2025-12-01.{k}").write_text("old")
    (dest / "notes.txt").write_text("keep")
    backup_mod.backup_reports(src, dest)
    assert names(dest) == sorted([f"{d}.{k}" for d in local for k in KINDS]
                                 + ["index.json", "notes.txt"])


def test_reports_backup_keeps_older_backups_when_local_has_fewer_than_keep(tmp_path):
    """A reset local folder (new Mac, changed reports_dir) must not wipe the iCloud history."""
    src, dest = tmp_path / "reports", tmp_path / "out"
    make_reports(src, ["2026-03-01"])
    dest.mkdir()
    older = ["2026-01-04", "2026-01-11", "2026-01-18", "2026-01-25"]
    for d in older:
        for k in KINDS:
            (dest / f"{d}.{k}").write_text("old")
    backup_mod.backup_reports(src, dest)
    assert names(dest) == sorted([f"{d}.{k}" for d in older + ["2026-03-01"] for k in KINDS]
                                 + ["index.json"])


def test_reports_backup_never_prunes_newer_dates_than_kept(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    local = ["2026-02-01", "2026-02-08", "2026-02-15", "2026-02-22", "2026-03-01"]
    make_reports(src, local)
    dest.mkdir()
    (dest / "2026-04-05.md").write_text("newer than anything local")
    backup_mod.backup_reports(src, dest)
    assert (dest / "2026-04-05.md").exists()


def test_reports_backup_with_fewer_than_five(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    make_reports(src, ["2026-02-01", "2026-02-08"])
    (src / "2026-02-15.delivery.json").write_text("orphan")
    (src / "index.json").write_text(
        json.dumps([{"date": d} for d in ("2026-02-01", "2026-02-08", "2026-02-15")]))
    assert backup_mod.backup_reports(src, dest) == 2 * 4 + 1
    assert not (dest / "2026-02-15.delivery.json").exists()


def test_reports_backup_missing_source_is_success(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    assert backup_mod.backup_reports(tmp_path / "absent", tmp_path / "out") == 0
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []


def test_reports_failure_does_not_stop_telemetry(dirs, monkeypatch):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"old", date(2026, 3, 8))
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("icloud offline")

    monkeypatch.setattr(backup_mod, "backup_reports", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert (dest / "otel-20260308T010000.jsonl").read_bytes() == b"old"
    assert len(run.calls) == 1
    assert "reports" in run.calls[0][0][2] and "icloud offline" in run.calls[0][0][2]


def test_both_failures_in_one_notification(dirs, monkeypatch):
    src, dest = dirs
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("nope")

    monkeypatch.setattr(backup_mod, "backup", lambda *a, **kw: (_ for _ in ()).throw(backup_mod.BackupError("tele bad")))
    monkeypatch.setattr(backup_mod, "backup_reports", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert len(run.calls) == 1
    assert "tele bad" in run.calls[0][0][2] and "reports" in run.calls[0][0][2]


def test_reports_dest_is_sibling_of_backup_dir(dirs, monkeypatch, tmp_path):
    src, _ = dirs
    local = tmp_path / "local" / "reports"
    make_reports(local, ["2026-02-01"])
    backup_dir = tmp_path / "CTA" / "telemetry"
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: local)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: backup_dir)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert (tmp_path / "CTA" / "learn" / "reports" / "2026-02-01.json").exists()
    assert (tmp_path / "CTA" / "learn" / "reports" / "index.json").exists()


def test_reports_backup_skips_bad_index_dates(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    make_reports(src, ["2026-02-01"], index=[
        {"date": "../x"}, {"date": "2026-13-01"}, {"date": 5}, {"date": "2026-02-01\n"},
        {"date": "2026-02-01"}])
    (tmp_path / "x.json").write_text("outside")
    backup_mod.backup_reports(src, dest)
    assert names(dest) == sorted([f"2026-02-01.{k}" for k in KINDS] + ["index.json"])
    assert names(tmp_path) == ["out", "reports", "x.json"]


def test_reports_backup_skips_symlinks(tmp_path):
    src, dest = tmp_path / "reports", tmp_path / "out"
    make_reports(src, ["2026-02-01"])
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (src / "2026-02-01.md").unlink()
    (src / "2026-02-01.md").symlink_to(secret)
    backup_mod.backup_reports(src, dest)
    assert not (dest / "2026-02-01.md").exists()
    assert (dest / "2026-02-01.json").exists() and (dest / "2026-02-01.html").exists()


def test_local_reports_dir_follows_config(monkeypatch, tmp_path):
    cfg = tmp_path / "c.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    cfg.write_text(f'[learn]\nreports_dir = "{tmp_path}/mine"\n')
    monkeypatch.undo()  # drop the autouse stubs; env is re-set below
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert backup_mod.local_reports_dir() == tmp_path / "mine" / "reports"
    for bad in ('"rel/x"', '"~/../x"', "5"):
        cfg.write_text(f"[learn]\nreports_dir = {bad}\n")
        assert backup_mod.local_reports_dir() == backup_mod.DEFAULT_REPORTS_DIR / "reports"


@pytest.mark.parametrize("bad_index", ["not json", "[]", '{"date": "2026-02-01"}', '[{"date": "../x"}]'])
def test_reports_backup_keeps_dest_when_index_unreadable(tmp_path, bad_index):
    src, dest = tmp_path / "reports", tmp_path / "out"
    make_reports(dest, ["2026-01-05"])  # a prior good backup, with its index
    before = {p.name: p.read_text() for p in dest.iterdir()}
    src.mkdir()
    (src / "index.json").write_text(bad_index, encoding="utf-8")
    (src / "2026-02-01.json").write_text("plain, not in the index")
    assert backup_mod.backup_reports(src, dest) == 0
    assert {p.name: p.read_text() for p in dest.iterdir()} == before


# ---- decision log backup ----


def test_decisions_copied(tmp_path):
    src, dest = tmp_path / "decisions.jsonl", tmp_path / "out" / "decisions.jsonl"
    src.write_text('{"a":1}\n{"b":2}\n')
    assert backup_mod.backup_decisions(src, dest) == 1
    assert dest.read_text() == '{"a":1}\n{"b":2}\n'
    assert backup_mod.backup_decisions(src, dest) == 0  # unchanged: skipped


def test_decisions_grown_local_replaces_backup(tmp_path):
    src, dest = tmp_path / "decisions.jsonl", tmp_path / "decisions-backup.jsonl"
    dest.write_text('{"a":1}\n')
    src.write_text('{"a":1}\n{"b":2}\n')
    assert backup_mod.backup_decisions(src, dest) == 1
    assert dest.read_text() == '{"a":1}\n{"b":2}\n'


def test_decisions_missing_local_leaves_backup(tmp_path):
    dest = tmp_path / "decisions.jsonl"
    dest.write_text("kept\n")
    assert backup_mod.backup_decisions(tmp_path / "absent.jsonl", dest) == 0
    assert dest.read_text() == "kept\n"


def test_decisions_symlink_not_copied(tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_text("x\n")
    link = tmp_path / "decisions.jsonl"
    link.symlink_to(real)
    dest = tmp_path / "out" / "decisions.jsonl"
    assert backup_mod.backup_decisions(link, dest) == 0
    assert not dest.exists()


def test_decisions_shorter_local_does_not_overwrite(tmp_path):
    src, dest = tmp_path / "decisions.jsonl", tmp_path / "backup.jsonl"
    full = "".join(f'{{"n":{i}}}\n' for i in range(5))
    dest.write_text(full)
    src.write_text('{"n":0}\n{"n":1}\n')
    assert backup_mod.backup_decisions(src, dest) == 0
    assert dest.read_text() == full


def test_decisions_failure_does_not_stop_telemetry_copy(dirs, monkeypatch):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"old", date(2026, 3, 8))
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("icloud offline")

    monkeypatch.setattr(backup_mod, "backup_decisions", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert (dest / "otel-20260308T010000.jsonl").read_bytes() == b"old"
    assert len(run.calls) == 1
    assert "decision" in run.calls[0][0][2] and "icloud offline" in run.calls[0][0][2]


def test_decisions_dest_is_in_learn_folder_beside_backup_dir(dirs, monkeypatch, tmp_path):
    src, _ = dirs
    local = tmp_path / "local" / "reports"
    local.mkdir(parents=True)
    (tmp_path / "local" / "verdicts.jsonl").write_text('{"a":1}\n')
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: local)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert (tmp_path / "CTA" / "learn" / "verdicts.jsonl").read_text() == '{"a":1}\n'


def test_shorter_local_decision_log_is_reported_and_backup_kept(dirs, monkeypatch, tmp_path, capsys):
    src, _ = dirs
    local = tmp_path / "local" / "reports"
    local.mkdir(parents=True)
    (tmp_path / "local" / "verdicts.jsonl").write_text('{"n":0}\n')
    kept = tmp_path / "CTA" / "learn" / "verdicts.jsonl"
    kept.parent.mkdir(parents=True)
    full = "".join(f'{{"n":{i}}}\n' for i in range(5))
    kept.write_text(full)
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: local)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert kept.read_text() == full
    reason = "local decision log is shorter than the backup; restore it"
    assert reason in capsys.readouterr().err
    assert reason in run.calls[0][0][2]


def make_inv_db(path, rows=3):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"r{i}",) for i in range(rows)])
    conn.commit()
    conn.close()
    return path


def test_inv_backup_copies_and_verifies(tmp_path):
    src = make_inv_db(tmp_path / "inventory.db")
    dest = tmp_path / "inventory"
    assert backup_mod.backup_inventory(src, dest, DAY) is True
    out = dest / "inventory-2026-03-10.db"
    conn = sqlite3.connect(out)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 3
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()
    assert [p.name for p in dest.iterdir()] == ["inventory-2026-03-10.db"]
    assert backup_mod.backup_inventory(src, dest, DAY) is True  # same day replaces


def test_inv_backup_missing_db_is_silent(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    assert backup_mod.backup_inventory(tmp_path / "none.db", tmp_path / "inventory", DAY) is False
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []
    assert not (tmp_path / "inventory").exists()


def test_inv_backup_during_write(tmp_path):
    """Committed rows sit only in the -wal file, so a plain copy of inventory.db would miss them."""
    src = make_inv_db(tmp_path / "inventory.db")
    writer = sqlite3.connect(src, isolation_level=None)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("INSERT INTO t (v) VALUES ('in-wal-1')")
    writer.execute("INSERT INTO t (v) VALUES ('in-wal-2')")
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO t (v) VALUES ('uncommitted')")
    dest = tmp_path / "inventory"
    try:
        assert (tmp_path / "inventory.db-wal").stat().st_size > 0
        plain = tmp_path / "plain.db"
        shutil.copy2(src, plain)  # what a file copy would capture: the main file alone
        conn = sqlite3.connect(plain)
        assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 3
        conn.close()
        assert backup_mod.backup_inventory(src, dest, DAY) is True
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    conn = sqlite3.connect(dest / "inventory-2026-03-10.db")
    assert sorted(r[0] for r in conn.execute("SELECT v FROM t")) == ["in-wal-1", "in-wal-2", "r0", "r1", "r2"]
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_inv_backup_end_to_end_path(dirs, monkeypatch, tmp_path):
    """main() finds the database from CTA_INVENTORY_DIR and writes it beside backup_dir, not inside it."""
    src, _ = dirs
    inv_dir = tmp_path / "inv-local"
    inv_dir.mkdir()
    make_inv_db(inv_dir / "inventory.db", rows=4)
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(inv_dir))
    backup_dir = tmp_path / "CTA" / "telemetry"
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: backup_dir)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []
    out = backup_dir.parent / "inventory" / "inventory-2026-03-10.db"
    assert out.is_file()
    conn = sqlite3.connect(out)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 4
    conn.close()
    assert not (backup_dir / "inventory").exists()


def test_inv_backup_corrupt_fails_and_keeps_old(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    inv_dir = tmp_path / "inv-local"
    inv_dir.mkdir()
    (inv_dir / "inventory.db").write_bytes(b"not a database " * 500)
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(inv_dir))
    out = tmp_path / "inventory"
    out.mkdir()
    old = []
    for i in range(30):
        p = out / f"inventory-2026-02-{i + 1:02d}.db"
        p.write_bytes(b"old")
        old.append(p)
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    reason = backup_mod._run_backup(DAY)
    assert reason and "inventory" in reason
    assert all(p.exists() for p in old)
    assert not (out / "inventory-2026-03-10.db").exists()
    assert not list(out.glob(".*tmp"))
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert len(run.calls) == 1 and "inventory" in run.calls[0][0][2]


def test_inv_backup_keeps_newest_30(tmp_path):
    src = make_inv_db(tmp_path / "inventory.db")
    dest = tmp_path / "inventory"
    dest.mkdir()
    (dest / "inventory-old.db").write_bytes(b"stray")
    for i in range(35):
        (dest / f"inventory-2026-01-{i + 1:02d}.db" if i < 31 else dest / f"inventory-2026-02-{i - 30:02d}.db").write_bytes(b"x")
    assert backup_mod.backup_inventory(src, dest, DAY) is True
    dated = sorted(p.name for p in dest.iterdir() if p.name != "inventory-old.db")
    assert len(dated) == 30
    assert dated[-1] == "inventory-2026-03-10.db"
    assert "inventory-2026-01-01.db" not in dated
    assert (dest / "inventory-old.db").exists()


def test_inv_failure_does_not_stop_telemetry(dirs, monkeypatch):
    src, dest = dirs
    make(src / "otel-20260308T010000.jsonl", b"old", date(2026, 3, 8))
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("icloud offline")

    monkeypatch.setattr(backup_mod, "backup_inventory", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert (dest / "otel-20260308T010000.jsonl").read_bytes() == b"old"
    assert len(run.calls) == 1
    assert "inventory" in run.calls[0][0][2] and "icloud offline" in run.calls[0][0][2]


def test_local_inventory_db_follows_rules(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(tmp_path / "env"))
    assert backup_mod.local_inventory_db() == tmp_path / "env" / "inventory.db"
    monkeypatch.delenv("CTA_INVENTORY_DIR")
    cfg = tmp_path / "c.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    cfg.write_text(f'[inventory]\ndir = "{tmp_path}/cfg"\n')
    assert backup_mod.local_inventory_db() == tmp_path / "cfg" / "inventory.db"
    cfg.write_text('[inventory]\ndir = "rel/../x"\n')
    assert backup_mod.local_inventory_db() == backup_mod.Path.home() / ".local/share/cta/inventory/inventory.db"


def test_old_named_decision_log_is_backed_up_as_verdicts(dirs, monkeypatch, tmp_path):
    src, _ = dirs
    local = tmp_path / "local" / "reports"
    local.mkdir(parents=True)
    (tmp_path / "local" / "decisions.jsonl").write_text('{"old":1}\n')
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: local)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert (tmp_path / "CTA" / "learn" / "verdicts.jsonl").read_text() == '{"old":1}\n'


# ---- fabrication database backup ----


def test_fabrication_db_backed_up_and_pruned(dirs, monkeypatch, tmp_path, capsys):
    src, _ = dirs
    fab_local = tmp_path / "fab-local"
    fab_local.mkdir()
    make_inv_db(fab_local / "fab.db", rows=2)
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(fab_local))
    backup_dir = tmp_path / "CTA" / "telemetry"
    out = tmp_path / "CTA" / "fabrication"
    out.mkdir(parents=True)
    for i in range(30):  # 30 older copies; today's makes 31, so the oldest goes
        (out / f"fab-2026-01-{i + 1:02d}.db").write_bytes(b"x")
    (out / "inventory-2026-01-01.db").write_bytes(b"inventory copy")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: backup_dir)
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the fabrication database" in capsys.readouterr().out
    names_out = sorted(p.name for p in out.iterdir())
    assert "fab-2026-01-01.db" not in names_out
    assert "fab-2026-03-10.db" in names_out
    assert len([n for n in names_out if n.startswith("fab-")]) == 30
    assert (out / "inventory-2026-01-01.db").read_bytes() == b"inventory copy"
    conn = sqlite3.connect(out / "fab-2026-03-10.db")
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 2
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_missing_fabrication_db_skipped(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(tmp_path / "absent"))
    assert backup_mod.backup_sqlite(tmp_path / "absent" / "fab.db", tmp_path / "fabrication",
                                    "fab", DAY, 30) is False
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []
    assert not (tmp_path / "fabrication").exists()


def test_local_fabrication_db_follows_rules(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(tmp_path / "env"))
    assert backup_mod.local_fabrication_db() == tmp_path / "env" / "fab.db"
    monkeypatch.delenv("CTA_FABRICATION_DIR")
    cfg = tmp_path / "c.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    cfg.write_text(f'[fabrication]\ndir = "{tmp_path}/cfg"\n')
    assert backup_mod.local_fabrication_db() == tmp_path / "cfg" / "fab.db"
    cfg.write_text('[fabrication]\ndir = "rel/../x"\n')
    with pytest.raises(backup_mod.BackupError):
        backup_mod.local_fabrication_db()


# ---- logistics and Grafana databases, and the every-database guard ----


def test_logistics_db_backed_up_and_pruned(dirs, monkeypatch, tmp_path, capsys):
    local = tmp_path / "logi-local"
    local.mkdir()
    make_inv_db(local / "logistics.db", rows=3)
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(local))
    out = tmp_path / "CTA" / "logistics"
    out.mkdir(parents=True)
    for i in range(30):
        (out / f"logistics-2026-01-{i + 1:02d}.db").write_bytes(b"x")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the logistics database" in capsys.readouterr().out
    names = sorted(p.name for p in out.iterdir())
    assert "logistics-2026-01-01.db" not in names and "logistics-2026-03-10.db" in names
    assert len(names) == 30
    conn = sqlite3.connect(out / "logistics-2026-03-10.db")
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 3
    conn.close()


def test_local_logistics_db_follows_rules(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "env"))
    assert backup_mod.local_logistics_db() == tmp_path / "env" / "logistics.db"
    monkeypatch.delenv("CTA_LOGISTICS_DIR")
    cfg = tmp_path / "c.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    cfg.write_text(f'[logistics]\ndir = "{tmp_path}/cfg"\n')
    assert backup_mod.local_logistics_db() == tmp_path / "cfg" / "logistics.db"
    cfg.write_text('[logistics]\ndir = "rel/../x"\n')
    with pytest.raises(backup_mod.BackupError):
        backup_mod.local_logistics_db()


def test_research_db_backed_up(dirs, monkeypatch, tmp_path, capsys):
    local = tmp_path / "research-local"
    local.mkdir()
    make_inv_db(local / "research.db", rows=2)
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(local))
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the research database" in capsys.readouterr().out
    assert (tmp_path / "CTA" / "research" / "research-2026-03-10.db").is_file()


def test_grafana_db_backed_up(dirs, monkeypatch, tmp_path, capsys):
    archive = tmp_path / "data" / "archive"
    archive.mkdir(parents=True)
    (tmp_path / "data" / "grafana").mkdir()
    make_inv_db(tmp_path / "data" / "grafana" / "grafana.db", rows=1)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", archive)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the grafana database" in capsys.readouterr().out
    assert (tmp_path / "CTA" / "grafana" / "grafana-2026-03-10.db").is_file()


def test_a_failed_database_never_stops_the_others(dirs, monkeypatch, tmp_path):
    local = tmp_path / "logi-local"
    local.mkdir()
    make_inv_db(local / "logistics.db", rows=1)
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(local))
    bad = tmp_path / "fab-local"
    bad.mkdir()
    (bad / "fab.db").write_bytes(b"not a database" * 100)
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(bad))
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 1
    assert (tmp_path / "CTA" / "logistics" / "logistics-2026-03-10.db").is_file()


def test_every_plugin_database_is_backed_up():
    """A plugin that opens a SQLite database must be listed in DATABASES, or this fails."""
    root = Path(backup_mod.__file__).resolve().parent.parent
    pattern = re.compile(r"""["']([\w-]+)\.(?:db|sqlite3?)["']""")
    found = set()
    for scripts in (root / "plugins").glob("*/scripts"):
        for script in scripts.rglob("*.py"):
            found |= {f"{m}" for m in pattern.findall(script.read_text())}
    assert {"fab", "inventory", "logistics"} <= found, "the scan no longer finds the known databases"
    listed = {Path(str(locate())).stem for _, _, _, locate in backup_mod.DATABASES}
    assert found <= listed, f"not backed up: {sorted(found - listed)}"


def test_backup_copies_are_private(tmp_path):
    make_inv_db(tmp_path / "src.db", rows=1)
    assert backup_mod.backup_sqlite(tmp_path / "src.db", tmp_path / "out", "x", DAY, 30)
    mode = (tmp_path / "out" / f"x-{DAY.isoformat()}.db").stat().st_mode & 0o777
    assert mode == 0o600


def test_a_failed_copy_is_retried_once(monkeypatch, tmp_path):
    make_inv_db(tmp_path / "src.db", rows=1)
    real = backup_mod.backup_sqlite
    calls = []

    def flaky(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise backup_mod.BackupError("database is locked")
        return real(*args, **kw)

    monkeypatch.setattr(backup_mod, "backup_sqlite", flaky)
    assert backup_mod.backup_with_retry(tmp_path / "src.db", tmp_path / "out", "x", DAY, 30)
    assert len(calls) == 2


def test_misconfigured_plugin_dir_fails_instead_of_default(dirs, monkeypatch, tmp_path):
    monkeypatch.delenv("CTA_LOGISTICS_DIR")
    cfg = tmp_path / "c.toml"
    cfg.write_text('[logistics]\ndir = "relative/path"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    with pytest.raises(backup_mod.BackupError, match="logistics"):
        backup_mod.local_logistics_db()
    cfg.write_text('[logistics]\ndir = "~nosuchuser-cta/x"\n')
    with pytest.raises(backup_mod.BackupError, match="logistics"):
        backup_mod.local_logistics_db()
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 1

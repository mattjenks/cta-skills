import json
import os
import re
import shutil
import sqlite3
import subprocess
import zipfile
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


def rotated(d: str) -> str:
    return f"otel-{d}T01-00-00.000.jsonl"


def names(path):
    return sorted(p.name for p in path.iterdir())


def unzipped(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def opened(path, member, tmp_path):
    """The database held in a backup zip, extracted and opened."""
    with zipfile.ZipFile(path) as z:
        return sqlite3.connect(z.extract(member, tmp_path / "unzipped"))


@pytest.fixture
def dirs(tmp_path):
    src = tmp_path / "archive"
    dest = tmp_path / "backup"
    src.mkdir()
    return src, dest


def test_copies_day_and_backfills(dirs):
    src, dest = dirs
    make(src / rotated("2026-03-08"), b"old", date(2026, 3, 8))
    make(src / rotated("2026-03-10"), b"today", DAY)
    make(src / rotated("2026-03-11"), b"future", date(2026, 3, 11))
    assert backup(src, dest, DAY) == 2
    assert unzipped(dest / f"{rotated('2026-03-08')}.zip") == {rotated("2026-03-08"): b"old"}
    assert unzipped(dest / f"{rotated('2026-03-10')}.zip") == {rotated("2026-03-10"): b"today"}
    assert names(dest) == [f"{rotated(d)}.zip" for d in ("2026-03-08", "2026-03-10")]


def test_skips_already_copied(dirs):
    src, dest = dirs
    make(src / rotated("2026-03-08"), b"old", date(2026, 3, 8))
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
    make(src / "otel.jsonl", b"012345678\n", DAY)
    real = shutil.copy2

    def corrupting(s, d, **kw):
        real(s, d, **kw)
        with open(d, "r+b") as fh:
            fh.write(b"XXXX")
        return d

    monkeypatch.setattr(backup_mod.shutil, "copy2", corrupting)
    with pytest.raises(backup_mod.BackupError):
        backup(src, dest, DAY)
    assert not dest.exists()  # nothing was written
    assert (src / "otel.jsonl").read_bytes() == b"012345678\n"


def test_a_zip_that_fails_its_check_replaces_nothing(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"new")
    target = tmp_path / "out.zip"
    target.write_bytes(b"earlier")
    monkeypatch.setattr(backup_mod.zipfile.ZipFile, "testzip", lambda self: "a")
    with pytest.raises(backup_mod.BackupError):
        backup_mod.write_zip(target, [(tmp_path / "a", "a")])
    assert target.read_bytes() == b"earlier"
    assert names(tmp_path) == ["a", "out.zip"]


def test_zip_takes_a_file_dated_before_1980(tmp_path):
    src = make(tmp_path / "a", b"x", date(1975, 1, 1))
    backup_mod.write_zip(tmp_path / "a.zip", [(src, "a")])
    with zipfile.ZipFile(tmp_path / "a.zip") as z:
        assert z.getinfo("a").compress_type == zipfile.ZIP_DEFLATED


def test_live_snapshot_dated_and_replaced(dirs):
    src, dest = dirs
    live = make(src / "otel.jsonl", b"v1\n", DAY)
    assert backup(src, dest, DAY) == 1
    snap = dest / "otel-live-2026-03-10.jsonl.zip"
    assert unzipped(snap) == {"otel-live-2026-03-10.jsonl": b"v1\n"}
    live.write_bytes(b"v2-longer\n")
    assert backup(src, dest, DAY) == 1  # same day re-run replaces the snapshot
    assert unzipped(snap) == {"otel-live-2026-03-10.jsonl": b"v2-longer\n"}
    assert live.read_bytes() == b"v2-longer\n"  # source untouched
    assert backup(src, dest, date(2026, 3, 11)) == 1
    assert (dest / "otel-live-2026-03-11.jsonl.zip").exists() and snap.exists()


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
    snap = unzipped(dest / "otel-live-2026-03-10.jsonl.zip")
    assert snap == {"otel-live-2026-03-10.jsonl": b'{"a":1}\n{"b":2}\n'}
    assert live.read_bytes().endswith(b'{"d":')


def test_live_snapshot_zip_ends_on_a_whole_line(dirs):
    src, dest = dirs
    make(src / "otel.jsonl", b'{"a":1}\n{"b"', DAY)
    backup(src, dest, DAY)
    snap = unzipped(dest / "otel-live-2026-03-10.jsonl.zip")
    assert snap == {"otel-live-2026-03-10.jsonl": b'{"a":1}\n'}


def test_live_file_without_a_whole_line_deletes_nothing(dirs):
    src, dest = dirs
    dest.mkdir()
    old = ["otel-live-2026-02-01.jsonl", "otel-live-2026-02-02.jsonl.zip"]
    for n in old:
        (dest / n).write_bytes(b"x\n")
    make(src / "otel.jsonl", b'{"a"', DAY)
    assert backup(src, dest, DAY) == 0
    assert names(dest) == old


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
    assert ("CTA telemetry backup failed: telemetry backup failed: BackupError: "
            "checksum mismatch copying x") in run.calls[0][0][2]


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


def test_prunes_telemetry_copies_older_than_seven_days(dirs):
    src, dest = dirs
    dest.mkdir()
    old = ["otel-live-2026-03-01.jsonl", "otel-live-2026-03-02.jsonl.zip",
           rotated("2026-03-01"), rotated("2026-03-02") + ".zip"]
    kept = ["otel-live-2026-03-03.jsonl", "otel-live-2026-03-04.jsonl.zip",
            rotated("2026-03-03"), rotated("2026-03-08") + ".zip",
            "notes.txt", "otel-20260101T010000.jsonl", "otel-live-2026-13-01.jsonl"]
    for n in old + kept:
        (dest / n).write_bytes(b"x\n")
    make(src / "otel.jsonl", b"live\n", DAY)
    make(src / rotated("2026-03-09"), b"x\n", date(2026, 3, 9))
    backup(src, dest, DAY)
    assert names(dest) == sorted(kept + ["otel-live-2026-03-10.jsonl.zip",
                                         rotated("2026-03-09") + ".zip"])


def test_old_local_archive_file_is_not_copied_then_deleted(dirs, monkeypatch):
    src, dest = dirs
    make(src / rotated("2026-03-01"), b"old", date(2026, 3, 9))  # the name carries the date
    written = []
    real = backup_mod.write_zip
    monkeypatch.setattr(backup_mod, "write_zip", lambda t, m: (written.append(t), real(t, m)))
    assert backup(src, dest, DAY) == 0
    assert written == []


def test_existing_plain_copy_is_not_zipped_again(dirs):
    src, dest = dirs
    dest.mkdir()
    name = rotated("2026-03-08")
    make(src / name, b"same", date(2026, 3, 8))
    (dest / name).write_bytes(b"same")
    assert backup(src, dest, DAY) == 0
    assert names(dest) == [name]


def test_rotated_copies_stay_when_no_rotated_file_was_copied(dirs):
    src, dest = dirs
    dest.mkdir()
    old = [rotated("2026-02-01") + ".zip", rotated("2026-02-02") + ".zip"]
    for n in old:
        (dest / n).write_bytes(b"x")
    make(src / "otel.jsonl", b"live\n", DAY)
    backup(src, dest, DAY)
    assert set(old) <= set(names(dest))


def test_failed_run_does_not_prune(dirs, monkeypatch):
    src, dest = dirs
    dest.mkdir()
    old = [f"otel-live-2026-02-{d:02d}.jsonl" for d in range(1, 10)]
    old += [rotated(f"2026-02-{d:02d}") for d in range(1, 10)]
    for n in old:
        (dest / n).write_bytes(b"x\n")
    make(src / "otel.jsonl", b"live\n", DAY)
    make(src / rotated("2026-03-09"), b"x\n", date(2026, 3, 9))

    def full(*a, **kw):
        raise OSError("disk")

    monkeypatch.setattr(backup_mod, "write_zip", full)
    with pytest.raises(OSError):
        backup(src, dest, DAY)
    assert names(dest) == sorted(old)


def test_an_unexpected_telemetry_error_never_stops_the_databases(dirs, monkeypatch, tmp_path, capsys):
    src, dest = dirs
    make(src / rotated("2026-03-08"), b"old", date(2026, 3, 8))
    local = tmp_path / "research-local"
    local.mkdir()
    make_inv_db(local / "research.db", rows=1)
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(local))
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    real = backup_mod.write_zip

    def broken_for_telemetry(target, members):
        if target.name.startswith("otel-"):
            raise zipfile.BadZipFile("bad telemetry zip")
        real(target, members)

    monkeypatch.setattr(backup_mod, "write_zip", broken_for_telemetry)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 1
    assert (tmp_path / "research" / "research-2026-03-10.zip").is_file()
    assert "bad telemetry zip" in capsys.readouterr().err


def test_unexpected_error_notifies(monkeypatch):
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")

    def broken():
        raise RuntimeError("config loader exploded")

    monkeypatch.setattr(backup_mod, "configured_dest", broken)
    run = FakeRun()
    assert backup_mod.main([], run=run) == 1
    assert "CTA telemetry backup failed: RuntimeError: config loader exploded" in run.calls[0][0][2]


# ---- learn backup ----

KINDS = ("json", "md", "html", "delivery.json")


def make_reports(src, dates, index=None):
    src.mkdir(parents=True, exist_ok=True)
    for d in dates:
        for kind in KINDS:
            (src / f"{d}.{kind}").write_text(f"{d} {kind}", encoding="utf-8")
    (src / "index.json").write_text(
        json.dumps([{"date": d} for d in dates] if index is None else index), encoding="utf-8")


def members(dates):
    return sorted([f"reports/{d}.{k}" for d in dates for k in KINDS] + ["reports/index.json"])


@pytest.fixture
def learn(tmp_path):
    """(local reports folder, local verdict log, learn backup folder)."""
    (tmp_path / "local").mkdir()
    return (tmp_path / "local" / "reports", tmp_path / "local" / "verdicts.jsonl",
            tmp_path / "CTA" / "learn")


def run_main(monkeypatch, tmp_path, day=DAY):
    """main() over the `learn` fixture's folders. Returns (exit code, notifications)."""
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: tmp_path / "local" / "reports")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", tmp_path / "no-archive")
    run = FakeRun()
    code = backup_mod.main(["--day", day.isoformat()], run=run)
    return code, [c[0][2] for c in run.calls]


def old_learn_zips(dest, log=b'{"n":0}\n'):
    dest.mkdir(parents=True, exist_ok=True)
    for d in ("2026-02-01", "2026-02-02"):
        with zipfile.ZipFile(dest / f"learn-{d}.zip", "w") as z:
            z.writestr("reports/2026-02-01.json", "old")
            if log is not None:
                z.writestr("verdicts.jsonl", log)
    return contents(dest)


def contents(path):
    return {p.name: p.read_bytes() for p in path.iterdir() if p.is_file()}


def test_learn_zip_holds_every_report_and_the_log(learn):
    reports, log, dest = learn
    dates = [f"2026-01-{d:02d}" for d in range(1, 8)]
    make_reports(reports, dates)
    log.write_bytes(b'{"a":1}\n')
    out = backup_mod.backup_learn(reports, log, dest, DAY)
    assert out == dest / "learn-2026-03-10.zip"
    assert sorted(unzipped(out)) == members(dates) + ["verdicts.jsonl"]
    assert unzipped(out)["verdicts.jsonl"] == b'{"a":1}\n'
    assert out.stat().st_mode & 0o777 == 0o600
    assert names(dest) == [out.name]


def test_old_learn_copies_go_after_tonights_zip(learn):
    reports, log, dest = learn
    make_reports(reports, ["2026-03-01"])
    log.write_bytes(b'{"n":0}\n')
    old_learn_zips(dest)
    (dest / "verdicts.jsonl").write_bytes(b'{"n":0}\n')
    (dest / "notes.txt").write_text("keep")
    backup_mod.backup_learn(reports, log, dest, DAY)
    assert names(dest) == ["learn-2026-03-10.zip", "notes.txt", "verdicts.jsonl"]


def test_shorter_verdict_log_stops_the_learn_zip(learn, monkeypatch, tmp_path, capsys):
    reports, log, dest = learn
    make_reports(reports, ["2026-03-01"])
    log.write_bytes(b'{"n":0}\n')
    before = old_learn_zips(dest, log=b'{"n":0}\n{"n":1}\n')
    code, notes = run_main(monkeypatch, tmp_path)
    reason = "local decision log is missing or shorter than the backup; restore it"
    assert code == 1 and reason in notes[0]
    assert reason in capsys.readouterr().err
    assert contents(dest) == before


def test_verdict_log_is_compared_with_the_old_plain_copy(learn):
    reports, log, dest = learn
    make_reports(reports, ["2026-03-01"])
    log.write_bytes(b'{"n":0}\n')
    dest.mkdir(parents=True)
    (dest / "verdicts.jsonl").write_bytes(b'{"n":0}\n{"n":1}\n')
    with pytest.raises(backup_mod.BackupError, match="decision log"):
        backup_mod.backup_learn(reports, log, dest, DAY)
    assert names(dest) == ["verdicts.jsonl"]


def test_reports_are_compared_with_the_old_plain_copy(learn):
    reports, log, dest = learn
    log.write_bytes(b'{"n":0}\n')
    make_reports(dest / "reports", ["2026-02-01"])
    with pytest.raises(backup_mod.BackupError, match="learn report"):
        backup_mod.backup_learn(reports, log, dest, DAY)
    assert names(dest) == ["reports"]


def test_empty_reports_and_no_log_writes_no_zip(learn, monkeypatch, tmp_path):
    reports, log, dest = learn
    reports.mkdir()
    assert run_main(monkeypatch, tmp_path) == (0, [])
    assert not dest.exists()


def test_missing_log_never_replaces_a_backed_up_log(learn, monkeypatch, tmp_path):
    reports, log, dest = learn
    make_reports(reports, ["2026-03-01"])
    before = old_learn_zips(dest)
    for day in (DAY, date(2026, 3, 11)):
        code, notes = run_main(monkeypatch, tmp_path, day)
        assert code == 1 and "decision log" in notes[0]
        assert contents(dest) == before


@pytest.mark.parametrize("bad_index", ["not json", "[]", '{"date": "2026-02-01"}', '[{"date": "../x"}]'])
def test_unreadable_index_never_replaces_backed_up_reports(learn, monkeypatch, tmp_path, bad_index):
    reports, log, dest = learn
    reports.mkdir()
    (reports / "index.json").write_text(bad_index, encoding="utf-8")
    (reports / "2026-02-01.json").write_text("plain, not in the index")
    log.write_bytes(b'{"n":0}\n')
    before = old_learn_zips(dest)
    for day in (DAY, date(2026, 3, 11)):
        code, notes = run_main(monkeypatch, tmp_path, day)
        assert code == 1 and "learn report" in notes[0]
        assert contents(dest) == before


@pytest.mark.parametrize("has_reports", [True, False])
def test_new_mac_with_only_reports_or_only_a_log_succeeds(learn, monkeypatch, tmp_path, has_reports):
    reports, log, dest = learn
    if has_reports:
        make_reports(reports, ["2026-03-01"])
    else:
        log.write_bytes(b'{"n":0}\n')
    assert run_main(monkeypatch, tmp_path) == (0, [])
    want = members(["2026-03-01"]) if has_reports else ["verdicts.jsonl"]
    assert sorted(unzipped(dest / "learn-2026-03-10.zip")) == want


def test_unreadable_last_learn_zip_deletes_nothing(learn):
    reports, log, dest = learn
    make_reports(reports, ["2026-03-01"])
    old_learn_zips(dest, log=None)
    (dest / "learn-2026-02-03.zip").write_bytes(b"not a zip")
    before = contents(dest)
    with pytest.raises(backup_mod.BackupError, match="cannot read"):
        backup_mod.backup_learn(reports, log, dest, DAY)
    assert contents(dest) == before


def test_learn_zip_skips_bad_index_dates_and_symlinks(learn, tmp_path):
    reports, log, dest = learn
    make_reports(reports, ["2026-02-01"], index=[
        {"date": "../x"}, {"date": "2026-13-01"}, {"date": 5}, {"date": "2026-02-01\n"},
        {"date": "2026-02-01"}, {"date": "2026-02-15"}])
    (reports / "2026-02-15.delivery.json").write_text("orphan")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (reports / "2026-02-01.md").unlink()
    (reports / "2026-02-01.md").symlink_to(secret)
    log.symlink_to(secret)
    out = backup_mod.backup_learn(reports, log, dest, DAY)
    assert sorted(unzipped(out)) == [m for m in members(["2026-02-01"]) if not m.endswith(".md")]


def test_learn_failure_does_not_stop_telemetry(dirs, monkeypatch):
    src, dest = dirs
    make(src / rotated("2026-03-08"), b"old", date(2026, 3, 8))
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("icloud offline")

    monkeypatch.setattr(backup_mod, "backup_learn", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert (dest / f"{rotated('2026-03-08')}.zip").is_file()
    assert len(run.calls) == 1
    assert "learn backup failed" in run.calls[0][0][2] and "icloud offline" in run.calls[0][0][2]


def test_both_failures_in_one_notification(dirs, monkeypatch):
    src, dest = dirs
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("nope")

    monkeypatch.setattr(backup_mod, "backup", lambda *a, **kw: (_ for _ in ()).throw(backup_mod.BackupError("tele bad")))
    monkeypatch.setattr(backup_mod, "backup_learn", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert len(run.calls) == 1
    assert "tele bad" in run.calls[0][0][2] and "learn" in run.calls[0][0][2]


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


def test_old_named_decision_log_is_backed_up_as_verdicts(learn, monkeypatch, tmp_path):
    _, log, dest = learn
    log.with_name("decisions.jsonl").write_bytes(b'{"old":1}\n')
    assert run_main(monkeypatch, tmp_path) == (0, [])
    assert unzipped(dest / "learn-2026-03-10.zip") == {"verdicts.jsonl": b'{"old":1}\n'}


def make_inv_db(path, rows=3):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"r{i}",) for i in range(rows)])
    conn.commit()
    conn.close()
    return path


def test_database_copy_is_a_private_zip(tmp_path):
    src = make_inv_db(tmp_path / "src.db")
    dest = tmp_path / "out"
    assert backup_mod.backup_sqlite(src, dest, "x", DAY) is True
    out = dest / "x-2026-03-10.zip"
    assert names(dest) == [out.name]  # no .db and no temporary file left
    assert list(unzipped(out)) == ["x.db"]
    assert out.stat().st_mode & 0o777 == 0o600
    conn = opened(out, "x.db", tmp_path)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 3
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_same_day_run_replaces_the_zip(tmp_path):
    src = make_inv_db(tmp_path / "src.db", rows=1)
    dest = tmp_path / "out"
    dest.mkdir()
    week_old = dest / "x-2026-03-03.db"  # exactly KEEP_DAYS before DAY
    week_old.write_bytes(b"x")
    backup_mod.backup_sqlite(src, dest, "x", DAY)
    assert week_old.exists()
    conn = sqlite3.connect(src)
    conn.execute("INSERT INTO t (v) VALUES ('more')")
    conn.commit()
    conn.close()
    assert backup_mod.backup_sqlite(src, dest, "x", DAY) is True
    assert names(dest) == [week_old.name, "x-2026-03-10.zip"]
    conn = opened(dest / "x-2026-03-10.zip", "x.db", tmp_path)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 2
    conn.close()


def test_copies_older_than_seven_days_go(tmp_path):
    src = make_inv_db(tmp_path / "src.db")
    dest = tmp_path / "out"
    dest.mkdir()
    for n in ("x-2026-03-02.db", "x-2026-03-03.db", "x-2026-03-09.zip", "x-old.db", "y-2026-01-01.db"):
        (dest / n).write_bytes(b"x")
    assert backup_mod.backup_sqlite(src, dest, "x", DAY) is True
    assert names(dest) == ["x-2026-03-03.db", "x-2026-03-09.zip", "x-2026-03-10.zip",
                           "x-old.db", "y-2026-01-01.db"]


def test_a_failed_copy_deletes_nothing(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    local = tmp_path / "inv-local"
    local.mkdir()
    (local / "inventory.db").write_bytes(b"not a database " * 500)
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(local))
    out = tmp_path / "inventory"
    out.mkdir()
    old = [f"inventory-2026-01-{i + 1:02d}.db" for i in range(30)]
    for n in old:
        (out / n).write_bytes(b"old")
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert names(out) == old  # no new copy, no temporary file, nothing gone
    assert len(run.calls) == 1 and "inventory" in run.calls[0][0][2]


def test_the_newest_copy_stays_however_old(tmp_path):
    only = tmp_path / "only"
    only.write_bytes(b"x")
    for replaced in (False, True):
        backup_mod.prune([(date(2026, 1, 9), only)], DAY, replaced=replaced)
        assert only.exists()


def test_replaced_copies_count_from_the_newer_one(tmp_path):
    def copies(*days):
        out = []
        for d in days:
            (tmp_path / d.isoformat()).write_bytes(b"x")
            out.append((d, tmp_path / d.isoformat()))
        return out

    old, recent = date(2026, 1, 9), date(2026, 3, 7)  # 60 and 3 days before DAY
    backup_mod.prune(copies(old, recent), DAY, replaced=True)
    assert names(tmp_path) == ["2026-01-09", "2026-03-07"]
    backup_mod.prune(copies(old, recent), DAY)
    assert names(tmp_path) == ["2026-03-07"]
    # replaced more than seven days ago: it goes; a copy dated after the day stays
    backup_mod.prune(copies(old, date(2026, 3, 2), date(2026, 3, 7), date(2026, 3, 20)),
                     DAY, replaced=True)
    assert names(tmp_path) == ["2026-03-02", "2026-03-07", "2026-03-20"]


def test_inv_backup_missing_db_is_silent(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    out = tmp_path / "inventory"
    out.mkdir()
    old = ["inventory-2026-01-01.db", "inventory-2026-01-02.zip"]
    for n in old:
        (out / n).write_bytes(b"x")
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 0
    assert run.calls == []
    assert names(out) == old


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
        assert backup_mod.backup_sqlite(src, dest, "inventory", DAY) is True
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    conn = opened(dest / "inventory-2026-03-10.zip", "inventory.db", tmp_path)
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
    out = backup_dir.parent / "inventory" / "inventory-2026-03-10.zip"
    conn = opened(out, "inventory.db", tmp_path)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 4
    conn.close()
    assert not (backup_dir / "inventory").exists()


def test_inv_failure_does_not_stop_telemetry(dirs, monkeypatch):
    src, dest = dirs
    make(src / rotated("2026-03-08"), b"old", date(2026, 3, 8))
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def boom(*a, **kw):
        raise OSError("icloud offline")

    monkeypatch.setattr(backup_mod, "backup_sqlite", boom)
    run = FakeRun()
    assert backup_mod.main(["--day", "2026-03-10"], run=run) == 1
    assert (dest / f"{rotated('2026-03-08')}.zip").is_file()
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


# ---- fabrication database backup ----


def test_fabrication_db_backed_up_and_pruned(dirs, monkeypatch, tmp_path, capsys):
    fab_local = tmp_path / "fab-local"
    fab_local.mkdir()
    make_inv_db(fab_local / "fab.db", rows=2)
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(fab_local))
    backup_dir = tmp_path / "CTA" / "telemetry"
    out = tmp_path / "CTA" / "fabrication"
    out.mkdir(parents=True)
    (out / "fab-2026-01-01.db").write_bytes(b"x")
    (out / "inventory-2026-01-01.db").write_bytes(b"inventory copy")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: backup_dir)
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the fabrication database" in capsys.readouterr().out
    assert names(out) == ["fab-2026-03-10.zip", "inventory-2026-01-01.db"]
    conn = opened(out / "fab-2026-03-10.zip", "fab.db", tmp_path)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 2
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_missing_fabrication_db_skipped(dirs, monkeypatch, tmp_path):
    src, dest = dirs
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(tmp_path / "absent"))
    assert backup_mod.backup_sqlite(tmp_path / "absent" / "fab.db", tmp_path / "fabrication",
                                    "fab", DAY) is False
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
    (out / "logistics-2026-01-01.db").write_bytes(b"x")
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", dirs[0])
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the logistics database" in capsys.readouterr().out
    assert names(out) == ["logistics-2026-03-10.zip"]
    conn = opened(out / "logistics-2026-03-10.zip", "logistics.db", tmp_path)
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
    assert (tmp_path / "CTA" / "research" / "research-2026-03-10.zip").is_file()


def test_grafana_db_backed_up(dirs, monkeypatch, tmp_path, capsys):
    archive = tmp_path / "data" / "archive"
    archive.mkdir(parents=True)
    (tmp_path / "data" / "grafana").mkdir()
    make_inv_db(tmp_path / "data" / "grafana" / "grafana.db", rows=1)
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", archive)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 0
    assert "backed up the grafana database" in capsys.readouterr().out
    assert (tmp_path / "CTA" / "grafana" / "grafana-2026-03-10.zip").is_file()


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
    assert (tmp_path / "CTA" / "logistics" / "logistics-2026-03-10.zip").is_file()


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
    assert backup_mod.backup_with_retry(tmp_path / "src.db", tmp_path / "out", "x", DAY)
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


def test_an_error_with_no_message_still_fails_the_run(dirs, monkeypatch, tmp_path, capsys):
    src, dest = dirs
    local = tmp_path / "research-local"
    local.mkdir()
    make_inv_db(local / "research.db", rows=1)
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(local))
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: dest)
    monkeypatch.setattr(backup_mod, "ARCHIVE", src)

    def short_data(*a, **kw):
        raise EOFError()

    monkeypatch.setattr(backup_mod, "backup", short_data)
    assert backup_mod.main(["--day", "2026-03-10"], run=FakeRun()) == 1
    assert (tmp_path / "research" / "research-2026-03-10.zip").is_file()
    assert "telemetry backup failed: EOFError" in capsys.readouterr().err

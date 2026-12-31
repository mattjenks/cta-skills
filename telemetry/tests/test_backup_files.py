import json
import os
import shutil
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

import backup as backup_mod

DAY = date(2026, 3, 10)
OWL = "2026-12-01-owl"
LAMP = "2026-12-01-owl-lamp"


def put(root, rel, content=b"x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def rels(root, groups):
    return {g: sorted(p.relative_to(root).as_posix() for p in files)
            for g, files in groups.items()}


def test_no_test_can_reach_the_real_folders(tmp_path):
    assert backup_mod.local_workspace().is_relative_to(tmp_path)
    assert backup_mod.local_orders_db().is_relative_to(tmp_path)
    assert Path(os.environ["CTA_STATE_DIR"]).is_relative_to(tmp_path)


def test_listing_a_folder_outside_the_test_folder_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("CTA_FABRICATION_WORKSPACE", str(tmp_path.parent / "outside"))
    with pytest.raises(AssertionError, match="outside the test folder"):
        backup_mod.group_files(backup_mod.local_workspace())


def test_workspace_follows_the_fabrication_rules(monkeypatch, tmp_path):
    monkeypatch.delenv("CTA_FABRICATION_WORKSPACE")
    cfg = tmp_path / "c.toml"
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    assert backup_mod.local_workspace() == Path.home() / "ai-3d-printing"
    cfg.write_text(f'[fabrication]\nworkspace = "{tmp_path}/shop"\n')
    assert backup_mod.local_workspace() == tmp_path / "shop"
    cfg.write_text('[fabrication]\nworkspace = "relative/shop"\n')
    with pytest.raises(backup_mod.BackupError, match=r"\[fabrication\] workspace"):
        backup_mod.local_workspace()


def test_files_group_by_design(tmp_path):
    ws = tmp_path / "workspace"
    put(ws, f"exports/{OWL}/a.stl")
    put(ws, f"print-profiles/{OWL}_p2s.3mf")
    put(ws, f"exports/{LAMP}/shade.stl")
    put(ws, f"print-profiles/{LAMP}-v2.3mf")
    put(ws, f"print-profiles/{OWL}let.3mf")  # a letter follows: not the owl
    put(ws, "print-profiles/hook.3mf")
    put(ws, "print-profiles/2026-11-30-never-made.3mf")  # no such design folder
    assert rels(ws, backup_mod.group_files(ws)) == {
        OWL: [f"exports/{OWL}/a.stl", f"print-profiles/{OWL}_p2s.3mf"],
        LAMP: [f"exports/{LAMP}/shade.stl", f"print-profiles/{LAMP}-v2.3mf"],
        "other": ["print-profiles/2026-11-30-never-made.3mf", f"print-profiles/{OWL}let.3mf",
                  "print-profiles/hook.3mf"],
    }


def test_blend1_and_symlinks_are_skipped(tmp_path):
    ws = tmp_path / "workspace"
    put(ws, f"exports/{OWL}/a.stl")
    put(ws, f"exports/{OWL}/a.blend1")
    put(ws, f"exports/{OWL}/.DS_Store")
    outside = put(tmp_path, "outside/secret.txt")
    (ws / "exports" / OWL / "link.txt").symlink_to(outside)
    (ws / "exports" / OWL / "linked-folder").symlink_to(outside.parent)
    os.mkfifo(ws / "exports" / OWL / "pipe")  # zipping a pipe would hang the run
    assert rels(ws, backup_mod.group_files(ws)) == {OWL: [f"exports/{OWL}/a.stl"]}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
@pytest.mark.parametrize("mode", [0o000, 0o600])  # cannot list; can list but not stat
def test_a_folder_that_cannot_be_read_raises(tmp_path, mode):
    ws = tmp_path / "workspace"
    put(ws, f"exports/{OWL}/a.stl")
    locked = put(ws, f"exports/{LAMP}/b.stl").parent
    locked.chmod(mode)
    try:
        with pytest.raises(backup_mod.BackupError):
            backup_mod.group_files(ws)
    finally:
        locked.chmod(0o700)


@pytest.fixture
def shop(tmp_path):
    """(the workspace, with one owl file; the design backup folder)."""
    ws = tmp_path / "workspace"
    put(ws, f"exports/{OWL}/a.stl", b"v1")
    return ws, tmp_path / "CTA" / "designs"


def run_designs(ws, dest, day=DAY):
    return backup_mod.backup_groups("designs", backup_mod.group_files(ws), ws, dest, day)


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def unzipped(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def zip_name(group, day=DAY):
    return f"{group}-{day.isoformat()}.zip"


def change(path, content):
    path.write_bytes(content)


def test_a_design_is_zipped_privately_with_workspace_paths(shop):
    ws, dest = shop
    assert run_designs(ws, dest) == []
    assert names(dest) == [zip_name(OWL)]
    assert unzipped(dest / zip_name(OWL)) == {f"exports/{OWL}/a.stl": b"v1"}
    assert (dest / zip_name(OWL)).stat().st_mode & 0o777 == 0o600


def test_unchanged_design_is_not_zipped_again(shop):
    ws, dest = shop
    run_designs(ws, dest)
    assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
    assert names(dest) == [zip_name(OWL)]
    # however old, the only copy stays
    assert run_designs(ws, dest, DAY + timedelta(days=90)) == []
    assert names(dest) == [zip_name(OWL)]


def test_changed_design_gets_a_new_zip_and_keeps_the_old_for_seven_days(shop):
    ws, dest = shop
    run_designs(ws, dest)
    later = DAY + timedelta(days=30)  # the first zip is old, but has only now been replaced
    change(ws / "exports" / OWL / "a.stl", b"v2-longer")
    assert run_designs(ws, dest, later) == []
    assert names(dest) == [zip_name(OWL), zip_name(OWL, later)]
    run_designs(ws, dest, later + timedelta(days=7))
    assert names(dest) == [zip_name(OWL), zip_name(OWL, later)]
    run_designs(ws, dest, later + timedelta(days=8))  # unchanged and confirmed: the old one goes
    assert names(dest) == [zip_name(OWL, later)]


def test_a_new_time_alone_means_a_new_zip(shop):
    ws, dest = shop
    run_designs(ws, dest)
    source = ws / "exports" / OWL / "a.stl"
    change(source, b"v9")  # the same size as v1
    os.utime(source, ns=(10**18, 10**18))
    assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
    assert unzipped(dest / zip_name(OWL, DAY + timedelta(days=1))) == {f"exports/{OWL}/a.stl": b"v9"}


def test_a_rename_alone_means_a_new_zip(shop):
    ws, dest = shop
    run_designs(ws, dest)
    (ws / "exports" / OWL / "a.stl").rename(ws / "exports" / OWL / "b.stl")  # same size and time
    assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
    assert unzipped(dest / zip_name(OWL, DAY + timedelta(days=1))) == {f"exports/{OWL}/b.stl": b"v1"}


def test_zip_missing_at_the_destination_is_made_again(shop):
    ws, dest = shop
    run_designs(ws, dest)
    change(ws / "exports" / OWL / "a.stl", b"v2-longer")
    run_designs(ws, dest, DAY + timedelta(days=1))
    (dest / zip_name(OWL, DAY + timedelta(days=1))).unlink()  # the older, stale zip is still there
    assert run_designs(ws, dest, DAY + timedelta(days=2)) == []
    assert unzipped(dest / zip_name(OWL, DAY + timedelta(days=2))) == {
        f"exports/{OWL}/a.stl": b"v2-longer"}


def test_no_file_at_the_destination_is_opened(shop, monkeypatch):
    ws, dest = shop
    run_designs(ws, dest)
    real = backup_mod.zipfile.ZipFile

    def refusing(path, *a, **kw):
        raise AssertionError(f"opened {path}")

    monkeypatch.setattr(backup_mod.zipfile, "ZipFile", refusing)
    assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
    monkeypatch.setattr(backup_mod.zipfile, "ZipFile", real)


@pytest.mark.parametrize("how", ["grows", "same size, new time", "vanishes"])
def test_file_changed_during_the_copy_is_reported_and_retried(shop, monkeypatch, how):
    ws, dest = shop
    run_designs(ws, dest)
    good = unzipped(dest / zip_name(OWL))
    state = Path(os.environ["CTA_STATE_DIR"]) / "file-backup.json"
    source = ws / "exports" / OWL / "a.stl"
    change(source, b"v2-longer")
    before = state.read_text()
    real = backup_mod.write_zip

    def racing(target, members):
        real(target, members)
        if how == "grows":
            change(source, b"v3-longer-still")
        elif how == "vanishes":
            source.unlink()
        else:
            os.utime(source, ns=(1, 1))

    monkeypatch.setattr(backup_mod, "write_zip", racing)
    reasons = run_designs(ws, dest)  # the same day, so the good zip has the same name
    assert len(reasons) == 1 and OWL in reasons[0]
    assert names(dest) == [zip_name(OWL)]
    assert unzipped(dest / zip_name(OWL)) == good
    assert state.read_text() == before
    monkeypatch.setattr(backup_mod, "write_zip", real)
    if how != "vanishes":
        assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
        assert zip_name(OWL, DAY + timedelta(days=1)) in names(dest)


def test_one_failing_design_does_not_stop_the_others(shop, monkeypatch):
    ws, dest = shop
    put(ws, f"exports/{LAMP}/b.stl")
    dest.mkdir(parents=True)
    old = [zip_name(g, DAY - timedelta(days=d)) for g in (OWL, LAMP) for d in (40, 30)]
    for n in old:
        (dest / n).write_bytes(b"old")
    real = backup_mod.write_zip

    def broken(target, members):
        if "a.stl" in members[0][1]:
            raise OSError()  # no message of its own
        real(target, members)

    monkeypatch.setattr(backup_mod, "write_zip", broken)
    reasons = run_designs(ws, dest)
    assert len(reasons) == 1 and f"designs {OWL}" in reasons[0] and "OSError" in reasons[0]
    # the failed design loses nothing; the other one is zipped and pruned
    assert names(dest) == sorted([*old[:2], old[3], zip_name(LAMP)])


def test_a_state_file_that_cannot_be_written_is_reported(shop, tmp_path, monkeypatch):
    ws, dest = shop
    put(ws, f"exports/{LAMP}/b.stl")
    (tmp_path / "blocked").write_bytes(b"a file where the state folder should be")
    monkeypatch.setenv("CTA_STATE_DIR", str(tmp_path / "blocked"))
    reasons = run_designs(ws, dest)
    assert len(reasons) == 2
    assert names(dest) == [zip_name(OWL), zip_name(LAMP)]


@pytest.mark.parametrize("bad", [b"{not json", b"\xff\xfe", b"[1]", b'{"designs": [1]}',
                                 b'{"designs": {"2026-12-01-owl": "text"}}'])
def test_a_corrupt_state_file_means_zip_everything(shop, bad):
    ws, dest = shop
    run_designs(ws, dest)
    put(Path(os.environ["CTA_STATE_DIR"]), "file-backup.json", bad)
    assert run_designs(ws, dest, DAY + timedelta(days=1)) == []
    assert names(dest) == [zip_name(OWL), zip_name(OWL, DAY + timedelta(days=1))]
    assert run_designs(ws, dest, DAY + timedelta(days=2)) == []  # the state is good again
    assert len(names(dest)) == 2


def test_deleted_design_keeps_its_last_zip(shop):
    ws, dest = shop
    put(ws, f"exports/{LAMP}/b.stl")
    run_designs(ws, dest)
    old = [zip_name(OWL, DAY - timedelta(days=d)) for d in (40, 30)]
    for n in old:
        (dest / n).write_bytes(b"old")
    shutil.rmtree(ws / "exports" / OWL)
    for days in (1, 30):
        assert run_designs(ws, dest, DAY + timedelta(days=days)) == []
    assert names(dest) == [*old, zip_name(OWL), zip_name(LAMP)]


class FakeRun:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)


@pytest.fixture
def nightly(monkeypatch, tmp_path):
    """main() over temporary folders only. Returns a runner giving (exit code, notifications)."""
    for name in ("INVENTORY", "FABRICATION", "LOGISTICS", "RESEARCH"):
        monkeypatch.setenv(f"CTA_{name}_DIR", str(tmp_path / f"no-{name}"))
    monkeypatch.setattr(backup_mod, "configured_dest", lambda: tmp_path / "CTA" / "telemetry")
    monkeypatch.setattr(backup_mod, "ARCHIVE", tmp_path / "no-data" / "archive")
    monkeypatch.setattr(backup_mod, "local_reports_dir", lambda: tmp_path / "no-reports")
    monkeypatch.setattr(backup_mod.platform, "system", lambda: "Darwin")

    def run(day=DAY):
        fake = FakeRun()
        code = backup_mod.main(["--day", day.isoformat()], run=fake)
        return code, [c[2] for c in fake.calls]

    return run


def test_the_nightly_run_backs_up_design_files(nightly, tmp_path):
    put(tmp_path / "workspace", f"exports/{OWL}/a.stl")
    assert nightly() == (0, [])
    assert names(tmp_path / "CTA" / "designs") == [zip_name(OWL)]


def test_order_photos_are_zipped_per_order(nightly, tmp_path):
    photos = tmp_path / "orders-local" / "photos"
    put(photos, "P-1/front.jpg", b"one")
    put(photos, "P-1/detail/back.jpg", b"two")
    put(photos, "P-2/front.jpg", b"three")
    put(photos, "loose.jpg", b"four")
    assert nightly() == (0, [])
    dest = tmp_path / "CTA" / "orders" / "photos"
    assert names(dest) == [zip_name("P-1"), zip_name("P-2"), zip_name("other")]
    assert unzipped(dest / zip_name("P-1")) == {"P-1/front.jpg": b"one",
                                                "P-1/detail/back.jpg": b"two"}


def test_a_mac_that_never_had_a_workspace_is_silent(nightly, tmp_path):
    assert nightly() == (0, [])
    (tmp_path / "workspace").mkdir()
    assert nightly() == (0, [])
    assert not (tmp_path / "CTA" / "designs").exists()


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_missing_or_empty_workspace_keeps_every_zip_and_says_so(nightly, tmp_path, how):
    ws, dest = tmp_path / "workspace", tmp_path / "CTA" / "designs"
    put(ws, f"exports/{OWL}/a.stl")
    nightly()
    put(dest, zip_name(OWL, DAY - timedelta(days=30)), b"older")
    shutil.rmtree(ws)
    if how == "empty":
        (ws / "exports").mkdir(parents=True)
    kept = names(dest)
    code, notes = nightly(DAY + timedelta(days=30))
    assert code == 1 and len(notes) == 1 and "designs backup failed" in notes[0]
    assert names(dest) == kept


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_unreadable_folder_zips_and_deletes_nothing(nightly, tmp_path):
    ws, dest = tmp_path / "workspace", tmp_path / "CTA" / "designs"
    put(ws, f"exports/{OWL}/a.stl")
    locked = put(ws, f"exports/{LAMP}/b.stl").parent
    nightly()
    put(dest, zip_name(OWL, DAY - timedelta(days=30)), b"older")
    put(tmp_path / "orders-local" / "photos", "P-1/front.jpg")
    put(ws, f"exports/{OWL}/a.stl", b"changed")
    kept = names(dest)
    locked.chmod(0)
    try:
        code, notes = nightly(DAY + timedelta(days=30))
    finally:
        locked.chmod(0o700)
    assert code == 1 and "designs backup failed: BackupError" in notes[0]
    assert names(dest) == kept
    # the order photos are another kind, so they are still backed up
    assert names(tmp_path / "CTA" / "orders" / "photos") == [zip_name("P-1", DAY + timedelta(days=30))]


def test_a_workspace_that_cannot_be_located_is_reported(nightly, monkeypatch, tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[fabrication]\nworkspace = "relative"\n')
    monkeypatch.setenv("CTA_CONFIG", str(cfg))
    monkeypatch.delenv("CTA_FABRICATION_WORKSPACE")
    code, notes = nightly()
    assert code == 1 and "designs backup failed: BackupError" in notes[0]


def test_a_failed_design_fails_the_run_with_its_reason(nightly, monkeypatch, tmp_path):
    put(tmp_path / "workspace", f"exports/{OWL}/a.stl")

    def broken(target, members):
        raise OSError("disk full")

    monkeypatch.setattr(backup_mod, "write_zip", broken)
    code, notes = nightly()
    assert code == 1 and f"designs {OWL} backup failed: OSError: disk full" in notes[0]

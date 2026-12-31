#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Back up telemetry, learn files, the plugin databases, design files and order photos beside `[telemetry] backup_dir`.

Every copy is a dated zip with mode 600, built as a temporary file, checked, then renamed into
place. Sources are never modified or deleted.

- Rotated telemetry (mtime date <= day): `<backup_dir>/<name>.jsonl.zip`, written once. The date
  is the one in the name.
- Live telemetry: `<backup_dir>/otel-live-<day>.jsonl.zip`, cut at the last whole line.
- Learn: `<backup_dir>/../learn/learn-<day>.zip` holds `reports/` for every valid report date and
  `verdicts.jsonl` (`decisions.jsonl` before learn renames it). No zip is written when the local
  log is missing or shorter than the backed-up one, or the backup has reports and none are found.
- Databases: `<backup_dir>/../<folder>/<stem>-<day>.zip` holds `<stem>.db`, taken with SQLite's
  online backup and checked with `PRAGMA integrity_check`. A missing database is skipped. Every
  database the plugins open is listed in DATABASES; a test fails when one is missing.
- Design files: `<backup_dir>/../designs/<design id>-<day>.zip`, from the fabrication workspace.
  Order photos: `<backup_dir>/../orders/photos/<order>-<day>.zip`. A group is zipped only when its
  files' paths, sizes or times changed, or its last zip is gone. `file-backup.json` in the state
  folder records them.

Copies dated more than KEEP_DAYS before the day are deleted, and only after tonight's copy of the
same thing succeeded. The newest copy always stays. A design or photo zip counts its age from when a
newer one replaced it, and goes only when its group was zipped or confirmed unchanged tonight.

On any failure it exits 1 and, on macOS, raises one notification with every reason. One failed
backup never stops the others.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sqlite3
import sys
import tempfile
import time
import tomllib
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "plugins" / "core" / "hooks"
ARCHIVE = Path(os.environ.get("CTA_DATA", Path.home() / ".local/share/cta/telemetry")) / "archive"
KEEP_DAYS = 7
_ROTATED = re.compile(r"otel-(\d{4}-\d{2}-\d{2})T\d{2}-\d{2}-\d{2}\.\d{3}\.jsonl(?:\.zip)?")
_LIVE_SNAPSHOT = re.compile(r"otel-live-(\d{4}-\d{2}-\d{2})\.jsonl(?:\.zip)?")
_LEARN_ZIP = re.compile(r"learn-(\d{4}-\d{2}-\d{2})\.zip")
DEFAULT_REPORTS_DIR = Path.home() / ".local/share/cta/learn"
_REPORT_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_REPORT_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})\.(?:json|md|html|delivery\.json)")
_REPORT_KINDS = ("json", "md", "html", "delivery.json")
_DESIGN_ID = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9]+(-[a-z0-9]+)*")
DEFAULT_INVENTORY_DIR = Path.home() / ".local/share/cta/inventory"
RETRY_SECONDS = 2


class BackupError(Exception):
    pass


def sha256(path: Path, limit: int | None = None) -> str:
    """SHA-256 of the file, or of its first `limit` bytes."""
    h = hashlib.sha256()
    remaining = limit
    with open(path, "rb") as fh:
        while remaining is None or remaining > 0:
            chunk = fh.read(1 << 20 if remaining is None else min(1 << 20, remaining))
            if not chunk:
                break
            h.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    return h.hexdigest()


def _trim_partial_line(path: Path) -> None:
    """Truncate after the last newline so the file holds whole JSONL lines only."""
    data = path.read_bytes()
    keep = data.rfind(b"\n") + 1
    if keep != len(data):
        with open(path, "r+b") as fh:
            fh.truncate(keep)


def _copy_verified(src: Path, target: Path, growing: bool = False) -> None:
    """Copy via a temp file, verify, rename. `growing` tolerates appends to src (live file)."""
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        shutil.copy2(src, tmp)
        if growing:
            n = tmp.stat().st_size
            if src.stat().st_size < n or sha256(tmp) != sha256(src, limit=n):
                raise BackupError(f"checksum mismatch copying {src.name}")
            _trim_partial_line(tmp)
        elif tmp.stat().st_size != src.stat().st_size or sha256(tmp) != sha256(src):
            raise BackupError(f"checksum mismatch copying {src.name}")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def write_zip(target: Path, members: list[tuple[Path, str]]) -> None:
    """Zip the (file, name in the zip) members into target, mode 600.

    The zip is built and checked beside target, then renamed over it, so a failure leaves any
    earlier target as it was.
    """
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.unlink(missing_ok=True)
        tmp.touch(mode=0o600)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for path, name in members:
                z.write(path, name)
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
        if bad is not None:
            raise BackupError(f"checksum mismatch zipping {bad}")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _dated(folder: Path, pattern: re.Pattern) -> list[tuple[date, Path]]:
    """The files in folder whose whole name matches pattern, with the date each name holds."""
    found = []
    for p in folder.iterdir():
        m = pattern.fullmatch(p.name)
        if m and _valid_report_date(m.group(1)) and p.is_file():
            found.append((date.fromisoformat(m.group(1)), p))
    return found


def prune(copies: list[tuple[date, Path]], day: date, *, replaced: bool = False) -> None:
    """Delete copies dated more than KEEP_DAYS before day. The newest copy always stays.

    With `replaced`, age counts from when a copy was replaced: it goes only when the next newer
    copy is that old.
    """
    cutoff = day - timedelta(days=KEEP_DAYS)
    dates = sorted({d for d, _ in copies})
    newer = dict(zip(dates, dates[1:]))
    for d, path in copies:
        if d in newer and (newer[d] if replaced else d) < cutoff:
            path.unlink(missing_ok=True)


def _already_copied(f: Path, dest: Path) -> bool:
    """True when dest holds this rotated file, as a plain copy or a zip, at the same size."""
    size = f.stat().st_size
    plain = dest / f.name
    if plain.is_file() and plain.stat().st_size == size:
        return True
    try:
        with zipfile.ZipFile(dest / f"{f.name}.zip") as z:
            return z.getinfo(f.name).file_size == size
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def backup(src: Path, dest: Path, day: date) -> int:
    """Zip archive files into dest. Returns the number of files written."""
    if not src.is_dir():
        return 0
    copied = 0
    held = False  # a rotated file of tonight's archive is in the backup
    cutoff = day - timedelta(days=KEEP_DAYS)
    for f in sorted(src.glob("otel-*.jsonl")):
        if datetime.fromtimestamp(f.stat().st_mtime).date() > day:
            continue
        m = _ROTATED.fullmatch(f.name)
        if m and _valid_report_date(m.group(1)) and date.fromisoformat(m.group(1)) < cutoff:
            continue  # too old to keep: never copy what pruning would delete
        if not _already_copied(f, dest):
            dest.mkdir(parents=True, exist_ok=True)
            write_zip(dest / f"{f.name}.zip", [(f, f.name)])
            copied += 1
        held = True
    if held:
        prune(_dated(dest, _ROTATED), day)
    live = src / "otel.jsonl"
    if live.is_file() and live.stat().st_size > 0:
        name = f"otel-live-{day.isoformat()}.jsonl"
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / name
            _copy_verified(live, snapshot, growing=True)
            if snapshot.stat().st_size:  # no whole line yet: keep what the backup has
                dest.mkdir(parents=True, exist_ok=True)
                write_zip(dest / f"{name}.zip", [(snapshot, name)])
                copied += 1
                prune(_dated(dest, _LIVE_SNAPSHOT), day)
    return copied


def _valid_report_date(value: object) -> bool:
    if not isinstance(value, str) or not _REPORT_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_plain_file(p: Path) -> bool:
    return not p.is_symlink() and p.is_file()


def _report_files(src: Path) -> list[Path]:
    """The report files for every valid date, and index.json.

    Dates come from src/index.json and count only when they are real YYYY-MM-DD dates with a
    report; only regular, non-symlink files are listed. Empty when no date is found.
    """
    try:
        entries = json.loads((src / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    dates = set()
    for e in entries if isinstance(entries, list) else []:
        d = e.get("date") if isinstance(e, dict) else None
        if _valid_report_date(d) and _is_plain_file(src / f"{d}.json"):
            dates.add(d)
    if not dates:
        return []
    files = [src / f"{d}.{k}" for d in sorted(dates) for k in _REPORT_KINDS]
    return [p for p in [*files, src / "index.json"] if _is_plain_file(p)]


def _last_learn_backup(dest: Path) -> tuple[Path, int | None, bool]:
    """(where it is, size of its verdict log or None, whether it has reports).

    The newest learn zip, else the plain copies earlier versions made.
    """
    zips = _dated(dest, _LEARN_ZIP) if dest.is_dir() else []
    if zips:
        newest = max(zips)[1]
        try:
            with zipfile.ZipFile(newest) as z:
                sizes = {i.filename: i.file_size for i in z.infolist()}
        except (OSError, zipfile.BadZipFile) as exc:
            raise BackupError(f"cannot read the last learn backup ({newest})") from exc
        return (newest, sizes.get("verdicts.jsonl"),
                any(n.startswith("reports/") for n in sizes))
    log, reports = dest / "verdicts.jsonl", dest / "reports"
    size = log.stat().st_size if log.is_file() else None
    has_reports = reports.is_dir() and any(_REPORT_FILE.fullmatch(p.name) for p in reports.iterdir())
    return dest, size, has_reports


def backup_learn(reports: Path, log: Path, dest: Path, day: date) -> Path | None:
    """Zip the learn reports and verdict log into dest. Returns the zip, or None with nothing local.

    The log is append-only, so a missing or shorter one means a reset folder or a new Mac. That,
    or finding no report when the backup has some, raises BackupError: nothing is written or
    deleted until the owner restores the files.
    """
    where, size, had_reports = _last_learn_backup(dest)
    has_log = _is_plain_file(log)
    files = _report_files(reports)
    problems = []
    if size is not None and (not has_log or log.stat().st_size < size):
        problems.append("local decision log is missing or shorter than the backup; "
                        f"restore it ({where})")
    if had_reports and not files:
        problems.append(f"no local learn report found but the backup has some; restore them ({where})")
    if problems:
        raise BackupError("; ".join(problems))
    members = [(p, f"reports/{p.name}") for p in files]
    if has_log:
        members.append((log, "verdicts.jsonl"))
    if not members:
        return None
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / f"learn-{day.isoformat()}.zip"
    write_zip(target, members)
    prune(_dated(dest, _LEARN_ZIP), day)
    return target


def local_reports_dir() -> Path:
    """`<[learn] reports_dir>/reports`, with the same rules as the learn plugin's config."""
    sys.path.insert(0, str(HOOKS))
    import cta_config

    override = os.environ.get("CTA_CONFIG")
    path = Path(override) if override else cta_config.DEFAULT_CONFIG_PATH
    try:
        with open(path, "rb") as fh:
            section = tomllib.load(fh).get("learn")
    except (OSError, ValueError):
        section = None
    root = DEFAULT_REPORTS_DIR
    value = section.get("reports_dir") if isinstance(section, dict) else None
    if isinstance(value, str) and value.strip():
        try:
            cand = Path(value).expanduser()
        except (RuntimeError, ValueError):
            cand = None
        if cand is not None and cand.is_absolute() and ".." not in cand.parts:
            root = cand
    return root / "reports"


def local_inventory_db() -> Path:
    """The inventory database path, with the same rules as the inventory plugin's `db_path()`.

    Duplicated rather than imported: this script must run without the plugin installed.
    """
    env = os.environ.get("CTA_INVENTORY_DIR")
    if env:
        return Path(env) / "inventory.db"
    override = os.environ.get("CTA_CONFIG")
    path = Path(override) if override else Path.home() / ".config/cta/config.toml"
    root = DEFAULT_INVENTORY_DIR
    try:
        value = tomllib.loads(path.read_text()).get("inventory", {}).get("dir")
    except (OSError, ValueError, AttributeError):
        value = None
    if isinstance(value, str) and value:
        cand = Path(value).expanduser()
        if cand.is_absolute() and ".." not in cand.parts:
            root = cand
    return root / "inventory.db"


def _plugin_path(section: str, var: str, key: str, default: Path) -> Path:
    """A plugin's folder, with the same rules as the plugins' own.

    The `var` environment variable if set (tests), else `[<section>] <key>` in the config
    (absolute, no `..`, `~` expanded), else `default`. Duplicated rather than imported: this
    script must run without the plugins installed.
    """
    given = os.environ.get(var)
    if given:
        return Path(given)
    override = os.environ.get("CTA_CONFIG")
    path = Path(override) if override else Path.home() / ".config/cta/config.toml"
    try:
        text = path.read_text()
    except FileNotFoundError:
        return default
    except OSError as exc:
        raise BackupError(f"{section}: cannot read the config: {exc}") from exc
    try:
        table = tomllib.loads(text).get(section, {})
        value = table.get(key) if isinstance(table, dict) else None
    except (ValueError, AttributeError) as exc:
        raise BackupError(f"{section}: the config is not valid TOML") from exc
    if value is None or value == "":
        return default
    # A set but unusable path fails the run: the plugin itself cannot run with it, and falling
    # back to the default folder could report a stale file as backed up.
    if not isinstance(value, str):
        raise BackupError(f"{section}: [{section}] {key} must be a string")
    try:
        cand = Path(value).expanduser()
    except RuntimeError:  # ~user that does not exist
        raise BackupError(f"{section}: [{section}] {key} names an unknown user") from None
    if not cand.is_absolute() or ".." in cand.parts:
        raise BackupError(f"{section}: [{section}] {key} must be absolute, with no '..'")
    return cand


def _plugin_db(section: str, var: str, filename: str) -> Path:
    """A plugin database path: `filename` in the plugin's `dir`, by default
    `~/.local/share/cta/<section>`."""
    return _plugin_path(section, var, "dir", Path.home() / ".local/share/cta" / section) / filename


def local_workspace() -> Path:
    """The fabrication workspace, which holds the design files."""
    return _plugin_path("fabrication", "CTA_FABRICATION_WORKSPACE", "workspace",
                        Path.home() / "ai-3d-printing")


def local_fabrication_db() -> Path:
    return _plugin_db("fabrication", "CTA_FABRICATION_DIR", "fab.db")


def local_logistics_db() -> Path:
    return _plugin_db("logistics", "CTA_LOGISTICS_DIR", "logistics.db")


def local_research_db() -> Path:
    return _plugin_db("research", "CTA_RESEARCH_DIR", "research.db")


def local_orders_db() -> Path:
    return _plugin_db("orders", "CTA_ORDERS_DIR", "orders.db")


def local_grafana_db() -> Path:
    """Grafana's own database, in the telemetry data folder the compose file mounts."""
    return ARCHIVE.parent / "grafana" / "grafana.db"


# Every SQLite database: (label, stem, destination folder, locator), copied in this order.
# A test fails when a plugin database is missing here.
DATABASES = (
    ("inventory", "inventory", "inventory", lambda: local_inventory_db()),
    ("fabrication", "fab", "fabrication", lambda: local_fabrication_db()),
    ("logistics", "logistics", "logistics", lambda: local_logistics_db()),
    ("research", "research", "research", lambda: local_research_db()),
    ("orders", "orders", "orders", lambda: local_orders_db()),
    ("grafana", "grafana", "grafana", lambda: local_grafana_db()),
)


def backup_sqlite(src: Path, dest_dir: Path, stem: str, day: date) -> bool:
    """Zip a copy of the SQLite database src into dest_dir/<stem>-<day>.zip. False when src is missing.

    Uses SQLite's online backup from a read-only connection, so rows being written are either
    in the copy whole or not at all. The copy is made in a local temporary folder and checked
    with `PRAGMA integrity_check`; older copies are pruned only after tonight's zip is in place.
    """
    if not src.is_file():
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / f"{stem}.db"
            source = sqlite3.connect("file:" + urllib.parse.quote(str(src)) + "?mode=ro", uri=True)
            copy = sqlite3.connect(db)
            try:
                source.backup(copy)
                result = copy.execute("PRAGMA integrity_check").fetchall()
            finally:
                copy.close()
                source.close()
            if result != [("ok",)]:
                raise BackupError(f"{stem} backup failed the integrity check: {result[:1]}")
            os.chmod(db, 0o600)  # an unzipped copy can hold password and session hashes (Grafana)
            dest_dir.mkdir(parents=True, exist_ok=True)
            write_zip(dest_dir / f"{stem}-{day.isoformat()}.zip", [(db, db.name)])
    except sqlite3.Error as exc:
        raise BackupError(f"{stem} backup failed: {exc}") from exc
    prune(_dated(dest_dir, re.compile(rf"{re.escape(stem)}-(\d{{4}}-\d{{2}}-\d{{2}})\.(?:db|zip)")), day)
    return True


def backup_with_retry(src: Path, dest_dir: Path, stem: str, day: date) -> bool:
    """`backup_sqlite`, tried once more after a failure.

    A database written by another process (Grafana in its container, a plugin mid-write) can be
    locked or caught mid-write; the online backup and integrity check catch that, and a second try
    a moment later usually succeeds. File locks may not cross a container's bind mount, so a copy
    of Grafana's database is consistent only as far as the integrity check can tell.
    """
    try:
        return backup_sqlite(src, dest_dir, stem, day)
    except BackupError:
        time.sleep(RETRY_SECONDS)
        return backup_sqlite(src, dest_dir, stem, day)


def _walk(root: Path) -> tuple[list[Path], list[str]]:
    """(the files to back up under root, the names of its folders).

    Symlinks, anything that is not a regular file, `.blend1` and `.DS_Store` are left out. A folder
    or file that cannot be listed or read raises BackupError, so it never looks deleted.
    """
    files, folders, todo = [], [], [root]
    while todo:
        folder = todo.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    mode = entry.stat(follow_symlinks=False).st_mode
                    if stat.S_ISDIR(mode):
                        folders.append(entry.name)
                        todo.append(Path(entry.path))
                    elif (stat.S_ISREG(mode) and entry.name != ".DS_Store"
                          and not entry.name.endswith(".blend1")):
                        files.append(Path(entry.path))
        except OSError as exc:
            raise BackupError(f"cannot read {exc.filename or folder}: {exc.strerror}") from exc
    return sorted(files), folders


def group_files(root: Path) -> dict[str, list[Path]]:
    """The design files under root, by design id. Files of no known design are `other`.

    A design is known by a folder named for it. A file joins the longest known design that is, or
    starts, a part of its path, with no letter or digit after it.
    """
    files, folders = _walk(root)
    designs = {n for n in folders if _DESIGN_ID.fullmatch(n)}
    groups: dict[str, list[Path]] = {}
    for f in files:
        matches = [d for d in designs for part in f.relative_to(root).parts
                   if part.startswith(d) and not part[len(d):len(d) + 1].isalnum()]
        groups.setdefault(max(matches, key=len, default="other"), []).append(f)
    return groups


def _order_groups(root: Path) -> dict[str, list[Path]]:
    """The order photos under root, by order folder. Files outside a folder are `other`."""
    groups: dict[str, list[Path]] = {}
    for f in _walk(root)[0]:
        parts = f.relative_to(root).parts
        groups.setdefault(parts[0] if len(parts) > 1 else "other", []).append(f)
    return groups


def _state_file() -> Path:
    sys.path.insert(0, str(HOOKS))
    from cta_config import state_dir

    return state_dir() / "file-backup.json"


def _load_state() -> dict[str, dict]:
    """{label: {group: {"fingerprint", "zip"}}}. Anything missing or unreadable is left out, so
    that group is zipped again."""
    try:
        state = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(state, dict):
        return {}
    return {label: groups for label, groups in state.items() if isinstance(groups, dict)}


def _save_state(state: dict) -> None:
    target = _state_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _stamps(files: list[Path], root: Path) -> list[tuple[str, int, int]]:
    """(path under root, size, mtime_ns) of each file, sorted."""
    stamps = []
    for f in files:
        st = f.stat()
        stamps.append((f.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns))
    return sorted(stamps)


def backup_groups(label: str, groups: dict[str, list[Path]], root: Path, dest: Path,
                  day: date) -> list[str]:
    """Zip each group that changed into dest/<group>-<day>.zip. Returns one reason per failed group.

    A group is unchanged when its files have the recorded paths, sizes and times, and the zip
    recorded for them is still the newest one listed in dest. No file in dest is opened. Old zips of
    a group go only after it was zipped or confirmed unchanged.
    """
    state = _load_state()
    seen = state.setdefault(label, {})
    reasons = []
    for group, files in sorted(groups.items()):
        try:  # one group failing never stops the others
            pattern = re.compile(rf"{re.escape(group)}-(\d{{4}}-\d{{2}}-\d{{2}})\.zip")
            stamps = _stamps(files, root)
            fingerprint = hashlib.sha256(json.dumps(stamps).encode()).hexdigest()
            copies = _dated(dest, pattern) if dest.is_dir() else []
            newest = max(copies)[1].name if copies else None
            if newest is None or seen.get(group) != {"fingerprint": fingerprint, "zip": newest}:
                dest.mkdir(parents=True, exist_ok=True)
                target = dest / f"{group}-{day.isoformat()}.zip"
                # Built beside the target, so an earlier zip of today survives a failed copy.
                part = target.with_name(f".{target.name}.part")
                try:
                    write_zip(part, [(root / name, name) for name, _, _ in stamps])
                    if _stamps(files, root) != stamps:
                        raise BackupError("a file changed while it was copied")
                    os.replace(part, target)
                finally:
                    part.unlink(missing_ok=True)
                seen[group] = {"fingerprint": fingerprint, "zip": target.name}
                _save_state(state)
                print(f"backed up {label} {group} to {target}")
            prune(_dated(dest, pattern), day, replaced=True)
        except Exception as exc:
            reasons.append(f"{label} {group} backup failed: {type(exc).__name__}: {exc}")
    return reasons


def _exists(folder: Path) -> bool:
    """False only when folder is not there. Any other problem raises."""
    try:
        folder.stat()
    except FileNotFoundError:
        return False
    return True


# The folders of files to back up: (label, destination folder, locator, grouping).
FILE_GROUPS = (
    ("designs", "designs", lambda: local_workspace(), lambda root: group_files(root)),
    ("order photos", "orders/photos", lambda: local_orders_db().parent / "photos",
     lambda root: _order_groups(root)),
)


def configured_dest() -> Path | None:
    sys.path.insert(0, str(HOOKS))
    from cta_config import load_config

    cfg = load_config()
    for note in cfg.notes:  # e.g. a malformed config.toml: show the cause
        print(f"config: {note}", file=sys.stderr)
    return cfg.backup_dir


def notify_failure(run, reason: str) -> None:
    """macOS notification for a failed run; skipped elsewhere. Never raises."""
    if platform.system() != "Darwin":
        return
    text = f"CTA telemetry backup failed: {reason}"[:200]
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    try:
        run(["osascript", "-e", f'display notification "{text}" with title "CTA telemetry"'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def _run_backup(day: date | None) -> str | None:
    """Do the backup. Returns a failure reason, or None on success."""
    dest = configured_dest()
    if dest is None:
        return "backup_dir not configured"
    day = day or date.today()  # one date for the whole run, even across midnight
    reasons = []
    try:
        n = backup(ARCHIVE, dest, day)
        print(f"backed up {n} file(s) to {dest}" if n else "nothing to back up")
    except Exception as exc:  # anything a zip can raise; the other copies still run
        reasons.append(f"telemetry backup failed: {type(exc).__name__}: {exc}")
    try:  # a learn failure never stops the other copies
        reports = local_reports_dir()
        log = reports.parent / "verdicts.jsonl"
        if not log.exists() and (reports.parent / "decisions.jsonl").exists():
            log = reports.parent / "decisions.jsonl"  # learn has not renamed it yet
        written = backup_learn(reports, log, dest.parent / "learn", day)
        if written:
            print(f"backed up the learn reports and decision log to {written}")
    except Exception as exc:
        reasons.append(f"learn backup failed: {type(exc).__name__}: {exc}")
    for label, stem, folder, locate in DATABASES:
        target = dest.parent / folder
        try:  # one database failing never stops the copies above or the others
            if backup_with_retry(locate(), target, stem, day):
                print(f"backed up the {label} database to {target}")
        except Exception as exc:
            reasons.append(f"{label} backup failed: {type(exc).__name__}: {exc}")
    for label, folder, locate, group in FILE_GROUPS:  # last: the design files are large
        try:  # an unreadable folder stops its own kind only, before anything is zipped or pruned
            root = locate()
            groups = group(root) if _exists(root) else {}
            # Designs that were backed up and are now all gone mean a folder that moved or is not
            # there tonight. A Mac that never had a workspace has none recorded.
            if label == "designs" and not groups and _load_state().get(label):
                raise BackupError(f"no design files found in {root}; the earlier zips are kept")
            reasons += backup_groups(label, groups, root, dest.parent / folder, day)
        except Exception as exc:
            reasons.append(f"{label} backup failed: {type(exc).__name__}: {exc}")
    return "; ".join(reasons) or None


def main(argv: list[str] | None = None, run=subprocess.run) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", type=date.fromisoformat, default=None, help="YYYY-MM-DD (default today)")
    args = ap.parse_args(argv)
    try:
        reason = _run_backup(args.day)
    except Exception as exc:  # anything unexpected still fails loudly, with a notification
        reason = f"{type(exc).__name__}: {exc}"
    if reason is None:
        return 0
    print(reason if reason == "backup_dir not configured" else f"backup failed: {reason}",
          file=sys.stderr)
    notify_failure(run, reason)
    return 1


if __name__ == "__main__":
    sys.exit(main())

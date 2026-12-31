#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Back up the raw telemetry archive to the folder set by `[telemetry] backup_dir`.

Copies rotated archive files (mtime date <= day) not yet at the destination, plus a dated
snapshot of the live otel.jsonl (`otel-live-<day>.jsonl`, replaced on same-day re-run).
Every copy goes to a temp file, is verified by size and SHA-256, then renamed into place.
Then it mirrors the 5 newest learn reports to `<backup_dir>/../learn/reports` and copies the
verdict log (`verdicts.jsonl`, or `decisions.jsonl` before learn renames it) to
`<backup_dir>/../learn/verdicts.jsonl` (never over a longer backup).
The source is never modified or deleted. After a successful run only the newest
LIVE_KEEP live snapshots (by date) are kept at the destination; rotated copies are never pruned.
Last, it copies the inventory database (`<[inventory] dir>/inventory.db`) with SQLite's online
backup to `<backup_dir>/../inventory/inventory-<day>.db`, checks the copy with
`PRAGMA integrity_check`, and keeps the newest 30 dated copies. A missing database is skipped;
a corrupt one fails the run and prunes nothing.
Then the fabrication (`<[fabrication] dir>/fab.db`), logistics (`<[logistics] dir>/logistics.db`),
research (`<[research] dir>/research.db`) and
Grafana (`<telemetry data>/grafana/grafana.db`) databases are copied the same way to
`<backup_dir>/../<folder>/<stem>-<day>.db`, keeping the newest 30 dated copies of each. Every database
the plugins open is listed in DATABASES; a test fails when one is missing.
On any failure it exits 1 and, on macOS, raises one notification with the reason(s), a
reports-backup failure sharing it with a telemetry one.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sqlite3
import sys
import time
import tomllib
import urllib.parse
from datetime import date, datetime
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "plugins" / "core" / "hooks"
ARCHIVE = Path(os.environ.get("CTA_DATA", Path.home() / ".local/share/cta/telemetry")) / "archive"
LIVE_KEEP = 7
_LIVE_SNAPSHOT = re.compile(r"otel-live-(\d{4}-\d{2}-\d{2})\.jsonl")
REPORTS_KEEP = 5
DEFAULT_REPORTS_DIR = Path.home() / ".local/share/cta/learn"
_REPORT_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_REPORT_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})\.(?:json|md|html|delivery\.json)")
_REPORT_KINDS = ("json", "md", "html", "delivery.json")
INVENTORY_KEEP = 30
DEFAULT_INVENTORY_DIR = Path.home() / ".local/share/cta/inventory"
DB_KEEP = 30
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


def backup(src: Path, dest: Path, day: date) -> int:
    """Copy archive files to dest. Returns the number of files copied."""
    if not src.is_dir():
        return 0
    copied = 0
    for f in sorted(src.glob("otel-*.jsonl")):
        if datetime.fromtimestamp(f.stat().st_mtime).date() > day:
            continue
        target = dest / f.name
        if target.exists() and target.stat().st_size == f.stat().st_size:
            continue
        dest.mkdir(parents=True, exist_ok=True)
        _copy_verified(f, target)
        copied += 1
    live = src / "otel.jsonl"
    if live.is_file() and live.stat().st_size > 0:
        dest.mkdir(parents=True, exist_ok=True)
        _copy_verified(live, dest / f"otel-live-{day.isoformat()}.jsonl", growing=True)
        copied += 1
    if dest.is_dir():
        prune_live_snapshots(dest)
    return copied


def prune_live_snapshots(dest: Path, keep: int = LIVE_KEEP) -> None:
    """Delete all but the newest `keep` otel-live-<date>.jsonl files. Rotated copies are untouched."""
    snaps = sorted(
        (m.group(1), p) for p in dest.iterdir() if (m := _LIVE_SNAPSHOT.fullmatch(p.name))
    )
    for _, path in snaps[: max(len(snaps) - keep, 0)]:
        path.unlink(missing_ok=True)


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


def _copy_if_changed(src: Path, target: Path) -> bool:
    if (_is_plain_file(target) and target.stat().st_size == src.stat().st_size
            and sha256(target) == sha256(src)):
        return False
    _copy_verified(src, target)
    return True


def backup_reports(src: Path, dest: Path, keep: int = REPORTS_KEEP) -> int:
    """Mirror the `keep` newest learn reports (and index.json) to dest. Returns files copied.

    Dates come from src/index.json and are used only when they are real YYYY-MM-DD dates;
    only regular, non-symlink files are copied. Once `keep` dates are found locally,
    report-named files at dest dated before the oldest of them are deleted; with fewer, nothing
    is deleted. Anything else at dest is left alone. A missing src is success. With no valid
    date selected (missing, corrupt or empty index) nothing is copied or deleted.
    """
    if not src.is_dir():
        return 0
    try:
        entries = json.loads((src / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entries = []
    found = set()
    for e in entries if isinstance(entries, list) else []:
        d = e.get("date") if isinstance(e, dict) else None
        if _valid_report_date(d) and _is_plain_file(src / f"{d}.json"):
            found.add(d)
    dates = sorted(found, reverse=True)[:keep]
    if not dates:  # unreadable or empty index: keep the existing backup untouched
        return 0
    copied = 0
    pairs = [(src / f"{d}.{k}", dest / f"{d}.{k}") for d in dates for k in _REPORT_KINDS]
    pairs.append((src / "index.json", dest / "index.json"))
    for s_path, target in pairs:
        if not _is_plain_file(s_path):
            continue
        dest.mkdir(parents=True, exist_ok=True)
        copied += _copy_if_changed(s_path, target)
    # Prune only with a full set locally, and only dates older than the oldest kept: a reset or
    # partly empty local folder (new Mac, changed reports_dir) never wipes the backed-up history.
    if len(dates) >= keep and dest.is_dir():
        oldest = min(dates)
        for p in dest.iterdir():
            m = _REPORT_FILE.fullmatch(p.name)
            if m and m.group(1) < oldest:
                p.unlink(missing_ok=True)
    return copied


def decisions_shorter(src: Path, dest: Path) -> bool:
    """True when the local decision log is a plain file smaller than the backup (a reset folder or
    new Mac): the owner has to restore it, and the backup is never overwritten."""
    return _is_plain_file(src) and dest.exists() and src.stat().st_size < dest.stat().st_size


def backup_decisions(src: Path, dest: Path) -> int:
    """Copy the local decision log to dest. Returns 1 when copied, else 0. Never deletes dest.

    Only a plain file is copied, and only when it is at least as large as the backup: the log
    is append-only, so a shorter one means a reset folder or new Mac and must not overwrite it.
    """
    if not _is_plain_file(src):
        return 0
    if decisions_shorter(src, dest):
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    return int(_copy_if_changed(src, dest))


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


def _plugin_db(section: str, var: str, filename: str) -> Path:
    """A plugin database path, with the same rules as the plugins' own `db_path()`.

    The `var` environment variable if set (tests), else `[<section>] dir` in the config (absolute,
    no `..`, `~` expanded), else `~/.local/share/cta/<section>`. Duplicated rather than imported:
    this script must run without the plugins installed.
    """
    given = os.environ.get(var)
    if given:
        return Path(given) / filename
    override = os.environ.get("CTA_CONFIG")
    path = Path(override) if override else Path.home() / ".config/cta/config.toml"
    root = Path.home() / ".local/share/cta" / section
    try:
        text = path.read_text()
    except FileNotFoundError:
        return root / filename
    except OSError as exc:
        raise BackupError(f"{section}: cannot read the config: {exc}") from exc
    try:
        table = tomllib.loads(text).get(section, {})
        value = table.get("dir") if isinstance(table, dict) else None
    except (ValueError, AttributeError) as exc:
        raise BackupError(f"{section}: the config is not valid TOML") from exc
    if value is None or value == "":
        return root / filename
    # A set but unusable `dir` fails the run: the plugin itself cannot run with it, and falling
    # back to the default folder could report a stale file as backed up.
    if not isinstance(value, str):
        raise BackupError(f"{section}: [{section}] dir must be a string")
    try:
        cand = Path(value).expanduser()
    except RuntimeError:  # ~user that does not exist
        raise BackupError(f"{section}: [{section}] dir names an unknown user") from None
    if not cand.is_absolute() or ".." in cand.parts:
        raise BackupError(f"{section}: [{section}] dir must be absolute, with no '..'")
    return cand / filename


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


# Every SQLite database: (label, stem, destination folder, locator). Inventory is copied first,
# by backup_inventory; the rest in this order. A test fails when a plugin database is missing here.
DATABASES = (
    ("inventory", "inventory", "inventory", lambda: local_inventory_db()),
    ("fabrication", "fab", "fabrication", lambda: local_fabrication_db()),
    ("logistics", "logistics", "logistics", lambda: local_logistics_db()),
    ("research", "research", "research", lambda: local_research_db()),
    ("orders", "orders", "orders", lambda: local_orders_db()),
    ("grafana", "grafana", "grafana", lambda: local_grafana_db()),
)


def backup_sqlite(src: Path, dest_dir: Path, stem: str, day: date, keep: int) -> bool:
    """Copy the SQLite database src to dest_dir/<stem>-<day>.db. False when src is missing.

    Uses SQLite's online backup from a read-only connection, so rows being written are either
    in the copy whole or not at all. The copy is checked with `PRAGMA integrity_check` before
    it is renamed into place; only after that are copies beyond the newest `keep` dated ones
    removed. Only names matching `<stem>-<date>.db` are ever pruned; others are never touched.
    """
    if not src.is_file():
        return False
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{stem}-{day.isoformat()}.db"
    tmp = dest_dir / f".{stem}-{day.isoformat()}.db.tmp"
    tmp.unlink(missing_ok=True)
    try:
        source = sqlite3.connect("file:" + urllib.parse.quote(str(src)) + "?mode=ro", uri=True)
        copy = sqlite3.connect(tmp)
        try:
            source.backup(copy)
            result = copy.execute("PRAGMA integrity_check").fetchall()
        finally:
            copy.close()
            source.close()
        if result != [("ok",)]:
            raise BackupError(f"{stem} backup failed the integrity check: {result[:1]}")
        os.chmod(tmp, 0o600)  # copies can hold password and session hashes (Grafana)
        os.replace(tmp, target)
    except sqlite3.Error as exc:
        raise BackupError(f"{stem} backup failed: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)
    snapshot = re.compile(rf"{re.escape(stem)}-(\d{{4}}-\d{{2}}-\d{{2}})\.db")
    snaps = sorted((m.group(1), p) for p in dest_dir.iterdir()
                   if (m := snapshot.fullmatch(p.name)))
    for _, path in snaps[: max(len(snaps) - keep, 0)]:
        path.unlink(missing_ok=True)
    return True


def backup_with_retry(src: Path, dest_dir: Path, stem: str, day: date, keep: int) -> bool:
    """`backup_sqlite`, tried once more after a failure.

    A database written by another process (Grafana in its container, a plugin mid-write) can be
    locked or caught mid-write; the online backup and integrity check catch that, and a second try
    a moment later usually succeeds. File locks may not cross a container's bind mount, so a copy
    of Grafana's database is consistent only as far as the integrity check can tell.
    """
    try:
        return backup_sqlite(src, dest_dir, stem, day, keep)
    except BackupError:
        time.sleep(RETRY_SECONDS)
        return backup_sqlite(src, dest_dir, stem, day, keep)


def backup_inventory(src: Path, dest_dir: Path, day: date, keep: int = INVENTORY_KEEP) -> bool:
    """Copy the inventory database to dest_dir/inventory-<day>.db. False when src is missing."""
    return backup_sqlite(src, dest_dir, "inventory", day, keep)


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
    reasons = []
    try:
        n = backup(ARCHIVE, dest, day or date.today())
        print(f"backed up {n} file(s) to {dest}" if n else "nothing to back up")
    except (BackupError, OSError) as exc:
        reasons.append(str(exc))
    reports_dest = dest.parent / "learn" / "reports"
    try:  # a reports failure never stops the telemetry backup, which has already run
        r = backup_reports(local_reports_dir(), reports_dest)
        if r:
            print(f"backed up {r} report file(s) to {reports_dest}")
    except Exception as exc:
        reasons.append(f"reports backup failed: {type(exc).__name__}: {exc}")
    decisions_dest = dest.parent / "learn" / "verdicts.jsonl"
    try:  # likewise: a decision-log failure never stops the telemetry or reports copies
        local = local_reports_dir().parent
        decisions_src = local / "verdicts.jsonl"
        if not decisions_src.exists() and (local / "decisions.jsonl").exists():
            decisions_src = local / "decisions.jsonl"  # learn has not renamed it yet
        if decisions_shorter(decisions_src, decisions_dest):
            reasons.append(f"local decision log is shorter than the backup; restore it "
                           f"({decisions_dest})")
        elif backup_decisions(decisions_src, decisions_dest):
            print(f"backed up the decision log to {decisions_dest}")
    except Exception as exc:
        reasons.append(f"decisions backup failed: {type(exc).__name__}: {exc}")
    inventory_dest = dest.parent / "inventory"
    try:  # an inventory failure never stops the copies above
        if backup_inventory(local_inventory_db(), inventory_dest, day or date.today()):
            print(f"backed up the inventory database to {inventory_dest}")
    except Exception as exc:
        reasons.append(f"inventory backup failed: {type(exc).__name__}: {exc}")
    for label, stem, folder, locate in DATABASES:
        if label == "inventory":  # copied above, by backup_inventory
            continue
        target = dest.parent / folder
        try:  # one database failing never stops the copies above or the others
            if backup_with_retry(locate(), target, stem, day or date.today(), DB_KEEP):
                print(f"backed up the {label} database to {target}")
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

"""Rules and skills that no longer match the code they describe, plus the health of the audit.

Items name the file, line and evidence file. The rule text stays in the ledger.
"""

from __future__ import annotations

from datetime import date

import rules_drift
import sanitize
from model import RotItem
from rot import _common, stale_rules

KIND = "stale"
STALE_DAYS = 8
FIXES = {
    "path": "update the path to {ev}",
    "command": "update the command to match {ev}",
    "script": "update the script name or flags to match {ev}",
    "map": "update the entry to point at {ev}",
    "tool": "update the tool name to match {ev}",
}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _false(led: dict) -> list[RotItem]:
    items: list[RotItem] = []
    for f in led.get("findings", []):
        if not isinstance(f, dict) or f.get("status") != "false":
            continue
        ev, line, fp, kind = f.get("evidence"), f.get("line"), f.get("fingerprint"), f.get("kind")
        if (not isinstance(ev, dict) or kind not in FIXES or not isinstance(fp, str)
                or not fp.startswith("drift|")
                or not isinstance(line, int) or isinstance(line, bool)
                or not isinstance(ev.get("line"), int) or isinstance(ev.get("line"), bool)):
            continue
        ev_file = sanitize.path(_text(ev.get("file")))
        items.append(_common.item(
            "stale", f"{sanitize.path(_text(f.get('file')))}:{line}",
            f"{kind} no longer matches {ev_file}:{ev['line']}",
            FIXES[kind].format(ev=ev_file), fingerprint=fp, repo=_text(f.get("repo"))))
    return items


def _unclear(led: dict) -> list[RotItem]:
    count = sum(1 for f in led.get("findings", [])
                if isinstance(f, dict) and f.get("status") == "unclear")
    if not count:
        return []
    return [_common.item("stale", "rules-drift", f"{count} rules could not be verified",
                         "check them by hand, or run /learn:rules-drift all",
                         fingerprint=f"drift|unclear|{sanitize.path(led.get('run', ''))}",
                         accept=False)]


def _ledger_age(led: dict | None, week) -> list[RotItem]:
    run = None
    if led is not None:
        try:
            run = date.fromisoformat(str(led.get("run")))
        except ValueError:
            run = None
    if run is not None and (week.end - run).days <= STALE_DAYS:
        return []
    problem = ("rules-drift has never run" if run is None
               else f"rules-drift has not run since {run.isoformat()}")
    return [_common.item("stale", "rules-drift", problem, "run /learn:rules-drift",
                         fingerprint="drift|ledger", accept=False)]


def _already_flagged(week, cfg) -> set[str]:
    try:
        return {i.location for i in stale_rules.check(week, cfg)}
    except Exception:  # noqa: BLE001 - a failing stale_rules counts as no items
        return set()


def check(week, cfg) -> list[RotItem]:
    led = rules_drift.load_ledger(cfg)
    items: list[RotItem] = []
    if led:
        flagged = _already_flagged(week, cfg)
        raw = [f for f in led.get("findings", []) if isinstance(f, dict)]
        kinds = {f.get("fingerprint"): f.get("kind") for f in raw}
        items = [i for i in _false(led)
                 if not (kinds.get(i.fingerprint) == "path" and i.location in flagged)]
        items += _unclear(led)
    return [*items, *_ledger_age(led, week)]

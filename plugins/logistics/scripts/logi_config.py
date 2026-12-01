#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Household people, mailboxes and monitor defaults from the CTA config. Standard library only.

Read from `[logistics]` in `CTA_CONFIG` or `~/.config/cta/config.toml`:
`arrived_window_hours`, `stale_after_days`, `[[logistics.people]]` (label, match) and
`[[logistics.mailboxes]]` (label, via, url, default_for, after_capture, delegated).
A missing or malformed file or table gives the defaults; an invalid entry is skipped.
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import Literal

from logi_db import LogiError, _config_path

ARRIVED_WINDOW_HOURS = 24.0
STALE_AFTER_DAYS = 3.0
GMAIL_PREFIX = "https://mail.google.com/"
AFTER_CAPTURE = ("archive", "trash", "keep")


@dataclass(frozen=True)
class Person:
    label: str
    match: tuple[str, ...]


@dataclass(frozen=True)
class Mailbox:
    label: str
    via: Literal["gmail", "browser"]
    url: str | None
    default_for: str | None
    after_capture: Literal["archive", "trash", "keep"]
    delegated: bool


@dataclass(frozen=True)
class Settings:
    arrived_window_hours: float
    stale_after_days: float
    people: tuple[Person, ...]
    mailboxes: tuple[Mailbox, ...]


def _defaults() -> Settings:
    return Settings(ARRIVED_WINDOW_HOURS, STALE_AFTER_DAYS, (), ())


def _number(raw, default: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return default
    return float(raw)


def _entries(section: dict, key: str) -> list:
    raw = section.get(key)
    return raw if isinstance(raw, list) else []


def _person(raw) -> Person | None:
    if not isinstance(raw, dict):
        return None
    label, match = raw.get("label"), raw.get("match", [])
    if not isinstance(label, str) or not label or not isinstance(match, list):
        return None
    if not all(isinstance(h, str) and h for h in match):
        return None
    return Person(label, tuple(match))


def _mailbox(raw) -> Mailbox | None:
    if not isinstance(raw, dict):
        return None
    label, via, url = raw.get("label"), raw.get("via"), raw.get("url")
    if not isinstance(label, str) or not label or via not in ("gmail", "browser"):
        return None
    if via == "browser" and not (isinstance(url, str) and url.startswith(GMAIL_PREFIX)):
        return None
    default_for = raw.get("default_for")
    return Mailbox(
        label=label,
        via=via,
        url=url if isinstance(url, str) else None,
        default_for=default_for if isinstance(default_for, str) else None,
        after_capture=raw.get("after_capture", "archive"),
        delegated=raw.get("delegated") is True,
    )


def load() -> Settings:
    try:
        data = tomllib.loads(_config_path().read_text())
    except (OSError, ValueError):
        return _defaults()
    section = data.get("logistics")
    if not isinstance(section, dict):
        return _defaults()
    return Settings(
        arrived_window_hours=_number(section.get("arrived_window_hours"), ARRIVED_WINDOW_HOURS),
        stale_after_days=_number(section.get("stale_after_days"), STALE_AFTER_DAYS),
        people=tuple(p for p in map(_person, _entries(section, "people")) if p),
        mailboxes=tuple(m for m in map(_mailbox, _entries(section, "mailboxes")) if m),
    )


def _find_mailbox(settings: Settings, label: str | None) -> Mailbox | None:
    return next((m for m in settings.mailboxes if m.label == label), None)


def mailbox(settings: Settings, label: str) -> Mailbox:
    found = _find_mailbox(settings, label)
    if found is None:
        raise LogiError(f"unknown mailbox: {label}")
    return found


def policy(mb: Mailbox) -> str:
    if mb.delegated or mb.via == "browser":
        return "keep"
    return mb.after_capture if mb.after_capture in AFTER_CAPTURE else "keep"


def guess_recipient(settings: Settings, text: str | None, mailbox_label: str | None) -> str | None:
    if text:
        for person in settings.people:
            for hint in person.match:
                if re.search(r"(?<!\w)" + re.escape(hint) + r"(?!\w)", text, re.IGNORECASE):
                    return person.label
    found = _find_mailbox(settings, mailbox_label)
    return found.default_for if found else None

#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Apple Photos layer for the fabrication plugin: read albums and the selection, export one photo at a
time, import into an album. Standard library only.

Every value reaches AppleScript as osascript argv (`on run argv`); the programs below are constants.
Each listing script first prints `COUNT<US><n>` (the number of media items it is about to emit), then one
record per line, fields joined by ASCII 31, after replacing ASCII 30, 31, CR and LF inside text fields with
a space. parse_items requires the header and exactly n valid, unique rows, so a row forged through a
caption fails the whole listing.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from fab_db import FabDbError, FabError

# Always use .fullmatch (never .match): `$` would accept a trailing newline.
PHOTOS_ID_RE = re.compile(
    r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/L0/[0-9]{3}")
ISO_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")
EXPORT_PREFIX = ".fab-export-"
JPEG_MAGIC = b"\xff\xd8\xff"
FIELD_SEP = "\x1f"
NO_ALBUM = "fab-no-album"
PERMISSION_HINT = ("grant Automation access to Photos in System Settings → Privacy & Security "
                   "→ Automation")


@dataclass(frozen=True)
class PhotoItem:
    id: str
    filename: str
    date: datetime
    caption: str
    is_video: bool


class Photos(Protocol):
    def album_items(self, album: str) -> list[PhotoItem]: ...
    def selection(self) -> list[PhotoItem]: ...
    def export_one(self, id: str, dest: Path) -> Path | None: ...

    def ensure_album(self, album: str) -> None: ...
    def album_ids(self, album: str) -> set[str]: ...
    def import_to_album(self, album: str, files: list[Path], keywords: list[list[str]],
                        descriptions: list[str]) -> list[str]: ...


# ------------------------------------------------------------------ AppleScript (constant text)

_HANDLERS = r'''
on clean(t)
  if t is missing value then return ""
  set t to t as text
  -- Grapheme assumption this guards against: AppleScript treats CRLF, or a control character followed by
  -- a combining mark, as ONE character, so per-character id comparison misses the control
  -- character. Replace by text item delimiters instead, and never rely on per-character ids. The Python
  -- parser (COUNT header, exact row count) is the independent second layer.
  set old to AppleScript's text item delimiters
  repeat with d in {(character id 13) & (character id 10), character id 10, character id 13, character id 30, character id 31}
    set AppleScript's text item delimiters to (contents of d)
    set parts to text items of t
    set AppleScript's text item delimiters to " "
    set t to parts as text
  end repeat
  set AppleScript's text item delimiters to old
  return t
end clean

on pad(n)
  return text -2 thru -1 of ("0" & (n as text))
end pad

on isoDate(d)
  return ((year of d) as text) & "-" & pad(month of d as integer) & "-" & pad(day of d) & "T" & pad(hours of d) & ":" & pad(minutes of d) & ":" & pad(seconds of d)
end isoDate

on rowOf(m, sep)
  tell application "Photos"
    set theId to id of m
    set theName to filename of m
    set theDate to date of m
    set theDesc to description of m
  end tell
  set isVid to "0"
  repeat with e in {".mov", ".mp4", ".m4v", ".avi", ".3gp", ".mpg", ".mpeg", ".mts", ".m2ts", ".webm"}
    if theName ends with (contents of e) then set isVid to "1"
  end repeat
  return my clean(theId) & sep & my clean(theName) & sep & my isoDate(theDate) & sep & my clean(theDesc) & sep & isVid
end rowOf

on joinLines(lst)
  set old to AppleScript's text item delimiters
  set AppleScript's text item delimiters to linefeed
  set res to lst as text
  set AppleScript's text item delimiters to old
  return res
end joinLines
'''

ALBUM_ITEMS = _HANDLERS + r'''
on run argv
  set sep to character id 31
  set albumName to item 1 of argv
  tell application "Photos"
    if (count of (albums whose name is albumName)) is 0 then error "fab-no-album"
    set found to media items of (first album whose name is albumName)
  end tell
  set out to {"COUNT" & sep & (count of found)}
  repeat with m in found
    set end of out to my rowOf(contents of m, sep)
  end repeat
  return my joinLines(out)
end run
'''

SELECTION = _HANDLERS + r'''
on run argv
  set sep to character id 31
  tell application "Photos"
    set found to selection
  end tell
  set out to {"COUNT" & sep & (count of found)}
  repeat with m in found
    set end of out to my rowOf(contents of m, sep)
  end repeat
  return my joinLines(out)
end run
'''

EXPORT_ONE = r'''
on run argv
  set theId to item 1 of argv
  set destDir to item 2 of argv
  tell application "Photos"
    set m to media item id theId
    export {m} to (POSIX file destDir as alias) without using originals
  end tell
end run
'''

ENSURE_ALBUM = r'''
on run argv
  set albumName to item 1 of argv
  tell application "Photos"
    if (count of (albums whose name is albumName)) is 0 then make new album named albumName
  end tell
end run
'''

ALBUM_IDS = _HANDLERS + r'''
on run argv
  set albumName to item 1 of argv
  tell application "Photos"
    if (count of (albums whose name is albumName)) is 0 then error "fab-no-album"
    set found to media items of (first album whose name is albumName)
    set out to {}
    repeat with m in found
      set end of out to id of m
    end repeat
  end tell
  return my joinLines(out)
end run
'''

# argv: album, path, keywords joined by comma, description (one file per call)
IMPORT_TO_ALBUM = _HANDLERS + r'''
on run argv
  set albumName to item 1 of argv
  set filePath to item 2 of argv
  set kwText to item 3 of argv
  set descText to item 4 of argv
  set old to AppleScript's text item delimiters
  set AppleScript's text item delimiters to ","
  set kwList to text items of kwText
  set AppleScript's text item delimiters to old
  tell application "Photos"
    set theAlbum to first album whose name is albumName
    set imported to import {POSIX file filePath} into theAlbum skip check duplicates true
    if (count of imported) is not 1 then error "fab-import-empty"
    set m to item 1 of imported
    try
      set keywords of m to kwList
    end try
    try
      set description of m to descText
    end try
    return id of m
  end tell
end run
'''


def build_command(values: list[str]) -> list[str]:
    return ["osascript", "-", *values]


# ------------------------------------------------------------------ parsing

def _bad_listing() -> FabDbError:
    return FabDbError("Photos listing failed its row-count check; nothing was read")


def parse_items(text: str) -> list[PhotoItem]:
    """Parse a listing: a COUNT header, then exactly that many valid rows with unique ids. Anything else
    (missing header, extra or forged rows, malformed or duplicate rows) fails the whole listing and the
    error names no content."""
    lines = [line for line in text.split("\n") if line != ""]
    if not lines:
        raise _bad_listing()
    head = lines[0].split(FIELD_SEP)
    if len(head) != 2 or head[0] != "COUNT" or not re.fullmatch(r"[0-9]{1,9}", head[1]):
        raise _bad_listing()
    if len(lines) - 1 != int(head[1]):
        raise _bad_listing()
    items, seen = [], set()
    for line in lines[1:]:
        fields = line.split(FIELD_SEP)
        if not (len(fields) == 5 and PHOTOS_ID_RE.fullmatch(fields[0]) and ISO_RE.fullmatch(fields[2])
                and fields[4] in ("0", "1")) or fields[0] in seen:
            raise _bad_listing()
        try:
            date = datetime.fromisoformat(fields[2])
        except ValueError:
            raise _bad_listing() from None
        seen.add(fields[0])
        items.append(PhotoItem(id=fields[0], filename=fields[1], date=date, caption=fields[3],
                               is_video=fields[4] == "1"))
    return items


def parse_ids(text: str) -> list[str]:
    ids = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        if PHOTOS_ID_RE.fullmatch(line):
            ids.append(line)
        else:
            print(f"warning: dropped a malformed Photos id (line {number})", file=sys.stderr)
    return ids


# ------------------------------------------------------------------ real Photos

class OsascriptPhotos:
    def _run(self, program: str, values: list[str]) -> str:
        if sys.platform != "darwin":
            raise FabDbError("Apple Photos needs macOS")
        try:
            proc = subprocess.run(build_command(values), input=program, capture_output=True, text=True,
                                  timeout=600, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise FabDbError(f"osascript failed: {exc}") from None
        if proc.returncode != 0:
            err = proc.stderr.strip()
            if NO_ALBUM in err:
                raise FabError("no such album in Photos")
            hint = f"; {PERMISSION_HINT}" if ("-1743" in err or "not allowed" in err.lower()) else ""
            raise FabDbError(f"osascript exit {proc.returncode}: {err}{hint}")
        return proc.stdout

    def album_items(self, album: str) -> list[PhotoItem]:
        return parse_items(self._run(ALBUM_ITEMS, [album]))

    def selection(self) -> list[PhotoItem]:
        return parse_items(self._run(SELECTION, []))

    def export_one(self, id: str, dest: Path) -> Path | None:
        if not PHOTOS_ID_RE.fullmatch(id):
            raise FabError("photos id is not a Photos local identifier")
        for stale in dest.glob(EXPORT_PREFIX + "*"):  # leftovers of a killed run
            if stale.is_symlink():
                stale.unlink(missing_ok=True)
            elif stale.is_dir():
                shutil.rmtree(stale, ignore_errors=True)
        tmp = Path(tempfile.mkdtemp(prefix=EXPORT_PREFIX, dir=dest))
        try:
            self._run(EXPORT_ONE, [id, str(tmp)])
            entries = list(tmp.iterdir())
            if len(entries) == 1 and entries[0].is_file() and not entries[0].is_symlink():
                with open(entries[0], "rb") as fh:
                    if fh.read(3) == JPEG_MAGIC:
                        return entries[0]
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(tmp, ignore_errors=True)
        return None

    def ensure_album(self, album: str) -> None:
        self._run(ENSURE_ALBUM, [album])

    def album_ids(self, album: str) -> set[str]:
        return set(parse_ids(self._run(ALBUM_IDS, [album])))

    def import_to_album(self, album: str, files: list[Path], keywords: list[list[str]],
                        descriptions: list[str]) -> list[str]:
        """One osascript call per file; an empty or failed import is reported against that file."""
        ids = []
        for path, kws, desc in zip(files, keywords, descriptions, strict=True):
            try:
                got = parse_ids(self._run(IMPORT_TO_ALBUM, [album, str(path), ",".join(kws), desc]))
            except FabDbError as exc:
                raise FabDbError(f"import of {path.name} failed: {exc}") from None
            if len(got) != 1:
                raise FabDbError(f"Photos imported a different number of items than were sent: {path.name}")
            ids += got
        return ids


def get_photos() -> Photos:
    return OsascriptPhotos()


# ------------------------------------------------------------------ grouping

def group_ideas(items: list[PhotoItem], gap_minutes: int = 30) -> list[dict]:
    """Group by caption (trimmed, casefolded), else by time gaps; ordered by each group's earliest date."""
    ordered = sorted(items, key=lambda i: (i.date, i.id))
    by_caption: dict[str, dict] = {}
    groups: list[dict] = []
    last_date = None
    current = None
    for it in ordered:
        key = it.caption.strip().casefold()
        if key:
            group = by_caption.get(key)
            if group is None:
                group = {"title": it.caption.strip(), "items": []}
                by_caption[key] = group
                groups.append(group)
            group["items"].append(it)
            continue
        if current is None or (it.date - last_date).total_seconds() > gap_minutes * 60:
            current = {"title": None, "items": []}
            groups.append(current)
        current["items"].append(it)
        last_date = it.date
    groups.sort(key=lambda g: g["items"][0].date)
    return groups

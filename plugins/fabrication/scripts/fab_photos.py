#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Apple Photos layer for the fabrication plugin: read albums and the selection, export one photo at a
time, import into an album. Standard library only.

Every value reaches AppleScript as osascript argv (`on run argv`); the programs below are constants.
Each script prints one record per line, fields joined by ASCII 31, after replacing ASCII 30, 31, CR and
LF inside text fields with a space.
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

PHOTOS_ID_RE = re.compile(
    r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/L0/\d{3}$")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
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
  set out to ""
  repeat with ch in characters of t
    set c to contents of ch
    set n to id of c
    if n is 30 or n is 31 or n is 13 or n is 10 then
      set out to out & " "
    else
      set out to out & c
    end if
  end repeat
  return out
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
  repeat with e in {".mov", ".mp4", ".m4v", ".avi"}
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
  set out to {}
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
  set out to {}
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

# argv: album, then per file: path, keywords joined by comma, description
IMPORT_TO_ALBUM = _HANDLERS + r'''
on run argv
  set albumName to item 1 of argv
  set out to {}
  repeat with i from 2 to (count of argv) by 3
    set filePath to item i of argv
    set kwText to item (i + 1) of argv
    set descText to item (i + 2) of argv
    set old to AppleScript's text item delimiters
    set AppleScript's text item delimiters to ","
    set kwList to text items of kwText
    set AppleScript's text item delimiters to old
    tell application "Photos"
      set theAlbum to first album whose name is albumName
      set imported to import {POSIX file filePath} into theAlbum skip check duplicates false
      set m to item 1 of imported
      set keywords of m to kwList
      set description of m to descText
      set end of out to id of m
    end tell
  end repeat
  return my joinLines(out)
end run
'''


def build_command(values: list[str]) -> list[str]:
    return ["osascript", "-", *values]


# ------------------------------------------------------------------ parsing

def parse_items(text: str) -> list[PhotoItem]:
    """Parse the scripts' output; a row that is not exactly five valid fields is dropped with a warning."""
    items = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        fields = line.split(FIELD_SEP)
        item = None
        if len(fields) == 5 and PHOTOS_ID_RE.match(fields[0]) and ISO_RE.match(fields[2]) \
                and fields[4] in ("0", "1"):
            try:
                item = PhotoItem(id=fields[0], filename=fields[1], date=datetime.fromisoformat(fields[2]),
                                 caption=fields[3], is_video=fields[4] == "1")
            except ValueError:
                item = None
        if item is None:
            print(f"warning: dropped a malformed Photos row (line {number})", file=sys.stderr)
            continue
        items.append(item)
    return items


def parse_ids(text: str) -> list[str]:
    ids = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        if PHOTOS_ID_RE.match(line):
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
        if not PHOTOS_ID_RE.match(id):
            raise FabError("photos id is not a Photos local identifier")
        tmp = Path(tempfile.mkdtemp(dir=dest))
        try:
            self._run(EXPORT_ONE, [id, str(tmp)])
            entries = list(tmp.iterdir())
            if len(entries) == 1 and entries[0].is_file() and not entries[0].is_symlink():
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
        values = [album]
        for path, kws, desc in zip(files, keywords, descriptions, strict=True):
            values += [str(path), ",".join(kws), desc]
        ids = parse_ids(self._run(IMPORT_TO_ALBUM, values))
        if len(ids) != len(files):
            raise FabDbError("Photos imported a different number of items than were sent")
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

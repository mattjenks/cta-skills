#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Bambu Studio slicing helpers: preset lookup, project 3MF reading, retarget and fact rows.

Standard library only. Everything read from a 3MF is untrusted: archives are opened by named entry
only, XML with a DOCTYPE or ENTITY is refused, sizes are capped, and anything that could carry
G-code or a script is dropped or refused (fail closed).
"""
from __future__ import annotations

import json
import math
import os
import plistlib
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import BinaryIO, Literal

from fab_db import FabError
from fab_mesh import MAX_TRIANGLES, Mesh, read_stl
from fab_printer import clean_text

KINDS = ("machine", "process", "filament")
DEFAULT_APP = "/Applications/BambuStudio.app"
TESTED_VERSION = "02.09.02.65"
TIMEOUT_S = 600
MAX_COPY_BYTES = 1024 ** 3

MAX_ENTRIES = 20_000
MAX_CONFIG_BYTES = 16 * 1024 * 1024
MAX_MODEL_BYTES = 256 * 1024 * 1024
MAX_MODELS_TOTAL = 512 * 1024 * 1024
MAX_PROJECT_TRIANGLES = 6_000_000  # a multi-plate project; one STL keeps MAX_TRIANGLES
_CONFIG_SUFFIXES = (".config", ".xml", ".json")
_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_COLOUR_RE = re.compile(r"#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
_CUSTOM_TYPES = {"0": "color_change", "1": "pause", "2": "tool_change", "3": "template",
                 "4": "custom"}
_SAFE_TYPES = frozenset({"color_change", "pause", "tool_change"})
_XML_MARKERS = (b"<!doctype", b"<!entity")


class SliceError(Exception):
    """Bad input or a slicer failure; the CLI exits 2."""


class UnreadableProject(SliceError):
    """The file is not a readable 3MF archive."""


# --- profile folders and presets -----------------------------------------------------------

def profiles_root() -> Path:
    env = os.environ.get("CTA_BAMBU_PROFILES")
    if env:
        return Path(env)
    app = Path(os.environ.get("CTA_BAMBU_STUDIO") or DEFAULT_APP)
    return app / "Contents" / "Resources" / "profiles" / "BBL"


def user_preset_dirs() -> list[Path]:
    env = os.environ.get("CTA_BAMBU_USER")
    if env:
        return [Path(env)]
    base = Path.home() / "Library" / "Application Support" / "BambuStudio" / "user"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir())


def _index(kind: str) -> dict[str, Path]:
    """name -> file for one preset kind. Bundled first, user presets replace by name."""
    found: dict[str, Path] = {}
    for base in [profiles_root(), *user_preset_dirs()]:
        folder = base / kind
        if not folder.is_dir():
            continue
        for file in sorted(folder.glob("*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get("name"), str):
                found[data["name"]] = file
    return found


def _check_name(name: object) -> str:
    if (not isinstance(name, str) or not name or "/" in name or "\\" in name or "\x00" in name
            or name.startswith(".")):
        raise SliceError(f"not a preset name: {clean_text(name)}")
    return name


def _read_preset(kind: str, name: str, index: dict[str, Path]) -> dict:
    file = index.get(name)
    if file is None:
        raise SliceError(f"no {kind} preset named {clean_text(name)}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SliceError(f"cannot read {kind} preset {clean_text(name)}") from e
    if not isinstance(data, dict):
        raise SliceError(f"cannot read {kind} preset {clean_text(name)}")
    return data


def _included(kind: str, preset: dict, index: dict[str, Path]) -> dict:
    """The values of the files a preset lists in `include`; the printers keep their G-code there."""
    names = preset.get("include") or []
    if not isinstance(names, list):
        raise SliceError(f"the include list of a {kind} preset is not a list")
    out: dict = {}
    for name in names:
        data = _read_preset(kind, _check_name(name), index)
        if data.get("inherits") or data.get("include"):
            raise SliceError(f"the include {clean_text(name)} has a parent or an include")
        out.update({k: v for k, v in data.items()
                    if k not in ("name", "type", "from", "instantiation", "setting_id")})
    return out


def resolve_preset(kind: Literal["machine", "process", "filament"], name: str) -> dict:
    """The preset flattened through its `inherits` chain: no `inherits`, `name` set.

    As in Bambu Studio, a preset's `include` files replace its parent's values, and its own
    values replace those.
    """
    if kind not in KINDS:
        raise SliceError(f"unknown preset kind {kind}")
    index = _index(kind)
    chain: list[dict] = []
    seen: set[str] = set()
    current = _check_name(name)
    while True:
        if current in seen:
            raise SliceError(f"preset inherit loop at {clean_text(current)}")
        seen.add(current)
        data = _read_preset(kind, current, index)
        chain.append(data)
        parent = data.get("inherits")
        if not parent:
            break
        current = _check_name(parent)
    flat: dict = {}
    for data in reversed(chain):
        flat.update(_included(kind, data, index))
        flat.update(data)
    flat.pop("inherits", None)
    flat.pop("include", None)
    flat["name"] = name
    return flat


def FORBIDDEN_KEY(key: str) -> bool:
    """True for a settings key that is never carried from a project or an override."""
    if not isinstance(key, str):
        return True
    k = key.lower()
    return ("gcode" in k or "post_process" in k or "filename_format" in k
            or k.startswith("print_host") or k.startswith("printhost_")
            or k.startswith("bed_custom_"))


# --- reading a 3MF -------------------------------------------------------------------------

def _too_large(name: str) -> SliceError:
    return SliceError(f"{clean_text(name, 120)} is too large to read")


class _Entries(dict):
    """Archive entries by name. Lookups ignore case, as Bambu's readers do."""

    def _key(self, name):
        if name in dict.keys(self):
            return name
        if isinstance(name, str):
            folded = name.casefold()
            for have in dict.keys(self):
                if have.casefold() == folded:
                    return have
        return name

    def get(self, name, default=None):
        return dict.get(self, self._key(name), default)

    def __contains__(self, name):
        return dict.__contains__(self, self._key(name))

    def __getitem__(self, name):
        return dict.__getitem__(self, self._key(name))


def _check_archive(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise SliceError("3MF has too many entries")
    seen: set[str] = set()
    by_name = _Entries()
    for info in infos:
        name = info.filename
        folded = name.casefold()
        if (folded in seen or name.startswith("/") or ".." in name or "\\" in name
                or "\x00" in name):
            raise SliceError(f"3MF has an unsafe entry name: {clean_text(name, 80)}")
        seen.add(folded)
        by_name[name] = info
    return by_name


def _scan(chunk: bytes, tail: bytes) -> bytes:
    window = (tail + chunk).lower()
    if b"\x00" in chunk or any(m in window for m in _XML_MARKERS):
        raise SliceError("XML with a DOCTYPE or ENTITY is not accepted")
    return window[-16:]


class _GuardedReader:
    """File-like wrapper: enforces a byte cap and refuses DOCTYPE/ENTITY while streaming."""

    def __init__(self, fh, name: str, cap: int, budget: list[int] | None = None):
        self.fh, self.name, self.cap, self.budget = fh, name, cap, budget
        self.count, self.tail = 0, b""

    def read(self, size: int = 65536) -> bytes:
        chunk = self.fh.read(size)
        self.count += len(chunk)
        if self.count > self.cap:
            raise _too_large(self.name)
        if self.budget is not None:
            self.budget[0] -= len(chunk)
            if self.budget[0] < 0:
                raise _too_large(self.name)
        self.tail = _scan(chunk, self.tail)
        return chunk


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, xml: bool) -> bytes:
    if info.file_size > MAX_CONFIG_BYTES:
        raise _too_large(info.filename)
    with zf.open(info) as fh:
        data = fh.read(MAX_CONFIG_BYTES + 1)
    if len(data) > MAX_CONFIG_BYTES:
        raise _too_large(info.filename)
    if xml:
        _scan(data, b"")
    return data


def _parse_xml(name: str, data: bytes) -> ET.Element:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise SliceError(f"{name} is not valid XML") from e
    for elem in root.iter():  # Bambu's readers ignore XML namespaces, so these reads do too
        if isinstance(elem.tag, str):
            elem.tag = elem.tag.rsplit("}", 1)[-1]
    return root


def _count_triangles(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: list[int],
                     total: list[int]) -> None:
    if info.file_size > MAX_MODEL_BYTES:
        raise _too_large(info.filename)
    with zf.open(info) as fh:
        reader = _GuardedReader(fh, info.filename, MAX_MODEL_BYTES, budget)
        try:
            for _event, elem in ET.iterparse(reader, events=("end",)):
                if elem.tag.rsplit("}", 1)[-1] == "triangle":
                    total[0] += 1
                    if total[0] > MAX_PROJECT_TRIANGLES:
                        raise _too_large(info.filename)
                    elem.clear()
        except ET.ParseError as e:
            raise SliceError(f"{info.filename} is not valid XML") from e


class PaintNumberError(SliceError):
    """A whole face is painted with a filament above 16."""


# Filament 17 is "EC"; from 18 on the code carries one or more leading "F" digits.
_PAINT_OVER_16 = re.compile(r"EC|[0-9A-E]F+C")


def _paint_slot(code: str) -> int | None:
    """A Bambu paint_color code to its filament slot; None when the code is unknown.

    Slot 1 is absent or "4" (Bambu writes "4" when it paints extruder 1), slot 2 is "8", and
    slot n >= 3 is the hex of n - 3 followed by "C".
    """
    if code in ("", "4"):
        return 1
    if code == "8":
        return 2
    match = re.fullmatch(r"([0-9A-D])C", code)
    return int(match.group(1), 16) + 3 if match else None


def painted_slots(path: Path) -> dict[int, int]:
    """Slot to triangle count for every triangle in the 3MF's model files."""
    counts: dict[int, int] = {}
    budget, total = [MAX_MODELS_TOTAL], [0]
    unknown = None
    try:
        with zipfile.ZipFile(path) as zf:
            by_name = _check_archive(zf)
            for name, info in by_name.items():
                if not name.lower().endswith(".model"):
                    continue
                if info.file_size > MAX_MODEL_BYTES:
                    raise _too_large(name)
                with zf.open(info) as fh:
                    reader = _GuardedReader(fh, name, MAX_MODEL_BYTES, budget)
                    for _event, elem in ET.iterparse(reader, events=("end",)):
                        if elem.tag.rsplit("}", 1)[-1] != "triangle":
                            continue
                        total[0] += 1
                        if total[0] > MAX_PROJECT_TRIANGLES:
                            raise _too_large(name)
                        slot = _paint_slot(elem.get("paint_color", ""))
                        if slot is None:
                            code = elem.get("paint_color", "")
                            if _PAINT_OVER_16.fullmatch(code):
                                raise PaintNumberError(f"{clean_text(name, 120)} has a paint "
                                                       "number above 16")
                            # read on: a number above 16 may follow a split code
                            unknown = unknown or (f"{clean_text(name, 120)} has an unknown "
                                                  f"paint_color: {clean_text(code, 20)}")
                        else:
                            counts[slot] = counts.get(slot, 0) + 1
                        elem.clear()
    except (zipfile.BadZipFile, ET.ParseError, OSError) as e:
        raise SliceError("not a readable 3MF archive") from e
    if unknown:
        raise SliceError(unknown)
    return counts


def assigned_filaments(path: Path) -> list[str]:
    """Each `extruder` value in a 3MF's model_settings.config, as written."""
    with zipfile.ZipFile(path) as zf:
        info = _check_archive(zf).get("Metadata/model_settings.config")
        if info is None:
            return []
        config = _parse_xml("model_settings.config", _read_entry(zf, info, True))
    return [meta.get("value", "").strip() for meta in config.iter("metadata")
            if meta.get("key") == "extruder"]


def _has_control(text: str) -> bool:
    return any(unicodedata.category(c) in _CONTROL_CATEGORIES for c in text)


_PLATE_GCODE_FILE = re.compile(r"Metadata/plate_[0-9]+\.gcode")


def _plate_gcode_file(elem: ET.Element) -> bool:
    """Bambu Studio records each sliced plate's G-code path; only that exact shape is allowed."""
    value = elem.get("value", "")
    return elem.get("key") == "gcode_file" and (
        value == "" or _PLATE_GCODE_FILE.fullmatch(value) is not None)


def _check_model_settings(root: ET.Element) -> tuple[list[dict], int]:
    for elem in root.iter("metadata"):
        key = elem.get("key", "")
        if FORBIDDEN_KEY(key) and not _plate_gcode_file(elem):
            raise SliceError(f"model_settings.config has a forbidden key: {clean_text(key)}")
        if key in ("name", "plater_name") and _has_control(elem.get("value", "")):
            raise SliceError("an object or plate name has a control character")
    objects = []
    for obj in root.findall("object"):
        try:
            oid = int(obj.get("id", ""))
        except ValueError as e:
            raise SliceError("model_settings.config has an object without a numeric id") from e
        name, extruder, has_extruder = "", None, False
        for meta in obj.findall("metadata"):
            if meta.get("key") == "name":
                name = meta.get("value", "")
            elif meta.get("key") == "extruder":
                text = meta.get("value", "").strip()
                extruder = int(text) if text.isascii() and text.isdigit() else None
                has_extruder = True
        entry = {"id": oid, "name": clean_text(name)}
        if has_extruder:
            entry["extruder"] = extruder
        objects.append(entry)
    return objects, len(root.findall("plate"))


def _check_ranges(root: ET.Element) -> None:
    for elem in root.iter():
        for attr in ("opt_key", "key"):
            key = elem.get(attr)
            if key is not None and FORBIDDEN_KEY(key):
                raise SliceError(f"layer_config_ranges.xml has a forbidden key: "
                                 f"{clean_text(key)}")


def _parse_custom(root: ET.Element) -> list[dict]:
    entries = []
    for elem in root.iter():
        if elem.tag not in ("layer", "code"):
            continue
        try:
            z = float(elem.get("top_z", elem.get("print_z", "")))
        except ValueError as e:
            raise SliceError("custom_gcode_per_layer.xml has an entry with no height") from e
        if not math.isfinite(z):
            raise SliceError("custom_gcode_per_layer.xml has an entry with no height")
        kind = _CUSTOM_TYPES.get(elem.get("type", ""), "custom")
        colour = elem.get("color", "")
        if elem.get("extra", "") != "" or (colour != "" and not _COLOUR_RE.fullmatch(colour)):
            kind = "custom"
        entries.append({"z": z, "type": kind, "gcode": elem.get("gcode", "").strip()})
    return entries


def _printer_of(settings: dict) -> str | None:
    model = settings.get("printer_model")
    if isinstance(model, str):
        short = model.removeprefix("Bambu Lab ").strip()
        if short in ("P2S", "H3C"):
            return short
    return None


def _post_process_set(value: object) -> bool:
    if isinstance(value, str):
        return value.strip() != ""
    if isinstance(value, list):
        return any(_post_process_set(v) for v in value)
    return value not in (None, False, 0)


def read_project(path: Path) -> dict | None:
    """The project a 3MF carries, or None for a model-only file. Refuses anything unsafe."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise UnreadableProject(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e
    with zf:
        by_name = _check_archive(zf)
        budget, total = [MAX_MODELS_TOTAL], [0]
        for name, info in by_name.items():
            if name.endswith(".model"):
                _count_triangles(zf, info, budget, total)

        def xml_entry(name: str) -> ET.Element | None:
            info = by_name.get("Metadata/" + name)
            return None if info is None else _parse_xml(name, _read_entry(zf, info, True))

        for name, info in by_name.items():
            if (name.startswith("Metadata/") and name.endswith(_CONFIG_SUFFIXES)
                    and info.file_size > MAX_CONFIG_BYTES):
                raise _too_large(name)
        objects: list[dict] = []
        plates = 0
        root = xml_entry("model_settings.config")
        if root is not None:
            objects, plates = _check_model_settings(root)
        root = xml_entry("custom_gcode_per_layer.xml")
        custom = _parse_custom(root) if root is not None else []
        root = xml_entry("layer_config_ranges.xml")
        if root is not None:
            _check_ranges(root)
        info = by_name.get("Metadata/project_settings.config")
        settings = None
        if info is not None:
            try:
                settings = json.loads(_read_entry(zf, info, False))
            except ValueError as e:
                raise SliceError("project_settings.config is not valid JSON") from e
            if not isinstance(settings, dict):
                raise SliceError("project_settings.config is not a settings object")
            if _post_process_set(settings.get("post_process")):
                raise SliceError("the project sets post_process, which would run a script")
    if settings is None:
        refuse_custom_gcode({"custom_gcode": custom}, {})
        return None
    diffs = settings.get("different_settings_to_system")
    changed: list[str] = []
    for entry in diffs if isinstance(diffs, list) else []:
        for key in str(entry).split(";"):
            if key and key not in changed:
                changed.append(key)
    return {
        "settings": settings, "changed": changed, "objects": objects, "plates": plates,
        "printer": _printer_of(settings),
        "process": clean_text(settings.get("print_settings_id")) or "",
        "custom_gcode": custom, "ranges": _RANGES_ENTRY in by_name,
    }


def triangle_count(path: Path) -> int:
    """The triangles in every `.model` entry of a 3MF."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise UnreadableProject(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e
    with zf:
        budget, total = [MAX_MODELS_TOTAL], [0]
        for name, info in _check_archive(zf).items():
            if name.endswith(".model"):
                _count_triangles(zf, info, budget, total)
    return total[0]


def _build_order(zf: zipfile.ZipFile, by_name: dict[str, zipfile.ZipInfo]) -> list[int]:
    """The distinct object ids of `3D/3dmodel.model`'s build items, in order of first appearance.

    Bambu Studio numbers height ranges by an object's position in this list, from 1.
    """
    name = "3D/3dmodel.model"
    info = by_name.get(name)
    if info is None:
        return []
    if info.file_size > MAX_MODEL_BYTES:
        raise _too_large(name)
    ids: dict[int, None] = {}
    in_build = False
    with zf.open(info) as fh:
        reader = _GuardedReader(fh, name, MAX_MODEL_BYTES, [MAX_MODELS_TOTAL])
        try:
            for event, elem in ET.iterparse(reader, events=("start", "end")):
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag == "build":
                    in_build = event == "start"
                elif event == "start":
                    continue
                elif tag == "item" and in_build:
                    ids[int(elem.get("objectid", ""))] = None
                elif tag in ("vertex", "triangle", "object"):
                    elem.clear()
        except ET.ParseError as e:
            raise SliceError(f"{name} is not valid XML") from e
        except ValueError as e:
            raise SliceError(f"{name} has a build item without a numeric objectid") from e
    return list(ids)


def _file_settings(path: Path, include_ranges: bool) -> list[tuple[str, str, str]]:
    """`(part, key, value)` for each setting an object, a part or a height range carries."""
    out: list[tuple[str, str, str]] = []
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise UnreadableProject(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e
    with zf:
        by_name = _check_archive(zf)

        def root_of(name: str) -> ET.Element | None:
            info = by_name.get("Metadata/" + name)
            return None if info is None else _parse_xml(name, _read_entry(zf, info, True))

        labels: dict[str, str] = {}  # by object id
        root = root_of("model_settings.config")
        for index, obj in enumerate([] if root is None else root.findall("object"), 1):
            own = {m.get("key"): m.get("value") for m in obj.findall("metadata")}
            label = own.get("name") or f"object {index}"
            labels[obj.get("id", "")] = label
            out += [(label, k, v) for k, v in own.items() if k and v is not None]
            for part in obj.findall("part"):
                meta = {m.get("key"): m.get("value") for m in part.findall("metadata")}
                out += [(meta.get("name") or label, k, v)
                        for k, v in meta.items() if k and v is not None]
        root = root_of("layer_config_ranges.xml") if include_ranges else None
        order = [] if root is None else _build_order(zf, by_name)
        for obj in [] if root is None else root.findall("object"):
            # ranges are numbered by the object's position in the build list, from 1
            text = obj.get("id", "")
            n = int(text) if text.isascii() and text.isdigit() and len(text) < 10 else 0
            label = labels.get(str(order[n - 1])) if 1 <= n <= len(order) else None
            label = label or f"object {clean_text(text, 20)}"
            out += [(label, o.get("opt_key"), o.text or "")
                    for o in obj.iter("option") if o.get("opt_key")]
    return out


def part_settings(path: Path, applied: list[dict], *, include_ranges: bool) -> list[dict]:
    """The file's own object, part and range settings that replace a value in `applied`."""
    if Path(path).suffix.lower() != ".3mf":
        return []
    ours = {e["key"]: e for e in applied}
    out: list[dict] = []
    seen = set()
    for part, key, value in _file_settings(path, include_ranges):
        entry = ours.get(key)
        if entry is None or _same_setting(entry["value"], value):
            continue
        found = {"part": clean_text(part), "key": key, "value": clean_text(value),
                 "replaces": entry["value"], "source": entry["source"]}
        if (found["part"], key, found["value"]) not in seen:
            seen.add((found["part"], key, found["value"]))
            out.append(found)
    return out


def _z_text(z: float) -> str:
    return f"{z:g}"


def refuse_custom_gcode(project: dict, machine: dict) -> None:
    """Refuse any per-layer entry that is not a plain pause, colour change or tool change.

    A pause may carry a `gcode` only when it equals the machine preset's own pause G-code.
    """
    pause = str(machine.get("machine_pause_gcode") or "").strip()
    bad = []
    for entry in project.get("custom_gcode") or []:
        kind, gcode = entry.get("type"), str(entry.get("gcode") or "").strip()
        if kind not in _SAFE_TYPES:
            bad.append(entry["z"])
        elif gcode and not (kind == "pause" and gcode == pause):
            bad.append(entry["z"])
    if bad:
        heights = ", ".join(_z_text(z) for z in bad)
        raise SliceError(f"the project has custom G-code at layer heights {heights}")


# --- retarget ------------------------------------------------------------------------------

_RESERVED_KEYS = frozenset({"name", "inherits"})
_FILAMENT_TYPES = ("PETG", "PLA", "ABS", "ASA", "TPU", "PVA", "PET", "PC", "PA")


def baseline_printer(project: dict | None, chosen: str) -> str:
    """The printer a baseline (`--as-is`) slice targets: the project's own if it is P2S or H3C."""
    return (project or {}).get("printer") or chosen


def _exact_filament(index: dict, name: str, printer: str) -> str | None:
    """The preset `name` means on this printer, or None."""
    base = name.split(" @BBL ")[0].strip()
    bases = [f"{base} @BBL {printer}", f"{base} @BBL {printer} 0.4 nozzle"]
    if " @BBL " not in name:
        bases.append(name)
    return next((c for c in bases if c in index and not c.startswith(".")), None)


def _generic_filament(index: dict, kind: str, printer: str) -> str | None:
    names = (f"Generic {kind} @BBL {printer}", f"Generic {kind} @BBL {printer} 0.4 nozzle")
    return next((c for c in names if c in index), None)


def _filament_preset(name: str, printer: str, kind: str | None) -> tuple[dict, bool]:
    """Resolve a filament for the printer. Returns the preset and whether it was substituted."""
    index = _index("filament")
    found = _exact_filament(index, name, printer)
    if found:
        return resolve_preset("filament", found), False
    if kind is None:
        base = name.split(" @BBL ")[0]
        kind = next((t for t in _FILAMENT_TYPES if t in base.upper().split()), None)
    found = _generic_filament(index, kind, printer) if kind else None
    if found:
        return resolve_preset("filament", found), True
    raise SliceError(f"no filament preset for {clean_text(name)} on {printer}")


# a fibre-filled filament, however it is written
_FIBRE_RE = re.compile(r"\b(CF|GF)\d*\b|CARBON|GLASS|FIBER|FIBRE")


def stated_material(name: str, printer: str) -> dict:
    """A material the owner stated, as `{"preset", "type", "substituted"}` for this printer.

    The exact preset wins, else `Generic <TYPE>` for the one known type the name holds as a word.
    """
    index = _index("filament")
    found, kind, swapped = _exact_filament(index, name, printer), None, False
    if not found:
        # "PLA CF" is PLA-CF: a fibre filament must never slice as the plain type
        base = re.sub(r"\s+(CF|GF)\b", r"-\1", name.split(" @BBL ")[0].upper())
        words = base.split()
        kinds = {w for w in words if w in KNOWN_MATERIALS}
        fibre = _FIBRE_RE.search(base) and not any("-CF" in k for k in kinds)
        if len(kinds) == 1 and not fibre:
            kind = kinds.pop()
            found, swapped = _generic_filament(index, kind, printer), len(words) > 1
    if not found:
        raise SliceError(f"no filament preset for {clean_text(name, 80)} on {printer}")
    preset = resolve_preset("filament", found)
    if kind is None:
        value = preset.get("filament_type")
        value = value[0] if isinstance(value, list) and value else value
        if not isinstance(value, str) or not value:
            raise SliceError(f"the preset {clean_text(found, 80)} has no filament type")
        kind = clean_text(value, 40)
    return {"preset": preset, "type": kind, "substituted": swapped}


def find_material(name: str) -> dict:
    """`stated_material` before the printer is chosen: the first of P2S, H3C that has it."""
    try:
        return stated_material(name, "P2S")
    except SliceError:
        return stated_material(name, "H3C")


def _diff_entries(settings: dict) -> tuple[list[str], list[list[str]], list[str]]:
    """Split `different_settings_to_system` into process, per-filament and machine key lists."""
    diffs = settings.get("different_settings_to_system")
    diffs = diffs if isinstance(diffs, list) else []
    count = len(settings.get("filament_settings_id") or [])
    split = [[k for k in str(e).split(";") if k] for e in diffs]
    process = split[0] if split else []
    filaments = split[1:1 + count]
    machine = [k for e in split[1 + count:] for k in e]
    return process, filaments, machine


VARIANTS = "filament_extruder_variant"
# Process keys the system presets leave out, kept from a designer only with one of these values.
_PRESET_OPTIONAL = {
    "brim_type": frozenset({"auto_brim", "brim_ears", "painted", "outer_only", "inner_only",
                            "outer_and_inner", "no_brim"}),
}


def _own_values(settings: dict, key: str, i: int, count: int, flat: dict) -> list:
    """Filament `i`'s values of a project setting, in the shape its new preset `flat` uses.

    A project holds one value, or one for each extruder variant, for each filament in turn, and
    `filament_self_index` names the filament of each. The values are matched by variant name, and
    the first one fills a variant the project lacks.
    """
    owners = settings.get("filament_self_index")

    def block(values: object) -> list:
        if not isinstance(values, list) or not count or i >= count:
            return []
        if isinstance(owners, list) and len(owners) == len(values):
            return [v for v, owner in zip(values, owners) if str(owner) == str(i + 1)]
        if len(values) % count:
            return []
        m = len(values) // count
        return values[i * m:(i + 1) * m]

    own = block(settings[key]) or settings[key][:1]
    preset, variants = flat[key], flat.get(VARIANTS)
    size = len(preset) if isinstance(preset, list) else 1
    have = block(settings.get(VARIANTS))
    if (own and isinstance(variants, list) and len(variants) == size
            and len(have) == len(own)):
        return [own[have.index(v)] if v in have else own[0] for v in variants]
    return own if len(own) == size else own[:1] * size


def retarget(project: dict | None, printer: str, process: str,
             filaments: list[str] | None = None, colours: list[str] | None = None) -> dict:
    """The system presets for `printer` plus the project's safe changes (see Global Constraints).

    `filaments` is needed when the project names none; there is no default material. `colours`,
    in filament order, replaces the project's own filament colors.
    """
    if printer not in ("P2S", "H3C"):
        raise SliceError(f"unknown printer preset {clean_text(printer)}")
    machine = resolve_preset("machine", f"Bambu Lab {printer} 0.4 nozzle")
    flat_process = resolve_preset("process", process)
    settings = project["settings"] if project else {}
    ids = settings.get("filament_settings_id")
    ids = ids if isinstance(ids, list) and ids else None
    names = list(filaments) if filaments else [str(i) for i in ids or []]
    if not names:
        raise SliceError("no filament is named for this slice")
    types = settings.get("filament_type")
    types = types if isinstance(types, list) else []
    if colours is None:
        colours = settings.get("filament_colour")
        colours = colours if isinstance(colours, list) else []
    proc_keys, fil_keys, machine_keys = _diff_entries(settings)

    kept: dict = {}
    dropped: list[str] = []

    def drop(key: str) -> None:
        key = clean_text(key, 80)
        if key not in dropped:
            dropped.append(key)

    def show(value: object) -> object:
        if isinstance(value, str):
            return clean_text(value, 200)
        return [show(v) for v in value] if isinstance(value, list) else value

    for key in proc_keys:
        if key in _PRESET_OPTIONAL and settings.get(key) in _PRESET_OPTIONAL[key]:
            flat_process[key] = settings[key]  # valid process key that presets leave out
            kept[key] = settings[key]
            continue
        if (FORBIDDEN_KEY(key) or key in _RESERVED_KEYS or key not in flat_process
                or key not in settings):
            drop(key)
        else:
            flat_process[key] = settings[key]
            kept[clean_text(key, 80)] = show(settings[key])
    for key in machine_keys:
        drop(key)

    substituted: list[dict] = []
    flat_filaments: list[dict] = []
    for i, name in enumerate(names):
        kind = types[i] if i < len(types) and isinstance(types[i], str) else None
        flat, swapped = _filament_preset(name, printer, kind)
        if swapped:
            substituted.append({"from": clean_text(name), "to": flat["name"]})
        for key in fil_keys[i] if i < len(fil_keys) else []:
            value = settings.get(key)
            if (FORBIDDEN_KEY(key) or key in _RESERVED_KEYS or key == VARIANTS
                    or key not in flat or key not in settings):
                drop(key)
                continue
            if isinstance(value, list):
                value = _own_values(settings, key, i, len(ids or []), flat)
            flat[key] = value
            kept[clean_text(key if i == 0 else f"{key}@{i + 1}", 80)] = show(value)
        colour = colours[i] if i < len(colours) else None
        if isinstance(colour, str) and _COLOUR_RE.fullmatch(colour):
            flat["filament_colour"] = [colour]
        flat_filaments.append(flat)
    return {"machine": machine, "process": flat_process, "filaments": flat_filaments,
            "kept": kept, "dropped": dropped, "substituted": substituted}


# --- value helpers ---------------------------------------------------------------------------

def _number(value: object) -> float | None:
    try:
        return float(str(value).strip().rstrip("%"))
    except ValueError:
        return None


def _format(number: float) -> str:
    return f"{round(number, 1):g}"


def _shaped(old: object, value: object) -> object:
    """`value` in the shape of `old`: a list is refilled to its length, a scalar stays text."""
    if isinstance(old, list):
        if isinstance(value, list):
            return [str(v) for v in value]
        return [str(value)] * max(len(old), 1)
    return str(value) if not isinstance(value, list) else str(value[0])


def _shown(value: object) -> str:
    items = value if isinstance(value, list) else [value]
    texts = [str(v) for v in items]
    return texts[0] if len(set(texts)) == 1 else ",".join(texts)


# --- settings from facts ---------------------------------------------------------------

CONDITION_TOKENS = frozenset({"quality", "balanced", "speed", "decorative", "functional",
                              "load_bearing", "figure", "visible_top", "supports_on", "child"})
JOB_FIELDS = frozenset({"process_preset", "curr_bed_type", "printer_default", "printer_alternate",
                        "printer_max_filaments", "printer_max_axis_mm",
                        "printer_alternate_materials"})
BEDS = ("Textured PEI Plate", "Cool Plate", "Engineering Plate", "High Temp Plate",
        "Supertack Plate")
PRINTERS: dict[str, dict] = {
    "Vulcan": {"preset": "P2S", "model": "N7", "slots": 4, "external": 1,
               "toolheads": "one",
               "reason": "The P2S: four AMS slots and one external spool; the default printer."},
    "Daedalus": {"preset": "H3C", "model": "N10", "slots": 9, "external": 0,
                 "toolheads": "per_slot",
                 "reason": "The H3C: nine slots and a larger build volume; "
                           "used for big or many-colour jobs."},
}
_KEY_RE = re.compile(r"[a-z][a-z0-9_]*(?:@[A-Za-z0-9_ ]+)?")
_GUARDED = ("wall_loops", "sparse_infill_density")
_STRICT = frozenset({"functional", "load_bearing"})


class FactConflict(SliceError):
    """Two facts of equal weight disagree; the run stops."""


PresetConflict = FactConflict


def _text_problem(row: dict) -> str | None:
    """Why a row can never be used, whatever the job: a forbidden or malformed key or value."""
    field = row.get("config_key")
    value, rel = row.get("value"), row.get("relative_to")
    if not isinstance(field, str) or value is None or isinstance(value, (list, dict)):
        return "bad row"
    for key in (field, rel):
        if key is not None and (not isinstance(key, str) or FORBIDDEN_KEY(key)
                                or key in ("name", "inherits")):
            return "forbidden key"
    if any(_has_control(str(x)) for x in (field, value, rel) if x is not None):
        return "control character in row"
    if row.get("tab") == "Job":
        return None if field in JOB_FIELDS else "not a job field"
    if not _KEY_RE.fullmatch(field) or (rel is not None and not _KEY_RE.fullmatch(rel)):
        return "not a process key"
    if (rel is None) != (row.get("relation") is None) or row.get("relation") not in (
            None, "offset", "factor"):
        return "bad relative row"
    return None


KNOWN_MATERIALS = ["PLA", "PETG", "ABS", "ASA", "TPU", "PC", "PA", "PVA", "HIPS", "PET",
                   "PLA-CF", "PETG-CF", "PA-CF"]
ROLES = ("model", "support", "support_interface", "prime_tower")


def _setting_list(settings: dict, key: str) -> list:
    value = settings.get(key)
    return value if isinstance(value, list) else [] if value is None else [value]


def _slot_index(value: object, count: int) -> int | None:
    text = str(value).strip()
    n = int(text) if text.isascii() and text.isdigit() else 0
    return n if 1 <= n <= count else None


def job_context(project: dict | None, printer: str, tokens: set[str],
                techniques: set[str]) -> dict:
    """What a job is, as the matcher sees it: printer, nozzle, material per slot and role."""
    settings = (project or {}).get("settings") or {}
    objects = (project or {}).get("objects") or []
    name = clean_text(printer, 80) or ""
    toolheads = (PRINTERS.get(name) or {}).get("toolheads")
    nozzle = None
    for item in _setting_list(settings, "nozzle_diameter")[:1]:
        n = _number(item)
        nozzle = n if n is not None and math.isfinite(n) and n > 0 else None
    presets = _setting_list(settings, "filament_settings_id")
    types = _setting_list(settings, "filament_type")
    vendors = _setting_list(settings, "filament_vendor")
    count = len(presets)
    roles: dict[int, list[str]] = {}

    def give(slot: int | None, role: str) -> None:
        if slot is not None and role not in roles.setdefault(slot, []):
            roles[slot].append(role)

    # An object with no extruder metadata prints on slot 1.
    models = {_slot_index(1 if o.get("extruder") is None else o["extruder"], count)
              for o in objects}
    models.discard(None)
    if not models and count:
        models = {1}
    for slot in models:
        give(slot, "model")
    for role, key in (("support", "support_filament"),
                      ("support_interface", "support_interface_filament")):
        own = str(settings.get(key, "0")).strip() in ("", "0")
        for slot in sorted(models) if own else [_slot_index(settings.get(key), count)]:
            give(slot, role)
    if str(settings.get("enable_prime_tower", "0")).strip() == "1":
        for slot in sorted(roles):
            give(slot, "prime_tower")
    materials = []
    for slot in sorted(roles):
        kind = clean_text(types[slot - 1], 40) if slot <= len(types) else None
        preset = clean_text(presets[slot - 1], 80)
        materials.append({
            "slot": slot, "preset": preset, "filament": preset,
            "material": kind if kind in KNOWN_MATERIALS else "unknown",
            "vendor": clean_text(vendors[slot - 1], 80) if slot <= len(vendors) else None,
            "roles": roles[slot], "head": 1 if toolheads != "per_slot" else slot})
    shared = set()
    for i, one in enumerate(materials):
        for two in materials[i + 1:]:
            if one["head"] == two["head"] and one["filament"] != two["filament"]:
                for r1 in one["roles"]:
                    for r2 in two["roles"]:
                        shared.add("+".join(sorted((r1, r2))))
    return {"printer": name, "toolheads": toolheads, "nozzle_mm": nozzle, "materials": materials,
            "shared": shared, "techniques": set(techniques), "tokens": set(tokens)}


def _unmet(cond: dict, ctx: dict) -> str | None:
    """Why one condition does not hold for this job, or None when it holds."""
    key, role = cond.get("key"), cond.get("role")
    value = str(cond.get("value"))
    low = value.lower()
    if key == "printer":
        ok = str(ctx.get("printer") or "").lower() == low
    elif key == "toolheads":
        ok = str(ctx.get("toolheads") or "").lower() == low
    elif key == "nozzle_mm":
        loaded = ctx.get("nozzle_mm")
        n = _number(value)
        if n is None or not math.isfinite(n):
            return "bad nozzle"
        if loaded is not None and abs(n - loaded) < 1e-6:
            return None
        now = f"{loaded:g} mm" if loaded is not None else "unknown"
        return f"nozzle {n:g} mm is not the loaded nozzle ({now})"
    elif key in ("material", "filament"):
        ok = any(str(m.get(key) or "").lower() == low and (role is None or role in m["roles"])
                 for m in ctx.get("materials") or ())
    elif key == "shared_nozzle":
        ok = value in (ctx.get("shared") or ())
    elif key == "technique":
        ok = value in (ctx.get("techniques") or ())
    elif key == "job":
        # supports_on depends on the process, not the job: apply_facts decides it
        ok = value == "supports_on" or value in (ctx.get("tokens") or ())
    else:
        return "unknown condition"
    if ok:
        return None
    where = f" {role}" if role else ""
    return f"needs {clean_text(key, 40)}{where} {clean_text(value, 80)}"


def _skip(row: dict, reason: str) -> dict:
    return {"id": row.get("id"),
            "field": clean_text(row.get("config_key"), 80), "reason": reason}


def match_facts(facts: list[dict], conditions: dict[int, list[dict]],
                ctx: dict) -> tuple[list[dict], list[dict]]:
    """Split facts into those that fit this job and those skipped with a reason."""
    matched, skipped = [], []
    for row in facts:
        if (row.get("kind") != "setting" or row.get("when_set") != "before_slice"
                or row.get("superseded_by") is not None):
            continue
        if row.get("needs_review"):
            skipped.append(_skip(row, "needs review"))
            continue
        problem = _text_problem(row)
        if problem:
            skipped.append(_skip(row, problem))
            continue
        reasons = [r for c in conditions.get(row["id"], ()) if (r := _unmet(c, ctx))]
        if reasons:
            skipped.append(_skip(row, reasons[0]))
            continue
        matched.append(row)
    return matched, skipped


def candidate_techniques(techniques: list[dict], conditions: dict[int, list[dict]],
                         ctx: dict) -> list[dict]:
    """Techniques whose own conditions (not the technique itself) hold for this job."""
    return [t for t in techniques
            if not any(_unmet(c, ctx) for c in conditions.get(t["id"], ())
                       if c.get("key") != "technique")]


def _weight(row: dict, conditions: dict[int, list[dict]]) -> tuple[int, int]:
    conds = conditions.get(row.get("id"), ())
    return (int(any(c.get("key") == "technique" for c in conds)),
            sum(2 if c.get("key") == "filament" else 1 for c in conds))


def _pick(rows: list[dict], rank) -> dict:
    """The highest-ranked row; equal rank with different values is a conflict."""
    best = max(rank(r) for r in rows)
    top = [r for r in rows if rank(r) == best]
    first = top[0]
    for other in top[1:]:
        if ((str(other["value"]), other.get("relative_to"), other.get("relation"))
                != (str(first["value"]), first.get("relative_to"), first.get("relation"))):
            ids = ", ".join(f"#{r['id']}" for r in top)
            key = clean_text(first.get("config_key"), 80)
            raise FactConflict(f"facts {ids} disagree on {key}; supersede one of them")
    return first


def winners(matched: list[dict], conditions: dict[int, list[dict]]) -> dict[str, dict]:
    """The winning fact for each config_key: technique facts first, then the heaviest."""
    groups: dict[str, list[dict]] = {}
    for row in matched:
        groups.setdefault(row["config_key"], []).append(row)
    return {key: _pick(rows, lambda r: _weight(r, conditions)) for key, rows in groups.items()}


def _is_supports_on(row: dict, conditions: dict[int, list[dict]]) -> bool:
    return any(c.get("key") == "job" and c.get("value") == "supports_on"
               for c in conditions.get(row.get("id"), ()))


def slice_winners(matched: list[dict], conditions: dict[int, list[dict]]) -> dict[str, dict]:
    """The process facts `apply_facts` runs: one winner per config_key.

    A fact with the condition `job supports_on` is picked among its own kind. It keeps the plain
    winner for the same key as `fallback`, which applies when supports are off.
    """
    process = [r for r in matched if r.get("tab") != "Job"]
    plain = [r for r in process if not _is_supports_on(r, conditions)]
    out = winners(plain, conditions)
    for key, row in winners([r for r in process if _is_supports_on(r, conditions)],
                            conditions).items():
        plain_row = out.get(key)
        if plain_row is not None and _weight(row, conditions)[0] < _weight(plain_row, conditions)[0]:
            continue  # a lower tier never replaces the plain winner (a technique outranks it)
        out[key] = {**row, "supports_on": True, "fallback": plain_row}
    return out


def _job_problem(field: str, value: str) -> str | None:
    if field in ("printer_default", "printer_alternate") and value not in PRINTERS:
        return "is not a known printer"
    if field == "curr_bed_type" and value not in BEDS:
        return "is not a known plate"
    if field == "printer_max_filaments" and not (value.isascii() and value.isdigit() and int(value) > 0):
        return "is not a whole number"
    if field == "printer_max_axis_mm":
        n = _number(value)
        if not value.isascii() or n is None or not math.isfinite(n) or n <= 0:
            return "is not a positive number"
    if field == "process_preset" and not _NAME_RE.fullmatch(value):
        return "is not a preset name"
    return None


def job_winners(matched: list[dict], conditions: dict[int, list[dict]]) -> dict[str, dict]:
    """The winning fact for each job field among matched facts."""
    return winners([r for r in matched if r.get("tab") == "Job" and r["config_key"] in JOB_FIELDS],
                   conditions)


def job_values(chosen: dict[str, dict]) -> dict[str, str]:
    """The value of each winning job fact, checked."""
    out = {}
    for field, row in chosen.items():
        value = str(row["value"]).strip()
        problem = _job_problem(field, value)
        if problem:
            raise SliceError(f"fact #{row['id']}: {clean_text(field, 40)} "
                             f"{clean_text(value, 40)} {problem}")
        out[field] = value
    return out


def _result(number: float) -> str | None:
    """A computed value as text: 3 decimals, no exponent, no trailing zeros; None below 0."""
    rounded = round(number, 3)
    if rounded < 0:
        return None
    if rounded == 0:
        return "0"
    return format(rounded, "f").rstrip("0").rstrip(".")


def _relative(process: dict, row: dict) -> tuple[object, str | None]:
    """(new value, None) for a relative row, or (None, reason) when the base cannot be used."""
    key, base_key = row["config_key"], row["relative_to"]
    amount = _number(row["value"])
    if amount is None or not math.isfinite(amount):
        return None, "bad number"
    raw = process.get(base_key)
    items = raw if isinstance(raw, list) else [raw]
    base = _numbers(raw) if raw is not None else []
    if not items or len(base) != len(items):
        return None, f"{clean_text(base_key, 40)} is missing or not a number"
    if row["relation"] == "factor" and base_key == key:
        scaled = [_result(n * amount) for n in base]
        if None in scaled:
            return None, "result would be below 0"
        return (scaled if isinstance(raw, list) else scaled[0]), None
    if len(set(base)) != 1:
        return None, f"{clean_text(base_key, 40)} has different values"
    result = _result(base[0] + amount if row["relation"] == "offset" else base[0] * amount)
    if result is None:
        return None, "result would be below 0"
    return result, None


def _applied_entry(row: dict, key: str, value: object) -> dict:
    return {"key": key, "value": _shown(value),
            "reason": clean_text(row.get("notes") or row.get("name"), 200),
            "source": f"fact #{row['id']}", "name": clean_text(row.get("name"), 80),
            "fact": row["id"], "config_key": key, "label": clean_text(row.get("label"), 80),
            "maturity": row.get("maturity")}


def apply_facts(process: dict, winners: dict[str, dict], *, kept: list[str], keep_designer: bool,
                tokens: set[str] = frozenset()) -> tuple[dict, list[dict], list[dict]]:
    """Apply the winning facts to a flat process. Returns the process, what applied, what skipped.

    `tokens` are the run's condition tokens; a fact under `functional` or `load_bearing` never
    lowers a designer's wall count or infill.
    """
    out = dict(process)
    applied: list[dict] = []
    skipped: list[dict] = []
    kept_keys = set(kept)
    plain: list[dict] = []
    support: list[dict] = []

    def admit(row: dict, into: list[dict]) -> None:
        problem = _text_problem(row)
        if problem:
            skipped.append(_skip(row, problem))
        elif row.get("tab") != "Job":  # job facts are read by job_values, not written here
            into.append(row)

    for row in winners.values():
        if row.get("supports_on"):
            admit(row, support)
            if row.get("fallback") is not None:
                admit(row["fallback"], plain)
        else:
            admit(row, plain)

    def run(group: list[dict]) -> None:
        for row in group:
            field = row["config_key"]
            if field in kept_keys and keep_designer:
                skipped.append(_skip(row, "designer value kept"))
                continue
            if field not in out and field != "brim_type":
                skipped.append(_skip(row, "not in this process"))
                continue
            if row.get("relation"):
                value, why = _relative(out, row)
                if why:
                    skipped.append(_skip(row, why))
                    continue
            else:
                value = row["value"]
            if field in _GUARDED and set(tokens) & _STRICT:
                have, want = _numbers(out.get(field)), _number(value)
                if want is not None and have and want < max(have):
                    skipped.append(_skip(row, "designer value is higher"))
                    continue
            out[field] = _shaped(out[field], value) if field in out else str(value)
            for old in [a for a in applied if a["key"] == field]:
                skipped.append({"id": old["fact"], "field": clean_text(field, 80),
                                "reason": f"replaced by supports_on fact #{row['id']}"})
            applied[:] = [a for a in applied if a["key"] != field]
            applied.append(_applied_entry(row, field, out[field]))

    # Two passes: a supports_on fact runs after the plain facts, so it wins for the same key.
    run(plain)
    if str(out.get("enable_support")).strip() == "1":
        run(support)
    else:
        skipped.extend(_skip(r, "supports are off") for r in support)
    return out, applied, skipped


def process_name(job: dict[str, str], printer_preset: str) -> str:
    """The system process preset the job's `process_preset` row picks for this printer."""
    name = job.get("process_preset")
    if not name:
        raise SliceError("no process_preset row matches this run")
    return f"{name} @BBL {printer_preset}"


def choose_printer(needs: dict, job: dict[str, str]) -> dict:
    """The default printer unless the job needs more filaments, a listed material or more room."""
    for field in ("printer_default", "printer_alternate", "printer_max_filaments",
                  "printer_max_axis_mm"):
        if not job.get(field):
            raise SliceError(f"no {field} row matches this run")
    default, alternate = job["printer_default"], job["printer_alternate"]
    for name in (default, alternate):
        if name not in PRINTERS:
            raise SliceError(f"unknown printer {clean_text(name, 40)}")
    limit, axis = int(job["printer_max_filaments"]), float(job["printer_max_axis_mm"])
    reasons = []
    filaments = needs.get("filaments") or 0
    if filaments > limit:
        reasons.append(f"{filaments} filaments is more than the {limit} slots on {default}")
    special = {m.strip().upper() for m in (job.get("printer_alternate_materials") or "").split(",")
               if m.strip()}
    for kind in needs.get("types") or []:
        if str(kind).upper() in special:
            reasons.append(f"{str(kind).upper()} needs {alternate}")
            break
    size = [v for v in needs.get("size_mm") or [] if _is_number(v)]
    if any(v > axis for v in size):
        reasons.append(f"a part is longer than {axis:g} mm in one axis")
    if reasons:
        name = alternate
    else:
        name = default
        reasons.append(f"nothing needs more than {default}: {PRINTERS[name]['reason']}")
    return {"printer": name, "model": PRINTERS[name]["model"], "reasons": reasons}


# --- running the slicer --------------------------------------------------------------------

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]*")
_LOG_TAIL = 300
_GCODE_HEAD_BYTES = 1024 * 1024
_LAYERS_RE = re.compile(r"^;\s*total layer number:\s*(\d+)", re.IGNORECASE)
_SUPPORT_KEYS = ("Support", "Support interface", "Support transition")


def _app() -> Path:
    return Path(os.environ.get("CTA_BAMBU_STUDIO") or DEFAULT_APP)


def slicer_version() -> str | None:
    """The installed Bambu Studio's `CFBundleShortVersionString`, or None when unreadable."""
    try:
        with open(_app() / "Contents" / "Info.plist", "rb") as fh:
            value = plistlib.load(fh).get("CFBundleShortVersionString")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    return clean_text(value, 40) if isinstance(value, str) and value else None


def _bare_name(name: str) -> str:
    if (not isinstance(name, str) or not _NAME_RE.fullmatch(name) or ".." in name
            or not name.endswith(".3mf")):
        raise SliceError("the sliced file name must be a bare file name ending in .3mf")
    return name


def _argv_path(path: Path) -> str:
    text = str(Path(path).resolve())
    if ";" in text:
        raise SliceError(f"a semicolon in a path is not accepted: {clean_text(text, 80)}")
    return text


def _log_tail(log: Path) -> str:
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return clean_text(" ".join(text.split()[-40:]), _LOG_TAIL) or ""


def _read_result_json(outdir: Path) -> dict | None:
    path = Path(outdir) / "result.json"
    try:
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise _too_large("result.json")
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError as e:
        raise SliceError("result.json is not valid JSON") from e
    return data if isinstance(data, dict) else None


def has_core(settings: dict) -> bool:
    """True when the settings name the printer and process and list the filaments alike."""
    lists = [settings.get(k) for k in
             ("filament_settings_id", "filament_colour", "filament_type")]
    return (all(isinstance(settings.get(k), str) and settings[k]
                for k in ("printer_settings_id", "print_settings_id", "printer_model"))
            and all(isinstance(v, list) and v for v in lists)
            and len({len(v) for v in lists}) == 1)


def is_full(settings: object) -> bool:
    """True when the settings are the whole set that Bambu Studio writes into a project."""
    if not isinstance(settings, dict) or not has_core(settings):
        return False
    matrix = settings.get("flush_volumes_matrix")
    return (isinstance(settings.get("printable_area"), list) and isinstance(matrix, list)
            and bool(matrix) and len(matrix) % len(settings["filament_colour"]) ** 2 == 0)


def _says_bambu(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: list[int]) -> bool:
    """True when a model file names Bambu Studio as its `Application`, wherever it says so."""
    found = False
    path: list = []
    with zf.open(info) as fh:
        reader = _GuardedReader(fh, info.filename, MAX_MODEL_BYTES, budget)
        try:
            for event, elem in ET.iterparse(reader, events=("start", "end")):
                if event == "start":
                    path.append(elem)
                    continue
                path.pop()
                if (elem.tag.rsplit("}", 1)[-1] == "metadata"
                        and elem.get("name") == "Application"
                        and (elem.text or "").strip().startswith("BambuStudio")):
                    found = True
                if path:
                    path[-1].remove(elem)  # a big mesh must not pile up in memory
        except ET.ParseError as e:
            raise SliceError(f"{clean_text(info.filename, 80)} is not valid XML") from e
    return found


def _refuse_crash(source: Path) -> None:
    """Refuse a 3MF that says Bambu Studio made it but lacks its full settings.

    The slicer trusts the `Application` text, looks for the settings and crashes without them.
    """
    try:
        zf = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile) as e:
        raise SliceError(f"{clean_text(source.name, 80)} is not a readable 3MF") from e
    with zf:
        by_name = _check_archive(zf)
        info = by_name.get("Metadata/project_settings.config")
        try:
            settings = {} if info is None else json.loads(_read_entry(zf, info, False))
        except ValueError as e:
            raise SliceError("project_settings.config is not valid JSON") from e
        if is_full(settings):
            return
        budget = [MAX_MODELS_TOTAL]
        marked = any(_says_bambu(zf, info, budget) for name, info in by_name.items()
                     if name.lower().endswith(".model"))
    if marked:
        raise SliceError(f"{clean_text(source.name, 80)} says Bambu Studio made it, but it does "
                         "not hold full project settings; Bambu Studio would crash on it, so it "
                         "was not started. Export the file again")


def run_slicer(input_path: Path, outdir: Path, *, settings: list[Path], filaments: list[Path],
               bed: str | None, name: str) -> dict:
    """Slice every plate of `input_path` into `outdir` and return `parse_result(outdir, name)`.

    `settings` (machine, process) and `filaments` are always loaded: there is no settings-less
    slice. The slicer gets a fresh `--datadir` and home folder beside `outdir`, both removed when
    the run ends.
    """
    if not settings or not filaments:
        raise SliceError("settings and filaments are always needed to slice")
    name = _bare_name(name)
    exe = _app() / "Contents" / "MacOS" / "BambuStudio"
    if not (exe.is_file() and os.access(exe, os.X_OK)):
        raise SliceError("Bambu Studio is not installed; set CTA_BAMBU_STUDIO to its .app")
    source = Path(input_path).resolve()
    if not source.is_file():
        raise SliceError(f"{clean_text(source.name, 80)} is not a file")
    if source.suffix.lower() == ".3mf":
        _refuse_crash(source)
    outdir = Path(outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    argv = [str(exe)]
    datadir = outdir.parent / "datadir"
    argv += ["--datadir", _argv_path(datadir),
             "--load-settings", ";".join(_argv_path(p) for p in settings),
             "--load-filaments", ";".join(_argv_path(p) for p in filaments)]
    if bed:
        argv += ["--curr-bed-type", bed]
    argv += ["--slice", "0", "--outputdir", _argv_path(outdir), "--export-3mf", name,
             _argv_path(source)]
    for stale in (outdir / "result.json", outdir / name):
        stale.unlink(missing_ok=True)
    # after a crash, macOS asks "reopen windows?" and a headless run waits; an empty home avoids it
    home = outdir.parent / "home"
    for folder in (datadir, home):
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(mode=0o700)
        folder.chmod(0o700)
    log = outdir / "slicer.log"
    try:
        try:
            with open(log, "wb") as fh:
                proc = subprocess.run(argv, stdout=fh, stderr=subprocess.STDOUT, shell=False,
                                      env={**os.environ, "CFFIXED_USER_HOME": str(home)},
                                      timeout=TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired:
            raise SliceError(f"slicer timed out after {TIMEOUT_S} s") from None
        except (OSError, subprocess.SubprocessError) as e:
            raise SliceError(f"could not run Bambu Studio: {clean_text(e, 200)}") from None
    finally:
        shutil.rmtree(datadir, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)
    if proc.returncode != 0:
        data = _read_result_json(outdir)
        reason = clean_text((data or {}).get("error_string"), 200) or _log_tail(log)
        raise SliceError(f"slicer failed (exit {proc.returncode}): {reason}")
    result = parse_result(outdir, name)
    version = slicer_version()
    result["slicer_version"] = version
    result["warnings"] = [] if version == TESTED_VERSION else [
        f"slicer version {version or 'unknown'} is untested (tested: {TESTED_VERSION})"]
    return result


# --- parsing a slice -----------------------------------------------------------------------

def _seconds(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0.0
    return float(value)


def _layers(outdir: Path, plate_id: object) -> int | None:
    path = Path(outdir) / f"plate_{plate_id}.gcode"
    try:
        with open(path, "rb") as fh:
            head = fh.read(_GCODE_HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in head.splitlines():
        match = _LAYERS_RE.match(line)
        if match:
            return int(match.group(1))
    return None


def _strict_colour(value: object) -> str | None:
    return value if isinstance(value, str) and _COLOUR_RE.fullmatch(value) else None


def _ints(text: object) -> list[int]:
    out = []
    for part in str(text or "").replace(",", " ").split():
        if not part.isdigit():
            return []
        out.append(int(part))
    return out


def _layer_lists(plate: ET.Element) -> list[dict]:
    """`layer_filament_list` entries of one plate: which filaments print in which layer ranges."""
    out = []
    for elem in plate.iter("layer_filament_list"):
        filaments = _ints(elem.get("filament_list"))
        ranges = []
        for part in str(elem.get("layer_ranges") or "").split(","):
            pair = _ints(part)
            if len(pair) == 2:
                ranges.append(pair)
        if filaments and ranges:
            out.append({"filaments": filaments, "layers": ranges})
    return out


def _export_entries(path: Path) -> tuple[dict[int, dict], dict]:
    """slice_info per-plate metadata and project settings from the exported 3MF."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise SliceError("no exported 3MF was written") from e
    with zf:
        by_name = _check_archive(zf)
        plates: dict[int, dict] = {}
        info = by_name.get("Metadata/slice_info.config")
        if info is not None:
            root = _parse_xml("slice_info.config", _read_entry(zf, info, True))
            for plate in root.findall("plate"):
                meta = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
                meta["layer_filament_lists"] = _layer_lists(plate)
                try:
                    plates[int(meta.get("index", ""))] = meta
                except ValueError:
                    continue
        settings: dict = {}
        info = by_name.get("Metadata/project_settings.config")
        if info is not None:
            try:
                data = json.loads(_read_entry(zf, info, False))
            except ValueError as e:
                raise SliceError("project_settings.config is not valid JSON") from e
            settings = data if isinstance(data, dict) else {}
    return plates, settings


def _strings(value: object) -> list[str]:
    return [clean_text(v, 80) or "" for v in value] if isinstance(value, list) else []


def parse_result(outdir: Path, name: str) -> dict:
    """What the slicer wrote into `outdir`: times, grams, layers, preset ids and the 3MF path."""
    name = _bare_name(name)
    outdir = Path(outdir)
    data = _read_result_json(outdir)
    if data is None:
        raise SliceError("the slicer wrote no result.json")
    error = data.get("error_string")
    if error != "Success." or data.get("return_code", 0) != 0:
        raise SliceError(f"slicer failed: {clean_text(error, 200) or 'no reason given'}")
    output = outdir / name
    meta, settings = _export_entries(output)
    plates = []
    for plate in data.get("sliced_plates") or []:
        if not isinstance(plate, dict):
            continue
        times = plate.get("feature_type_times")
        times = times if isinstance(times, dict) else {}
        extra = meta.get(plate.get("id"), {})
        plates.append({
            "seconds": _seconds(plate.get("total_predication")),
            "grams": [round(_seconds(f.get("total_used_g")), 2)
                      for f in plate.get("filaments") or [] if isinstance(f, dict)],
            "filament_changes": int(_seconds(plate.get("filament_change_times"))),
            "layers": _layers(outdir, plate.get("id")),
            "flush_seconds": _seconds(times.get("Flush")),
            "tower_seconds": _seconds(times.get("Prime tower")),
            "support_seconds": sum(_seconds(times.get(k)) for k in _SUPPORT_KEYS),
            "support_used": extra.get("support_used") == "true",
            "outside": extra.get("outside") == "true",
            "warning": clean_text(plate.get("warning_message"), 300) or "",
            "layer_filament_lists": extra.get("layer_filament_lists") or [],
        })
    colours = settings.get("filament_colour")
    return {
        "plates": plates,
        "filament_types": _strings(settings.get("filament_type")),
        "filament_colours": [_strict_colour(c) for c in colours] if isinstance(colours, list)
        else [],
        "printer_settings_id": clean_text(settings.get("printer_settings_id"), 120) or "",
        "print_settings_id": clean_text(settings.get("print_settings_id"), 120) or "",
        "output": str(output),
        "source": "slicer",
    }


def reparse(path: Path, plates: list[dict]) -> dict:
    """A `parse_result`-shaped dict for a stored sliced 3MF.

    Everything the file carries (support use, outside flag, layer lists, filament types and
    colours, preset ids) is read again from it. Times and grams come from the stored `plates`,
    which are matched to the file's plates by order.
    """
    path = Path(path)
    meta, settings = _export_entries(path)
    out = []
    for i, stored in enumerate(plates, 1):
        extra = meta.get(i, {})
        plate = dict(stored)
        plate["support_used"] = extra.get("support_used") == "true"
        plate["outside"] = extra.get("outside") == "true"
        plate["layer_filament_lists"] = extra.get("layer_filament_lists") or []
        out.append(plate)
    colours = settings.get("filament_colour")
    return {
        "plates": out,
        "filament_types": _strings(settings.get("filament_type")),
        "filament_colours": [_strict_colour(c) for c in colours] if isinstance(colours, list)
        else [],
        "printer_settings_id": clean_text(settings.get("printer_settings_id"), 120) or "",
        "print_settings_id": clean_text(settings.get("print_settings_id"), 120) or "",
        "output": str(path),
        "source": "slicer",
    }


def free_output(folder: Path, stem: str) -> tuple[Path, BinaryIO]:
    """Open `<stem>.3mf` in `folder` with "xb", else `<stem>-2.3mf`, `-3`, ...: never overwrites."""
    folder = Path(folder)
    n = 1
    while True:
        target = folder / (f"{stem}.3mf" if n == 1 else f"{stem}-{n}.3mf")
        try:
            return target, open(target, "xb")
        except FileExistsError:
            n += 1


# --- checks on a slice ---------------------------------------------------------------------

PURGE_SHARE_WARN = 0.25
GRAMS_OVER_BASELINE = 1.25
TEMP_SPREAD_WARN = 30.0
COLOUR_MATCH_DISTANCE = 60.0


def _unwrap(value: object) -> object:
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def _empty(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, list):
        return all(_empty(v) for v in value)
    return False


def _load_output(path: object) -> tuple[dict | None, list[dict], list[str]]:
    """The sliced 3MF's settings and custom entries, and every unsafe thing found in it."""
    problems: list[str] = []
    try:
        zf = zipfile.ZipFile(str(path))
    except (OSError, zipfile.BadZipFile):
        return None, [], ["the sliced 3MF cannot be read"]
    settings, custom = None, []
    with zf:
        try:
            by_name = _check_archive(zf)
        except SliceError as e:
            return None, [], [str(e)]

        def entry(name: str, xml: bool) -> bytes | None:
            info = by_name.get("Metadata/" + name)
            return None if info is None else _read_entry(zf, info, xml)

        for step in ("settings", "custom", "model_settings", "ranges"):
            try:
                if step == "settings":
                    data = entry("project_settings.config", False)
                    loaded = json.loads(data) if data is not None else None
                    if not isinstance(loaded, dict):
                        raise SliceError("the sliced project_settings.config is missing")
                    settings = loaded
                elif step == "custom":
                    data = entry("custom_gcode_per_layer.xml", True)
                    if data is not None:
                        custom = _parse_custom(_parse_xml("custom_gcode_per_layer.xml", data))
                elif step == "model_settings":
                    data = entry("model_settings.config", True)
                    if data is not None:
                        _check_model_settings(_parse_xml("model_settings.config", data))
                else:
                    data = entry("layer_config_ranges.xml", True)
                    if data is not None:
                        _check_ranges(_parse_xml("layer_config_ranges.xml", data))
            except ValueError:
                problems.append("the sliced project_settings.config is not valid JSON")
            except SliceError as e:
                problems.append(str(e))
    return settings, custom, problems


_FLAG_VALUE = re.compile(r"[A-Za-z0-9_.-]{0,32}")


def _flag_ok(value: object) -> bool:
    """A flag or enum is a short plain scalar, or a list of them: never G-code text."""
    if isinstance(value, list):
        return all(isinstance(v, str) and _FLAG_VALUE.fullmatch(v) is not None for v in value)
    return isinstance(value, str) and _FLAG_VALUE.fullmatch(value) is not None


def _gcode_problems(settings: dict, custom: list[dict], reference: object) -> list[str]:
    if not isinstance(reference, dict):
        return ["no reference settings to compare the G-code against"]
    machine = reference.get("machine") if isinstance(reference.get("machine"), dict) else {}
    process = reference.get("process") if isinstance(reference.get("process"), dict) else {}
    filaments = [f for f in reference.get("filaments") or [] if isinstance(f, dict)]
    bad: list[str] = []
    for key, value in settings.items():
        if not isinstance(key, str) or "gcode" not in key.lower():
            continue
        if not key.lower().endswith("gcode"):
            # gcode_flavor, gcode_add_line_number, ...: a flag or enum, not a text body
            if not _flag_ok(value):
                bad.append(f"{clean_text(key, 80)} is not a plain flag value")
            continue
        if key in machine:
            ok = _unwrap(value) == _unwrap(machine[key])
        elif key in process:
            ok = _unwrap(value) == _unwrap(process[key])
        elif any(key in f for f in filaments):
            values = value if isinstance(value, list) else [value]
            ok = all(
                (_unwrap(v) == _unwrap(filaments[i][key])) if i < len(filaments)
                and key in filaments[i] else _empty(v) for i, v in enumerate(values))
        else:
            ok = _empty(value)
        if not ok:
            bad.append(f"{clean_text(key, 80)} differs from the preset")
    if _post_process_set(settings.get("post_process")):
        bad.append("post_process is set")
    try:
        refuse_custom_gcode({"custom_gcode": custom}, machine)
    except SliceError as e:
        bad.append(str(e))
    return bad


def _total(plates: list[dict], key: str) -> float:
    return sum(_seconds(p.get(key)) for p in plates)


def _grams(plates: list[dict]) -> float:
    return sum(_seconds(g) for p in plates for g in p.get("grams") or [])


def _numbers(value: object) -> list[float]:
    values = value if isinstance(value, list) else [value]
    out = []
    for v in values:
        n = _number(v)
        if n is not None and math.isfinite(n):
            out.append(n)
    return out


def _same_setting(stored: object, sliced: object) -> bool:
    want = str(stored).strip()
    values = sliced if isinstance(sliced, list) else [sliced]
    for value in values:
        have = str(value).strip()
        if have == want:
            return True
        a, b = _number(have), _number(want)
        if a is not None and b is not None and a == b:
            return True
    return False


def _verdict(entries: dict[str, dict]) -> str:
    verdicts = {c["verdict"] for c in entries.values()}
    return "fail" if "fail" in verdicts else "warn" if "warn" in verdicts else "pass"


def _entry(verdict: str, detail: str) -> dict:
    return {"verdict": verdict, "detail": detail}


def check(result: dict, expected: dict, presets: list[dict] | None) -> dict:
    """Check one slice against what was asked for. Pure: reads only `result["output"]`."""
    plates = [p for p in result.get("plates") or [] if isinstance(p, dict)]
    settings, custom, problems = _load_output(result.get("output"))
    sliced = settings or {}
    checks: dict[str, dict] = {}

    asked = [str(t).upper() for t in expected.get("types") or []]
    got = [str(t).upper() for t in result.get("filament_types") or []]
    if not asked:
        checks["material"] = _entry("pass", "no material was requested")
    elif got[:len(asked)] != asked:
        checks["material"] = _entry(
            "fail", f"asked for {', '.join(asked)} but the slice uses {', '.join(got) or 'none'}")
    else:
        checks["material"] = _entry("pass", f"the slice uses {', '.join(got)}")

    brim = _unwrap(sliced.get("brim_type"))
    skirt = _number(_unwrap(sliced.get("skirt_loops")))
    if (isinstance(brim, str) and brim not in ("", "no_brim")) or (skirt or 0) > 0:
        checks["first_layer"] = _entry("pass", "a brim or skirt holds the first layer")
    else:
        checks["first_layer"] = _entry("warn", "no brim or skirt is set; the first layer may lift")

    used = any(p.get("support_used") for p in plates)
    want = expected.get("supports")
    notes: list[str] = []
    if want is True and not used:
        notes.append("supports were expected but the slice uses none")
    elif want is False and used:
        notes.append("the slice uses supports that were not expected")
    if used and expected.get("magnet_recess"):
        notes.append("supports are used and the design has a magnet recess: "
                     "look at the recess in Preview")
    checks["supports"] = _entry("warn", "; ".join(notes)) if notes else _entry(
        "pass", "supports used" if used else "no supports")

    seconds, grams = _total(plates, "seconds"), _grams(plates)
    notes, level = [], "pass"
    if seconds <= 0 or grams <= 0:
        level = "fail"
        notes.append("the slice has no time or no filament estimate")
    baseline = expected.get("baseline")
    if level == "pass" and isinstance(baseline, dict):
        base_plates = [p for p in baseline.get("plates") or [] if isinstance(p, dict)]
        base_s, base_g = _total(base_plates, "seconds"), _grams(base_plates)
        if expected.get("priority") == "speed" and base_s > 0 and seconds >= base_s:
            notes.append(f"speed priority is not faster than the baseline "
                         f"({seconds:g} s against {base_s:g} s)")
        if base_g > 0 and grams > base_g * GRAMS_OVER_BASELINE:
            notes.append(f"grams are over 25% above the baseline ({grams:g} g against "
                         f"{base_g:g} g)")
        if notes:
            level = "warn"
    checks["estimate"] = _entry(level, "; ".join(notes) if notes else
                                f"{seconds:g} s and {grams:g} g")

    bad = list(problems)
    if settings is not None:
        bad += _gcode_problems(settings, custom, expected.get("reference"))
    checks["gcode_safety"] = _entry("fail", "; ".join(bad)) if bad else _entry(
        "pass", "G-code matches the presets")

    purge = (_total(plates, "flush_seconds") + _total(plates, "tower_seconds"))
    share = purge / seconds if seconds > 0 else 0.0
    checks["purge_share"] = _entry(
        "warn" if share > PURGE_SHARE_WARN else "pass",
        f"{share * 100:.0f}% of the time goes to flush and tower")

    temps = _numbers(sliced.get("nozzle_temperature"))
    if temps and max(temps) - min(temps) > TEMP_SPREAD_WARN:
        checks["mixed_temps"] = _entry(
            "warn", f"nozzle temperatures run from {min(temps):g} to {max(temps):g} C")
    else:
        checks["mixed_temps"] = _entry("pass", "nozzle temperatures are close")

    checks["outside"] = _entry(
        "fail" if any(p.get("outside") for p in plates) else "pass",
        "a part is outside the plate" if any(p.get("outside") for p in plates)
        else "everything is on the plate")

    texts = [clean_text(p.get("warning"), 300) for p in plates if p.get("warning")]
    texts += [clean_text(w, 300) for w in result.get("warnings") or []]
    checks["slicer_warning"] = _entry("warn", "; ".join(texts)) if texts else _entry(
        "pass", "the slicer gave no warnings")

    drift = []
    for row in presets or []:
        field = row.get("config_key")
        if (row.get("superseded_by") is not None or not isinstance(field, str)
                or field not in sliced):
            continue
        if not _same_setting(row.get("value"), sliced[field]):
            have = _unwrap(sliced[field])
            drift.append(f"{clean_text(field, 80)}: stored {clean_text(row.get('value'), 80)}, "
                         f"sliced {clean_text(have, 80)}")
    checks["drift"] = _entry("warn", "; ".join(drift)) if drift else _entry(
        "pass", "the slice matches the stored presets")
    return {"checks": checks, "verdict": _verdict(checks)}


# --- AMS match and printer choice ----------------------------------------------------------

def _rgb(colour: object) -> tuple[int, int, int] | None:
    if not isinstance(colour, str) or not _COLOUR_RE.fullmatch(colour):
        return None
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def match_ams(job: list[dict], ams: dict) -> list[dict]:
    """A slot for each job filament: a loaded one of the same type and near colour, else a load.

    Only AMS unit slots are used. An `empty` slot or one with no material is free, never a match.
    """
    slots = []
    for unit in ams.get("units") or []:
        for raw in unit.get("slots") or []:
            slots.append({"label": f"{unit.get('id')}-{raw.get('slot')}", "raw": raw})
    free = [s for s in slots if s["raw"].get("status") == "empty"
            or not s["raw"].get("material")]
    loaded = [s for s in slots if s not in free]
    wanted = []
    for item in job:
        colour = item.get("colour") if _rgb(item.get("colour")) else None
        wanted.append({"type": clean_text(item.get("type"), 40) or "", "colour": colour})
    pairs = []
    for j, item in enumerate(wanted):
        for k, slot in enumerate(loaded):
            have, now = _rgb(slot["raw"].get("color")), _rgb(item["colour"])
            if (have is None or now is None or str(slot["raw"].get("material")).upper()
                    != item["type"].upper()):
                continue
            distance = math.dist(have, now)
            if distance < COLOUR_MATCH_DISTANCE:
                pairs.append((distance, j, k))
    taken_job: dict[int, int] = {}
    taken_slot: set[int] = set()
    for _distance, j, k in sorted(pairs):
        if j not in taken_job and k not in taken_slot:
            taken_job[j] = k
            taken_slot.add(k)
    spare = list(free)
    out = []
    for j, item in enumerate(wanted):
        shown = item["colour"] or "unknown colour"
        if j in taken_job:
            slot = loaded[taken_job[j]]
            confidence = clean_text(slot["raw"].get("confidence"), 20)
            out.append({"slot": slot["label"], "status": "loaded", "confidence": confidence,
                        "colour": item["colour"],
                        "detail": f"{item['type']} {shown} is in {slot['label']}"})
        elif spare:
            slot = spare.pop(0)
            out.append({"slot": slot["label"], "status": "load", "confidence": None,
                        "colour": item["colour"],
                        "detail": f"load {item['type']} {shown} into {slot['label']}"})
        else:
            out.append({"slot": None, "status": "load", "confidence": None,
                        "colour": item["colour"],
                        "detail": f"load {item['type']} {shown} into a free slot"})
    return out


def compare(results: dict[str, dict]) -> list[dict]:
    """One summary row per labelled slice result."""
    rows = []
    for label, result in results.items():
        plates = [p for p in result.get("plates") or [] if isinstance(p, dict)]
        seconds = _total(plates, "seconds")
        purge = _total(plates, "flush_seconds") + _total(plates, "tower_seconds")
        layers = [p["layers"] for p in plates if isinstance(p.get("layers"), int)]
        rows.append({
            "label": label, "seconds": seconds, "grams": round(_grams(plates), 2),
            "filament_changes": int(_total(plates, "filament_changes")),
            "purge_share": round(purge / seconds, 4) if seconds > 0 else 0.0,
            "layers": sum(layers) if layers else None,
        })
    return rows


def alternation(result: dict) -> list[dict]:
    """Where materials alternate: layer ranges and the filaments printing in them."""
    return [{"layers": e["layers"], "filaments": e["filaments"]}
            for p in result.get("plates") or [] if isinstance(p, dict)
            for e in p.get("layer_filament_lists") or []]


# --- height ranges -------------------------------------------------------------------------

MIN_BAND_MM = 1.0
MIN_RANGE_LAYER, MAX_RANGE_LAYER, MAX_RANGE_Z = 0.04, 0.40, 1000.0
MAX_RANGE_ENTRIES = 100_000  # objects times ranges in one file
_RANGES_ENTRY = "Metadata/layer_config_ranges.xml"
_FLAT = 0.9999


def _mesh_from_3mf(path: Path) -> Mesh:
    """Every object mesh of a 3MF, untransformed, welded into one Mesh."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise UnreadableProject(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    with zf:
        by_name = _check_archive(zf)
        budget = [MAX_MODELS_TOTAL]
        for name, info in by_name.items():
            if not name.endswith(".model"):
                continue
            if info.file_size > MAX_MODEL_BYTES:
                raise _too_large(name)
            base = 0
            with zf.open(info) as fh:
                reader = _GuardedReader(fh, name, MAX_MODEL_BYTES, budget)
                try:
                    for event, elem in ET.iterparse(reader, events=("start", "end")):
                        tag = elem.tag.rsplit("}", 1)[-1]
                        if event == "start":
                            if tag == "mesh":
                                base = len(vertices)
                            continue
                        if tag == "vertex":
                            vertices.append((float(elem.get("x")), float(elem.get("y")),
                                             float(elem.get("z"))))
                            elem.clear()
                        elif tag == "triangle":
                            faces.append(tuple(base + int(elem.get(f"v{i}")) for i in (1, 2, 3)))
                            elem.clear()
                        if len(faces) > MAX_TRIANGLES or len(vertices) > 3 * MAX_TRIANGLES:
                            raise _too_large(name)
                except (ET.ParseError, TypeError, ValueError) as e:
                    raise SliceError(f"{clean_text(name, 80)} is not a valid model") from e
    count = len(vertices)
    if not faces or any(i < 0 or i >= count for f in faces for i in f):
        raise SliceError("the 3MF has no usable mesh")
    if not all(math.isfinite(c) for v in vertices for c in v):
        raise SliceError("the 3MF has a coordinate that is not a finite number")
    return Mesh(vertices, faces)


def model_size(path: Path) -> list[float] | None:
    """The bounding box (x, y, z in mm) of an STL or 3MF's meshes, or None when unreadable."""
    path = Path(path)
    try:
        mesh = _mesh_from_3mf(path) if path.suffix.lower() == ".3mf" else read_stl(path)
    except (FabError, SliceError):
        return None
    if not mesh.vertices:
        return None
    return [max(v[k] for v in mesh.vertices) - min(v[k] for v in mesh.vertices)
            for k in range(3)]


def _normal_z(mesh: Mesh, face: tuple[int, int, int]) -> float:
    verts = [mesh.vertices[i] for i in face]
    ux, uy, uz = (verts[1][k] - verts[0][k] for k in range(3))
    vx, vy, vz = (verts[2][k] - verts[0][k] for k in range(3))
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    return nz / length if length else 0.0


def _merge(bands: list[list[float]], gap: float) -> list[list[float]]:
    out: list[list[float]] = []
    for lo, hi in sorted(bands):
        if out and lo - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def propose_ranges(model_path: Path, layer: float, base: float,
                   max_slope_deg: float = 30.0) -> list[dict]:
    """Height bands that need the thinner `layer`: where faces are shallower than the slope.

    A flat top or bottom is not shallow. Bands within 1 mm of each other merge and a band under
    1 mm grows to 1 mm. Heights are measured from the model's lowest point. Meshes are read
    untransformed, so a 3MF object's own rotation is not applied.
    """
    if not MIN_RANGE_LAYER <= layer <= MAX_RANGE_LAYER or not 0 < base <= 1:
        raise SliceError("the range layer height must be 0.04 to 0.40 mm")
    path = Path(model_path)
    try:
        mesh = _mesh_from_3mf(path) if path.suffix.lower() == ".3mf" else read_stl(path)
    except FabError as e:
        raise SliceError(clean_text(e, 200)) from None
    if layer >= base:
        return []
    zs = [v[2] for v in mesh.vertices]
    low, top = min(zs), max(zs) - min(zs)
    steepest = math.cos(math.radians(max_slope_deg))
    bands: list[list[float]] = []
    for face in mesh.faces:
        if steepest < abs(_normal_z(mesh, face)) < _FLAT:
            heights = [mesh.vertices[i][2] - low for i in face]
            bands.append([min(heights), max(heights)])
    bands = _merge(bands, MIN_BAND_MM)
    for band in bands:
        if band[1] - band[0] < MIN_BAND_MM:
            lo = max((band[0] + band[1]) / 2 - MIN_BAND_MM / 2, 0.0)
            hi = lo + MIN_BAND_MM
            if hi > top:
                hi = top
                lo = max(top - MIN_BAND_MM, 0.0)
            band[0], band[1] = lo, hi
    reason = (f"faces within {max_slope_deg:g} degrees of horizontal show stepping; "
              f"{layer:g} mm layers smooth them")
    return [{"min_z": round(lo, 3), "max_z": round(hi, 3), "layer_height": layer,
             "reason": reason} for lo, hi in _merge(bands, MIN_BAND_MM) if hi > lo]


def has_ranges(path: Path) -> bool:
    """True when a 3MF already carries height ranges (`layer_config_ranges.xml`)."""
    if Path(path).suffix.lower() != ".3mf":
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return _RANGES_ENTRY in _check_archive(zf)
    except (OSError, zipfile.BadZipFile) as e:
        raise UnreadableProject(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e


def _is_number(value: object) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _check_range(entry: object) -> tuple[float, float, float]:
    if not isinstance(entry, dict) or not all(
            _is_number(entry.get(k)) for k in ("min_z", "max_z", "layer_height")):
        raise SliceError("each range needs numeric min_z, max_z and layer_height")
    lo, hi, height = entry["min_z"], entry["max_z"], entry["layer_height"]
    if not 0 <= lo < hi <= MAX_RANGE_Z:
        raise SliceError(f"range {lo:g} to {hi:g} must satisfy 0 <= min_z < max_z <= 1000")
    if not MIN_RANGE_LAYER <= height <= MAX_RANGE_LAYER:
        raise SliceError(f"range layer height {height:g} must be 0.04 to 0.40")
    return lo, hi, height


def _num(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _ranges_xml(ids: list[int], ranges: list[tuple[float, float, float]]) -> bytes:
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<objects>"]
    for oid in ids:
        lines.append(f' <object id="{oid}">')
        for lo, hi, height in ranges:
            lines += [f'  <range min_z="{_num(lo)}" max_z="{_num(hi)}">',
                      '   <option opt_key="extruder">0</option>',
                      f'   <option opt_key="layer_height">{_num(height)}</option>',
                      "  </range>"]
        lines.append(" </object>")
    lines.append("</objects>")
    return ("\n".join(lines) + "\n").encode("utf-8")


class _Budget:
    """Reader that refuses to deliver more than the remaining budget."""

    def __init__(self, fh, name: str, left: list[int]):
        self.fh, self.name, self.left = fh, name, left

    def read(self, size: int = -1) -> bytes:
        chunk = self.fh.read(size if size and size > 0 else 65536)
        self.left[0] -= len(chunk)
        if self.left[0] < 0:
            raise _too_large(self.name)
        return chunk


def write_ranges(src_3mf: Path, dst_3mf: Path, ranges: list[dict]) -> Path:
    """Copy `src_3mf` to `dst_3mf` with `layer_config_ranges.xml` set to `ranges`.

    The new ranges apply to every object in the build list, numbered by position from 1 as Bambu
    Studio reads them, and replace any ranges the source had. The source is never changed and the
    destination is never overwritten.
    """
    checked = [_check_range(r) for r in ranges or []]
    if not checked:
        raise SliceError("no ranges to write")
    src, dst = Path(src_3mf), Path(dst_3mf)
    if dst.exists() and src.exists() and dst.resolve() == src.resolve():
        raise SliceError("the destination is the same file as the source")
    try:
        zf = zipfile.ZipFile(src)
    except (OSError, zipfile.BadZipFile) as e:
        raise SliceError(f"{clean_text(src.name, 80)} is not a readable 3MF") from e
    with zf:
        by_name = _check_archive(zf)
        info = by_name.get("Metadata/model_settings.config")
        objects = []
        if info is not None:
            objects, _ = _check_model_settings(
                _parse_xml("model_settings.config", _read_entry(zf, info, True)))
        count = len(_build_order(zf, by_name)) if objects else 0
        if not count:
            raise SliceError("the 3MF has no objects to set ranges on")
        keep = [i for i in zf.infolist() if i.filename.casefold() != _RANGES_ENTRY.casefold()]
        if sum(i.file_size for i in keep) > MAX_COPY_BYTES:
            raise _too_large(src.name)
        if count * len(checked) > MAX_RANGE_ENTRIES:
            raise _too_large(_RANGES_ENTRY)
        payload = _ranges_xml(list(range(1, count + 1)), checked)
        left = [MAX_COPY_BYTES]
        try:
            with open(dst, "xb") as raw, zipfile.ZipFile(raw, "w") as out:
                for old in keep:
                    new = zipfile.ZipInfo(old.filename, old.date_time)
                    new.compress_type = old.compress_type
                    new.external_attr = old.external_attr
                    if old.is_dir():
                        out.writestr(new, b"")
                        continue
                    with zf.open(old) as fh, out.open(new, "w") as target:
                        shutil.copyfileobj(_Budget(fh, old.filename, left), target)
                new = zipfile.ZipInfo(_RANGES_ENTRY, (1980, 1, 1, 0, 0, 0))
                new.compress_type = zipfile.ZIP_DEFLATED
                out.writestr(new, payload)
        except FileExistsError:
            raise SliceError(f"{clean_text(dst.name, 80)} already exists") from None
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
    return dst

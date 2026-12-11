#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Bambu Studio slicing helpers: preset lookup, project 3MF reading, retarget and intent rules.

Standard library only. Everything read from a 3MF is untrusted: archives are opened by named entry
only, XML with a DOCTYPE or ENTITY is refused, sizes are capped, and anything that could carry
G-code or a script is dropped or refused (fail closed).
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Literal

from fab_mesh import MAX_TRIANGLES
from fab_printer import clean_text

KINDS = ("machine", "process", "filament")
DEFAULT_APP = "/Applications/BambuStudio.app"
RULES_PATH = Path(__file__).resolve().parent.parent / "slice-rules.json"

MAX_ENTRIES = 20_000
MAX_CONFIG_BYTES = 16 * 1024 * 1024
MAX_MODEL_BYTES = 256 * 1024 * 1024
MAX_MODELS_TOTAL = 512 * 1024 * 1024
_CONFIG_SUFFIXES = (".config", ".xml", ".json")
_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_COLOUR_RE = re.compile(r"#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
_CUSTOM_TYPES = {"0": "color_change", "1": "pause", "2": "tool_change", "3": "template",
                 "4": "custom"}
_SAFE_TYPES = frozenset({"color_change", "pause", "tool_change"})
_XML_MARKERS = (b"<!doctype", b"<!entity")


class SliceError(Exception):
    """Bad input or a slicer failure; the CLI exits 2."""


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


def resolve_preset(kind: Literal["machine", "process", "filament"], name: str) -> dict:
    """The preset flattened through its `inherits` chain: no `inherits`, `name` set."""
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
        file = index.get(current)
        if file is None:
            raise SliceError(f"no {kind} preset named {clean_text(current)}")
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SliceError(f"cannot read {kind} preset {clean_text(current)}") from e
        chain.append(data)
        parent = data.get("inherits")
        if not parent:
            break
        current = _check_name(parent)
    flat: dict = {}
    for data in reversed(chain):
        flat.update(data)
    flat.pop("inherits", None)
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


def _check_archive(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise SliceError("3MF has too many entries")
    seen: set[str] = set()
    by_name: dict[str, zipfile.ZipInfo] = {}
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
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise SliceError(f"{name} is not valid XML") from e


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
                    if total[0] > MAX_TRIANGLES:
                        raise _too_large(info.filename)
                    elem.clear()
        except ET.ParseError as e:
            raise SliceError(f"{info.filename} is not valid XML") from e


def _has_control(text: str) -> bool:
    return any(unicodedata.category(c) in _CONTROL_CATEGORIES for c in text)


def _check_model_settings(root: ET.Element) -> tuple[list[dict], int]:
    for elem in root.iter("metadata"):
        key = elem.get("key", "")
        if FORBIDDEN_KEY(key):
            raise SliceError(f"model_settings.config has a forbidden key: {clean_text(key)}")
        if key in ("name", "plater_name") and _has_control(elem.get("value", "")):
            raise SliceError("an object or plate name has a control character")
    objects = []
    for obj in root.findall("object"):
        try:
            oid = int(obj.get("id", ""))
        except ValueError as e:
            raise SliceError("model_settings.config has an object without a numeric id") from e
        name = ""
        for meta in obj.findall("metadata"):
            if meta.get("key") == "name":
                name = meta.get("value", "")
        objects.append({"id": oid, "name": clean_text(name)})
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
        raise SliceError(f"{clean_text(Path(path).name, 80)} is not a readable 3MF") from e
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
        "custom_gcode": custom, "ranges": "Metadata/layer_config_ranges.xml" in by_name,
    }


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
DEFAULT_FILAMENT = "Bambu PLA Basic @BBL {printer}"


def baseline_printer(project: dict | None, chosen: str) -> str:
    """The printer a baseline (`--as-is`) slice targets: the project's own if it is P2S or H3C."""
    return (project or {}).get("printer") or chosen


def _filament_preset(name: str, printer: str, kind: str | None) -> tuple[dict, bool]:
    """Resolve a filament for the printer. Returns the preset and whether it was substituted."""
    index = _index("filament")
    base = name.split(" @BBL ")[0].strip()
    bases = [f"{base} @BBL {printer}", f"{base} @BBL {printer} 0.4 nozzle"]
    if " @BBL " not in name:
        bases.append(name)
    for candidate in bases:
        if candidate in index and not candidate.startswith("."):
            return resolve_preset("filament", candidate), False
    if kind is None:
        kind = next((t for t in _FILAMENT_TYPES if t in base.upper().split()), None)
    for candidate in ([f"Generic {kind} @BBL {printer}",
                       f"Generic {kind} @BBL {printer} 0.4 nozzle"] if kind else []):
        if candidate in index:
            return resolve_preset("filament", candidate), True
    raise SliceError(f"no filament preset for {clean_text(name)} on {printer}")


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


def retarget(project: dict | None, printer: str, process: str,
             filaments: list[str] | None = None) -> dict:
    """The system presets for `printer` plus the project's safe changes (see Global Constraints)."""
    if printer not in ("P2S", "H3C"):
        raise SliceError(f"unknown printer preset {clean_text(printer)}")
    machine = resolve_preset("machine", f"Bambu Lab {printer} 0.4 nozzle")
    flat_process = resolve_preset("process", process)
    settings = project["settings"] if project else {}
    ids = settings.get("filament_settings_id")
    ids = ids if isinstance(ids, list) and ids else None
    names = list(filaments) if filaments else (
        [str(i) for i in ids] if ids else [DEFAULT_FILAMENT.format(printer=printer)])
    types = settings.get("filament_type")
    types = types if isinstance(types, list) else []
    colours = settings.get("filament_colour")
    colours = colours if isinstance(colours, list) else []
    proc_keys, fil_keys, machine_keys = _diff_entries(settings)

    kept: dict = {}
    dropped: list[str] = []

    def drop(key: str) -> None:
        if key not in dropped:
            dropped.append(key)

    for key in proc_keys:
        if (FORBIDDEN_KEY(key) or key in _RESERVED_KEYS or key not in flat_process
                or key not in settings):
            drop(key)
        else:
            flat_process[key] = kept[key] = settings[key]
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
            if (FORBIDDEN_KEY(key) or key in _RESERVED_KEYS or key not in flat
                    or key not in settings):
                drop(key)
                continue
            if isinstance(value, list):
                value = [value[i]] if i < len(value) else value[:1]
            flat[key] = value
            kept[key if i == 0 else f"{key}@{i + 1}"] = value
        colour = colours[i] if i < len(colours) else None
        if isinstance(colour, str) and _COLOUR_RE.fullmatch(colour):
            flat["filament_colour"] = [colour]
        flat_filaments.append(flat)
    return {"machine": machine, "process": flat_process, "filaments": flat_filaments,
            "kept": kept, "dropped": dropped, "substituted": substituted}


# --- intent rules --------------------------------------------------------------------------

def load_rules() -> dict:
    try:
        return json.loads(RULES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SliceError("cannot read slice-rules.json") from e


def process_name(intent: dict, printer: str, rules: dict) -> str:
    """The system process preset the priority picks for this printer."""
    entry = rules["priority"].get(intent.get("priority") or "balanced")
    if entry is None:
        raise SliceError(f"unknown priority {clean_text(intent.get('priority'))}")
    return f"{entry['value']} @BBL {printer}"


def _number(value: object) -> float | None:
    try:
        return float(str(value).strip().rstrip("%"))
    except ValueError:
        return None


def _format(number: float) -> str:
    return f"{round(number, 1):g}"


def apply_intent(process: dict, intent: dict, rules: dict) -> tuple[dict, list[dict]]:
    """Apply the owner's intent to a flat process. Returns the new process and what was applied.

    Rules only touch keys the process already has. `intent["kept"]` lists keys the designer
    changed: those keep their value unless a purpose rule is stricter or the owner asked.
    """
    out = dict(process)
    entries: list[dict] = []
    kept = set(intent.get("kept") or [])

    def put(key: str, value: str, reason: str, force: bool = False) -> None:
        if key not in out or FORBIDDEN_KEY(key) or (key in kept and not force):
            return
        out[key] = value
        entries[:] = [e for e in entries if e["key"] != key]
        entries.append({"key": key, "value": value, "reason": reason, "source": "rules"})

    priority = intent.get("priority") or "balanced"
    layer = rules["priority"].get(priority)
    if layer is None:
        raise SliceError(f"unknown priority {clean_text(priority)}")
    entries.append({"key": "process", "value": layer["value"], "reason": layer["reason"],
                    "source": "rules"})
    for key in ("curr_bed_type", "brim_type", "enable_support"):
        put(key, rules["defaults"][key]["value"], rules["defaults"][key]["reason"])
    purpose = rules["purpose"].get(intent.get("purpose") or "")
    for key, value in (purpose or {}).get("settings", {}).items():
        want, have = _number(value), _number(out.get(key))
        if want is not None and have is not None:
            if want < have:
                continue  # never lower a wall count or an infill density
            if key in kept and want == have:
                continue
            put(key, value, purpose["reason"], force=True)
        else:
            put(key, value, purpose["reason"])
    speed = rules["speed"]
    if priority == "quality" and "outer_wall_speed" not in kept:
        have = _number(out.get("outer_wall_speed"))
        if have is not None and "outer_wall_speed" in out:
            put("outer_wall_speed", _format(have * speed["quality_outer_wall_factor"]),
                speed["reason"])
    if intent.get("figure"):
        figure = rules["supports"]["figure"]
        for key, value in figure["settings"].items():
            put(key, value, figure["reason"], force=True)
    ironing = rules["ironing"]
    visible = priority == "quality" and bool(intent.get("visible_top"))
    rule = ironing["visible_top"] if visible else ironing["otherwise"]
    put("ironing_type", rule["value"], rule["reason"])
    return out, entries

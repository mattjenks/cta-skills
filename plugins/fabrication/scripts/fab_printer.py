#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Bambu printer state parsers. Standard library only.

Every parser is pure: it takes the merged state dict `{"print": {...}, "info": {...}}` the printer
reported and returns plain records. A missing or unknown field is `None`; a parser never raises on
odd input. Free text from the printer is untrusted, so every string passes through `clean_text`.
"""
from __future__ import annotations

import math
import re
import unicodedata

HMS_URL = "https://wiki.bambulab.com/en/hms/error-code?code={code}"
AMS_MODELS = {"n3f": "AMS 2 Pro", "n3s": "AMS HT", "n10a": "AMS 3H"}

TEXT_LIMIT = 64
_STRIPPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_COLOR_RE = re.compile(r"#[0-9A-F]{6}")
_RAW_COLOR_RE = re.compile(r"(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
# Nozzle type code: character 2 is the flow, characters 3-4 the material.
_NOZZLE_FLOWS = {"S": "standard", "H": "high", "E": "high", "U": "tpu-high", "T": "tpu-high"}
_NOZZLE_MATERIALS = {"00": "stainless steel", "01": "hardened steel", "05": "tungsten carbide"}
# Which module kind (the part of `info.module[].name` before "/") describes a unit, by unit id.
_AMS_ID_KINDS = ((range(0, 4), "n3f"), (range(32, 36), "n10a"), (range(128, 136), "n3s"))
# Bit offset of a unit's trays in `tray_exist_bits`; HT units have no known offset.
_AMS_BIT_OFFSETS = {32: 28}


def clean_text(value: object, limit: int = TEXT_LIMIT) -> str | None:
    """Printer text made safe to show: control, format and line-separator characters removed, then cut."""
    if value is None:
        return None
    text = "".join(c for c in str(value) if unicodedata.category(c) not in _STRIPPED_CATEGORIES)
    return text[:limit]


def hms_code(attr: int, code: int) -> str:
    return "%04X-%04X-%04X-%04X" % (attr >> 16 & 0xFFFF, attr & 0xFFFF, code >> 16 & 0xFFFF, code & 0xFFFF)


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _text(value: object) -> str | None:
    return clean_text(value) or None


def _float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _int(value: object, base: int = 10) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else None
    try:
        return int(str(value).strip(), base)
    except ValueError:
        return None


def _parts(state: object) -> tuple[dict, dict]:
    state = _dict(state)
    return _dict(state.get("print")), _dict(state.get("info"))


def _module(info: dict, name: str) -> dict:
    for module in _list(info.get("module")):
        if _dict(module).get("name") == name:
            return module
    return {}


def _hms(raw: object) -> list[dict]:
    out = []
    for entry in _list(raw):
        attr, code = _int(_dict(entry).get("attr")), _int(_dict(entry).get("code"))
        if attr is None or code is None:
            continue
        label = hms_code(attr, code)
        out.append({"code": label, "url": HMS_URL.format(code=label)})
    return out


def status(state: dict) -> dict:
    print_, info = _parts(state)
    ota = _module(info, "ota")
    chamber = _dict(_dict(_dict(print_.get("device")).get("ctc")).get("info")).get("temp")
    if chamber is None:
        chamber = print_.get("chamber_temper")
    return {
        "state": _text(print_.get("gcode_state")),
        "job": _text(print_.get("subtask_name")),
        "progress_pct": _int(print_.get("mc_percent")),
        "minutes_left": _int(print_.get("mc_remaining_time")),
        "layer": _int(print_.get("layer_num")),
        "total_layers": _int(print_.get("total_layer_num")),
        "nozzle_c": _float(print_.get("nozzle_temper")),
        "nozzle_target_c": _float(print_.get("nozzle_target_temper")),
        "bed_c": _float(print_.get("bed_temper")),
        "bed_target_c": _float(print_.get("bed_target_temper")),
        "chamber_c": _float(chamber),
        "chamber_target_c": _float(print_.get("chamber_target_temper")),
        "print_error": _int(print_.get("print_error")),
        "hms": _hms(print_.get("hms")),
        "firmware": _text(ota.get("sw_ver")),
        "product": _text(ota.get("product_name")),
        "source": "printer",
    }


def _unit_kind(unit_id: int | None) -> str | None:
    for ids, kind in _AMS_ID_KINDS:
        if unit_id in ids:
            return kind
    return None


def _module_kinds(info: dict) -> dict[str, list[str]]:
    """Module kinds in order of appearance: {"n3f": ["AMS 2 Pro", ...]}."""
    kinds: dict[str, list[str]] = {}
    for module in _list(info.get("module")):
        kind = str(_dict(module).get("name") or "").split("/")[0]
        if kind in AMS_MODELS:
            kinds.setdefault(kind, []).append(AMS_MODELS[kind])
    return kinds


def _color(value: object) -> str | None:
    if not isinstance(value, str) or not _RAW_COLOR_RE.fullmatch(value):
        return None
    color = "#" + value[:6].upper()
    return color if _COLOR_RE.fullmatch(color) else None


def _present(tray: dict, exist_bits: int | None, offset: int | None, tray_id: int | None) -> bool:
    if tray.get("tray_type"):
        return True
    if exist_bits is None or offset is None or tray_id is None:
        return False
    return bool(exist_bits >> (offset + tray_id) & 1)


def _slot(slot_number: int, tray: dict, present: bool) -> dict:
    material = _text(tray.get("tray_type"))
    uuid = str(tray.get("tray_uuid") or "")
    if not present:
        status_, confidence = "empty", None
    elif material is None:
        status_, confidence = "unknown", "low"
    elif uuid.strip("0"):
        status_, confidence = "rfid", "high"
    else:
        status_, confidence = "user", "medium"
    full = status_ != "empty"
    remain = _int(tray.get("remain"))
    return {
        "slot": slot_number,
        "status": status_,
        "confidence": confidence,
        "material": material if full else None,
        "color": _color(tray.get("tray_color")) if full else None,
        "profile_id": _text(tray.get("tray_info_idx")) if full else None,
        "profile_name": _text(tray.get("tray_sub_brands")) if full else None,
        "diameter_mm": _float(tray.get("tray_diameter")) if full else None,
        "remain_pct": remain if full and remain is not None and remain >= 0 else None,
    }


def _zone(raw: dict) -> dict:
    return {
        "id": _int(raw.get("zone_id")),
        "humidity_index": _int(raw.get("humidity")),
        "temp_c": _float(raw.get("temp")),
        "slots": [n for n in (_int(s) for s in _list(raw.get("zone_slots"))) if n is not None],
    }


def ams(state: dict) -> dict:
    print_, info = _parts(state)
    ams_block = _dict(print_.get("ams"))
    exist_bits = _int(ams_block.get("tray_exist_bits"), 16)
    models = _module_kinds(info)
    used: dict[str, int] = {}
    units = []
    for raw in _list(ams_block.get("ams")):
        raw = _dict(raw)
        unit_id = _int(raw.get("id"))
        kind = _unit_kind(unit_id)
        model = None
        if kind in models:
            index = used.get(kind, 0)
            used[kind] = index + 1
            model = models[kind][index] if index < len(models[kind]) else None
        offset = _AMS_BIT_OFFSETS.get(unit_id, 4 * unit_id if unit_id in range(4) else None)
        slots = []
        for position, tray in enumerate(_list(raw.get("tray"))):
            tray = _dict(tray)
            tray_id = _int(tray.get("id"))
            number = (tray_id if tray_id is not None else position) + 1
            slots.append(_slot(number, tray, _present(tray, exist_bits, offset, tray_id)))
        units.append({
            "id": unit_id,
            "model": _text(model),
            "humidity_index": _int(raw.get("humidity")),
            "temp_c": _float(raw.get("temp")),
            "zones": [_zone(_dict(z)) for z in _list(raw.get("zone_info"))],
            "slots": slots,
        })
    external = [_slot(position + 1, _dict(tray), bool(_dict(tray).get("tray_type")))
                for position, tray in enumerate(_list(print_.get("vir_slot")))]
    return {"units": units, "external": external, "source": "printer"}


def _nozzle(hotend: int, diameter: object, code: object, filament: object) -> dict:
    code_text = str(code or "").split("-")[0]
    material = _NOZZLE_MATERIALS.get(code_text[2:4])
    flow = _NOZZLE_FLOWS.get(code_text[1:2])
    return {
        "hotend": hotend,
        "diameter_mm": _float(diameter),
        "type": _text(code_text or None),
        "material": material,
        "flow": flow,
        "filament": _text(filament) if filament else None,
        "source": "printer",
    }


def nozzles(state: dict) -> list[dict]:
    print_, _info = _parts(state)
    entries = _list(_dict(_dict(print_.get("device")).get("nozzle")).get("info"))
    if entries:
        out = []
        for position, raw in enumerate(entries):
            raw = _dict(raw)
            addr = _int(raw.get("addr_id"))
            out.append(_nozzle((addr if addr is not None else position) + 1, raw.get("diameter"),
                               raw.get("type"), raw.get("fila_id")))
        return out
    if print_.get("nozzle_diameter") is None and print_.get("nozzle_type") is None:
        return []
    return [_nozzle(1, print_.get("nozzle_diameter"), print_.get("nozzle_type"), None)]

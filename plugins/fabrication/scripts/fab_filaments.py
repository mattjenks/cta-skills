"""Filaments and colors of a Bambu Studio project: keep colors apart and add filaments.

A per-filament setting holds n x m values, m per filament in filament order, and m differs by key.
So m is always read from the project, never from a preset.
"""

from __future__ import annotations

import copy
import math
import xml.etree.ElementTree as ET

import fab_slice
from fab_db import FabError
from fab_printer import clean_text
from fab_project import MAX_FILAMENTS

PURGE = "280"                        # a new pair in a purge matrix
VECTOR = "140"                       # a new filament has two of these in the purge vector
VARIANTS = "filament_extruder_variant"
DEV_COUNT = "filament_dev_value_count"

# Per-filament keys no preset lists. The optional fan keys take the preset's value of another key.
_SOURCES = {
    "optional_cooling_fan_speed": "additional_cooling_fan_speed",
    "first_x_layer_optional_fan_speed": "first_x_layer_fan_speed",
    "close_optional_fan_first_x_layers": "close_additional_fan_first_x_layers",
    "optional_fan_full_speed_layer": "additional_fan_full_speed_layer",
}
# The others are copied from a filament the project has.
_FIXED = (*_SOURCES, "filament_diameter_map", "filament_idle_travel_cooling_enabled",
          "fins_extrude_safe_temp")
# Copied too, but only when they hold whole blocks: some exports keep one value or an old count.
_LOOSE = (
    "default_filament_colour", "enable_overhang_bridge_fan", "enable_pressure_advance",
    "pressure_advance", "filament_is_mixed", "filament_mixed_components",
    "filament_mixed_gradient", "filament_mixed_gradient_curve",
    "filament_mixed_gradient_per_part", "filament_mixed_gradient_range",
    "filament_mixed_sublayer_ratios", "filament_retract_length_toolchange",
    "filament_retract_restart_extra_toolchange", "first_x_layer_part_fan_speed",
    "ironing_fan_speed", "min_temperature_when_ec",
    "overhang_threshold_participating_cooling", "pre_start_fan_time")
_MARKERS = {"filament_colour_type": "1", "filament_volume_map": "0", "filament_nozzle_map": "0",
            "filament_map": "1"}
# Keys with their own rule, and the lists in a filament preset that belong to the printer.
_NOT_GENERIC = frozenset({
    "filament_colour", "filament_multi_colour", "filament_settings_id", "filament_ids",
    "filament_self_index", "flush_volumes_matrix", "flush_volumes_vector", "inherits_group",
    "different_settings_to_system", DEV_COUNT, "compatible_printers", "compatible_prints",
    *_MARKERS})


# --- colors --------------------------------------------------------------------------------

def _shifted(colour: str, step: int) -> str:
    """The color with every channel moved by `step`, down where up would pass 255."""
    channels = fab_slice._rgb(colour)
    moved = "".join(f"{c + step if c + step <= 255 else c - step:02X}" for c in channels)
    return f"#{moved}{colour[7:]}"


def distinct(colours: list[str]) -> tuple[list[str], list[dict]]:
    """The colors with later duplicates moved a shade, and what moved (filament numbers from 1)."""
    taken = {fab_slice._rgb(c) for c in colours}
    seen: set = set()
    out, moved = [], []
    for number, colour in enumerate(colours, 1):
        key = fab_slice._rgb(colour)
        if key is not None and key in seen:
            step = 1
            while fab_slice._rgb(_shifted(colour, step)) in taken:
                step += 1
            new = _shifted(colour, step)
            key = fab_slice._rgb(new)
            taken.add(key)
            moved.append({"filament": number, "from": colour, "to": new})
            colour = new
        seen.add(key)
        out.append(colour)
    return out, moved


def propose(wanted: dict[int, str], colours: list[str]) -> dict[int, int | None]:
    """A filament for each paint slot: the nearest close one, each used once, else None."""
    pairs = []
    for slot, colour in wanted.items():
        for number, have in enumerate(colours, 1):
            a, b = fab_slice._rgb(colour), fab_slice._rgb(have)
            if a and b and math.dist(a, b) < fab_slice.COLOUR_MATCH_DISTANCE:
                pairs.append((math.dist(a, b), slot, number))
    out: dict[int, int | None] = dict.fromkeys(wanted)
    used: set[int] = set()
    for _distance, slot, number in sorted(pairs):
        if out[slot] is None and number not in used:
            out[slot] = number
            used.add(number)
    return out


# --- filaments -----------------------------------------------------------------------------

def _per_filament(key: str, value: list, count: int) -> int:
    if len(value) % count:
        raise FabError(f"{clean_text(key, 80)} has {len(value)} values, which does not fit "
                       f"{count} filaments")
    return len(value) // count


def _preset_for(name: str, settings: dict) -> dict:
    """The resolved filament preset, refused when it is not for the project's printer."""
    try:
        flat = fab_slice.resolve_preset("filament", name)
    except fab_slice.SliceError as exc:
        raise FabError(str(exc)) from exc
    model = str(settings.get("printer_model") or "")
    nozzle = settings.get("nozzle_diameter")
    nozzle = nozzle[0] if isinstance(nozzle, list) and nozzle else "0.4"
    printers = {settings.get("printer_settings_id"), f"{model} {nozzle} nozzle"}
    allowed = flat.get("compatible_printers")
    if isinstance(allowed, list) and allowed:
        fits = any(p in allowed for p in printers)
    else:
        suffix = name.partition(" @BBL ")[2].split()
        fits = not suffix or suffix[0] == model.removeprefix("Bambu Lab ")
    if not fits:
        raise FabError(f"{clean_text(name)} is not a preset for the project's printer")
    return flat


def _preset_values(flat: dict, key: str, m: int, wanted: list) -> list | None:
    """The m values a preset gives one filament, or None when it cannot.

    A preset with one value or m values is used as it is. With more, `wanted`, the variants of the
    project's last filament, picks the per-variant values.
    """
    value = flat.get(key)
    if not isinstance(value, list) or not value:
        return None
    if len(value) == 1:
        return value * m
    if len(value) <= m:
        return value if len(value) == m else None
    variants = flat.get(VARIANTS)
    if (not key.startswith("filament_dev_") and isinstance(variants, list)
            and len(variants) == len(value) and len(wanted) == m):
        return [value[variants.index(w)] if w in variants else value[0] for w in wanted]
    return value[:m]


def _like(types: list, flat: dict, count: int) -> int:
    """The last project filament of the preset's type, else the last filament (from 0)."""
    kind = flat.get("filament_type")
    kind = kind[0] if isinstance(kind, list) and kind else None
    return next((i for i in reversed(range(min(count, len(types)))) if types[i] == kind),
                count - 1)


def _grown_matrix(matrix: list, count: int, total: int) -> list:
    """One table per nozzle; new pairs purge `PURGE`, a filament with itself purges nothing."""
    if not matrix or len(matrix) % (count * count):
        raise FabError(f"flush_volumes_matrix has {len(matrix)} values, which does not fit "
                       f"{count} filaments")
    out: list = []
    for start in range(0, len(matrix), count * count):
        for row in range(total):
            for column in range(total):
                if row < count and column < count:
                    out.append(matrix[start + row * count + column])
                else:
                    out.append("0" if row == column else PURGE)
    return out


def _grown_count(entry: str, count: int, twins: list) -> str:
    """One more number per new filament: its twin's when there is one each, else the last."""
    numbers = entry.rpartition(":")[2].split(",")
    more = [numbers[t] if t is not None and len(numbers) == count else numbers[-1] for t in twins]
    return ",".join([entry, *more])


def add_filaments(settings: dict, new: list[dict]) -> tuple[dict, list[str]]:
    """A changed copy with the new filaments, and the keys a preset did not fill.

    `new` holds {"preset": name, "colour": "#RRGGBB"} entries, in filament order. A preset the
    project already uses is copied from its last filament, as the app saved it.
    """
    ids, colours = settings.get("filament_settings_id"), settings.get("filament_colour")
    if not (isinstance(ids, list) and isinstance(colours, list) and ids
            and len(ids) == len(colours)):
        raise FabError("the project's filament lists are empty or do not agree")
    count, total = len(ids), len(ids) + len(new)
    if total > MAX_FILAMENTS:
        raise FabError(f"{total} filaments is more than {MAX_FILAMENTS}")
    out = copy.deepcopy(settings)
    if not new:
        return out, []
    presets = []
    for item in new:
        colour = item.get("colour")
        if not isinstance(colour, str) or not fab_slice._COLOUR_RE.fullmatch(colour):
            raise FabError(f"not a color: {clean_text(colour, 40)}")
        presets.append((item["preset"], colour.upper(), _preset_for(item["preset"], settings)))

    # For each new filament, the last project filament with the same preset (from 0), else None.
    twins = [next((i for i in reversed(range(count)) if ids[i] == name), None)
             for name, _, _ in presets]

    def has(key: str) -> bool:
        return isinstance(out.get(key), list) and bool(out[key])

    own = {"filament_colour": [c for _, c, _ in presets],
           "filament_multi_colour": [c for _, c, _ in presets],
           "filament_settings_id": [n for n, _, _ in presets],
           "filament_ids": [str(p.get("filament_id") or "") for _, _, p in presets]}
    for key, values in own.items():
        if has(key):
            _per_filament(key, out[key], count)
            if key == "filament_ids":
                values = [v if t is None else out[key][t] for v, t in zip(values, twins)]
            out[key] += values

    for key, marker in _MARKERS.items():
        if not has(key):
            continue
        if len(out[key]) == 1 and count > 1:
            # The slicer writes one value here for several filaments; only the map is widened.
            if key == "filament_map":
                out[key] = [marker] * total
            continue
        _per_filament(key, out[key], count)
        out[key] += [marker if t is None else out[key][t] for t in twins]

    listed = {k for _, _, p in presets for k, v in p.items() if isinstance(v, list)}
    wanted: list = []
    if has(VARIANTS):
        wanted = out[VARIANTS][-_per_filament(VARIANTS, out[VARIANTS], count):]
    copied: list[str] = []
    types = settings.get("filament_type")
    types = types if isinstance(types, list) else []
    grown = listed.union(_FIXED, _LOOSE, [VARIANTS]) - _NOT_GENERIC
    for key in [k for k in out if k in grown]:
        if (not has(key) or (key == "fins_extrude_safe_temp" and len(out[key]) != count)
                or (key in _LOOSE and len(out[key]) % count)):
            continue
        m = _per_filament(key, out[key], count)
        old = out[key][:]
        for (_, _, flat), twin in zip(presets, twins):
            source = _SOURCES.get(key) if key in (*_FIXED, *_LOOSE) else key
            values = None
            if twin is not None:
                values = old[twin * m:(twin + 1) * m]
            # The variants are the same list for every filament. G-code and file-name keys never
            # take text from a preset.
            elif not (source is None or key == VARIANTS or fab_slice.FORBIDDEN_KEY(key)):
                values = _preset_values(flat, source, m, wanted)
            if values is None:
                if key not in copied:
                    copied.append(key)
                end = count * m if key == VARIANTS else (_like(types, flat, count) + 1) * m
                values = old[end - m:end]
            out[key] += values

    if has("filament_self_index"):
        m = _per_filament("filament_self_index", out["filament_self_index"], count)
        out["filament_self_index"] += [str(n) for n in range(count + 1, total + 1)
                                       for _ in range(m)]
    if has("flush_volumes_matrix"):
        out["flush_volumes_matrix"] = _grown_matrix(out["flush_volumes_matrix"], count, total)
    if has("flush_volumes_vector"):
        # The slicer may already hold more than two per filament; those are enough.
        vector = out["flush_volumes_vector"]
        if len(vector) < 2 * count:
            raise FabError(f"flush_volumes_vector has {len(vector)} values, which does not fit "
                           f"{count} filaments")
        vector += [VECTOR] * (2 * total - len(vector))
    for key in ("different_settings_to_system", "inherits_group"):
        if has(key):
            whole = len(out[key]) == count + 2   # process, one per filament, machine
            out[key][-1:-1] = [out[key][1 + t] if whole and t is not None else "" for t in twins]
    if has(DEV_COUNT):
        out[DEV_COUNT] = [_grown_count(str(entry), count, twins) for entry in out[DEV_COUNT]]
    return out, copied


def grow_plate_maps(config: ET.Element, count: int) -> None:
    """Give `count` more filaments an entry in each plate's maps in model_settings.config."""
    for plate in config.findall("plate"):
        for meta in plate.findall("metadata"):
            entry = {"filament_maps": "1", "filament_volume_maps": "0"}.get(meta.get("key"))
            if entry:
                meta.set("value", " ".join(meta.get("value", "").split() + [entry] * count))

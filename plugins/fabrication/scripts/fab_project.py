"""Read a multi-plate Bambu Studio project: its plates, objects, parts and filaments.

Model files are streamed through expat, because one mesh entry can be close to 200 MB. Every
read keeps the limits and refusals of `fab_slice`.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import mmap
import os
import posixpath
import re
import shutil
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from array import array
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from itertools import chain
from pathlib import Path
from urllib.parse import unquote
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

import fab_db
import fab_mesh
import fab_slice
from fab_db import FabDbError, FabError
from fab_printer import clean_text
from fab_slice import SliceError

ROOT_MODEL = "3D/3dmodel.model"
MAX_PARTS = 200          # counting every copy
MAX_PLATES = 36
MAX_FILAMENTS = 16
MAX_OBJECTS = 1000
MAX_COORDINATE = 1e6     # mm
NAME_LIMIT = 64
ROLES = {"normal_part": "part", "support_blocker": "blocker", "support_enforcer": "enforcer",
         "modifier_part": "modifier", "negative_part": "negative"}
OTHER_PAINT = ("paint_supports", "paint_seam", "paint_fuzzy_skin")
IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
_SPLIT_CODE = re.compile(r"[0-9A-F]{2,}")
CONFIG_ENTRY = "Metadata/model_settings.config"
SETTINGS_ENTRY = "Metadata/project_settings.config"
# Old slices and old pictures: they no longer match an edited project.
_DROPPED = re.compile(
    r"Metadata/(plate_[^/]*\.gcode[^/]*|plate_[^/]*\.json|[^/]*\.png|slice_info\.config)",
    re.IGNORECASE)
_BATCH = 4096  # vertices or triangles written at a time
SAME_SIZE_MM = 0.05
ALIGN = ("same_center", "file")
NOT_COMPARED = "G-code could not be compared"
_DAMAGED = (OSError, EOFError, zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError)


@dataclass
class Part:
    number: int            # 1, 2, 3 ... in file order; the number the owner uses
    object_id: int         # id in 3dmodel.model
    mesh_id: int
    entry: str             # the archive entry that holds the mesh
    name: str
    role: str              # "part" | "blocker" | "enforcer" | "modifier" | "negative"
    filament: int
    local: tuple[float, ...]   # the component transform, 12 numbers
    world: tuple[float, ...]   # component then item, first copy
    uses: int              # components that name this mesh


@dataclass
class Project:
    path: Path
    settings: dict
    parts: list[Part]
    objects: list[dict]    # {"number", "id", "name", "plate": int | None, "copies": int,
    #                         "items": [build item transforms]}
    plates: list[dict]     # {"number", "name", "objects": [object numbers]}
    colours: list[str]
    ranges: bool
    custom_gcode: list = field(default_factory=list)


@dataclass
class MeshData:
    vertices: array        # array("d"), x y z x y z ...
    triangles: array       # array("i"), v1 v2 v3 ...
    slots: array           # array("B"), 0 = no attribute, else the filament number
    split: int             # triangles with a split paint code, stored as slot 0
    other_paint: dict[str, int]   # "paint_supports", "paint_seam", ... -> triangles that have it


@contextmanager
def _archive(path: Path):
    """The open archive and its checked entries; a damaged file is bad input."""
    try:
        with zipfile.ZipFile(path) as zf:
            yield zf, fab_slice._check_archive(zf)
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, NotImplementedError,
            RuntimeError) as exc:
        raise FabError(f"{clean_text(path.name, 80)} is not a readable 3MF") from exc


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1]


def _parse(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: list[int], start, end) -> None:
    """Stream one model entry. `start(tag, attributes)` and `end(tag)` get names with no prefix."""
    if info.file_size > fab_slice.MAX_MODEL_BYTES:
        raise fab_slice._too_large(info.filename)
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda tag, attrs: start(_local(tag), attrs)
    parser.EndElementHandler = lambda tag: end(_local(tag))
    with zf.open(info) as fh:
        reader = fab_slice._GuardedReader(fh, info.filename, fab_slice.MAX_MODEL_BYTES, budget)
        try:
            while chunk := reader.read(65536):
                parser.Parse(chunk, False)
            parser.Parse(b"", True)
        except (expat.ExpatError, LookupError, ValueError) as exc:
            raise FabError(f"{clean_text(info.filename, 120)} is not valid XML") from exc


def _id(value: object, what: str) -> int:
    text = str(value or "")
    if not (text.isascii() and text.isdigit() and len(text) <= 10):
        raise FabError(f"{what} has no numeric id")
    return int(text)


def _transform(text: str | None) -> tuple[float, ...]:
    if text is None:
        return IDENTITY
    try:
        m = tuple(float(v) for v in text.split())
    except ValueError:
        m = ()
    if len(m) != 12 or not all(math.isfinite(v) and abs(v) <= MAX_COORDINATE for v in m):
        raise FabError(f"a transform is not 12 usable numbers: {clean_text(text, 80)}")
    det = (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6])
           + m[2] * (m[3] * m[7] - m[4] * m[6]))
    if abs(det) <= 1e-12:
        raise FabError(f"a transform is flat: {clean_text(text, 80)}")
    return m


def _apply(m: tuple[float, ...], x: float, y: float, z: float) -> tuple[float, float, float]:
    """A 3MF transform: the point is a row, the last three numbers move it."""
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10],
            x * m[2] + y * m[5] + z * m[8] + m[11])


def _compose(first: tuple[float, ...], then: tuple[float, ...]) -> tuple[float, ...]:
    turn = then[:9] + (0.0, 0.0, 0.0)
    rows = [_apply(turn, *first[i:i + 3]) for i in (0, 3, 6)]
    return tuple(v for row in rows for v in row) + _apply(then, *first[9:])


def _read_root(zf: zipfile.ZipFile, by_name: dict) -> tuple[dict[int, dict], list[tuple]]:
    """The objects of 3D/3dmodel.model by id, and the build items as (object id, transform)."""
    info = by_name.get(ROOT_MODEL)
    if info is None:
        raise FabError("the 3MF has no 3D/3dmodel.model")
    objects: dict[int, dict] = {}
    items: list[tuple] = []
    current: list[dict] = []
    components = [0]

    def start(tag, attrs):
        if tag == "object":
            oid = _id(attrs.get("id"), "an object")
            if oid in objects:
                raise FabError(f"two objects have one id: {oid}")
            if len(objects) >= MAX_OBJECTS:
                raise FabError("the project has too many objects")
            objects[oid] = {"mesh": False, "components": []}
            current[:] = [objects[oid]]
        elif tag == "mesh" and current:
            current[0]["mesh"] = True
        elif tag == "component" and current:
            components[0] += 1
            if components[0] > MAX_PARTS:
                raise FabError(f"the project has more than {MAX_PARTS} parts")
            path = next((v for k, v in attrs.items() if _local(k) == "path"), None)
            current[0]["components"].append(
                (path, _id(attrs.get("objectid"), "a component"),
                 _transform(attrs.get("transform"))))
        elif tag == "item":
            if len(items) >= MAX_PARTS:
                raise FabError(f"the project has more than {MAX_PARTS} parts")
            items.append((_id(attrs.get("objectid"), "a build item"),
                          _transform(attrs.get("transform"))))

    def end(tag):
        if tag == "object":
            current.clear()

    _parse(zf, info, [fab_slice.MAX_MODELS_TOTAL], start, end)
    return objects, items


def _meta(elem) -> dict[str, str]:
    return {m.get("key", ""): m.get("value", "") for m in elem.findall("metadata")}


def _read_config(zf: zipfile.ZipFile, by_name: dict) -> tuple[dict[int, dict], list[dict]]:
    """model_settings.config: the objects with their parts by id, and the plates."""
    info = by_name.get("Metadata/model_settings.config")
    if info is None:
        return {}, []
    root = fab_slice._parse_xml("model_settings.config", fab_slice._read_entry(zf, info, True))
    objects: dict[int, dict] = {}
    for obj in root.findall("object"):
        oid = _id(obj.get("id"), "an object")
        if oid in objects:
            raise FabError(f"two objects have one id: {oid}")
        parts: dict[int, dict] = {}
        for part in obj.findall("part"):
            pid = _id(part.get("id"), "a part")
            if pid in parts:
                raise FabError(f"two parts of one object have one id: {pid}")
            parts[pid] = {**_meta(part), "subtype": part.get("subtype") or "normal_part"}
        objects[oid] = {"meta": _meta(obj), "parts": parts}
    plates = []
    for plate in root.findall("plate"):
        ids = [_id(_meta(i).get("object_id"), "a plate entry")
               for i in plate.findall("model_instance")]
        plates.append({"name": _meta(plate).get("plater_name", ""), "ids": ids})
    if len(plates) > MAX_PLATES:
        raise FabError(f"the project has more than {MAX_PLATES} plates")
    return objects, plates


def _filament(part: str | None, obj: str | None) -> int:
    """The part's own filament, else its object's, else 1. Empty or 0 means inherit."""
    for value in (part, obj):
        text = (value or "").strip()
        if text in ("", "0"):
            continue
        if not (text.isascii() and text.isdigit() and len(text) <= 2
                and 1 <= int(text) <= MAX_FILAMENTS):
            raise FabError(f"a filament number is not 1 to {MAX_FILAMENTS}: {clean_text(text, 20)}")
        return int(text)
    return 1


def _components(oid: int, objects: dict, by_name: dict) -> list[tuple[str, int, tuple]]:
    """(entry, mesh id, component transform) for one build object."""
    obj = objects[oid]
    if not obj["components"]:
        return [(by_name[ROOT_MODEL].filename, oid, IDENTITY)] if obj["mesh"] else []
    out = []
    for path, mesh_id, transform in obj["components"]:
        info = by_name.get((path or "/" + ROOT_MODEL).lstrip("/"))
        if info is None:
            raise FabError(f"a component has no mesh: {clean_text(path, 80)}")
        if info is by_name[ROOT_MODEL]:
            target = objects.get(mesh_id)
            if target and target["components"]:
                raise FabError("a component of a component is not supported")
            if not target or not target["mesh"]:
                raise FabError(f"a component has no mesh: object {mesh_id}")
        out.append((info.filename, mesh_id, transform))
    return out


def load(path: Path) -> Project:
    path = Path(path)
    try:
        read = fab_slice.read_project(path)
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, NotImplementedError,
            RuntimeError) as exc:
        raise FabError(f"{clean_text(path.name, 80)} is not a readable 3MF") from exc
    if read is None:
        raise FabError(f"{clean_text(path.name, 80)} holds no project settings")
    settings = read["settings"]
    colours = settings.get("filament_colour")
    colours = [clean_text(c, 16) for c in colours] if isinstance(colours, list) else []
    if len(colours) > MAX_FILAMENTS:
        raise FabError(f"the project has more than {MAX_FILAMENTS} filaments")
    with _archive(path) as (zf, by_name):
        objects, items = _read_root(zf, by_name)
        config, config_plates = _read_config(zf, by_name)
        if any(oid not in objects for oid, _ in items):
            raise FabError("a build item names an object that is not there")
        copies = Counter(oid for oid, _ in items)
        first: dict[int, tuple] = {}
        for oid, transform in items:
            first.setdefault(oid, transform)
        # A mesh object that only components name is not a use of itself.
        found = {oid: _components(oid, objects, by_name) for oid, obj in objects.items()
                 if obj["components"] or oid in copies or oid in config}

    for oid, obj in config.items():
        have = {mesh_id for _, mesh_id, _ in found.get(oid, [])}
        for pid in obj["parts"]:
            if pid not in have:
                raise FabError(f"part {pid} of object {oid} has no mesh")
    uses = Counter((entry, mesh_id) for comps in found.values() for entry, mesh_id, _ in comps)
    found = {oid: comps for oid, comps in found.items() if oid in copies}  # only what prints
    if sum(len(c) * copies[oid] for oid, c in found.items()) > MAX_PARTS:
        raise FabError(f"the project has more than {MAX_PARTS} parts")

    parts: list[Part] = []
    listed: list[dict] = []
    numbers: dict[int, int] = {}
    for oid, comps in found.items():
        obj = config.get(oid, {"meta": {}, "parts": {}})
        name = clean_text(obj["meta"].get("name", ""), NAME_LIMIT)
        numbers[oid] = len(listed) + 1
        listed.append({"number": numbers[oid], "id": oid, "name": name, "plate": None,
                       "copies": copies[oid], "items": [t for i, t in items if i == oid]})
        for entry, mesh_id, local in comps:
            meta = obj["parts"].get(mesh_id, {})
            subtype = meta.get("subtype", "normal_part")
            if subtype not in ROLES:
                raise FabError(f"unknown part type: {clean_text(subtype, 40)}")
            parts.append(Part(
                len(parts) + 1, oid, mesh_id, entry,
                clean_text(meta.get("name", ""), NAME_LIMIT) or name, ROLES[subtype],
                _filament(meta.get("extruder"), obj["meta"].get("extruder")), local,
                _compose(local, first[oid]), uses[(entry, mesh_id)]))

    plates = []
    for number, plate in enumerate(config_plates, 1):
        on_plate = list(dict.fromkeys(numbers[i] for i in plate["ids"] if i in numbers))
        for n in on_plate:
            if listed[n - 1]["plate"] is None:
                listed[n - 1]["plate"] = number
        plates.append({"number": number, "name": clean_text(plate["name"], NAME_LIMIT),
                       "objects": on_plate})
    return Project(path, settings, parts, listed, plates, colours, read["ranges"],
                   read["custom_gcode"])


def _coordinate(value: str | None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not abs(number) <= MAX_COORDINATE:  # also false for nan
        raise FabError(f"a vertex is not a number within 1e6 mm: {clean_text(value, 20)}")
    return number


def _add_triangle(mesh: MeshData, attrs: dict[str, str]) -> None:
    try:
        mesh.triangles.extend(array("i", [int(attrs["v1"]), int(attrs["v2"]), int(attrs["v3"])]))
    except (KeyError, ValueError, OverflowError):
        raise FabError("a triangle has a bad vertex number") from None
    code = attrs.get("paint_color", "")
    slot = fab_slice._paint_slot(code) if code else 0
    if slot is None:
        if not _SPLIT_CODE.fullmatch(code):
            raise FabError(f"unknown paint_color: {clean_text(code, 20)}")
        mesh.split += 1
        slot = 0
    mesh.slots.append(slot)
    for key in OTHER_PAINT:
        if attrs.get(key):
            mesh.other_paint[key] = mesh.other_paint.get(key, 0) + 1


def read_meshes(path: Path, wanted: set[tuple[str, int]]) -> dict[tuple[str, int], MeshData]:
    """The wanted meshes, keyed by (entry, mesh id), in one pass of each entry."""
    by_entry: dict[str, set[int]] = {}
    for entry, mesh_id in wanted:
        by_entry.setdefault(entry, set()).add(mesh_id)
    out: dict[tuple[str, int], MeshData] = {}
    budget = [fab_slice.MAX_MODELS_TOTAL]
    seen = {"vertex": 0, "triangle": 0}
    limits = {"vertex": 3 * fab_slice.MAX_PROJECT_TRIANGLES,
              "triangle": fab_slice.MAX_PROJECT_TRIANGLES}
    with _archive(Path(path)) as (zf, by_name):
        for entry, ids in by_entry.items():
            info = by_name.get(entry)
            if info is None:
                raise FabError(f"there is no mesh entry {clean_text(entry, 80)}")
            found: set[int] = set()
            current: list = [None, None]  # the object id, and its mesh when wanted

            def start(tag, attrs):
                if tag in seen:
                    seen[tag] += 1
                    if seen[tag] > limits[tag]:
                        raise FabError(f"{clean_text(info.filename, 120)} is too large to read")
                    mesh = current[1]
                    if mesh is None:
                        return
                    if tag == "vertex":
                        mesh.vertices.extend(
                            (_coordinate(attrs.get("x")), _coordinate(attrs.get("y")),
                             _coordinate(attrs.get("z"))))
                    else:
                        _add_triangle(mesh, attrs)
                elif tag == "object":
                    oid = _id(attrs.get("id"), "an object")
                    if oid in found:
                        raise FabError(f"two objects have one id: {oid}")
                    found.add(oid)
                    current[0] = oid
                elif tag == "mesh" and current[0] in ids:
                    current[1] = out[(entry, current[0])] = MeshData(
                        array("d"), array("i"), array("B"), 0, {})
                elif tag == "component" and info.filename.casefold() != ROOT_MODEL.casefold():
                    raise FabError("a component of a component is not supported")

            def end(tag):
                if tag == "object":
                    current[:] = [None, None]
                elif tag == "mesh" and current[1] is not None:
                    mesh = current[1]
                    count = len(mesh.vertices) // 3
                    if mesh.triangles and not (
                            0 <= min(mesh.triangles) and max(mesh.triangles) < count):
                        raise FabError("a triangle names a vertex that is not there")
                    current[1] = None

            _parse(zf, info, budget, start, end)
            missing = sorted(i for i in ids if (entry, i) not in out)
            if missing:
                raise FabError(f"{clean_text(info.filename, 120)} has no mesh {missing[0]}")
    return out


def bounds(mesh: MeshData, transform: tuple[float, ...] | None = None
           ) -> tuple[list[float], list[float]]:
    """The lowest and highest corner of a mesh, after `transform` when given."""
    v = mesh.vertices
    if not v:
        return [0.0] * 3, [0.0] * 3
    if transform is None:
        axes = [v[0::3], v[1::3], v[2::3]]
    else:
        axes = [array("d"), array("d"), array("d")]
        for i in range(0, len(v), 3):
            for axis, value in zip(axes, _apply(transform, v[i], v[i + 1], v[i + 2])):
                axis.append(value)
    return [min(a) for a in axes], [max(a) for a in axes]


def show(path: Path) -> dict:
    """The plates, objects, parts and filaments of a project, ready to print as JSON."""
    project = load(path)
    meshes = read_meshes(project.path, {(p.entry, p.mesh_id) for p in project.parts})
    numbers = {o["id"]: o["number"] for o in project.objects}
    parts = []
    for part in project.parts:
        mesh = meshes[(part.entry, part.mesh_id)]
        low, high = bounds(mesh, part.world)
        parts.append({
            "number": part.number, "object": numbers[part.object_id], "name": part.name,
            "role": part.role, "filament": part.filament,
            "size_mm": [round(h - l, 3) for l, h in zip(low, high)],
            "faces": len(mesh.slots), "uses": part.uses, "split": mesh.split,
            "other_paint": mesh.other_paint})
    kinds = project.settings.get("filament_type")
    presets = project.settings.get("filament_settings_id")

    def text(values, i):
        return clean_text(values[i], NAME_LIMIT) if isinstance(values, list) and i < len(values) \
            else None

    filaments = [{"number": i + 1, "colour": colour, "type": text(kinds, i),
                  "preset": text(presets, i)} for i, colour in enumerate(project.colours)]
    objects = [{k: o[k] for k in ("number", "name", "plate", "copies")} for o in project.objects]
    return {"plates": project.plates, "objects": objects, "parts": parts, "filaments": filaments,
            "ranges": project.ranges}


@dataclass
class Edits:
    meshes: dict[tuple[str, int], tuple[MeshData, int]]     # (entry, mesh id) -> mesh, own filament
    new_meshes: dict[str, list[tuple[int, MeshData, int]]]
    # entry -> [(mesh id, mesh, own filament)]
    root: list[tuple[int, int, bytes]]
    # byte splices of 3D/3dmodel.model: start, end, new text
    config: bytes | None                      # new model_settings.config
    settings: bytes | None                    # new project_settings.config
    new_attrs: dict[int, str] = field(default_factory=dict)
    # new mesh id -> more attributes for its <object> tag


def paint_attr(slot: int, own: int) -> str:
    """The attribute that paints a face with filament `slot` on a part of filament `own`."""
    if slot == 0 or slot == own:
        return ""
    if not 1 <= slot <= MAX_FILAMENTS:
        raise SliceError(f"there is no filament {slot}")
    code = {1: "4", 2: "8"}.get(slot) or format(slot - 3, "X") + "C"
    return f' paint_color="{code}"'


def _object_xml(prefix: str, mesh_id: int, mesh: MeshData, own: int,
                attrs: str = "") -> Iterator[bytes]:
    yield f'<{prefix}object id="{int(mesh_id)}"{attrs} type="model">'.encode()
    yield from _mesh_xml(prefix, mesh, own)
    yield f"</{prefix}object>".encode()


def _mesh_xml(prefix: str, mesh: MeshData, own: int) -> Iterator[bytes]:
    """A `<mesh>` element in pieces. Split paint and other paint are not written."""
    v, t, p = mesh.vertices, mesh.triangles, prefix
    yield f"<{p}mesh><{p}vertices>".encode()
    for low in range(0, len(v), 3 * _BATCH):
        yield "".join(
            f'<{p}vertex x="{v[i]:.6f}" y="{v[i + 1]:.6f}" z="{v[i + 2]:.6f}"/>'
            for i in range(low, min(low + 3 * _BATCH, len(v)), 3)).encode()
    yield f"</{p}vertices><{p}triangles>".encode()
    paint: dict[int, str] = {}
    faces = len(t) // 3
    for low in range(0, faces, _BATCH):
        out = []
        for f in range(low, min(low + _BATCH, faces)):
            slot = mesh.slots[f]
            if slot not in paint:
                paint[slot] = paint_attr(slot, own)
            out.append(f'<{p}triangle v1="{t[3 * f]}" v2="{t[3 * f + 1]}" '
                       f'v3="{t[3 * f + 2]}"{paint[slot]}/>')
        yield "".join(out).encode()
    yield f"</{p}triangles></{p}mesh>".encode()


def _walk(fh, name: str, start, end) -> None:
    """Parse an XML stream. `start(raw tag, attributes, first byte)` and
    `end(raw tag, first byte, byte after the element)` get byte offsets into the stream."""
    parser = expat.ParserCreate()
    held = bytearray()  # the bytes from where the parser has got to
    base = [0]

    def declared(version, encoding, standalone):
        if encoding and encoding.lower() not in ("utf-8", "us-ascii", "ascii"):
            raise SliceError(f"{clean_text(name, 120)} is not UTF-8, so it cannot be changed")

    def closed(tag):
        at = parser.CurrentByteIndex
        close = b"</" + tag.encode()
        after = at - base[0] + len(close)
        # A self-closing element reports the byte after itself, not an end tag.
        if held[at - base[0]:after] == close and held[after:after + 1] in (
                b">", b" ", b"\t", b"\r", b"\n"):
            end(tag, at, base[0] + held.index(b">", after) + 1)
        else:
            end(tag, at, at)

    parser.XmlDeclHandler = declared
    parser.StartElementHandler = lambda tag, attrs: start(tag, attrs, parser.CurrentByteIndex)
    parser.EndElementHandler = closed
    try:
        while chunk := fh.read(65536):
            held += chunk
            parser.Parse(chunk, False)
            done = parser.CurrentByteIndex - base[0]
            if done > 0:
                del held[:done]
                base[0] += done
        parser.Parse(b"", True)
    except (expat.ExpatError, LookupError, ValueError) as exc:
        raise SliceError(f"{clean_text(name, 120)} is not valid XML") from exc


def _model_splices(zf: zipfile.ZipFile, info: zipfile.ZipInfo, meshes: dict, new: list,
                   root: bool, attrs: dict[int, str]) -> list[tuple]:
    """(start, end, text) for the replaced and the added meshes of one model entry.

    A new object goes before `</resources>`. In the root model it goes before the first object,
    because an object must come before the object that uses it.
    """
    shown = clean_text(info.filename, 120)
    ids: set[int] = set()
    spans: dict[int, tuple] = {}
    spot: list = [None, ""]  # where new objects go, and the prefix there
    current: list = [None, 0]  # the object id, and the first byte of its mesh

    def start(tag, attrs, at):
        name = _local(tag)
        if name == "object":
            oid = _id(attrs.get("id"), "an object")
            if oid in ids:
                raise SliceError(f"{shown} has two objects with one id: {oid}")
            ids.add(oid)
            current[0] = oid
            if root and spot[0] is None:
                spot[:] = [at, tag[:-len(name)]]
        elif name == "mesh":
            current[1] = at

    def end(tag, at, after):
        name = _local(tag)
        if name == "mesh" and current[0] in meshes:
            spans[current[0]] = (current[1], after, tag[:-len(name)])
        elif name == "object":
            current[0] = None
        elif name == "resources" and spot[0] is None:
            spot[:] = [at, tag[:-len(name)]]

    with zf.open(info) as fh:
        _walk(fab_slice._GuardedReader(fh, info.filename, fab_slice.MAX_MODEL_BYTES),
              info.filename, start, end)
    missing = sorted(set(meshes) - set(spans))
    if missing:
        raise SliceError(f"{shown} has no mesh {missing[0]}")
    out = []
    for mesh_id, (first, after, prefix) in spans.items():
        mesh, own = meshes[mesh_id]
        out.append((first, after, lambda p=prefix, m=mesh, o=own: _mesh_xml(p, m, o)))
    if new:
        if spot[0] is None:
            raise SliceError(f"{shown} has no place for a new object")
        for mesh_id, mesh, own in new:
            if mesh_id in ids:
                raise SliceError(f"{shown} already has an object {mesh_id}")
            ids.add(mesh_id)
            out.append((spot[0], spot[0], lambda i=mesh_id, m=mesh, o=own:
                        _object_xml(spot[1], i, m, o, attrs.get(i, ""))))
    return out


def _rels_splices(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dropped: set[str]) -> list[tuple]:
    """Splices that remove the relationships whose target is a dropped entry."""
    head, _, _ = info.filename.rpartition("_rels/")  # the folder that targets start from
    first: list[int] = [0]
    gone: list[bool] = [False]
    out: list[tuple] = []

    def start(tag, attrs, at):
        if _local(tag) != "Relationship":
            return
        target = unquote(attrs.get("Target", ""))
        where = target if target.startswith("/") else "/" + head + target
        first[0] = at
        gone[0] = (attrs.get("TargetMode") != "External"
                   and posixpath.normpath(where).lstrip("/").casefold() in dropped)

    def end(tag, at, after):
        if _local(tag) == "Relationship" and gone[0]:
            out.append((first[0], after, lambda: iter(())))
            gone[0] = False

    _walk(io.BytesIO(fab_slice._read_entry(zf, info, True)), info.filename, start, end)
    return out


def _checked(splices: list[tuple], name: str) -> list[tuple]:
    """The splices in byte order; insertions at one place keep their order."""
    at = 0
    out = sorted(splices, key=lambda s: (s[0], s[1]))
    for start, end, _ in out:
        if not at <= start <= end:
            raise SliceError(f"a splice of {clean_text(name, 80)} overlaps another or is not valid")
        at = end
    return out


def _spliced(fh, splices: list[tuple], name: str) -> Iterator[bytes]:
    def take(size):
        while size > 0:
            chunk = fh.read(min(size, 65536))
            if not chunk:
                raise SliceError(f"a splice is past the end of {clean_text(name, 80)}")
            size -= len(chunk)
            yield chunk

    at = 0
    for start, end, new in splices:
        yield from take(start - at)
        yield from new()
        for _ in take(end - start):
            pass
        at = end
    while chunk := fh.read(65536):
        yield chunk


def _plan(zf: zipfile.ZipFile, by_name: dict, edits: Edits) -> list[tuple]:
    """The entries of the new file as (name, source info or None, new bytes, splices)."""
    dropped = {n.casefold() for n in by_name if _DROPPED.fullmatch(n)}
    whole: dict[str, bytes] = {}
    for name, data in ((CONFIG_ENTRY, edits.config), (SETTINGS_ENTRY, edits.settings)):
        if data is None:
            continue
        if len(data) > fab_slice.MAX_CONFIG_BYTES:
            raise fab_slice._too_large(name)
        info = by_name.get(name)
        whole[name if info is None else info.filename] = data

    def actual(entry: str) -> str:
        info = by_name.get(entry)
        if info is None:
            raise SliceError(f"there is no mesh entry {clean_text(entry, 80)}")
        return info.filename

    changes: dict[str, tuple[dict, list]] = {}
    for (entry, mesh_id), value in edits.meshes.items():
        changes.setdefault(actual(entry), ({}, []))[0][mesh_id] = value
    for entry, added in edits.new_meshes.items():
        if added:
            changes.setdefault(actual(entry), ({}, []))[1].extend(added)
    info = by_name.get(ROOT_MODEL)
    root = actual(ROOT_MODEL) if edits.root else info and info.filename
    splices = {name: _model_splices(zf, by_name[name], meshes, added, name == root,
                                    edits.new_attrs)
               for name, (meshes, added) in changes.items()}
    if edits.root:
        splices.setdefault(root, []).extend(
            (start, end, lambda text=bytes(text): iter((text,)))
            for start, end, text in edits.root)

    out = []
    for info in zf.infolist():
        name = info.filename
        if name.casefold() in dropped:
            continue
        if name in whole:
            out.append((name, info, whole.pop(name), []))
            continue
        cuts = splices.get(name, [])
        if dropped and name.casefold().endswith(".rels"):
            cuts = cuts + _rels_splices(zf, info, dropped)
        out.append((name, info, None, _checked(cuts, name)))
    out += [(name, None, data, []) for name, data in whole.items()]
    if sum(info.file_size for _, info, _, _ in out if info) > fab_slice.MAX_COPY_BYTES:
        raise fab_slice._too_large("the project")
    return out


def _content(zf: zipfile.ZipFile, info, data: bytes | None, splices: list, left: list[int]
             ) -> Iterator[bytes]:
    """The bytes of one entry of the new file."""
    if data is not None:
        yield data
        return
    with zf.open(info) as fh:
        yield from _spliced(fab_slice._Budget(fh, info.filename, left), splices, info.filename)


@contextmanager
def _source(path: Path):
    try:
        with zipfile.ZipFile(path) as zf:
            yield zf, fab_slice._check_archive(zf)
    except _DAMAGED as exc:
        raise SliceError(f"{clean_text(path.name, 80)} is not a readable 3MF") from exc


def rewrite(src: Path, dst: Path, edits: Edits) -> None:
    """Copy `src` to `dst` with `edits`. Old slices and pictures are left out.

    The source is never changed and an existing destination is never overwritten. A failed
    write leaves no destination.
    """
    src, dst = Path(src), Path(dst)
    with _source(src) as (zf, by_name):
        plan = _plan(zf, by_name, edits)
        try:
            raw = open(dst, "xb")
        except FileExistsError:
            raise SliceError(f"{clean_text(dst.name, 80)} already exists") from None
        except OSError as exc:
            raise FabDbError(f"cannot write {clean_text(dst.name, 80)}") from exc
        try:
            left, models = [fab_slice.MAX_COPY_BYTES], 0
            with raw, zipfile.ZipFile(raw, "w") as out:
                for name, info, data, splices in plan:
                    new = zipfile.ZipInfo(name, info.date_time if info else (1980, 1, 1, 0, 0, 0))
                    new.compress_type = info.compress_type if info else zipfile.ZIP_DEFLATED
                    if info:
                        new.external_attr = info.external_attr
                        if info.is_dir():
                            out.writestr(new, b"")
                            continue
                    model = name.casefold().endswith(".model")
                    size = 0
                    with out.open(new, "w") as target:
                        for chunk in _content(zf, info, data, splices, left):
                            size += len(chunk)
                            if model:
                                models += len(chunk)
                                if (size > fab_slice.MAX_MODEL_BYTES
                                        or models > fab_slice.MAX_MODELS_TOTAL):
                                    raise fab_slice._too_large(name)
                            target.write(chunk)
        except OSError as exc:
            dst.unlink(missing_ok=True)
            raise FabDbError(f"cannot write {clean_text(dst.name, 80)}") from exc
        except BaseException:
            dst.unlink(missing_ok=True)
            raise


def check_rewrite(src: Path, edits: Edits) -> None:
    """Refuse now what `rewrite` would refuse in the source. Writes nothing."""
    with _source(Path(src)) as (zf, by_name):
        _plan(zf, by_name, edits)


# The check below states its own rules and reads the files its own way. It shares no code with
# the writer above, so a mistake there cannot hide itself here.

# The entries that an edit leaves out, one pattern for each folder level.
_EXPECT_GONE = tuple(p.split("/") for p in (
    "metadata/plate_*.gcode*", "metadata/plate_*.json", "metadata/*.png",
    "metadata/slice_info.config"))


def _expect_gone(name: str) -> bool:
    levels = name.lower().split("/")
    return any(len(levels) == len(pattern) and all(map(fnmatchcase, levels, pattern))
               for pattern in _EXPECT_GONE)


@contextmanager
def _spooled(zf: zipfile.ZipFile, info: zipfile.ZipInfo):
    """One entry unpacked to a temporary file and mapped, so it is never held in memory."""
    with tempfile.TemporaryFile() as tmp:
        with zf.open(info) as fh:
            shutil.copyfileobj(fab_slice._Budget(fh, info.filename,
                                                 [fab_slice.MAX_MODEL_BYTES]), tmp)
        tmp.flush()
        if not tmp.tell():
            raise SliceError(f"{clean_text(info.filename, 120)} is empty")
        with mmap.mmap(tmp.fileno(), 0, access=mmap.ACCESS_READ) as data:
            yield data


def _locate(data: mmap.mmap, name: str, swapped: set[int], added: set[int]
            ) -> tuple[dict[int, tuple[int, int]], dict[int, tuple[int, int, str]]]:
    """The byte spans of the `<mesh>` of each swapped or added object, and the span of each
    added object with the prefix of the resources it is in."""
    meshes: dict[int, tuple[int, int]] = {}
    objects: dict[int, tuple[int, int, str]] = {}
    open_tags: list[tuple] = []  # (tag, first byte, object id or None, prefix)
    parser = expat.ParserCreate()

    def start(tag, attrs):
        local = tag.rsplit(":", 1)[-1]
        oid = _id(attrs.get("id"), "an object") if local == "object" else None
        open_tags.append((local, parser.CurrentByteIndex, oid, tag[:-len(local)]))

    def end(tag):
        local, first, oid, _ = open_tags.pop()
        at = parser.CurrentByteIndex
        close = b"</" + tag.encode()
        after = at
        # An end tag starts here. A self-closing element reports the byte after itself.
        if data[at:at + len(close)] == close and data[at + len(close)] in b"> \t\r\n":
            after = data.find(b">", at) + 1
        parent = open_tags[-1] if open_tags else ("", 0, None, "")
        if local == "mesh" and (parent[2] in swapped or parent[2] in added):
            meshes[parent[2]] = (first, after)
        elif local == "object" and oid in added:
            if parent[0] != "resources" or oid in objects:
                raise SliceError(f"object {oid} is not once among the resources")
            objects[oid] = (first, after, parent[3])

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        for low in range(0, len(data), 65536):
            parser.Parse(data[low:low + 65536], False)
        parser.Parse(b"", True)
    except (expat.ExpatError, LookupError, ValueError) as exc:
        raise SliceError(f"{clean_text(name, 120)} is not valid XML") from exc
    if set(meshes) != swapped | added or set(objects) != added:
        raise SliceError(f"{clean_text(name, 120)} differs: a mesh is not where it belongs")
    return meshes, objects


def _check_model(old: mmap.mmap, new: mmap.mmap, name: str, swapped: set[int],
                 added: set[int], root: list[tuple[int, int, bytes]],
                 attrs: dict[int, str]) -> None:
    """Every byte of `new` outside the edit must be the byte of `old`, in the same order."""
    differs = SliceError(f"the new file differs in {clean_text(name, 120)}")
    old_meshes, _ = _locate(old, name, swapped, set())
    new_meshes, new_objects = _locate(new, name, swapped, added)
    for oid, (first, after, prefix) in new_objects.items():
        mesh_first, mesh_after = new_meshes[oid]
        head = f'<{prefix}object id="{oid}"{attrs.get(oid, "")} type="model">'.encode()
        if (new[first:mesh_first] != head
                or new[mesh_after:after] != f"</{prefix}object>".encode()):
            raise differs
    # (first and last byte of the source, then the swapped mesh id or the new text)
    cuts = [(*span, mesh_id) for mesh_id, span in old_meshes.items()]
    cuts = sorted(cuts + list(root), key=lambda cut: (cut[0], cut[1]))
    inserted = {first: after for first, after, _ in new_objects.values()}
    stops = sorted(inserted)
    at = [0, 0]  # in the source, in the new file

    def skip_objects():
        while at[1] in inserted:
            at[1] = inserted.pop(at[1])

    def same(upto):
        while at[0] < upto:
            skip_objects()
            stop = next((s for s in stops if s > at[1]), len(new))
            size = min(upto - at[0], stop - at[1], 65536)
            if size <= 0 or old[at[0]:at[0] + size] != new[at[1]:at[1] + size]:
                raise differs
            at[0] += size
            at[1] += size
        skip_objects()

    for first, after, what in cuts:
        if not at[0] <= first <= after <= len(old):
            raise differs
        same(first)
        if isinstance(what, int):
            if new_meshes[what][0] != at[1]:
                raise differs
            at[1] = new_meshes[what][1]
        else:
            if new[at[1]:at[1] + len(what)] != what:
                raise differs
            at[1] += len(what)
        at[0] = after
    same(len(old))
    if inserted or at[1] != len(new):
        raise differs


def _check_rels(old: bytes, new: bytes, name: str, gone: set[str]) -> None:
    """The only relationships missing from `new` are those whose target is a dropped entry."""
    folder = posixpath.dirname(posixpath.dirname("/" + name))  # where relative targets start

    def dropped(link: ET.Element) -> bool:
        if link.tag.rsplit("}", 1)[-1] != "Relationship" or link.get("TargetMode") == "External":
            return False
        target = posixpath.join(folder, unquote(link.get("Target", "")))
        return posixpath.normpath(target).lstrip("/").casefold() in gone

    def tree(elem: ET.Element) -> tuple:
        return (elem.tag, elem.attrib, (elem.text or "").strip(),
                [tree(child) for child in elem])

    try:
        before, after = ET.fromstring(old), ET.fromstring(new)
    except ET.ParseError as exc:
        raise SliceError(f"{clean_text(name, 120)} is not valid XML") from exc
    links = list(before)
    expected = [link for link in links if not dropped(link)]
    if len(expected) == len(links):
        same = old == new
    else:
        same = (before.tag, before.attrib) == (after.tag, after.attrib) and \
            [tree(c) for c in expected] == [tree(c) for c in after]
    if not same:
        raise SliceError(f"{clean_text(name, 120)} has a relationship that changed")


def _entry_digest(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    sha = hashlib.sha256()
    with zf.open(info) as fh:
        budget = fab_slice._Budget(fh, info.filename, [fab_slice.MAX_COPY_BYTES])
        while chunk := budget.read(65536):
            sha.update(chunk)
    return sha.digest()


def _compare(src: Path, dst: Path, edits: Edits) -> dict:
    """Check every entry of `dst` against `src` and the edits that were asked for."""
    unchanged, changed = 0, []
    with _source(src) as (old, old_names), _source(dst) as (new, new_names):

        def actual(entry: str) -> str:
            info = old_names.get(entry)
            return entry if info is None else info.filename

        whole = {actual(name): data for name, data in
                 ((CONFIG_ENTRY, edits.config), (SETTINGS_ENTRY, edits.settings))
                 if data is not None}
        swapped: dict[str, set[int]] = {}
        added: dict[str, set[int]] = {}
        for entry, mesh_id in edits.meshes:
            swapped.setdefault(actual(entry), set()).add(mesh_id)
        for entry, meshes in edits.new_meshes.items():
            if meshes:
                added.setdefault(actual(entry), set()).update(m[0] for m in meshes)
        root = actual(ROOT_MODEL) if edits.root else None
        edited = set(swapped) | set(added) | ({root} if root else set())

        names = old.namelist()
        kept = [n for n in names if not _expect_gone(n)]
        gone = {n.casefold() for n in names if _expect_gone(n)}
        expected = kept + [n for n in whole if n not in kept]
        if sorted(expected) != sorted(new.namelist()) or edited - set(kept):
            raise SliceError("the new file does not hold the expected entries")

        for name in expected:
            info = old_names.get(name) if name in kept else None
            got = new_names[name]
            same = False  # known to hold the source bytes
            if name in whole:
                if fab_slice._read_entry(new, got, False) != whole[name]:
                    raise SliceError(f"the new file differs in {clean_text(name, 120)}")
            elif name in edited:
                with _spooled(old, info) as before, _spooled(new, got) as after:
                    _check_model(before, after, name, swapped.get(name, set()),
                                 added.get(name, set()), edits.root if name == root else [],
                                 edits.new_attrs)
            elif gone and name.casefold().endswith(".rels"):
                _check_rels(fab_slice._read_entry(old, info, True),
                            fab_slice._read_entry(new, got, True), name, gone)
            else:
                if _entry_digest(old, info) != _entry_digest(new, got):
                    raise SliceError(f"the new file differs in {clean_text(name, 120)}")
                same = True
            if info is not None and (same or _entry_digest(old, info) == _entry_digest(new, got)):
                unchanged += 1
            else:
                changed.append(name)
    return {"unchanged": unchanged, "changed": sorted(changed)}


def _check_meshes(dst: Path, edits: Edits, count: int) -> None:
    """The written meshes read back as asked, and no face names a filament above `count`."""
    wanted = dict(edits.meshes)
    for entry, added in edits.new_meshes.items():
        wanted.update({(entry, mesh_id): (mesh, own) for mesh_id, mesh, own in added})
    project = load(dst)
    meshes = read_meshes(dst, {(p.entry, p.mesh_id) for p in project.parts} | set(wanted))
    for mesh in meshes.values():
        high = max(mesh.slots, default=0)
        if high > count:
            raise SliceError(f"a face is painted with filament {high} of {count}")
    for key, (mesh, own) in wanted.items():
        got = meshes[key]
        if (got.triangles != mesh.triangles or len(got.vertices) != len(mesh.vertices)
                or any(abs(a - b) > 1e-6 for a, b in zip(got.vertices, mesh.vertices))
                or got.slots != array("B", (0 if s == own else s for s in mesh.slots))
                or got.split or got.other_paint):
            raise SliceError(f"mesh {key[1]} does not read back as written")


def verify(src: Path, dst: Path, edits: Edits, count: int) -> dict:
    """Check a file that `rewrite` made; `count` is its number of filaments.

    Any failure removes `dst`. Returns {"unchanged": n, "changed": [entry names]}.
    """
    src, dst = Path(src), Path(dst)
    try:
        same = os.path.samefile(src, dst)
    except OSError:  # one of them is not there
        same = src.resolve() == dst.resolve()
    if same:
        raise SliceError("the new file is the source file")
    try:
        result = _compare(src, dst, edits)
        _check_meshes(dst, edits, count)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    return result


def tidy_config(config: ET.Element) -> None:
    """Remove the plate metadata of model_settings.config that names a dropped entry."""
    for plate in config.findall("plate"):
        for meta in plate.findall("metadata"):
            if _DROPPED.fullmatch(meta.get("value", "").lstrip("/")):
                plate.remove(meta)


# --- a new mesh and where it goes -----------------------------------------------------------

def _det(m: tuple[float, ...]) -> float:
    return (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6])
            + m[2] * (m[3] * m[7] - m[4] * m[6]))


def _check_coordinates(vertices: array) -> None:
    if not all(-MAX_COORDINATE <= v <= MAX_COORDINATE for v in vertices):  # also false for nan
        raise FabError("a vertex is not a number within 1e6 mm")


def _file_colours(zf: zipfile.ZipFile, by_name: dict) -> list[str | None]:
    """The `filament_colour` list of a new file; a color that is not one is None."""
    info = by_name.get(SETTINGS_ENTRY)
    if info is None:
        return []
    try:
        settings = json.loads(fab_slice._read_entry(zf, info, False))
    except (ValueError, RecursionError):
        raise FabError("the settings of the new file are not valid JSON") from None
    values = settings.get("filament_colour") if isinstance(settings, dict) else None
    if not isinstance(values, list):
        return []
    return [v.upper() if isinstance(v, str) and fab_slice._COLOUR_RE.fullmatch(v) else None
            for v in values[:MAX_FILAMENTS]]


def _read_new(path: Path) -> tuple[MeshData, dict]:
    """`new_mesh`, and what the file says about its paint: {"own", "painted", "colours"}."""
    path = Path(path)
    shown = clean_text(path.name, 80)
    own, colours, transform = 1, [], IDENTITY
    if path.suffix.lower() == ".stl":
        stl = fab_mesh.read_stl(path)
        mesh = MeshData(array("d", chain.from_iterable(stl.vertices)),
                        array("i", chain.from_iterable(stl.faces)),
                        array("B", bytes(len(stl.faces))), 0, {})
    elif path.suffix.lower() == ".3mf":
        with _archive(path) as (zf, by_name):
            objects, items = _read_root(zf, by_name)
            config, _plates = _read_config(zf, by_name)
            colours = _file_colours(zf, by_name)
            if any(oid not in objects for oid, _ in items):
                raise FabError("a build item names an object that is not there")
            found = [(oid, entry, mesh_id, _compose(local, item)) for oid, item in items
                     for entry, mesh_id, local in _components(oid, objects, by_name)]
        if len(found) != 1:
            raise FabError(f"{shown} must hold one mesh, placed once; it holds {len(found)}")
        oid, entry, mesh_id, transform = found[0]
        obj = config.get(oid, {"meta": {}, "parts": {}})
        own = _filament(obj["parts"].get(mesh_id, {}).get("extruder"), obj["meta"].get("extruder"))
        mesh = read_meshes(path, {(entry, mesh_id)})[(entry, mesh_id)]
    else:
        raise FabError(f"{shown} is not a .3mf or .stl file")
    if not mesh.triangles:
        raise FabError(f"{shown} has no triangles")
    if transform != IDENTITY:
        det = _det(transform)
        if abs(det) <= 1e-12:
            raise FabError(f"the transforms of {shown} are flat")
        mesh.vertices = array("d", chain.from_iterable(
            _apply(transform, *mesh.vertices[i:i + 3]) for i in range(0, len(mesh.vertices), 3)))
        if det < 0:  # mirrored: swap two corners, so the faces still face outwards
            t = mesh.triangles
            t[1::3], t[2::3] = t[2::3], t[1::3]
    _check_coordinates(mesh.vertices)
    codes = mesh.slots.tobytes()
    painted = len(codes) != codes.count(0) + codes.count(own)
    mesh.slots = array("B", codes.translate(bytes([own]) + bytes(range(1, 256))))
    return mesh, {"own": own, "painted": painted, "colours": colours}


def new_mesh(path: Path) -> MeshData:
    """The one mesh of a .3mf or .stl file, with its transforms applied.

    Slot 0 becomes the file's own filament for that part, 1 without settings.
    """
    return _read_new(path)[0]


def _sizes(low: list[float], high: list[float]) -> list[float]:
    return [h - l for l, h in zip(low, high)]


def _same_size(a: list[float], b: list[float]) -> bool:
    return all(abs(x - y) <= SAME_SIZE_MM + 1e-9 for x, y in zip(a, b))


def _round(value: float) -> float:
    return round(value, 3) + 0.0


def _text_size(size: list[float]) -> str:
    return " x ".join(f"{v:g}" for v in size)


def _to_local(m: tuple[float, ...], x: float, y: float, z: float) -> tuple[float, ...]:
    """The move in the part's own coordinates that moves it by (x, y, z) on the plate."""
    det = _det(m)
    if abs(det) <= 1e-12:
        raise FabError("the transforms of the part are flat")
    inverse = (
        (m[4] * m[8] - m[5] * m[7], m[2] * m[7] - m[1] * m[8], m[1] * m[5] - m[2] * m[4]),
        (m[5] * m[6] - m[3] * m[8], m[0] * m[8] - m[2] * m[6], m[2] * m[3] - m[0] * m[5]),
        (m[3] * m[7] - m[4] * m[6], m[1] * m[6] - m[0] * m[7], m[0] * m[4] - m[1] * m[3]))
    return tuple((x * inverse[0][k] + y * inverse[1][k] + z * inverse[2][k]) / det
                 for k in range(3))


def place(mesh: MeshData, old: MeshData, world: tuple[float, ...], align: str | None,
          reference: MeshData | None) -> tuple[MeshData, dict]:
    """`mesh` moved into the coordinates of the part that holds `old` and sits at `world`.

    "file" moves it as `reference` has to move to lie on `old`. "same_center" matches the x and y
    centers and the lowest point on the plate. Without `align` a same size part takes the old
    place; another size is marked "needs_align" and placed as "same_center".
    """
    old_low, old_high = bounds(old, world)
    new_low, new_high = bounds(mesh, world)
    old_size, new_size = _sizes(old_low, old_high), _sizes(new_low, new_high)
    same = _same_size(old_size, new_size)
    report = {"align": align or ("same_size" if same else None),
              "needs_align": align is None and not same,
              "old_size_mm": [_round(v) for v in old_size],
              "new_size_mm": [_round(v) for v in new_size]}
    if align == "file":
        if reference is None:
            raise FabError('align "file" needs the previous file of the part')
        ref_size = _sizes(*bounds(reference, world))
        if not _same_size(ref_size, old_size):
            raise FabError(
                "the previous file is not the part in the project: it is "
                f"{_text_size([_round(v) for v in ref_size])} mm and the part is "
                f"{_text_size(report['old_size_mm'])} mm")
        (a_low, a_high), (b_low, b_high) = bounds(old), bounds(reference)
        move = [(a_low[k] + a_high[k] - b_low[k] - b_high[k]) / 2 for k in range(3)]
    else:
        move = _to_local(world, (old_low[0] + old_high[0] - new_low[0] - new_high[0]) / 2,
                         (old_low[1] + old_high[1] - new_low[1] - new_high[1]) / 2,
                         old_low[2] - new_low[2])
    vertices = array("d", mesh.vertices)
    for k in range(3):
        vertices[k::3] = array("d", [v + move[k] for v in mesh.vertices[k::3]])
    _check_coordinates(vertices)
    return MeshData(vertices, mesh.triangles, mesh.slots, mesh.split, mesh.other_paint), report


# --- the request, the digest and the G-code -------------------------------------------------

def request_keys(value: object, allowed: set[str], what: str) -> dict:
    if not isinstance(value, dict):
        raise FabError(f"{what} must be an object")
    if set(value) - allowed:
        raise FabError(f"{what}: the only keys are {', '.join(sorted(allowed))}")
    return value


def workspace_file(value: object, suffixes: tuple[str, ...], what: str) -> Path:
    """A regular file inside the workspace, resolved."""
    if not isinstance(value, str) or not value or len(value) > 4096 or "\0" in value:
        raise FabError(f"{what} must be a file path")
    try:
        path = fab_db.inside_workspace(value)
        found = path.is_file()
    except (OSError, ValueError) as exc:
        raise FabError(f"{what} is not a usable path") from exc
    if not found:
        raise FabError(f"{what} is not a file in the workspace: {clean_text(value, 200)}")
    if path.suffix.lower() not in suffixes:
        raise FabError(f"{what} must be a {' or '.join(suffixes)} file")
    return path


def _colour(value: object, what: str) -> str:
    if not isinstance(value, str) or not fab_slice._COLOUR_RE.fullmatch(value):
        raise FabError(f"{what} is not a color like #00AE42: {clean_text(value, 40)}")
    return value.upper()


def _by_paint(value: object, what: str) -> dict[int, object]:
    """A request object keyed by paint number."""
    if value is None:
        return {}
    numbers = {str(n): n for n in range(1, MAX_FILAMENTS + 1)}
    if not isinstance(value, dict) or set(value) - set(numbers):
        raise FabError(f"{what} must be an object keyed by paint number, 1 to {MAX_FILAMENTS}")
    return {numbers[k]: v for k, v in value.items()}


def colour_request(value: object) -> dict[int, str]:
    """The `colours` of a request part: paint number to wanted color."""
    return {n: _colour(v, "a color") for n, v in _by_paint(value, "colours").items()}


def filament_request(value: object) -> dict[int, int | dict]:
    """The `filaments` of a request part: paint number to a project filament or a new one."""
    out: dict = {}
    for number, choice in _by_paint(value, "filaments").items():
        if type(choice) is int and 1 <= choice <= MAX_FILAMENTS:
            out[number] = choice
        elif (isinstance(choice, dict) and set(choice) == {"preset", "colour"}
                and isinstance(choice["preset"], str)):
            out[number] = {"preset": choice["preset"],
                           "colour": _colour(choice["colour"], "a new filament's color")}
        else:
            raise FabError(f"a filament is a number from 1 to {MAX_FILAMENTS}, or an object with "
                           f"preset and colour: paint number {number}")
    return out


def _file_sha(path: Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def digest(command: str, design: str, request: dict, files: list[Path]) -> str:
    """sha256 of the command, the design, the request and the bytes of every file."""
    sha = hashlib.sha256(json.dumps([command, design, request], sort_keys=True).encode())
    for path in files:
        sha.update(_file_sha(path).encode())
    return sha.hexdigest()


def _preset(kind: str, name: object) -> dict | None:
    try:
        return fab_slice.resolve_preset(kind, name)
    except fab_slice.SliceError:
        return None


def _has_core(settings: dict) -> bool:
    """True when the settings name the printer and process and list the filaments alike."""
    lists = [settings.get(k) for k in
             ("filament_settings_id", "filament_colour", "filament_type")]
    return (all(isinstance(settings.get(k), str) and settings[k]
                for k in ("printer_settings_id", "print_settings_id", "printer_model"))
            and all(isinstance(v, list) and v for v in lists)
            and len({len(v) for v in lists}) == 1)


def _load_full(path: Path) -> Project:
    """`load` for a write: no file is written without full settings."""
    project = load(path)
    if not _has_core(project.settings):
        raise FabError("the project does not hold full settings, so nothing can be written; "
                       "open it in Bambu Studio and save it")
    return project


def gcode_notes(project: Project) -> list[str]:
    """The G-code keys that differ from the printer's system preset.

    Custom layer G-code is refused, as in `slice`.
    """
    settings = project.settings
    nozzle = settings.get("nozzle_diameter")
    nozzle = nozzle[0] if isinstance(nozzle, list) and nozzle else "0.4"
    machine = _preset("machine", f"{settings.get('printer_model')} {nozzle} nozzle")
    fab_slice.refuse_custom_gcode({"custom_gcode": project.custom_gcode}, machine or {})
    if machine is None:
        return [NOT_COMPARED]
    ids = settings.get("filament_settings_id")
    reference = {
        "machine": machine,
        "process": _preset("process", settings.get("print_settings_id")) or {},
        "filaments": [_preset("filament", i) or {} for i in ids] if isinstance(ids, list) else []}
    return fab_slice._gcode_problems(settings, [], reference)


# --- colors and filaments -------------------------------------------------------------------

_VIRTUAL = 100   # from here up: paint numbers, in pictures, for colors that have no filament yet


class Filaments:
    """The paint of new meshes mapped to the filaments of one project.

    Call `map` for each new mesh, then `finish` once.
    """

    def __init__(self, project: Project):
        self.project = project
        self.count = len(project.colours)
        self.new: list[dict] = []          # {"preset", "colour"}, in filament order
        self.open: dict[int, str] = {}     # virtual paint number -> wanted color or ""

    def _add(self, choice: dict) -> tuple[int, bool]:
        """The filament with this preset and color (alpha aside), and whether it is a new one."""
        def key(preset: object, colour: str) -> tuple:
            return preset, fab_slice._rgb(colour)

        wanted = key(choice["preset"], choice["colour"])
        presets = self.project.settings.get("filament_settings_id")
        presets = presets if isinstance(presets, list) else []
        for number, have in enumerate(zip(presets, self.project.colours), 1):
            if key(*have) == wanted:
                return number, False
        keys = [key(f["preset"], f["colour"]) for f in self.new]
        if wanted not in keys:
            if self.count + len(self.new) >= MAX_FILAMENTS:
                raise FabError(f"the request needs more than {MAX_FILAMENTS} filaments")
            keys.append(wanted)
            self.new.append(choice)
        return self.count + keys.index(wanted) + 1, True

    def map(self, mesh: MeshData, file_colours: list, colours: dict[int, str],
            filaments: dict, own: int | None) -> tuple[MeshData, list[dict]]:
        """The mesh with project filament numbers as slots, and its color table.

        `mesh` comes from `new_mesh`; `own` is the filament of the part it goes into, and None
        when a number with no color must not take it. A table row with "filament": None has no
        filament yet, and the mesh cannot be written.
        """
        from fab_filaments import propose  # fab_filaments imports this module
        codes = mesh.slots.tobytes()
        numbers = sorted(set(codes))
        unused = sorted((set(colours) | set(filaments)) - set(numbers))
        if unused:
            raise FabError(f"the new file has no paint number {unused[0]}")
        rows, waiting = [], {}
        for number in numbers:
            wanted = colours.get(number) or (
                file_colours[number - 1] if 0 < number <= len(file_colours) else None)
            row = {"paint": number, "faces": codes.count(number), "wanted": wanted,
                   "filament": None, "choice": "proposed"}
            choice = filaments.get(number)
            if type(choice) is int:
                if choice > self.count:
                    raise FabError(f"the project has no filament {choice}")
                row.update(filament=choice, choice="chosen")
            elif choice:
                filament, added = self._add(choice)
                row.update(filament=filament, choice="chosen")
                if added:
                    row["new"] = choice
            elif wanted:
                waiting[number] = wanted
            elif len(numbers) == 1:  # a plain file keeps the part's filament
                row["filament"] = own
            rows.append(row)
        taken = {r["filament"] for r in rows if r["choice"] == "chosen"}
        near = propose(waiting, ["" if n in taken else c
                                 for n, c in enumerate(self.project.colours, 1)])
        table = bytearray(range(256))
        for row in rows:
            if row["paint"] in near:
                row["filament"] = near[row["paint"]]
            if row["filament"] is None:
                virtual = min(_VIRTUAL + len(self.open), 255)
                self.open[virtual] = row["wanted"] or ""
                table[row["paint"]] = virtual
            else:
                table[row["paint"]] = row["filament"]
        slots = array("B", codes.translate(table))
        return MeshData(mesh.vertices, mesh.triangles, slots, mesh.split, mesh.other_paint), rows

    def finish(self) -> dict:
        """The new settings bytes (None when unchanged), what changed, and the picture colors."""
        from fab_filaments import add_filaments, distinct
        old = self.project.settings
        out, copied = add_filaments(old, self.new) if self.new else (dict(old), [])
        moved: list[dict] = []
        colours = out.get("filament_colour")
        if isinstance(colours, list):
            out["filament_colour"], moved = distinct(colours)
            multi = out.get("filament_multi_colour")
            if moved and isinstance(multi, list):
                multi = list(multi)
                for change in moved:
                    i = change["filament"] - 1
                    if i < len(multi) and multi[i] == change["from"]:
                        multi[i] = change["to"]
                out["filament_multi_colour"] = multi
        data = None
        if out != old:
            try:
                data = json.dumps(out, indent=4, ensure_ascii=False).encode()
            except UnicodeEncodeError:
                raise FabError("the project settings hold text that is not Unicode") from None
        shown = [clean_text(c, 16) for c in out.get("filament_colour") or []]
        added = [{"number": self.count + i, "preset": clean_text(f["preset"]),
                  "colour": shown[self.count + i - 1]} for i, f in enumerate(self.new, 1)]
        picture = shown + [""] * (255 - len(shown))
        for number, colour in self.open.items():
            picture[number - 1] = colour
        return {"settings": data, "count": self.count + len(self.new), "recoloured": moved,
                "filaments_added": added, "filament_keys_copied": copied,
                "picture_colours": picture}


# --- the config, the lift and the pictures --------------------------------------------------

def read_config_tree(path: Path) -> ET.Element | None:
    """model_settings.config as a tree to change, or None when there is none."""
    with _archive(Path(path)) as (zf, by_name):
        info = by_name.get(CONFIG_ENTRY)
        if info is None:
            return None
        return fab_slice._parse_xml("model_settings.config",
                                    fab_slice._read_entry(zf, info, True))


def config_bytes(config: ET.Element | None, added: int) -> bytes | None:
    """The config for `Edits`: tidied, with map entries for `added` new filaments."""
    if config is None:
        return None
    tidy_config(config)
    if added:
        from fab_filaments import grow_plate_maps
        grow_plate_maps(config, added)
    return ET.tostring(config, encoding="utf-8", xml_declaration=True)


def _count_faces(config: ET.Element | None, part: Part, faces: int, added: int) -> None:
    """Keep the face counts of model_settings.config true: the part's `mesh_stat`, and the
    object's total, which counts printable parts only and grows by `added`."""
    for obj in config.findall("object") if config is not None else ():
        if obj.get("id") != str(part.object_id):
            continue
        for stat in obj.findall(f"part[@id='{part.mesh_id}']/mesh_stat[@face_count]"):
            stat.set("face_count", str(faces))
        for meta in obj.findall("metadata[@face_count]"):
            total = meta.get("face_count")
            if part.role == "part" and total.isascii() and total.isdigit() and len(total) <= 10:
                meta.set("face_count", str(int(total) + added))


def lifts(project: Project, object_id: int, meshes: dict[int, MeshData]) -> list[float]:
    """For each copy, the lowest point of the object's parts (role "part") above the plate.

    `meshes` holds the mesh of each of those parts, by part number.
    """
    obj = next(o for o in project.objects if o["id"] == object_id)
    parts = [p for p in project.parts if p.object_id == object_id and p.role == "part"]
    seen: dict[tuple, float] = {}
    out = []
    for item in obj["items"]:
        low = []
        for part in parts:
            m = _compose(part.local, item)
            key = (part.number, m[2], m[5], m[8])
            if key not in seen:
                v = meshes[part.number].vertices
                seen[key] = min((x * m[2] + y * m[5] + z * m[8]
                                 for x, y, z in zip(v[0::3], v[1::3], v[2::3])), default=0.0)
            low.append(seen[key] + m[11])
        out.append(min(low, default=0.0))
    return out


_ITEM_TAG = re.compile(rb"""<(?:[\w.-]+:)?item(?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*?(?=\s*/?>)""")
_TRANSFORM_ATTR = re.compile(rb"""\stransform\s*=\s*(["'])(.*?)\1""", re.DOTALL)


def _lowered(text: str | None, drop: float) -> str:
    numbers = list(_transform(text))
    numbers[11] -= drop
    return " ".join(f"{v:.9g}" for v in numbers)


def settle(project: Project, drops: dict[int, list[float]], config: ET.Element | None
           ) -> list[tuple[int, int, bytes]]:
    """Move each copy of the named objects (by id) down by its drop, in z only.

    Returns the `Edits.root` splices for the build items and changes the matching
    `assemble_item` of `config`.
    """
    if not drops:
        return []
    with _archive(project.path) as (zf, by_name):
        info = by_name[ROOT_MODEL]
        with zf.open(info) as fh:
            reader = fab_slice._GuardedReader(fh, info.filename, fab_slice.MAX_MODEL_BYTES)
            data = bytearray()
            while chunk := reader.read(65536):
                data += chunk
    found: list[tuple[int, int]] = []   # (object id, first byte) of each build item
    parser = expat.ParserCreate()

    def start(tag, attrs):
        if _local(tag) == "item":
            found.append((_id(attrs.get("objectid"), "a build item"), parser.CurrentByteIndex))

    parser.StartElementHandler = start
    parser.Parse(bytes(data), True)
    out, copy = [], Counter()
    for oid, at in found:
        number, copy[oid] = copy[oid], copy[oid] + 1
        if oid not in drops:
            continue
        tag = _ITEM_TAG.match(data, at)
        if tag is None:
            raise FabError("a build item cannot be changed")
        text = tag.group(0)
        attr = _TRANSFORM_ATTR.search(text)
        new = _lowered(attr.group(2).decode() if attr else None, drops[oid][number]).encode()
        if attr:
            text = text[:attr.start(2)] + new + text[attr.end(2):]
        else:
            text += b' transform="' + new + b'"'
        out.append((at, tag.end(), bytes(text)))
    for item in config.iter("assemble_item") if config is not None else ():
        for oid, values in drops.items():
            copies = {str(n): drop for n, drop in enumerate(values)}
            copy_id = item.get("instance_id", "0")
            if item.get("object_id") == str(oid) and copy_id in copies:
                item.set("transform", _lowered(item.get("transform"), copies[copy_id]))
    return out


def bed_size(settings: dict) -> tuple[float, float]:
    """The x and y size of the printable area, 256 x 256 when the settings give none."""
    size = [0.0, 0.0]
    area = settings.get("printable_area")
    for point in area if isinstance(area, list) else []:
        try:
            values = [float(v) for v in str(point).split("x")]
        except ValueError:
            continue
        if len(values) == 2:
            size = [max(a, b) for a, b in zip(size, values)]
    return tuple(v if 1 <= v <= 10_000 else 256.0 for v in size)


def shape(part: Part, mesh: MeshData, transform: tuple[float, ...], colours: list[str]) -> dict:
    """One part as `fab_plates` draws it."""
    return {"mesh": mesh, "transform": transform, "role": part.role, "own": part.filament,
            "colours": colours}


def plate_shapes(project: Project, plate: dict, meshes: dict[int, MeshData],
                 colours: list[str]) -> list[dict]:
    """The shapes of one plate, in plate coordinates. `meshes` is by part number."""
    bed = bed_size(project.settings)
    columns = math.ceil(math.sqrt(len(project.plates)))

    def corner(number: int) -> tuple[float, float]:
        row, column = divmod(number - 1, columns)
        return column * 1.2 * bed[0], -row * 1.2 * bed[1]

    def nearest(item: tuple, object_number: int) -> int:
        """The plate, of those that list the object, whose middle is nearest to this copy."""
        listed = [p["number"] for p in project.plates if object_number in p["objects"]]
        return min(listed, key=lambda n: math.dist(
            item[9:11], [c + size / 2 for c, size in zip(corner(n), bed)]))

    offset = corner(plate["number"])
    out = []
    for number in plate["objects"]:
        obj = project.objects[number - 1]
        for item in obj["items"]:
            if nearest(item, number) != plate["number"]:
                continue
            for part in project.parts:
                if part.object_id == obj["id"]:
                    m = _compose(part.local, item)
                    m = m[:9] + (m[9] - offset[0], m[10] - offset[1], m[11])
                    out.append(shape(part, meshes[part.number], m, colours))
    return out


_CUTS_IN = ("modifier", "negative")   # roles that do nothing away from their object
_OFF_OBJECT = "the shape does not touch the object; check its position or align"


def _misses(shape_box: tuple, boxes: list[tuple]) -> bool:
    """True when the box `shape_box` stays clear of the box around all of `boxes`.

    A box is (low, high) as `bounds` gives it, all in the object's coordinates. Touching is fine.
    """
    low, high = shape_box
    return any(low[k] > max(b[1][k] for b in boxes) + 1e-3
               or high[k] < min(b[0][k] for b in boxes) - 1e-3 for k in range(3))


# --- swap -----------------------------------------------------------------------------------

_SWAP_KEYS = {"part", "file", "align", "previous", "colours", "filaments"}
_PRINTABLE_ONLY = "colours and filaments are only for a printable part"


def swap_request(request: dict) -> tuple[dict, list[Path]]:
    """The checked request with resolved paths, and every file it names."""
    request_keys(request, {"input", "parts", "settle"}, "the request")
    settle_wanted = request.get("settle", False)
    if not isinstance(settle_wanted, bool):
        raise FabError("settle must be true or false")
    given = request.get("parts")
    if not isinstance(given, list) or not 1 <= len(given) <= MAX_PARTS:
        raise FabError(f"parts must be a list of 1 to {MAX_PARTS} entries")
    source = workspace_file(request.get("input"), (".3mf",), "input")
    files, parts, seen = [source], [], set()
    for entry in given:
        request_keys(entry, _SWAP_KEYS, "a part")
        number, align = entry.get("part"), entry.get("align")
        if type(number) is not int or number < 1:
            raise FabError("part must be a part number from project show")
        if number in seen:
            raise FabError(f"part {number} is in the request twice")
        seen.add(number)
        if align is not None and align not in ALIGN:
            raise FabError(f"align must be {' or '.join(ALIGN)}")
        part = {"part": number, "align": align,
                "file": workspace_file(entry.get("file"), (".3mf", ".stl"), "file"),
                "previous": None if entry.get("previous") is None else workspace_file(
                    entry["previous"], (".3mf", ".stl"), "previous"),
                "colours": colour_request(entry.get("colours")),
                "filaments": filament_request(entry.get("filaments"))}
        files += [f for f in (part["file"], part["previous"]) if f]
        parts.append(part)
    return {"input": source, "parts": parts, "settle": settle_wanted}, files


def _read_parts(project: Project, parts: list[Part]) -> dict[int, MeshData]:
    """The mesh of each part, by part number."""
    read = read_meshes(project.path, {(p.entry, p.mesh_id) for p in parts})
    return {p.number: read[(p.entry, p.mesh_id)] for p in parts}


def _on_plates(project: Project, touched: set[int], have: dict[int, MeshData]
               ) -> tuple[list[dict], dict[int, MeshData]]:
    """The plates that hold a touched object (by id), and `have` with the mesh of every other
    part on them."""
    numbers = {o["number"] for o in project.objects if o["id"] in touched}
    plates = [p for p in project.plates if numbers & set(p["objects"])]
    shown = {project.objects[n - 1]["id"] for p in plates for n in p["objects"]} | touched
    missing = [p for p in project.parts if p.object_id in shown and p.number not in have]
    return plates, {**have, **_read_parts(project, missing)}


def _plate_draws(project: Project, plates: list[dict], meshes: dict[int, MeshData],
                 colours: list[str]) -> list[tuple]:
    """A (stem, draw) pair for each of the plates."""
    import fab_plates  # fab_plates imports this module
    out = []
    for plate in plates:
        def draw(path, plate=plate):
            fab_plates.plate_picture(plate_shapes(project, plate, meshes, colours),
                                     bed_size(project.settings), path)

        out.append(("project-plate", draw))
    return out


def _lost_paint(old: MeshData, new: MeshData, own: int, painted: bool) -> dict:
    """The paint a swap does not keep. Whole-face color is lost only with an unpainted new file."""
    out = {side: {"color": 0, "split": mesh.split,
                  **{key: mesh.other_paint.get(key, 0) for key in OTHER_PAINT}}
           for side, mesh in (("old", old), ("new", new))}
    if not painted:
        codes = old.slots.tobytes()
        out["old"]["color"] = len(codes) - codes.count(0) - codes.count(own)
    return out


def prepare_swap(spec: dict) -> dict:
    """Everything a swap changes, for the preview and for the write. Writes nothing.

    `spec` comes from `swap_request`. Returns {"source", "edits", "count", "problems",
    "answer", "pictures"}: `problems` stop a write, and `pictures()` gives (stem, draw) pairs.
    """
    project = _load_full(spec["input"])
    notes = gcode_notes(project)
    chosen = []
    for entry in spec["parts"]:
        if entry["part"] > len(project.parts):
            raise FabError(f"the project has no part {entry['part']}")
        part = project.parts[entry["part"] - 1]
        if part.uses > 1:
            raise FabError(f"the mesh of part {part.number} is used by {part.uses} parts, so it "
                           "cannot be swapped alone")
        if part.filament > len(project.colours):
            raise FabError(f"the project has no filament {part.filament}, which part "
                           f"{part.number} uses")
        if part.role != "part" and (entry["colours"] or entry["filaments"]):
            raise FabError(_PRINTABLE_ONLY)
        chosen.append((part, entry))
    swapped = {part.number for part, _ in chosen}
    touched = {part.object_id for part, _ in chosen}
    objects = {o["id"]: o for o in project.objects}

    old = _read_parts(project, [p for p in project.parts if p.number in swapped
                                or (p.object_id in touched and p.role == "part")])
    filaments = Filaments(project)
    files: dict[Path, tuple] = {}
    new, problems, rows, edits = dict(old), [], [], {}
    for part, entry in chosen:
        for path in (entry["file"], entry["previous"]):
            if path and path not in files:
                files[path] = _read_new(path)
        mesh, info = files[entry["file"]]
        reference = files[entry["previous"]][0] if entry["previous"] else None
        mesh, placement = place(mesh, old[part.number], part.world, entry["align"], reference)
        if part.role == "part":
            # A lone painted number is not the part's own.
            mesh, table = filaments.map(mesh, info["colours"], entry["colours"],
                                        entry["filaments"],
                                        None if info["painted"] else part.filament)
            lost = _lost_paint(old[part.number], mesh, part.filament, info["painted"])
        else:  # only a printable part is painted
            lost = {"old": _lost_paint(old[part.number], old[part.number], part.filament,
                                       False)["old"],
                    "new": _lost_paint(mesh, mesh, info["own"], False)["old"]}
            table = []
            mesh = replace(mesh, slots=array("B", [part.filament]) * len(mesh.slots))
        new[part.number] = mesh
        edits[(part.entry, part.mesh_id)] = (mesh, part.filament)

        old_size, new_size = placement.pop("old_size_mm"), placement.pop("new_size_mm")
        if placement["needs_align"]:
            problems.append(
                f"part {part.number} has another size: old {_text_size(old_size)} mm, new "
                f"{_text_size(new_size)} mm; give align same_center or file")
        problems += [f"paint number {r['paint']} of part {part.number} has no filament; "
                     "give one in filaments" for r in table if r["filament"] is None]
        obj = objects[part.object_id]
        rows.append({"part": part.number, "name": part.name, "role": part.role,
                     "object": obj["number"], "filament": part.filament, "copies": obj["copies"],
                     "old_size_mm": old_size, "new_size_mm": new_size, "placement": placement,
                     "colours": table, "paint_lost": lost})

    changes = filaments.finish()
    picture_colours = changes.pop("picture_colours")
    count, settings = changes.pop("count"), changes.pop("settings")
    config = read_config_tree(project.path)
    for part, _ in chosen:
        faces = len(new[part.number].slots)
        _count_faces(config, part, faces, faces - len(old[part.number].slots))
    lifted = {object_id: lifts(project, object_id, new) for object_id in touched}
    drops = {object_id: values for object_id, values in lifted.items()
             if spec["settle"] and any(abs(v) > 1e-3 for v in values)}
    for (part, _), row in zip(chosen, rows):
        values = [_round(v) for v in lifted[part.object_id]]
        row["lift_mm"] = max(values, key=abs)
        if len(set(values)) > 1:
            row["lifts_mm"] = values
    root = settle(project, drops, config)
    result = Edits(meshes=edits, new_meshes={}, root=root,
                   config=config_bytes(config, len(changes["filaments_added"])),
                   settings=settings)

    def pictures() -> list[tuple]:
        import fab_plates  # fab_plates imports this module
        plates, was = _on_plates(project, touched, old)
        now = {**was, **{n: new[n] for n in swapped}}

        def lowered(m: tuple, drop: float) -> tuple:
            return m[:11] + (m[11] - drop,)

        after = [dict(o, items=[lowered(m, d) for m, d in zip(o["items"], drops[o["id"]])])
                 if o["id"] in drops else o for o in project.objects]
        out = _plate_draws(replace(project, objects=after), plates, now, picture_colours)
        for part, _ in chosen:
            mates = [p for p in project.parts if p.object_id == part.object_id]
            drop = drops.get(part.object_id, [0.0])[0]

            def draw_pair(path, mates=mates, drop=drop):
                fab_plates.pair_picture(
                    [shape(p, was[p.number], p.world, project.colours) for p in mates],
                    [shape(p, now[p.number], lowered(p.world, drop), picture_colours)
                     for p in mates], path)

            out.append(("project-part", draw_pair))
        return out

    return {"source": project.path, "edits": result, "count": count, "problems": problems,
            "answer": {"gcode_changed": notes, "settle": spec["settle"], **changes,
                       "parts": rows, "problems": problems},
            "pictures": pictures}


# --- add ------------------------------------------------------------------------------------

ADD_KEYS = {"input", "object", "file", "name", "role", "filament", "align", "reference",
            "infill", "walls", "colours", "filaments"}
_SUBTYPES = {role: subtype for subtype, role in ROLES.items()}
_INFILL = re.compile(r"(100|[1-9]?[0-9])%")
MAX_WALLS = 20
_NO_MOVE = "1 0 0 0 1 0 0 0 1 0 0 0"
_NOT_XML = re.compile("[\ud800-\udfff\ufffe\uffff]")


def _part_name(value: object) -> str:
    """A part name exactly as given: one that would have to be cleaned or cut is refused."""
    if (not isinstance(value, str) or not value.strip() or _NOT_XML.search(value)
            or clean_text(value, NAME_LIMIT) != value):
        raise FabError(f"name must be 1 to {NAME_LIMIT} characters of plain text")
    return value


def add_request(request: dict) -> tuple[dict, list[Path]]:
    """The checked request with resolved paths, and every file it names."""
    request_keys(request, ADD_KEYS, "the request")
    role, align, number = request.get("role"), request.get("align"), request.get("object")
    if not isinstance(role, str) or role not in _SUBTYPES:
        raise FabError(f"role must be one of {', '.join(sorted(_SUBTYPES))}")
    if type(number) is not int or number < 1:
        raise FabError("object must be an object number from project show")
    if align not in ALIGN:
        raise FabError(f"align must be {' or '.join(ALIGN)}")
    filament = request.get("filament")
    if filament is not None:
        if type(filament) is not int or not 1 <= filament <= MAX_FILAMENTS:
            raise FabError(f"filament must be a number from 1 to {MAX_FILAMENTS}")
        if role not in ("part", "modifier"):
            raise FabError("only a part or a modifier takes a filament")
    colours = colour_request(request.get("colours"))
    filaments = filament_request(request.get("filaments"))
    if role != "part" and (colours or filaments):
        raise FabError(_PRINTABLE_ONLY)
    infill, walls = request.get("infill"), request.get("walls")
    if role != "modifier" and (infill is not None or walls is not None):
        raise FabError("only a modifier takes infill and walls")
    if infill is not None and not (isinstance(infill, str) and _INFILL.fullmatch(infill)):
        raise FabError("infill must be 0% to 100%")
    if walls is not None and not (type(walls) is int and 0 <= walls <= MAX_WALLS):
        raise FabError(f"walls must be a whole number from 0 to {MAX_WALLS}")
    spec = {"object": number, "role": role, "align": align, "filament": filament,
            "infill": infill, "walls": walls, "name": _part_name(request.get("name")),
            "colours": colours, "filaments": filaments,
            "input": workspace_file(request.get("input"), (".3mf",), "input"),
            "file": workspace_file(request.get("file"), (".3mf", ".stl"), "file"),
            "reference": None}
    files = [spec["input"], spec["file"]]
    reference = request.get("reference")
    if (reference is None) == (align == "file"):
        raise FabError('align "file" needs a reference, and only align "file" takes one')
    if reference is not None:
        request_keys(reference, {"part", "file"}, "reference")
        if type(reference.get("part")) is not int:
            raise FabError("reference part must be a part number from project show")
        path = workspace_file(reference.get("file"), (".3mf", ".stl"), "reference file")
        spec["reference"] = {"part": reference["part"], "file": path}
        files.append(path)
    return spec, files


def _number(value: str | None) -> int:
    """An id as a number, 0 when it is not one."""
    ok = value and value.isascii() and value.isdigit() and len(value) <= 10
    return int(value) if ok else 0


def _survey(path: Path, config: ET.Element) -> tuple[int, dict, Counter, int]:
    """The highest id in any model entry or the config, the name of the UUID attribute of each
    object by (entry, id), the triangles of each model entry, and the components of the root
    model, printed or not."""
    named = [e.get(key) for e in config.iter() for key in ("id", "object_id")]
    named += [m.get("value") for m in config.iter("metadata") if m.get("key") == "object_id"]
    top = max(map(_number, named), default=0)
    components = 0
    uuids: dict[tuple[str, int], str | None] = {}
    faces: Counter = Counter()
    budget = [fab_slice.MAX_MODELS_TOTAL]
    with _archive(path) as (zf, _):
        for info in zf.infolist():
            if not info.filename.casefold().endswith(".model"):
                continue

            def start(tag, attrs):
                nonlocal top, components
                if tag == "component" and info.filename.casefold() == ROOT_MODEL.casefold():
                    components += 1
                if tag == "triangle":
                    faces[info.filename] += 1
                elif tag != "vertex" and "id" in attrs:
                    oid = _number(attrs["id"])
                    top = max(top, oid)
                    if tag == "object":
                        uuids[(info.filename, oid)] = next(
                            (k for k in attrs if _local(k) == "UUID"), None)

            _parse(zf, info, budget, start, lambda tag: None)
    return top, uuids, faces, components


def _component_spot(path: Path, object_id: int) -> tuple[int, list[tuple[str, dict]]]:
    """In the root model: the first byte of the object's `</components>`, and the (tag,
    attributes) of its components in order."""
    found: list[tuple[str, dict]] = []
    spot: list = [None]
    inside = [False]

    def start(tag, attrs, at):
        if _local(tag) == "object":
            inside[0] = _id(attrs.get("id"), "an object") == object_id
        elif _local(tag) == "component" and inside[0]:
            found.append((tag, attrs))

    def end(tag, at, after):
        if _local(tag) == "object":
            inside[0] = False
        elif _local(tag) == "components" and inside[0]:
            spot[0] = at

    with _archive(path) as (zf, by_name):
        info = by_name[ROOT_MODEL]
        with zf.open(info) as fh:
            _walk(fab_slice._GuardedReader(fh, info.filename, fab_slice.MAX_MODEL_BYTES),
                  info.filename, start, end)
    if not found or spot[0] is None:
        raise FabError("this object holds its mesh itself, so a part cannot be added to it")
    return spot[0], found


def _component_xml(tag: str, like: dict, mesh_id: int, transform: str, new_uuid: str) -> bytes:
    """A component written as its sibling `like` is: the same tag, path and UUID attributes."""
    attrs = {k: v for k, v in like.items() if _local(k) == "path"}
    attrs["objectid"] = str(mesh_id)
    attrs.update({k: new_uuid for k in like if _local(k) == "UUID"})
    attrs["transform"] = transform
    text = "".join(f" {k}={quoteattr(v)}" for k, v in attrs.items())
    return f"<{tag}{text}/>".encode()


def _config_part(obj: ET.Element, spec: dict, mesh_id: int, local: tuple, faces: int,
                 new_uuid: str) -> None:
    """Put the new `<part>` after the object's last part."""
    siblings = obj.findall("part")
    part = ET.Element("part", id=str(mesh_id), subtype=_SUBTYPES[spec["role"]])
    if any(p.get("uuid") for p in siblings):
        part.set("uuid", new_uuid)
    # The same transform as 16 numbers, row by row, with the move in the last column.
    matrix = [local[i] for k in range(3) for i in (k, k + 3, k + 6, k + 9)] + [0, 0, 0, 1]
    offsets = (m.get("value") for p in siblings
               for m in p.findall("metadata[@key='source_offset_z']"))
    values = [("name", spec["name"]), ("matrix", " ".join(f"{v:.9g}" for v in matrix)),
              ("source_offset_z", next(offsets, None)), ("extruder", spec["filament"]),
              ("sparse_infill_density", spec["infill"]), ("wall_loops", spec["walls"])]
    for key, value in values:
        if value is not None:
            ET.SubElement(part, "metadata", key=key, value=str(value))
    zeros = ("edges_fixed", "degenerate_facets", "facets_removed", "facets_reversed",
             "backwards_edges")
    ET.SubElement(part, "mesh_stat", {"face_count": str(faces), **dict.fromkeys(zeros, "0")})
    children = list(obj)
    after = children.index(siblings[-1]) + 1 if siblings else len(children)
    obj.insert(after, part)


def prepare_add(spec: dict) -> dict:
    """Everything an added part changes, for the preview and for the write. Writes nothing.

    `spec` comes from `add_request`. Returns what `prepare_swap` returns.
    """
    project = _load_full(spec["input"])
    notes = gcode_notes(project)
    if spec["object"] > len(project.objects):
        raise FabError(f"the project has no object {spec['object']}")
    obj = project.objects[spec["object"] - 1]
    mates = [p for p in project.parts if p.object_id == obj["id"]]
    if not mates:
        raise FabError("this object has no parts, so a part cannot be added to it")
    printable = [p for p in mates if p.role == "part"]
    reference = spec["reference"]
    if reference:
        template = next((p for p in mates if p.number == reference["part"]), None)
        if template is None:
            raise FabError(f"part {reference['part']} is not a part of object {spec['object']}")
    else:
        template = (printable or mates)[0]
    copies = {o["id"]: o["copies"] for o in project.objects}
    too_many = f"with this part the project has more than {MAX_PARTS} parts"
    if sum(copies[p.object_id] for p in project.parts) + obj["copies"] > MAX_PARTS:
        raise FabError(too_many)
    config = read_config_tree(project.path)
    settings = None if config is None else config.find(f"object[@id='{obj['id']}']")
    if settings is None:
        raise FabError("the project has no part settings for this object")
    own = spec["filament"] or _filament(None, _meta(settings).get("extruder"))
    if own > len(project.colours):
        raise FabError(f"the project has no filament {own}")

    centred_on = printable or mates
    old = _read_parts(project, [p for p in mates if p in centred_on or p is template])
    mesh, info = _read_new(spec["file"])
    if reference:
        local = template.local
        mesh, _ = place(mesh, old[template.number], template.world, "file",
                        _read_new(reference["file"])[0])
    else:
        # The object's printable parts as one mesh, in the object's coordinates.
        local = IDENTITY
        points = array("d")
        for part in centred_on:
            v = old[part.number].vertices
            for i in range(0, len(v), 3):
                points.extend(_apply(part.local, v[i], v[i + 1], v[i + 2]))
        union = MeshData(points, array("i"), array("B"), 0, {})
        mesh, _ = place(mesh, union, obj["items"][0], "same_center", None)

    top, uuids, faces, components = _survey(project.path, config)
    if components + 1 > MAX_PARTS:  # `load` counts these too
        raise FabError(too_many)
    new_id, new_faces = top + 1, len(mesh.slots)
    if new_id >= 2 ** 31:
        raise FabError("the project has no free id for a new part")
    if sum(faces[e] for e in {p.entry for p in project.parts}) + new_faces \
            > fab_slice.MAX_PROJECT_TRIANGLES:
        raise FabError("with this part the project has too many triangles (more than "
                       f"{fab_slice.MAX_PROJECT_TRIANGLES})")

    filaments = Filaments(project)
    table: list[dict] = []
    if spec["role"] == "part":
        lost = _lost_paint(mesh, mesh, own, True)["new"]  # its whole-face paint is mapped
        # A plain file on a chosen filament takes it, whatever color the file names.
        plain = spec["filament"] and not (info["painted"] or spec["colours"] or spec["filaments"])
        # A lone painted number is not the part's own, unless a filament was given for it.
        keep = None if info["painted"] and not spec["filament"] else own
        mesh, table = filaments.map(mesh, [] if plain else info["colours"], spec["colours"],
                                    spec["filaments"], keep)
    else:  # only a printable part is painted
        lost = _lost_paint(mesh, mesh, info["own"], False)["old"]
        mesh.slots = array("B", bytes([own]) * new_faces)
    problems = [f"paint number {r['paint']} has no filament; give one in filaments"
                for r in table if r["filament"] is None]
    if spec["role"] in _CUTS_IN and printable and _misses(
            bounds(mesh, local), [bounds(old[p.number], p.local) for p in printable]):
        problems.append(f"part {spec['name']}: {_OFF_OBJECT}")
    changes = filaments.finish()
    picture_colours = changes.pop("picture_colours")
    count, new_settings = changes.pop("count"), changes.pop("settings")

    sha = _file_sha(project.path)

    def new_uuid(where: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{sha}:{new_id}:{where}"))

    spot, components = _component_spot(project.path, obj["id"])
    tag, like = components[mates.index(template)]
    transform = like.get("transform", _NO_MOVE) if reference else _NO_MOVE
    component = _component_xml(tag, like, new_id, transform, new_uuid("component"))
    uuid_key = uuids.get((template.entry, template.mesh_id))
    attrs = {new_id: f' {uuid_key}="{new_uuid("object")}"'} if uuid_key else {}

    # Number 0 stands for the new part here. In the written file it follows the object's parts.
    added = Part(0, obj["id"], new_id, template.entry, spec["name"], spec["role"], own, local,
                 _compose(local, obj["items"][0]), 1)
    _config_part(settings, spec, new_id, local, new_faces, new_uuid("part"))
    _count_faces(config, added, new_faces, new_faces)

    after = replace(project, parts=project.parts + [added])
    now = {**old, 0: mesh}
    lifted = [_round(v) for v in lifts(after, obj["id"], now)]
    row = {"part": mates[-1].number + 1, "name": added.name, "role": added.role,
           "object": obj["number"], "filament": own, "copies": obj["copies"],
           "size_mm": [_round(v) for v in _sizes(*bounds(mesh, added.world))],
           "placement": {"align": spec["align"],
                         "reference_part": reference["part"] if reference else None},
           "colours": table, "paint_lost": lost, "infill": spec["infill"],
           "walls": spec["walls"], "lift_mm": max(lifted, key=abs)}
    if len(set(lifted)) > 1:
        row["lifts_mm"] = lifted
    result = Edits(meshes={}, new_meshes={template.entry: [(new_id, mesh, own)]},
                   root=[(spot, spot, component)],
                   config=config_bytes(config, len(changes["filaments_added"])),
                   settings=new_settings, new_attrs=attrs)

    def pictures() -> list[tuple]:
        import fab_plates  # fab_plates imports this module
        plates, was = _on_plates(after, {obj["id"]}, {**now, **_read_parts(
            project, [p for p in mates if p.number not in now])})
        out = _plate_draws(after, plates, was, picture_colours)

        def draw_pair(path):
            fab_plates.pair_picture(
                [shape(p, was[p.number], p.world, project.colours) for p in mates],
                [shape(p, was[p.number], p.world, picture_colours) for p in mates + [added]],
                path)

        return out + [("project-part", draw_pair)]

    return {"source": project.path, "edits": result, "count": count, "problems": problems,
            "answer": {"gcode_changed": notes, **changes, "part": row, "problems": problems},
            "pictures": pictures}


# --- build ----------------------------------------------------------------------------------

BUILD_KEYS = {"printer", "process", "bed", "filaments", "plates"}
_BUILD_PART_KEYS = {"file", "name", "role", "filament", "colours", "filaments", "infill",
                    "walls"}
GAP_MM = 10.0            # between two objects
EDGE_MM = 5.0            # between an object and the edge of the plate
TOWER_EXTRA_MM = 16      # added to the prime tower width
TOWER_DEPTH_MM = 60
_TOWER_INSET_MM = 8      # from the corner of the kept box to the tower
# The bed temperature key of each plate type; 0 there means the filament refuses the plate.
_BED_TEMPERATURE = {
    "Textured PEI Plate": "textured_plate_temp", "Cool Plate": "cool_plate_temp",
    "Engineering Plate": "eng_plate_temp", "High Temp Plate": "hot_plate_temp",
    "Supertack Plate": "supertack_plate_temp"}
_SLICER_NOTE = ("approving this runs Bambu Studio once in the background, to slice a small cube "
                "for the project settings")
_NO_SETTINGS = "so no project was written"
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" '
    'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
_MODEL_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<model unit="millimeter" xml:lang="en-US" '
    'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
    'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
    'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
    'requiredextensions="p">')


def layout(sizes: list[tuple[float, float]], bed: tuple[float, float],
           tower: tuple[float, float] | None) -> list[tuple[float, float]]:
    """The center of each (width, depth) object on one plate, in the order given.

    Objects keep `GAP_MM` apart and `EDGE_MM` from the edge. `tower` is the box kept free in the
    back right corner.
    """
    slack = 1e-6

    def clear(x: float, y: float, width: float, depth: float) -> bool:
        return (x >= EDGE_MM - slack and y >= EDGE_MM - slack
                and x + width <= bed[0] - EDGE_MM + slack
                and y + depth <= bed[1] - EDGE_MM + slack
                and (tower is None or x + width <= bed[0] - tower[0] + slack
                     or y + depth <= bed[1] - tower[1] + slack))

    def too_big(n: int) -> FabError:
        return FabError(f"an object of {sizes[n][0]:.1f} x {sizes[n][1]:.1f} mm does not fit on "
                        "its plate")

    if len(sizes) == 1:
        width, depth = sizes[0]
        if clear((bed[0] - width) / 2, (bed[1] - depth) / 2, width, depth):
            return [(bed[0] / 2, bed[1] / 2)]
    # Rows from the front left, the deepest objects first.
    corners: list = [None] * len(sizes)
    x = y = EDGE_MM
    row = 0.0
    for n in sorted(range(len(sizes)), key=lambda i: -sizes[i][1]):
        width, depth = sizes[n]
        if not clear(x, y, width, depth) and x > EDGE_MM:
            x, y, row = EDGE_MM, y + row + GAP_MM, 0.0
        if not clear(x, y, width, depth):
            raise too_big(n)
        corners[n] = (x, y)
        x, row = x + width + GAP_MM, max(row, depth)
    # The whole group goes to the middle when that keeps the tower corner free.
    shift = [(bed[k] - min(c[k] for c in corners)
              - max(c[k] + s[k] for c, s in zip(corners, sizes))) / 2 for k in (0, 1)]
    moved = [(c[0] + shift[0], c[1] + shift[1]) for c in corners]
    if all(clear(*c, *s) for c, s in zip(moved, sizes)):
        corners = moved
    return [(c[0] + s[0] / 2, c[1] + s[1] / 2) for c, s in zip(corners, sizes)]


def plate_origin(number: int, plates: int, bed: tuple[float, float]) -> tuple[float, float]:
    """Where plate `number` (from 1) of `plates` starts."""
    row, column = divmod(number - 1, math.ceil(math.sqrt(plates)))
    return column * 1.2 * bed[0], -row * 1.2 * bed[1] + 0.0


def _listed(value: object, limit: int, what: str) -> list:
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise FabError(f"{what} must be a list of 1 to {limit}")
    return value


def _filament_number(value: object, count: int) -> int:
    if type(value) is not int or not 1 <= value <= count:
        raise FabError(f"a filament must be a number from 1 to {count}")
    return value


def _build_part(entry: object, count: int) -> dict:
    request_keys(entry, _BUILD_PART_KEYS, "a part")
    role, filament = entry.get("role"), entry.get("filament")
    if not isinstance(role, str) or role not in _SUBTYPES:
        raise FabError(f"role must be one of {', '.join(sorted(_SUBTYPES))}")
    if filament is not None:
        _filament_number(filament, count)
        if role not in ("part", "modifier"):
            raise FabError("only a part or a modifier takes a filament")
    colours = colour_request(entry.get("colours"))
    filaments = filament_request(entry.get("filaments"))
    if role != "part" and (colours or filaments):
        raise FabError(_PRINTABLE_ONLY)
    for choice in filaments.values():
        _filament_number(choice, count)
    infill, walls = entry.get("infill"), entry.get("walls")
    if role != "modifier" and (infill is not None or walls is not None):
        raise FabError("only a modifier takes infill and walls")
    if infill is not None and not (isinstance(infill, str) and _INFILL.fullmatch(infill)):
        raise FabError("infill must be 0% to 100%")
    if walls is not None and not (type(walls) is int and 0 <= walls <= MAX_WALLS):
        raise FabError(f"walls must be a whole number from 0 to {MAX_WALLS}")
    return {"name": _part_name(entry.get("name")), "role": role, "filament": filament,
            "colours": colours, "filaments": filaments, "infill": infill, "walls": walls,
            "file": workspace_file(entry.get("file"), (".3mf", ".stl"), "file")}


def build_request(request: dict) -> tuple[dict, list[Path]]:
    """The checked request with resolved paths, and every file it names."""
    request_keys(request, BUILD_KEYS, "the request")
    printer, bed = request.get("printer"), request.get("bed")
    if not isinstance(printer, str) or printer not in fab_slice.PRINTERS:
        raise FabError(f"printer must be one of {', '.join(fab_slice.PRINTERS)}")
    if not isinstance(bed, str) or bed not in fab_slice.BEDS:
        raise FabError(f"bed must be one of {', '.join(fab_slice.BEDS)}")
    filaments = []
    for entry in _listed(request.get("filaments"), MAX_FILAMENTS, "filaments"):
        request_keys(entry, {"preset", "colour"}, "a filament")
        if not isinstance(entry.get("preset"), str):
            raise FabError("a filament needs a preset name")
        filaments.append({"preset": entry["preset"],
                          "colour": _colour(entry.get("colour"), "a filament's color")})
    plates, total = [], 0
    for plate in _listed(request.get("plates"), MAX_PLATES, "plates"):
        request_keys(plate, {"name", "objects"}, "a plate")
        objects = []
        for obj in _listed(plate.get("objects"), MAX_PARTS, "the objects of a plate"):
            request_keys(obj, {"name", "parts"}, "an object")
            given = obj.get("parts")
            total += len(given) if isinstance(given, list) else 0
            if total > MAX_PARTS:
                raise FabError(f"the request has more than {MAX_PARTS} parts")
            parts = [_build_part(p, len(filaments))
                     for p in _listed(given, MAX_PARTS, "the parts of an object")]
            if not any(p["role"] == "part" for p in parts):
                raise FabError("every object needs a printable part (role part)")
            objects.append({"name": _part_name(obj.get("name")), "parts": parts})
        plates.append({"name": _part_name(plate.get("name")), "objects": objects})
    files = list(dict.fromkeys(part["file"] for plate in plates for obj in plate["objects"]
                               for part in obj["parts"]))
    spec = {"printer": printer, "bed": bed, "process": request.get("process"),
            "filaments": filaments, "plates": plates}
    return spec, files


def _presets(printer: str, process: object, bed: str, filaments: list[dict]
             ) -> tuple[dict, dict, list[dict]]:
    """The machine, process and filament presets, each checked for this printer and plate."""
    from fab_filaments import _preset_for  # fab_filaments imports this module
    preset = fab_slice.PRINTERS[printer]["preset"]
    name = f"Bambu Lab {preset} 0.4 nozzle"
    try:
        machine = fab_slice.resolve_preset("machine", name)
        flat = fab_slice.resolve_preset("process", process)
    except fab_slice.SliceError as exc:
        raise FabError(str(exc)) from exc
    allowed = flat.get("compatible_printers")
    suffix = process.partition(" @BBL ")[2].split()
    if not (name in allowed if isinstance(allowed, list) and allowed
            else not suffix or suffix[0] == preset):
        raise FabError(f"{clean_text(process)} is not a preset for {printer}")
    target = {"printer_model": f"Bambu Lab {preset}", "printer_settings_id": name,
              "nozzle_diameter": ["0.4"]}
    out = []
    for item in filaments:
        found = _preset_for(item["preset"], target)
        temperature = found.get(_BED_TEMPERATURE[bed])
        if isinstance(temperature, list) and temperature and str(temperature[0]) == "0":
            raise FabError(f"{clean_text(item['preset'])} cannot print on the {bed}")
        out.append({**found, "filament_colour": [item["colour"]]})
    return machine, flat, out


def _setting(flat: dict, key: str, default: float) -> float:
    value = flat.get(key)
    value = value[0] if isinstance(value, list) and value else value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if 1 <= number <= 10_000 else default


def _moved(mesh: MeshData, move: list[float], slots: array) -> MeshData:
    vertices = array("d", mesh.vertices)
    for k in range(3):
        vertices[k::3] = array("d", [v + move[k] for v in mesh.vertices[k::3]])
    _check_coordinates(vertices)
    return MeshData(vertices, mesh.triangles, slots, mesh.split, mesh.other_paint)


def _build_object(spec: dict, read, filaments: Filaments, problems: list[str]) -> dict:
    """The meshes of one object with their filaments, in coordinates around its middle."""
    loaded = [(entry, *read(entry["file"])) for entry in spec["parts"]]
    mapped: list = [None] * len(loaded)
    extruder = None
    # The printable parts first: the object's filament is the first one's.
    for n, (entry, mesh, info) in sorted(enumerate(loaded),
                                         key=lambda e: e[1][0]["role"] != "part"):
        choice = entry["filament"]
        if entry["role"] == "part":
            lost = _lost_paint(mesh, mesh, info["own"], True)["new"]
            # A plain file on a chosen filament takes it, whatever color the file names.
            plain = choice and not (info["painted"] or entry["colours"] or entry["filaments"])
            # A lone painted number is not the part's own, unless a filament was given for it.
            keep = choice or (None if info["painted"] else 1)
            mesh, table = filaments.map(mesh, [] if plain else info["colours"], entry["colours"],
                                        entry["filaments"], keep)
            # `filament` cannot answer for a color that was given
            fix = "it in filaments" if entry["colours"] else "filament or filaments"
            problems += [f"paint number {r['paint']} of part {entry['name']} has no filament; "
                         f"give {fix}" for r in table if r["filament"] is None]
            common = Counter(s for s in mesh.slots if s <= filaments.count).most_common(1)
            own = choice or (common[0][0] if common else 1)
            extruder = extruder or own
        else:  # only a printable part is painted
            lost = _lost_paint(mesh, mesh, info["own"], False)["old"]
            own, table = choice or extruder, []
            mesh = replace(mesh, slots=array("B", bytes([own]) * len(mesh.slots)))
        mapped[n] = (entry, mesh, own, table, lost)

    corners = [bounds(mesh) for entry, mesh, *_ in mapped if entry["role"] == "part"]
    low = [min(c[0][k] for c in corners) for k in range(3)]
    high = [max(c[1][k] for c in corners) for k in range(3)]
    size = _sizes(low, high)
    problems += [f"part {entry['name']}: {_OFF_OBJECT}" for entry, mesh, *_ in mapped
                 if entry["role"] in _CUTS_IN and _misses(bounds(mesh), corners)]
    move = [-(low[k] + high[k]) / 2 for k in range(3)]
    parts, rows, used = [], [], set()
    for entry, mesh, own, table, lost in mapped:
        mesh = _moved(mesh, move, mesh.slots)
        if entry["role"] in ("part", "modifier"):
            used.add(own)
        if entry["role"] == "part":
            used |= set(mesh.slots)
        parts.append({"name": entry["name"], "role": entry["role"], "filament": own,
                      "shown": entry["filament"] if entry["role"] != "part" else own,
                      "mesh": mesh, "infill": entry["infill"], "walls": entry["walls"]})
        rows.append({"name": entry["name"], "role": entry["role"], "filament": own,
                     "size_mm": [_round(v) for v in _sizes(*bounds(mesh))], "colours": table,
                     "paint_lost": lost, "infill": entry["infill"], "walls": entry["walls"]})
    return {"name": spec["name"], "extruder": extruder, "parts": parts, "rows": rows,
            "size": size, "used": used}


def prepare_build(spec: dict) -> dict:
    """Everything the new project holds, for the preview and for the write. Writes nothing.

    `spec` comes from `build_request`. Returns {"objects", "plates", "filaments", "bed_size",
    "tower", "problems", "answer", "pictures"}: `problems` stop a write, and `pictures()` gives
    (stem, draw) pairs.
    """
    from fab_filaments import distinct  # fab_filaments imports this module
    machine, process, _ = _presets(spec["printer"], spec["process"], spec["bed"],
                                   spec["filaments"])
    bed = bed_size(machine)
    height = _setting(machine, "printable_height", 256.0)
    tower = (_setting(process, "prime_tower_width", 35.0) + TOWER_EXTRA_MM, TOWER_DEPTH_MM)
    colours, moved = distinct([f["colour"] for f in spec["filaments"]])
    chosen = [{"preset": f["preset"], "colour": c} for f, c in zip(spec["filaments"], colours)]
    filaments = Filaments(Project(Path(), {
        "filament_settings_id": [f["preset"] for f in chosen], "filament_colour": colours},
        [], [], [], colours, False))

    files: dict[Path, tuple] = {}
    triangles = [0]

    def read(path: Path) -> tuple:
        if path not in files:
            files[path] = _read_new(path)
        triangles[0] += len(files[path][0].slots)
        if triangles[0] > fab_slice.MAX_PROJECT_TRIANGLES:
            raise FabError("the request has too many triangles (more than "
                           f"{fab_slice.MAX_PROJECT_TRIANGLES})")
        return files[path]

    objects, plates, rows, problems = [], [], [], []
    count = 0
    for number, plate in enumerate(spec["plates"], 1):
        built = [_build_object(o, read, filaments, problems) for o in plate["objects"]]
        for obj in built:
            if obj["size"][2] > height + SAME_SIZE_MM:
                raise FabError(f"object {obj['name']} is {obj['size'][2]:.1f} mm tall; "
                               f"{spec['printer']} prints up to {height:g} mm")
        several = len(set().union(*(o["used"] for o in built))) > 1
        centres = layout([tuple(o["size"][:2]) for o in built], bed, tower if several else None)
        origin = plate_origin(number, len(spec["plates"]), bed)
        shown = []
        for obj, centre in zip(built, centres):
            obj["at"] = (origin[0] + centre[0], origin[1] + centre[1], obj["size"][2] / 2)
            obj["on_plate"] = centre
            shown.append({"name": obj["name"], "size_mm": [_round(v) for v in obj["size"]],
                          "at_mm": [_round(v) for v in centre], "parts": obj["rows"]})
            for row in obj["rows"]:
                count += 1
                row["part"] = count
        plates.append({"name": plate["name"], "objects": list(
            range(len(objects) + 1, len(objects) + len(built) + 1))})
        rows.append({"number": number, "name": plate["name"], "objects": shown})
        objects += built
    picture_colours = filaments.finish()["picture_colours"]

    def pictures() -> list[tuple]:
        import fab_plates  # fab_plates imports this module
        out = []
        for plate in plates:
            def draw(path, plate=plate):
                shapes = []
                for n in plate["objects"]:
                    obj = objects[n - 1]
                    at = IDENTITY[:9] + (*obj["on_plate"], obj["at"][2])
                    shapes += [{"mesh": p["mesh"], "transform": at, "role": p["role"],
                                "own": p["filament"], "colours": picture_colours}
                               for p in obj["parts"]]
                fab_plates.plate_picture(shapes, bed, path)

            out.append(("project-plate", draw))
        return out

    answer = {"printer": spec["printer"], "process": clean_text(spec["process"], 120),
              "bed": spec["bed"], "slicer": _SLICER_NOTE,
              "filaments": [{"number": n, "preset": clean_text(f["preset"], 120),
                             "colour": f["colour"]} for n, f in enumerate(chosen, 1)],
              "recoloured": moved, "plates": rows, "problems": problems}
    return {"objects": objects, "plates": plates, "filaments": chosen, "bed_size": bed,
            "tower": tower, "problems": problems, "answer": answer, "pictures": pictures}


def _are_full(settings: dict, count: int) -> bool:
    """True when the slicer wrote every setting that a project of `count` filaments needs."""
    matrix = settings.get("flush_volumes_matrix")
    return (_has_core(settings) and len(settings["filament_colour"]) == count
            and isinstance(settings.get("printable_area"), list)
            and isinstance(matrix, list) and bool(matrix) and len(matrix) % (count * count) == 0)


def full_settings(printer: str, process: str, bed: str, filaments: list[dict],
                  scratch: Path) -> dict:
    """The full project settings for these presets, from one slice of a 10 mm cube.

    The cube is a plain model with no `Application` text and no settings, which the slicer reads
    without trouble. A slice that fails is reported and never tried again.
    """
    machine, flat, flats = _presets(printer, process, bed, filaments)
    paths = []
    for name, value in [("machine", machine), ("process", flat),
                        *((f"filament-{n}", f) for n, f in enumerate(flats, 1))]:
        paths.append(scratch / f"{name}.json")
        paths[-1].write_text(json.dumps(value), encoding="utf-8")
    size = bed_size(machine)
    cube = scratch / "cube.3mf"
    part = {"name": "Cube", "role": "part", "filament": 1, "shown": None, "mesh": _cube(10),
            "infill": None, "walls": None}
    _package(cube, [{"name": "Cube", "extruder": 1, "at": (size[0] / 2, size[1] / 2, 5),
                     "parts": [part]}], [{"name": "Plate 1", "objects": [1]}], None, None)
    try:
        result = fab_slice.run_slicer(cube, scratch / "out", settings=paths[:2],
                                      filaments=paths[2:], bed=bed, name="sliced.3mf")
        settings = fab_slice._export_entries(Path(result["output"]))[1]
    except fab_slice.SliceError as exc:
        raise FabError(f"the cube slice failed, {_NO_SETTINGS}: {exc}") from exc
    count = len(filaments)
    if not _are_full(settings, count) or fab_slice._post_process_set(settings.get("post_process")):
        raise FabError(f"the slicer did not give full project settings, {_NO_SETTINGS}")
    settings["curr_bed_type"] = bed
    settings["filament_map"] = ["1"] * count
    for key in ("filament_colour", "filament_multi_colour"):
        if key == "filament_colour" or key in settings:
            settings[key] = [f["colour"] for f in filaments]
    return settings


def _cube(side: float) -> MeshData:
    """A cube of `side` mm around the origin."""
    half = side / 2
    corners = [(x, y, z) for x in (-half, half) for y in (-half, half) for z in (-half, half)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces = [f for a, b, c, d in quads for f in ((a, b, c), (a, c, d))]
    return MeshData(array("d", chain.from_iterable(corners)),
                    array("i", chain.from_iterable(faces)), array("B", [1] * len(faces)), 0, {})


def tower_settings(settings: dict, plates: int, bed: tuple[float, float],
                   tower: tuple[float, float]) -> dict:
    """`settings` with the prime tower in the kept corner of every plate."""
    spot = (bed[0] - tower[0] + _TOWER_INSET_MM, bed[1] - tower[1] + _TOWER_INSET_MM)
    return {**settings, "wipe_tower_x": [f"{spot[0]:g}"] * plates,
            "wipe_tower_y": [f"{spot[1]:g}"] * plates}


def _made_uuid(kind: str, number: int) -> str:
    """The same for the same place in a file, so one request gives one file."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"cta-project:{kind}:{number}"))


def _relationships(targets: list[str]) -> str:
    links = "".join(
        f'<Relationship Target="/{target}" Id="rel-{n}" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        for n, target in enumerate(targets, 1))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{links}</Relationships>")


def _add_entry(zf: zipfile.ZipFile, name: str, pieces) -> None:
    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    with zf.open(info, "w") as out:
        for piece in pieces:
            out.write(piece.encode() if isinstance(piece, str) else piece)


def write_project(dst: Path, objects: list[dict], plates: list[dict], settings: dict) -> None:
    """Write a new project to `dst`, then read it back.

    An object is {"name", "extruder", "at": (x, y, z), "parts": [{"name", "role", "filament",
    "shown", "mesh", "infill", "walls"}]}; a mesh is in the object's coordinates. A plate is
    {"name", "objects": [1-based]}. `settings` must be full: the marker written here makes the
    slicer expect them. An existing file is never overwritten; a failed write leaves none.
    """
    version = str(settings.get("version") or "")
    if not re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}", version):
        version = fab_slice.TESTED_VERSION
    text = json.dumps(settings, indent=4, ensure_ascii=False)
    written = _package(Path(dst), objects, plates, version, text)
    try:
        _check_meshes(Path(dst), Edits(written, {}, [], None, None),
                      len(settings["filament_colour"]))
    except BaseException:
        Path(dst).unlink(missing_ok=True)
        raise


def _package(dst: Path, objects: list[dict], plates: list[dict], version: str | None,
             settings: str | None) -> dict:
    """Write the archive and return its meshes as `Edits.meshes` holds them.

    Without `version` there is no `Application` text, and without `settings` no settings entry:
    that is a plain model file.
    """
    config = ET.Element("config")
    assemble: list[tuple[int, str]] = []
    ids, entries, written, root, build = [], {}, {}, [], []
    next_id = 1
    for number, obj in enumerate(objects, 1):
        entry = f"3D/Objects/object_{number}.model"
        element = ET.SubElement(config, "object", id=str(next_id + len(obj["parts"])))
        ET.SubElement(element, "metadata", key="name", value=obj["name"])
        ET.SubElement(element, "metadata", key="extruder", value=str(obj["extruder"]))
        total = ET.SubElement(element, "metadata", face_count="0")
        meshes, components = [], []
        for part in obj["parts"]:
            mesh_id, next_id = next_id, next_id + 1
            mesh, own = part["mesh"], part["filament"]
            meshes.append((mesh_id, mesh, own))
            written[(entry, mesh_id)] = (mesh, own)
            components.append(
                f'<component p:path="/{entry}" objectid="{mesh_id}" '
                f'p:UUID="{_made_uuid("component", mesh_id)}" transform="{_NO_MOVE}"/>')
            faces = len(mesh.slots)
            _config_part(element, {**part, "filament": part["shown"]}, mesh_id, IDENTITY, faces,
                         "")
            if part["role"] == "part":
                total.set("face_count", str(int(total.get("face_count")) + faces))
        entries[entry] = meshes
        oid, next_id = next_id, next_id + 1
        ids.append(oid)
        at = " ".join(f"{v:.9g}" for v in obj["at"])
        transform = f"1 0 0 0 1 0 0 0 1 {at}"
        root.append(f'<object id="{oid}" p:UUID="{_made_uuid("object", oid)}" type="model">'
                    f'<components>{"".join(components)}</components></object>')
        build.append(f'<item objectid="{oid}" p:UUID="{_made_uuid("item", oid)}" '
                     f'transform="{transform}" printable="1"/>')
        assemble.append((oid, transform))

    for number, plate in enumerate(plates, 1):
        element = ET.SubElement(config, "plate")
        for key, value in (("plater_id", str(number)), ("plater_name", plate["name"]),
                           ("locked", "false")):
            ET.SubElement(element, "metadata", key=key, value=value)
        for n in plate["objects"]:
            instance = ET.SubElement(element, "model_instance")
            for key, value in (("object_id", ids[n - 1]), ("instance_id", 0),
                               ("identify_id", 100 + n)):
                ET.SubElement(instance, "metadata", key=key, value=str(value))
    listing = ET.SubElement(config, "assemble")
    for oid, transform in assemble:
        ET.SubElement(listing, "assemble_item", object_id=str(oid), instance_id="0",
                      transform=transform, offset="0 0 0")

    marker = (f'<metadata name="Application">BambuStudio-{version}</metadata>' if version
              else "")
    model = (f'{_MODEL_HEAD}{marker}<metadata name="BambuStudio:3mfVersion">1</metadata>'
             f'<resources>{"".join(root)}</resources>'
             f'<build p:UUID="{_made_uuid("build", 0)}">{"".join(build)}</build></model>')

    def mesh_entry(meshes: list) -> Iterator:
        yield (f'{_MODEL_HEAD}<metadata name="BambuStudio:3mfVersion">1</metadata>'
               "<resources>")
        for mesh_id, mesh, own in meshes:
            yield from _object_xml("", mesh_id, mesh, own,
                                   f' p:UUID="{_made_uuid("mesh", mesh_id)}"')
        yield "</resources><build/></model>"

    try:
        raw = open(dst, "xb")
    except FileExistsError:
        raise FabError(f"{clean_text(dst.name, 80)} already exists") from None
    except OSError as exc:
        raise FabDbError(f"cannot write {clean_text(dst.name, 80)}") from exc
    try:
        with raw, zipfile.ZipFile(raw, "w") as zf:
            _add_entry(zf, "[Content_Types].xml", [_CONTENT_TYPES])
            _add_entry(zf, "_rels/.rels", [_relationships([ROOT_MODEL])])
            _add_entry(zf, ROOT_MODEL, [model])
            _add_entry(zf, "3D/_rels/3dmodel.model.rels", [_relationships(list(entries))])
            for name, meshes in entries.items():
                _add_entry(zf, name, mesh_entry(meshes))
            _add_entry(zf, CONFIG_ENTRY,
                       [ET.tostring(config, encoding="utf-8", xml_declaration=True)])
            if settings is not None:
                _add_entry(zf, SETTINGS_ENTRY, [settings])
    except OSError as exc:
        dst.unlink(missing_ok=True)
        raise FabDbError(f"cannot write {clean_text(dst.name, 80)}") from exc
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    return written

"""Read a multi-plate Bambu Studio project: its plates, objects, parts and filaments.

Model files are streamed through expat, because one mesh entry can be close to 200 MB. Every
read keeps the limits and refusals of `fab_slice`.
"""

from __future__ import annotations

import math
import re
import zipfile
import zlib
from array import array
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from xml.parsers import expat

import fab_slice
from fab_db import FabError
from fab_printer import clean_text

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
    objects: list[dict]    # {"number", "id", "name", "plate": int | None, "copies": int}
    plates: list[dict]     # {"number", "name", "objects": [object numbers]}
    colours: list[str]
    ranges: bool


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
                       "copies": copies[oid]})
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
    return Project(path, settings, parts, listed, plates, colours, read["ranges"])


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

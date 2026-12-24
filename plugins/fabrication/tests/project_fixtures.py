"""Small multi-plate projects shaped like the ones Bambu Studio saves. No slicer is involved."""

from __future__ import annotations

import json
import zipfile
from array import array
from pathlib import Path
from xml.sax.saxutils import quoteattr

from fab_project import MeshData

_CORNERS = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
# Each side, wound so that it faces outwards.
_SIDES = [
    ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
    ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
    ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
]
# Six edges that give every side two midpoints, so the box has 36 faces and stays closed.
_SPLIT = [((0, 0, 0), (1, 0, 0)), ((1, 0, 0), (1, 1, 0)), ((1, 1, 0), (1, 1, 1)),
          ((1, 1, 1), (0, 1, 1)), ((0, 1, 1), (0, 0, 1)), ((0, 0, 1), (0, 0, 0))]


def box(x: float, y: float, z: float, slots=None, at=(0, 0, 0)) -> MeshData:
    """A box of 36 faces centred on `at`; `slots` is one filament number per face."""
    points: list[tuple[float, float, float]] = list(_CORNERS)
    faces: list[tuple[int, int, int]] = []

    def point(value):
        if value not in points:
            points.append(value)
        return points.index(value)

    def middle(a, b):
        return tuple((i + j) / 2 for i, j in zip(a, b))

    split = {frozenset(edge) for edge in _SPLIT}
    for side in _SIDES:
        ring = []
        for a, b in zip(side, side[1:] + side[:1]):
            ring.append(point(a))
            if frozenset((a, b)) in split:
                ring.append(point(middle(a, b)))
        centre = point(middle(side[0], side[2]))
        faces += [(centre, a, b) for a, b in zip(ring, ring[1:] + ring[:1])]
    size = (x, y, z)
    vertices = array("d", (at[k] + (p[k] - 0.5) * size[k] for p in points for k in range(3)))
    return MeshData(vertices, array("i", (i for f in faces for i in f)),
                    array("B", slots or [0] * len(faces)), 0, {})


def settings_for(colours=("#000000", "#FFFFFF", "#C12E1F", "#00AE42")) -> dict:
    count = len(colours)
    return {
        "printer_settings_id": "Bambu Lab P2S 0.4 nozzle", "printer_model": "Bambu Lab P2S",
        "print_settings_id": "0.20mm Standard @BBL P2S",
        "filament_settings_id": ["Bambu PLA Basic @BBL P2S"] * count,
        "filament_colour": list(colours), "filament_type": ["PLA"] * count,
        "post_process": [],
    }


def _paint(slot: int) -> str:
    if not slot:
        return ""
    code = {1: "4", 2: "8"}.get(slot) or format(slot - 3, "X") + "C"
    return f' paint_color="{code}"'


def _mesh_xml(oid: int, mesh: MeshData, attrs: dict[int, str]) -> str:
    v, t = mesh.vertices, mesh.triangles
    vertices = "".join(f'<vertex x="{v[i]:.6f}" y="{v[i + 1]:.6f}" z="{v[i + 2]:.6f}"/>'
                       for i in range(0, len(v), 3))
    triangles = "".join(
        f'<triangle v1="{t[3 * f]}" v2="{t[3 * f + 1]}" v3="{t[3 * f + 2]}"'
        f'{_paint(mesh.slots[f])}{" " + attrs[f] if f in attrs else ""}/>'
        for f in range(len(t) // 3))
    return (f'<object id="{oid}" type="model"><mesh><vertices>{vertices}</vertices>'
            f'<triangles>{triangles}</triangles></mesh></object>')


def _model(resources: str, build: str = "") -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
            f"<resources>{resources}</resources><build>{build}</build></model>")


def _meta(key: str, value) -> str:
    return f"<metadata key={quoteattr(key)} value={quoteattr(str(value))}/>"


def _rels(targets: list[str]) -> str:
    links = "".join(
        f'<Relationship Target="/{target}" Id="rel-{n}" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        for n, target in enumerate(targets, 1))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{links}</Relationships>")


def build_project(path: Path, objects: list[dict], *, plates: list[dict],
                  settings: dict | None) -> Path:
    """Write a project.

    An object is {"name", "parts", "extruder"?, "at"?, "copies"?}. A part is {"mesh", "name"?,
    "subtype"?, "extruder"?, "transform"? (12 numbers as text), "attrs"? {face: raw XML}}. One
    mesh instance given to two parts is stored once. A plate is {"name", "objects": [1-based]}.
    """
    entries: dict[str, str] = {}
    stored: dict[int, tuple[str, int]] = {}
    root, build, config, ids, next_id = [], [], [], [], 1
    for number, obj in enumerate(objects, 1):
        entry = f"3D/Objects/object_{number}.model"
        meshes, components, parts = [], [], []
        for part in obj["parts"]:
            mesh = part["mesh"]
            if id(mesh) not in stored:
                stored[id(mesh)] = (entry, next_id)
                meshes.append(_mesh_xml(next_id, mesh, part.get("attrs", {})))
                next_id += 1
            where, mesh_id = stored[id(mesh)]
            transform = part.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
            components.append(f'<component p:path="/{where}" objectid="{mesh_id}" '
                              f'transform="{transform}"/>')
            meta = _meta("name", part.get("name", "piece"))
            if part.get("extruder") is not None:
                meta += _meta("extruder", part["extruder"])
            parts.append(f'<part id="{mesh_id}" '
                         f'subtype="{part.get("subtype", "normal_part")}">{meta}</part>')
        if meshes:
            entries[entry] = _model("".join(meshes))
        oid, next_id = next_id, next_id + 1
        ids.append(oid)
        root.append(f'<object id="{oid}" type="model">'
                    f'<components>{"".join(components)}</components></object>')
        x, y, z = obj.get("at", (128, 128, 20))
        for copy in range(obj.get("copies", 1)):
            build.append(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 '
                         f'{x + 60 * copy} {y} {z}" printable="1"/>')
        meta = _meta("name", obj["name"]) + _meta("extruder", obj.get("extruder", 1))
        config.append(f'<object id="{oid}">{meta}{"".join(parts)}</object>')
    for number, plate in enumerate(plates, 1):
        instances = "".join(
            "<model_instance>" + _meta("object_id", ids[i - 1]) + _meta("instance_id", 0)
            + "</model_instance>" for i in plate["objects"])
        config.append("<plate>" + _meta("plater_id", number) + _meta("plater_name", plate["name"])
                      + instances + "</plate>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types '
                    'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="model" '
                    'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                    "</Types>")
        zf.writestr("_rels/.rels", _rels(["3D/3dmodel.model"]))
        zf.writestr("3D/3dmodel.model", _model("".join(root), "".join(build)))
        zf.writestr("3D/_rels/3dmodel.model.rels", _rels(list(entries)))
        for name, text in entries.items():
            zf.writestr(name, text)
        zf.writestr("Metadata/model_settings.config",
                    '<?xml version="1.0" encoding="UTF-8"?>\n<config>' + "".join(config)
                    + "</config>")
        if settings is not None:
            zf.writestr("Metadata/project_settings.config", json.dumps(settings))
    return path

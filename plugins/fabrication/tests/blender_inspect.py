"""Test-only: dump what a saved .blend holds to JSON. Never shipped, never run by an op.

Run directly with Blender (argument list, never a shell):
  blender -b --factory-startup --disable-autoexec <blend> --python blender_inspect.py -- <out.json>

Dumps, for the one mesh object: per-face centroid and every face attribute; per-face mean of every
FLOAT_COLOR / BYTE_COLOR corner attribute; UV map names; every image (name, filepath, filepath_raw,
packed, size); the material count; and the name of every datablock in the file.

Without a blend, `-- <out.json> pixels <png> <x> <y> ...` reads pixels of a rendered picture.
"""
import json
import sys

import bpy
import numpy as np


def pixels(png, numbers):
    """The color at each (x, y), origin top left, and what differs from the background near it."""
    image = bpy.data.images.load(png)
    width, height = image.size
    buf = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(buf)
    grid = buf.reshape(height, width, 4)[::-1, :, :3]
    background = grid[0, 0]
    model = np.abs(grid - background).max(axis=2) > 0.03
    points = []
    for x, y in zip(numbers[::2], numbers[1::2]):
        col, row = int(x), int(y)
        left, top = max(col - 20, 0), max(row - 20, 0)
        rows, cols = np.nonzero(model[top:row + 21, left:col + 21])
        points.append({"rgb": grid[row, col].tolist(),
                       "cols": [int(cols.min()) + left, int(cols.max()) + left] if len(cols) else None,
                       "rows": [int(rows.min()) + top, int(rows.max()) + top] if len(rows) else None})
    return {"size": [width, height], "background": background.tolist(), "points": points}


def main():
    tail = sys.argv[sys.argv.index("--") + 1:]
    if tail[1:2] == ["pixels"]:
        with open(tail[0], "w") as handle:
            json.dump(pixels(tail[2], [float(v) for v in tail[3:]]), handle)
        return
    out, extra = tail[0], "extra" in tail[1:]
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    result = {"objects": [o.name for o in meshes]}
    if meshes:
        mesh = meshes[0].data
        count = len(mesh.polygons)
        starts = np.empty(count, dtype=np.int64)
        mesh.polygons.foreach_get("loop_start", starts)
        sizes = np.diff(np.append(starts, len(mesh.loops)))
        poly_of_loop = np.repeat(np.arange(count), sizes)
        centres = np.empty(count * 3, dtype=np.float32)
        mesh.polygons.foreach_get("center", centres)
        result["faces"] = count
        result["centroids"] = centres.reshape(count, 3).tolist()
        result["props"] = {key: (list(mesh[key]) if hasattr(mesh[key], "__len__") and not isinstance(
            mesh[key], str) else mesh[key]) for key in mesh.keys()}
        if extra:  # face areas, and the pairs of faces that share an edge
            areas = np.empty(count, dtype=np.float64)
            mesh.polygons.foreach_get("area", areas)
            result["areas"] = areas.tolist()
            edge_of_loop = np.empty(len(mesh.loops), dtype=np.int64)
            mesh.loops.foreach_get("edge_index", edge_of_loop)
            order = np.argsort(edge_of_loop, kind="stable")
            e_sorted, f_sorted = edge_of_loop[order], poly_of_loop[order]
            same = np.nonzero(e_sorted[1:] == e_sorted[:-1])[0]
            result["pairs"] = np.stack([f_sorted[same], f_sorted[same + 1]], axis=1).tolist()
        result["uv_maps"] = [layer.name for layer in mesh.uv_layers]
        attrs = {}
        for attr in mesh.attributes:
            info = {"domain": attr.domain, "type": attr.data_type}
            if attr.domain == "FACE" and attr.data_type in ("INT", "FLOAT"):
                buf = np.empty(count, dtype=np.float64)
                attr.data.foreach_get("value", buf)
                info["values"] = buf.tolist()
            elif attr.domain == "CORNER" and attr.data_type in ("FLOAT_COLOR", "BYTE_COLOR"):
                buf = np.empty(len(mesh.loops) * 4, dtype=np.float32)
                attr.data.foreach_get("color", buf)
                corners = buf.reshape(-1, 4)
                mean = np.zeros((count, 4))
                np.add.at(mean, poly_of_loop, corners)
                info["face_mean"] = (mean / sizes[:, None]).tolist()
            attrs[attr.name] = info
        result["attributes"] = attrs
    result["images"] = [{"name": i.name, "filepath": i.filepath, "filepath_raw": i.filepath_raw,
                         "packed": i.packed_file is not None, "size": list(i.size)}
                        for i in bpy.data.images]
    result["materials"] = len(bpy.data.materials)
    names = []
    for attr in dir(bpy.data):
        coll = getattr(bpy.data, attr, None)
        if hasattr(coll, "rna_type") and hasattr(coll, "__iter__") and attr not in ("window_managers",):
            try:
                names += [item.name for item in coll]
            except (AttributeError, TypeError):
                pass
    result["datablock_names"] = names
    with open(out, "w") as handle:
        json.dump(result, handle)


main()

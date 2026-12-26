"""The fabrication ops, run inside headless Blender: `blender -b ... --python ops.py -- <json>`.

Uses only bpy, bmesh, mathutils and the standard library. Units: 1 Blender unit = 1 mm. Everything read
from a file (names, extras, text, materials) is untrusted: repair scrubs it, so a saved .blend holds
one mesh object named Model and no other author-chosen name. The result goes out as one stdout line,
`FAB_RESULT <nonce> <json>`.
"""
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

MODEL = "Model"
JITTER = ((1.0e-4, 0.7e-4), (-0.6e-4, 1.1e-4), (0.3e-4, -1.3e-4))
MAX_SAMPLES = 2000
IMAGE_MAX_PIXELS = 50_000_000
COLOR = "fab_color"
BODY = "fab_body"
UV = "fab_uv"
TEXTURE = "fab_texture"


class OpFailed(Exception):
    """An expected refusal: the result is ok: false with this reason."""


def clean(text, limit=200):
    return re.sub(r"[^\x20-\x7e]", " ", str(text))[:limit]


# ------------------------------------------------------------------ scene helpers

def clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)


def open_blend(path):
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)


def import_file(path):
    ext = path.lower().rsplit(".", 1)[-1]
    clear_scene()
    if ext == "stl":
        bpy.ops.wm.stl_import(filepath=path, global_scale=1.0, use_scene_unit=False,
                              forward_axis="Y", up_axis="Z")
    elif ext == "obj":
        bpy.ops.wm.obj_import(filepath=path, use_split_objects=True)
    elif ext in ("glb", "gltf"):
        kwargs = {}
        if "import_pack_images" in bpy.ops.import_scene.gltf.get_rna_type().properties.keys():
            kwargs["import_pack_images"] = False
        bpy.ops.import_scene.gltf(filepath=path, **kwargs)
    else:
        raise OpFailed("unsupported input type")


def link_orphans():
    scene = bpy.context.scene
    linked = set(scene.objects)
    for obj in bpy.data.objects:
        if obj not in linked:
            scene.collection.objects.link(obj)
    bpy.context.view_layer.update()


def poly_loops(mesh):
    """(poly index of every corner, polygon count) for a mesh whose polygons are contiguous loops."""
    import numpy as np
    count = len(mesh.polygons)
    starts = np.empty(count, dtype=np.int64)
    mesh.polygons.foreach_get("loop_start", starts)
    sizes = np.diff(np.append(starts, len(mesh.loops)))
    return np.repeat(np.arange(count), sizes), count


def base_color_image(material):
    """The image feeding a material's Principled Base Color (searched upstream), or None."""
    if material is None or material.node_tree is None:
        return None
    nodes = material.node_tree.nodes
    principled = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    socket = principled.inputs.get("Base Color") if principled else None
    if socket is None or not socket.is_linked:
        return None
    queue, seen = [socket.links[0].from_node], set()
    while queue and len(seen) < 64:
        node = queue.pop(0)
        if node.name in seen:
            continue
        seen.add(node.name)
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
        for inp in node.inputs:
            queue += [link.from_node for link in inp.links]
    return None


def fit_image(img, state):
    """Downscale an image over IMAGE_MAX_PIXELS to fit, once; note it in `state`."""
    if img.name in state["fitted"]:
        return
    state["fitted"].add(img.name)
    width, height = img.size
    if width * height > IMAGE_MAX_PIXELS:
        shrink = math.sqrt(IMAGE_MAX_PIXELS / (width * height))
        img.scale(max(1, int(width * shrink)), max(1, int(height * shrink)))
        state["downscaled"] = True


def image_pixels(img, state):
    import numpy as np
    if img.name not in state["pixels"]:
        fit_image(img, state)
        width, height = img.size
        buf = np.empty(width * height * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        pixels = buf.reshape(height, width, 4)
        if img.colorspace_settings.name.lower().startswith("srgb"):
            rgb = pixels[:, :, :3]  # fab_color is linear, like every float color attribute
            pixels[:, :, :3] = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        state["pixels"][img.name] = pixels
    return state["pixels"][img.name]


def sample_colors(obj, mesh=None, state=None):
    """Fill the corner attribute `fab_color` of `mesh` (default `obj.data`) and name its source.

    Each face takes the nearest pixel of the base-color image of its material, read through the
    active UV map; faces without a texture take the first color attribute; the rest keep alpha 0.
    The active UV map is renamed `fab_uv`. Returns "texture", "vertex_color" or "none".
    """
    import numpy as np
    mesh = mesh if mesh is not None else obj.data
    state = state if state is not None else new_color_state()
    loops = len(mesh.loops)
    if COLOR in mesh.attributes and mesh.attributes[COLOR].domain == "CORNER":
        return "vertex_color"  # a mesh this tool already colored: keep it
    attr = mesh.color_attributes.new(COLOR, "FLOAT_COLOR", "CORNER")
    rgba = np.zeros((loops, 4), dtype=np.float32)
    source = "none"
    other = next((a for a in mesh.color_attributes if a.name != COLOR), None)
    if other is not None and loops:
        values = np.empty(len(other.data) * 4, dtype=np.float32)
        other.data.foreach_get("color", values)
        values = values.reshape(-1, 4)
        if other.domain == "POINT":
            corner_vert = np.empty(loops, dtype=np.int64)
            mesh.loops.foreach_get("vertex_index", corner_vert)
            values = values[corner_vert]
        if len(values) == loops:
            rgba[:] = values
            rgba[:, 3] = 1.0
            source = "vertex_color"
    uv_layer = mesh.uv_layers.active
    if uv_layer is not None and loops:
        poly_of_loop, count = poly_loops(mesh)
        face_mat = np.zeros(count, dtype=np.int64)
        mesh.polygons.foreach_get("material_index", face_mat)
        slot_image = [base_color_image(m) for m in mesh.materials]
        uv = np.empty(loops * 2, dtype=np.float32)
        uv_layer.uv.foreach_get("vector", uv)
        uv = uv.reshape(-1, 2)
        loop_slot = np.clip(face_mat, 0, max(len(slot_image) - 1, 0))[poly_of_loop]
        for slot, img in enumerate(slot_image):
            if img is None:
                continue
            mask = loop_slot == slot
            if not mask.any():
                continue
            pixels = image_pixels(img, state)
            height, width = pixels.shape[:2]
            fx = np.mod(uv[mask, 0], 1.0)
            fy = np.mod(uv[mask, 1], 1.0)
            xs = np.minimum((fx * width).astype(np.int64), width - 1)
            ys = np.minimum((fy * height).astype(np.int64), height - 1)
            rgba[mask] = pixels[ys, xs]
            rgba[mask, 3] = 1.0
            state["faces"][img.name] = (state["faces"].get(img.name, 0)
                                        + len(np.unique(poly_of_loop[mask])))
            source = "texture"
        uv_layer.name = UV
        for layer in [layer for layer in mesh.uv_layers if layer.name != UV]:
            mesh.uv_layers.remove(layer)
    attr.data.foreach_set("color", rgba.reshape(-1))
    if other is not None:
        mesh.color_attributes.remove(other)
    return source


def new_color_state():
    return {"fitted": set(), "pixels": {}, "faces": {}, "downscaled": False}


def keep_texture(state):
    """Rename the image covering the most faces to `fab_texture` and pack it; return whether kept."""
    if not state["faces"]:
        return False
    best = max(state["faces"], key=lambda name: (state["faces"][name], name))
    stale = bpy.data.images.get(TEXTURE)
    if stale is not None and stale.name != best:
        stale.name = "fab_stale"
    img = bpy.data.images[best]
    fit_image(img, state)
    img.name = TEXTURE
    img.pack()
    img.filepath = ""
    img.filepath_raw = ""
    img.use_fake_user = True
    return True


def gather_bm(info=None):
    """One bmesh of every mesh object, modifiers applied and transforms baked into world space.

    Every face gets `fab_body` (the object's index in import order) and every corner `fab_color`
    and, when any source was textured, `fab_uv`. With `info` (a dict), fills `color_source`,
    `bodies` and `texture_downscaled`.
    """
    link_orphans()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bm = bmesh.new()
    body_layer = bm.faces.layers.int.new(BODY)
    state = new_color_state()
    objs = sorted((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: o.session_uid)
    prepared, sources = [], []
    for obj in objs:
        mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
        if not len(mesh.polygons):
            bpy.data.meshes.remove(mesh)
            continue
        mesh.transform(obj.matrix_world)
        sources.append(sample_colors(obj, mesh, state))
        prepared.append(mesh)
    textured = any(m.uv_layers.get(UV) is not None for m in prepared)
    for body, mesh in enumerate(prepared):
        if textured and mesh.uv_layers.get(UV) is None:
            mesh.uv_layers.new(name=UV)
        first = len(bm.faces)
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        for face in bm.faces[first:]:
            face[body_layer] = body
        bpy.data.meshes.remove(mesh)
    kept = keep_texture(state)
    if info is not None:
        info["bodies"] = len(prepared)
        info["color_source"] = ("texture" if "texture" in sources else
                                "vertex_color" if "vertex_color" in sources else "none")
        info["texture_downscaled"] = state["downscaled"]
        info["texture_kept"] = kept
    return bm


def get_model(p):
    """Open the op's .blend; return its one mesh object, with its transform baked into the mesh."""
    open_blend(p["input"])
    link_orphans()
    objs = [o for o in bpy.data.objects if o.type == "MESH"]
    if len(objs) != 1:
        raise OpFailed("the .blend must hold exactly one mesh object; run repair first")
    obj = objs[0]
    if obj.matrix_world != Matrix.Identity(4):
        obj.data.transform(obj.matrix_world)
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
    return obj


def edit_mesh(obj, fn):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        fn(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()


def model_from_bm(bm):
    """Replace the whole scene with one object `Model` holding the mesh of `bm`."""
    scene = bpy.context.scene
    scrub_all()
    mesh = bpy.data.meshes.new(MODEL)
    bm.to_mesh(mesh)
    mesh.update()
    obj = bpy.data.objects.new(MODEL, mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return obj


def scrub_all():
    """Delete every datablock an author could have named, except the scene itself."""
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for name in ("meshes", "materials", "images", "texts", "node_groups", "actions", "curves",
                 "cameras", "lights", "armatures", "lattices", "metaballs", "particles", "textures",
                 "grease_pencils", "fonts", "shape_keys", "collections", "worlds"):
        coll = getattr(bpy.data, name, None)
        if coll is None:
            continue
        for item in list(coll):
            if name == "images" and item.name == TEXTURE:
                continue  # the one packed texture repair keeps
            try:
                coll.remove(item)
            except Exception:
                pass
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    scene.name = "Scene"
    scene.world = None
    for key in list(scene.keys()):
        del scene[key]
    scene.animation_data_clear()
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def save_blend(path):
    bpy.context.preferences.filepaths.save_version = 0  # no .blend1 beside the reserved file
    bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False)


# ------------------------------------------------------------------ metrics

def islands(bm):
    """Faces grouped by shared vertices: a list of face lists."""
    bm.verts.index_update()
    parent = list(range(len(bm.verts)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for face in bm.faces:
        first = find(face.verts[0].index)
        for vert in face.verts[1:]:
            other = find(vert.index)
            if other != first:
                parent[other] = first
    groups = {}
    for face in bm.faces:
        groups.setdefault(find(face.verts[0].index), []).append(face)
    return list(groups.values())


def metrics_bm(bm, names):
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    non_manifold = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    if bm.verts:
        xs, ys, zs = zip(*(v.co for v in bm.verts))
        size = [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)]
    else:
        size = [0.0, 0.0, 0.0]
    return {"faces": len(bm.faces), "non_manifold_edges": non_manifold, "boundary_edges": boundary,
            "loose_parts": len(islands(bm)), "size_mm": [round(s, 6) for s in size],
            "manifold": non_manifold == 0 and boundary == 0, "object_names": list(names)}


def metrics(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    try:
        return metrics_bm(bm, [o.name for o in bpy.data.objects])
    finally:
        bm.free()


def bm_bounds(bm):
    xs, ys, zs = zip(*(v.co for v in bm.verts))
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def contact_faces(bm):
    z0 = bm_bounds(bm)[0][2]
    for face in bm.faces:
        if all(v.co.z - z0 <= 0.01 for v in face.verts) and face.normal.z < -0.99:
            yield face


# ------------------------------------------------------------------ bmesh cleanup

def delete_loose(bm):
    edges = [e for e in bm.edges if not e.link_faces]
    if edges:
        bmesh.ops.delete(bm, geom=edges, context="EDGES")
    verts = [v for v in bm.verts if not v.link_edges]
    if verts:
        bmesh.ops.delete(bm, geom=verts, context="VERTS")


def fill_holes(bm):
    edges = [e for e in bm.edges if len(e.link_faces) == 1]
    if edges:
        bmesh.ops.holes_fill(bm, edges=edges, sides=0)


def carry_slots(bm):
    """Give every face at slot 0 the slot of its nearest painted face; no-op without `fab_slot`."""
    layer = bm.faces.layers.int.get("fab_slot")
    if layer is None:
        return
    bm.faces.ensure_lookup_table()
    painted = [f for f in bm.faces if f[layer] > 0]
    bare = [f for f in bm.faces if f[layer] <= 0]
    if not painted or not bare:
        return
    from mathutils.kdtree import KDTree
    tree = KDTree(len(painted))
    for i, face in enumerate(painted):
        tree.insert(face.calc_center_median(), i)
    tree.balance()
    slots = [f[layer] for f in painted]
    for face in bare:
        face[layer] = slots[tree.find(face.calc_center_median())[1]]


def finish_mesh(bm):
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()


# ------------------------------------------------------------------ probes (BVH parity)

def build_bvh(bm):
    work = bm.copy()
    bmesh.ops.triangulate(work, faces=work.faces[:])
    verts = [v.co.copy() for v in work.verts]
    work.verts.index_update()
    polys = [[v.index for v in f.verts] for f in work.faces]
    work.free()
    return BVHTree.FromPolygons(verts, polys)


def crossings(tree, point):
    origin = Vector(point)
    direction = Vector((0.0, 0.0, 1.0))
    count = 0
    for _ in range(1000):
        hit = tree.ray_cast(origin, direction)
        if hit[0] is None:
            break
        count += 1
        origin = hit[0] + direction * 1.0e-3  # float32 coordinates: a smaller step can re-hit
    return count


def is_inside(tree, point):
    x, y, z = point
    votes = sum(crossings(tree, (x + dx, y + dy, z)) % 2 for dx, dy in JITTER)
    return votes >= 2


def ring_points(x, y, diameter, margin):
    r = diameter / 2 + margin / 2
    return [(x + r * math.cos(math.radians(22.5 + 45 * k)),
             y + r * math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]


def pocket_points(x, y, diameter):
    return [(x, y)] + [(x + 0.35 * diameter * math.cos(k * math.pi / 2),
                        y + 0.35 * diameter * math.sin(k * math.pi / 2)) for k in range(4)]


def footprint_centre(bm):
    sx = sy = total = 0.0
    for face in contact_faces(bm):
        centre = face.calc_center_median()
        area = face.calc_area()
        sx += area * centre.x
        sy += area * centre.y
        total += area
    if total == 0:
        lo, hi = bm_bounds(bm)
        return (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    return sx / total, sy / total


def recess_probe(bm, tree, diameter, depth, x, y, margin, cover):
    z0 = bm_bounds(bm)[0][2]
    mid = z0 + depth / 2
    empty = not any(is_inside(tree, (px, py, mid)) for px, py in pocket_points(x, y, diameter))
    ring_solid = all(is_inside(tree, (px, py, mid)) for px, py in ring_points(x, y, diameter, margin))
    cover_solid = is_inside(tree, (x, y, z0 + depth + cover / 2))
    ok = empty and ring_solid and cover_solid
    return {"verdict": "pass" if ok else "fail", "empty": empty, "ring_solid": ring_solid,
            "cover_solid": cover_solid, "x": x, "y": y}


# ------------------------------------------------------------------ booleans

def boolean(target, cutter, operation):
    """Apply an EXACT boolean of `cutter` to `target` and replace target's mesh with the result."""
    mod = target.modifiers.new("fab_bool", "BOOLEAN")
    mod.operation = operation
    mod.solver = "EXACT"
    mod.object = cutter
    if hasattr(mod, "use_self"):
        mod.use_self = True
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    result = bpy.data.meshes.new_from_object(target.evaluated_get(depsgraph))
    target.modifiers.remove(mod)
    bm = bmesh.new()
    bm.from_mesh(result)
    bm.to_mesh(target.data)
    bm.free()
    bpy.data.meshes.remove(result)
    target.data.update()


def temp_object(name, bm):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def drop_object(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def cylinder_bm(x, y, z_bottom, z_top, diameter):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=64, radius1=diameter / 2,
                          radius2=diameter / 2, depth=z_top - z_bottom,
                          matrix=Matrix.Translation((x, y, (z_top + z_bottom) / 2)))
    return bm


# ------------------------------------------------------------------ ops

def op_repair(p):
    path = p["input"]
    if path.lower().endswith(".blend"):
        open_blend(path)
    else:
        import_file(path)
    if len(bpy.data.libraries):
        raise OpFailed("the file links other .blend files; refusing to keep them")
    for mesh in bpy.data.meshes:
        refuse_failed(mesh)
    info = {}
    bm = gather_bm(info)
    if not bm.faces:
        bm.free()
        raise OpFailed("the file has no mesh faces")
    try:
        before = metrics_bm(bm, [o.name for o in bpy.data.objects])
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1.0e-4)
        delete_loose(bm)
        groups = islands(bm)
        total = len(bm.faces)
        removed = 0
        if len(groups) > 1:
            biggest = max(groups, key=len)
            tiny = [g for g in groups if g is not biggest and len(g) < 0.005 * total]
            removed = len(tiny)
            faces = [f for g in tiny for f in g]
            if faces:
                bmesh.ops.delete(bm, geom=faces, context="FACES")
                delete_loose(bm)
        fill_holes(bm)
        finish_mesh(bm)
        obj = model_from_bm(bm)
    finally:
        bm.free()
    obj.data.name = MODEL
    after = metrics(obj)
    save_blend(p["outputs"]["blend"])
    before.pop("object_names", None)
    after["metrics_before"] = before
    after["islands_removed"] = removed
    after.update({k: info[k] for k in ("color_source", "bodies", "texture_downscaled")})
    return {"metrics": after, "metrics_before": before, "islands_removed": removed}


def op_size(p):
    obj = get_model(p)
    axis = p["params"].get("axis", "longest")
    size = metrics(obj)["size_mm"]
    current = max(size) if axis == "longest" else size["xyz".index(axis)]
    if current <= 1e-9:
        raise OpFailed("the model has no size along that axis")
    factor = p["params"]["size_mm"] / current
    obj.data.transform(Matrix.Scale(factor, 4))
    obj.data.update()
    save_blend(p["outputs"]["blend"])
    return {"metrics": metrics(obj)}


def export_stl(path):
    """Every object of the scene as one binary STL."""
    bpy.ops.wm.stl_export(filepath=path, ascii_format=False, export_selected_objects=False,
                          global_scale=1.0, use_scene_unit=False, apply_modifiers=True,
                          forward_axis="Y", up_axis="Z")


def loose_shape(path):
    """(vertices, faces) of an STL, refused when wild. Read before the model is opened, since
    reading it clears the scene."""
    bm = load_piece(path)[0]
    bm.verts.index_update()
    out = [v.co.copy() for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces]
    bm.free()
    return out


def op_base(p):
    solid = p["params"].get("solid")
    shape = loose_shape(solid) if solid else None
    obj = get_model(p)
    rotate = Euler([math.radians(a) for a in p["params"].get("rotate", [0, 0, 0])], "XYZ")
    cut = float(p["params"].get("cut_mm", 0.4))
    state = {}

    def work(bm):
        bm.transform(rotate.to_matrix().to_4x4())
        z0 = bm_bounds(bm)[0][2]
        if cut > 1e-9:
            plane = z0 + cut
            geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
            bmesh.ops.bisect_plane(bm, geom=geom, dist=1.0e-7, plane_co=(0, 0, plane),
                                   plane_no=(0, 0, 1), clear_inner=True, clear_outer=False)
            delete_loose(bm)
            for v in bm.verts:
                if abs(v.co.z - plane) < 1.0e-5:
                    v.co.z = plane
            fill_holes(bm)
        finish_mesh(bm)
        carry_slots(bm)
        lo, hi = bm_bounds(bm)
        move = Matrix.Translation(((-(lo[0] + hi[0]) / 2), -(lo[1] + hi[1]) / 2, -lo[2]))
        state["move"] = move @ rotate.to_matrix().to_4x4()
        bm.transform(move)
        for v in bm.verts:
            if abs(v.co.z) < 1.0e-5:
                v.co.z = 0.0
        bm.normal_update()
        state["contact"] = sum(f.calc_area() for f in contact_faces(bm))

    edit_mesh(obj, work)
    save_blend(p["outputs"]["blend"])
    result = metrics(obj)
    result["contact_mm2"] = state["contact"]
    if shape:  # moved as the model was, and never cut
        clear_scene()
        mesh = bpy.data.meshes.new("fab_solid")
        mesh.from_pydata(shape[0], [], shape[1])
        mesh.transform(state["move"])
        bpy.context.scene.collection.objects.link(bpy.data.objects.new("fab_solid", mesh))
        export_stl(p["outputs"]["solid"])
    return {"metrics": result}


def op_recess(p):
    prm = p["params"]
    diameter, depth = float(prm["diameter"]), float(prm["depth"])
    margin, cover = float(prm["margin"]), float(prm["cover"])
    obj = get_model(p)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        bm.normal_update()
        lo, hi = bm_bounds(bm)
        height = hi[2] - lo[2]
        if prm.get("x") is not None and prm.get("y") is not None:
            x, y = float(prm["x"]), float(prm["y"])
        else:
            x, y = footprint_centre(bm)
        if height < depth + cover:
            raise OpFailed(f"part is {height:.1f} mm tall; recess needs {depth + cover:.1f} mm")
        tree = build_bvh(bm)
        z0 = lo[2]
        mid = z0 + depth / 2
        if not all(is_inside(tree, (px, py, mid)) for px, py in ring_points(x, y, diameter, margin)):
            raise OpFailed(f"less than {margin:g} mm of material around the recess")
        if not is_inside(tree, (x, y, z0 + depth + cover / 2)):
            raise OpFailed(f"less than {cover:g} mm of material above the recess")
    finally:
        bm.free()
    cutter = temp_object("fab_cutter", cylinder_bm(x, y, z0 - 0.1, z0 + depth, diameter))
    try:
        boolean(obj, cutter, "DIFFERENCE")
    finally:
        drop_object(cutter)
    edit_mesh(obj, lambda bm: (finish_mesh(bm), carry_slots(bm)))
    save_blend(p["outputs"]["blend"])
    result = metrics(obj)
    result["recess"] = {"x": x, "y": y, "diameter": diameter, "depth": depth}
    return {"metrics": result}


# ------------------------------------------------------------------ cuts

CUT_VIEWS = ("front", "back", "left", "right", "top")
CUT_FAILED = "fab_cut_failed"  # mesh property of a piece: the SHA-256 of the plan it failed under
CUT_ROLE = "fab_cut_role"  # mesh property of a piece: "part", which moves, or "body"
COORD_MAX_MM = 1000.0
OFF_MM = 2.0  # how far the pieces' joint box may sit from the uncut one
ACCEPT_MM = 2.0  # how near an accepted spot an outline area must be
CUT_MARGIN = 1.25  # a cut picture spans this many times the longest side, so marks fit
MASK_PX_MM = 0.05
MASK_MAX = 4096
PATCH_PAD_MM = 0.5  # round a spot's size, so a flat spot still has a box
PATCH_FACES_MAX = 20_000
PART_GOLD = (0.95, 0.72, 0.08)
BODY_GREY = (0.5, 0.5, 0.52)
PART_GREY = (0.3, 0.3, 0.33)
ADDED_RED = (0.75, 0.02, 0.02)
MISSING_BLUE = (0.02, 0.12, 0.7)
TOUCH_ORANGE = (0.9, 0.25, 0.01)


def cut_modules():
    sys.path.append(str(Path(__file__).resolve().parent))  # never insert(0)
    import cut_check
    import cuts
    return cuts, cut_check


def refuse_failed(mesh):
    if CUT_FAILED in mesh:
        raise OpFailed("this piece failed its cut check")
    if DETAIL_FAILED in mesh:
        raise OpFailed("this model failed its detail check")


def refuse_wild(bm):
    """Before any geometry work: a huge coordinate would make huge sample grids."""
    if not all(abs(c) <= COORD_MAX_MM for v in bm.verts for c in v.co):  # False for NaN too
        raise OpFailed(f"a coordinate is not a number or is beyond {COORD_MAX_MM:g} mm")


def mesh_to_bm(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    refuse_wild(bm)
    bm.normal_update()
    return bm


def stored_model(p):
    """get_model for a cut or its check, which read the mesh as stored. Export applies modifiers,
    shape keys, constraints and bending parents, so the exported shape would differ from the one
    checked."""
    obj = get_model(p)
    if obj.modifiers:
        raise OpFailed("a .blend has unapplied modifiers; apply the modifiers first, then save it")
    if obj.data.shape_keys:
        raise OpFailed("a .blend has shape keys; apply the shape keys first, then save it")
    if obj.constraints:
        raise OpFailed("a .blend has constraints; apply the constraints first, then save it")
    if obj.parent and obj.parent_type != "OBJECT":
        raise OpFailed("a .blend has a parent that bends it; apply the parent first, then save it")
    return obj


def load_piece(path):
    """(BMesh, color names, failed mark, role) of a .blend or .stl."""
    if path.lower().endswith(".blend"):
        mesh = stored_model({"input": path}).data
        colors = [str(c) for c in mesh.get("fab_colors", ())]
        return mesh_to_bm(mesh), colors, mesh.get(CUT_FAILED), mesh.get(CUT_ROLE)
    import_file(path)
    bm = gather_bm()
    refuse_wild(bm)
    if not bm.faces:
        raise OpFailed("a piece has no mesh faces")
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1.0e-4)  # an STL holds loose triangles
    delete_loose(bm)
    bm.normal_update()
    return bm, [], None, None


def save_piece(bm, colors, mark, role, path):
    """Save `bm` as Model with its paint, its role, and the failed mark when there is one."""
    import numpy as np
    mesh = model_from_bm(bm).data
    slots = mesh.attributes.get(SLOT)
    if colors and slots is not None:
        for n in range(1, len(colors) + 1):
            mesh.materials.append(flat_material(f"fab_slot_{n}",
                                                REGION_PALETTE[(n - 1) % len(REGION_PALETTE)]))
        values = np.empty(len(mesh.polygons), dtype=np.int32)
        slots.data.foreach_get("value", values)
        mesh.polygons.foreach_set("material_index", np.clip(values - 1, 0, len(colors) - 1))
        mesh["fab_colors"] = colors
    if mark:
        mesh[CUT_FAILED] = mark
    mesh[CUT_ROLE] = role
    mesh.update()
    save_blend(path)


def cut_params(p):
    return json.loads(Path(p["params"]["payload"]).read_text())


def view_point(camera, pixel):
    """The point of a view's target plane that `pixel` (x, y from the top left) shows."""
    across = camera["scale"] / camera["size"]
    x, y = pixel
    return (Vector(camera["target"]) + Vector(camera["right"]) * ((x - camera["size"] / 2) * across)
            - Vector(camera["up"]) * ((y - camera["size"] / 2) * across))


def view_pixel(camera, point, size):
    """Where a picture of the view, `size` pixels each way, shows `point`."""
    offset = Vector(point) - Vector(camera["target"])
    per_mm = size / camera["scale"]
    return (size / 2 + offset.dot(Vector(camera["right"])) * per_mm,
            size / 2 - offset.dot(Vector(camera["up"])) * per_mm)


def named_view(prm, name):
    camera = (prm["views"] or {}).get(name)
    if camera is None:
        raise OpFailed("the cut names a view that the views do not hold; run feature-views again")
    return camera


def resolve_faces(prm):
    """The faces as (point, normal); a line on a view becomes the plane that holds it and the
    view's direction."""
    faces = []
    for face in prm["faces"]:
        if "line" not in face:
            faces.append((Vector(face["point"]), Vector(face["normal"])))
            continue
        camera = named_view(prm, face["view"])
        a, b = (view_point(camera, pixel) for pixel in face["line"])
        normal = (b - a).cross(Vector(camera["look"]))
        if normal.length < 1e-9:
            raise OpFailed("the two points of a line are the same")
        faces.append((a, normal.normalized()))
    return faces


def resolve_pick(prm, bm):
    pick = prm["pick"]
    if "at" not in pick:
        return Vector(pick["point"])
    camera = named_view(prm, pick["view"])
    look = Vector(camera["look"])
    start = view_point(camera, pick["at"]) - look * (4 * COORD_MAX_MM)
    hit = BVHTree.FromBMesh(bm).ray_cast(start, look)[0]
    if hit is None:
        raise OpFailed("the pick misses the model")
    return hit


def run_cut(cuts, uncut, prm, faces, pick):
    """Split and drill in memory: (Cut, the holes as drilled). A refusal is an OpFailed."""
    holes = [cuts.Hole(h["face"], None if h["at"] is None else Vector(h["at"]),
                       tuple(h["diameter"]), tuple(h["depth"])) for h in prm["holes"]]
    try:
        cut = cuts.split(uncut, faces, pick, prm["gap_mm"])
        return cut, cuts.drill(cut, holes, prm["margin"], prm["cover"])
    except cuts.CutFailed as exc:
        raise OpFailed(str(exc)) from None


def cut_model(p):
    """(object, BMesh) of the model to cut. A piece that failed its check is not cut again: the
    new pieces would not carry its mark."""
    obj = stored_model(p)
    refuse_failed(obj.data)
    return obj, mesh_to_bm(obj.data)


def box_of(meshes):
    """(low corner, high corner) of all the meshes."""
    bounds = [bm_bounds(bm) for bm in meshes]
    return (Vector([min(b[0][i] for b in bounds) for i in range(3)]),
            Vector([max(b[1][i] for b in bounds) for i in range(3)]))


# ---------------- cut pictures

def cut_cameras(uncut, pieces):
    """One camera per CUT_VIEWS, centred on the uncut model and wide enough for every piece."""
    low, high = box_of([uncut])
    centre = (low + high) / 2
    every_low, every_high = box_of([uncut, *pieces])
    span = max(max(every_high[i] - centre[i], centre[i] - every_low[i]) * 2 for i in range(3))
    return {name: view_camera(FEATURE_VIEWS[name], centre, max(span, 1.0) * CUT_MARGIN)
            for name in CUT_VIEWS}


def mask_size(view):
    return min(MASK_MAX, math.ceil(view["scale"] / MASK_PX_MM))


def add_camera(scale):
    scene = bpy.context.scene
    data = bpy.data.cameras.new("fab_camera")
    data.type = "ORTHO"
    data.clip_start = 0.1
    data.clip_end = scale * 20 + 100
    camera = bpy.data.objects.new("fab_camera", data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_file_extension = False
    scene.view_settings.view_transform = "Standard"
    if scene.world is None:
        scene.world = bpy.data.worlds.new("fab_world")
    scene.world.color = (0.85, 0.85, 0.87)
    return camera


def shoot(camera, name, view, path, size):
    scene = bpy.context.scene
    camera.rotation_euler = FEATURE_VIEWS[name]
    camera.location = Vector(view["target"]) - Vector(view["look"]) * (view["scale"] * 8 + 10)
    camera.data.ortho_scale = view["scale"]
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.filepath = path
    bpy.context.view_layer.update()
    bpy.ops.render.render(write_still=True)


def show(bm, *colors):
    """An object of a copy of `bm`; a face's material_index picks its color."""
    obj = temp_object("fab_show", bm)
    for rgb in colors:
        obj.data.materials.append(flat_material("fab_shown", rgb))
    return obj


def tube(splines, radius, rgb):
    """A round tube along each list of points."""
    curve = bpy.data.curves.new("fab_tube", "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = radius
    curve.use_fill_caps = True
    for points in splines:
        spline = curve.splines.new("POLY")
        spline.points.add(len(points) - 1)
        for point, place in zip(spline.points, points):
            point.co = (*place, 1.0)
    curve.materials.append(flat_material("fab_tube", rgb))
    obj = bpy.data.objects.new("fab_tube", curve)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def draw_marks(view, name, marks):
    """A ring round each mark and its label beside the ring, moved toward the camera so that the
    model never hides them. The ring leaves the spot itself open."""
    scale = view["scale"]
    right, up, look = (Vector(view[key]) for key in ("right", "up", "look"))
    white = flat_material("fab_label_white", (1.0, 1.0, 1.0))
    made, taken = [], []
    for mark in marks:
        at = Vector(mark["at"])
        centre = at - look * ((at - Vector(view["target"])).dot(look) + scale * 3)
        radius = mark["size"] / 2 + scale * 0.025
        circle = [centre + (right * math.cos(math.tau * i / 48) + up * math.sin(math.tau * i / 48))
                  * radius for i in range(49)]
        made.append(tube([circle], scale * 0.0025, mark["color"]))
        size = scale * 0.045
        place = centre + right * (radius + size) + up * (radius + size * 0.3)
        while any((place - other).length < size * 1.1 for other in taken):
            place += up * size * 1.2
        taken.append(place)
        toward = (place - centre).normalized()
        made.append(tube([[centre + toward * radius, place - toward * size * 0.55]], scale * 0.0012,
                         mark["color"]))
        for text in label_pair(mark["label"], size,
                               (flat_material("fab_label", mark["color"]), white)):
            text.rotation_euler = FEATURE_VIEWS[name]
            text.location = place
            made.append(text)
    return made


def render_pictures(outputs, cameras, marks=()):
    """One picture per view of what the scene holds, with the marks."""
    scene = bpy.context.scene
    camera = add_camera(next(iter(cameras.values()))["scale"])
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = "RGB"
    scene.display.render_aa = "8"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.show_specular_highlight = False  # a glint would read as another color
    shading.show_cavity = True
    shading.cavity_type = "BOTH"
    shading.show_object_outline = True
    for name, view in cameras.items():
        made = draw_marks(view, name, marks)
        shoot(camera, name, view, outputs[name], view["size"])
        for obj in made:
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.curves.remove(data)


def masks(objects, cameras, folder):
    """For each view, which pixels `objects` cover (row 0 at the top), and the mm per pixel."""
    import numpy as np
    scene = bpy.context.scene
    camera = add_camera(cameras["front"]["scale"])
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.display.render_aa = "OFF"
    for obj in scene.collection.objects:
        obj.hide_render = obj not in objects
    out = {}
    for name, view in cameras.items():
        size = mask_size(view)
        path = str(Path(folder) / f"{name}.png")
        shoot(camera, name, view, path, size)
        image = bpy.data.images.load(path)
        pixels = np.empty(size * size * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        out[name] = (pixels.reshape(size, size, 4)[::-1, :, 3] > 0.5, view["scale"] / size)
    for obj in scene.collection.objects:
        obj.hide_render = False
    return out


# ---------------- the check

def accept_spots(spots, accept, limit):
    """(the ids of the accepted spots, their places). Each accepted spot covers one spot of the
    same kind, at the same place and no worse."""
    left, ids, places = list(spots), [], []
    for given in accept:
        for spot in left:
            if (spot["kind"] == given["kind"]
                    and (Vector(spot["at"]) - Vector(given["at"])).length <= limit
                    and spot["worst_mm"] <= given["worst_mm"] + limit):
                left.remove(spot)
                ids.append(spot["id"])
                places.append(spot["at"])
                break
    return sorted(ids), places


def outlines(cut_check, uncut, pieces, gap, excused, cameras, folder):
    """cut_check.outline for every view. The masks go to `folder`, a private one that the caller of
    Blender deletes."""
    clear_scene()
    whole = show(uncut)
    shown = [show(bm) for bm in pieces]
    full = masks([whole], cameras, folder)
    parts = masks(shown, cameras, folder)
    out = {}
    for name, view in cameras.items():
        mask, mm = full[name]
        points = [view_pixel(view, point, mask.shape[0]) for point in excused]
        out[name] = cut_check.outline(mask, parts[name][0], mm, gap, points)
    return out


def outline_accepted(found, view, places):
    """Whether every area of a view lies within ACCEPT_MM of an accepted spot, in the picture."""
    size = mask_size(view)
    spots = [view_pixel(view, place, size) for place in places]
    near = ACCEPT_MM * size / view["scale"]
    return all(any(math.dist(area["at_px"], spot) <= near for spot in spots)
               for area in found["areas"])


def measure_cut(uncut, pieces, gap, faces, pivot, turn):
    """The checks of `pieces` against `uncut` that need no pictures; the first piece is the one
    that moves, through the angles `turn` about `pivot`."""
    _, cut_check = cut_modules()
    surface = cut_check.surface(uncut, pieces, gap, faces)
    solid = cut_check.solid(pieces, uncut)
    overlap = cut_check.overlap(pieces)
    swing = None
    if pivot and turn:
        swing = cut_check.swing(pieces[0], pieces[1:], pivot["point"], pivot["axis"], *turn)
    return {"surface": surface, "pieces": solid, "overlap": overlap, "swing": swing}


def sound(found, accepted):
    """Whether a measure_cut result passes with `accepted` of its spots accepted."""
    return (accepted == found["surface"]["spots_total"]
            and all(piece["verdict"] == "pass" for piece in found["pieces"])
            and found["overlap"] is None
            and (found["swing"] is None or found["swing"]["verdict"] == "pass"))


def joint(plan):
    """(pivot, range) to swing a plan's pieces through; (None, None) for a fixed cut."""
    return (plan["pivot"], plan["range"]) if plan["moves"] else (None, None)


def check_cut(uncut, pieces, prm, accept, cameras, folder):
    """The whole check of `pieces` against `uncut`: measure_cut and the outlines. `prm` gives
    gap_mm, faces (points and normals, or None), pivot and range."""
    _, cut_check = cut_modules()
    gap = prm["gap_mm"]
    found = measure_cut(uncut, pieces, gap, prm["faces"], prm["pivot"], prm["range"])
    excused = found["surface"].pop("excused")
    ids, places = accept_spots(found["surface"]["spots"], accept, cut_check.LIMIT_MM)
    outline = outlines(cut_check, uncut, pieces, gap, excused, cameras, folder)
    passed = (sound(found, len(ids))
              and all(outline_accepted(outline[n], cameras[n], places) for n in cameras))
    return {"verdict": "pass" if passed else "fail", **found, "outline": outline, "accepted": ids}


def clipped(source, low, high):
    """The part of the surface of `source` inside the box, in small new triangles."""
    out = bmesh.new()
    verts = {}
    for face in source.faces:
        if all(any(v.co[i] <= high[i] for v in face.verts)
               and any(v.co[i] >= low[i] for v in face.verts) for i in range(3)):
            for v in face.verts:
                if v not in verts:
                    verts[v] = out.verts.new(v.co)
            corners = [verts[v] for v in face.verts]
            if out.faces.get(corners) is None:  # a broken mesh can hold one face twice
                out.faces.new(corners)
    for axis in range(3):
        for sign, edge in ((1, high), (-1, low)):
            normal = Vector([sign if i == axis else 0 for i in range(3)])
            bmesh.ops.bisect_plane(out, geom=[*out.verts, *out.edges, *out.faces], dist=1e-6,
                                   plane_co=edge, plane_no=normal, clear_outer=True)
    bmesh.ops.triangulate(out, faces=out.faces[:])
    step = max(max(b - a for a, b in zip(low, high)) / 24, 0.1)
    for _ in range(12):  # each round halves the long edges, so this covers any spot
        long = [e for e in out.edges if e.calc_length() > step]
        if not long or len(out.faces) > PATCH_FACES_MAX:
            break
        bmesh.ops.subdivide_edges(out, edges=long, cuts=1)
        bmesh.ops.triangulate(out, faces=out.faces[:])
    out.normal_update()
    return out


def spot_patch(source, spot, wrong):
    """The surface of `source` at a spot: the small faces near it whose centre `wrong` accepts,
    lifted clear of the grey surface."""
    reach = Vector(spot["size_mm"]) + Vector((PATCH_PAD_MM,) * 3)
    patch = clipped(source, Vector(spot["at"]) - reach, Vector(spot["at"]) + reach)
    bmesh.ops.delete(patch, geom=[f for f in patch.faces if not wrong(f.calc_center_median())],
                     context="FACES")
    patch.normal_update()
    for v in patch.verts:
        v.co += v.normal * 0.02
    return patch


def spot_marks(result):
    """A ring and a label for each spot, and for the places where a swing or an overlap touches."""
    # "#1", since a bare 1 renders as a bar
    marks = [{"at": s["at"], "size": max(s["size_mm"]), "label": f"#{s['id']}",
              "color": ADDED_RED if s["kind"] == "added" else MISSING_BLUE}
             for s in result["surface"]["spots"]]
    for name in ("swing", "overlap"):
        if result[name] and result[name]["at"]:
            marks.append({"at": result[name]["at"], "size": 0.0, "label": name,
                          "color": TOUCH_ORANGE})
    return marks


def show_findings(uncut, shown, result):
    """Added surface red and missing surface blue over the `shown` pieces; return the rings to
    draw, one for each spot and for each place where a swing or an overlap touches."""
    cuts, cut_check = cut_modules()
    whole = uncut.copy()
    cuts.orient(whole)
    solid = cuts.solid_of(whole)
    held = bmesh.new()  # every piece in one mesh, to measure what is missing
    for obj in shown:
        held.from_mesh(obj.data)
    tree = BVHTree.FromBMesh(held)

    def off(surface, point):
        return (surface.find_nearest(point)[3] or 0) > cut_check.LIMIT_MM

    for spot in result["surface"]["spots"]:
        if spot["kind"] == "added":
            show(spot_patch(held, spot, lambda q: off(solid.tree, q) and cuts.is_outside(solid, q)),
                 ADDED_RED)
        else:
            show(spot_patch(uncut, spot, lambda q: off(tree, q)), MISSING_BLUE)
    return spot_marks(result)


def check_pictures(outputs, cameras, uncut, pieces, result):
    """The pieces in grey, added surface red, missing surface blue, each spot ringed with its id."""
    clear_scene()
    shown = [show(bm, PART_GREY if n == 0 else BODY_GREY) for n, bm in enumerate(pieces)]
    render_pictures(outputs, cameras, show_findings(uncut, shown, result))


# ---------------- the ops

def op_cut_preview(p):
    cuts, _ = cut_modules()
    prm = cut_params(p)
    obj, uncut = cut_model(p)
    if (prm["views"] or prm["mesh"]) and mesh_digest(obj.data) != prm["mesh"]:
        raise OpFailed("the mesh changed after these views; run feature-views again")
    faces = resolve_faces(prm)
    pick = resolve_pick(prm, uncut)
    cut, holes = run_cut(cuts, uncut, prm, faces, pick)
    pivot = prm["pivot"]
    if prm["moves"]:
        if pivot is None and holes:
            pivot = {"point": holes[0]["at"], "axis": list(cut.faces[holes[0]["face"] - 1][1])}
        if pivot is None:
            raise OpFailed("a moving joint needs a pivot")
        if prm["range"] is None:
            raise OpFailed("a moving joint needs a range")
    plan = {**{k: prm[k] for k in ("gap_mm", "moves", "range", "margin", "cover")},
            "faces": [{"point": list(co), "normal": list(no)} for co, no in cut.faces],
            "pick": {"point": list(pick)}, "pivot": pivot,
            "holes": [{**h, "at": drilled["at"]} for h, drilled in zip(prm["holes"], holes)]}
    pieces = [cut.part, cut.body]
    check = measure_cut(uncut, pieces, plan["gap_mm"], cut.faces, *joint(plan))
    del check["surface"]["excused"]  # only the outlines, which cut alone draws, read it
    cameras = cut_cameras(uncut, pieces)
    clear_scene()
    shown = [show(cut.part, PART_GOLD), show(cut.body, BODY_GREY)]
    marks = show_findings(uncut, shown, check)
    if cut.rim:
        tube(cut.rim, cameras["front"]["scale"] * 0.004, ADDED_RED)
    render_pictures(p["outputs"], cameras, marks)
    sizes = {f"{name}_size_mm": metrics_bm(bm, [])["size_mm"]
             for name, bm in (("part", cut.part), ("body", cut.body))}
    return {"metrics": {"plan": plan, **sizes, "cap_area_mm2": cut.cap_area_mm2,
                        "nudge_mm": cut.nudge_mm, "healed": cut.healed, "holes": holes,
                        "check": {"verdict": "pass" if sound(check, 0) else "fail", **check}}}


def op_cut(p):
    cuts, _ = cut_modules()
    given = cut_params(p)
    plan = given["plan"]
    obj, uncut = cut_model(p)
    colors = [str(c) for c in obj.data.get("fab_colors", ())]
    faces = [(Vector(f["point"]), Vector(f["normal"])) for f in plan["faces"]]
    cut, holes = run_cut(cuts, uncut, plan, faces, Vector(plan["pick"]["point"]))
    paint = cuts.settle_paint(cut)
    pieces = [cut.part, cut.body]
    moving = dict(zip(("pivot", "range"), joint(plan)))
    cameras = cut_cameras(uncut, pieces)
    check = check_cut(uncut, pieces, {**moving, "gap_mm": plan["gap_mm"], "faces": cut.faces},
                      [], cameras, p["scratch"])
    check_pictures(p["outputs"], cameras, uncut, pieces, check)
    mark = given["plan_sha256"] if check["verdict"] != "pass" else None
    found = {}
    for name, bm in zip(("part", "body"), pieces):
        found[name] = metrics_bm(bm, [MODEL])
        save_piece(bm, colors, mark, name, p["outputs"][name])
    return {"metrics": {"check": check, **found, "holes": holes, "paint": paint,
                        "nudge_mm": cut.nudge_mm, "healed": cut.healed}}


def op_cut_check(p):
    prm = cut_params(p)
    uncut = mesh_to_bm(stored_model(p).data)
    loaded = [load_piece(path) for path in prm["pieces"]]
    pieces = [bm for bm, _, _, _ in loaded]
    if prm["plan_sha256"]:  # the swing turns the first piece, so a plan needs them in order
        for n, (_, _, _, role) in enumerate(loaded, 1):
            if role and role != ("part" if n == 1 else "body"):
                raise OpFailed(f"pass the part first, then the body: piece {n} is the {role}")
    low, high = box_of([uncut])
    joint_low, joint_high = box_of(pieces)
    if any(abs(a - b) > OFF_MM for a, b in zip((*joint_low, *joint_high), (*low, *high))):
        raise OpFailed("the pieces are not where they were cut")
    faces = prm["faces"] and [(Vector(f["point"]), Vector(f["normal"])) for f in prm["faces"]]
    cameras = cut_cameras(uncut, pieces)
    check = check_cut(uncut, pieces, {**prm, "faces": faces}, prm["accept"], cameras,
                      p["scratch"])
    check_pictures(p["outputs"], cameras, uncut, pieces, check)
    cleared = []
    if check["verdict"] == "pass" and prm["plan_sha256"]:
        for n, (path, (_, _, mark, role)) in enumerate(zip(prm["pieces"], loaded), 1):
            # a marked piece with no role may have been checked in the wrong place: it stays marked
            if not role or mark != prm["plan_sha256"] or f"piece-{n}" not in p["outputs"]:
                continue
            bm, colors, _, _ = load_piece(path)  # opened again, so its texture is the one saved
            save_piece(bm, colors, None, role, p["outputs"][f"piece-{n}"])
            cleared.append(n)
    return {"metrics": {"check": check, "cleared": cleared}}


# ------------------------------------------------------------------ fragile details

DETAIL_FAILED = "fab_detail_failed"  # mesh property: a detail fix of this model failed its check
CAP = "fab_cap"  # per face of a piece: above 0 on a cut face
OLD = "fab_old"  # per face while fixing: 1 + the face it came from, 0 on new surface
CAP_CELL_MM = 0.4  # one keep ball for each cell of a cut face
CAP_BALL_MM = 1.85  # reaches 1.5 mm off a cut face everywhere between the cells
DETAILS_CHANGED = "the details changed; run detail-find again"
WALL_PALE = (0.6, 0.68, 0.8)
WALL_LABEL = (0.2, 0.26, 0.4)
DETAIL_CLOSEUPS = 6
CLOSEUP_MIN_MM = 6.0
SHOWN_EDGE_MM = 0.5  # no edge is longer near a spot of a fixed model, so its color is even
SHOWN_NEAR_MM = 0.2  # a fixed face this near a spot's surface wears its color


def detail_modules():
    cut_modules()
    import detail_check
    import details
    return details, detail_check


def detail_model(p):
    """(object, BMesh, params) of the model whose details are found or fixed."""
    obj = stored_model(p)
    refuse_failed(obj.data)
    bm = mesh_to_bm(obj.data)
    refuse_wrong_way(bm)
    return obj, bm, cut_params(p)


def refuse_wrong_way(bm):
    """Refuse faces that point the wrong way: the find would see nothing and the solver would not
    run. A cavity is legal, so only the volume of the whole mesh counts."""
    mixed = any(len(e.link_loops) % 2 == 0
                and sum(1 if loop.vert == e.verts[0] else -1 for loop in e.link_loops)
                for e in bm.edges)
    if mixed or bm.calc_volume(signed=True) <= 0:
        raise OpFailed("some faces point the wrong way or the model is inside out; "
                       "run repair first")


def find_details(details, bm, prm):
    """(what find lists, the sizes, world down as the unturned model sees it)."""
    turn = Euler([math.radians(a) for a in prm["rotate"]], "XYZ").to_matrix()
    down = turn.inverted() @ Vector((0, 0, -1))
    sizes = details.Sizes(**prm["sizes"])
    try:
        return details.find(bm, sizes, down), sizes, down
    except details.DetailFailed as exc:
        raise OpFailed(str(exc)) from None


def spot_color(spot):
    return WALL_PALE if spot.kind == "wall" else REGION_PALETTE[(spot.id - 1) % len(REGION_PALETTE)]


def show_spots(verts, tris, ids, spots):
    """An object of the triangles; each wears the color of its spot id, and grey for 0."""
    mesh = bpy.data.meshes.new("fab_show")
    mesh.from_pydata(verts.tolist(), [], tris.tolist())
    for rgb in (BODY_GREY, *(spot_color(s) for s in sorted(spots, key=lambda s: s.id))):
        mesh.materials.append(flat_material("fab_shown", rgb))
    mesh.polygons.foreach_set("material_index", ids.astype("int32"))
    mesh.update()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("fab_show", mesh))


def spot_ids(count, spots):
    import numpy as np
    ids = np.zeros(count, int)
    for spot in spots:
        ids[spot.faces] = spot.id
    return ids


def detail_views(bm, found):
    """(the wide cameras, {spot id: {view: camera}} of the close-ups, the marks by spot id).

    A close-up shows one of the largest spots that are not walls, from the straight view that its
    surface faces most."""
    import numpy as np
    verts, tris = found.fine
    largest = sorted((s for s in found.spots if s.kind != "wall"),
                     key=lambda s: (-max(s.size), s.id))[:DETAIL_CLOSEUPS]
    close = {}
    for spot in largest:
        corners = verts[tris[spot.faces]]
        normal = Vector(np.cross(corners[:, 1] - corners[:, 0],
                                 corners[:, 2] - corners[:, 0]).sum(0).tolist())
        low, high = corners.min((0, 1)), corners.max((0, 1))
        centre = Vector(((low + high) / 2).tolist())
        scale = max(float((high - low).max()) * 2, CLOSEUP_MIN_MM)
        views = {name: view_camera(FEATURE_VIEWS[name], centre, scale) for name in REGION_VIEWS}
        name = max(views, key=lambda n: -normal.dot(Vector(views[n]["look"])))
        close[spot.id] = {name: views[name]}
    marks = {s.id: {"at": list(s.at), "size": max(s.size), "label": f"#{s.id}",
                    "color": WALL_LABEL if s.kind == "wall" else spot_color(s)}
             for s in found.spots}
    return cut_cameras(bm, []), close, marks


def closeup_pictures(outputs, views):
    """The close-ups, each with the mark of its spot; {close-up number: spot id}."""
    _, close, marks = views
    shown = {}
    for number, (spot, camera) in enumerate(close.items(), 1):
        (name, view), = camera.items()
        render_pictures({name: outputs[f"closeup-{number}"]}, {name: view}, [marks[spot]])
        shown[str(number)] = spot
    return shown


def show_painted(bm):
    """An object of `bm` with no spot colors: its paint where it has some, else one grey."""
    plain = bm.copy()
    slot = plain.faces.layers.int.get(SLOT)
    for face in plain.faces:
        face.material_index = 0 if slot is None else (face[slot] - 1) % len(REGION_PALETTE)
    show(plain, *([BODY_GREY] if slot is None else REGION_PALETTE))
    plain.free()


def side_by_side(left, right, path):
    """One picture of two of the same size."""
    import numpy as np
    halves = []
    for source in (left, right):
        image = bpy.data.images.load(source)
        width, height = image.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        halves.append(pixels.reshape(height, width, 4))
        bpy.data.images.remove(image)
    joined = np.concatenate(halves, axis=1)
    out = bpy.data.images.new("fab_pair", joined.shape[1], joined.shape[0], alpha=True)
    out.pixels.foreach_set(joined.ravel())
    out.filepath_raw = path
    out.file_format = "PNG"
    out.save()
    bpy.data.images.remove(out)


def fixed_surface(details, bm, found, regions):
    """(vertices, triangles, spot id of each) of a fixed model, to show it: cut small near the
    spots, then colored where it lies on a spot or in a spot's region."""
    import numpy as np
    _, cut_check = cut_modules()
    old_verts, old_tris = found.fine
    verts, tris = cut_check._arrays(bm)
    boxes = []
    for spot in found.spots:
        corners = old_verts[old_tris[spot.faces]]
        boxes.append((corners.min((0, 1)) - 1, corners.max((0, 1)) + 1))
    for _ in range(8):  # each round halves the long edges
        corners = verts[tris]
        low, high = corners.min(1), corners.max(1)
        near = np.zeros(len(tris), bool)
        for a, b in boxes:
            near |= ((high >= a) & (low <= b)).all(1)
        marked = (details._sides(verts, tris) > SHOWN_EDGE_MM) & near[:, None]
        if not marked.any() or len(tris) > PATCH_FACES_MAX * 50:
            break
        verts, tris, _ = details._split(verts, tris, marked)
    centres = verts[tris].mean(1)
    of_old = spot_ids(len(old_tris), found.spots)
    tree = cut_check._tree(old_verts, old_tris)
    hits = (tree.find_nearest(c, SHOWN_NEAR_MM)[2] for c in centres.tolist())
    ids = np.fromiter((0 if n is None else of_old[n] for n in hits), int, len(centres))
    for spot in found.spots:
        bare = np.flatnonzero(ids == 0)
        mine = [region for region in regions if region[0] == spot.id]
        ids[bare[details.inside(mine, centres[bare])]] = spot.id
    return verts, tris, ids


def manifold_boolean(bm, cutter, operation):
    """A new mesh: the MANIFOLD boolean of `cutter` with `bm`.

    The solver refuses a mesh that is not manifold: it logs a warning and hands `bm` back. A
    result of the same size is so tried again, as a union with a cube far off beside the cutter,
    which must grow `bm` whenever the solver runs."""
    out = _manifold(bm, cutter, operation)
    if _size(out) == _size(bm):
        probe = cutter.copy()
        far = max(v.co.x for each in (bm, cutter) for v in each.verts) + 10
        bmesh.ops.create_cube(probe, size=1, matrix=Matrix.Translation((far, 0, 0)))
        if _size(_manifold(bm, probe, "UNION")) == _size(bm):
            raise OpFailed("the Boolean solver did not run on this mesh; run repair first")
    return out


def _size(bm):
    return len(bm.verts), len(bm.faces)


def _manifold(bm, cutter, operation):
    target, tool = temp_object("fab_body", bm), temp_object("fab_tool", cutter)
    try:
        modifier = target.modifiers.new("fab_bool", "BOOLEAN")
        modifier.operation, modifier.solver, modifier.object = operation, "MANIFOLD", tool
        bpy.context.view_layer.update()
        mesh = bpy.data.meshes.new_from_object(
            target.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        out = bmesh.new()
        out.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
    finally:
        drop_object(tool)
        drop_object(target)
    out.normal_update()
    return out


def carry_paint(before, after):
    """Each face of `after` takes the paint of the face it came from, or of the nearest face of
    `before`; a new face's corners take that face's color and one of its UV points."""
    before.faces.ensure_lookup_table()
    tree = BVHTree.FromBMesh(before)
    old = after.faces.layers.int[OLD]
    ints = [(after.faces.layers.int[name], before.faces.layers.int[name])
            for name in (SLOT, BODY, CAP) if name in before.faces.layers.int]
    colors = [(after.loops.layers.float_color[name], before.loops.layers.float_color[name])
              for name in before.loops.layers.float_color.keys()]
    colors += [(after.loops.layers.color[name], before.loops.layers.color[name])
               for name in before.loops.layers.color.keys()]
    uvs = [(after.loops.layers.uv[name], before.loops.layers.uv[name])
           for name in before.loops.layers.uv.keys()]
    for face in after.faces:
        new = face[old] == 0
        number = (tree.find_nearest(face.calc_center_median())[2] if new else face[old] - 1)
        source = before.faces[number]
        face.material_index = source.material_index
        for to, from_ in ints:
            face[to] = source[from_]
        if not new:
            continue
        for to, from_ in colors:
            mean = [sum(loop[from_][i] for loop in source.loops) / len(source.loops)
                    for i in range(4)]
            for loop in face.loops:
                loop[to] = mean
        for to, from_ in uvs:
            for loop in face.loops:
                nearest_loop = min(source.loops,
                                   key=lambda o: (o.vert.co - loop.vert.co).length_squared)
                loop[to].uv = nearest_loop[from_].uv


def cap_keeps(bm, found, choices):
    """Keep balls over the cut faces of a piece, near the spots that are trimmed."""
    import numpy as np
    _, cut_check = cut_modules()
    cap = bm.faces.layers.int.get(CAP)
    trimmed = [c.spot for c in choices if c.fix == "flatten"]
    if cap is None or not trimmed:
        return []
    corners = [[f.verts[0].co[:], f.verts[n].co[:], f.verts[n + 1].co[:]]
               for f in bm.faces if f[cap] > 0 for n in range(1, len(f.verts) - 1)]
    if not corners:
        return []
    points = cut_check._grid(np.array(corners, float), CAP_CELL_MM)[0]
    _, first = np.unique(np.round(points / CAP_CELL_MM).astype(int), axis=0, return_index=True)
    points = points[first]
    verts, tris = found.fine
    near = np.zeros(len(points), bool)
    for spot in trimmed:
        own = verts[np.unique(tris[spot.faces])]
        # only a ball that can reach the spot's region matters
        low, high = own.min(0) - CAP_BALL_MM - 2, own.max(0) + CAP_BALL_MM + 2
        near |= ((points >= low) & (points <= high)).all(1)
    return [(Vector(p), CAP_BALL_MM) for p in points[near].tolist()]


def has_solid(solid, found, spot):
    """Whether the solid shape holds something at this spot."""
    if solid is None:
        return False
    verts, tris = found.fine
    own = verts[tris[spot.faces]]
    low, high = own.min((0, 1)) - 1, own.max((0, 1)) + 1
    return any(all(low[i] <= v.co[i] <= high[i] for i in range(3)) for v in solid.verts)


def op_detail_find(p):
    details, _ = detail_modules()
    obj, bm, prm = detail_model(p)
    found, _, _ = find_details(details, bm, prm)
    views = detail_views(bm, found)
    digest, piece = mesh_digest(obj.data), CUT_ROLE in obj.data
    clear_scene()
    verts, tris = found.fine
    show_spots(verts, tris, spot_ids(len(tris), found.spots), found.spots)
    wide, _, marks = views
    render_pictures(p["outputs"], wide, list(marks.values()))
    closeups = closeup_pictures(p["outputs"], views)
    return {"metrics": {"spots": [details.spot_row(s) for s in found.spots], "broad": found.broad,
                        "grid_mm": found.grid_mm, "skipped": found.skipped, "mesh": digest,
                        "piece": piece, "closeups": closeups, "faces": len(bm.faces)}}


def op_detail_fix(p):
    details, detail_check = detail_modules()
    obj, bm, prm = detail_model(p)
    if mesh_digest(obj.data) != prm["mesh"]:
        raise OpFailed(DETAILS_CHANGED)
    found, sizes, down = find_details(details, bm, prm)
    if [details.spot_row(s) for s in found.spots] != prm["spots"]:
        raise OpFailed(DETAILS_CHANGED)
    asked = {c["spot"]: c for c in prm["choices"]}
    choices = [details.Choice(s, asked[s.id]["fix"], asked[s.id]["face"])
               for s in found.spots if s.id in asked]
    piece = CUT_ROLE in obj.data
    for choice in choices:
        if piece and choice.fix not in ("flatten", "leave"):
            raise OpFailed(f"spot {choice.spot.id}: only flatten or leave on a cut piece")
    keeps = [(Vector(k["at"]), k["radius"]) for k in prm["keep"]]
    if piece:
        keeps += cap_keeps(bm, found, choices)

    tagged = bm.copy()
    old = tagged.faces.layers.int.new(OLD)
    for number, face in enumerate(tagged.faces, 1):
        face[old] = number
    try:
        fixed = details.apply(tagged, found, choices, sizes, down, keeps, manifold_boolean)
    except details.DetailFailed as exc:
        raise OpFailed(str(exc)) from None
    out = fixed.bm
    carry_paint(bm, out)
    out.faces.layers.int.remove(out.faces.layers.int[OLD])
    out.normal_update()
    check = detail_check.compare(bm, out, fixed.regions)
    for row, choice in zip(fixed.rows, choices):
        row["changed"] = bool(row["removed_mm3"] or row["added_mm3"]
                              or (choice.fix == "solid"
                                  and has_solid(fixed.solid, found, choice.spot)))
        if choice.fix == "thicken":
            thickness = detail_check.reached(out, found, choice.spot)
            row["reached_mm"] = None if thickness is None else round(thickness, 2)
    changed = [c for c, row in zip(choices, fixed.rows) if row["changed"]]
    try:
        weak = detail_check.still_weak(out, found, changed, sizes, down)
    except details.DetailFailed as exc:
        if check["verdict"] == "pass":
            raise OpFailed(str(exc)) from None
        weak = []  # a broken result cannot be measured; its check says why

    views = detail_views(bm, found)
    out.to_mesh(obj.data)
    obj.data.update()
    if check["verdict"] != "pass":
        obj.data[DETAIL_FAILED] = True
    faces = len(obj.data.polygons)
    save_blend(p["outputs"]["blend"])
    after = fixed_surface(details, out, found, fixed.regions)

    folder = Path(p["scratch"])
    sides = []
    for side, mesh, (verts, tris, ids) in (
            ("before", bm, (*found.fine, spot_ids(len(found.fine[1]), found.spots))),
            ("after", out, after)):
        names = {name: str(folder / f"{side}-{name}.png") for name in p["outputs"]}
        clear_scene()
        show_painted(mesh)
        render_pictures(names, views[0])  # no tags: the owner judges the look on these
        clear_scene()
        show_spots(verts, tris, ids, found.spots)
        closeups = closeup_pictures(names, views)
        sides.append(names)
    for name in (*CUT_VIEWS, *(f"closeup-{n}" for n in closeups)):
        side_by_side(sides[0][name], sides[1][name], p["outputs"][name])

    if fixed.solid is not None:
        clear_scene()
        temp_object("fab_solid", fixed.solid)
        export_stl(p["outputs"]["solid"])
    return {"metrics": {"check": check, "fixed": fixed.rows, "weak": weak,
                        "solid": fixed.solid is not None, "closeups": closeups,
                        "specks": fixed.specks, "faces": faces}}


def island_volume(faces):
    total = 0.0
    for f in faces:
        a, b, c = (v.co for v in f.verts[:3])
        total += a.dot(b.cross(c)) / 6.0
    return abs(total)


def op_analyze(p):
    prm = p["params"]
    path = p["input"]
    if path.lower().endswith(".blend"):
        open_blend(path)
    else:
        import_file(path)
    names = [o.name for o in bpy.data.objects]
    bm = gather_bm()
    try:
        if not bm.faces:
            raise OpFailed("the file has no mesh faces")
        result = metrics_bm(bm, names)
        work = bm.copy()
        bmesh.ops.triangulate(work, faces=work.faces[:])
        bmesh.ops.recalc_face_normals(work, faces=work.faces[:])
        work.normal_update()
        tree = build_bvh(work)
        faces = work.faces
        count = min(MAX_SAMPLES, len(faces))
        walls = []
        for i in range(count):
            face = faces[i * len(faces) // count]
            normal = face.normal
            origin = face.calc_center_median() - normal * 1.0e-4
            hit = tree.ray_cast(origin, -normal)
            if hit[0] is not None:
                walls.append(hit[3])
        min_wall = float(prm.get("min_wall", 0.8))
        result["min_wall_mm"] = round(min(walls), 6) if walls else None
        result["thin_share"] = (sum(1 for w in walls if w < min_wall) / len(walls)) if walls else 0.0
        result["fragile_parts"] = sum(1 for g in islands(work) if island_volume(g) < 1.0)
        if prm.get("diameter") is not None:
            diameter, depth = float(prm["diameter"]), float(prm["depth"])
            if prm.get("x") is not None and prm.get("y") is not None:
                x, y = float(prm["x"]), float(prm["y"])
            else:
                x, y = footprint_centre(work)
            result["recess"] = recess_probe(work, tree, diameter, depth, x, y,
                                            float(prm["margin"]), float(prm["cover"]))
        work.free()
    finally:
        bm.free()
    return {"metrics": result}


VIEWS = {  # name -> (camera euler in radians, direction the camera looks)
    "front": ((math.pi / 2, 0, 0), (0, 1, 0)),
    "back": ((math.pi / 2, 0, math.pi), (0, -1, 0)),
    "right": ((math.pi / 2, 0, math.pi / 2), (-1, 0, 0)),
    "underside": ((math.pi, 0, 0), (0, 0, 1)),
}


def op_preview(p):
    obj = get_model(p)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_file_extension = False
    scene.render.film_transparent = False
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "SINGLE"
    shading.single_color = (0.75, 0.75, 0.78)
    corners = [Vector(c) for c in obj.bound_box]
    lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    centre = (lo + hi) / 2
    radius = (hi - lo).length / 2 or 1.0
    cam_data = bpy.data.cameras.new("fab_camera")
    cam_data.type = "ORTHO"
    cam_data.clip_start = 0.1
    cam_data.clip_end = radius * 10 + 100
    cam = bpy.data.objects.new("fab_camera", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    for name, (euler, look) in VIEWS.items():
        cam.rotation_euler = euler
        direction = Vector(look)
        cam.location = centre - direction * (radius * 3 + 10)
        bpy.context.view_layer.update()
        right = cam.matrix_world.to_3x3() @ Vector((1, 0, 0))
        up = cam.matrix_world.to_3x3() @ Vector((0, 1, 0))
        width = max(abs((c - centre).dot(right)) for c in corners) * 2
        height = max(abs((c - centre).dot(up)) for c in corners) * 2
        cam_data.ortho_scale = max(width, height, 1.0) * 1.15
        scene.render.filepath = p["outputs"][name]
        bpy.ops.render.render(write_still=True)
    return {"metrics": metrics(obj)}


def painted_triangles(obj):
    """A triangulated copy of the mesh as (vertices, triangles, slots, colors); the mesh is not touched."""
    mesh = obj.data
    attr = mesh.attributes.get(SLOT)
    if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
        raise OpFailed("the mesh has no fab_slot; run paint first")
    if "fab_colors" not in mesh:
        raise OpFailed("the mesh has colors on faces but no fab_colors; run paint again")
    colors = [str(c) for c in mesh["fab_colors"]]
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        layer = bm.faces.layers.int[SLOT]
        slots = [int(f[layer]) for f in bm.faces]
        if not slots:
            raise OpFailed("the mesh has no faces")
        if min(slots) < 1 or max(slots) > len(colors):
            raise OpFailed("a face has no color slot; run paint again")
        verts = [tuple(v.co) for v in bm.verts]
        tris = [tuple(v.index for v in f.verts) for f in bm.faces]
    finally:
        bm.free()
    return verts, tris, slots, colors


def op_export(p):
    obj = get_model(p)
    refuse_failed(obj.data)
    if p["params"].get("format") == "3mf":
        sys.path.append(str(Path(__file__).resolve().parent.parent))  # never insert(0)
        import fab_3mf
        verts, tris, slots, colors = painted_triangles(obj)
        fab_3mf.write_painted(p["outputs"]["model_3mf"], verts, tris, slots)
        result = metrics(obj)
        result["expected_slots"] = {str(n): slots.count(n) for n in range(1, len(colors) + 1)}
        return {"metrics": result}
    bpy.ops.wm.stl_export(filepath=p["outputs"]["stl"], ascii_format=False,
                          export_selected_objects=False, global_scale=1.0, use_scene_unit=False,
                          apply_modifiers=True, forward_axis="Y", up_axis="Z")
    return {"metrics": metrics(obj)}


def text_object(label, size):
    curve = bpy.data.curves.new("fab_text", "FONT")
    curve.body = label
    curve.size = size
    curve.extrude = 0.35
    obj = bpy.data.objects.new("fab_text", curve)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.curves.remove(curve)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    return bm


def op_coupon(p):
    prm = p["params"]
    diameter, depth = float(prm["diameter"]), float(prm["depth"])
    steps = [float(s) for s in prm["steps"]]
    margin, gap = 3.0, 3.0
    thick = depth + 1.0
    clear_scene()
    texts = []
    for step in steps:
        bm = text_object(f"{step:.2f}", 3.0)
        lo, hi = bm_bounds(bm)
        texts.append((bm, lo, hi))
    text_h = max(hi[1] - lo[1] for _, lo, hi in texts)
    diameters = [diameter + 2 * s for s in steps]
    max_d = max(diameters)
    pocket_y = margin + text_h + gap + max_d / 2
    plate_y = pocket_y + max_d / 2 + margin
    cursor = margin
    cutters = bmesh.new()
    text_all = bmesh.new()
    for (tbm, lo, hi), d in zip(texts, diameters):
        slot = max(d, hi[0] - lo[0])
        cx = cursor + slot / 2
        tbm.transform(Matrix.Translation((cx - (lo[0] + hi[0]) / 2, margin - lo[1],
                                          thick + 0.25)))
        mesh = bpy.data.meshes.new("fab_text_tmp")
        tbm.to_mesh(mesh)
        tbm.free()
        text_all.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
        cyl = cylinder_bm(cx, pocket_y, 1.0, thick + 0.1, d)
        mesh = bpy.data.meshes.new("fab_cyl_tmp")
        cyl.to_mesh(mesh)
        cyl.free()
        cutters.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
        cursor += slot + gap
    plate_x = cursor - gap + margin
    plate_bm = bmesh.new()
    bmesh.ops.create_cube(plate_bm, size=1.0, matrix=Matrix.Translation((plate_x / 2, plate_y / 2, thick / 2))
                          @ Matrix.Diagonal((plate_x, plate_y, thick, 1.0)))
    plate = temp_object(MODEL, plate_bm)
    plate_bm.free()
    cut_obj = temp_object("fab_cutters", cutters)
    cutters.free()
    boolean(plate, cut_obj, "DIFFERENCE")
    drop_object(cut_obj)
    text_obj = temp_object("fab_texts", text_all)
    text_all.free()
    boolean(plate, text_obj, "UNION")
    drop_object(text_obj)
    plate.data.name = MODEL
    edit_mesh(plate, finish_mesh)
    bpy.ops.wm.stl_export(filepath=p["outputs"]["stl"], ascii_format=False,
                          export_selected_objects=False, global_scale=1.0, use_scene_unit=False,
                          apply_modifiers=True, forward_axis="Y", up_axis="Z")
    return {"metrics": metrics(plate)}


def load_grey(path):
    """One image as a float32 (height, width) greyscale array, channel mean, row 0 at the bottom."""
    import numpy as np
    img = bpy.data.images.load(path)
    try:
        img.colorspace_settings.name = "Non-Color"
        width, height = img.size
        if width < 1 or height < 1:
            raise OpFailed("an input image has no pixels")
        buf = np.empty(width * height * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
    finally:
        bpy.data.images.remove(img)
    return buf.reshape(height, width, 4)[:, :, :3].mean(axis=2)


def upright(grey, orientation):
    """Turn a bottom-up greyscale array upright by its EXIF Orientation (1-8); other values leave it."""
    import numpy as np
    top = grey[::-1, :]
    turns = {2: lambda g: g[:, ::-1], 3: lambda g: g[::-1, ::-1], 4: lambda g: g[::-1, :],
             5: lambda g: g.T, 6: lambda g: np.rot90(g, -1), 7: lambda g: np.rot90(g, 2).T,
             8: lambda g: np.rot90(g, 1)}
    if orientation in turns:
        top = turns[orientation](top)
    return np.ascontiguousarray(top[::-1, :])


def centre_crop(grey, aspect):
    height, width = grey.shape
    if width / height > aspect:
        new_w, new_h = max(1, round(height * aspect)), height
    else:
        new_w, new_h = width, max(1, round(width / aspect))
    x0, y0 = (width - new_w) // 2, (height - new_h) // 2
    return grey[y0:y0 + new_h, x0:x0 + new_w]


def scale_grey(grey, new_w, new_h):
    import numpy as np
    height, width = grey.shape
    img = bpy.data.images.new("fab_scale_tmp", width, height, alpha=False, float_buffer=True)
    try:
        img.colorspace_settings.name = "Non-Color"
        rgba = np.repeat(grey[:, :, None], 4, axis=2).astype(np.float32)
        rgba[:, :, 3] = 1.0
        img.pixels.foreach_set(rgba.ravel())
        img.scale(new_w, new_h)
        buf = np.empty(new_w * new_h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
    finally:
        bpy.data.images.remove(img)
    return buf.reshape(new_h, new_w, 4)[:, :, :3].mean(axis=2)


def op_image_prep(p):
    import numpy as np
    prm = p["params"]
    ratio_w, ratio_h = float(prm["ratio"][0]), float(prm["ratio"][1])
    flip, contrast = prm["flip"], float(prm["contrast"])
    paths = p["inputs"]
    aspect = (ratio_w / len(paths)) / ratio_h
    orientations = p.get("orientations") or [1] * len(paths)
    crops = [centre_crop(upright(load_grey(path), orientation), aspect)
             for path, orientation in zip(paths, orientations)]
    out_h = min(crop.shape[0] for crop in crops)
    parts = []
    for crop in crops:
        height, width = crop.shape
        if height > out_h:
            crop = scale_grey(crop, max(1, round(width * out_h / height)), out_h)
        parts.append(crop)
    grey = np.concatenate(parts, axis=1)
    # Blender rows run bottom-up, so reversing the rows is a vertical flip as a viewer sees it.
    if flip == "vertical":
        grey = grey[::-1, :]
    elif flip == "horizontal":
        grey = grey[:, ::-1]
    grey = np.clip(0.5 + (grey - 0.5) * contrast, 0.0, 1.0)
    height, width = grey.shape
    rgba = np.repeat(grey[:, :, None], 4, axis=2).astype(np.float32)
    rgba[:, :, 3] = 1.0
    img = bpy.data.images.new("fab_image_prep", width, height, alpha=False, float_buffer=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = p["outputs"]["reference"]
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    return {"metrics": {"width": int(width), "height": int(height), "ratio": [ratio_w, ratio_h],
                        "flip": flip, "contrast": contrast, "inputs": len(paths)}}


# ------------------------------------------------------------------ segment

SEED = 20261220
REGION = "fab_region"
SHARP_EDGE = 60.0  # degrees: a color region is split at a shared edge sharper than this
SMOOTH_ROUNDS = 20
SMOOTH_FACTOR = 0.5


def face_table(mesh):
    """Per-face numpy arrays of a mesh: area, centroid, mean color (alpha-weighted), alpha, body, and
    the pairs of faces that share an edge with that edge's length."""
    import numpy as np
    count = len(mesh.polygons)
    area = np.empty(count, dtype=np.float32)
    mesh.polygons.foreach_get("area", area)
    centre = np.empty(count * 3, dtype=np.float32)
    mesh.polygons.foreach_get("center", centre)
    poly_of_loop, _ = poly_loops(mesh)
    sizes = np.bincount(poly_of_loop, minlength=count).astype(np.float64)
    rgb = np.zeros((count, 3))
    alpha = np.zeros(count)
    attr = mesh.attributes.get(COLOR)
    if attr is not None and attr.domain == "CORNER" and len(attr.data) == len(mesh.loops):
        buf = np.empty(len(mesh.loops) * 4, dtype=np.float32)
        attr.data.foreach_get("color", buf)
        corners = buf.reshape(-1, 4).astype(np.float64)
        alpha_sum = np.bincount(poly_of_loop, weights=corners[:, 3], minlength=count)
        for channel in range(3):
            weighted = np.bincount(poly_of_loop, weights=corners[:, channel] * corners[:, 3],
                                   minlength=count)
            rgb[:, channel] = np.divide(weighted, alpha_sum, out=np.zeros(count),
                                        where=alpha_sum > 0)
        alpha = alpha_sum / np.maximum(sizes, 1.0)
    body = np.zeros(count, dtype=np.int64)
    battr = mesh.attributes.get(BODY)
    if battr is not None and battr.domain == "FACE" and battr.data_type == "INT":
        battr.data.foreach_get("value", body)
    # shared edges: an edge with exactly two corners joins its two faces
    edge_of_loop = np.empty(len(mesh.loops), dtype=np.int64)
    mesh.loops.foreach_get("edge_index", edge_of_loop)
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
    mesh.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2)
    verts = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3).astype(np.float64)
    length = np.linalg.norm(verts[edges[:, 0]] - verts[edges[:, 1]], axis=1)
    order = np.argsort(edge_of_loop, kind="stable")
    sorted_edge, sorted_face = edge_of_loop[order], poly_of_loop[order]
    per_edge = np.bincount(edge_of_loop, minlength=len(edges))
    first = np.nonzero((sorted_edge[1:] == sorted_edge[:-1])
                       & (per_edge[sorted_edge[:-1]] == 2))[0]
    normal = np.empty(count * 3, dtype=np.float32)
    mesh.polygons.foreach_get("normal", normal)
    normal = normal.reshape(-1, 3).astype(np.float64)
    fa, fb = sorted_face[first], sorted_face[first + 1]
    cosine = np.clip((normal[fa] * normal[fb]).sum(axis=1), -1.0, 1.0)
    return {"count": count, "area": area.astype(np.float64),
            "centre": centre.reshape(-1, 3).astype(np.float64), "rgb": rgb, "alpha": alpha,
            "body": body, "fa": fa, "fb": fb, "weight": length[sorted_edge[first]],
            "angle": np.degrees(np.arccos(cosine)), "normal": normal}


def subset_table(table, keep):
    """The face table of the faces at indices `keep` only; shared edges with both faces kept stay."""
    import numpy as np
    new = np.full(table["count"], -1, dtype=np.int64)
    new[keep] = np.arange(len(keep))
    inside = (new[table["fa"]] >= 0) & (new[table["fb"]] >= 0)
    out = {"count": len(keep), "fa": new[table["fa"][inside]], "fb": new[table["fb"][inside]]}
    for key in ("weight", "angle"):
        out[key] = table[key][inside]
    for key in ("area", "centre", "rgb", "alpha", "body", "height"):
        if key in table:
            out[key] = table[key][keep]
    return out


def linear_to_lab(rgb):
    """CIE Lab (D65) of linear sRGB colors, shape (n, 3); no gamma step."""
    import numpy as np
    matrix = np.array([[0.4124564, 0.3575761, 0.1804375],
                       [0.2126729, 0.7151522, 0.0721750],
                       [0.0193339, 0.1191920, 0.9503041]])
    xyz = np.clip(rgb, 0.0, None) @ matrix.T / np.array([0.95047, 1.0, 1.08883])
    delta = 6.0 / 29.0
    f = np.where(xyz > delta ** 3, np.cbrt(xyz), xyz / (3 * delta ** 2) + 4.0 / 29.0)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], axis=1)


def nearest(points, centres):
    import numpy as np
    dist = ((points[:, None, :] - centres[None, :, :]) ** 2).sum(axis=2)
    return dist.argmin(axis=1)


def kmeans(points, k, rng, rounds=40):
    """Lloyd's k-means with k-means++ seeding; returns the centres (at most k, fewer if the data has
    fewer distinct colors)."""
    import numpy as np
    k = max(1, min(k, len(points)))
    centres = [points[rng.integers(len(points))]]
    spread = ((points - centres[0]) ** 2).sum(axis=1)
    while len(centres) < k and spread.sum() > 1.0e-9:
        pick = rng.choice(len(points), p=spread / spread.sum())
        centres.append(points[pick])
        spread = np.minimum(spread, ((points - points[pick]) ** 2).sum(axis=1))
    centres = np.array(centres)
    labels = None
    for _ in range(rounds):
        new = nearest(points, centres)
        if labels is not None and (new == labels).all():
            break
        labels = new
        for c in range(len(centres)):
            members = points[labels == c]
            if len(members):
                centres[c] = members.mean(axis=0)
    return centres


def majority_pass(labels, fa, fb, groups, only_unset=False):
    """One neighbour-majority pass. Faces with label -1 are ignored as neighbours. With `only_unset`
    just the faces at -1 change; otherwise a labelled face changes when another label holds strictly
    more of its neighbours than its own does. Returns the new labels and how many changed."""
    import numpy as np
    count = len(labels)
    la, lb = labels[fa], labels[fb]
    into_a = lb >= 0  # b's label counts for a
    into_b = la >= 0
    tally = np.bincount(np.concatenate([fa[into_a] * groups + lb[into_a],
                                        fb[into_b] * groups + la[into_b]]),
                        minlength=count * groups).reshape(count, groups)
    best = tally.argmax(axis=1)
    top = tally[np.arange(count), best]
    if only_unset:
        change = (labels < 0) & (top > 0)
    else:
        own = tally[np.arange(count), np.maximum(labels, 0)]
        change = (labels >= 0) & (top > own)
    out = labels.copy()
    out[change] = best[change]
    return out, int(change.sum())


def connected_regions(labels, fa, fb, apart=None):
    """Region id per face: faces joined by shared edges that carry the same label, from 0 in face order.
    A shared edge flagged in `apart` never joins."""
    same = labels[fa] == labels[fb]
    if apart is not None:
        same &= ~apart
    return join_regions(len(labels), fa, fb, same)


def join_regions(count, fa, fb, same):
    """Region id per face: faces joined across the shared edges where `same` holds, from 0 in face order."""
    import numpy as np
    parent = list(range(count))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in zip(fa[same].tolist(), fb[same].tolist()):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    roots = np.array([find(i) for i in range(count)])
    _, first, inverse = np.unique(roots, return_index=True, return_inverse=True)
    rank = np.argsort(np.argsort(first))
    return rank[inverse.reshape(-1)]


def merge_small(region, table, share_floor, by_color=True, weight=None, total=None):
    """Merge regions made only of uncolored faces, then regions under `share_floor` of the area, each
    into the neighbour sharing the longest border (the nearest centre when it has none). Without
    `by_color` (the body and shape signals) no region counts as uncolored. `weight` replaces the
    edge lengths when ranking borders; `total` replaces the surface area the floor is a share of."""
    import heapq
    import numpy as np
    area, centre = table["area"], table["centre"]
    total = total or float(area.sum()) or 1.0
    count = int(region.max()) + 1
    r_area = np.bincount(region, weights=area, minlength=count)
    painted = (table["alpha"] > 0) if by_color else np.ones(len(region), dtype=bool)
    r_colored = np.bincount(region, weights=painted.astype(np.float64), minlength=count)
    r_sum = np.stack([np.bincount(region, weights=area * centre[:, a], minlength=count)
                      for a in range(3)], axis=1)
    ra, rb = region[table["fa"]], region[table["fb"]]
    across = ra != rb
    lo, hi = np.minimum(ra[across], rb[across]), np.maximum(ra[across], rb[across])
    nbr = [dict() for _ in range(count)]
    if across.any():
        keys, inverse = np.unique(lo * count + hi, return_inverse=True)
        lengths = np.bincount(inverse.reshape(-1),
                              weights=(table["weight"] if weight is None else weight)[across])
        for key, length in zip(keys.tolist(), lengths.tolist()):
            a, b = divmod(key, count)
            nbr[a][b] = length
            nbr[b][a] = length
    alive = [True] * count
    colored = r_colored.tolist()
    sizes = r_area.tolist()
    sums = r_sum.tolist()
    parent = list(range(count))

    def key(r):
        return (0 if colored[r] == 0 else 1, sizes[r], r)

    heap = [key(r) for r in range(count)]
    heapq.heapify(heap)
    left = count
    while heap and left > 1:
        entry = heapq.heappop(heap)
        r = entry[2]
        if not alive[r] or key(r) != entry:
            continue
        if entry[0] == 1 and sizes[r] >= share_floor * total:
            break
        if nbr[r]:
            target = max(nbr[r].items(), key=lambda kv: (kv[1], -kv[0]))[0]
        else:
            pool = [s for s in range(count) if alive[s] and s != r and colored[s] > 0] or [
                s for s in range(count) if alive[s] and s != r]
            here = np.array(sums[r]) / max(sizes[r], 1e-12)
            target = min(pool, key=lambda s: (float(np.linalg.norm(np.array(sums[s]) / max(sizes[s], 1e-12)
                                                                   - here)), s))
        for s, length in nbr[r].items():
            if s == target:
                continue
            nbr[s].pop(r, None)
            nbr[s][target] = nbr[s].get(target, 0.0) + length
            nbr[target][s] = nbr[target].get(s, 0.0) + length
        nbr[target].pop(r, None)
        nbr[r] = {}
        sizes[target] += sizes[r]
        colored[target] += colored[r]
        sums[target] = [x + y for x, y in zip(sums[target], sums[r])]
        alive[r] = False
        parent[r] = target
        left -= 1
        heapq.heappush(heap, key(target))
    final = np.arange(count)
    for r in range(count):
        t = r
        while parent[t] != t:
            t = parent[t]
        final[r] = t
    merged = final[region]
    _, first, inverse = np.unique(merged, return_index=True, return_inverse=True)
    return np.argsort(np.argsort(first))[inverse.reshape(-1)]


def color_regions(table, colors, info):
    """Cluster the colored faces in Lab, smooth, fill the uncolored ones, split into islands."""
    import numpy as np
    colored = np.nonzero(table["alpha"] > 0)[0]
    if not len(colored):
        raise OpFailed("the mesh has no color to segment by")
    lab = linear_to_lab(table["rgb"][colored])
    rng = np.random.default_rng(SEED)
    limit = MAX_SAMPLES * 10
    if len(colored) > limit:
        fit = np.sort(rng.choice(len(colored), size=limit, replace=False))
    else:
        fit = np.arange(len(colored))
    info["sampled_faces"] = int(len(fit))
    centres = kmeans(lab[fit], colors, rng)
    labels = np.full(table["count"], -1, dtype=np.int64)
    labels[colored] = nearest(lab, centres)
    groups = len(centres)
    fa, fb = table["fa"], table["fb"]
    for _ in range(2):
        labels, _changed = majority_pass(labels, fa, fb, groups)
    while (labels < 0).any():
        labels, changed = majority_pass(labels, fa, fb, groups, only_unset=True)
        if not changed:
            break  # a part with no colored face at all: merge_small joins it to a colored region
    return connected_regions(labels, fa, fb, apart=table["angle"] > SHARP_EDGE)


def smoothed_copy(co, edges, rounds=20, factor=0.5):
    """Laplacian smoothing of vertex positions `co` over `edges`."""
    import numpy as np
    count = len(co)
    both_a = np.concatenate([edges[:, 0], edges[:, 1]])
    both_b = np.concatenate([edges[:, 1], edges[:, 0]])
    degree = np.maximum(np.bincount(both_a, minlength=count), 1)[:, None]
    co = co.copy()
    for _ in range(rounds):
        total = np.stack([np.bincount(both_a, weights=co[both_b, a], minlength=count)
                          for a in range(3)], axis=1)
        co += factor * (total / degree - co)
    return co


def face_heights(mesh):
    """Per-face height in mm above a Laplacian-smoothed copy of the mesh along the vertex normal: the
    lowest of the face's vertices, so a face is high only when every corner is. The median height is
    taken off, so the shrink every smoothing causes does not read as a bump."""
    import numpy as np
    count = len(mesh.vertices)
    co = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    normal = np.empty(count * 3, dtype=np.float32)
    mesh.vertex_normals.foreach_get("vector", normal)
    normal = normal.reshape(-1, 3).astype(np.float64)
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
    mesh.edges.foreach_get("vertices", edges)
    soft = smoothed_copy(co, edges.reshape(-1, 2), SMOOTH_ROUNDS, SMOOTH_FACTOR)
    rise = ((co - soft) * normal).sum(axis=1)
    rise -= np.median(rise)
    vert_of_loop = np.empty(len(mesh.loops), dtype=np.int64)
    mesh.loops.foreach_get("vertex_index", vert_of_loop)
    start = np.empty(len(mesh.polygons), dtype=np.int64)
    mesh.polygons.foreach_get("loop_start", start)
    return np.minimum.reduceat(rise[vert_of_loop], start)


def shape_regions(table, angle, bump_mm):
    """Smooth patches (faces across an edge under `angle` degrees), with the faces that stand over
    `bump_mm` above the smoothed copy kept apart as bumps, each connected bump one region."""
    bump = table["height"] >= bump_mm
    fa, fb = table["fa"], table["fb"]
    join = (bump[fa] & bump[fb]) | ((table["angle"] < angle) & (bump[fa] == bump[fb]))
    return join_regions(table["count"], fa, fb, join)


def body_regions(table):
    import numpy as np
    _, regions = np.unique(table["body"], return_inverse=True)
    return regions.reshape(-1)


def region_report(ids, table, signal):
    """One entry per distinct region id in `ids` (an id per face), in id order."""
    import numpy as np
    uniq, region = np.unique(ids, return_inverse=True)
    region = region.reshape(-1)
    count = len(uniq)
    area, centre = table["area"], table["centre"]
    total = float(area.sum()) or 1.0
    r_area = np.bincount(region, weights=area, minlength=count)
    r_faces = np.bincount(region, minlength=count)
    cen = np.stack([np.bincount(region, weights=area * centre[:, a], minlength=count)
                    for a in range(3)], axis=1) / np.maximum(r_area, 1e-12)[:, None]
    paint = np.where(table["alpha"] > 0, area, 0.0)
    r_paint = np.bincount(region, weights=paint, minlength=count)
    rgb = np.stack([np.bincount(region, weights=paint * table["rgb"][:, a], minlength=count)
                    for a in range(3)], axis=1) / np.maximum(r_paint, 1e-12)[:, None]
    out = []
    for r in range(count):
        out.append({"id": int(uniq[r]), "faces": int(r_faces[r]), "area_mm2": round(float(r_area[r]), 4),
                    "share": round(float(r_area[r]) / total, 6),
                    "centroid": [round(float(v), 4) for v in cen[r]],
                    "mean_rgb": ([round(float(v), 4) for v in rgb[r]] if r_paint[r] > 0 else None),
                    "signal": signal})
    return out


def op_segment(p):
    import numpy as np
    prm = p["params"]
    signal = prm.get("signal", "auto")
    share_floor = float(prm.get("merge_share", 0.002))
    colors = prm.get("colors")
    only = prm.get("region")
    obj = get_model(p)
    mesh = obj.data
    if not len(mesh.polygons):
        raise OpFailed("the mesh has no faces")
    table = face_table(mesh)
    total = float(table["area"].sum()) or 1.0
    old = None
    work = table
    if only is not None:
        attr = mesh.attributes.get(REGION)
        if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
            raise OpFailed("the mesh has no fab_region; run segment first")
        old = np.empty(table["count"], dtype=np.int64)
        attr.data.foreach_get("value", old)
        keep = np.nonzero(old == only)[0]
        if not len(keep):
            raise OpFailed(f"no region {only}")
        work = subset_table(table, keep)
    bodies = np.unique(work["body"])
    body_area = {int(b): float(work["area"][work["body"] == b].sum()) for b in bodies}
    work_total = float(work["area"].sum()) or 1.0
    big_bodies = [b for b, a in body_area.items() if a / work_total > share_floor]
    colored_share = float((work["alpha"] > 0).mean())
    if signal == "auto":
        if len(big_bodies) >= 2:
            signal = "body"
        elif colored_share > 0.5 and (colors is not None or only is None):
            signal = "color"
        else:
            signal = "shape"
    info = {"sampled_faces": 0}
    weight = None
    if signal == "shape":
        heights = face_heights(mesh)
        work["height"] = heights if only is None else heights[keep]
        region = shape_regions(work, float(prm.get("angle", 7.0)), float(prm.get("bump_mm", 0.6)))
        weight = work["weight"] * (work["angle"] + 1.0)  # a small region joins across the sharper crease
    elif signal == "body":
        if len(bodies) < 2:
            raise OpFailed("the mesh has one body; try --signal color")
        region = body_regions(work)
    else:
        if colors is None:
            raise OpFailed("--colors is required when the signal is color")
        region = color_regions(work, int(colors), info)
    region = merge_small(region, work, share_floor, by_color=signal == "color", weight=weight,
                         total=total)
    if only is None:
        ids = (region + 1).astype(np.int32)
    else:
        ids = old.astype(np.int32)
        ids[keep] = (region + int(old.max()) + 1).astype(np.int32)
    if REGION in mesh.attributes:
        mesh.attributes.remove(mesh.attributes[REGION])
    attr = mesh.attributes.new(REGION, "INT", "FACE")
    attr.data.foreach_set("value", ids)
    mesh.update()
    save_blend(p["outputs"]["blend"])
    listing = region_report(ids, table, signal)
    result = metrics(obj)
    result.update({"signal": signal, "regions": len(listing), "sampled_faces": info["sampled_faces"],
                   "region_list": listing})
    return {"metrics": result}


REGION_VIEWS = {  # name -> (camera euler in radians, direction the camera looks)
    "front": ((math.pi / 2, 0, 0), (0, 1, 0)),
    "back": ((math.pi / 2, 0, math.pi), (0, -1, 0)),
    "left": ((math.pi / 2, 0, -math.pi / 2), (1, 0, 0)),
    "right": ((math.pi / 2, 0, math.pi / 2), (-1, 0, 0)),
    "top": ((0, 0, 0), (0, 0, -1)),
    "underside": ((math.pi, 0, 0), (0, 0, 1)),
}
# name -> camera euler: from each corner, looking down at 40 degrees. The straight views miss a border
# that a rim hides from the side and an overhang hides from above.
CORNER_VIEWS = {
    f"high-{name}": (math.radians(50), 0, math.radians(turn))
    for name, turn in (("front-left", -45), ("front-right", 45), ("back-left", -135), ("back-right", 135))
}
FEATURE_VIEWS = {**{name: euler for name, (euler, _) in REGION_VIEWS.items()}, **CORNER_VIEWS}
REGION_PALETTE = (  # 20 fixed colors, picked apart by hue and lightness; none is near white or black
    (0.89, 0.10, 0.11), (0.22, 0.49, 0.72), (0.30, 0.69, 0.29), (1.00, 0.50, 0.00),
    (0.60, 0.31, 0.64), (0.95, 0.85, 0.15), (0.65, 0.34, 0.16), (0.97, 0.51, 0.75),
    (0.00, 0.75, 0.75), (0.55, 0.55, 0.00), (0.40, 0.00, 0.20), (0.00, 0.30, 0.45),
    (0.75, 0.55, 0.85), (0.50, 0.80, 0.40), (0.95, 0.70, 0.60), (0.35, 0.35, 0.80),
    (0.80, 0.25, 0.50), (0.15, 0.55, 0.40), (0.60, 0.60, 0.60), (0.85, 0.45, 0.25),
)
REGION = "fab_region"
SLOT = "fab_slot"
CLOSEUP_SHARE = 0.02
CLOSEUPS_MAX = 8
LABEL_FACING = 0.2  # a label is drawn only on a face turned at least this much toward the camera


def flat_material(name, rgb):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1.0)
    return mat


def label_pair(text, size, materials):
    """Two text objects for one label: black text over a slightly larger white copy (the outline)."""
    objs = []
    for tag, offset, extrude, mat in (("outline", size * 0.12, 0.1, materials[1]),
                                      ("text", 0.0, 0.3, materials[0])):
        curve = bpy.data.curves.new(f"fab_label_{tag}", "FONT")
        curve.body = text
        curve.size = size
        curve.offset = offset
        curve.extrude = extrude
        curve.align_x = "CENTER"
        curve.align_y = "CENTER"
        curve.materials.append(mat)
        obj = bpy.data.objects.new(f"fab_label_{tag}", curve)
        obj.show_in_front = True
        bpy.context.scene.collection.objects.link(obj)
        objs.append(obj)
    return objs


def region_stats(obj, ids):
    """Per region id: area, area-weighted centroid and normal, most central face, bounding radius."""
    import numpy as np
    mesh = obj.data
    count = len(mesh.polygons)
    area = np.empty(count, dtype=np.float64)
    mesh.polygons.foreach_get("area", area)
    centre = np.empty(count * 3, dtype=np.float64)
    mesh.polygons.foreach_get("center", centre)
    centre = centre.reshape(-1, 3)
    normal = np.empty(count * 3, dtype=np.float64)
    mesh.polygons.foreach_get("normal", normal)
    normal = normal.reshape(-1, 3)
    stats = {}
    for rid in np.unique(ids):
        faces = np.nonzero(ids == rid)[0]
        w = area[faces]
        mid = (centre[faces] * w[:, None]).sum(axis=0) / max(w.sum(), 1e-12)
        nrm = (normal[faces] * w[:, None]).sum(axis=0)
        length = np.linalg.norm(nrm)
        dist = np.linalg.norm(centre[faces] - mid, axis=1)
        best = int(faces[int(np.argmin(dist))])
        stats[int(rid)] = {"faces": faces, "area": float(w.sum()), "centroid": mid,
                           "normal": nrm / length if length > 1e-9 else normal[best],
                           "face": best, "radius": float(dist.max()) if len(dist) else 0.0}
    return stats, centre, normal


def op_region_preview(p):
    import numpy as np
    obj = get_model(p)
    mesh = obj.data
    attr = mesh.attributes.get(REGION)
    if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
        raise OpFailed("the mesh has no fab_region; run segment first")
    if not len(mesh.polygons):
        raise OpFailed("the mesh has no faces")
    ids = np.empty(len(mesh.polygons), dtype=np.int32)
    attr.data.foreach_get("value", ids)
    slots = None
    sattr = mesh.attributes.get(SLOT)
    if sattr is not None and sattr.domain == "FACE" and sattr.data_type == "INT":
        slots = np.empty(len(mesh.polygons), dtype=np.int32)
        sattr.data.foreach_get("value", slots)
    stats, centre, normal = region_stats(obj, ids)
    total = sum(s["area"] for s in stats.values()) or 1.0
    # a flat color per region: its slot's color when the mesh is painted, else by region id
    pal, keys = {}, {}
    for rid, s in stats.items():
        key = rid
        if slots is not None:
            found = slots[s["faces"]]
            found = found[found > 0]
            if len(found):
                key = int(np.bincount(found).argmax())
        pal[rid] = REGION_PALETTE[(key - 1) % len(REGION_PALETTE)]
        keys[str(rid)] = key
    mats = {}
    mesh.materials.clear()
    index = np.zeros(len(mesh.polygons), dtype=np.int32)
    for rid in sorted(stats):
        rgb = pal[rid]
        if rgb not in mats:
            mats[rgb] = len(mesh.materials)
            mesh.materials.append(flat_material(f"fab_region_{len(mats)}", rgb))
        index[stats[rid]["faces"]] = mats[rgb]
    mesh.polygons.foreach_set("material_index", index)
    mesh.update()
    label_mats = (flat_material("fab_label_black", (0.0, 0.0, 0.0)),
                  flat_material("fab_label_white", (1.0, 1.0, 1.0)))
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_file_extension = False
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "Standard"
    shading = scene.display.shading
    shading.light = "FLAT"
    shading.color_type = "MATERIAL"
    shading.show_object_outline = False
    if scene.world is None:
        scene.world = bpy.data.worlds.new("fab_world")
    scene.world.color = (0.85, 0.85, 0.87)
    corners = [Vector(c) for c in obj.bound_box]
    lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    centre_all = (lo + hi) / 2
    radius = (hi - lo).length / 2 or 1.0
    cam_data = bpy.data.cameras.new("fab_camera")
    cam_data.type = "ORTHO"
    cam_data.clip_start = 0.1
    cam_data.clip_end = radius * 10 + 100
    cam = bpy.data.objects.new("fab_camera", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    reach = radius * 3 + 10

    def shoot(path, euler, look, target, extent_of, window=None):
        """Render from `target - look * reach`; return the ids of the regions whose label was drawn."""
        cam.rotation_euler = euler
        direction = Vector(look)
        cam.location = target - direction * reach
        bpy.context.view_layer.update()
        rot = cam.matrix_world.to_3x3()
        right, up = rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0))
        cam_data.ortho_scale = extent_of(right, up)
        size = cam_data.ortho_scale * 0.05
        drawn, made = [], []
        for rid, s in sorted(stats.items()):
            face = s["face"]
            spot = Vector(centre[face])
            facing = -Vector(normal[face]).dot(direction)
            offset = spot - target
            # an edge-on label cannot be read, so it is not drawn
            if facing < LABEL_FACING:
                continue
            # a label off the frame is not in the picture, so it is not counted as visible
            if max(abs(offset.dot(right)), abs(offset.dot(up))) > cam_data.ortho_scale * 0.48:
                continue
            start = spot - direction * reach
            hit, _, _, hit_face = obj.ray_cast(start, direction)
            if not hit or hit_face != face:
                continue
            for text in label_pair(str(rid), size, label_mats):
                text.rotation_euler = cam.rotation_euler
                text.location = spot + Vector(normal[face]) * 1.0
                made.append(text)
            drawn.append(rid)
        bpy.context.view_layer.update()
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        for text in made:
            curve = text.data
            bpy.data.objects.remove(text, do_unlink=True)
            bpy.data.curves.remove(curve)
        return sorted(drawn)

    def whole(right, up):
        width = max(abs((c - centre_all).dot(right)) for c in corners) * 2
        height = max(abs((c - centre_all).dot(up)) for c in corners) * 2
        return max(width, height, 1.0) * 1.15

    visible = {}
    for name, (euler, look) in REGION_VIEWS.items():
        visible[name] = shoot(p["outputs"][name], euler, look, centre_all, whole)
    small = sorted((s["area"], rid) for rid, s in stats.items() if s["area"] / total < CLOSEUP_SHARE)
    closeups = {}
    for rank, (_, rid) in enumerate(small[:CLOSEUPS_MAX], 1):
        s = stats[rid]
        look_dir = -Vector(s["normal"])
        helper = Vector((0, 0, 1)) if abs(look_dir.z) < 0.95 else Vector((0, 1, 0))
        # camera -Z looks along look_dir; its up axis is the world axis `helper` projected
        z_axis = -look_dir
        x_axis = helper.cross(z_axis).normalized()
        y_axis = z_axis.cross(x_axis)
        euler = Matrix((x_axis, y_axis, z_axis)).transposed().to_euler()
        span = max(s["radius"] * 2, 1.0) * 3.0
        closeups[str(rank)] = rid
        shoot(p["outputs"][f"closeup-{rank}"], euler, tuple(look_dir), Vector(s["centroid"]),
              lambda right, up, span=span: span)
    result = metrics(obj)
    result.update({"regions": len(stats), "visible": {k: [int(i) for i in v] for k, v in visible.items()},
                   "closeups": closeups, "color_by": "slot" if slots is not None else "region",
                   "region_color_key": keys})
    return {"metrics": result}


FRAME = 1500  # pixels, both ways, of every feature view
CLOSEUP_MARGIN = 1.3  # a close-up spans this many times its box's longer side


def mesh_digest(mesh):
    """sha256 of the vertex positions, then the loop vertex indices, then the loop starts."""
    import numpy as np
    digest = hashlib.sha256()
    for items, name, width, kind in ((mesh.vertices, "co", 3, np.float32),
                                     (mesh.loops, "vertex_index", 1, np.int32),
                                     (mesh.polygons, "loop_start", 1, np.int32)):
        buf = np.empty(len(items) * width, dtype=kind)
        items.foreach_get(name, buf)
        digest.update(buf.tobytes())
    return digest.hexdigest()


def view_camera(euler, target, scale):
    """An orthographic view: `scale` mm across a FRAME x FRAME picture centred on `target`."""
    rot = Euler(euler).to_matrix()
    return {"target": list(target), "right": list(rot @ Vector((1, 0, 0))),
            "up": list(rot @ Vector((0, 1, 0))), "look": list(rot @ Vector((0, 0, -1))),
            "scale": scale, "size": FRAME}


def box_extent(euler, size):
    """How far a box of `size` reaches across the picture of a view, the larger of both ways."""
    rot = Euler(euler).to_matrix()
    return max(sum(abs(axis[i]) * size[i] for i in range(3))
               for axis in (rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0))))


def box_camera(wide, box):
    """The camera that looks along `wide`'s direction at `box`, a pixel box of its picture."""
    x0, y0, x1, y1 = box
    across = wide["scale"] / FRAME  # mm per pixel
    target = (Vector(wide["target"]) + Vector(wide["right"]) * (((x0 + x1) / 2 - FRAME / 2) * across)
              - Vector(wide["up"]) * (((y0 + y1) / 2 - FRAME / 2) * across))
    return {**wide, "target": list(target), "scale": max(x1 - x0, y1 - y0) * across * CLOSEUP_MARGIN}


COLOR_WORDS = {  # the last word of a color name -> the color a painted render shows it in
    "red": (0.75, 0.02, 0.02), "white": (0.9, 0.9, 0.9), "green": (0.03, 0.45, 0.06),
    "yellow": (0.9, 0.7, 0.02), "black": (0.01, 0.01, 0.01), "blue": (0.02, 0.12, 0.7),
    "orange": (0.9, 0.25, 0.01), "purple": (0.2, 0.03, 0.4), "pink": (0.9, 0.3, 0.45),
    "brown": (0.15, 0.06, 0.02), "gray": (0.22, 0.22, 0.22), "grey": (0.22, 0.22, 0.22),
    "silver": (0.55, 0.56, 0.6), "gold": (0.7, 0.45, 0.05), "beige": (0.7, 0.58, 0.36),
    "tan": (0.45, 0.27, 0.12), "cyan": (0.02, 0.65, 0.75), "teal": (0.01, 0.22, 0.22),
}
UNSURE_TINT = (1.0, 0.0, 1.0)  # magenta, mixed half and half into a face the views disagree on


def slot_rgb(name, n):
    """The color a render shows for slot `n`, named `name`."""
    words = name.split()
    return COLOR_WORDS.get(words[-1].lower() if words else "", REGION_PALETTE[n - 1])


def show_paint(mesh, mark_unsure):
    """Give each face a flat material of its slot's color, tinted where unsure when asked."""
    import numpy as np
    colors = [str(c) for c in mesh.get("fab_colors", ())]
    found = []
    for name in (SLOT, "fab_unsure"):
        attr = mesh.attributes.get(name)
        if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
            raise OpFailed("the .blend holds no feature painting; run paint-features again")
        values = np.empty(len(mesh.polygons), dtype=np.int32)
        attr.data.foreach_get("value", values)
        found.append(values)
    slots, doubt = found
    if not colors or int(slots.min()) < 1 or int(slots.max()) > len(colors):
        raise OpFailed("a face has no color slot; run paint-features again")
    mesh.materials.clear()
    for n, name in enumerate(colors, 1):
        rgb = slot_rgb(name, n)
        mesh.materials.append(flat_material(f"fab_shown_{n}", rgb))
        mesh.materials.append(flat_material(f"fab_unsure_{n}",
                                            tuple((a + b) / 2 for a, b in zip(rgb, UNSURE_TINT))))
    index = (slots - 1) * 2 + (doubt > 0 if mark_unsure else 0)
    mesh.polygons.foreach_set("material_index", index.astype(np.int32))
    mesh.update()


def op_feature_views(p):
    """Render the wide views, or close-ups of them; "painted" renders a painting from its cameras."""
    obj = get_model(p)
    mesh = obj.data
    if not len(mesh.polygons):
        raise OpFailed("the mesh has no faces")
    painted = p["params"].get("painted")
    digest = mesh_digest(mesh)
    wanted = p["params"].get("closeups")
    if wanted and p["params"]["mesh"] != digest:
        raise OpFailed("the mesh changed after these views; run feature-views again")
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = FRAME
    scene.render.resolution_y = FRAME
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_file_extension = False
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "Standard"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.show_cavity = True
    shading.cavity_type = "BOTH"
    colors = mesh.color_attributes.get(COLOR)
    if painted:
        show_paint(mesh, p["params"]["mark_unsure"])
        shading.color_type = "MATERIAL"
        shading.show_specular_highlight = False  # a glint would read as another color
    elif colors is not None and float((face_table(mesh)["alpha"] > 0).mean()) > 0.5:
        mesh.color_attributes.active_color = colors
        shading.color_type = "VERTEX"
    else:
        shading.color_type = "SINGLE"
        shading.single_color = (0.7, 0.7, 0.7)
    if scene.world is None:
        scene.world = bpy.data.worlds.new("fab_world")
    scene.world.color = (0.85, 0.85, 0.87)
    corners = [Vector(c) for c in obj.bound_box]
    lo = Vector([min(c[i] for c in corners) for i in range(3)])
    hi = Vector([max(c[i] for c in corners) for i in range(3)])
    centre = (lo + hi) / 2
    radius = (hi - lo).length / 2 or 1.0
    cam_data = bpy.data.cameras.new("fab_camera")
    cam_data.type = "ORTHO"
    cam_data.clip_start = 0.1
    cam_data.clip_end = radius * 10 + 100
    cam = bpy.data.objects.new("fab_camera", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    if painted:
        cameras = p["params"]["views"]
    elif wanted:
        given = p["params"]["views"]
        cameras = {name: {**box_camera(given[item["view"]], item["box"]), "of": item["view"]}
                   for name, item in wanted.items()}
    else:  # one scale for the straight views, so a length reads the same in each of them
        scale = max(*(hi - lo), 1.0) * 1.15
        cameras = {name: view_camera(euler, centre, max(scale, box_extent(euler, hi - lo) * 1.05)
                                     if name in CORNER_VIEWS else scale)
                   for name, euler in FEATURE_VIEWS.items()}
    for name, camera in cameras.items():
        cam.rotation_euler = FEATURE_VIEWS[camera.get("of", name)]
        cam.location = Vector(camera["target"]) - Vector(camera["look"]) * (radius * 3 + 10)
        cam_data.ortho_scale = camera["scale"]
        bpy.context.view_layer.update()
        scene.render.filepath = p["outputs"][f"painted-{name}" if painted else name]
        bpy.ops.render.render(write_still=True)
    result = metrics(obj)
    if not painted:
        result.update({"mesh": digest, "views": cameras})
    return {"metrics": result}


TEXTURE_TRUST = 35.0  # Lab distance: a texture sample must be this near a color the face already had
PARENT = "fab_par"
ORIGIN = "fab_orig"


def region_means(table, ids):
    """Per region id, the Lab of its area- and alpha-weighted mean fab_color; None when it has none."""
    import numpy as np
    weight = table["area"] * table["alpha"]
    means = {}
    for rid in np.unique(ids):
        pick = ids == rid
        total = float(weight[pick].sum())
        if total <= 0:
            means[int(rid)] = None
            continue
        rgb = (table["rgb"][pick] * weight[pick][:, None]).sum(axis=0) / total
        means[int(rid)] = linear_to_lab(rgb[None, :])[0]
    return means


def corner_colors(mesh):
    """(corner colors as an array, loop_start, loop_total) of the original faces, or None."""
    import numpy as np
    attr = mesh.attributes.get(COLOR)
    if attr is None or attr.domain != "CORNER" or len(attr.data) != len(mesh.loops):
        return None
    buf = np.empty(len(mesh.loops) * 4, dtype=np.float32)
    attr.data.foreach_get("color", buf)
    start = np.empty(len(mesh.polygons), dtype=np.int64)
    total = np.empty(len(mesh.polygons), dtype=np.int64)
    mesh.polygons.foreach_get("loop_start", start)
    mesh.polygons.foreach_get("loop_total", total)
    return buf.reshape(-1, 4).astype(np.float64), start, total


def refine_borders(bm, slot_of, means, corners, passes, pixels):
    """Subdivide the faces along each border between slots and move the border to the color line.

    Each new face takes the region, among those around its parent, whose mean color is nearest to
    the texture at its centre (when the sample matches a color the original face had, else the
    interpolated fab_color); a face with no color keeps its parent's region. A face never takes a
    region no neighbour of its parent has. Returns the number of faces added.
    """
    import numpy as np
    region_l = bm.faces.layers.int[REGION]
    slot_l = bm.faces.layers.int[SLOT]
    orig_l = bm.faces.layers.int[ORIGIN]
    par_l = bm.faces.layers.int[PARENT]
    uv_l = bm.loops.layers.uv.get(UV) if pixels is not None else None
    color_l = bm.loops.layers.float_color.get(COLOR)
    start_count = len(bm.faces)
    cache = {}

    def original_labs(index):
        if index not in cache:
            cache[index] = np.empty((0, 3))
            if corners is not None:
                rgba, start, total = corners
                have = rgba[start[index]:start[index] + total[index]]
                have = have[have[:, 3] > 0]
                if len(have):
                    cache[index] = linear_to_lab(have[:, :3])
        return cache[index]

    for _ in range(passes):
        border = {}
        for edge in bm.edges:
            seen = edge.link_faces
            if len(seen) == 2 and seen[0][slot_l] != seen[1][slot_l]:
                border[seen[0]] = None
                border[seen[1]] = None
        if not border:
            break
        parents = list(border)
        around = []
        for k, face in enumerate(parents):
            face[par_l] = k + 1
            around.append((face[region_l], sorted({g[region_l] for v in face.verts for g in v.link_faces})))
        edges = list({e for face in parents for e in face.edges})
        bmesh.ops.subdivide_edges(bm, edges=edges, cuts=1, use_grid_fill=True)
        kids = [f for f in bm.faces if f[par_l] > 0]
        sampled = np.full((len(kids), 3), np.nan)
        if uv_l is not None:
            height, width = pixels.shape[:2]
            centre = np.array([np.mean([l[uv_l].uv[:] for l in f.loops], axis=0) for f in kids])
            xs = np.minimum((np.mod(centre[:, 0], 1.0) * width).astype(np.int64), width - 1)
            ys = np.minimum((np.mod(centre[:, 1], 1.0) * height).astype(np.int64), height - 1)
            pick = pixels[ys, xs]
            labs = linear_to_lab(pick[:, :3].astype(np.float64))
            for n, face in enumerate(kids):
                near = original_labs(face[orig_l])
                if pick[n, 3] > 0.5 and len(near) and np.linalg.norm(near - labs[n], axis=1).min() <= TEXTURE_TRUST:
                    sampled[n] = labs[n]
        for n, face in enumerate(kids):
            parent_region, choices = around[face[par_l] - 1]
            lab = sampled[n]
            if np.isnan(lab[0]) and color_l is not None:
                rgba = np.array([l[color_l][:] for l in face.loops], dtype=np.float64)
                rgba = rgba[rgba[:, 3] > 0]
                if len(rgba):
                    lab = linear_to_lab(rgba[:, :3].mean(axis=0)[None, :])[0]
            best, best_dist = parent_region, None
            if not np.isnan(lab[0]):
                for rid in choices:
                    mean = means.get(rid)
                    if mean is None:
                        continue
                    dist = float(np.linalg.norm(mean - lab))
                    if best_dist is None or dist < best_dist:
                        best, best_dist = rid, dist
            face[region_l] = best
            face[slot_l] = slot_of[best]
            face[par_l] = 0
    return len(bm.faces) - start_count


def op_paint(p):
    """Give every face a slot from the labelled regions, then refine the borders between slots."""
    import numpy as np
    prm = p["params"]
    colors = [str(c) for c in prm["colors"]]
    slot_of = {int(k): int(v) for k, v in prm["slots"].items()}
    passes = int(prm["border_passes"])
    obj = get_model(p)
    mesh = obj.data
    attr = mesh.attributes.get(REGION)
    if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
        raise OpFailed("the mesh has no fab_region; run segment again")
    if not len(mesh.polygons):
        raise OpFailed("the mesh has no faces")
    ids = np.empty(len(mesh.polygons), dtype=np.int32)
    attr.data.foreach_get("value", ids)
    if int(ids.min()) < 1:
        raise OpFailed("a face has no region; run segment again")
    if set(np.unique(ids).tolist()) != set(slot_of):
        raise OpFailed("the labels do not match the regions in this file; run segment again")
    table = face_table(mesh)
    means = region_means(table, ids)
    corners = corner_colors(mesh)
    img = bpy.data.images.get(TEXTURE)
    pixels = image_pixels(img, new_color_state()) if img is not None and mesh.uv_layers.get(UV) else None
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        region_l = bm.faces.layers.int[REGION]
        slot_l = bm.faces.layers.int.get(SLOT) or bm.faces.layers.int.new(SLOT)
        orig_l = bm.faces.layers.int.new(ORIGIN)
        par_l = bm.faces.layers.int.new(PARENT)
        for face in bm.faces:
            face[slot_l] = slot_of[face[region_l]]
            face[orig_l] = face.index
        before = len(bm.faces)
        refine_borders(bm, slot_of, means, corners, passes, pixels)
        for face in bm.faces:
            face[slot_l] = slot_of[face[region_l]]
        bm.faces.layers.int.remove(orig_l)
        bm.faces.layers.int.remove(par_l)
        faces_after = len(bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.materials.clear()
    for n in range(1, len(colors) + 1):
        mesh.materials.append(flat_material(f"fab_slot_{n}", REGION_PALETTE[(n - 1) % len(REGION_PALETTE)]))
    slots = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.attributes[SLOT].data.foreach_get("value", slots)
    mesh.polygons.foreach_set("material_index", (slots - 1).astype(np.int32))
    mesh["fab_colors"] = colors
    mesh.update()
    save_blend(p["outputs"]["blend"])
    result = metrics(obj)
    result.update({"regions": len(slot_of), "border_passes": passes, "faces_before": before,
                   "faces_after": faces_after,
                   "slots": {str(n): int((slots == n).sum()) for n in range(1, len(colors) + 1)}})
    return {"metrics": result}


CUT_EDGE_MM = 0.4  # a face an outline crosses is subdivided until no edge is longer
CUT_ADDED_MAX = 2_000_000


def cast_depth(tree, camera, reach, cells):
    """A cells x cells grid of distances along the view from the camera's target plane to the mesh,
    -inf where the ray misses; row 0 is the top of the picture."""
    import numpy as np
    target, right, up, look = (np.array(camera[k], dtype=np.float64)
                               for k in ("target", "right", "up", "look"))
    across = ((np.arange(cells) + 0.5) / cells - 0.5) * camera["scale"]
    origins = (target - look * reach + across[None, :, None] * right
               - across[:, None, None] * up).reshape(-1, 3)
    direction, cast = Vector(look), tree.ray_cast
    hits = (cast(origin, direction)[3] for origin in origins.tolist())
    grid = np.fromiter((-math.inf if d is None else d - reach for d in hits), np.float64, len(origins))
    return grid.reshape(cells, cells)


def triangle_arrays(mesh):
    """The corners (n x 3 x 3), centres and normals of a mesh of triangles."""
    import numpy as np
    count = len(mesh.polygons)
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    corner = np.empty(count * 3, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corner)
    out = [co.reshape(-1, 3).astype(np.float64)[corner.reshape(-1, 3)]]
    for name in ("center", "normal"):
        buf = np.empty(count * 3, dtype=np.float32)
        mesh.polygons.foreach_get(name, buf)
        out.append(buf.reshape(-1, 3).astype(np.float64))
    return out


def triangulate_ngons(bm):
    ngons = [f for f in bm.faces if len(f.verts) > 3]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons)


def cut_borders(mesh, views, depth, features, painter):
    """Subdivide the seen faces that an outline edge crosses until their edges are CUT_EDGE_MM or
    shorter; return the number of faces added. The surface does not move, so `depth` still holds."""
    import numpy as np
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        before = len(bm.faces)
        triangulate_ngons(bm)
        while True:
            bm.to_mesh(mesh)
            mesh.update()
            tri, centre, normal = triangle_arrays(mesh)
            long = np.nonzero((np.linalg.norm(tri - np.roll(tri, 1, axis=1), axis=2)
                               > CUT_EDGE_MM).any(axis=1))[0]
            marked = long[painter.crossed(tri[long], centre[long], normal[long], views, depth,
                                          features)]
            if not len(marked):
                break
            bm.faces.ensure_lookup_table()
            edges = list(dict.fromkeys(e for i in marked.tolist() for e in bm.faces[i].edges
                                       if e.calc_length() > CUT_EDGE_MM))
            if not edges:
                break
            bmesh.ops.subdivide_edges(bm, edges=edges, cuts=1, use_grid_fill=True,
                                      use_single_edge=True)  # else a fan of flat triangles
            triangulate_ngons(bm)
            if len(bm.faces) - before > CUT_ADDED_MAX:
                raise OpFailed(f"cutting the borders would add over {CUT_ADDED_MAX} faces")
        return len(bm.faces) - before
    finally:
        bm.free()


def set_face_ints(mesh, name, values):
    import numpy as np
    old = mesh.attributes.get(name)
    if old is not None:
        mesh.attributes.remove(old)
    mesh.attributes.new(name, "INT", "FACE").data.foreach_set("value", values.astype(np.int32))


def op_paint_features(p):
    """Give every face the feature that the outlines, seen from their views, vote for."""
    import numpy as np
    sys.path.append(str(Path(__file__).resolve().parent))  # never insert(0)
    import feature_paint
    given = json.loads(Path(p["params"]["payload"]).read_text())
    views, answer = given["views"], given["answer"]
    features, colors = answer["features"], answer["colors"]
    obj = get_model(p)
    mesh = obj.data
    if not len(mesh.polygons):
        raise OpFailed("the mesh has no faces")
    if mesh_digest(mesh) != given["mesh"]:
        raise OpFailed("the mesh changed after these views; run feature-views again")
    corners = [Vector(c) for c in obj.bound_box]
    reach = max((a - b).length for a in corners for b in corners) * 3 + 10
    bm = bmesh.new()
    bm.from_mesh(mesh)
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    depth = {name: cast_depth(tree, camera, reach, feature_paint.CELLS)
             for name, camera in views.items()}
    added = cut_borders(mesh, views, depth, features, feature_paint)
    table = face_table(mesh)
    seen, share, support, near = feature_paint.vote(table, views, depth, features)
    doubt = feature_paint.unsure(seen, share, table)
    label = feature_paint.clean(seen, table, features, support, near)
    area = table["area"]
    unseen_share = float(area[seen < 0].sum() / max(area.sum(), 1e-12))
    slot_of = np.array([colors.index(f["color"]) + 1 for f in features])
    slots = slot_of[label]
    set_face_ints(mesh, REGION, label + 1)
    set_face_ints(mesh, SLOT, slots)
    set_face_ints(mesh, "fab_unsure", doubt)
    mesh.materials.clear()
    for n in range(1, len(colors) + 1):
        mesh.materials.append(flat_material(f"fab_slot_{n}", REGION_PALETTE[(n - 1) % len(REGION_PALETTE)]))
    mesh.polygons.foreach_set("material_index", (slots - 1).astype(np.int32))
    mesh["fab_colors"] = colors
    mesh.update()
    pieces = feature_paint.pieces(label, table)
    summary = {}
    for f, feature in enumerate(features):
        mine = label == f
        summary[feature["name"]] = {
            "color": feature["color"], "area_mm2": round(float(area[mine].sum()), 4),
            "unsure_mm2": round(float(area[mine & doubt].sum()), 4),
            "pieces": int(len(np.unique(pieces[mine])))}
    save_blend(p["outputs"]["blend"])
    result = metrics(obj)
    result.update({"unseen_share": round(unseen_share, 6), "faces_added": added,
                   "unsure_mm2": round(float(area[doubt].sum()), 4), "features": summary})
    return {"metrics": result}


OPS = {name[3:].replace("_", "-"): fn for name, fn in globals().items() if name.startswith("op_")}


# ------------------------------------------------------------------ entry

def emit(nonce, result):
    if "reason" in result:
        result["reason"] = clean(result["reason"])
    print(f"FAB_RESULT {nonce} " + json.dumps(result), flush=True)


def main():
    payload = json.loads(sys.argv[sys.argv.index("--") + 1])
    op, nonce = payload["op"], payload["nonce"]
    try:
        out = OPS[op](payload)
        result = {"ok": True, "op": op, **out}
    except OpFailed as exc:
        result = {"ok": False, "op": op, "reason": str(exc), "metrics": {}}
    except Exception as exc:  # noqa: BLE001 - any failure is reported, then Blender exits 1
        reason = clean(f"{type(exc).__name__}: {exc}")
        print(reason, file=sys.stderr, flush=True)
        emit(nonce, {"ok": False, "op": op, "reason": reason, "metrics": {}})
        sys.exit(1)
    emit(nonce, result)


if __name__ == "__main__":  # a test imports this module without running an op
    main()

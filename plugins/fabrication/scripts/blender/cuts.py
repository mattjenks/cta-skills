"""Cut one part off a closed mesh with one to three flat faces. Runs inside Blender.

1 Blender unit = 1 mm. A face is a point on it and its unit normal, pointing at the part.
"""
from dataclasses import dataclass
from typing import NamedTuple

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import delaunay_2d_cdt

NUDGES = (0, .01, -.01, .02, -.02, .04, -.04)
PICK_MM = 2.0
# Oblique rays for the winding number: the middle of three outvotes one that grazes an edge.
RAYS = tuple(Vector(v).normalized() for v in
             ((.3571, .4832, .7994), (-.7127, .2913, .6381), (.1933, -.8468, -.4956)))
CAP = "fab_cap"  # per face: 0 is original surface, 1 to 3 is cut face n

Face = tuple[Vector, Vector]


class CutFailed(Exception):
    """A refusal with a plain reason."""


@dataclass
class Cut:
    part: bmesh.types.BMesh
    body: bmesh.types.BMesh
    faces: list[Face]  # after any nudge
    nudge_mm: float
    healed: bool
    cap_area_mm2: float
    rim: list[tuple[Vector, Vector]]  # the edges of the part's cut faces on the outside surface


class Solid(NamedTuple):
    tree: BVHTree
    normals: list[Vector]


def aim(faces, pick):
    """The faces with unit normals, each flipped to point at `pick`."""
    out = []
    for co, normal in faces:
        normal = normal.normalized()
        if (pick - co).dot(normal) < 0:
            normal = -normal
        out.append((co.copy(), normal))
    return out


def closed(bm):
    """Whether the mesh has faces and every edge joins exactly two of them."""
    return bool(bm.faces) and all(len(e.link_faces) == 2 for e in bm.edges)


def centred(bm, point):
    """A copy of the mesh moved so that `point` is at the origin."""
    out = bm.copy()
    out.transform(Matrix.Translation(-point))
    return out


def heal(bm):
    """A copy with self-crossings and overlapping shells merged by an exact union.

    Orient the mesh first: a cavity whose faces point outward is filled.
    """
    low, high = _bounds(bm.verts)
    far = max(high) + max(b - a for a, b in zip(low, high)) + 100
    speck = bmesh.new()
    bmesh.ops.create_cube(speck, size=1, matrix=Matrix.Translation((far + 100, 0, 0)))
    objects = []
    for mesh_of in (bm, speck):
        mesh = bpy.data.meshes.new("fab_heal")
        mesh_of.to_mesh(mesh)
        obj = bpy.data.objects.new("fab_heal", mesh)
        bpy.context.scene.collection.objects.link(obj)
        objects.append(obj)
    union = objects[0].modifiers.new("fab_heal", "BOOLEAN")
    union.operation, union.solver, union.use_self = "UNION", "EXACT", True
    union.object = objects[1]
    result = bpy.data.meshes.new_from_object(
        objects[0].evaluated_get(bpy.context.evaluated_depsgraph_get()))
    out = bmesh.new()
    out.from_mesh(result)
    bpy.data.meshes.remove(result)
    for obj in objects:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
    bmesh.ops.delete(out, geom=[v for v in out.verts if v.co.x > far], context="VERTS")
    bmesh.ops.triangulate(out, faces=out.faces[:])
    bmesh.ops.remove_doubles(out, verts=out.verts[:], dist=1e-5)
    bmesh.ops.dissolve_degenerate(out, edges=out.edges[:], dist=1e-5)
    out.normal_update()
    return out


def _solid(faces, turned=()):
    """A Solid of `faces`, reading those in `turned` as facing the other way."""
    verts, index, polys, normals = [], {}, [], []
    for face in faces:
        for v in face.verts:
            if v not in index:
                index[v] = len(verts)
                verts.append(v.co.copy())
        polys.append([index[v] for v in face.verts])
        normals.append(-face.normal if face in turned else face.normal.copy())
    return Solid(BVHTree.FromPolygons(verts, polys), normals)


def solid_of(bm):
    """The Solid of a mesh whose shells are oriented."""
    bm.normal_update()
    return _solid(bm.faces)


def _winding(solid, point):
    """Ray crossings from `point`, counted +1 leaving through a face and -1 entering."""
    counts = []
    for ray in RAYS:
        count, origin = 0, point
        for _ in range(1000):
            hit, _normal, index, _distance = solid.tree.ray_cast(origin, ray)
            if hit is None:
                break
            count += 1 if solid.normals[index].dot(ray) > 0 else -1
            origin = hit + ray * 1e-4
        counts.append(count)
    return sorted(counts)[1]


def is_outside(solid, point):
    """By winding number, so a point where two shells overlap counts as inside."""
    return _winding(solid, point) <= 0


def _shells(faces):
    """The faces grouped by shared edges."""
    left, found = set(faces), []
    for face in faces:
        if face in left:
            shell = _flood(face, left)
            left -= shell
            found.append(list(shell))
    return found


def _holds(solid, shell):
    """Whether every vertex of the shell is inside `solid` and the two surfaces do not cross."""
    if solid.tree.overlap(_solid(shell).tree):
        return False
    return all(_winding(solid, v.co) != 0 for v in {v for f in shell for v in f.verts})


def _volume(shell):
    return sum(f.verts[0].co.dot(a.co.cross(b.co)) for f in shell
               for a, b in zip(f.verts[1:], list(f.verts)[2:])) / 6


def _bounds(verts):
    axes = list(zip(*(v.co for v in verts)))
    return [min(a) for a in axes], [max(a) for a in axes]


def orient(bm):
    """Turn every closed shell by how many others hold it; return the number of cavities."""
    bm.normal_update()
    shells = _shells(list(bm.faces))
    bounds = [_bounds([v for f in s for v in f.verts]) for s in shells]
    solids = {}
    cavities, turn = 0, []
    for i, shell in enumerate(shells):
        depth = 0
        for j, other in enumerate(shells):
            (low, high), (other_low, other_high) = bounds[i], bounds[j]
            if i == j or any(low[k] < other_low[k] or high[k] > other_high[k] for k in range(3)):
                continue
            if j not in solids:
                solids[j] = _solid(other)
            depth += _holds(solids[j], shell)
        cavities += depth % 2
        if (_volume(shell) < 0) != bool(depth % 2):
            turn.extend(shell)
    bmesh.ops.reverse_faces(bm, faces=turn)
    bm.normal_update()
    return cavities


def _within(points, edges):
    """(output points, their input indices, the triangles lying inside the loops of `edges`).

    The triangulator drops no hole when it is given edges alone, so take every triangle of the
    hull and walk in from outside: each loop edge crossed goes between outside and inside.
    """
    verts, out_edges, triangles, origins, edge_origins, _ = delaunay_2d_cdt(
        points, edges, [], 0, 1e-9, True)
    loop = {frozenset(e) for e, origin in zip(out_edges, edge_origins)
            if any(i < len(edges) for i in origin)}
    sides = {}
    for number, triangle in enumerate(triangles):
        for a, b in zip(triangle, triangle[1:] + triangle[:1]):
            sides.setdefault(frozenset((a, b)), []).append(number)
    inside = {found[0]: edge in loop for edge, found in sides.items() if len(found) == 1}
    stack = list(inside)
    while stack:
        number = stack.pop()
        triangle = triangles[number]
        for a, b in zip(triangle, triangle[1:] + triangle[:1]):
            edge = frozenset((a, b))
            for other in sides[edge]:
                if other not in inside:
                    inside[other] = inside[number] != (edge in loop)
                    stack.append(other)
    return verts, origins, [t for i, t in enumerate(triangles) if inside.get(i)]


def _fill(bm, rim, co, normal):
    """New faces filling the loops of `rim`, wound along `normal`."""
    u = normal.orthogonal().normalized()
    w = normal.cross(u)
    verts = list({v for e in rim for v in e.verts})
    index = {v: i for i, v in enumerate(verts)}
    points = [Vector(((v.co - co).dot(u), (v.co - co).dot(w))) for v in verts]
    edges = [(index[e.verts[0]], index[e.verts[1]]) for e in rim]
    _, origins, triangles = _within(points, edges)
    new = []
    for triangle in triangles:
        if not all(origins[i] for i in triangle):
            raise ValueError("the loops cross")
        face = bm.faces.new([verts[origins[i][0]] for i in triangle])
        face.normal_update()
        if face.normal.dot(normal) < 0:
            face.normal_flip()
        new.append(face)
    return new


def _kept(face, faces):
    """Whether the face is on the kept side of every plane; a face lying on one counts."""
    centre = face.calc_center_median()
    return all((centre - co).dot(normal) > -1e-5 for co, normal in faces)


def _flood(seed, inside):
    found, stack = {seed}, [seed]
    while stack:
        for edge in stack.pop().edges:
            for face in edge.link_faces:
                if face in inside and face not in found:
                    found.add(face)
                    stack.append(face)
    return found


def _shells_inside(part, rest, cap):
    """The faces of every closed shell among `rest` that lies wholly inside the part.

    A cavity is one, and so is a lump floating in a cavity: the test is against the part's own
    surface, before any cavity is added to it.
    """
    solid = _solid(part, {f for f in part if f[cap]})
    found = set()
    for shell in _shells(rest):
        members = set(shell)
        whole = all(sum(g in members for g in e.link_faces) == 2 for f in shell for e in f.edges)
        if whole and _holds(solid, shell):
            found |= members
    return found


def _piece(bm, keep, reverse):
    """A copy holding the faces in `keep`, with those in `reverse` turned over, in triangles."""
    bm.faces.index_update()
    wanted, turned = {f.index for f in keep}, {f.index for f in reverse}
    out = bm.copy()
    out.faces.ensure_lookup_table()
    flip = [out.faces[i] for i in turned]
    drop = [f for i, f in enumerate(out.faces) if i not in wanted]
    bmesh.ops.reverse_faces(out, faces=flip)
    bmesh.ops.delete(out, geom=drop, context="FACES")
    bmesh.ops.triangulate(out, faces=out.faces[:])
    out.normal_update()
    return out


def _sever(model, faces):
    """(part, body) of one cut of the centred model. Raises ValueError when a fill fails."""
    bm = model.copy()
    cap = bm.faces.layers.int.get(CAP) or bm.faces.layers.int.new(CAP)
    for face in bm.faces:  # a piece that is cut again holds the last cut's numbers
        face[cap] = 0
    for number, (co, normal) in enumerate(faces, 1):
        geom = [f for f in bm.faces if _kept(f, faces[:number - 1])]
        edges = {e for f in geom for e in f.edges}
        verts = {v for f in geom for v in f.verts}
        halved = bmesh.ops.bisect_plane(bm, geom=[*verts, *edges, *geom], dist=1e-6,
                                        plane_co=co, plane_no=normal)
        rim = [e for e in halved["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
        for face in _fill(bm, rim, co, normal):
            face[cap] = number
    bm.normal_update()
    inside = {f for f in bm.faces if _kept(f, faces)}
    surface = [f for f in inside if not f[cap]]
    if not surface:
        raise ValueError("nothing on the part's side")
    seed = surface[_solid(surface).tree.find_nearest(Vector())[2]]
    part = _flood(seed, inside)
    part |= _shells_inside(part, [f for f in surface if f not in part], cap)
    caps = [f for f in part if f[cap]]
    body = [f for f in bm.faces if not f[cap] and f not in part] + caps
    return _piece(bm, part, caps), _piece(bm, body, [])


def _whole(part, body, volume):
    """Whether both pieces are closed, hold something and add up to the model."""
    if not (closed(part) and closed(body)):
        return False
    a, b = part.calc_volume(signed=True), body.calc_volume(signed=True)
    return a > 0 and b > 0 and abs(a + b - volume) <= .01 + 1e-5 * volume


def _attempt(model, planes, volume, gap):
    """(part, body) when this try closes, else None.

    A gap makes it two cuts: the part is kept from the one moved into the part by half the gap, and
    the body from the one moved as far the other way.
    """
    pieces = []
    for keep, shift in enumerate((gap / 2, -gap / 2) if gap else (0,)):
        try:
            found = _sever(model, [(co + normal * shift, normal) for co, normal in planes])
        except ValueError:  # a fill that cannot close
            return None
        if not _whole(*found, volume):
            return None
        pieces.append(found[keep])
    return tuple(pieces) if gap else found


def _refuse_plane(model, planes):
    """Every plane must have the model on both sides of it."""
    for co, normal in planes:
        heights = [(v.co - co).dot(normal) for v in model.verts]
        if min(heights) < -1e-4 and max(heights) > 1e-4:
            continue
        if any(all(abs((v.co - co).dot(normal)) <= 1e-4 for v in f.verts) for f in model.faces):
            raise CutFailed("the plane lies on a flat side of the model; move the cut a little")
        raise CutFailed("the plane misses the model")


def _refuse_idle_face(part, count):
    """Every face must have left a cut face on the part."""
    cap = part.faces.layers.int[CAP]
    found = {f[cap] for f in part.faces}
    for number in range(1, count + 1):
        if number not in found:
            raise CutFailed(f"cut face {number} does not touch the part; leave it out or move it")


def _cut_faces(part):
    cap = part.faces.layers.int[CAP]
    area = sum(f.calc_area() for f in part.faces if f[cap])
    rim = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for e in part.edges
           if sorted(bool(f[cap]) for f in e.link_faces) == [False, True]]
    return area, rim


def split(bm, faces, pick, gap=0.0):
    """Cut the part at `pick` off the closed mesh `bm`; `bm` is not changed."""
    if not closed(bm):
        raise CutFailed("the model is not closed; repair it first")
    faces = aim(faces, pick)
    model = centred(bm, pick)
    orient(model)
    planes = [(co - pick, normal) for co, normal in faces]
    nearest = solid_of(model).tree.find_nearest(Vector())
    if nearest[3] > PICK_MM:
        raise CutFailed(f"the pick is more than {PICK_MM:g} mm away from the surface")
    _refuse_plane(model, planes)
    for healed in (False, True):
        if healed:
            model = heal(model)
            orient(model)
        volume = model.calc_volume(signed=True)
        for nudge in NUDGES:
            moved = [(co + normal * nudge, normal) for co, normal in planes]
            if pieces := _attempt(model, moved, volume, gap):
                _refuse_idle_face(pieces[0], len(faces))
                return _result(pieces, faces, pick, nudge, healed)
    raise CutFailed("the surface folds through itself at the cut; move the cut a little")


def _result(pieces, faces, pick, nudge, healed):
    """The Cut, with the pieces, faces and rim moved back to the model's coordinates."""
    part, body = pieces
    area, rim = _cut_faces(part)
    for piece in pieces:
        piece.transform(Matrix.Translation(pick))
    faces = [(co + normal * nudge, normal) for co, normal in faces]
    return Cut(part, body, faces, nudge, healed, area, [(a + pick, b + pick) for a, b in rim])

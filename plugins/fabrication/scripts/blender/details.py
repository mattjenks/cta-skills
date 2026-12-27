"""Find the weak and hanging details of a closed mesh. Runs inside Blender.

A detail is thin where the body shrunk by a radius and grown back again no longer reaches it.

1 Blender unit = 1 mm. Meshes are BMesh and are not changed.
"""
import heapq
import math
from dataclasses import dataclass, field

import bmesh
import bpy
import numpy as np
import openvdb as vdb
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

import cut_check
import cuts

SPOTS_MAX = 60
GRID_MM = 0.12
JOIN_MM = 2.0
SPOT_SPAN_MM = 20.0
VOXELS_MAX = 150_000_000
CELLS_MAX = 20_000_000  # of a dense grid for one patch or spot
KINDS = ("neck", "tip", "slender", "hanging", "wall")  # in the order they are listed

GRID_LIMIT_MM = 0.2
EDGE_MM = 0.5  # no edge of the measuring mesh is longer near a thin place
ADDED_MAX = 1_000_000  # faces that the measuring mesh may add
THIN_MM = 0.25  # a point this far off the opened body is near a thin place
AIR_MM = 0.6
LOW_MM = 0.3
HANG_COS = math.cos(math.radians(45)) - 1e-6
HANG_AREA_MM2 = 0.3
NARROW_MM = 0.3
BROAD_MM = 6.0
NECK_MM3 = 20.0
SHEET_STANDS_MM = 6.0
SHEET_AREA_MM2 = 150.0
PIECE_GRID_MM = 0.25  # for the volume of a piece, grown back
STEP_MM = 1e-4  # off a surface, so a ray does not hit where it starts

FIXES = ("flatten", "fill", "thicken", "solid", "leave", "remove")
SUITS = {"tip": FIXES, "hanging": ("flatten", "fill", "leave", "remove"),
         "slender": ("thicken", "solid", "leave", "remove"),
         "neck": ("thicken", "solid", "leave"), "wall": ("leave",)}
HEAVY_MM3 = 1.0  # a spot that holds more is not cut
CUT_GROW_MM = 0.6  # of a region that is trimmed
REMOVE_RELIEF_MM = .05  # what a removed detail may leave above the body
SMOOTH_MM = 1.5  # opens the shrunken body, to drop the bump a detail leaves at its foot
BUMP_MM = .2  # a flatten only cuts what stands this close to its relief off the opened body
FLAT_AREA_MM2 = 10.0  # this much within FLAT_DEG of one plane, with material behind, is a flat face
FLAT_DEG = 1.0
FLAT_CLEAR_MM = 1.5  # this close to a flat face, a flatten cuts only what stands on the face
FILL_BLUR = .85  # cells: rounds a fill's stairs off before it is meshed
FILL_SWELL = .2  # of the grid's values from -.5 to .5: makes the rounded corners up
SPECK_MM3 = 1.0  # a loose bit no larger than this is deleted
REGION_STEPS = 2  # how many grid steps a changed region is larger than its tool
LEAST_GROW_MM = .05  # a place that would grow less than this does not grow
FILL_SLOPE = .9  # across for each mm down: a fill is steeper than 45 degrees, so it prints

Keep = tuple[Vector, float]  # a ball in which nothing changes


class DetailFailed(Exception):
    """A refusal with a plain reason."""


@dataclass(frozen=True)
class Sizes:
    tip: float = 1.2
    relief: float = 0.5
    face_tip: float = 0.8
    face_relief: float = 1.2
    slender: float = 3.0
    ratio: float = 3.0
    fill: float = 1.0
    thick: float = 3.0


@dataclass
class Spot:
    id: int
    kind: str  # one of KINDS
    at: Vector  # the farthest point out
    size: Vector  # of its box
    thinnest: float
    median: float  # thickness
    stands: float
    count: int  # details joined in it
    faces: np.ndarray  # of the measuring mesh
    holds_mm3: float  # of anything thicker that hangs on it


@dataclass
class Found:
    spots: list[Spot]
    broad: int  # hanging areas too large to be details
    grid_mm: float
    skipped: list[str]  # what could not be measured
    fine: tuple[np.ndarray, np.ndarray]  # the measuring mesh: vertices and triangles


@dataclass
class Choice:
    spot: Spot
    fix: str  # one of FIXES
    face: bool  # on a face, where the look wins


@dataclass
class Fixed:
    bm: object  # a new mesh
    solid: object  # the mesh of what prints solid, or None
    regions: list  # (spot id, FloatGrid): where each spot may have changed
    rows: list[dict]  # {"id", "fix", "face", "removed_mm3", "added_mm3"}
    specks: int  # loose bits that a trim cut off and that were deleted
    solid_spots: set  # the ids of the spots that `solid` holds something of


@dataclass(eq=False)  # told apart by identity
class _Detail:
    """A spot before it is numbered."""
    kind: str
    faces: np.ndarray
    count: int = 1
    holds: float = 0.0
    verts: np.ndarray = field(default=None)


def spot_row(spot):
    def short(value):
        return round(float(value), 2)

    return {"id": spot.id, "kind": spot.kind, "at": [short(c) for c in spot.at],
            "size_mm": [short(c) for c in spot.size], "thinnest_mm": short(spot.thinnest),
            "stands_mm": short(spot.stands), "count": spot.count,
            "holds_mm3": short(spot.holds_mm3)}


# ------------------------------------------------------------------ volumes

def level(verts, tris, grid, reach):
    """The level set of a closed surface, known to `reach` mm on both sides of it."""
    return vdb.FloatGrid.createLevelSetFromPolygons(
        verts.astype(np.float32), triangles=tris.astype(np.uint32),
        transform=vdb.createLinearTransform(voxelSize=grid), halfWidth=reach / grid + 3)


def surface_of(grid, iso):
    """(points, quads) of the surface `iso` mm outside the level set's own."""
    points, _, quads = grid.convertToPolygons(isovalue=iso, adaptivity=0)
    return points, quads


def label(count, a, b):
    """A number from 0 for each of `count` items, the same for two that a chain of a-b joins."""
    every = np.arange(count)
    lab = every
    while True:
        low = np.minimum(lab[a], lab[b])
        new = lab.copy()
        np.minimum.at(new, lab[a], low)  # move the whole tree, so long chains settle fast
        np.minimum.at(new, lab[b], low)
        while not np.array_equal(new, new[new]):
            new = new[new]
        if np.array_equal(new, lab):
            return (np.cumsum(lab == every) - 1)[lab]
        lab = new


def _volume(points, tris):
    a, b, c = (points[tris[:, i]] for i in range(3))
    return np.einsum("ij,ij->i", a, np.cross(b, c)) / 6


def _triangles(quads):
    return np.concatenate((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]])).astype(np.int64)


class _Core:
    """The body shrunk by `radius`, in separate pieces."""

    def __init__(self, shell, radius):
        self.radius = radius
        self.points, self.quads = surface_of(shell, -radius)
        self.points = self.points.astype(float)
        if not len(self.quads):
            return
        quads = self.quads.astype(np.int64)
        of_point = label(len(self.points), quads.ravel(), np.roll(quads, -1, 1).ravel())
        self.piece = of_point[quads[:, 0]]
        self.tree = BVHTree.FromPolygons(self.points.tolist(), quads.tolist())
        tris = _triangles(quads)
        self.volumes = np.abs(np.bincount(of_point[tris[:, 0]], _volume(self.points, tris)))
        self.main = int(self.volumes.argmax())
        self._grown = {}

    def __bool__(self):
        return len(self.quads) > 0

    def measure(self, points):
        """(how far each point stands off the opened body, the nearest piece)."""
        find = self.tree.find_nearest
        found = [find(p) for p in points.tolist()]
        height = np.fromiter((f[3] for f in found), float, len(found)) - self.radius
        nearest = np.fromiter((f[2] for f in found), int, len(found))
        return height, self.piece[nearest]

    def grown(self, piece):
        """The volume of one piece, grown back."""
        if piece not in self._grown:
            tris = _triangles(self.quads[self.piece == piece])
            used, tris = np.unique(tris, return_inverse=True)
            tris = tris.reshape(-1, 3)
            shell = level(self.points[used], tris, PIECE_GRID_MM, self.radius)
            points, quads = surface_of(shell, self.radius)
            self._grown[piece] = float(abs(_volume(points.astype(float), _triangles(quads)).sum()))
        return self._grown[piece]


# ------------------------------------------------------------------ the measuring mesh

def _pick_grid(area, reach):
    """The finest grid from GRID_MM up whose narrow band fits in VOXELS_MAX."""
    grid = GRID_MM
    while area * 2 * (reach / grid + 3) / grid ** 2 > VOXELS_MAX:
        if grid >= GRID_LIMIT_MM:
            raise DetailFailed("the model is too large for fine details; cut it first")
        grid = min(grid * 1.05, GRID_LIMIT_MM)
    return grid


def _sides(verts, tris):
    """The length of each triangle's sides 0-1, 1-2 and 2-0."""
    corners = verts[tris]
    return np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2)


def _split(verts, tris, marked):
    """The mesh with the `marked` (m, 3) sides halved, and the old triangle of each new one.

    A marked side is halved in every triangle that has it, so the mesh stays closed."""
    sides = np.sort(np.stack((tris, np.roll(tris, -1, 1)), 2), 2).reshape(-1, 2)
    keys, of = np.unique(sides[:, 0] * len(verts) + sides[:, 1], return_inverse=True)
    edges = np.stack(np.divmod(keys, len(verts)), 1)
    of = of.reshape(-1, 3)
    halve = np.zeros(len(edges), bool)
    halve[of[marked]] = True
    middle = np.full(len(edges), -1)
    middle[halve] = len(verts) + np.arange(halve.sum())
    verts = np.concatenate((verts, verts[edges[halve]].mean(1)))
    mid = middle[of]
    marks = mid >= 0
    number = marks.sum(1)
    # turn each triangle so that one mark is side 0, or two are sides 0 and 1
    first = np.where(number == 1, marks.argmax(1), np.where(number == 2,
                                                            (~marks).argmax(1) + 1, 0))
    turn = (first[:, None] + np.arange(3)) % 3
    tris_turned = np.take_along_axis(tris, turn, 1)
    mid = np.take_along_axis(mid, turn, 1)
    out, parent = [tris[number == 0]], [np.flatnonzero(number == 0)]
    for count, shapes in ((1, ("am c", "mb c")), (2, ("mbn", "amn", "anc")),
                          (3, ("amp", "mbn", "pnc", "mnp"))):
        which = np.flatnonzero(number == count)
        a, b, c = tris_turned[which].T
        m, n, p = mid[which].T
        names = {"a": a, "b": b, "c": c, "m": m, "n": n, "p": p}
        for shape in shapes:
            out.append(np.stack([names[k] for k in shape.replace(" ", "")], 1))
            parent.append(which)
    return verts, np.concatenate(out), np.concatenate(parent)


def _thin_triangles(corners, height, core, cavity, reach):
    """Which triangles (m, 3, 3) are near a thin place. `height` (m, 3) is that of the corners."""
    thin = (height > THIN_MM).any(1)
    long = np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2).max(1)
    # the height changes no faster than the point moves, so these cannot pass THIN_MM inside
    rest = np.flatnonzero(~thin & (height.max(1) + long * .6 > THIN_MM))
    wide = long[rest] > 2 * EDGE_MM
    few, many = rest[~wide], rest[wide]
    mids = (corners[few] + np.roll(corners[few], -1, 1)) / 2
    probes = [np.concatenate((mids, corners[few].mean(1)[:, None]), 1).reshape(-1, 3)]
    on = [np.repeat(few, 4)]
    if len(many):
        points, of = cut_check._grid(corners[many], EDGE_MM)
        probes.append(points)
        on.append(many[of])
    probes, on = np.concatenate(probes), np.concatenate(on)
    thin[on[core.measure(probes)[0] > THIN_MM]] = True
    if cavity is not None:
        find = cavity.find_nearest
        for i in np.flatnonzero(~thin).tolist():
            centre = corners[i].mean(0)
            span = reach + np.linalg.norm(corners[i] - centre, axis=1).max()
            thin[i] = find(centre.tolist(), span)[0] is not None
    return thin


def _refine(verts, tris, core, cavity, reach):
    """The measuring mesh: halve the long sides of every triangle near a thin place, which is
    where the body stands off `core` or is within `reach` of a cavity. Also returns how far each
    vertex stands off and its nearest piece, and whether the cap on added faces stopped it."""
    capped = False
    start = len(tris)
    cold = np.zeros(len(tris), bool)
    height, piece = core.measure(verts)
    while True:
        long = _sides(verts, tris) > EDGE_MM
        check = np.flatnonzero(long.any(1) & ~cold)
        thin = _thin_triangles(verts[tris[check]], height[tris[check]], core, cavity, reach)
        cold[check[~thin]] = True
        marked = np.zeros_like(long)
        marked[check[thin]] = long[check[thin]]
        if not marked.any():
            break
        more_verts, more_tris, parent = _split(verts, tris, marked)
        if len(more_tris) - start > ADDED_MAX:
            capped = True
            break
        more_height, more_piece = core.measure(more_verts[len(verts):])
        height = np.concatenate((height, more_height))
        piece = np.concatenate((piece, more_piece))
        verts, tris, cold = more_verts, more_tris, cold[parent]
    return verts, tris, height, piece, capped


# ------------------------------------------------------------------ the mesh

class _Mesh:
    """The measuring mesh and what is read from it."""

    def __init__(self, verts, tris, cavity):
        self.verts, self.tris = verts, tris
        self.edges = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
        corners = verts[tris]
        cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        length = np.linalg.norm(cross, axis=1)
        self.normals = cross / np.maximum(length, 1e-30)[:, None]
        self.areas = length / 2
        self.centres = corners.mean(1)
        self.tree = cut_check._tree(verts, tris)
        self.shell = label(len(verts), self.edges[:, 0], self.edges[:, 1])
        volumes = np.bincount(self.shell[tris[:, 0]], _volume(verts, tris))
        self.hollow = (volumes < 0)[self.shell]  # per vertex: on a cavity shell
        self.cavity = cavity
        self.thickness = np.full(len(tris), np.nan)

    def thick(self, faces):
        """The thickness under each face: a ray from its centre, inward."""
        new = faces[np.isnan(self.thickness[faces])]
        cast = self.tree.ray_cast
        starts = (self.centres[new] - self.normals[new] * STEP_MM).tolist()
        for face, start, inward in zip(new.tolist(), starts, (-self.normals[new]).tolist()):
            distance = cast(start, inward)[3]
            self.thickness[face] = math.inf if distance is None else distance + STEP_MM
        found = self.thickness[faces]
        return found[np.isfinite(found)]

    def parts(self, chosen):
        """A number for each connected group of the `chosen` vertices, -1 elsewhere."""
        a, b = self.edges[:, 0], self.edges[:, 1]
        both = chosen[a] & chosen[b]
        out = np.full(len(chosen), -1)
        out[chosen] = label(len(chosen), a[both], b[both])[chosen]
        return out

    def patches(self, faces):
        """A number for each of `faces`, the same for two that are connected through these
        faces alone."""
        corners = self.tris[faces]
        return label(len(self.verts), corners.ravel(),
                     np.roll(corners, -1, 1).ravel())[corners[:, 0]]

    def largest(self, part):
        """The number of the group with the most surface: the body."""
        of = part[self.tris[:, 0]]
        return np.bincount(of[of >= 0], self.areas[of >= 0]).argmax()

    def faces_of(self, part):
        """{number: faces whose three corners carry it}."""
        corners = part[self.tris]
        whole = np.flatnonzero((corners[:, 0] >= 0) & (corners == corners[:, :1]).all(1))
        whole = whole[np.argsort(corners[whole, 0], kind="stable")]
        numbers, starts = np.unique(corners[whole, 0], return_index=True)
        return {int(n): faces for n, faces in zip(numbers, np.split(whole, starts[1:]))}


def _cavities(verts, tris):
    """A tree of the cavity shells' surface, or None when there is none."""
    edges = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
    shell = label(len(verts), edges[:, 0], edges[:, 1])[tris[:, 0]]
    inner = np.bincount(shell, _volume(verts, tris))[shell] < 0
    return cut_check._tree(verts, tris[inner]) if inner.any() else None


# ------------------------------------------------------------------ kinds

def _standing(mesh, height, out):
    """The faces of each place that stands more than `out` off the opened body."""
    faces = mesh.faces_of(mesh.parts(height > out / 2))
    return [f for f in faces.values() if height[mesh.tris[f]].max() > out]


def _covered(faces, others, count):
    """Whether most of `faces` are among the faces of `others`."""
    mask = np.zeros(count, bool)
    for other in others:
        mask[other.faces] = True
    return mask[faces].mean() > .5


def _sheet(mesh, faces, height):
    return (height[mesh.tris[faces]].max() > SHEET_STANDS_MM
            and mesh.areas[faces].sum() / 2 > SHEET_AREA_MM2)


def _tip_heights(mesh, core, height, out):
    """(how far each vertex stands off the body opened by `core`, its nearest piece), given the
    `height` off the body opened more, which is never less.

    Only the places that stand off, and those they cut off from the body, are measured again.
    The rest keep `height` and have no piece."""
    hot = height > out / 4
    cold = mesh.parts(~hot)
    again = np.flatnonzero(hot | (cold != mesh.largest(cold)))
    out_height, piece = np.minimum(height, out / 4), np.full(len(height), -1)
    out_height[again], piece[again] = core.measure(mesh.verts[again])
    return out_height, piece


def _holds(mesh, core, height, piece, out):
    """[(vertices of a place, volume)]: the pieces of the opened body that one place alone joins
    to the rest."""
    hot = height > out / 2
    if not (hot.any() and (~hot).any()):
        return []
    part, cold = mesh.parts(hot), mesh.parts(~hot)
    main = mesh.largest(cold)
    a, b = mesh.edges[:, 0], mesh.edges[:, 1]
    border = hot[a] & ~hot[b]
    apart = (cold >= 0) & (cold != main) & (piece >= 0) & (piece != core.main)
    held = {}
    for each in np.unique(piece[apart]):
        ids = np.unique(cold[apart & (piece == each)])
        beside = np.unique(part[a[border & np.isin(cold[b], ids)]])
        if len(beside) == 1:
            held[int(beside[0])] = held.get(int(beside[0]), 0.0) + core.grown(int(each))
    return [(np.flatnonzero(part == n), volume) for n, volume in held.items()]


def _necks(mesh, core, height, piece, tip_height, tip_piece, tip_out):
    """The narrow places between two pieces of the shrunken body."""
    a, b = mesh.edges[:, 0], mesh.edges[:, 1]
    crossing = piece[a] != piece[b]
    seed = height > tip_out / 2
    seed[a[crossing]] = seed[b[crossing]] = True
    # a tip that stands on one piece only is beside a neck, not part of it
    tips = mesh.parts(tip_height > tip_out / 2)
    hot = tips >= 0
    if hot.any():
        pairs = np.unique(np.stack((tips[hot], tip_piece[hot]), 1), axis=0)
        alone = np.bincount(pairs[:, 0]) == 1
        seed[np.flatnonzero(hot)[alone[tips[hot]]]] = False
    seed &= ~mesh.hollow
    found = []
    for faces in mesh.faces_of(mesh.parts(seed)).values():
        pieces = np.unique(piece[mesh.tris[faces]])
        if len(pieces) < 2:
            continue
        largest = pieces[core.volumes[pieces].argmax()]
        beyond = [core.grown(int(p)) for p in pieces if p != largest]
        if max(beyond) >= NECK_MM3:  # several specks do not add up to a neck
            found.append(_Detail("neck", faces, holds=sum(beyond)))
    return found


def _walls(mesh, sizes):
    """The thin places over a cavity."""
    if mesh.cavity is None:
        return []
    near = mesh.cavity.find_nearest
    outer = np.flatnonzero(~mesh.hollow[mesh.tris[:, 0]])
    thin = []
    for face, centre, inward in zip(outer.tolist(), mesh.centres[outer].tolist(),
                                    (-mesh.normals[outer]).tolist()):
        if near(centre, sizes.tip)[0] is None:
            continue
        start = Vector(centre) + Vector(inward) * STEP_MM
        _, _, hit, distance = mesh.tree.ray_cast(start, inward, sizes.tip)
        if hit is not None and mesh.hollow[mesh.tris[hit][0]]:
            thin.append(face)
            mesh.thickness[face] = distance + STEP_MM
    thin = np.array(thin, int)
    numbers = mesh.patches(thin)
    return [_Detail("wall", thin[numbers == n]) for n in np.unique(numbers)]


def _hanging(mesh, down):
    """(the small undersides that start in air, how many large ones there are)."""
    down = np.array(down, float)
    down /= np.linalg.norm(down)
    depth = mesh.verts @ down
    under = ((mesh.normals @ down >= HANG_COS) & ~mesh.hollow[mesh.tris[:, 0]]
             & (depth.max() - depth[mesh.tris].max(1) > LOW_MM))
    under = np.flatnonzero(under)
    cast = mesh.tree.ray_cast
    starts = (mesh.centres[under] + down * STEP_MM).tolist()
    clear = np.fromiter((cast(s, down.tolist(), AIR_MM)[0] is None for s in starts), bool,
                        len(starts))
    under = under[clear]
    numbers = mesh.patches(under)
    # two directions across `down`
    across = np.linalg.svd(down[None])[2][1:]
    small, broad = [], 0
    for number in np.unique(numbers):
        faces = under[numbers == number]
        if mesh.areas[faces].sum() < HANG_AREA_MM2:
            continue
        flat = mesh.verts[np.unique(mesh.tris[faces])] @ across.T
        axes = np.linalg.eigh(np.cov(flat.T))[1]
        narrow = np.ptp(flat @ axes, axis=0).min()
        if narrow > BROAD_MM:
            broad += 1
        elif narrow >= NARROW_MM:
            small.append(_Detail("hanging", faces))
    return small, broad


# ------------------------------------------------------------------ joining

def _join(mesh, details):
    """Join details of one kind that are within JOIN_MM, while their box stays under
    SPOT_SPAN_MM."""
    reach, span = JOIN_MM, SPOT_SPAN_MM
    lows = np.array([mesh.verts[d.verts].min(0) for d in details])
    highs = np.array([mesh.verts[d.verts].max(0) for d in details])
    apart = np.maximum(lows[:, None] - highs[None], lows[None] - highs[:, None]).clip(0)
    apart = np.linalg.norm(apart, axis=2)
    pairs = np.argwhere(np.triu(apart <= reach, 1))
    pairs = pairs[np.argsort(apart[pairs[:, 0], pairs[:, 1]], kind="stable")]
    root = list(range(len(details)))
    trees = {}

    def top(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    box_low, box_high = lows.copy(), highs.copy()
    for i, j in pairs.tolist():
        a, b = top(i), top(j)
        if a == b:
            continue
        low, high = np.minimum(box_low[a], box_low[b]), np.maximum(box_high[a], box_high[b])
        if (high - low).max() > span or _gap(mesh, details[i], details[j], trees, reach) > reach:
            continue
        root[b] = a
        box_low[a], box_high[a] = low, high
    groups = {}
    for i, detail in enumerate(details):
        groups.setdefault(top(i), []).append(detail)
    return [group[0] if len(group) == 1 else _merged(mesh, group) for group in groups.values()]


def _merged(mesh, group):
    faces = np.unique(np.concatenate([d.faces for d in group]))
    return _Detail(group[0].kind, faces, sum(d.count for d in group), sum(d.holds for d in group),
                   np.unique(mesh.tris[faces]))


def _gap(mesh, a, b, trees, enough=0.0):
    """The distance between the nearest points of two details, or any distance up to `enough`
    as soon as one is found."""
    if id(a) not in trees:
        points = mesh.verts[a.verts]
        tree = KDTree(len(points))
        for n, point in enumerate(points.tolist()):
            tree.insert(point, n)
        tree.balance()
        trees[id(a)] = tree, points.min(0), points.max(0)
    tree, low, high = trees[id(a)]
    points = mesh.verts[b.verts]
    bound = np.linalg.norm(np.maximum(low - points, points - high).clip(0), axis=1)
    best = math.inf
    for i in np.argsort(bound, kind="stable").tolist():
        if bound[i] >= best or best <= enough:
            break
        best = min(best, tree.find(points[i].tolist())[2])
    return best


def _fewest(mesh, details):
    """Join the nearest two of one kind, again and again, until SPOTS_MAX remain.

    Two spots are as near as the middles of their boxes: by their nearest points, a row of even
    gaps would run into one long spot. Ties go by position.

    Only each spot's nearest pair is kept, so memory grows with the spots and not their pairs."""
    total = 2 * len(details)  # every join adds one spot
    middles, kinds = np.zeros((total, 3)), np.zeros(total, int)
    alive, reach = np.zeros(total, bool), np.full(total, math.inf)  # reach: the pair's length
    spots, boxes, nearest, queue = {}, [], {}, []

    def pair(a, b):
        first, second = sorted(((boxes[a][2], a), (boxes[b][2], b)))
        return math.dist(first[0], second[0]), first, second

    def keep(number, key):
        nearest[number], reach[number] = key, key[0]
        heapq.heappush(queue, (key, number))

    def look(number, offer):
        """Find the nearest of `number`. With `offer`, it is new and may be nearer to others."""
        others = np.flatnonzero(alive & (kinds == kinds[number]))
        others = others[others != number]
        if not len(others):
            return
        apart = np.linalg.norm(middles[others] - middles[number], axis=1)
        if offer:
            for other in others[apart <= reach[others] + 1e-9].tolist():
                key = pair(number, other)
                if other not in nearest or key < nearest[other]:
                    keep(other, key)
        keep(number, min(pair(number, o) for o in others[apart <= apart.min() + 1e-9].tolist()))

    def add(detail, low, high):
        number = len(boxes)
        boxes.append((low, high, tuple(((low + high) / 2).tolist())))
        middles[number], kinds[number] = boxes[number][2], KINDS.index(detail.kind)
        spots[number], alive[number] = detail, True
        look(number, True)

    def take(number):
        alive[number] = False
        return spots.pop(number)

    for detail in details:
        points = mesh.verts[detail.verts]
        add(detail, points.min(0), points.max(0))
    while queue and len(spots) > SPOTS_MAX:
        key, number = heapq.heappop(queue)
        if not alive[number] or nearest[number] != key:
            continue
        _, (_, a), (_, b) = key
        if alive[a] and alive[b]:
            add(_merged(mesh, [take(a), take(b)]),
                np.minimum(boxes[a][0], boxes[b][0]), np.maximum(boxes[a][1], boxes[b][1]))
        else:
            look(number, False)
    return list(spots.values())


def _joined(mesh, details):
    """Join near details of one kind, then the nearest ones until SPOTS_MAX or fewer remain."""
    out = []
    for kind in KINDS:
        group = [d for d in details if d.kind == kind]
        out += _join(mesh, group) if len(group) > 1 else group
    return _fewest(mesh, out) if len(out) > SPOTS_MAX else out


def _spot(mesh, detail, height):
    """The detail as a spot. `height` is how far each vertex stands off the opened body."""
    points = mesh.verts[detail.verts]
    out = height[detail.verts]
    far = int(out.argmax())
    thickness = mesh.thick(detail.faces)
    if not len(thickness):
        thickness = np.zeros(1)
    return Spot(0, detail.kind, Vector(points[far].tolist()), Vector(np.ptp(points, axis=0)),
                float(np.percentile(thickness, 5)), float(np.median(thickness)),
                max(float(out[far]), 0.0), detail.count, detail.faces, float(detail.holds))


# ------------------------------------------------------------------ find

def find(bm, sizes, down=Vector((0, 0, -1))):
    """The weak and hanging details of a closed mesh, printed with `down` toward the plate."""
    if not cuts.closed(bm):
        raise DetailFailed("the mesh is not closed; run repair first")
    verts, tris = cut_check._arrays(bm)
    corners = verts[tris]
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0],
                                   corners[:, 2] - corners[:, 0]), axis=1).sum() / 2
    reach = max(sizes.tip, sizes.slender) / 2
    grid = _pick_grid(area, reach)
    shell = level(verts, tris, grid, reach)
    tip_core = _Core(shell, sizes.tip / 2)
    if not tip_core:
        raise DetailFailed(f"nothing thicker than {sizes.tip:g} mm is left after shrinking the "
                           "model, so there is no body to measure from")
    slender_core = _Core(shell, sizes.slender / 2)
    del shell

    cavity = _cavities(verts, tris)
    *arrays, height, piece, capped = _refine(verts, tris, slender_core or tip_core, cavity, sizes.tip)
    mesh = _Mesh(*arrays, cavity)
    count = len(mesh.tris)
    height[mesh.hollow] = 0  # the shrunken body fills a cavity, so its walls measure nothing

    tip_out = max(sizes.relief, .75 * sizes.tip / 2) + 1.25 * grid
    if not slender_core:
        tip_height, tip_piece = height, piece
    else:
        if sizes.tip < sizes.slender:
            tip_height, tip_piece = _tip_heights(mesh, tip_core, height, tip_out)
        else:  # the shortcut needs the slender opening to be the wider one
            tip_height, tip_piece = tip_core.measure(mesh.verts)
        tip_height[mesh.hollow] = 0
    tips = [_Detail("tip", f) for f in _standing(mesh, tip_height, tip_out)]
    slender, necks, skipped = [], [], []
    if slender_core:
        for faces in _standing(mesh, height, .75 * sizes.slender / 2 + 1.25 * grid):
            thickness = mesh.thick(faces)
            if (len(thickness) and height[mesh.tris[faces]].max()
                    > sizes.ratio * np.median(thickness)
                    and not _covered(faces, tips, count)):
                slender.append(_Detail("slender", faces))
        necks = _necks(mesh, slender_core, height, piece, tip_height, tip_piece, tip_out)
    else:
        skipped = ["slender", "neck"]
    if capped:
        skipped.append("fine detail")

    for vertices, volume in _holds(mesh, tip_core, tip_height, tip_piece, tip_out):
        for detail in tips + slender:
            if np.isin(mesh.tris[detail.faces], vertices).any():
                detail.holds += volume

    for neck in necks:
        merged = [d for d in tips + slender if _covered(d.faces, [neck], count)]
        neck.faces = np.unique(np.concatenate([neck.faces] + [d.faces for d in merged]))
        tips = [d for d in tips if d not in merged]
        slender = [d for d in slender if d not in merged]

    for detail in tips + slender:
        if _sheet(mesh, detail.faces, tip_height if detail.kind == "tip" else height):
            detail.kind = "wall"
    walls = [d for d in tips + slender if d.kind == "wall"] + _walls(mesh, sizes)
    tips = [d for d in tips if d.kind == "tip"]
    slender = [d for d in slender if d.kind == "slender"]

    hanging, broad = _hanging(mesh, down)
    alone = []
    for detail in hanging:
        holder = next((t for t in tips if _covered(detail.faces, [t], count)), None)
        if holder is None:
            alone.append(detail)
        else:
            holder.faces = np.union1d(holder.faces, detail.faces)

    details = necks + tips + slender + alone + walls
    for detail in details:
        detail.verts = np.unique(mesh.tris[detail.faces])
    spots = [_spot(mesh, d, tip_height if d.kind == "tip" else height)
             for d in _joined(mesh, details)]
    spots.sort(key=lambda s: (KINDS.index(s.kind), -s.stands, tuple(s.at)))
    for number, spot in enumerate(spots, 1):
        spot.id = number
    return Found(spots, broad, grid, skipped, (mesh.verts, mesh.tris))


# ------------------------------------------------------------------ what a fix works with

def _backed(tree, corners, thick):
    """The pieces of a flat patch's triangles (n, 3, 3), none longer than EDGE_MM, that have at
    least `thick` of material behind them, and the rim: those within `thick` of one that has. A
    face thins out toward a sharp edge. A thin fin and the thin end of a spike have no such part."""
    while True:
        lengths = np.linalg.norm(corners - np.roll(corners, -1, 1), axis=2)
        long = lengths.max(1) > EDGE_MM
        if not long.any():
            break
        # halve the longest edge of each long one: turn it so that edge comes first
        turn = (lengths[long].argmax(1)[:, None] + np.arange(3)) % 3
        a, b, c = np.take_along_axis(corners[long], turn[:, :, None], 1).transpose(1, 0, 2)
        middle = (a + b) / 2
        corners = np.concatenate((corners[~long], np.stack((a, middle, c), 1),
                                  np.stack((middle, b, c), 1)))
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    starts = corners.mean(1) - STEP_MM * normal
    reach = thick - 2 * STEP_MM
    # a ray that hits nothing started outside, right beside a sharp edge: nothing is behind that
    hits = (tree.ray_cast(at, way)[3] for at, way in zip(starts.tolist(), (-normal).tolist()))
    keep = [far is not None and far >= reach for far in hits]
    middles = corners.mean(1).tolist()
    backed = [at for at, good in zip(middles, keep) if good]
    near = KDTree(len(backed))
    for number, at in enumerate(backed):
        near.insert(at, number)
    near.balance()
    return corners[np.array([bool(backed) and near.find(at)[2] <= thick for at in middles], bool)]


def _flat_faces(bm, thick):
    """A tree of the mesh's flat faces, or None when it has none. A part of a face counts only
    with `thick` of material behind it."""
    verts, tris = cut_check._arrays(bm)
    corners = verts[tris]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    double = np.linalg.norm(normal, axis=1)
    normal /= np.maximum(double, 1e-12)[:, None]
    # the two triangles at each edge of a closed mesh
    ends = np.sort(np.stack((tris, np.roll(tris, -1, 1)), axis=2).reshape(-1, 2), axis=1)
    order = np.lexsort(ends.T)
    a, b = (order // 3).reshape(-1, 2).T
    least = math.cos(math.radians(FLAT_DEG))
    near = (normal[a] * normal[b]).sum(1) >= least
    a, b = a[near], b[near]
    numbers = label(len(tris), a, b)
    large = np.bincount(numbers, double / 2, len(tris)) >= FLAT_AREA_MM2
    todo = large[numbers]  # a smooth bend chains up too, so each is checked against one plane
    beside = {}
    for one, other in zip(a[todo[a]].tolist(), b[todo[a]].tolist()):
        beside.setdefault(one, []).append(other)
        beside.setdefault(other, []).append(one)
    flat, whole = [], cut_check._tree(verts, tris)
    chosen = np.flatnonzero(todo)
    for seed in chosen[np.argsort(-double[chosen], kind="stable")].tolist():
        if not todo[seed]:
            continue
        todo[seed] = False
        patch, plane = [seed], normal[seed].tolist()
        for face in patch:  # grows while it is read
            for other in beside.get(face, ()):
                if todo[other] and sum(x * y for x, y in zip(normal[other].tolist(), plane)) >= least:
                    todo[other] = False
                    patch.append(other)
        if double[patch].sum() / 2 >= FLAT_AREA_MM2:
            pieces = _backed(whole, corners[patch], thick)
            area = np.linalg.norm(np.cross(pieces[:, 1] - pieces[:, 0],
                                           pieces[:, 2] - pieces[:, 0]), axis=1).sum() / 2
            if area >= FLAT_AREA_MM2:
                flat.append(pieces)
    if not flat:
        return None
    points = np.concatenate(flat).reshape(-1, 3)
    return cut_check._tree(points, np.arange(len(points)).reshape(-1, 3))


def _clear_of(tree, first, values, step):
    """`values` of a cutter, raised so that nothing is cut within FLAT_CLEAR_MM of a flat face,
    at or behind its plane. So the face and its edges stay, and a tuft that stands on it is cut."""
    ask = values < step
    points = (np.argwhere(ask) + first) * step
    keep = values[ask]
    for number, point in enumerate(points.tolist()):
        at, normal, _, away = tree.find_nearest(point, FLAT_CLEAR_MM + 2 * step)
        if at is not None and (Vector(point) - at).dot(normal) < 2 * step:
            keep[number] = max(keep[number], FLAT_CLEAR_MM - away)
    values[ask] = keep
    return values


def _blur(values):
    """A Gaussian of FILL_BLUR cells along the two across axes, the edge cells held outward."""
    reach = math.ceil(2.5 * FILL_BLUR)
    weights = np.exp(-.5 * (np.arange(-reach, reach + 1) / FILL_BLUR) ** 2)
    weights /= weights.sum()
    for axis in (0, 1):  # across only, so the depth of a fill stays
        wide = np.pad(values, [(reach, reach) if a == axis else (0, 0) for a in range(values.ndim)],
                      mode="edge")
        length, out = values.shape[axis], np.zeros_like(values)
        for shift, weight in enumerate(weights):
            out += np.float32(weight) * wide[(slice(None),) * axis + (slice(shift, shift + length),)]
        values = out
    return values

def _lattice(low, high, step):
    """(first index, shape) of the points of a `step` grid that cover the box."""
    first = np.floor(low / step).astype(int)
    return first, tuple((np.ceil(high / step).astype(int) - first + 1).tolist())


def _dense(grid, first, shape):
    """The grid's values as an array of `shape` from the index `first`."""
    out = np.empty(shape, np.float32)
    grid.copyToArray(out, ijk=tuple(int(i) for i in first))
    return out


def _bounded(shape, spot):
    """Refuse a spot whose dense grid would be too large, before it is made."""
    if math.prod(shape) > CELLS_MAX:
        raise DetailFailed(f"spot {spot}: it is too large to work on; cut the model or leave "
                           "the spot")


class _Model:
    """A mesh as a level set, and its body opened by any radius. A cavity reads as solid."""

    def __init__(self, bm, step, reach):
        verts, tris = cut_check._arrays(bm)
        self.step, self.reach = step, reach
        self.grid = level(verts, tris, step, reach)
        self._cores = {}

    def standoff(self, radius, first, shape):
        """How far each point of the lattice stands off the body opened by `radius`."""
        if radius not in self._cores:
            points, quads = surface_of(self.grid, -radius)
            self._cores[radius] = level(points, _triangles(quads), self.step,
                                        radius + self.reach + SMOOTH_MM)
        return _dense(self._cores[radius], first, shape) - radius

    def smooth_standoff(self, radius, first, shape):
        """The same off a smoother body: the shrunken body is itself opened by SMOOTH_MM.
        Where that erases all of it, everything stands far off."""
        key = radius, "smooth"
        self.standoff(radius, first, shape)  # makes the shrunken body
        if key not in self._cores:
            points, quads = surface_of(self._cores[radius], -SMOOTH_MM)
            self._cores[key] = level(points, _triangles(quads), self.step,
                                     radius + self.reach + SMOOTH_MM) if len(quads) else None
        if self._cores[key] is None:
            return np.full(shape, 1e3, np.float32)
        return _dense(self._cores[key], first, shape) - SMOOTH_MM - radius


def _sample(values, first, step, points):
    """The values of a lattice at any points inside it, each from the eight around it."""
    at = points / step - first
    low = np.clip(np.floor(at).astype(int), 0, np.array(values.shape) - 2)
    part = at - low
    out = np.zeros(len(points))
    for corner in np.ndindex(2, 2, 2):
        weight = np.prod(np.where(corner, part, 1 - part), axis=1)
        out += weight * values[tuple((low + corner).T)]
    return out


def _outer(bm):
    """A tree of the mesh without its cavity shells, so a cavity is never a place to grow."""
    verts, tris = cut_check._arrays(bm)
    shell = label(len(verts), tris.ravel(), np.roll(tris, -1, 1).ravel())[tris[:, 0]]
    return cut_check._tree(verts, tris[np.bincount(shell, _volume(verts, tris))[shell] > 0])


def _skin(model, tree, spot, first, region, thick):
    """The signed distance to what thickening adds in one patch's region.

    A place grows by (thick - median) / 2, and by no more than takes its own thickness to `thick`.
    That is twice the greatest depth under it, going straight in."""
    step = model.step
    deep = math.ceil(thick / 2 / step) + 2
    wide_first = first - deep
    wide_shape = tuple(n + 2 * deep for n in region.shape)
    _bounded(wide_shape, spot.id)
    wide = _dense(model.grid, wide_first, wide_shape)
    solid = wide[deep:-deep, deep:-deep, deep:-deep]
    most = max((thick - spot.median) / 2, 0)
    ask = (region < 0) & (solid > -2 * step) & (solid < most + 2 * step)
    points = (np.argwhere(ask) + first) * step
    if not len(points):
        return np.full(region.shape, np.inf, np.float32)
    nearest = [tree.find_nearest(p) for p in points.tolist()]
    on = np.array([n[0] for n in nearest])
    out = np.array([n[1] for n in nearest])
    depth, within = np.zeros(len(points)), np.ones(len(points), bool)
    for number, down in enumerate(np.arange(step / 2, thick / 2 + step / 2, step / 2)):
        here = -_sample(wide, wide_first, step, on - out * down)
        within &= (here > 0) | (number == 0)  # stop where the ray leaves the model again
        depth = np.where(within, np.maximum(depth, here), depth)
    # the middle of a part is a peak of the distances, and a grid reads a peak up to half a step low
    grow = np.minimum(most, (thick - 2 * depth - step) / 2)
    off = np.full(region.shape, -step, np.float32)
    off[ask] = np.where(grow > LEAST_GROW_MM, grow, -step)
    # only the grown skin: what is outside the filled original shrunk by one step
    values = np.maximum(np.maximum(solid - off, region), -(solid + step))
    values[~ask] = np.maximum(values[~ask], step)
    return values


def _spread(cells, axes, keep):
    """Each cell joined with its neighbors along `axes` by `keep`: np.all shrinks the true cells,
    np.any grows them. What is outside the array is false."""
    for axis in axes:
        wide = np.pad(cells, [(1, 1) if a == axis else (0, 0) for a in range(cells.ndim)])
        cells = keep([wide.take(range(n, n + cells.shape[axis]), axis) for n in range(3)], axis=0)
    return cells


def _layers(solid, wide, most):
    """The new cells under the overhangs of `solid` (across, across, up), at most `most` layers
    deep. Going down, a layer gets the one above shrunk by a cell: the model counts as solid in
    that, so a fill stays joined to its wall. `wide` is the model taken half a cell large, so the
    shrunk layer still reaches the edge of an overhang."""
    new = np.zeros_like(solid)
    above, depth = wide[:, :, -1], np.zeros(solid.shape[:2], int)
    for k in range(solid.shape[2] - 2, -1, -1):
        # a cell stays with its four neighbors: no direction shrinks by more than one cell
        shrunk = _spread(above, (0,), np.all) & _spread(above, (1,), np.all)
        # a cell that grazes the model is as deep as the deepest of the five: its own column
        # starts to count late, where it leaves the wall
        wider = np.pad(depth, 1)
        deepest = np.max((depth, wider[:-2, 1:-1], wider[2:, 1:-1], wider[1:-1, :-2],
                          wider[1:-1, 2:]), axis=0)
        deepest = np.where(wide[:, :, k], deepest, depth)
        new[:, :, k] = shrunk & ~solid[:, :, k] & (deepest < most)
        depth = np.where(new[:, :, k], deepest + 1, 0)
        above = wide[:, :, k] | new[:, :, k]
    return new


class _Slopes:
    """The grid that fills are built on. It stands along `down`, its cells are half a step across
    and a little more down, so a slope of one cell each way is steeper than 45 degrees."""

    def __init__(self, step, down):
        up = -np.array(down, float)
        up /= np.linalg.norm(up)
        self.frame = np.stack((*np.linalg.svd(up[None])[2][1:], up))
        self.cell = np.array((step / 2, step / 2, step / 2 / FILL_SLOPE))

    def points(self, first, shape):
        """The middles of a box of cells, in the model's space."""
        return (np.indices(shape).reshape(3, -1).T + first) * self.cell @ self.frame

    def fills(self, model, fine, spot, fill, keeps, cutter):
        """For each patch of a spot: (first cell, the cells to add under it)."""
        step, grow = model.step, fill + .2
        for verts, tris in _patches(fine, spot.faces):
            local = verts @ self.frame.T
            pad = np.array((grow + 2 * step, grow + 2 * step, 3 * self.cell[2]))
            first = np.floor((local.min(0) - pad - (0, 0, fill)) / self.cell).astype(int)
            shape = tuple((np.ceil((local.max(0) + pad) / self.cell).astype(int)
                           - first + 1).tolist())
            corners = (first + np.array(list(np.ndindex(2, 2, 2)))
                       * (np.array(shape) - 1)) * self.cell @ self.frame
            low, box = _lattice(corners.min(0) - step, corners.max(0) + step, step)
            _bounded(shape, spot.id)
            _bounded(box, spot.id)
            points = self.points(first, shape)
            depth = _sample(_dense(model.grid, low, box), low, step, points).reshape(shape)
            new = _layers(depth < 0, depth < .7 * self.cell[0], int(fill / self.cell[2] + 1e-6))
            ask = np.flatnonzero(new)
            find = cut_check._tree(verts, tris).find_nearest
            near = np.array([find(p, grow)[0] is not None for p in points[ask].tolist()], bool)
            if len(near):
                near &= _sample(_dense(cutter.grid, low, box), low, step, points[ask]) > 0
            for centre, size in keeps:
                near &= np.linalg.norm(points[ask] - np.array(centre), axis=1) > size
            new.flat[ask[~near]] = False
            if new.any():
                yield first, new, depth

    def mesh(self, grid):
        """The surface of a grid of these cells, or None when nothing is inside."""
        corners, quads = surface_of(grid, 0)
        if not len(quads):
            return None
        corners, triangles = corners.astype(float) * self.cell @ self.frame, _triangles(quads)
        if _volume(corners, triangles).sum() < 0:
            triangles = triangles[:, ::-1]
        return _bmesh(corners, triangles)


class _Tool:
    """Signed distances on a grid, negative inside what will be cut away or added."""

    def __init__(self, step):
        self.step = step
        self.grid = vdb.FloatGrid(3 * step)
        self.grid.transform = vdb.createLinearTransform(voxelSize=step)

    def add(self, first, values):
        """Join in the lattice `values` from the index `first`."""
        limit = self.grid.background
        have = _dense(self.grid, first, values.shape)
        np.minimum(have, np.clip(values, -limit, limit), out=have, casting="unsafe")
        self.grid.copyFromArray(have, ijk=tuple(int(i) for i in first))

    def volume(self, model, inside, spot):
        """The volume of the tool that lies inside `model`, or outside it, for the spot of that
        number."""
        if not self.grid.activeVoxelCount():
            return 0.0
        low, high = (np.array(c) for c in self.grid.evalActiveVoxelBoundingBox())
        shape = tuple((high - low + 1).tolist())
        _bounded(shape, spot)
        chosen = _dense(self.grid, low, shape) < 0
        chosen &= (_dense(model.grid, low, shape) < 0) == inside
        return float(chosen.sum()) * self.step ** 3

    def mesh(self):
        """The surface as a BMesh, or None when nothing is inside."""
        points, quads = surface_of(self.grid, 0)
        return _bmesh(points, _triangles(quads)) if len(quads) else None


def _bmesh(points, tris):
    mesh = bpy.data.meshes.new("fab_detail")
    mesh.from_pydata(points.tolist(), [], tris.tolist())
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    bm.normal_update()
    return bm


def _patches(fine, faces):
    """(vertices, triangles) of each connected patch of the measuring mesh's `faces`."""
    verts, tris = fine
    corners = tris[faces]
    numbers = label(len(verts), corners.ravel(), np.roll(corners, -1, 1).ravel())[corners[:, 0]]
    for number in np.unique(numbers):
        used, local = np.unique(corners[numbers == number], return_inverse=True)
        yield verts[used], local.reshape(-1, 3)


def _regions(model, fine, spot, radius, growth, keeps):
    """For each patch of a spot: (first index, signed distance to its region, standoff).

    The region is the patch's faces and the model inside them where it stands off the body opened
    by `radius`, grown by `growth`, less every keep ball."""
    step = model.step
    for verts, tris in _patches(fine, spot.faces):
        pad = growth + 3 * step
        first, shape = _lattice(verts.min(0) - pad, verts.max(0) + pad, step)
        _bounded(shape, spot.id)
        solid = _dense(model.grid, first, shape)
        stand = model.standoff(radius, first, shape)
        within = (solid < 0) & (stand > 0)
        ask = within | (np.abs(solid) <= growth + step)
        points = (np.argwhere(ask) + first) * step
        find = cut_check._tree(verts, tris).find_nearest
        limit = max(growth, model.reach) + step
        found = (find(p, limit)[3] for p in points.tolist())
        apart = np.full(shape, np.inf, np.float32)
        apart[ask] = np.fromiter((np.inf if d is None else d for d in found), np.float32,
                                 len(points))
        region = apart - growth
        part = within & (apart <= step - solid)  # the nearest surface is one of these faces
        region[part] = np.minimum(region[part], np.maximum(solid, -stand)[part])
        for centre, size in keeps:
            away = np.linalg.norm(points - np.array(centre), axis=1)
            region[ask] = np.maximum(region[ask], size - away)
        yield first, region, stand


# ------------------------------------------------------------------ fixes

def allowed(spot, fix):
    """The reason `fix` does not suit `spot`, or None."""
    if fix not in FIXES:
        return "unknown fix"
    if fix not in SUITS[spot.kind]:
        return f"{fix} does not suit a {spot.kind} spot"
    if fix in ("flatten", "remove") and spot.holds_mm3 > HEAVY_MM3:
        return f"this {spot.kind} holds something heavier; thicken it, not cut it"
    return None


def _opening(spot, sizes):
    """The size that the body is opened by for a spot: what is thinner is the detail."""
    return sizes.slender if spot.kind in ("slender", "neck") else sizes.tip


def inside(regions, points):
    """Which of the points (n, 3) lie where a spot may have changed the surface."""
    points = np.asarray(points, float)
    out = np.zeros(len(points), bool)
    for _, grid in regions:
        step = grid.transform.voxelSize()[0]
        low, high = (np.array(c) for c in grid.evalActiveVoxelBoundingBox())
        near = np.flatnonzero(((points >= low * step) & (points <= high * step)).all(1))
        if len(near):
            values = _dense(grid, low, tuple((high - low + 1).tolist()))
            out[near] |= _sample(values, low, step, points[near]) < REGION_STEPS * step
    return out


def _region(tool, step):
    """The level set of a tool's mesh. `inside` reads it as two steps larger."""
    return level(*cut_check._arrays(tool), step, (REGION_STEPS + 2) * step)


def _loose_bits(bm):
    """{points: vertex indices} of each separate shell that holds up to SPECK_MM3, a cavity or a
    void counted by its size."""
    verts, tris = cut_check._arrays(bm)
    shell = label(len(verts), tris.ravel(), np.roll(tris, -1, 1).ravel())
    volumes = np.bincount(shell[tris[:, 0]], _volume(verts, tris), shell.max() + 1)
    small = np.flatnonzero(np.abs(volumes) <= SPECK_MM3)
    of_small = np.flatnonzero(np.isin(shell, small))
    of_small = of_small[np.argsort(shell[of_small], kind="stable")]
    _, starts = np.unique(shell[of_small], return_index=True)
    return {frozenset(map(tuple, verts[part].tolist())): part.tolist()
            for part in np.split(of_small, starts[1:]) if len(part)}


def _owner(points, choices, fine, regions):
    """The spot that set a loose bit free: the one whose regions hold most of its points, and
    when none holds any, the nearest one."""
    ids = [c.spot.id for c in choices]
    held = [inside([r for r in regions if r[0] == i], points).sum() for i in ids]
    if max(held):
        return ids[int(np.argmax(held))]
    verts, tris = fine
    middle = points.mean(0)
    apart = [np.linalg.norm(verts[tris[c.spot.faces]] - middle, axis=2).min() for c in choices]
    return ids[int(np.argmin(apart))]


def _note_bits(regions, bits, choices, fine, step):
    """Give each deleted bit a region of its own, so that what it took away is accounted for."""
    for verts, tris in bits:
        spot = _owner(verts, choices, fine, regions)
        regions.append((spot, level(verts, tris, step, (REGION_STEPS + 2) * step)))


def apply(bm, found, choices, sizes, down, keeps=(), boolean=None):
    """The mesh with each chosen fix, as a `Fixed`. `bm` is not changed. In a ball of `keeps`
    nothing changes, but a loose bit that a fix sets free is deleted there too: it cannot print.
    `boolean(bm, cutter_bm, operation)` returns the new mesh."""
    for choice in choices:
        reason = allowed(choice.spot, choice.fix)
        if reason is None and choice.fix == "fill" and choice.face:
            reason = "no fill goes under a face"
        if reason:
            raise DetailFailed(f"spot {choice.spot.id}: {reason}")
    step = found.grid_mm
    reach = max(sizes.tip, sizes.slender, sizes.thick) / 2 + 3 * step
    cuts_to = [c for c in choices if c.fix in ("flatten", "remove")]
    model = _Model(bm, step, reach)
    removed = dict.fromkeys((c.spot.id for c in choices), 0.0)
    cutter, regions = _Tool(step), []
    flat = _flat_faces(bm, sizes.tip) if any(c.fix == "flatten" for c in cuts_to) else None
    for choice in cuts_to:
        spot, own = choice.spot, _Tool(step)
        if choice.fix == "remove":
            opening = _opening(spot, sizes)
            relief = REMOVE_RELIEF_MM
        elif choice.face:
            opening, relief = sizes.face_tip, sizes.face_relief
        else:
            opening, relief = sizes.tip, sizes.relief
        for first, region, stand in _regions(model, found.fine, spot, opening / 2, CUT_GROW_MM,
                                             keeps):
            values = np.maximum(region, relief - stand)
            if choice.fix == "flatten":
                smooth = model.smooth_standoff(opening / 2, first, region.shape)
                # only what also stands well off the first opened body: a sturdy part never does,
                # and where the smoother body is missing this alone sets the height
                guard = max(step, relief - BUMP_MM)
                values = np.maximum(np.maximum(region, relief - smooth), guard - stand)
                if flat is not None:
                    values = _clear_of(flat, first, values, step)
            own.add(first, values)
            cutter.add(first, values)
        removed[spot.id] = own.volume(model, True, spot.id)
        if (tool := own.mesh()) is not None:
            regions.append((spot.id, _region(tool, step)))

    out, tool, specks = bm.copy(), cutter.mesh(), 0
    if tool is not None:
        out, bits = _combined(boolean, out, tool, "DIFFERENCE")
        _note_bits(regions, bits, cuts_to, found.fine, step)
        specks = len(bits)
    # additions come from the trimmed model, so they never bring a trimmed tuft back
    solid, added = _Tool(step), dict.fromkeys((c.spot.id for c in choices), 0.0)
    solid_spots = set()  # the spots that the solid shape holds something of
    adds = [c for c in choices if c.fix in ("fill", "thicken", "solid")]
    if adds:
        trimmed = model if tool is None else _Model(out, step, reach)
        tree, skin = _outer(out), _Tool(step)
        slopes, fills = _Slopes(step, down), vdb.FloatGrid(1.0)
        for choice in adds:
            spot, own = choice.spot, _Tool(step)
            if choice.fix == "fill":
                mine = vdb.FloatGrid(1.0)
                for first, new, filled in slopes.fills(trimmed, found.fine, spot, sizes.fill,
                                                       keeps, cutter):
                    # a cell into the model, so the union leaves no skin between them
                    under = new
                    for _ in range(3):  # far enough in that the two surfaces cross cleanly
                        under = _spread(under, (0, 1), np.any)
                        under[:, :, 1:] |= under[:, :, :-1].copy()  # and up, never down
                    under &= (filled < 0) & (filled > -3 * step)
                    # blurred together with the model, so the edge of an overhang is not rounded off
                    near = new | under
                    for _ in range(2):
                        near = _spread(near, (0, 1), np.any)
                    values = _blur(np.where(new | (filled < 0), -.5, .5).astype(np.float32))
                    values -= FILL_SWELL  # the blur rounds the fill's corners in
                    values[~near] = .5
                    if keeps:  # the blur reaches a little way back into a keep ball
                        points = slopes.points(first, new.shape)
                        for centre, size in keeps:
                            away = np.linalg.norm(points - np.array(centre), axis=1)
                            values[away.reshape(new.shape) <= size] = .5
                    for grid in (fills, mine):
                        have = _dense(grid, first, values.shape)
                        np.minimum(have, values, out=have, casting="unsafe")
                        grid.copyFromArray(have, ijk=tuple(int(i) for i in first))
                    added[spot.id] += float(new.sum() * slopes.cell.prod())
                if (tool := slopes.mesh(mine)) is not None:
                    regions.append((spot.id, _region(tool, step)))
                continue
            grow = CUT_GROW_MM
            if choice.fix == "thicken":
                grow = max((sizes.thick - spot.median) / 2, 0) + .2
            for first, region, _ in _regions(trimmed, found.fine, spot,
                                             _opening(spot, sizes) / 2, grow, keeps):
                if choice.fix == "solid":
                    solid.add(first, region)
                    if (region < 0).any():
                        solid_spots.add(spot.id)
                    continue
                values = _skin(trimmed, tree, spot, first, region, sizes.thick)
                values = np.maximum(values, -_dense(cutter.grid, first, region.shape))
                own.add(first, values)
                skin.add(first, values)
            added[spot.id] = own.volume(trimmed, False, spot.id)
            if choice.fix == "thicken" and (tool := own.mesh()) is not None:
                regions.append((spot.id, _region(tool, step)))
        for grown, fix in ((skin.mesh(), "thicken"), (slopes.mesh(fills), "fill")):
            if grown is not None:
                out, bits = _combined(boolean, out, grown, "UNION")
                _note_bits(regions, bits, [c for c in adds if c.fix == fix], found.fine, step)
    rows = [{"id": c.spot.id, "fix": c.fix, "face": c.face,
             "removed_mm3": round(removed[c.spot.id], 2), "added_mm3": round(added[c.spot.id], 2)}
            for c in choices]
    return Fixed(out, solid.mesh(), regions, rows, specks, solid_spots)


def _combined(boolean, bm, tool, operation):
    """(the boolean of the two, the (vertices, triangles) of each loose bit it made, which are
    deleted from it).

    A bit up to SPECK_MM3 that was not a shell of its own before is deleted: a speck that a trim
    cuts loose, a sliver that hung by a point, or a void that an added skin closed off."""
    before = _loose_bits(bm)
    out = boolean(bm, tool, operation)
    made = [part for points, part in _loose_bits(out).items() if points not in before]
    bits = []
    if made:
        verts, tris = cut_check._arrays(out)
        for part in made:
            used, local = np.unique(tris[np.isin(tris[:, 0], part)], return_inverse=True)
            bits.append((verts[used], local.reshape(-1, 3)))
        out.verts.ensure_lookup_table()
        bmesh.ops.delete(out, context="VERTS",
                         geom=[out.verts[i] for part in made for i in part])
    if not cuts.closed(out):
        raise DetailFailed("a fix left the mesh open")
    return out, bits

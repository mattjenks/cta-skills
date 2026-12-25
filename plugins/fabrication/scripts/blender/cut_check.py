"""Judge the pieces of a cut against the uncut model. Runs inside Blender.

1 Blender unit = 1 mm. Meshes are BMesh and are not changed. A face, as in cuts, is a point on a
planned cut face and its unit normal, pointing at the part.
"""
import itertools
import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import cuts

LIMIT_MM = 0.1
SPACING_MM = 0.5
SAMPLES_MAX = 400_000
SPOTS_MAX = 20

FAR_MM = 1e9  # a search with no limit
GRID_MAX = 2_000_000  # grid points of one mesh; over this the grid coarsens
SPOT_CUBE_MM = 2.0
PROBE_MM = 0.02  # how far off the surface its outer side is read
CRUMB_MM3 = 1.0
SWING_SPACING_MM = 0.25
SWING_CELL_MM = 0.5
SWING_STEP_DEG = 2.0
SWING_STEP_MIN_DEG = 0.25
SWING_TRAVEL_MM = 1.0  # of the farthest point, in one step
_ROW = 1 << 32  # joins a cell's two numbers into one
_NEIGHBORS = np.array([r * _ROW + h for r in (-1, 0, 1) for h in (-1, 0, 1)])


# ------------------------------------------------------------------ samples

def _arrays(bm):
    """(vertices (n, 3), triangles (m, 3)) of a mesh."""
    bm.verts.index_update()
    verts = np.array([v.co[:] for v in bm.verts], float).reshape(-1, 3)
    tris = np.array([[loop.vert.index for loop in t] for t in bm.calc_loop_triangles()], int)
    return verts, tris.reshape(-1, 3)


def _tree(verts, tris):
    return BVHTree.FromPolygons(verts.tolist(), tris.tolist())


def _runs(counts):
    """(which run, place in the run) for runs of `counts` items laid end to end."""
    which = np.repeat(np.arange(len(counts)), counts)
    return which, np.arange(len(which)) - np.repeat(np.cumsum(counts) - counts, counts)


def _grid(corners, spacing):
    """(points, triangle of each) filling the triangles (m, 3, 3) with rows no more than
    `spacing` apart, along the longest side of each."""
    sides = np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2)
    first = sides.argmax(1)
    every = np.arange(len(corners))
    a, b, c = (corners[every, (first + i) % 3] for i in range(3))
    long = sides[every, first]
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    rows = np.ceil(area / np.maximum(long, 1e-12) / spacing).astype(int)
    rows = np.maximum(rows, 1)
    of, row = _runs(rows + 1)
    up = (row / rows[of])[:, None]
    start = a[of] + (c - a)[of] * up
    end = b[of] + (c - b)[of] * up
    steps = np.ceil(long[of] * (1 - up[:, 0]) / spacing).astype(int)
    line, place = _runs(steps + 1)
    along = (place / np.maximum(steps[line], 1))[:, None]
    return start[line] + (end - start)[line] * along, of[line]


def _grid_counts(corners, spacing):
    """About how many points _grid makes for each triangle, from its area and longest side."""
    long = np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2).max(1)
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0],
                                   corners[:, 2] - corners[:, 0]), axis=1) / 2
    return area / spacing ** 2 + 2 * long / spacing + 3


def _fill(verts, tris):
    """(face centres and grid points, the triangle of each, the grid spacing used)."""
    corners = verts[tris]
    spacing = SPACING_MM
    longest = np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2).max(1, initial=0)
    which = np.flatnonzero(longest > spacing)
    large = corners[which]
    # a triangle no larger than the spacing needs no grid, so a coarser grid also has fewer of them
    while _grid_counts(large, spacing).sum() > GRID_MAX:
        spacing *= 1.25
        which = np.flatnonzero(longest > spacing)
        large = corners[which]
    centres, of = corners.mean(1), np.arange(len(tris))
    if not len(large):
        return centres, of, spacing
    points, on = _grid(large, spacing)
    return np.concatenate((centres, points)), np.concatenate((of, which[on])), spacing


def _thin(points):
    """(the indices of one point a cube, the cube's side), at most SAMPLES_MAX of them."""
    side = SPACING_MM
    keep = np.arange(len(points))
    while len(keep) > SAMPLES_MAX:
        cubes = np.floor(points / side).astype(np.int64)
        _, keep = np.unique(cubes @ (1 << 42, 1 << 21, 1),
                            return_index=True)
        if len(keep) <= SAMPLES_MAX:
            return np.sort(keep), side
        side *= 1.25
    return keep, side


def _near(trees, points, reach):
    """The distance from each point to each tree, shape (len(points), len(trees)); inf when it is
    over `reach`."""
    out = np.full((len(points), len(trees)), np.inf)
    listed = points.tolist()
    for i, tree in enumerate(trees):
        found = (tree.find_nearest(p, reach)[3] for p in listed)
        out[:, i] = np.fromiter((np.inf if d is None else d for d in found), float, len(listed))
    return out


def _depths(points, faces):
    """The least distance of each point to the planned faces, negative on the body's side."""
    return np.min([(points - np.array(co)) @ np.array(normal) for co, normal in faces], axis=0)


def _samples(meshes, gap, faces, trees):
    """(sample points of the meshes, the source of each, the final spacing).

    A source of 0 or more is a vertex; below 0 it is the triangle -1 - source. It only means
    something when `meshes` holds one mesh.

    Vertices are always kept. Face centres and grid points are thinned, except near the cut faces:
    within gap + 1 mm of a planned face, or, with no plan, of two pieces.
    """
    verts, others, of, spacing = [], [], [], SPACING_MM
    for points, tris in meshes:
        filled, on, used = _fill(points, tris)
        verts.append(points)
        others.append(filled)
        of.append(-1 - on)
        spacing = max(spacing, used)
    verts, others, of = (np.concatenate(found) for found in (verts, others, of))
    if len(others) > SAMPLES_MAX:
        reach = gap + 1
        if faces:
            close = np.abs(_depths(others, faces)) <= reach
        elif len(trees) > 1:
            close = np.sort(_near(trees, others, reach), axis=1)[:, 1] <= reach
        else:
            close = np.zeros(len(others), bool)
        far = others[~close]
        keep, side = _thin(far)
        others = np.concatenate((others[close], far[keep]))
        of = np.concatenate((of[close], of[~close][keep]))
        spacing = max(spacing, side)
    return np.concatenate((verts, others)), np.concatenate((np.arange(len(verts)), of)), spacing


# ------------------------------------------------------------------ spots

def _clusters(points, side):
    """The indices of the points, grouped by touching cubes."""
    cubes = {}
    for i, cube in enumerate(map(tuple, np.floor(points / side).astype(int).tolist())):
        cubes.setdefault(cube, []).append(i)
    around = list(itertools.product((-1, 0, 1), repeat=3))
    while cubes:
        cube, found = cubes.popitem()
        stack = [cube]
        while stack:
            x, y, z = stack.pop()
            for dx, dy, dz in around:
                other = (x + dx, y + dy, z + dz)
                if other in cubes:
                    found.extend(cubes.pop(other))
                    stack.append(other)
        yield found


def _spots(kind, points, off):
    out = []
    for found in _clusters(points, SPOT_CUBE_MM):
        inside = points[found]
        worst = found[int(np.argmax(off[found]))]
        out.append({"kind": kind, "at": points[worst].tolist(),
                    "size_mm": (inside.max(0) - inside.min(0)).tolist(),
                    "worst_mm": float(off[worst])})
    return out


# ------------------------------------------------------------------ surface

def _oriented(bm, shift):
    """A copy centred on `shift` with every closed shell's faces turned the right way."""
    out = cuts.centred(bm, shift)
    cuts.orient(out)
    return out


def _cavity_tree(bm):
    """The tree of an oriented mesh's cavities, or None."""
    found = [f for shell in cuts._shells(list(bm.faces)) if cuts._volume(shell) < 0 for f in shell]
    if not found:
        return None
    return cuts._solid(found).tree


def _normals(model, mesh, sources):
    """The outward normal at each sample: its vertex's, or its triangle's."""
    verts, tris = mesh
    out = np.zeros((len(sources), 3))
    on_face = sources < 0
    a, b, c = (verts[tris[-1 - sources[on_face], i]] for i in range(3))
    out[on_face] = np.cross(b - a, c - a)
    model.verts.ensure_lookup_table()
    out[~on_face] = np.array([model.verts[i].normal[:] for i in sources[~on_face]]).reshape(-1, 3)
    return out / np.maximum(np.linalg.norm(out, axis=1), 1e-30)[:, None]


def _inner_folds(uncut, solid_uncut, points, normals):
    """Which of the missing points lie on surface inside the model, so no piece has to hold them.

    Such a point has the model on its outer side too. One with open air there is never healed
    away; one with no normal to tell by is judged.
    """
    out = np.zeros(len(points), bool)
    beside = points + normals * PROBE_MM
    maybe = [i for i, (probe, normal) in enumerate(zip(beside.tolist(), normals))
             if not normal.any() or not cuts.is_outside(solid_uncut, Vector(probe))]
    if not maybe:
        return out
    healed = cuts.heal(uncut)
    solid_healed = cuts.solid_of(healed)
    cavities = _cavity_tree(uncut)
    for i in maybe:
        point = Vector(points[i])
        nearest = solid_healed.tree.find_nearest(point)
        out[i] = (nearest[3] > LIMIT_MM and not cuts.is_outside(solid_healed, point)
                  and (cavities is None or cavities.find_nearest(point, 1e-3)[0] is None))
    healed.free()
    return out


def surface(uncut, pieces, gap, faces=None):
    """Where the pieces' surface and the uncut surface part by more than LIMIT_MM."""
    low, high = cuts._bounds(uncut.verts)
    centre = (Vector(low) + Vector(high)) / 2
    shift = np.array(centre)
    model = _oriented(uncut, centre)
    planes = [(Vector(co) - centre, Vector(normal).normalized()) for co, normal in faces or ()]
    meshes = [(v - shift, t) for v, t in map(_arrays, pieces)]
    trees = [_tree(*mesh) for mesh in meshes]
    model_solid = cuts.solid_of(model)

    # added: a piece's surface off the uncut surface, outward
    points, _, spacing = _samples(meshes, gap, planes, trees)
    off = _near([model_solid.tree], points, FAR_MM)[:, 0]
    far = np.flatnonzero(off > LIMIT_MM)
    far = far[[cuts.is_outside(model_solid, Vector(p)) for p in points[far].tolist()]]
    added = _spots("added", points[far] + shift, off[far])

    # missing: uncut surface that no piece holds
    mesh = _arrays(model)
    points, sources, used = _samples([mesh], gap, planes, trees)
    spacing = max(spacing, used)
    apart = np.sort(_near(trees, points, FAR_MM), axis=1)
    lost = apart[:, 0] > LIMIT_MM
    second = apart[:, 1] if len(trees) > 1 else np.full(len(points), np.inf)
    if planes:
        planned = ((np.abs(_depths(points, planes)) <= gap / 2 + .001)
                   & (second <= 3 * gap + LIMIT_MM))
    else:
        planned = apart[:, 0] + second <= gap + 2 * LIMIT_MM
    excused = points[lost & planned] + shift
    left = np.flatnonzero(lost & ~planned)
    if len(left):
        normals = _normals(model, mesh, sources[left])
        left = left[~_inner_folds(model, model_solid, points[left], normals)]
    missing = _spots("missing", points[left] + shift, apart[left, 0])

    spots = sorted(added + missing, key=lambda s: -s["worst_mm"])
    return {"spots": [{"id": n, **s} for n, s in enumerate(spots[:SPOTS_MAX], 1)],
            "spots_total": len(spots), "spacing_mm": spacing, "excused": excused.tolist()}


# ------------------------------------------------------------------ outline

def _dilate(mask, radius):
    """The mask grown by a disc of `radius` pixels."""
    k = int(radius + 1e-9)
    height, width = mask.shape
    sums = np.zeros((height, width + 1), np.int32)
    np.cumsum(mask, axis=1, out=sums[:, 1:], dtype=np.int32)
    out, rows, x = np.zeros_like(mask), {}, np.arange(width)
    for dy in range(-k, k + 1):
        half = int(math.sqrt(max(radius ** 2 - dy * dy, 0)) + 1e-9)
        if half not in rows:
            high, low = np.minimum(x + half + 1, width), np.maximum(x - half, 0)
            rows[half] = sums[:, high] > sums[:, low]
        out[max(dy, 0):height + min(dy, 0)] |= rows[half][max(-dy, 0):height + min(-dy, 0)]
    return out


def _close(mask, radius):
    pad = int(radius) + 2
    grown = _dilate(np.pad(mask, pad), radius)
    return ~_dilate(~grown, radius)[pad:-pad, pad:-pad]


def _full(mask, side):
    """Which side x side windows are wholly set."""
    sums = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), np.int32)
    sums[1:, 1:] = mask.cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    return (sums[side:, side:] - sums[:-side, side:] - sums[side:, :-side]
            + sums[:-side, :-side])


def _squares(mask, side):
    """The pixels of the mask that some side x side square of it covers."""
    full = _full(mask, side) == side * side
    return _full(np.pad(full, side - 1), side) > 0


def _areas(mask):
    """(pixel count, (x, y) of one of its pixels) for each connected area of the mask.

    Pixels that touch by a side or a corner are connected.
    """
    steps = np.diff(np.pad(mask.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    rows, starts = (found.tolist() for found in np.nonzero(steps == 1))
    ends = np.nonzero(steps == -1)[1].tolist()  # one past the last pixel of each run
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    above = 0  # the first run that the run in hand may still touch from the row above
    for i, row in enumerate(rows):
        while rows[above] < row - 1 or (rows[above] == row - 1 and ends[above] < starts[i]):
            above += 1
        j = above
        while rows[j] == row - 1 and starts[j] <= ends[i]:
            parent[root(j)] = root(i)
            j += 1
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(root(i), []).append(i)
    out = []
    for runs in groups.values():
        y, first, end = (np.array([values[i] for i in runs]) for values in (rows, starts, ends))
        count = end - first
        cx = ((first + end - 1) / 2 * count).sum() / count.sum()
        cy = (y * count).sum() / count.sum()
        x = np.clip(round(cx), first, end - 1)
        nearest = np.argmin((x - cx) ** 2 + (y - cy) ** 2)
        out.append((int(count.sum()), (int(x[nearest]), int(y[nearest]))))
    return out


def outline(uncut_mask, pieces_mask, mm_per_px, gap, excused_px):
    """The area the pieces' picture has beyond the uncut one and the area it lacks, in all and
    for each connected area, largest first."""
    radius = (gap / 2 + LIMIT_MM) / mm_per_px
    side = int(LIMIT_MM / mm_per_px + 1e-9) + 2
    pad = int(radius) + side
    used = uncut_mask | pieces_mask
    if not used.any():
        return {"added_mm2": 0.0, "missing_mm2": 0.0, "areas": []}
    rows, cols = np.flatnonzero(used.any(1)), np.flatnonzero(used.any(0))
    corner = np.array((cols[0] - pad, rows[0] - pad))  # of the working picture, as x, y
    crop = (slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1))
    uncut, pieces = (np.pad(m[crop], pad) for m in (uncut_mask, pieces_mask))

    added = _squares(pieces & ~uncut, side)
    missing = uncut & ~_close(pieces, radius)
    spots = np.floor(np.asarray(excused_px, float).reshape(-1, 2)).astype(int) - corner
    spots = spots[((spots >= 0) & (spots < uncut.shape[::-1])).all(1)]
    if len(spots):
        planned = np.zeros_like(missing)
        planned[spots[:, 1], spots[:, 0]] = True
        missing &= ~_dilate(planned, radius)
    missing = _squares(missing, side)

    areas = [{"kind": kind, "mm2": count * mm_per_px ** 2,
              "at_px": [int(x + corner[0]), int(y + corner[1])]}
             for kind, found in (("added", added), ("missing", missing))
             for count, (x, y) in _areas(found)]
    return {"added_mm2": float(added.sum()) * mm_per_px ** 2,
            "missing_mm2": float(missing.sum()) * mm_per_px ** 2,
            "areas": sorted(areas, key=lambda area: -area["mm2"])}


# ------------------------------------------------------------------ pieces

def _shell_volumes(bm):
    """The volume of each shell of an oriented copy; a cavity's is negative."""
    out = bm.copy()
    cuts.orient(out)
    found = [cuts._volume(shell) for shell in cuts._shells(list(out.faces))]
    out.free()
    return found


def solid(pieces, uncut):
    """For each piece: whether it is closed, its bodies and crumbs, and a verdict."""
    low, high = cuts._bounds(uncut.verts)
    centre = (Vector(low) + Vector(high)) / 2
    allowed = sum(v >= 0 for v in _shell_volumes(cuts.centred(uncut, centre)))
    out = []
    for piece in pieces:
        bodies = [v for v in _shell_volumes(cuts.centred(piece, centre)) if v >= 0]
        found = {"closed": cuts.closed(piece), "bodies": len(bodies),
                 "crumbs": sum(v < CRUMB_MM3 for v in bodies)}
        good = found["closed"] and len(bodies) <= allowed and not found["crumbs"]
        out.append({**found, "verdict": "pass" if good else "fail"})
    return out


def overlap(pieces):
    """The first place two pieces share space deeper than LIMIT_MM, or None."""
    verts = np.concatenate([_arrays(bm)[0] for bm in pieces])
    shift = (verts.min(0) + verts.max(0)) / 2
    meshes = [(v - shift, t) for v, t in map(_arrays, pieces)]
    trees = [_tree(*mesh) for mesh in meshes]
    samples = [_samples([mesh], 0, None, trees)[0] for mesh in meshes]
    for i, j in itertools.permutations(range(len(pieces)), 2):
        other = cuts.solid_of(_oriented(pieces[j], Vector(shift)))
        low, high = meshes[j][0].min(0), meshes[j][0].max(0)
        points = samples[i][((samples[i] > low) & (samples[i] < high)).all(1)]
        deep = _near([other.tree], points, FAR_MM)[:, 0]
        for n in np.flatnonzero(deep > LIMIT_MM):
            if not cuts.is_outside(other, Vector(points[n])):
                return {"pieces": [i, j], "at": (points[n] + shift).tolist(),
                        "depth_mm": float(deep[n])}
    return None


# ------------------------------------------------------------------ swing

def _turn(points, axis, degrees):
    """The points turned about the unit axis through the origin."""
    angle = math.radians(degrees)
    return (points * math.cos(angle) + np.cross(axis, points) * math.sin(angle)
            + np.outer(points @ axis, axis) * (1 - math.cos(angle)))


def _cells(points, axis):
    """The (distance from the axis, height along it) cell of each point, as one number. A turn
    changes neither."""
    height = points @ axis
    radius = np.linalg.norm(points - np.outer(height, axis), axis=1)
    return (np.floor(radius / SWING_CELL_MM).astype(np.int64) * _ROW
            + np.floor(height / SWING_CELL_MM).astype(np.int64))


def _sweep(corners, axis):
    """(cells the triangles' samples fill, their triangle) a chunk at a time, the samples no more
    than SWING_SPACING_MM apart."""
    size = np.concatenate(([0], np.cumsum(_grid_counts(corners, SWING_SPACING_MM))))
    start = 0
    while start < len(corners):
        stop = max(int(np.searchsorted(size, size[start] + GRID_MAX)), start + 1)
        points, of = _grid(corners[start:stop], SWING_SPACING_MM)
        yield _cells(points, axis), of + start
        start = stop


def _reached(corners, axis, marked):
    """Which triangles have a sample in a marked cell."""
    out = np.zeros(len(corners), bool)
    for cells, of in _sweep(corners, axis):
        out[of[np.isin(cells, marked)]] = True
    return out


def _angles(sign, step, lo, hi):
    """Rest, then every step outward on one side as far as the range goes, with `lo` and `hi`
    themselves."""
    end = max(sign * lo, sign * hi, 0)
    inner = [step * i for i in range(math.ceil(end / step))]
    return [sign * a for a in sorted({0, end, *inner, *(sign * a for a in (lo, hi)
                                                          if sign * a > 0)})]


def _touch_at(turned, tree):
    """The point of a turned triangle nearest the other surface."""
    points = _grid(turned[None], SWING_SPACING_MM)[0]
    return points[np.argmin(_near([tree], points, FAR_MM)[:, 0])]


def swing(moving, others, point, axis, lo, hi):
    """Turn `moving` about the axis through `point` from rest to `lo` and to `hi` degrees, and
    report the first angle on each side where its surface crosses another piece's."""
    origin, axis = np.array(point, float), np.array(axis, float)
    axis /= np.linalg.norm(axis)
    meshes = [_arrays(bm) for bm in others]
    still = np.concatenate([(v - origin)[t] for v, t in meshes])
    verts, tris = _arrays(moving)
    turning = (verts - origin)[tris]

    marked = np.unique(np.concatenate([np.unique(cells) for cells, _ in _sweep(still, axis)]))
    near = np.unique((marked[:, None] + _NEIGHBORS).ravel())
    turning = turning[_reached(turning, axis, near)]
    out = {"verdict": "pass", "touch_deg": [None, None], "at": None, "step_deg": SWING_STEP_DEG}
    if not len(turning):
        return out
    filled = np.unique(np.concatenate([np.unique(cells) for cells, _ in _sweep(turning, axis)]))
    still = still[_reached(still, axis, np.unique((filled[:, None] + _NEIGHBORS).ravel()))]

    corners = turning.reshape(-1, 3)
    reach = np.linalg.norm(corners - np.outer(corners @ axis, axis), axis=1).max()
    step = max(min(SWING_STEP_DEG, math.degrees(SWING_TRAVEL_MM / max(reach, 1e-9))),
               SWING_STEP_MIN_DEG)
    out["step_deg"] = step
    ids = np.arange(len(corners)).reshape(-1, 3)
    tree = _tree(still.reshape(-1, 3), np.arange(still.size // 3).reshape(-1, 3))
    touches = []
    for side, sign in enumerate((-1, 1)):
        for angle in _angles(sign, step, lo, hi):
            turned = _turn(corners, axis, angle)
            found = _tree(turned, ids).overlap(tree)
            if found:
                out["touch_deg"][side] = float(angle) + 0.0  # no -0.0
                touches.append((abs(angle), turned[ids[found[0][0]]]))
                break
    if touches:
        first = min(touches, key=lambda t: t[0])[1]
        out["verdict"], out["at"] = "fail", (_touch_at(first, tree) + origin).tolist()
    return out

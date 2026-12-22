"""Turn feature outlines drawn on pictures into one feature per mesh face. numpy only, no bpy.

Each view is an orthographic camera (see ops.view_camera). `table` is ops.face_table of the mesh,
`depth` holds per view a CELLS x CELLS array of ray distances along the view direction, measured from
the camera's target (-inf where the ray hits nothing), and `features` is the checked answer's list.
The base is the one feature with no outlines.
"""
import numpy as np

CELLS = 512  # the depth grid, both ways
FACING = 0.05  # a face is seen only when turned this much toward the camera
NEAR = 15  # pixels round an outline edge or an unsure line
UNSURE_WEIGHT = 0.25
WEIGHT_CAP = 4.0  # a close-up's pixels per mm over the front view's counts no higher than this
HALF = 0.5 - 1e-6  # a feature needs half the votes; the slack is float32 rounding
SURE = 0.6  # a winning share under this is unsure
RIVAL = 0.4  # as is a feature sitting on the winner with a share over this
SNAP_ANGLE = 10.0  # degrees
SNAP_PATCH = 0.01  # of the surface
SNAP_MAJORITY = 0.75
BASE_MIN_MM2 = 1.0
ISLAND = 0.01  # a base piece under this share of the features it touches is a hole in them
GRID = 8  # pixels: the cell of the grid that finds faces near an outline


# ------------------------------------------------------------------ flat geometry

def inside(points, x, y):
    """Which of the points (x, y) lie inside the closed polygon `points`, by the even-odd rule."""
    ring = np.asarray(points, dtype=np.float64)
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    out = np.zeros(x.shape, dtype=bool)
    box = np.nonzero((x >= ring[:, 0].min()) & (x <= ring[:, 0].max())
                     & (y >= ring[:, 1].min()) & (y <= ring[:, 1].max()))
    px, py = x[box], y[box]
    odd = np.zeros(px.shape, dtype=bool)
    for (x0, y0), (x1, y1) in zip(ring, np.roll(ring, -1, axis=0)):
        if y0 != y1:
            crosses = (y0 > py) != (y1 > py)
            odd ^= crosses & (px < x0 + (py - y0) * ((x1 - x0) / (y1 - y0)))
    out[box] = odd
    return out


def _segments(line, closed):
    """The (n, 2, 2) segments of a polyline, or of a polygon when `closed`."""
    pts = np.asarray(line, dtype=np.float64)
    if closed:
        return np.stack([pts, np.roll(pts, -1, axis=0)], axis=1)
    return np.stack([pts[:-1], pts[1:]], axis=1)


def _within(segments, x, y, reach):
    """Which points lie within `reach` of any segment."""
    out = np.zeros(len(x), dtype=bool)
    if not len(segments):
        return out
    lo = segments.reshape(-1, 2).min(axis=0) - reach
    hi = segments.reshape(-1, 2).max(axis=0) + reach
    pool = np.nonzero((x >= lo[0]) & (x <= hi[0]) & (y >= lo[1]) & (y <= hi[1]))[0]
    for a, b in segments:
        low, high = np.minimum(a, b) - reach, np.maximum(a, b) + reach
        pick = pool[(x[pool] >= low[0]) & (x[pool] <= high[0])
                    & (y[pool] >= low[1]) & (y[pool] <= high[1]) & ~out[pool]]
        d = b - a
        px, py = x[pick] - a[0], y[pick] - a[1]
        t = np.clip((px * d[0] + py * d[1]) / max(float(d @ d), 1e-12), 0.0, 1.0)
        out[pick] = (px - t * d[0]) ** 2 + (py - t * d[1]) ** 2 <= reach * reach
    return out


def _touching(tri, segments, size):
    """Which triangles (n, 3, 2) a segment crosses or lies inside. A coarse grid of the frame picks
    the candidates; the separating axis test decides."""
    out = np.zeros(len(tri), dtype=bool)
    cells = size // GRID + 1
    marked = np.zeros((cells, cells), dtype=np.int64)
    for a, b in segments:
        steps = int(np.abs(b - a).max() // (GRID / 2)) + 2
        at = a + (b - a) * np.linspace(0.0, 1.0, steps)[:, None]
        col, row = np.clip((at // GRID).astype(np.int64), 0, cells - 1).T
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                marked[np.clip(row + dy, 0, cells - 1), np.clip(col + dx, 0, cells - 1)] = 1
    total = np.zeros((cells + 1, cells + 1), dtype=np.int64)
    total[1:, 1:] = marked.cumsum(axis=0).cumsum(axis=1)
    lo, hi = tri.min(axis=1), tri.max(axis=1)
    c0, r0 = np.clip((lo // GRID).astype(np.int64), 0, cells - 1).T
    c1, r1 = np.clip((hi // GRID).astype(np.int64), 0, cells - 1).T
    pool = np.nonzero(total[r1 + 1, c1 + 1] - total[r0, c1 + 1] - total[r1 + 1, c0] + total[r0, c0])[0]
    for a, b in segments:
        low, high = np.minimum(a, b), np.maximum(a, b)
        pick = pool[(lo[pool, 0] <= high[0]) & (hi[pool, 0] >= low[0])
                    & (lo[pool, 1] <= high[1]) & (hi[pool, 1] >= low[1]) & ~out[pool]]
        if not len(pick):
            continue
        t = tri[pick]
        d = b - a
        side = d[0] * (t[:, :, 1] - a[1]) - d[1] * (t[:, :, 0] - a[0])
        apart = (side > 0).all(axis=1) | (side < 0).all(axis=1)  # the segment's line misses it
        for k in range(3):
            p, q, r = t[:, k], t[:, (k + 1) % 3], t[:, (k + 2) % 3]
            nx, ny = p[:, 1] - q[:, 1], q[:, 0] - p[:, 0]
            turn = np.sign(nx * (r[:, 0] - p[:, 0]) + ny * (r[:, 1] - p[:, 1]))
            sa = turn * (nx * (a[0] - p[:, 0]) + ny * (a[1] - p[:, 1]))
            sb = turn * (nx * (b[0] - p[:, 0]) + ny * (b[1] - p[:, 1]))
            apart |= (sa < 0) & (sb < 0)  # both ends beyond this edge
        out[pick] = ~apart
    return out


# ------------------------------------------------------------------ cameras

def _project(camera, points):
    """Pixel x and y (origin top left) and the depth along the view of 3D points (..., 3)."""
    rel = points - np.asarray(camera["target"], dtype=np.float64)
    per_mm = camera["size"] / camera["scale"]
    x = camera["size"] / 2 + (rel @ np.asarray(camera["right"])) * per_mm
    y = camera["size"] / 2 - (rel @ np.asarray(camera["up"])) * per_mm
    return x, y, rel @ np.asarray(camera["look"])


def _deepest(grid):
    """Per cell, the deepest ray of the 3 x 3 cells around it; rays that hit nothing are -inf."""
    pad = np.pad(np.asarray(grid, dtype=np.float64), 1, constant_values=-np.inf)
    rows = np.maximum(np.maximum(pad[:-2], pad[1:-1]), pad[2:])
    return np.maximum(np.maximum(rows[:, :-2], rows[:, 1:-1]), rows[:, 2:])


def _sight(camera, centre, normal, deepest):
    """Per face: pixel x, y, how much it faces the camera, whether its centre is in the frame and
    whether it is seen."""
    x, y, depth = _project(camera, centre)
    facing = -(normal @ np.asarray(camera["look"], dtype=np.float64))
    size = camera["size"]
    framed = (x >= 0) & (x < size) & (y >= 0) & (y < size)
    col = np.clip((x * CELLS / size).astype(np.int64), 0, CELLS - 1)
    row = np.clip((y * CELLS / size).astype(np.int64), 0, CELLS - 1)
    clear = depth <= deepest[row, col] + camera["scale"] / CELLS / 2
    return x, y, facing, framed, framed & clear & (facing > FACING)


def _outlines(features, view):
    """(feature index, outline index, outline) of the outlines drawn in `view`."""
    return [(f, k, outline) for f, feature in enumerate(features)
            for k, outline in enumerate(feature["outlines"]) if outline["view"] == view]


def _all_segments(found, key, closed):
    parts = [_segments(o[key], closed) for _, _, o in found if key in o]
    return np.concatenate(parts) if parts else np.empty((0, 2, 2))


def crossed(tri, centre, normal, views, depth, features):
    """Which faces (tri: n x 3 x 3 corners) an outline edge crosses or lies inside, in a view that
    sees them. A face whose centre is off the frame counts as seen there: it is too big to judge."""
    out = np.zeros(len(tri), dtype=bool)
    for name, camera in views.items():
        segments = _all_segments(_outlines(features, name), "points", True)
        if not len(segments) or not len(tri):
            continue
        _, _, facing, framed, seen = _sight(camera, centre, normal, _deepest(depth[name]))
        pick = np.nonzero((seen | (~framed & (facing > FACING))) & ~out)[0]
        x, y, _ = _project(camera, tri[pick])
        out[pick] = _touching(np.stack([x, y], axis=2), segments, camera["size"])
    return out


# ------------------------------------------------------------------ the vote

def _base(features):
    return next(f for f, feature in enumerate(features) if not feature["outlines"])


def _sits_on(features):
    """sits[a, b]: feature a sits on feature b, directly or through others. The base is left out:
    everything sits on it."""
    base = _base(features)
    index = {feature["name"]: f for f, feature in enumerate(features)}
    sits = np.zeros((len(features), len(features)), dtype=bool)
    for a in range(len(features)):
        below = features[a]["on"]
        while a != base and below is not None and index[below] != base:
            sits[a, index[below]] = True
            below = features[index[below]]["on"]
    return sits


def _area(points):
    p = np.asarray(points, dtype=np.float64)
    q = np.roll(p, -1, axis=0)
    return abs(float((p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]).sum())) / 2


def vote(table, views, depth, features):
    """Per face, the winning feature index and its share of the votes.

    A face is unseen (-1, share 0) when no view sees it. So is a face the vote gave the base while it
    was inside a feature's outline, hidden in that view (framed, not seen), and no view spoke on that
    feature for it: its neighbours decide.

    Also returns `support`, {(feature, outline): the faces inside that outline that voted for the
    feature}, and `near`, the faces within NEAR pixels of an outline edge in a view that sees them.
    Sets table["rival"]: per face, the largest share of a feature that sits on the winner.
    """
    count, total = table["count"], len(features)
    base, sits = _base(features), _sits_on(features)
    chain = sits | np.eye(total, dtype=bool)  # chain[a]: the features a vote for a counts for
    chain[:, base] = False
    votes = np.zeros((count, total), dtype=np.float32)
    speak = np.zeros((count, total), dtype=np.float32)
    support = {}
    near = np.zeros(count, dtype=bool)
    behind = np.zeros((count, total), dtype=bool)  # inside the feature's outline, hidden in its view
    seen_any = np.zeros(count, dtype=bool)
    front = views["front"]["scale"]
    for name, camera in views.items():
        x, y, facing, framed, seen = _sight(camera, table["centre"], table["normal"],
                                            _deepest(depth[name]))
        found = _outlines(features, name)
        hidden = np.nonzero(framed & ~seen)[0]
        for f, _, outline in found:
            behind[hidden[inside(outline["points"], x[hidden], y[hidden])], f] = True
        idx = np.nonzero(seen)[0]
        seen_any[idx] = True
        x, y = x[idx], y[idx]
        weight = facing[idx] ** 2 * min(front / camera["scale"], WEIGHT_CAP)
        weight[_within(_all_segments(found, "unsure", False), x, y, NEAR)] *= UNSURE_WEIGHT
        near[idx] |= _within(_all_segments(found, "points", True), x, y, NEAR)
        # which features hold each face, and the smallest outline of each that does
        held = sorted({f for f, _, _ in found})
        size = np.full((len(idx), len(held)), np.inf)
        within = []
        for f, k, outline in found:
            hit = inside(outline["points"], x, y)
            column = held.index(f)
            size[hit, column] = np.minimum(size[hit, column], _area(outline["points"]))
            within.append((f, k, hit))
        winner = np.full(len(idx), base, dtype=np.int64)
        if held:
            holds = np.isfinite(size)
            beaten = np.zeros_like(holds)  # a feature sitting on this one holds the face too
            for column, f in enumerate(held):
                above = [c for c, g in enumerate(held) if sits[g, f]]
                if above:
                    beaten[:, column] = holds[:, above].any(axis=1)
            size[beaten] = np.inf
            best = size.argmin(axis=1)
            hit = np.isfinite(size[np.arange(len(idx)), best])
            winner[hit] = np.asarray(held)[best[hit]]
        for f in range(total):
            voted = chain[winner, f]
            votes[idx[voted], f] += weight[voted]
            if f in held:  # a view that outlines f speaks on it for every face it sees
                speak[idx, f] += weight
            else:
                speak[idx[voted], f] += weight[voted]
        for f, k, hit in within:
            support[(f, k)] = idx[hit & chain[winner, f]]
    share = np.divide(votes, speak, out=np.zeros_like(votes), where=speak > 0)
    enough = share >= HALF
    beaten = np.zeros_like(enough)
    for f in range(total):
        above = np.nonzero(sits[:, f])[0]
        if len(above):
            beaten[:, f] = enough[:, above].any(axis=1)
    standing = np.where(enough & ~beaten, share, -1.0)
    best = standing.argmax(axis=1)
    won = standing[np.arange(count), best] >= 0
    label = np.where(won, best, base)
    winning = np.where(won, share[np.arange(count), best], 1.0 - share.max(axis=1))
    rival = np.zeros(count, dtype=np.float32)
    for f in range(total):
        above = np.nonzero(sits[:, f])[0]
        if len(above):
            mine = label == f
            rival[mine] = share[np.ix_(mine, above)].max(axis=1)
    table["rival"] = rival
    unseen = ~seen_any | ((label == base) & (behind & (speak == 0)).any(axis=1))
    label[unseen] = -1
    winning[unseen] = 0.0
    return label, winning, support, near


def unsure(label, share, table):
    """The seen faces (`label` and `share` as vote returned them) that the views disagree about."""
    return (label >= 0) & ((share < SURE) | (table["rival"] > RIVAL))


# ------------------------------------------------------------------ cleaning

def components(count, a, b):
    """A component id (from 0, in face order) per face, joining faces a[i] and b[i]."""
    root = np.arange(count)
    while True:
        ra, rb = root[a], root[b]
        apart = ra != rb
        if not apart.any():
            return np.unique(root, return_inverse=True)[1].reshape(-1)
        np.minimum.at(root, np.maximum(ra, rb)[apart], np.minimum(ra, rb)[apart])
        while True:
            nxt = root[root]
            if np.array_equal(nxt, root):
                break
            root = nxt


def _fill(label, table, base):
    """Give unseen faces the label of a seen neighbour, outward; what none reaches takes the base."""
    out = label.copy()
    a, b = table["fa"], table["fb"]
    while True:
        open_ = (out[a] < 0) | (out[b] < 0)
        a, b = a[open_], b[open_]
        into_b, into_a = (out[a] >= 0) & (out[b] < 0), (out[b] >= 0) & (out[a] < 0)
        if not (into_a.any() or into_b.any()):
            break
        targets = np.concatenate([b[into_b], a[into_a]])
        values = np.concatenate([out[a[into_b]], out[b[into_a]]])
        out[targets] = values
    out[out < 0] = base
    return out


def pieces(label, table):
    """A connected piece id per face: faces joined across shared edges that carry one label."""
    same = label[table["fa"]] == label[table["fb"]]
    return components(len(label), table["fa"][same], table["fb"][same])


def _snap(label, table, near):
    """In a small smooth patch that one label mostly holds, the faces near an outline edge take it.
    A connected piece wholly inside the patch keeps its own."""
    flat = table["angle"] < SNAP_ANGLE
    patch = components(len(label), table["fa"][flat], table["fb"][flat])
    area = table["area"]
    patch_area = np.bincount(patch, weights=area)
    holder = np.full(len(patch_area), -1, dtype=np.int64)
    for value in np.unique(label):
        held = np.bincount(patch, weights=area * (label == value), minlength=len(patch_area))
        holder[held >= SNAP_MAJORITY * patch_area] = value
    holder[patch_area > SNAP_PATCH * area.sum()] = -1
    piece = pieces(label, table)
    first = np.full(int(piece.max()) + 1, len(patch_area), dtype=np.int64)
    last = np.zeros_like(first)
    np.minimum.at(first, piece, patch)
    np.maximum.at(last, piece, patch)
    change = near & (holder[patch] >= 0) & (first != last)[piece]
    out = label.copy()
    out[change] = holder[patch][change]
    return out


def _strays(label, table, base, support):
    """Send the stray pieces of each label back to their surroundings.

    A piece of a feature stays when it is the feature's largest, or holds more (by area) of the faces
    that voted for one of its outlines than any other piece does. A base piece stays from 1 mm2,
    unless its area is under ISLAND times that of the features it touches, each counted once with all
    its pieces; the largest base piece is exempt from that.
    """
    piece = pieces(label, table)
    count = int(piece.max()) + 1
    area = np.bincount(piece, weights=table["area"], minlength=count)
    owner = np.zeros(count, dtype=np.int64)
    owner[piece] = label
    keep = (owner == base) & (area >= BASE_MIN_MM2)
    for value in np.unique(owner):
        if value != base:
            mine = np.nonzero(owner == value)[0]
            keep[mine[area[mine].argmax()]] = True
    for (f, _), faces in support.items():
        faces = faces[label[faces] == f]
        if len(faces):
            held = np.bincount(piece[faces], weights=table["area"][faces], minlength=count)
            keep[held.argmax()] = True
    pa, pb = piece[table["fa"]], piece[table["fb"]]
    border = pa != pb
    source = np.concatenate([pa[border], pb[border]])
    target = np.concatenate([pb[border], pa[border]])
    length = np.concatenate([table["weight"][border]] * 2)
    # every neighbour of a base piece is a feature piece; each feature it touches counts once, whole
    pairs = np.unique(np.stack([source, owner[target]], axis=1), axis=0)
    total = np.bincount(owner, weights=area)
    around = np.bincount(pairs[:, 0], weights=total[pairs[:, 1]], minlength=count)
    hole = (owner == base) & (area < ISLAND * around)
    if (owner == base).any():
        hole[np.where(owner == base, area, -1.0).argmax()] = False
    keep &= ~hole
    settled, kinds = keep.copy(), int(owner.max()) + 1
    while True:
        useful = ~settled[source] & settled[target]
        if not useful.any():
            break
        keys, which = np.unique(source[useful] * kinds + owner[target[useful]], return_inverse=True)
        shared = np.bincount(which.reshape(-1), weights=length[useful])
        order = np.lexsort((shared, keys // kinds))
        ends = np.nonzero(np.append(np.diff((keys // kinds)[order]) != 0, True))[0]
        chosen = keys[order[ends]]
        owner[chosen // kinds] = chosen % kinds
        settled[chosen // kinds] = True
    owner[~settled] = base
    return owner[piece]


def clean(label, table, features, support, near):
    """Fill the unseen faces, snap to smooth patches, then remove stray pieces."""
    base = _base(features)
    label = _fill(label, table, base)
    label = _snap(label, table, near)
    return _strays(label, table, base, support)

"""Judge a detail fix against the model it came from. Runs inside Blender.

Only the two meshes and the regions that the fix may change are read, never what the fix says
it did. 1 Blender unit = 1 mm. Meshes are BMesh and are not changed.
"""
import cut_check
import cuts
import details
import numpy as np

LIMIT_MM = 0.1  # the cutting engine alone moves a flawed mesh by up to 0.057 mm
LOOSE_MM3 = 1.0
CAVITY_SHARE = 0.001  # how much a cavity's volume may change
VOTES = 200  # vertices of a surface that are asked which earlier one they lie on
THICK_LEEWAY_MM = 0.2  # under the wanted thickness, and still thickened
GROUPS = {"tip": 0, "hanging": 0, "slender": 1, "neck": 1, "wall": 2}  # a fix may turn one kind


def _samples(verts, tris):
    """The vertices and face centres of a surface, and points across its large faces. A vertex
    of no face is no part of it."""
    return np.concatenate((verts[np.unique(tris)], cut_check._fill(verts, tris)[0]))


def _worst(meshes, regions):
    """(how far either mesh's surface outside the regions is from the other, where)."""
    worst, at = 0.0, None
    trees = [cut_check._tree(*mesh) for mesh in meshes]
    for mesh, other in zip(meshes, reversed(trees)):
        points = _samples(*mesh)
        points = points[~details.inside(regions, points)]
        if not len(points):
            continue
        off = cut_check._near([other], points, cut_check.FAR_MM)[:, 0]
        # a lost coordinate or an empty mesh leaves no distance: that is as far as can be
        off = np.nan_to_num(off, nan=cut_check.FAR_MM, posinf=cut_check.FAR_MM)
        n = int(off.argmax())
        if at is None or off[n] > worst:
            worst, at = float(off[n]), np.nan_to_num(points[n]).tolist()
    return worst, at


class _Shells:
    """The separate surfaces of a mesh: faces that share edges, cavities included.

    Read from the faces as they are: the triangles of a many-sided face can lie on one another's
    edges, and then they count wrong."""

    def __init__(self, bm):
        bm.verts.index_update()
        sizes = np.fromiter((len(f.verts) for f in bm.faces), int, len(bm.faces))
        corners = np.fromiter((v.index for f in bm.faces for v in f.verts), int, sizes.sum())
        starts = np.cumsum(sizes) - sizes
        face, place = cut_check._runs(sizes)
        after = corners[starts[face] + (place + 1) % sizes[face]]
        verts = len(bm.verts) + 1
        keys = np.minimum(corners, after) * verts + np.maximum(corners, after)
        _, first, of, uses = np.unique(keys, return_index=True, return_inverse=True,
                                       return_counts=True)
        self.of = details.label(len(sizes), face, face[first][of])  # per face
        self.count = int(self.of.max(initial=-1)) + 1
        on_edge = self.of[face[first]]
        points = np.unique(self.of[face] * verts + corners) // verts
        euler = (np.bincount(points, minlength=self.count)
                 - np.bincount(on_edge, minlength=self.count)
                 + np.bincount(self.of, minlength=self.count))
        closed = np.bincount(on_edge[(uses < 2) | (uses % 2 == 1)], minlength=self.count) == 0
        holes = float((1 - euler[closed] / 2).sum())
        self.holes = int(holes) if holes.is_integer() else holes  # through the closed ones

        self.verts = np.array([v.co[:] for v in bm.verts], float).reshape(-1, 3)
        # a fan over each face, as the volume of a face reads it
        which, step = cut_check._runs(np.maximum(sizes - 2, 0))
        first_corner = starts[which]
        self.tris = np.stack((corners[first_corner], corners[first_corner + step + 1],
                              corners[first_corner + step + 2]), 1)
        self.shell = self.of[which]  # per triangle
        centre = self.verts.mean(0) if len(self.verts) else 0
        self.volumes = np.bincount(self.shell, details._volume(self.verts - centre, self.tris),
                                   self.count)  # a cavity's is negative

    def each(self):
        """The triangles of each surface."""
        order = np.argsort(self.shell, kind="stable")
        ends = np.cumsum(np.bincount(self.shell, minlength=self.count))
        return np.split(self.tris[order], ends[:-1]) if self.count else []


def _sources(before, after):
    """For each surface after: the surface before that most of it lies on, or -1."""
    find = cut_check._tree(before.verts, before.tris).find_nearest
    out = []
    for tris in after.each():
        points = after.verts[np.unique(tris)]
        points = points[::max(len(points) // VOTES, 1)]
        found = (find(p)[2] for p in points.tolist())
        votes = before.shell[[n for n in found if n is not None]]
        out.append(int(np.bincount(votes).argmax()) if len(votes) else -1)
    return np.array(out, int)


def _may_go(shells, number, regions):
    """Whether a surface is a solid crumb that lay wholly where the fix may change things."""
    if not 0 <= shells.volumes[number] <= LOOSE_MM3:
        return False
    used, tris = np.unique(shells.tris[shells.shell == number], return_inverse=True)
    return bool(details.inside(regions, _samples(shells.verts[used], tris.reshape(-1, 3))).all())


def _pieces(before, after, regions):
    """(whether the separate surfaces differ, the largest new one in mm3).

    A surface goes on in the largest one after that lies on it and is solid or hollow as it was.
    Every other one after is new. A surface before may be gone only if _may_go."""
    source = _sources(before, after)
    cavity, cavity_after = before.volumes < 0, after.volumes < 0
    goes_on = {}
    for new in np.argsort(-np.abs(after.volumes), kind="stable").tolist():
        old = source[new]
        if old >= 0 and cavity[old] == cavity_after[new]:
            goes_on.setdefault(int(old), new)
    fresh = np.setdiff1d(np.arange(after.count), list(goes_on.values()))
    lost = [n for n in range(before.count)
            if n not in goes_on and not _may_go(before, n, regions)]
    resized = any(cavity[old] and abs(after.volumes[new] - before.volumes[old])
                  > CAVITY_SHARE * abs(before.volumes[old]) for old, new in goes_on.items())
    loose = float(np.abs(after.volumes[fresh]).max(initial=0))
    return bool(len(fresh) or lost or resized), loose


def compare(before, after, regions):
    """What differs between the meshes that the regions of the fix do not allow."""
    failures = []
    meshes = [cut_check._arrays(bm) for bm in (before, after)]
    worst, at = _worst(meshes, regions)
    if worst > LIMIT_MM:
        failures.append("changed")
    closed = cuts.closed(after)
    if not closed:
        failures.append("open")
    shells = [_Shells(bm) for bm in (before, after)]
    holes = [each.holes for each in shells]
    differ, loose = _pieces(*shells, regions)
    if differ:
        failures.append("pieces")
    if holes[1] > holes[0]:
        failures.append("hole")
    if loose > LOOSE_MM3:
        failures.append("loose")
    return {"verdict": "fail" if failures else "pass", "changed": {"worst_mm": worst, "at": at},
            "closed": closed, "pieces": [each.count for each in shells], "holes": holes, "loose_mm3": loose,
            "failures": failures}


def _was(spot, before):
    """The id of the nearest earlier spot of the same kind group within JOIN_MM of where this one
    stands out, or None."""
    verts, tris = before.fine
    near = [(float(np.linalg.norm(verts[tris[old.faces]] - np.array(spot.at), axis=2).min()), old.id)
            for old in before.spots if GROUPS[old.kind] == GROUPS[spot.kind]]
    apart, number = min(near, default=(np.inf, None))
    return number if apart <= details.JOIN_MM else None


def reached(after, before_found, spot):
    """The median thickness that the result has under the faces of an earlier spot, or None."""
    verts, tris = before_found.fine
    tree = cut_check._tree(*cut_check._arrays(after))
    found = []
    for centre in verts[tris[spot.faces]].mean(1).tolist():
        at, normal = tree.find_nearest(centre)[:2]
        if at is None:
            break
        distance = tree.ray_cast(at - normal * details.STEP_MM, -normal)[3]
        if distance is not None:
            found.append(distance + details.STEP_MM)
    return float(np.median(found)) if found else None


def still_weak(after, before_found, choices, sizes, down):
    """What find lists on the result, each with the spot it "was". A slender part or a neck that
    was thickened and now measures thick enough is left out: the fix's own row shows it. So
    `choices` holds only the fixes that changed something."""
    thickened = {c.spot.id for c in choices if c.fix == "thicken"}
    rows = []
    for spot in details.find(after, sizes, down).spots:
        was = _was(spot, before_found)
        if not (spot.kind in ("slender", "neck") and was in thickened
                and spot.median >= sizes.thick - THICK_LEEWAY_MM):
            rows.append({**details.spot_row(spot), "was": was})
    return rows

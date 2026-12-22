"""Test tool: score a painted mesh against an answer key.

  blender -b --factory-startup --disable-autoexec -P score_features.py -- \\
      PAINTED.blend KEY.npz PAINT_REPORT.json

The .blend's fab_region is a feature number from 1, in the order of the report's answer.features. The
key holds `centres` (n x 3, mm), `labels` (n, 1-based indexes into `names`; 0 is unknown) and `names`.
Each painted face takes the label of the key face with the nearest centre; faces that land on an unknown
one are not scored. Prints one line, `FAB_SCORE <json>`:

  iou      per feature the key holds: overlap with the key, by painted face area (null: no scored area)
  missing  key names that no feature has
  extra    features the key does not hold
  stray    connected pieces of one feature, over 1 mm2, more than half outside that feature in the key.
           A feature the key does not hold is never a stray: the key says nothing about it
  unscored_mm2  painted area on unknown key faces
"""
import json
import sys
import traceback
from pathlib import Path

import numpy as np
from mathutils.kdtree import KDTree

sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts" / "blender"))  # never insert(0)

import feature_paint  # noqa: E402
import ops  # noqa: E402

STRAY_MM2 = 1.0


def read_key(path: str):
    with np.load(path, allow_pickle=False) as data:
        centres = np.asarray(data["centres"], dtype=np.float64)
        labels = np.asarray(data["labels"], dtype=np.int64)
        names = [str(name) for name in data["names"]]
    if centres.ndim != 2 or centres.shape[1] != 3 or not len(centres) or labels.shape != (len(centres),):
        raise SystemExit("key: centres must be n x 3 and labels n, with n at least 1")
    if labels.min() < 0 or labels.max() > len(names) or len(set(names)) != len(names):
        raise SystemExit("key: labels run from 0 to the number of names, and names differ")
    return centres, labels, names


def nearest(centres, points):
    """Per point, the index of the nearest of `centres`."""
    tree = KDTree(len(centres))
    for index, co in enumerate(centres.tolist()):
        tree.insert(co, index)
    tree.balance()
    find = tree.find
    return np.fromiter((find(co)[1] for co in points.tolist()), dtype=np.int64, count=len(points))


def score(blend: str, key: str, report: str) -> dict:
    features = [f["name"] for f in json.loads(Path(report).read_text())["answer"]["features"]]
    centres, labels, names = read_key(key)
    mesh = ops.get_model({"input": blend}).data
    table = ops.face_table(mesh)
    attr = mesh.attributes.get(ops.REGION)
    if attr is None or attr.domain != "FACE" or attr.data_type != "INT":
        raise SystemExit("the .blend has no fab_region; give a painted mesh")
    painted = np.empty(len(mesh.polygons), dtype=np.int32)
    attr.data.foreach_get("value", painted)
    painted = painted.astype(np.int64) - 1
    if painted.min() < 0 or painted.max() >= len(features):
        raise SystemExit("fab_region does not match the report's features")
    centre, area = table["centre"], table["area"]
    truth = labels[nearest(centres, centre)] - 1  # -1: unknown
    scored = truth >= 0
    # the key's label of each painted face as a feature index; -2: a name no feature has
    index = {name: f for f, name in enumerate(features)}
    as_feature = np.array([index.get(name, -2) for name in names] + [-1], dtype=np.int64)
    truth = as_feature[truth]
    iou = {}
    for f, name in enumerate(features):
        if name not in names:
            continue
        mine, true = scored & (painted == f), scored & (truth == f)
        either = float(area[mine | true].sum())
        iou[name] = round(float(area[mine & true].sum()) / either, 4) if either else None
    held = np.array([name in names for name in features])
    piece = feature_paint.pieces(painted, table)
    count = int(piece.max()) + 1
    weight = area * scored
    size = np.bincount(piece, weights=weight, minlength=count)
    outside = np.bincount(piece, weights=weight * (truth != painted), minlength=count)
    owner = np.zeros(count, dtype=np.int64)
    owner[piece] = painted
    found = np.nonzero((size > STRAY_MM2) & (outside > size / 2) & held[owner])[0]
    at = [np.bincount(piece, weights=weight * centre[:, axis], minlength=count) for axis in range(3)]
    stray = [{"feature": features[owner[p]], "area_mm2": round(float(size[p]), 4),
              "centre": [round(float(at[axis][p] / size[p]), 3) for axis in range(3)]}
             for p in found[np.argsort(-size[found])]]
    return {"faces": len(mesh.polygons), "iou": iou,
            "missing": [name for name in names if name not in index],
            "extra": [name for name in features if name not in names],
            "stray": stray, "stray_count": len(stray),
            "stray_mm2": round(sum(s["area_mm2"] for s in stray), 4),
            "unscored_mm2": round(float(area[~scored].sum()), 4)}


def main():
    try:
        result = score(*sys.argv[sys.argv.index("--") + 1:])
    except SystemExit as refusal:
        print(refusal, file=sys.stderr, flush=True)
        sys.exit(1)
    except Exception:  # noqa: BLE001 - Blender exits 0 after an uncaught error in a -P script
        traceback.print_exc()
        sys.exit(1)
    print("FAB_SCORE " + json.dumps(result), flush=True)


main()

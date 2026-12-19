"""Loads one part.py and exports its parts. Runs only inside the CAD environment, under sandbox-exec.

Constant program: it takes one JSON payload after `--` and prints one `FAB_RESULT <nonce> <json>` line.
The payload holds: mode (contract or build), nonce, part (path to part.py), values, out (folder).
"""
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

KINDS = ("hinge", "spring", "clip", "latch", "joint", "fastener", "other")
UNITS = ("mm", "deg", "count")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
REASON_MAX = 200


def emit(nonce, mode, result):
    print("FAB_RESULT %s %s" % (nonce, json.dumps({"op": mode, **result})), flush=True)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load(path):
    spec = importlib.util.spec_from_file_location("part", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contract(module):
    kind = getattr(module, "KIND", None)
    if kind not in KINDS:
        raise ValueError("KIND must be one of: " + ", ".join(KINDS))
    params = getattr(module, "PARAMS", None)
    if not isinstance(params, list) or not params:
        raise ValueError("PARAMS must be a non-empty list")
    seen = set()
    out = []
    for entry in params:
        if not isinstance(entry, dict):
            raise ValueError("each PARAMS entry must be a dict")
        missing = [k for k in ("name", "unit", "default", "min", "max", "doc") if k not in entry]
        if missing:
            raise ValueError("PARAMS entry lacks " + ", ".join(missing))
        name = entry["name"]
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise ValueError("parameter name must match ^[a-z][a-z0-9_]*$")
        if name in seen:
            raise ValueError("duplicate parameter " + name)
        seen.add(name)
        if entry["unit"] not in UNITS:
            raise ValueError("unit must be one of: " + ", ".join(UNITS))
        for key in ("default", "min", "max"):
            if not number(entry[key]):
                raise ValueError("%s of %s must be a finite number" % (key, name))
        if not entry["min"] <= entry["default"] <= entry["max"]:
            raise ValueError("%s needs min <= default <= max" % name)
        if not isinstance(entry["doc"], str):
            raise ValueError("doc of %s must be text" % name)
        out.append({k: entry[k] for k in ("name", "unit", "default", "min", "max", "doc")})
    return kind, out


def resolve_values(params, given):
    if not isinstance(given, dict):
        raise ValueError("values must be an object")
    known = {p["name"]: p for p in params}
    extra = sorted(set(given) - set(known))
    if extra:
        raise ValueError("unknown parameter " + ", ".join(extra))
    values = {}
    for name, p in known.items():
        value = given.get(name, p["default"])
        if not number(value) or not p["min"] <= value <= p["max"]:
            raise ValueError("%s must be a number from %s to %s" % (name, p["min"], p["max"]))
        values[name] = value
    return values


def export(result, out):
    from build123d import Shape, export_step, export_stl
    parts = {"part": result} if isinstance(result, Shape) else result
    if not isinstance(parts, dict) or not parts:
        raise ValueError("build must return a Part or a dict of name to Part")
    exported = {}
    for name, shape in parts.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise ValueError("part name must match ^[a-z][a-z0-9_]*$")
        if not isinstance(shape, Shape):
            raise ValueError("part %s is not a build123d Part" % name)
        step, stl = Path(out) / (name + ".step"), Path(out) / (name + ".stl")
        if not export_step(shape, str(step)):
            raise ValueError("STEP export of %s failed" % name)
        if not export_stl(shape, str(stl)):
            raise ValueError("STL export of %s failed" % name)
        size = shape.bounding_box().size
        exported[name] = {"step": str(step), "stl": str(stl),
                          "bbox": [float(size.X), float(size.Y), float(size.Z)],
                          "volume": float(shape.volume)}
    return exported


def main(argv):
    payload = json.loads(argv[argv.index("--") + 1])
    mode, nonce = payload["mode"], payload["nonce"]
    try:
        module = load(payload["part"])
        kind, params = contract(module)
        result = {"ok": True, "kind": kind, "params": params}
        if mode == "build":
            values = resolve_values(params, payload.get("values", {}))
            result["parts"] = export(module.build(values), payload["out"])
        emit(nonce, mode, result)
        return 0
    except BaseException as exc:  # noqa: BLE001 - part.py is untrusted; report everything
        reason = ("%s: %s" % (type(exc).__name__, exc))[:REASON_MAX]
        emit(nonce, mode, {"ok": False, "reason": reason})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

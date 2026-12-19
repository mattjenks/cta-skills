# The part.py contract

`assembly new` writes a `part.py` from a template. Write it to this contract. The runner checks it by
reading the module in a separate process; `fab.py` never imports it.

## Required names

- `KIND`: one word for what the part does. One of `hinge`, `spring`, `clip`, `latch`, `joint`,
  `fastener`, `other`.
- `PARAMS`: a list of dicts. Each has `name`, `unit`, `default`, `min`, `max` and `doc`.
  - `name` is snake_case and matches `^[a-z][a-z0-9_]*$`.
  - `unit` is `mm`, `deg` or `count`.
  - `default` sits between `min` and `max`.
  - `doc` says what the number changes.
- `build(values)`: takes a dict of name to number. Returns a build123d `Part`, or a dict of part name
  to `Part` for a multi-part assembly, such as a spring and its sleeve.

## Rules

- Import only `build123d` and the standard library.
- Write nothing. The runner exports one STEP and one STL for each part.
- Take every number a caller may change from `values`. Hard-code only fixed shapes.
- Keep each range honest: a `min` and `max` the part still builds at.
- Put print orientation, how it mates and what was learned in `README.md`.
- Name each part in the returned dict with a short lowercase word, such as `block` or `pin`.

## Template

```python
from build123d import Box, Cylinder, Pos

KIND = "other"

PARAMS = [
    {"name": "size", "unit": "mm", "default": 20.0, "min": 5.0, "max": 100.0,
     "doc": "edge length of the block"},
    {"name": "pin_d", "unit": "mm", "default": 4.0, "min": 2.0, "max": 10.0,
     "doc": "diameter of the pin"},
]


def build(values):
    size = values["size"]
    block = Box(size, size, size)
    pin = Pos(0, 0, size / 2) * Cylinder(values["pin_d"] / 2, size / 2)
    return {"block": block, "pin": pin}
```

## After a run

`assembly run` prints each value with its source (`set`, a stored fact, or `default`). For each part it
prints the `step` and `stl` paths, the bounding box and the volume. A recorded assembly is fixed by its
sha256. A change is a new assembly made with `assembly new --from` and recorded with `--from`.

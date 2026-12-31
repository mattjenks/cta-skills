"""No error repeats a value, nothing is written outside the orders folder, and orders stand alone."""

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import orders

PLUGIN = Path(__file__).resolve().parent.parent
SECRETS = ("Zelda Quill", "804-555-0100", "zelda@example.com", "SECRET NOTE")
DESIGN = "2026-12-01-dragon-lamp"
KINDS = ("open", "sales", "gifts", "rnd", "due", "finished", "missing", "design", "search", "health")
ADD_FIELDS = ("schema", "person", "type", "arrived_by", "passed_on_by", "asked_on", "due_on", "due_estimated",
              "occasion", "notes", "items", "links", "photos", "not_needed")
UPDATE_FIELDS = (*ADD_FIELDS, "status", "status_on", "status_note", "waiting_on", "jobs", "remove")
# Each list in a request: its keys, and an entry that is valid before one key is broken.
NESTED = {
    "items": (("id", "description", "material", "finish", "intended_use", "special_requirements", "quantity",
               "width_mm", "depth_mm", "height_mm", "size_estimated", "for_child", "colors"),
              {"description": "dragon lamp"}),
    "links": (("url", "label", "role", "item"), {"url": "https://example.com/m/2"}),
    "photos": (("path", "caption", "item"), {}),
    "not_needed": (("detail", "item"), {}),
    "jobs": (("item", "label", "role", "reason", "checked"), {"label": "2026-11-29-widget", "role": "final"}),
    "remove": (("table", "id"), {"table": "link"}),
}
_names = count(1)


def _file(folder: Path, doc) -> str:
    path = folder / f"request-{next(_names)}.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    return str(path)


def _add_doc(**changes) -> dict:
    return {"schema": "cta.orders.add", "person": "Sam Rivera", "type": "sale",
            "items": [{"description": "dragon lamp"}], **changes}


def _designs_doc(**changes) -> dict:
    design = {"design_id": DESIGN, "title": "Dragon lamp", "missing": [], "ready": True,
              "links": [{"url": "https://example.com/m/1", "label": "Original", "role": "original"}]}
    return {"schema": "cta.fabrication.files", "schema_version": 1,
            "created_at": datetime.now(UTC).isoformat(), "designs": [{**design, **changes}]}


def _full_add(value: str) -> dict:
    """`value` in every free text field."""
    return _add_doc(
        person=f"Sam {value}", passed_on_by=value, occasion=value, notes=value,  # a bare number is no name
        items=[{"description": value, "material": value, "finish": value, "intended_use": value,
                "special_requirements": value, "colors": [{"part": value, "color": value}]}],
        links=[{"url": "https://example.com/m/1", "label": value}])


def _broken(base: dict, fields: tuple, value: str):
    """Requests with `value` as the file, as an unknown key and as a wrong value of each field."""
    yield value
    yield f"{{{value}"
    yield [value]
    yield {**base, value: value}
    for field in fields:
        for wrong in (value, [value], {value: value}, f"https://{value}"):
            yield {**base, field: wrong}
    for group, (keys, valid) in NESTED.items():
        if group not in fields:
            continue
        yield {**base, group: [{value: value}]}
        for key in keys:
            for wrong in (value, [value], {value: value}):
                yield {**base, group: [{**valid, key: wrong}]}


def _run(capsys, argv: list[str]) -> int:
    code = orders.main(argv)
    err = capsys.readouterr().err
    for secret in SECRETS:
        assert secret.lower() not in err.lower(), (argv, err)
    return code


def test_errors_never_repeat_a_value(capsys, tmp_path, monkeypatch):
    outside = [tmp_path / name for name in ("home", "temp", "cwd")]
    requests = tmp_path / "requests"
    for folder in (*outside, requests):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(outside[0]))
    monkeypatch.setenv("TMPDIR", str(outside[1]))
    monkeypatch.chdir(outside[2])

    def request(doc):
        return _file(requests, doc)

    assert _run(capsys, ["init"]) == 0
    two = [{"description": "dragon lamp"}, {"description": "stand"}]
    assert _run(capsys, ["add", "--file", request(_add_doc(items=two))]) == 0
    refused = 0
    for value in SECRETS:
        # Valid calls, with the value in every field that takes text.
        assert _run(capsys, ["add", "--new", "--file", request(_full_add(value))]) == 0
        assert _run(capsys, ["add", "--file", request(_full_add(value))]) == 0
        assert _run(capsys, ["update", "1", "--file", request({
            "schema": "cta.orders.update", "notes": value, "status": "printing", "status_note": value})]) == 0
        assert _run(capsys, ["design", "1", "--item", "1", "--designs-file",
                             request(_designs_doc(title=value))]) == 0
        assert _run(capsys, ["show", "1"]) == 0
        assert _run(capsys, ["links", "1", "--designs-file", request(_designs_doc(title=value))]) == 0
        assert _run(capsys, ["close", "1", "--designs-file", request(_designs_doc(missing=["photo"]))]) == 0
        assert _run(capsys, ["list", "search", "--file",
                             request({"schema": "cta.orders.filter", "text": value, "person": value})]) == 0

        assert _run(capsys, ["split", "1", "--items", "2"]) == 0
        assert _run(capsys, ["undo"]) == 0

        # Broken requests.
        for doc in _broken(_add_doc(), ADD_FIELDS, value):
            refused += _run(capsys, ["add", "--new", "--file", request(doc)]) == 2
        for doc in _broken({"schema": "cta.orders.update"}, UPDATE_FIELDS, value):
            refused += _run(capsys, ["update", "1", "--file", request(doc)]) == 2
        filters = ("schema", "person", "type", "since", "until", "design", "text")
        for kind in KINDS:
            for doc in _broken({"schema": "cta.orders.filter"}, filters, value):
                refused += _run(capsys, ["list", kind, "--file", request(doc)]) == 2
        designs = _designs_doc()
        wrong = [value, [value]]
        wrong += [{**designs, key: value} for key in ("schema", "schema_version", "created_at", "designs")]
        wrong += [{**designs, "designs": [value]}]
        wrong += [_designs_doc(**{field: bad}) for field in ("design_id", "title", "missing", "ready", "links")
                  for bad in (value, [value], {value: value})]
        wrong += [_designs_doc(links=[{field: [value]}]) for field in ("url", "label", "role")]
        for doc in wrong:
            refused += _run(capsys, ["design", "1", "--item", "1", "--designs-file", request(doc)]) == 2
            refused += _run(capsys, ["close", "1", "--designs-file", request(doc)]) == 2
            refused += _run(capsys, ["links", "1", "--designs-file", request(doc)]) == 2

        # Broken command lines, and paths that hold the value.
        path = str(requests / f"{value}.json")
        for argv in (
            [value], ["init", value], ["undo", value], ["add", value], ["add", "--file", value],
            ["add", "--file", path], ["update", value, "--file", path], ["update", "1", "--file", value],
            ["split", value, "--items", "1"], ["split", "1", "--items", value],
            ["split", "1", "--items", "1", "--waiting-on", value], ["split", "1", f"--items={value}"],
            ["design", value, "--designs-file", path], ["design", "1", "--designs-file", value],
            ["design", "1", "--designs-file", path, "--item", value], ["close", value],
            ["close", "1", "--on", value], ["close", "1", "--designs-file", value], ["list", value],
            ["list", "open", value], ["list", "open", "--file", path], ["list", "open", f"--all={value}"],
            ["show", value], ["links", value], ["links", "1", "--designs-file", path],
        ):
            refused += _run(capsys, argv) == 2

    assert refused > 1000  # the broken calls were refused, so their messages were checked
    for folder in outside:
        assert not list(folder.rglob("*")), folder
    assert {p.name for p in tmp_path.iterdir()} <= {"home", "temp", "cwd", "requests", "orders", "config.toml"}
    assert all(p.name.startswith("request-") and p.suffix == ".json" for p in requests.iterdir())


def test_orders_work_without_other_plugins(tmp_path):
    """Only the orders scripts exist: every command works, and an order with a design stays open."""
    alone = tmp_path / "plugins" / "orders" / "scripts"
    shutil.copytree(PLUGIN / "scripts", alone, ignore=shutil.ignore_patterns("__pycache__"))
    home, requests = tmp_path / "home", tmp_path / "requests"
    home.mkdir()
    requests.mkdir()
    env = {**os.environ, "HOME": str(home)}

    def run(*argv: str) -> dict:
        done = subprocess.run([sys.executable, str(alone / "orders.py"), *argv], cwd=tmp_path, env=env,
                              capture_output=True, text=True)
        assert done.returncode == 0, (argv, done.stderr)
        return json.loads(done.stdout)

    def request(doc):
        return _file(requests, doc)

    run("init")
    two = [{"description": "dragon lamp"}, {"description": "stand"}]
    assert run("add", "--file", request(_add_doc(items=two)))["order"] == 1
    run("update", "1", "--file", request({
        "schema": "cta.orders.update", "status": "printing",
        "jobs": [{"item": 1, "label": "2026-11-29-widget", "role": "final", "checked": False}]}))
    for kind in KINDS:
        given = {"design": {"design": DESIGN}, "search": {"text": "lamp"}}.get(kind)
        extra = ["--file", request({"schema": "cta.orders.filter", **given})] if given else []
        run("list", kind, *extra)
    run("show", "1")
    assert run("links", "1")["links"] == []
    run("split", "1", "--items", "2")
    run("undo")
    second = run("split", "1", "--items", "2")["new_order"]
    assert run("close", str(second))["closed"] is True
    run("design", "1", "--designs-file", request(_designs_doc()))
    answer = run("close", "1")
    assert answer["closed"] is False
    assert answer["missing"][0]["what"] == ["could not check the designs"]
    assert not (home / "ai-3d-printing").exists() and not (home / ".local").exists()

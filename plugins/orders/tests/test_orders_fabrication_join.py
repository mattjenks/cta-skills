"""One order through both plugins: the real `fab.py files show` result file drives design, links and close."""
import json
import os
import subprocess
import sys
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[2]
ORDERS = PLUGINS / "orders" / "scripts" / "orders.py"
FAB = PLUGINS / "fabrication" / "scripts" / "fab.py"
DESIGN = "2026-12-01-dragon-lamp"
URL = "https://example.com/m/1"
# A 3MF with a model and print settings, made by the fabrication test helpers in their own process.
BUILD_3MF = """
import sys
sys.path[:0] = sys.argv[2:]
from project_fixtures import box, build_project, settings_for
build_project(sys.argv[1], [{"name": "lamp", "parts": [{"mesh": box(10, 10, 10)}]}],
              plates=[{"name": "one", "objects": [1]}], settings=settings_for())
"""


def test_an_order_closes_once_its_design_has_a_final_model_and_a_photo(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "exports" / DESIGN).mkdir(parents=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("CTA_")}
    env["HOME"] = str(tmp_path / "home")
    env["CTA_CONFIG"] = str(tmp_path / "no-config.toml")
    for name, folder in (("ORDERS_DIR", "orders"), ("FABRICATION_DIR", "fabrication"),
                         ("FABRICATION_BACKUP_DIR", "backup"), ("INVENTORY_DIR", "inventory"),
                         ("STATE_DIR", "state"), ("BAMBU_PROFILES", "profiles"), ("BAMBU_USER", "user")):
        env[f"CTA_{name}"] = str(tmp_path / folder)
    env["CTA_FABRICATION_WORKSPACE"] = str(workspace)

    def run(*argv) -> dict:
        done = subprocess.run([sys.executable, *map(str, argv)], cwd=tmp_path, env=env,
                              capture_output=True, text=True)
        assert done.returncode == 0, (argv, done.stderr)
        return json.loads(done.stdout)

    def designs_file(name: str) -> Path:
        """A new result file. `orders.py` deletes each one after reading it."""
        path = tmp_path / f"{name}.json"
        run(FAB, "files", "show", "--design", DESIGN, "--out", path)
        return path

    def close(name: str) -> dict:
        return run(ORDERS, "close", "1", "--designs-file", designs_file(name))

    def refused(what: list[str]) -> dict:
        return {"closed": False, "missing": [{"design_id": DESIGN, "title": "Dragon lamp", "what": what}]}

    run(FAB, "design", "add", "--id", DESIGN, "--title", "Dragon lamp", "--kind", "toy", "--source-url", URL)
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"schema": "cta.orders.add", "person": "Sam Rivera", "type": "sale",
                                   "items": [{"description": "dragon lamp"}]}))
    run(ORDERS, "add", "--file", request)

    def sell(answer: str) -> list[dict]:
        return [{"design_id": DESIGN, "title": "Dragon lamp", "answer": answer, "recheck": False}]

    linked = run(ORDERS, "design", "1", "--designs-file", designs_file("link"))
    assert (linked["linked"], linked["sell"]) == (1, sell("not_checked"))
    answer = run(ORDERS, "links", "1", "--designs-file", designs_file("links"))
    assert [(r["url"], r["design_id"]) for r in answer["links"]] == [(URL, DESIGN)]
    assert "designs" not in answer  # every design was checked
    assert close("nothing-yet") == refused(["final model", "photo"])

    model = workspace / "exports" / DESIGN / "final.3mf"
    subprocess.run([sys.executable, "-c", BUILD_3MF, str(model), str(FAB.parent),
                    str(PLUGINS / "fabrication" / "tests")], cwd=tmp_path, env=env, check=True)
    run(FAB, "files", "final", "--design", DESIGN, "--path", f"exports/{DESIGN}/final.3mf")
    assert close("no-photo") == refused(["photo"])

    photo = workspace / "previews" / f"{DESIGN}.jpg"
    photo.parent.mkdir(exist_ok=True)
    photo.write_bytes(b"not really a picture")
    run(FAB, "asset", "add", "--design", DESIGN, "--kind", "final_photo", "--path", photo)
    run(FAB, "sell", "set", "--design", DESIGN, "--answer", "yes")
    assert close("ready") == {"closed": True, "designs": 1, "sell": []}
    assert run(ORDERS, "show", "1")["status"] == "closed"

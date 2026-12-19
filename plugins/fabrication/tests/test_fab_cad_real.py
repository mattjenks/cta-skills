"""The runner with real build123d, under the real sandbox. Skipped where the CAD environment is absent."""
import pytest

import fab_cad
import fab_db
from fab_db import FabDbError


def _found():
    try:
        return fab_cad.python()
    except FabDbError:
        return None


PYTHON = _found()   # looked up at collection, before conftest moves CTA_FABRICATION_DIR

pytestmark = pytest.mark.skipif(PYTHON is None, reason="CAD environment is not set up")


@pytest.fixture(autouse=True)
def _cad_python(monkeypatch):
    monkeypatch.setenv(fab_cad.ENV_NAME, str(PYTHON))

BOX = '''
from build123d import Box

KIND = "other"
PARAMS = [{"name": "size", "unit": "mm", "default": 10, "min": 1, "max": 50, "doc": "edge length"}]


def build(values):
    return Box(values["size"], values["size"], values["size"])
'''


def write_part(source: str):
    path = fab_db.workspace() / "cad" / "d" / "part.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return path


@pytest.fixture
def out(tmp_path):
    path = tmp_path / "out"
    path.mkdir()
    return path


def test_box_part_exports(out):
    result = fab_cad.run("build", write_part(BOX), {"size": 10}, out)
    assert result["ok"], result
    box = result["parts"]["part"]
    assert (out / "part.step").is_file() and (out / "part.stl").is_file()
    assert box["bbox"] == pytest.approx([10, 10, 10])
    assert box["volume"] == pytest.approx(1000)


def test_contract_rejects_bad_params(out):
    source = BOX.replace('"min": 1, "max": 50', '"min": 60, "max": 50')
    result = fab_cad.run("contract", write_part(source), {}, out)
    assert result["ok"] is False and "min <= default <= max" in result["reason"]


def test_value_out_of_range_refused(out):
    result = fab_cad.run("build", write_part(BOX), {"size": 99}, out)
    assert result["ok"] is False and "size" in result["reason"]


def test_part_exception_is_reported(out):
    source = BOX.replace("return Box", "raise RuntimeError('boom')\n    return Box")
    result = fab_cad.run("build", write_part(source), {}, out)
    assert result["ok"] is False and "RuntimeError: boom" in result["reason"]

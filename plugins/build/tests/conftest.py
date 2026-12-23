import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# No test reads or writes the real ~/.config/cta. Set at import, before any test module copies
# os.environ; the fixture below then gives every test its own launcher folder.
_GATE_TMP = tempfile.mkdtemp(prefix="cta-gate-tests-")
os.environ["CTA_GATE_DIR"] = str(Path(_GATE_TMP) / "git")
atexit.register(shutil.rmtree, _GATE_TMP, ignore_errors=True)

PLUGIN_DIR = Path(__file__).resolve().parent.parent
for sub in ("hooks", "scripts"):
    path = str(PLUGIN_DIR / sub)
    if path not in sys.path:
        sys.path.insert(0, path)


@pytest.fixture(autouse=True)
def _isolated_gate_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CTA_GATE_DIR", str(tmp_path / "gate-dir" / "git"))

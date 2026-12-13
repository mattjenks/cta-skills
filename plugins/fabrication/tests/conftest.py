import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


@pytest.fixture(autouse=True)
def _isolated_fabrication(tmp_path, monkeypatch):
    """Every test gets its own fabrication folder, workspace, inventory and no config file."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("CTA_FABRICATION_DIR", str(tmp_path / "fabrication"))
    monkeypatch.setenv("CTA_FABRICATION_WORKSPACE", str(workspace))
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(tmp_path / "inventory"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "missing-config.toml"))
    monkeypatch.delenv("CTA_FABRICATION_BACKUP_DIR", raising=False)

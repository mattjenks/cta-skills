import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


@pytest.fixture(autouse=True)
def _isolated_inventory(tmp_path, monkeypatch):
    """Every test gets its own inventory folder and no config file."""
    monkeypatch.setenv("CTA_INVENTORY_DIR", str(tmp_path / "inventory"))
    monkeypatch.setenv("CTA_LOGISTICS_DIR", str(tmp_path / "no-logistics"))
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(tmp_path / "purchases-events"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "missing-config.toml"))

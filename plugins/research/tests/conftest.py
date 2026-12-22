import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


@pytest.fixture(autouse=True)
def _isolated_research(tmp_path, monkeypatch):
    """Every test gets its own research folder and no config file."""
    monkeypatch.setenv("CTA_RESEARCH_DIR", str(tmp_path / "research"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "missing-config.toml"))

import sys
from pathlib import Path

import pytest

TELEMETRY_DIR = Path(__file__).resolve().parent.parent
if str(TELEMETRY_DIR) not in sys.path:
    sys.path.insert(0, str(TELEMETRY_DIR))

import backup


@pytest.fixture(autouse=True)
def isolated_folders(monkeypatch, tmp_path):
    """No test reaches the real design files, order photos or backup state.

    `CTA_CONFIG` keeps the owner's config out of a test that sets none. Listing a folder outside
    the test folder is refused, for a test that removes a variable.
    """
    walk = backup._walk

    def guarded(root):
        assert Path(root).resolve().is_relative_to(tmp_path), f"{root} is outside the test folder"
        return walk(root)

    monkeypatch.setattr(backup, "_walk", guarded)
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("CTA_FABRICATION_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("CTA_ORDERS_DIR", str(tmp_path / "orders-local"))
    monkeypatch.setenv("CTA_STATE_DIR", str(tmp_path / "state"))

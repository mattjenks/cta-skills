from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_copies_identical():
    a = ROOT / "logistics/scripts/purchase_event.py"
    b = ROOT / "inventory/scripts/purchase_event.py"
    assert a.read_bytes() == b.read_bytes()

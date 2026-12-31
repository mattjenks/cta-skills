import sys
from contextlib import closing
from pathlib import Path

import pytest

SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


@pytest.fixture(autouse=True)
def _isolated_orders(tmp_path, monkeypatch):
    """Every test gets its own orders folder and no config file."""
    monkeypatch.setenv("CTA_ORDERS_DIR", str(tmp_path / "orders"))
    monkeypatch.setenv("CTA_CONFIG", str(tmp_path / "config.toml"))


@pytest.fixture
def conn():
    import orders_db

    with closing(orders_db.connect()) as db:
        yield db


@pytest.fixture
def order(conn):
    import orders_db

    row = orders_db.write(conn, "print_order", "insert", {
        "type": "sale", "display_name": "Sam Rivera", "asked_on": "2026-12-01", "status": "requested"})
    conn.commit()
    return row


@pytest.fixture
def item(conn, order):
    import orders_db

    row = orders_db.write(conn, "item", "insert", {"order_id": order, "description": "widget", "quantity": 1})
    conn.commit()
    return row

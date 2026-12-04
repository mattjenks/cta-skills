"""Replay of the 2026-12-03 order-mail regression list (synthetic stores, numbers and names).

Runs both plugins' CLIs by subprocess against temp databases, so neither plugin imports the other.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOGI = ROOT / "plugins" / "logistics" / "scripts" / "logi.py"
INV = ROOT / "plugins" / "inventory" / "scripts" / "inv.py"
FIXTURES = ROOT / "tests" / "fixtures" / "order_mail"

BASE = {"schema": "cta.purchase.event", "version": 1, "channel": "email", "mailbox": "replay-box", "kind": "order"}
SEEDS = {
    "mart": {"store": "Example Mart", "order_number": "EM-5001", "lines": [
        {"name": "Example PETG Filament Red", "qty": 1}, {"name": "Example PETG Filament Blue", "qty": 1},
        {"name": "Example PETG Filament Green", "qty": 1},
        {"name": "Example Air Purifier with HEPA Filter, 500 sq ft", "qty": 1}]},
    "print": {"store": "Example Print Co", "order_number": "EP-7001", "lines": [
        {"name": "Example Print Nozzle Kit", "qty": 1}, {"name": "Example Textured Build Plate", "qty": 1}]},
    "goods": {"store": "Example Goods", "order_number": "EG-9001", "lines": [
        {"name": "Example Cable Organizer", "qty": 1}]},
}


@pytest.fixture
def env(tmp_path):
    out = dict(os.environ)
    out.update({"CTA_LOGISTICS_DIR": str(tmp_path / "logistics"), "CTA_INVENTORY_DIR": str(tmp_path / "inventory"),
                "CTA_PURCHASES_DIR": str(tmp_path / "events"), "CTA_CONFIG": str(tmp_path / "missing.toml")})
    return out


def run(script, env, *args):
    done = subprocess.run([sys.executable, str(script), *map(str, args)], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def query(env, sql):
    return run(INV, env, "query", sql)["rows"]


def logi_rows(env, tmp_path, sql):
    import sqlite3
    conn = sqlite3.connect(f"file:{tmp_path / 'logistics' / 'logistics.db'}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def unit_statuses(env):
    """Every unit's derived status, from the status report's buckets (the lifecycle's own derivation)."""
    report = run(INV, env, "status", "--now", "2026-12-03T18:00:00")
    return sorted((name, row["item"], row["status"], row.get("shipment_uid"))
                  for name in ("ordered", "to_me", "delivered", "not_received", "exceptions", "received_recent")
                  for row in report.get(name, []))


def counts(env, tmp_path):
    return {
        "shipment": logi_rows(env, tmp_path, "SELECT COUNT(*) FROM shipment")[0][0],
        "shipment_event": logi_rows(env, tmp_path, "SELECT COUNT(*) FROM shipment_event")[0][0],
        "unit_shipment": query(env, "SELECT COUNT(*) FROM unit_shipment")[0][0],
        "intake_pending": query(env, "SELECT COUNT(*) FROM intake_pending")[0][0],
        "orders": query(env, "SELECT COUNT(*) FROM purchase_order")[0][0],
        "shipment_status": logi_rows(env, tmp_path, "SELECT uid, status FROM shipment ORDER BY uid"),
        "unit_status": unit_statuses(env),
    }


def seed(env, tmp_path):
    """The orders the owner already had: three seeded orders, the Mart PETG lines received by hand."""
    folder = tmp_path / "seed"
    folder.mkdir()
    run(LOGI, env, "shipment", "list")  # creates the logistics database
    for n, (key, body) in enumerate(SEEDS.items()):
        path = folder / f"{key}.json"
        path.write_text(json.dumps({**BASE, "id": f"email:seed:{key}", "at": "2026-11-19T09:00:00", **body}))
        run(INV, env, "intake", "--file", path)
    labels = query(env, "SELECT o.label FROM purchase_order o JOIN org g ON g.id = o.vendor_id "
                        "WHERE g.name = 'Example Mart'")
    assert len(labels) == 1
    label = labels[0][0]
    for n in (1, 2, 3):
        run(INV, env, "unit", "receive", f"{label}:{n}", "--at", "2026-11-22T10:00:00")


def replay(env, tmp_path):
    events = sorted((json.loads(p.read_text()) for p in FIXTURES.glob("*.json")), key=lambda e: (e["at"], e["id"]))
    assert len(events) == 14
    folder = tmp_path / "replay"
    folder.mkdir(exist_ok=True)
    for event in events:
        path = folder / (event["id"].split(":")[-1] + ".json")
        path.write_text(json.dumps(event))
        run(LOGI, env, "intake", "--file", path)
        run(INV, env, "intake", "--file", path)


def test_replay_lands_every_case(env, tmp_path):
    seed(env, tmp_path)
    orders_before = query(env, "SELECT COUNT(*) FROM purchase_order")[0][0]
    replay(env, tmp_path)
    assert query(env, "SELECT COUNT(*) FROM purchase_order")[0][0] == orders_before  # cases 1-2 match, never duplicate

    status = run(INV, env, "status", "--now", "2026-12-03T18:00:00")
    assert [r for r in status["to_resolve"] if r["reason"] != "untagged"] == []  # untagged is a tag prompt, not a match
    assert query(env, "SELECT COUNT(*) FROM intake_pending WHERE resolved_at IS NULL")[0][0] == 0

    ships = logi_rows(env, tmp_path, "SELECT store, order_number, package_index, tracking_number, status, uid "
                                     "FROM shipment ORDER BY id")
    by_pkg = {(s[0], s[1], s[2]): s for s in ships}
    assert len(by_pkg) == len(ships) == 4  # mart pkg 1 and 2, print pkg 1, goods pkg 1
    mart2 = by_pkg[("Example Mart", "EM-5001", 2)]
    assert mart2[4] == "delivered"
    assert by_pkg[("Example Mart", "EM-5001", 1)][4] == "delivered"
    print_ship = by_pkg[("Example Print Co", "EP-7001", 1)]
    assert print_ship[3] == "1Z0000000000000001" and print_ship[4] == "in_transit"
    assert by_pkg[("Example Goods", "EG-9001", 1)][4] == "delivered"

    def linked(name):
        return query(env, "SELECT us.shipment_uid FROM unit_shipment us JOIN unit u ON u.id = us.unit_id "
                          "JOIN order_line l ON l.id = u.order_line_id JOIN product p ON p.id = l.product_id "
                          f"WHERE p.name = '{name}'")

    assert [r[0] for r in linked("Example Air Purifier with HEPA Filter, 500 sq ft")] == [mart2[5]]
    assert [r[0] for r in linked("Example Print Nozzle Kit")] == [print_ship[5]]
    assert [r[0] for r in linked("Example Textured Build Plate")] == [print_ship[5]]

    rows = {r["item"]: r["status"] for bucket in ("delivered", "to_me") for r in status.get(bucket, [])}
    assert rows.get("Example Air Purifier with HEPA Filter, 500 sq ft") == "DELIVERED"
    assert rows.get("Example Print Nozzle Kit") == "IN_TRANSIT"
    assert rows.get("Example Textured Build Plate") == "IN_TRANSIT"


def test_replay_twice_is_idempotent(env, tmp_path):
    seed(env, tmp_path)
    replay(env, tmp_path)
    first = counts(env, tmp_path)
    replay(env, tmp_path)
    assert counts(env, tmp_path) == first

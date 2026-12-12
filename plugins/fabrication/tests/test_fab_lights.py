import json

import fab_db


def test_migration_4_seeds_yizhet():
    conn = fab_db.connect()
    assert fab_db.migrate(conn) == 4
    assert "light_source" in fab_db.TABLES
    rows = conn.execute("SELECT * FROM light_source").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["name"] == "Yizhet LED balloon light FSK-001"
    assert row["diameter_mm"] == 14
    assert row["length_mm"] == 38
    assert row["weight_g"] == 3.6
    assert row["battery"] == "3 x LR41"
    assert json.loads(row["sources_json"]) == {
        k: "listed" for k in ("diameter_mm", "length_mm", "battery", "switch", "weight_g", "hanging_point")}
    assert row["bore_mm"] is None
    assert row["confidence"] == "assumed"

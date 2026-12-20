"""inv.py intake of filament order lines: filament products, spool numbers on receipt, matching."""
import json

import inv
import inv_db
import inv_intake
import pytest

REFILL = "PETG Matte White(35100) Refill 1kg"
SPOOL = "PETG Matte White(35100) Filament with spool 1kg"
LABEL = "bambu-lab-bambu-lab-us1"


def _event(**over):
    base = {"schema": "cta.purchase.event", "version": 1, "id": "email:box:1", "channel": "email",
            "at": "2026-12-18T10:00:00", "kind": "order", "store": "Bambu Lab", "order_number": "bambu-lab-us1",
            "lines": [{"name": REFILL, "qty": 2, "unit_price": "$15.99"},
                      {"name": SPOOL, "qty": 1, "unit_price": "$19.99"}]}
    base.update(over)
    return base


@pytest.fixture
def events_dir(tmp_path, monkeypatch):
    folder = tmp_path / "events"
    folder.mkdir()
    monkeypatch.setenv("CTA_PURCHASES_DIR", str(folder))
    return folder


@pytest.fixture
def db():
    conn = inv_db.connect()
    yield conn
    conn.close()


def intake(db, event):
    result = inv_intake.apply_event(db, inv_intake.purchase_event.validate(event), inv_intake._logistics_conn())
    db.commit()
    return result


def run(capsys, *args):
    code = inv.main(list(args))
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out else None), captured.err


def _filaments(db):
    return db.execute(
        "SELECT p.id, p.name, p.kind, o.name AS maker, o.kind AS maker_kind, f.* FROM product p "
        "JOIN filament f ON f.product_id = p.id LEFT JOIN org o ON o.id = p.manufacturer_id "
        "ORDER BY p.id").fetchall()


def test_filament_lines_create_filament_products(db):
    intake(db, _event())
    rows = _filaments(db)
    assert db.execute("SELECT count(*) FROM product WHERE kind <> 'filament'").fetchone()[0] == 0
    assert len(rows) == 2
    refill, spool = rows
    assert (refill["name"], refill["kind"], refill["maker"], refill["maker_kind"]) == (
        "Bambu Lab PETG Matte White Refill", "filament", "Bambu Lab", "both")
    assert (refill["material"], refill["line"], refill["color_name"], refill["color_code"], refill["form"],
            refill["net_weight_g"], refill["slug"]) == (
        "PETG", "Matte", "White", "35100", "refill", 1000.0, "bambu-lab-petg-matte-white-refill")
    assert (spool["name"], spool["form"], spool["slug"]) == (
        "Bambu Lab PETG Matte White", "spool", "bambu-lab-petg-matte-white")


def test_receiving_filament_units_numbers_spools(db, events_dir, capsys):
    intake(db, _event())
    code, _, err = run(capsys, "unit", "receive", f"{LABEL}:1", f"{LABEL}:2")
    assert code == 0, err
    fresh = inv_db.connect()
    spools = fresh.execute("SELECT s.label, p.name FROM spool s JOIN product p ON p.id = s.product_id "
                           "ORDER BY s.id").fetchall()
    assert [(s[0], s[1]) for s in spools] == [
        ("1", "Bambu Lab PETG Matte White Refill"), ("2", "Bambu Lab PETG Matte White Refill"),
        ("3", "Bambu Lab PETG Matte White")]


def test_existing_filament_product_is_matched(db, capsys):
    """An older product (legacy slug, name with "(refill)") is reused by maker, material, line, color and form."""
    assert run(capsys, "org", "add", "--name", "Bambu Lab", "--kind", "both")[0] == 0
    code, out, err = run(capsys, "product", "add", "--kind", "filament", "--name",
                         "Bambu Lab PETG Matte White (refill)", "--manufacturer", "Bambu Lab",
                         "--material", "PETG", "--line", "Matte", "--color-name", "White", "--color-code", "35100",
                         "--form", "refill", "--slug", "bambu-petg-matte-white-refill")
    assert code == 0, err
    existing = out["id"]
    intake(db, _event())
    intake(db, _event(id="email:box:2", order_number="bambu-lab-us2"))
    rows = _filaments(db)
    assert len(rows) == 2  # the refill was matched both times; the spool was created once, then matched
    lines = db.execute("SELECT product_id FROM order_line ORDER BY id").fetchall()
    assert [r[0] for r in lines][0::2] == [existing, existing]
    assert len({r[0] for r in lines}) == 2
    assert db.execute("SELECT count(*) FROM org WHERE name='Bambu Lab'").fetchone()[0] == 1


def test_store_names_spool_and_refill_lines_apart(db):
    order_id = intake(db, _event()) and db.execute("SELECT id FROM purchase_order").fetchone()[0]
    lines = [r["id"] for r in inv_intake._order_lines(db, order_id)]
    assert inv_intake.match_line(db, order_id, {"name": REFILL}) == lines[0]
    assert inv_intake.match_line(db, order_id, {"name": SPOOL}) == lines[1]


@pytest.mark.parametrize("name,store", [
    ("Widget, blue", "Example Store"),
    ("Hardened Steel Nozzle 1 PC", "Bambu Lab"),
    ("Textured PEI Plate", "Bambu Lab"),
])
def test_non_filament_lines_stay_goods(db, name, store):
    intake(db, _event(store=store, lines=[{"name": name, "qty": 1}]))
    assert db.execute("SELECT kind FROM product").fetchone()[0] == "goods"
    assert db.execute("SELECT count(*) FROM filament").fetchone()[0] == 0


def test_other_maker_named_in_line_at_a_vendor(db):
    intake(db, _event(store="Amazon", lines=[
        {"name": "SUNLU PLA Filament 1.75mm Black, 1kg Spool, Dimensional Accuracy +/- 0.02mm", "qty": 1}]))
    row = _filaments(db)[0]
    assert (row["maker"], row["material"], row["color_name"], row["diameter_mm"], row["net_weight_g"],
            row["slug"]) == ("SUNLU", "PLA", "Black", 1.75, 1000.0, "sunlu-pla-black")
    assert db.execute("SELECT kind FROM org WHERE name='Amazon'").fetchone()[0] == "vendor"

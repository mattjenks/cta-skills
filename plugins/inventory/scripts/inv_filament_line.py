"""Filament order lines: read a store line name as a filament, then match or create its product.

Standard library only. Imported by inv_intake.py. A line is filament when it names a material (PLA, PETG, TPU,
...) and either a filament word ("Filament", "Refill", "Spool"), a weight (1kg, 500 g) or a known filament
maker (in the name, or as the store itself). Everything here is read from the name; nothing is guessed:
a field the name does not print stays empty.
"""
from __future__ import annotations

import re

import inv_db
from purchase_event import normalize_name

# Case-sensitive: stores print materials in capitals, and "pc" or "pa" in lower case is something else.
MATERIAL = re.compile(
    r"(?<![A-Za-z0-9])(PLA\+|PETG-(?:CF|GF|HF)|PLA-CF|PET-CF|PA6-(?:CF|GF)|PA12-CF|PAHT-CF|PPA-CF|ASA-CF|"
    r"ABS-GF|PPS-CF|PETG|PLA|ABS|ASA|TPU|TPE|PA6|PA12|PAHT|PA|PC|PVA|PVB|HIPS|PPS|PPA|PET)(?![A-Za-z0-9])")
SHORE = re.compile(r"(?<![A-Za-z0-9.])(\d{2,3}[AD])(?![A-Za-z0-9])")
COLOR_CODE = re.compile(r"\(\s*(\d{4,6})\s*\)")
WEIGHT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kg|g)(?![A-Za-z])", re.IGNORECASE)
DIAMETER = re.compile(r"(?<![\w.])(1\.75|2\.85|3\.0|3)\s*mm(?![A-Za-z])", re.IGNORECASE)
CUES = re.compile(r"\b(filament|filaments|refill|spool)\b", re.IGNORECASE)
REFILL = re.compile(r"\brefill\b", re.IGNORECASE)
FILLER = frozenset({"filament", "filaments", "refill", "with", "spool", "spools", "for", "ams", "3d", "printer",
                    "printing", "and", "of", "the", "new", "pack"})
# Words a maker uses for a product line, read before the color.
LINE_WORDS = frozenset({"basic", "matte", "silk", "silk+", "pure", "translucent", "tough", "tough+", "metal",
                        "marble", "sparkle", "galaxy", "glow", "wood", "aero", "dynamic", "gradient", "hf", "cf",
                        "lite", "palette", "rapid", "pro", "plus", "meta", "hyper", "high", "speed", "multi-color",
                        "dual", "tri", "color", "glitter", "rainbow", "dual-color"})
# Filament makers, in normalized form, with the org name a new record gets. Known orgs of kind manufacturer
# or both are read from the database as well.
BRANDS = {"bambu lab": "Bambu Lab", "bambulab": "Bambu Lab", "bambu": "Bambu Lab", "sunlu": "SUNLU",
          "polymaker": "Polymaker", "prusament": "Prusament", "esun": "eSUN", "elegoo": "ELEGOO",
          "overture": "Overture", "hatchbox": "HATCHBOX", "inland": "Inland", "creality": "Creality",
          "anycubic": "Anycubic", "flashforge": "Flashforge", "geeetech": "Geeetech", "eryone": "ERYONE",
          "jayo": "JAYO", "kingroon": "Kingroon", "siraya tech": "Siraya Tech", "matterhackers": "MatterHackers",
          "colorfabb": "colorFabb", "fillamentum": "Fillamentum", "proto pasta": "Proto-pasta",
          "atomic filament": "Atomic Filament", "3dxtech": "3DXTECH", "push plastic": "Push Plastic",
          "duramic": "Duramic", "amolen": "AMOLEN", "ziro": "ZIRO", "iemai": "IEMAI", "insignia": "Insignia"}


def _makers(conn) -> list[tuple[str, str]]:
    """(normalized prefix, org name) pairs, longest prefix first."""
    pairs = dict(BRANDS)
    for row in conn.execute("SELECT name FROM org WHERE kind IN ('manufacturer','both')"):
        key = normalize_name(row["name"])
        if key:
            pairs[key] = row["name"]
    return sorted(pairs.items(), key=lambda kv: -len(kv[0]))


def _maker_prefix(text: str, makers) -> tuple[str | None, str]:
    """(org name, the normalized prefix) when the text starts with a maker's name, else (None, '')."""
    norm = normalize_name(text)
    for key, org in makers:
        if norm == key or norm.startswith(key + " "):
            return org, key
    return None, ""


def _strip_prefix(text: str, key: str) -> str:
    """Drop the first len(key.split()) words of the text (the maker's name as printed)."""
    if not key:
        return text
    words = len(key.split())
    pattern = r"^\W*" + r"\W+".join([r"[^\W_]+"] * words) + r"\b"
    return re.sub(pattern, "", text, count=1)


def parse(conn, name: str, store: str | None) -> dict | None:
    """The filament fields a store line name prints, or None when the line is not filament."""
    makers = _makers(conn)
    maker, key = _maker_prefix(name, makers)
    rest = _strip_prefix(name, key)
    found = MATERIAL.search(rest)
    if found is None:
        return None
    store_maker = _maker_prefix(store or "", makers)[0]
    # With no filament word, weight or maker in the name, a maker's own store is the only sign left:
    # then the name must lead with the material ("PLA Basic Black").
    led_by_material = store_maker and not rest[:found.start()].strip()
    if not (CUES.search(name) or WEIGHT.search(name) or maker or led_by_material):
        return None
    out = {"manufacturer": maker or store_maker, "material": found.group(1)}
    code = COLOR_CODE.search(name)
    out["color_code"] = code.group(1) if code else None
    weight = WEIGHT.search(name)
    if weight:
        grams = float(weight.group(1)) * (1000 if weight.group(2).lower() == "kg" else 1)
        out["net_weight_g"] = grams
    diameter = DIAMETER.search(name)
    out["diameter_mm"] = float(diameter.group(1)) if diameter else None
    out["form"] = "refill" if REFILL.search(name) else "spool"
    after = rest[found.end():]
    shore = SHORE.match(after.strip())
    out["shore_hardness"] = shore.group(1).upper() if shore else None
    if shore:
        after = after.strip()[shore.end():]
    before = [w for w in rest[:found.start()].split() if w.lower() in LINE_WORDS]
    after = re.sub(r"\([^)]*\)", " ", after)
    after = DIAMETER.sub(" ", WEIGHT.sub(" ", after))
    after = re.split(r"[,|;/\u2013\u2014]| - ", after)[0]
    words = [w for w in re.findall(r"[A-Za-z0-9+-]+", after) if w.lower() not in FILLER]
    line = list(before)
    while words and words[0].lower() in LINE_WORDS:
        line.append(words.pop(0))
    out["line"] = " ".join(line) or None
    out["color_name"] = " ".join(words) or None
    return out


def _canonical_name(fields: dict, raw: str) -> str:
    if not fields["color_name"]:
        return raw
    parts = [fields["manufacturer"], fields["material"], fields["shore_hardness"], fields["line"],
             fields["color_name"], "Refill" if fields["form"] == "refill" else None]
    return " ".join(p for p in parts if p)


def _slug(conn, fields: dict, name: str) -> str:
    if fields["color_name"]:
        parts = [fields["manufacturer"], fields["material"], fields["shore_hardness"], fields["line"],
                 fields["color_name"], "refill" if fields["form"] == "refill" else None]
    else:
        parts = [name]
    base = re.sub(r"[^a-z0-9]+", "-", " ".join(p for p in parts if p).lower()).strip("-")[:80].strip("-")
    base = base or "filament"
    slug, n = base, 2
    while conn.execute("SELECT 1 FROM filament WHERE slug=?", (slug,)).fetchone():
        slug, n = f"{base}-{n}", n + 1
    return slug


def _maker_org(conn, org_name: str | None) -> int | None:
    """The maker's org id; a vendor org of that name becomes `both`, a missing one is created."""
    if not org_name:
        return None
    wanted = normalize_name(org_name)
    for row in conn.execute("SELECT id, name, kind FROM org ORDER BY id"):
        if normalize_name(row["name"]) == wanted:
            if row["kind"] == "vendor":
                inv_db.write(conn, "org", "update", {"kind": "both"}, row["id"])
            return row["id"]
    return inv_db.write(conn, "org", "insert", {"name": org_name, "kind": "manufacturer"})


def _same(a, b) -> bool:
    return normalize_name(a or "") == normalize_name(b or "")


def match(conn, fields: dict, maker_id: int | None) -> int | None:
    """An existing filament product with the same maker, material, line, form and color, else None.
    Color is the color code when both sides have one, else the color name."""
    rows = conn.execute(
        "SELECT p.id, p.manufacturer_id, f.material, f.line, f.color_name, f.color_code, f.form, "
        "f.shore_hardness FROM product p JOIN filament f ON f.product_id = p.id "
        "WHERE p.kind = 'filament' ORDER BY p.id").fetchall()
    for r in rows:
        if r["manufacturer_id"] != maker_id or r["form"] != fields["form"]:
            continue
        if not (_same(r["material"], fields["material"]) and _same(r["line"], fields["line"])):
            continue
        if fields["shore_hardness"] and r["shore_hardness"] and not _same(r["shore_hardness"],
                                                                          fields["shore_hardness"]):
            continue
        if r["color_code"] and fields["color_code"]:
            if r["color_code"] == fields["color_code"]:
                return r["id"]
        elif fields["color_name"] and _same(r["color_name"], fields["color_name"]):
            return r["id"]
    return None


def find_or_create(conn, fields: dict, raw_name: str, sku) -> int:
    """The product id for a filament line: a matched filament product, else a new product and filament row."""
    maker_id = _maker_org(conn, fields["manufacturer"])
    found = match(conn, fields, maker_id)
    if found is not None:
        return found
    name = _canonical_name(fields, raw_name)
    values = {"kind": "filament", "name": name, "manufacturer_id": maker_id}
    if sku:
        values["sku"] = sku
    product_id = inv_db.write(conn, "product", "insert", {k: v for k, v in values.items() if v is not None})
    row = {"product_id": product_id, "slug": _slug(conn, fields, raw_name)}
    for col in ("material", "line", "color_name", "color_code", "diameter_mm", "net_weight_g", "form",
                "shore_hardness"):
        if fields.get(col) is not None:
            row[col] = fields[col]
    inv_db.write(conn, "filament", "insert", row)
    return product_id

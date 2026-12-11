-- 003-slicing: design intent fields and the slice ledger. Times are local ISO 8601 like design.
-- `slice` is not part of fab_db.TABLES, so undo, export and generic updates never touch it.
-- age_min is checked across columns (child audience only) in fab.py, since SQLite cannot do that on ADD COLUMN.

ALTER TABLE design ADD COLUMN purpose TEXT CHECK (purpose IN ('decorative','functional','load_bearing'));
ALTER TABLE design ADD COLUMN audience TEXT CHECK (audience IN ('adult','child'));
ALTER TABLE design ADD COLUMN age_min INTEGER CHECK (age_min BETWEEN 0 AND 17);
ALTER TABLE design ADD COLUMN priority TEXT CHECK (priority IN ('quality','balanced','speed'));

CREATE TABLE slice (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  design_id TEXT NOT NULL REFERENCES design(design_id),
  label TEXT,
  source_path TEXT,
  source_sha256 TEXT,
  printer TEXT,
  model TEXT CHECK (model IN ('N7','N10')),
  presets_json TEXT,
  overrides_json TEXT,
  output_path TEXT,
  output_sha256 TEXT,
  seconds REAL,
  grams_json TEXT,
  filament_changes INTEGER,
  layers INTEGER,
  warnings_json TEXT,
  slicer_version TEXT,
  status TEXT NOT NULL CHECK (status IN ('ok','failed'))
);

CREATE INDEX slice_design ON slice (design_id);

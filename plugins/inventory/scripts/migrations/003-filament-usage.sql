-- 003-filament-usage: usage names its filament, equipment is a product kind, maintenance records time and parts.
-- The runner turns foreign keys off outside the transaction and runs PRAGMA foreign_key_check before it commits
-- (https://www.sqlite.org/lang_altertable.html#otheralter). `usage` and `product` are rebuilt because a CHECK and a
-- NOT NULL change; the rest is ALTER TABLE ADD COLUMN. Views that read those tables are dropped first and
-- recreated at the end.

DROP VIEW v_job_cost;
DROP VIEW v_spool_remaining;
DROP VIEW v_stock_on_hand;

-- filament: a stable name such as sunlu-pla-black
ALTER TABLE filament ADD COLUMN slug TEXT;
CREATE UNIQUE INDEX idx_filament_slug ON filament(slug);

-- product: kind gains 'equipment'
CREATE TABLE product_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('filament','consumable','tool','part','equipment')),
  manufacturer_id INTEGER REFERENCES org(id),
  name TEXT NOT NULL,
  sku TEXT,
  product_url TEXT,
  unit TEXT NOT NULL DEFAULT 'each' CHECK (unit IN ('g','each'))
);
INSERT INTO product_new (id, uid, created_at, updated_at, notes, kind, manufacturer_id, name, sku, product_url, unit)
  SELECT id, uid, created_at, updated_at, notes, kind, manufacturer_id, name, sku, product_url, unit FROM product;
DROP TABLE product;
ALTER TABLE product_new RENAME TO product;

-- usage: filament_id required, spool_id optional
CREATE TABLE usage_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  job_id INTEGER NOT NULL REFERENCES print_job(id),
  plate_no INTEGER,
  ams_unit_id INTEGER REFERENCES ams_unit(id),
  slot INTEGER,
  slot_color_hex TEXT,
  filament_id INTEGER NOT NULL REFERENCES filament(id),
  spool_id INTEGER REFERENCES spool(id),
  grams REAL NOT NULL,
  confidence TEXT NOT NULL DEFAULT 'confirmed' CHECK (confidence IN ('confirmed','assumed','unknown')),
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);
INSERT INTO usage_new (id, uid, created_at, updated_at, notes, job_id, plate_no, ams_unit_id, slot, slot_color_hex,
                       filament_id, spool_id, grams, confidence, is_estimate, source)
  SELECT u.id, u.uid, u.created_at, u.updated_at, u.notes, u.job_id, u.plate_no, u.ams_unit_id, u.slot,
         u.slot_color_hex,
         (SELECT f.id FROM spool s JOIN filament f ON f.product_id = s.product_id WHERE s.id = u.spool_id),
         u.spool_id, u.grams, u.confidence, u.is_estimate, u.source
  FROM usage u;
DROP TABLE usage;
ALTER TABLE usage_new RENAME TO usage;
CREATE INDEX idx_usage_spool ON usage(spool_id);
CREATE INDEX idx_usage_job ON usage(job_id);
CREATE INDEX idx_usage_filament ON usage(filament_id);

-- printer: the equipment product and the order line it was bought on
ALTER TABLE printer ADD COLUMN product_id INTEGER REFERENCES product(id);
ALTER TABLE printer ADD COLUMN order_line_id INTEGER REFERENCES order_line(id);

ALTER TABLE purchase_order ADD COLUMN expected_on TEXT;

-- maintenance: tasks, hands-on and machine time; parts used are stock moves that point back at it
ALTER TABLE maintenance ADD COLUMN tasks TEXT;
ALTER TABLE maintenance ADD COLUMN hands_on_minutes REAL;
ALTER TABLE maintenance ADD COLUMN machine_minutes REAL;
ALTER TABLE stock_move ADD COLUMN maintenance_id INTEGER REFERENCES maintenance(id);

-- import_run: one row per imported file, so the same file is never imported twice
CREATE TABLE import_run (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  sha256 TEXT NOT NULL UNIQUE,
  file_name TEXT
);

-- Views. Times are ISO 8601 text, so a plain string comparison orders them.

-- Grams left on a spool: the latest weighing minus the usage on that spool logged on jobs that finished (else
-- started) after it. Usage with no spool belongs to the filament, not to a spool.
CREATE VIEW v_spool_remaining AS
WITH latest AS (
  SELECT w.* FROM weighing w
  WHERE w.id = (SELECT w2.id FROM weighing w2 WHERE w2.spool_id = w.spool_id
                ORDER BY w2.at DESC, w2.id DESC LIMIT 1)
)
SELECT
  s.id AS spool_id,
  s.label AS label,
  COALESCE(latest.remaining_g, f.net_weight_g) - COALESCE((
    SELECT SUM(u.grams) FROM usage u JOIN print_job j ON j.id = u.job_id
    WHERE u.spool_id = s.id
      AND (latest.id IS NULL OR COALESCE(j.finished_at, j.started_at) > latest.at)
  ), 0) AS remaining_g,
  latest.at AS as_of,
  COALESCE(latest.method, 'nominal') AS method
FROM spool s
LEFT JOIN latest ON latest.spool_id = s.id
LEFT JOIN filament f ON f.product_id = s.product_id;

-- Grams of a filament on hand: its open spools' remaining grams, minus the usage with no spool on jobs dated
-- after the latest weigh-in of any of its spools (all of it when none has been weighed).
CREATE VIEW v_filament_on_hand AS
SELECT
  f.id AS filament_id,
  f.slug AS slug,
  COALESCE((SELECT SUM(r.remaining_g) FROM spool s JOIN v_spool_remaining r ON r.spool_id = s.id
            WHERE s.product_id = f.product_id AND s.status IN ('on_hand','in_use')), 0)
  - COALESCE((
    SELECT SUM(u.grams) FROM usage u JOIN print_job j ON j.id = u.job_id
    WHERE u.filament_id = f.id AND u.spool_id IS NULL
      AND COALESCE(j.finished_at, j.started_at) > COALESCE((
        SELECT MAX(w.at) FROM weighing w JOIN spool s ON s.id = w.spool_id WHERE s.product_id = f.product_id), '')
  ), 0) AS on_hand_g
FROM filament f;

-- Average price per kilogram of a filament over its spools that have a price.
CREATE VIEW v_filament_cost AS
SELECT f.id AS filament_id, AVG(c.cents_per_kg) AS avg_cents_per_kg
FROM filament f
JOIN spool s ON s.product_id = f.product_id
JOIN v_spool_cost c ON c.spool_id = s.id
WHERE c.cents_per_kg IS NOT NULL
GROUP BY f.id;

-- Filament cost of a job: each usage row at its spool's price per kilogram, else the filament's average.
-- Grams with neither are `unpriced_g`, and filament_cents is NULL while any are unpriced.
CREATE VIEW v_job_cost AS
WITH priced AS (
  SELECT u.job_id, u.grams,
         COALESCE(c.cents_per_kg, fc.avg_cents_per_kg) AS cents_per_kg
  FROM usage u
  LEFT JOIN v_spool_cost c ON c.spool_id = u.spool_id
  LEFT JOIN v_filament_cost fc ON fc.filament_id = u.filament_id
)
SELECT
  j.id AS job_id,
  j.label AS label,
  CASE WHEN COALESCE(SUM(CASE WHEN p.cents_per_kg IS NULL THEN p.grams END), 0) > 0 THEN NULL
       ELSE CAST(ROUND(SUM(p.grams * p.cents_per_kg / 1000.0)) AS INTEGER) END AS filament_cents,
  COALESCE(SUM(CASE WHEN p.cents_per_kg IS NULL THEN p.grams END), 0) AS unpriced_g
FROM print_job j
LEFT JOIN priced p ON p.job_id = j.id
GROUP BY j.id;

-- Stock of a product: the latest count plus the moves after it; with no count, every move.
CREATE VIEW v_stock_on_hand AS
WITH latest AS (
  SELECT m.* FROM stock_move m
  WHERE m.reason = 'count'
    AND m.id = (SELECT m2.id FROM stock_move m2
                WHERE m2.product_id = m.product_id AND m2.reason = 'count'
                ORDER BY m2.at DESC, m2.id DESC LIMIT 1)
)
SELECT
  p.id AS product_id,
  COALESCE(latest.qty, 0) + COALESCE((
    SELECT SUM(m.qty) FROM stock_move m
    WHERE m.product_id = p.id
      AND (latest.id IS NULL OR m.at > latest.at OR (m.at = latest.at AND m.id > latest.id))
  ), 0) AS qty
FROM product p
LEFT JOIN latest ON latest.product_id = p.id
WHERE EXISTS (SELECT 1 FROM stock_move m WHERE m.product_id = p.id);

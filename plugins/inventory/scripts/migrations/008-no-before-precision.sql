-- 008-no-before-precision: a finish date is a plain date. `date_precision` loses 'before'; rows that
-- used it become 'day' with their date unchanged. print_job is rebuilt because its CHECK changes (create
-- `_new`, copy, drop, rename, as in 004). Every view is dropped first and recreated at the end, as it was.
-- The runner turns foreign keys off and checks them before it commits.

UPDATE print_job SET date_precision = 'day' WHERE date_precision = 'before';

DROP VIEW v_spool_cost;
DROP VIEW v_stock_on_hand;
DROP VIEW v_job_cost;
DROP VIEW v_filament_cost;
DROP VIEW v_filament_on_hand;
DROP VIEW v_spool_remaining;

CREATE TABLE print_job_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  label TEXT NOT NULL UNIQUE,
  project_ref TEXT,
  file_ref TEXT,
  variant TEXT,
  printer_id INTEGER REFERENCES printer(id),
  nozzle_mm REAL,
  process_profile TEXT,
  filament_profile TEXT,
  started_at TEXT,
  finished_at TEXT,
  date_precision TEXT NOT NULL DEFAULT 'exact' CHECK (date_precision IN ('exact','day')),
  status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('printing','completed','failed','cancelled')),
  quantity INTEGER NOT NULL DEFAULT 1,
  est_minutes REAL,
  est_grams REAL,
  actual_minutes REAL,
  actual_grams REAL,
  figures_source TEXT CHECK (figures_source IS NULL OR figures_source IN ('hand','rfid','slicer','printer_screen','import')),
  filament_changes INTEGER,
  purge_g REAL,
  support_g REAL,
  tower_g REAL,
  result TEXT,
  lesson_ref TEXT,
  photo_refs TEXT,
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);
INSERT INTO print_job_new (id, uid, created_at, updated_at, notes, label, project_ref, file_ref, variant, printer_id, nozzle_mm, process_profile, filament_profile, started_at, finished_at, date_precision, status, quantity, est_minutes, est_grams, actual_minutes, actual_grams, figures_source, filament_changes, purge_g, support_g, tower_g, result, lesson_ref, photo_refs, is_estimate, source)
  SELECT id, uid, created_at, updated_at, notes, label, project_ref, file_ref, variant, printer_id, nozzle_mm, process_profile, filament_profile, started_at, finished_at, date_precision, status, quantity, est_minutes, est_grams, actual_minutes, actual_grams, figures_source, filament_changes, purge_g, support_g, tower_g, result, lesson_ref, photo_refs, is_estimate, source FROM print_job;
DROP TABLE print_job;
ALTER TABLE print_job_new RENAME TO print_job;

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

CREATE VIEW v_filament_cost AS
SELECT f.id AS filament_id, AVG(c.cents_per_kg) AS avg_cents_per_kg
FROM filament f
JOIN spool s ON s.product_id = f.product_id
JOIN v_spool_cost c ON c.spool_id = s.id
WHERE c.cents_per_kg IS NOT NULL
GROUP BY f.id;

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

CREATE VIEW v_spool_cost AS
SELECT
  s.id AS spool_id,
  ol.list_unit * 1000.0 / NULLIF(f.net_weight_g, 0) AS cents_per_kg
FROM spool s
LEFT JOIN order_line ol ON ol.id = s.order_line_id
LEFT JOIN filament f ON f.product_id = s.product_id;

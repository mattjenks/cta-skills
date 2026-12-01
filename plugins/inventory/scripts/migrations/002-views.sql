-- 002-views: derived figures. Nothing here is stored; every number is computed from the facts.
-- Times are ISO 8601 text, so a plain string comparison orders them, and a date alone sorts before any time
-- on that day.

-- Grams left on a spool: the latest weighing (by time, then id) minus the usage logged on jobs that
-- finished (else started) after it. With no weighing, the nominal net weight minus all usage.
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

-- Price per kilogram of a spool: the order line's list price per unit over the net weight. NULL without one.
CREATE VIEW v_spool_cost AS
SELECT
  s.id AS spool_id,
  ol.list_unit * 1000.0 / NULLIF(f.net_weight_g, 0) AS cents_per_kg
FROM spool s
LEFT JOIN order_line ol ON ol.id = s.order_line_id
LEFT JOIN filament f ON f.product_id = s.product_id;

-- Filament cost of a job in cents: the grams used on each spool times that spool's price per kilogram.
CREATE VIEW v_job_cost AS
SELECT
  j.id AS job_id,
  j.label AS label,
  CAST(ROUND(SUM(u.grams * c.cents_per_kg / 1000.0)) AS INTEGER) AS filament_cents
FROM print_job j
LEFT JOIN usage u ON u.job_id = j.id
LEFT JOIN v_spool_cost c ON c.spool_id = u.spool_id
GROUP BY j.id;

-- Stock of a product: the latest count (by time, then id) plus the moves after it; with no count, every move.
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

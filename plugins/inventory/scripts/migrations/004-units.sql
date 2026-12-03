-- 004-units: every purchased item is a unit with its own lifecycle events, intake keeps its own ledger.
-- `product`, `purchase_order` and `order_line` are rebuilt because a CHECK changes (create `_new`, copy, drop,
-- rename, as in 003); `spool` only gains a column. Views that read those tables are dropped first and
-- recreated at the end. The runner turns foreign keys off and checks them before it commits.

DROP VIEW v_job_cost;
DROP VIEW v_filament_cost;
DROP VIEW v_filament_on_hand;
DROP VIEW v_spool_cost;
DROP VIEW v_spool_remaining;
DROP VIEW v_stock_on_hand;

-- Guard: two orders with one vendor and number cannot take the unique index. RAISE takes only a string
-- literal before SQLite 3.47, so the message is fixed here and inv_db.migrate names the pair after rollback.
CREATE TEMP TABLE _dup_guard (vendor_id INTEGER, order_number TEXT);
CREATE TEMP TRIGGER _dup_guard_abort BEFORE INSERT ON _dup_guard
BEGIN
  SELECT RAISE(ABORT, 'duplicate order number for one vendor; merge or renumber them first');
END;
INSERT INTO _dup_guard
  SELECT vendor_id, order_number FROM purchase_order
  WHERE order_number IS NOT NULL AND vendor_id IS NOT NULL
  GROUP BY vendor_id, order_number HAVING count(*) > 1;
DROP TABLE _dup_guard;

-- product: kind gains 'goods'
CREATE TABLE product_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('filament','consumable','tool','part','equipment','goods')),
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

-- purchase_order: source gains 'email', 'chat', 'receipt'
CREATE TABLE purchase_order_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  label TEXT NOT NULL UNIQUE,
  vendor_id INTEGER REFERENCES org(id),
  order_number TEXT,
  ordered_on TEXT,
  received_on TEXT,
  list_total INTEGER,
  tax INTEGER,
  shipping INTEGER,
  discount INTEGER,
  paid_total INTEGER,
  payment_note TEXT,
  return_by TEXT,
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand'
    CHECK (source IN ('hand','rfid','slicer','printer_screen','import','email','chat','receipt')),
  expected_on TEXT
);
INSERT INTO purchase_order_new (id, uid, created_at, updated_at, notes, label, vendor_id, order_number, ordered_on,
                                received_on, list_total, tax, shipping, discount, paid_total, payment_note,
                                return_by, is_estimate, source, expected_on)
  SELECT id, uid, created_at, updated_at, notes, label, vendor_id, order_number, ordered_on, received_on,
         list_total, tax, shipping, discount, paid_total, payment_note, return_by, is_estimate, source, expected_on
  FROM purchase_order;
DROP TABLE purchase_order;
ALTER TABLE purchase_order_new RENAME TO purchase_order;
CREATE UNIQUE INDEX ux_order_vendor_number ON purchase_order(vendor_id, order_number)
  WHERE order_number IS NOT NULL AND vendor_id IS NOT NULL;

-- order_line: source gains 'email', 'chat', 'receipt'
CREATE TABLE order_line_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  order_id INTEGER NOT NULL REFERENCES purchase_order(id),
  product_id INTEGER NOT NULL REFERENCES product(id),
  qty INTEGER NOT NULL DEFAULT 1,
  list_unit INTEGER,
  tax INTEGER,
  paid INTEGER,
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  is_gift INTEGER NOT NULL DEFAULT 0 CHECK (is_gift IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand'
    CHECK (source IN ('hand','rfid','slicer','printer_screen','import','email','chat','receipt'))
);
INSERT INTO order_line_new (id, uid, created_at, updated_at, notes, order_id, product_id, qty, list_unit, tax, paid,
                            is_estimate, is_gift, source)
  SELECT id, uid, created_at, updated_at, notes, order_id, product_id, qty, list_unit, tax, paid,
         is_estimate, is_gift, source FROM order_line;
DROP TABLE order_line;
ALTER TABLE order_line_new RENAME TO order_line;
CREATE INDEX idx_order_line_order ON order_line(order_id);

-- unit: one purchased item; a line of qty 3 has units 1, 2 and 3
CREATE TABLE unit (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  order_line_id INTEGER NOT NULL REFERENCES order_line(id),
  seq INTEGER NOT NULL,
  product_id INTEGER REFERENCES product(id),
  UNIQUE (order_line_id, seq)
);

CREATE TABLE unit_event (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  unit_id INTEGER NOT NULL REFERENCES unit(id) ON DELETE CASCADE,
  at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ORDERED','PROCESSING','SHIPPED','IN_TRANSIT','OUT_FOR_DELIVERY',
    'DELIVERED','RECEIVED','DELAYED','ON_HOLD','DELIVERY_ATTEMPTED','AVAILABLE_FOR_PICKUP','LOST','DAMAGED',
    'RETURNING','RETURNED','CANCELLED')),
  source TEXT NOT NULL CHECK (source IN ('email','chat','receipt','hand','import')),
  source_ref TEXT,
  detail TEXT
);
CREATE INDEX idx_unit_event_unit ON unit_event(unit_id, at);

-- unit_shipment: which logistics shipment carries a unit (a shipment uid, never a foreign key across databases)
CREATE TABLE unit_shipment (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  unit_id INTEGER REFERENCES unit(id) ON DELETE CASCADE,
  shipment_uid TEXT NOT NULL,
  role TEXT CHECK (role IN ('inbound','return')),
  UNIQUE (unit_id, shipment_uid)
);

-- intake_seen: every event id intake has applied, so a re-run does nothing
CREATE TABLE intake_seen (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  event_id TEXT NOT NULL UNIQUE,
  outcome TEXT CHECK (outcome IN ('recorded','skipped','pending'))
);

-- intake_pending: a line intake could not place, or a status it held back, until the owner resolves it
CREATE TABLE intake_pending (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  event_id TEXT,
  line_index INTEGER,
  name TEXT,
  qty INTEGER,
  reason TEXT,
  order_id INTEGER REFERENCES purchase_order(id),
  held_status TEXT CHECK (held_status IN ('CANCELLED','RECEIVED') OR held_status IS NULL),
  resolved_at TEXT,
  resolution TEXT
);

ALTER TABLE spool ADD COLUMN unit_id INTEGER REFERENCES unit(id);

-- Backfill: qty units per line, one event per unit, spools linked in id order. Uids are drawn once, into temp
-- tables, so each row and its `record` entry agree.
CREATE TEMP TABLE _unit_seed (
  order_line_id INTEGER, seq INTEGER, product_id INTEGER, uid TEXT, event_uid TEXT,
  status TEXT, at TEXT
);
INSERT INTO _unit_seed (order_line_id, seq, product_id, uid, event_uid, status, at)
WITH RECURSIVE s(line_id, seq, qty) AS (
  SELECT id, 1, qty FROM order_line WHERE qty >= 1
  UNION ALL
  SELECT line_id, seq + 1, qty FROM s WHERE seq < qty
)
SELECT ol.id, s.seq, ol.product_id, lower(hex(randomblob(16))), lower(hex(randomblob(16))),
       CASE WHEN po.received_on IS NOT NULL THEN 'RECEIVED' ELSE 'ORDERED' END,
       CASE WHEN po.received_on IS NOT NULL
              THEN po.received_on || CASE WHEN instr(po.received_on, 'T') > 0 THEN '' ELSE 'T00:00:00' END
            WHEN po.ordered_on IS NOT NULL
              THEN po.ordered_on || CASE WHEN instr(po.ordered_on, 'T') > 0 THEN '' ELSE 'T00:00:00' END
            ELSE po.created_at END
FROM s
JOIN order_line ol ON ol.id = s.line_id
JOIN purchase_order po ON po.id = ol.order_id;

INSERT INTO record (uid, table_name) SELECT uid, 'unit' FROM _unit_seed;
INSERT INTO record (uid, table_name) SELECT event_uid, 'unit_event' FROM _unit_seed;
INSERT INTO unit (uid, order_line_id, seq, product_id)
  SELECT uid, order_line_id, seq, product_id FROM _unit_seed ORDER BY order_line_id, seq;
INSERT INTO unit_event (uid, unit_id, at, status, source)
  SELECT d.event_uid, u.id, d.at, d.status, 'import'
  FROM _unit_seed d JOIN unit u ON u.uid = d.uid ORDER BY u.id;
DROP TABLE _unit_seed;

UPDATE spool SET unit_id = (
  SELECT u.id FROM unit u
  WHERE u.order_line_id = spool.order_line_id
    AND u.seq = (SELECT count(*) FROM spool s2 WHERE s2.order_line_id = spool.order_line_id AND s2.id <= spool.id)
) WHERE order_line_id IS NOT NULL;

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

-- Price per kilogram of a spool: the order line's list price per unit over the net weight. NULL without one.
CREATE VIEW v_spool_cost AS
SELECT
  s.id AS spool_id,
  ol.list_unit * 1000.0 / NULLIF(f.net_weight_g, 0) AS cents_per_kg
FROM spool s
LEFT JOIN order_line ol ON ol.id = s.order_line_id
LEFT JOIN filament f ON f.product_id = s.product_id;

-- 001-initial: inventory database. Money is integer cents, weight is grams, times are local ISO 8601.
-- No column holds a printer access code, LAN IP, serial number, payment card or login.

CREATE TABLE record (
  uid TEXT PRIMARY KEY,
  table_name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT
);

CREATE TABLE link (
  id INTEGER PRIMARY KEY,
  from_uid TEXT NOT NULL REFERENCES record(uid) ON DELETE CASCADE,
  to_uid TEXT NOT NULL REFERENCES record(uid) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  UNIQUE (from_uid, to_uid, kind),
  CHECK (from_uid <> to_uid)
);

CREATE TABLE change_log (
  id INTEGER PRIMARY KEY,
  table_name TEXT NOT NULL,
  row_id INTEGER NOT NULL,
  op TEXT NOT NULL CHECK (op IN ('insert','update','delete')),
  before_json TEXT,
  after_json TEXT,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT
);

CREATE TABLE org (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'vendor' CHECK (kind IN ('manufacturer','vendor','both')),
  url TEXT
);

CREATE TABLE product (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('filament','consumable','tool','part')),
  manufacturer_id INTEGER REFERENCES org(id),
  name TEXT NOT NULL,
  sku TEXT,
  product_url TEXT,
  unit TEXT NOT NULL DEFAULT 'each' CHECK (unit IN ('g','each'))
);

CREATE TABLE filament (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  product_id INTEGER NOT NULL UNIQUE REFERENCES product(id),
  material TEXT NOT NULL,
  line TEXT,
  color_name TEXT,
  color_code TEXT,
  color_hex TEXT,
  diameter_mm REAL,
  net_weight_g REAL,
  form TEXT NOT NULL DEFAULT 'spool' CHECK (form IN ('spool','refill')),
  abrasive INTEGER NOT NULL DEFAULT 0 CHECK (abrasive IN (0,1)),
  has_rfid INTEGER NOT NULL DEFAULT 0 CHECK (has_rfid IN (0,1)),
  printer_note TEXT
);

CREATE TABLE purchase_order (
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
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE order_line (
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
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE spool (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  label TEXT NOT NULL UNIQUE,
  product_id INTEGER REFERENCES product(id),
  order_line_id INTEGER REFERENCES order_line(id),
  status TEXT NOT NULL DEFAULT 'on_hand' CHECK (status IN ('on_order','on_hand','in_use','used_up','lost')),
  location TEXT,
  tare_g REAL,
  received_on TEXT,
  opened_on TEXT,
  emptied_on TEXT,
  rfid_uid TEXT,
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE printer (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  label TEXT NOT NULL UNIQUE,
  model TEXT,
  nozzle_mm REAL
);

CREATE TABLE ams_unit (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  printer_id INTEGER NOT NULL REFERENCES printer(id),
  model TEXT,
  slots INTEGER
);

CREATE TABLE print_job (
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
  date_precision TEXT NOT NULL DEFAULT 'exact' CHECK (date_precision IN ('exact','day','before')),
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

CREATE TABLE weighing (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  spool_id INTEGER NOT NULL REFERENCES spool(id),
  at TEXT NOT NULL,
  remaining_g REAL NOT NULL,
  method TEXT NOT NULL DEFAULT 'scale' CHECK (method IN ('scale','rfid','reported','estimate')),
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE stock_move (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  product_id INTEGER NOT NULL REFERENCES product(id),
  at TEXT NOT NULL,
  qty REAL NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('received','used','lost','count')),
  order_line_id INTEGER REFERENCES order_line(id),
  job_id INTEGER REFERENCES print_job(id),
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE usage (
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
  spool_id INTEGER NOT NULL REFERENCES spool(id),
  grams REAL NOT NULL,
  confidence TEXT NOT NULL DEFAULT 'confirmed' CHECK (confidence IN ('confirmed','assumed','unknown')),
  is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE TABLE maintenance (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  printer_id INTEGER NOT NULL REFERENCES printer(id),
  at TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('calibrate','oil','nozzle_change','clean','repair','other')),
  job_id INTEGER REFERENCES print_job(id),
  lesson_ref TEXT,
  source TEXT NOT NULL DEFAULT 'hand' CHECK (source IN ('hand','rfid','slicer','printer_screen','import'))
);

CREATE INDEX idx_link_to ON link(to_uid);
CREATE INDEX idx_spool_product ON spool(product_id);
CREATE INDEX idx_weighing_spool ON weighing(spool_id, at);
CREATE INDEX idx_usage_spool ON usage(spool_id);
CREATE INDEX idx_usage_job ON usage(job_id);
CREATE INDEX idx_stock_move_product ON stock_move(product_id, at);
CREATE INDEX idx_order_line_order ON order_line(order_id);

-- 001-initial: logistics database. Money is integer cents, weight is ounces, times are local ISO 8601.
-- No column holds a login, payment card or mailbox credential.

CREATE TABLE record (
  uid TEXT PRIMARY KEY,
  table_name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT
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

CREATE TABLE shipment (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  direction TEXT NOT NULL CHECK (direction IN ('in','out','return')),
  carrier TEXT NOT NULL,
  tracking_number TEXT NOT NULL,
  recipient TEXT,
  store TEXT,
  order_number TEXT,
  description TEXT,
  status TEXT NOT NULL DEFAULT 'unknown' CHECK (status IN
    ('pre_transit','in_transit','out_for_delivery','delivered','exception','returned','unknown')),
  status_detail TEXT,
  location TEXT,
  eta TEXT,
  eta_source TEXT CHECK (eta_source IN ('carrier_page','email','hand')),
  delivered_at TEXT,
  last_event_at TEXT,
  received_at TEXT,
  condition TEXT CHECK (condition IN ('ok','damaged','missing_items','wrong_item')),
  cost_cents INTEGER,
  service TEXT,
  return_of TEXT,
  rma TEXT,
  return_by TEXT,
  refund_status TEXT CHECK (refund_status IN ('pending','refunded','denied')),
  order_ref TEXT,
  source_mailbox TEXT,
  archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
  UNIQUE (carrier, tracking_number)
);

CREATE TABLE shipment_event (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  shipment_id INTEGER NOT NULL REFERENCES shipment(id) ON DELETE CASCADE,
  at TEXT NOT NULL,
  status TEXT,
  location TEXT,
  detail TEXT,
  source TEXT,
  source_ref TEXT
);

CREATE INDEX idx_shipment_event_shipment_at ON shipment_event(shipment_id, at);

CREATE TABLE mail_seen (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  mailbox TEXT NOT NULL,
  message_id TEXT NOT NULL,
  seen_at TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('captured','updated','no_tracking','skipped')),
  action TEXT CHECK (action IN ('archived','trashed','kept') OR action IS NULL),
  UNIQUE (mailbox, message_id)
);

CREATE TABLE quote (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  carrier TEXT NOT NULL,
  service TEXT,
  price_cents INTEGER NOT NULL,
  is_estimate INTEGER NOT NULL DEFAULT 1,
  days INTEGER,
  from_zip TEXT,
  to_zip TEXT,
  weight_oz REAL,
  dims TEXT,
  source_url TEXT,
  quoted_at TEXT
);

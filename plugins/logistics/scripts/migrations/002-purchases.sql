-- 002-purchases: a shipment may have no tracking number yet. `shipment` is rebuilt because tracking_number loses
-- NOT NULL and UNIQUE (carrier, tracking_number) becomes two partial unique indexes. Ids are kept, so
-- shipment_event.shipment_id still points at the same rows. The runner turns foreign keys off around migrations.

CREATE TABLE shipment_new (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  direction TEXT NOT NULL CHECK (direction IN ('in','out','return')),
  carrier TEXT NOT NULL,
  tracking_number TEXT,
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
  package_index INTEGER,
  package_count INTEGER,
  exception_kind TEXT CHECK (exception_kind IN ('delayed','on_hold','attempted','pickup','lost','damaged')
                             OR exception_kind IS NULL)
);
INSERT INTO shipment_new (id, uid, created_at, updated_at, notes, direction, carrier, tracking_number, recipient,
                          store, order_number, description, status, status_detail, location, eta, eta_source,
                          delivered_at, last_event_at, received_at, condition, cost_cents, service, return_of, rma,
                          return_by, refund_status, order_ref, source_mailbox, archived)
  SELECT id, uid, created_at, updated_at, notes, direction, carrier, tracking_number, recipient,
         store, order_number, description, status, status_detail, location, eta, eta_source,
         delivered_at, last_event_at, received_at, condition, cost_cents, service, return_of, rma,
         return_by, refund_status, order_ref, source_mailbox, archived
  FROM shipment;
DROP TABLE shipment;
ALTER TABLE shipment_new RENAME TO shipment;

CREATE UNIQUE INDEX ux_shipment_number ON shipment(carrier, tracking_number) WHERE tracking_number IS NOT NULL;
CREATE UNIQUE INDEX ux_shipment_package ON shipment(store, order_number, package_index)
  WHERE tracking_number IS NULL;

DROP INDEX IF EXISTS idx_shipment_event_shipment_at;
CREATE INDEX idx_shipment_event_shipment_at ON shipment_event(shipment_id, at);

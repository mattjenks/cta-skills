-- Orders and lists. No foreign key cascades: a hidden delete would miss change_log.

CREATE TABLE order_type (code TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL, sort INTEGER NOT NULL, retired_on TEXT);
INSERT INTO order_type (code, label, sort) VALUES ('sale', 'Sale', 1), ('gift', 'Gift', 2), ('rnd', 'R&D', 3);

CREATE TABLE order_status (code TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL, sort INTEGER NOT NULL, retired_on TEXT);
INSERT INTO order_status (code, label, sort) VALUES
  ('requested', 'Requested', 1), ('designing', 'Designing', 2), ('prototyping', 'Prototyping', 3),
  ('approved', 'Approved', 4), ('printing', 'Printing', 5), ('finishing', 'Finishing', 6), ('ready', 'Ready', 7),
  ('delivered', 'Delivered', 8), ('closed', 'Closed', 9), ('on_hold', 'On hold', 10), ('cancelled', 'Cancelled', 11);

CREATE TABLE waiting_on (code TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL, sort INTEGER NOT NULL, retired_on TEXT);
INSERT INTO waiting_on (code, label, sort) VALUES ('me', 'Me', 1), ('them', 'Them', 2), ('nobody', 'Nobody', 3);

CREATE TABLE arrival (code TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL, sort INTEGER NOT NULL, retired_on TEXT);
INSERT INTO arrival (code, label, sort) VALUES
  ('text', 'Text', 1), ('in_person', 'In person', 2), ('phone', 'Phone', 3), ('email', 'Email', 4),
  ('passed_on', 'Passed on by someone', 5), ('own_idea', 'My own idea', 6);

CREATE TABLE link_role (code TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL, sort INTEGER NOT NULL, retired_on TEXT);
INSERT INTO link_role (code, label, sort) VALUES
  ('inspiration', 'Inspiration', 1), ('reference', 'Reference', 2), ('source_model', 'Source model', 3);

CREATE TABLE print_order (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT REFERENCES order_type(code),
  display_name TEXT NOT NULL,
  contact_id TEXT,
  customer_number TEXT,
  arrived_by TEXT REFERENCES arrival(code),
  passed_on_by TEXT,
  asked_on TEXT NOT NULL,
  due_on TEXT,
  due_estimated INTEGER CHECK (due_estimated IN (0, 1)),
  occasion TEXT,
  status TEXT REFERENCES order_status(code),
  waiting_on TEXT REFERENCES waiting_on(code),
  notes TEXT,
  last_activity_at TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX print_order_status_due_on ON print_order (status, due_on);
CREATE INDEX print_order_display_name ON print_order (display_name);
CREATE INDEX print_order_contact_id ON print_order (contact_id);
CREATE INDEX print_order_customer_number ON print_order (customer_number);
CREATE INDEX print_order_type ON print_order (type);
CREATE INDEX print_order_waiting_on ON print_order (waiting_on);
CREATE INDEX print_order_arrived_by ON print_order (arrived_by);

CREATE TABLE item (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES print_order(id),
  description TEXT NOT NULL,
  quantity INTEGER CHECK (typeof(quantity) IN ('integer', 'null') AND quantity > 0),
  width_mm REAL CHECK (typeof(width_mm) IN ('integer', 'real', 'null') AND width_mm > 0),
  depth_mm REAL CHECK (typeof(depth_mm) IN ('integer', 'real', 'null') AND depth_mm > 0),
  height_mm REAL CHECK (typeof(height_mm) IN ('integer', 'real', 'null') AND height_mm > 0),
  size_estimated INTEGER CHECK (size_estimated IN (0, 1)),
  material TEXT,
  finish TEXT,
  intended_use TEXT,
  for_child INTEGER CHECK (for_child IN (0, 1)),
  special_requirements TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX item_order_id ON item (order_id);

CREATE TABLE item_color (
  id INTEGER PRIMARY KEY,
  item_id INTEGER REFERENCES item(id),
  part TEXT,
  color TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX item_color_item_id ON item_color (item_id);

CREATE TABLE item_design (
  id INTEGER PRIMARY KEY,
  item_id INTEGER REFERENCES item(id),
  design_id TEXT,
  title TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  UNIQUE (item_id, design_id)
);
CREATE INDEX item_design_design_id ON item_design (design_id);

CREATE TABLE item_job (
  id INTEGER PRIMARY KEY,
  item_id INTEGER REFERENCES item(id),
  job_label TEXT,
  role TEXT CHECK (role IN ('prototype', 'final', 'reprint')),
  reason TEXT,
  checked INTEGER CHECK (checked IN (0, 1)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  UNIQUE (item_id, job_label),
  CHECK (role <> 'reprint' OR (reason IS NOT NULL AND trim(reason, char(9, 10, 13, 32)) <> ''))
);

CREATE TABLE link (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES print_order(id),
  item_id INTEGER REFERENCES item(id),
  url TEXT,
  label TEXT,
  role TEXT REFERENCES link_role(code),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX link_order_id ON link (order_id);
CREATE INDEX link_item_id ON link (item_id);
CREATE INDEX link_role_code ON link (role);

CREATE TABLE photo (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES print_order(id),
  item_id INTEGER REFERENCES item(id),
  path TEXT,
  sha256 TEXT,
  caption TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  UNIQUE (order_id, sha256)
);
CREATE INDEX photo_item_id ON photo (item_id);

CREATE TABLE status_change (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES print_order(id),
  old_status TEXT REFERENCES order_status(code),
  new_status TEXT REFERENCES order_status(code),
  on_date TEXT,
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX status_change_order ON status_change (order_id, new_status, id);
CREATE INDEX status_change_new_status ON status_change (new_status, on_date);
CREATE INDEX status_change_old_status ON status_change (old_status);

CREATE TABLE not_needed (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES print_order(id),
  item_id INTEGER REFERENCES item(id),
  detail TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX not_needed_order_id ON not_needed (order_id);
CREATE INDEX not_needed_item_id ON not_needed (item_id);

CREATE TABLE change_log (
  id INTEGER PRIMARY KEY,
  table_name TEXT NOT NULL,
  row_id INTEGER NOT NULL,
  op TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  at TEXT NOT NULL,
  batch INTEGER NOT NULL,
  undo_of INTEGER,
  undone_by INTEGER,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
CREATE INDEX change_log_batch ON change_log (batch);

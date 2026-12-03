-- 005-tags: tags on orders, lines and units. `tag_link` holds one row per (target, tag); `tag_exempt` marks the
-- orders that existed before this migration, which are never reported as untagged.

CREATE TABLE tag_link (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE REFERENCES record(uid),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  target TEXT NOT NULL CHECK (target IN ('order','line','unit')),
  target_id INTEGER NOT NULL,
  tag TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('config','email','chat','photo','hand')),
  UNIQUE (target, target_id, tag)
);
CREATE INDEX idx_tag_link_tag ON tag_link(tag);

ALTER TABLE purchase_order ADD COLUMN tag_exempt INTEGER NOT NULL DEFAULT 0 CHECK (tag_exempt IN (0,1));
UPDATE purchase_order SET tag_exempt = 1;

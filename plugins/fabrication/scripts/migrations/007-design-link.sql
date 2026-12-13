-- 007-design-link: reference links for a design (original page, parts, remix source, references).

CREATE TABLE design_link (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  design_id TEXT NOT NULL REFERENCES design(design_id),
  url TEXT NOT NULL CHECK (url LIKE 'http://%' OR url LIKE 'https://%'),
  label TEXT,
  role TEXT NOT NULL DEFAULT 'part' CHECK (role IN ('original','part','remix_of','reference')),
  UNIQUE (design_id, url)
);

CREATE INDEX design_link_design_id ON design_link (design_id);

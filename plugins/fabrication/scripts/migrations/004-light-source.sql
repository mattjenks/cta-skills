-- 004-light-source: the lights a lithophane can be built around, with a size fact marked listed or measured.
-- sources_json maps each fact name to 'listed' or 'measured'. bore_mm stays NULL until measured.

CREATE TABLE light_source (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  name TEXT NOT NULL UNIQUE,
  model TEXT,
  diameter_mm REAL,
  length_mm REAL,
  battery TEXT,
  switch TEXT,
  weight_g REAL,
  hanging_point TEXT,
  sources_json TEXT NOT NULL DEFAULT '{}',
  bore_mm REAL,
  bore_job TEXT,
  confidence TEXT NOT NULL DEFAULT 'assumed' CHECK (confidence IN ('confirmed','assumed','secondhand','contradicted')),
  source_ref TEXT
);

INSERT INTO light_source (name, model, diameter_mm, length_mm, battery, switch, weight_g, hanging_point,
                          sources_json, confidence, source_ref, notes)
VALUES ('Yizhet LED balloon light FSK-001', 'FSK-001', 14, 38, '3 x LR41', 'twist cap', 3.6, 'eyelet on the cap',
        '{"diameter_mm":"listed","length_mm":"listed","battery":"listed","switch":"listed","weight_g":"listed","hanging_point":"listed"}',
        'assumed', 'Amazon B08BFK9HSW listing, read 2026-12-11', '30 ordered 2026-12-11, due 2026-12-13');

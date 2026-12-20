-- 011-toy-safety: toy rules, the design's toy checks, and the seed rules.
-- Rows are only added to design_toy_check. The newest row per design and rule is the current result.

CREATE TABLE toy_rule (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  slug TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  check_text TEXT NOT NULL,
  stage TEXT NOT NULL CHECK (stage IN ('start','concept','prep','closeout')),
  max_age INTEGER NOT NULL CHECK (max_age BETWEEN 0 AND 17),
  source TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  retired_at TEXT
);

CREATE TABLE design_toy_check (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  design_id TEXT NOT NULL REFERENCES design(design_id),
  rule_id INTEGER NOT NULL REFERENCES toy_rule(id),
  result TEXT NOT NULL CHECK (result IN ('pass','fail','override')),
  note TEXT,
  job_label TEXT
);
CREATE INDEX design_toy_check_lookup ON design_toy_check (design_id, rule_id, id);

INSERT INTO toy_rule (slug, title, check_text, stage, max_age, source) VALUES
  ('age-intent', 'Child audience and age recorded',
   'The design records `audience: child` and `age_min`', 'start', 17,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety'),
  ('magnets-planned', 'Magnets enclosed',
   'Every planned magnet is fully enclosed and cannot come out', 'start', 13,
   'https://www.cpsc.gov/Business--Manufacturing/Business-Education/FAQ?p=3071'),
  ('small-parts-banned', 'Small parts cylinder',
   'No part fits the small parts cylinder (16 CFR 1501)', 'concept', 2,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety/ASTM-F-963-Chart'),
  ('small-parts-warning', 'Choking-hazard warning',
   'Parts that fit the cylinder carry a choking-hazard warning (ages 3 to 5) (age limit unverified)', 'concept', 5,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety/ASTM-F-963-Chart'),
  ('detachable-parts', 'Detachable parts',
   'Every part that could break off or detach is fixed or too large to swallow', 'concept', 13,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety/ASTM-F-963-Chart'),
  ('points-edges', 'Sharp points and edges',
   'The design has no sharp points or edges (16 CFR 1500.48 and 1500.49) (age limit unverified)', 'concept', 7,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety'),
  ('pinch-entrapment', 'Pinch and entrapment points',
   'Joints, hinges and holes cannot pinch or trap a finger', 'concept', 13,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety'),
  ('material-papers', 'Material and paint records',
   'The filament and any paint are recorded with their safety data sheet; no lead paint', 'prep', 12,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety'),
  ('magnet-pockets-closed', 'Magnet pockets closed',
   'Magnet pockets are closed in the model, with no through-hole', 'prep', 13,
   'https://www.cpsc.gov/Business--Manufacturing/Business-Education/FAQ?p=3071'),
  ('printed-edges', 'Printed edges clean',
   'The printed part has no sharp edges, points or support remnants', 'closeout', 7,
   'https://cpsc.gov/Business--Manufacturing/Business-Education/Toy-Safety'),
  ('tracking-record', 'Batch tracking record',
   'The design records the maker, place, date and the job label as the batch', 'closeout', 12,
   'https://cpsc.gov/Business--Manufacturing/Small-Business-Resources/Small-Batch-Manufacturers-and-Third-Party-');

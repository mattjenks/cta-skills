-- 001-initial: fabrication database. Times are local ISO 8601. Asset paths are relative to the workspace.
-- No column holds a printer access code, LAN IP, serial number, payment card or login.

CREATE TABLE design (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  design_id TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  kind TEXT CHECK (kind IN ('lithophane','relief','functional','lightbox','toy','fidget','decoration','remix','other')),
  origin TEXT NOT NULL DEFAULT 'original' CHECK (origin IN ('original','remix','download')),
  status TEXT NOT NULL DEFAULT 'idea' CHECK (status IN ('idea','concept','mesh','validated','sliced','printed','closed','dropped')),
  brief TEXT,
  source_url TEXT,
  license TEXT,
  kb_ref TEXT,
  one_shot INTEGER CHECK (one_shot IN (0, 1)),
  one_shot_note TEXT,
  hand_tools INTEGER CHECK (hand_tools IN (0, 1)),
  closed_at TEXT,
  drop_reason TEXT
);

CREATE TABLE design_job (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  design_id TEXT NOT NULL REFERENCES design(design_id),
  job_label TEXT NOT NULL,
  role TEXT CHECK (role IN ('test','prototype','final')),
  seq INTEGER NOT NULL,
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1)),
  UNIQUE (design_id, job_label)
);

CREATE TABLE asset (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  design_id TEXT NOT NULL REFERENCES design(design_id),
  job_label TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('reference','idea_photo','concept','render','preview','slice_screenshot','prototype_photo','final_photo','mesh','model_3mf','stl','blend','report','other')),
  view TEXT NOT NULL DEFAULT 'none' CHECK (view IN ('front','back','left','right','top','underside','three_quarter','detail','none')),
  path TEXT NOT NULL,
  sha256 TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0, 1)),
  prompt TEXT,
  source TEXT CHECK (source IN ('photos','chat','file','generated','kb')),
  photos_id TEXT,
  gallery_at TEXT,
  UNIQUE (design_id, path)
);

CREATE TABLE lesson (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  topic TEXT NOT NULL,
  statement TEXT NOT NULL,
  printer TEXT,
  nozzle_mm REAL,
  filament TEXT,
  plate TEXT,
  firmware TEXT,
  confidence TEXT NOT NULL DEFAULT 'assumed' CHECK (confidence IN ('confirmed','assumed','secondhand','contradicted')),
  origin TEXT CHECK (origin IN ('manufacturer','personal_test','community','chat','kb_migration')),
  evidence TEXT,
  evidence_job TEXT,
  checked_on TEXT,
  design_id TEXT,
  superseded_by INTEGER REFERENCES lesson(id),
  source_ref TEXT,
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1))
);

CREATE TABLE issue (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  title TEXT NOT NULL,
  symptom TEXT NOT NULL,
  observed TEXT,
  inferred TEXT,
  printer TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','testing','resolved','unconfirmed')),
  resolution_lesson INTEGER REFERENCES lesson(id),
  design_id TEXT,
  opened_on TEXT,
  closed_on TEXT,
  source_ref TEXT,
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1))
);

CREATE TABLE experiment (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  issue_id INTEGER REFERENCES issue(id),
  design_id TEXT,
  variable TEXT NOT NULL,
  before_value TEXT,
  after_value TEXT,
  expected TEXT,
  observed TEXT,
  verdict TEXT NOT NULL DEFAULT 'pending' CHECK (verdict IN ('pending','confirmed','refuted','inconclusive')),
  job_label TEXT,
  lesson_id INTEGER REFERENCES lesson(id),
  CHECK (issue_id IS NOT NULL OR design_id IS NOT NULL)
);

CREATE TABLE preset (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  name TEXT NOT NULL,
  printer TEXT,
  nozzle_mm REAL,
  filament TEXT,
  plate TEXT,
  tab TEXT NOT NULL,
  section TEXT,
  field TEXT NOT NULL,
  value TEXT NOT NULL,
  unit TEXT,
  when_set TEXT NOT NULL DEFAULT 'before_slice' CHECK (when_set IN ('before_slice','preview','send')),
  validated_by_job TEXT,
  confidence TEXT NOT NULL DEFAULT 'assumed' CHECK (confidence IN ('confirmed','assumed','secondhand','contradicted')),
  origin TEXT CHECK (origin IN ('manufacturer','personal_test','community','chat','kb_migration')),
  checked_on TEXT,
  superseded_by INTEGER REFERENCES preset(id),
  source_ref TEXT,
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1))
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

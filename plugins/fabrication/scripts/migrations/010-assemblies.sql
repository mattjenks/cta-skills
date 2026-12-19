-- 010-assemblies: parameter facts, the assembly condition key, and the assembly tables.
-- fact, fact_condition and technique_condition are rebuilt to widen a CHECK. Ids and rows are kept.

CREATE TABLE fact_new (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('setting','lesson','parameter')),
  name TEXT,
  topic TEXT,
  statement TEXT,
  config_key TEXT,
  value TEXT,
  unit TEXT,
  tab TEXT,
  section TEXT,
  label TEXT,
  when_set TEXT CHECK (when_set IN ('before_slice','preview','send')),
  relative_to TEXT,
  relation TEXT CHECK (relation IN ('offset','factor')),
  maturity TEXT NOT NULL DEFAULT 'observation'
    CHECK (maturity IN ('observation','hypothesis','correlation','validated','best_practice')),
  level_changed_at TEXT,
  origin TEXT CHECK (origin IN ('manufacturer','personal_test','community','chat','kb_migration')),
  checked_on TEXT,
  source_ref TEXT,
  superseded_by INTEGER REFERENCES fact(id),
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1)),
  needs_review INTEGER NOT NULL DEFAULT 0 CHECK (needs_review IN (0, 1)),
  legacy_table TEXT CHECK (legacy_table IN ('preset','lesson')),
  legacy_id INTEGER,
  legacy_scope TEXT,
  design_id TEXT,
  evidence_text TEXT,
  evidence_job TEXT
);
INSERT INTO fact_new (id, created_at, updated_at, notes, kind, name, topic, statement, config_key, value, unit,
                      tab, section, label, when_set, relative_to, relation, maturity, level_changed_at, origin,
                      checked_on, source_ref, superseded_by, unverified, needs_review, legacy_table, legacy_id,
                      legacy_scope, design_id, evidence_text, evidence_job)
SELECT id, created_at, updated_at, notes, kind, name, topic, statement, config_key, value, unit,
       tab, section, label, when_set, relative_to, relation, maturity, level_changed_at, origin,
       checked_on, source_ref, superseded_by, unverified, needs_review, legacy_table, legacy_id,
       legacy_scope, design_id, evidence_text, evidence_job
FROM fact;
DROP TABLE fact;
ALTER TABLE fact_new RENAME TO fact;
CREATE INDEX fact_legacy ON fact (legacy_table, legacy_id);

CREATE TABLE fact_condition_new (
  id INTEGER PRIMARY KEY,
  fact_id INTEGER NOT NULL REFERENCES fact(id) ON DELETE CASCADE,
  key TEXT NOT NULL CHECK (key IN ('printer','toolheads','nozzle_mm','material','filament','shared_nozzle','technique','job','assembly')),
  role TEXT,
  value TEXT NOT NULL,
  UNIQUE (fact_id, key, role, value)
);
INSERT INTO fact_condition_new (id, fact_id, key, role, value)
SELECT id, fact_id, key, role, value FROM fact_condition;
DROP TABLE fact_condition;
ALTER TABLE fact_condition_new RENAME TO fact_condition;
CREATE INDEX fact_condition_fact ON fact_condition (fact_id);

CREATE TABLE technique_condition_new (
  id INTEGER PRIMARY KEY,
  technique_id INTEGER NOT NULL REFERENCES technique(id) ON DELETE CASCADE,
  key TEXT NOT NULL CHECK (key IN ('printer','toolheads','nozzle_mm','material','filament','shared_nozzle','technique','job','assembly')),
  role TEXT,
  value TEXT NOT NULL
);
INSERT INTO technique_condition_new (id, technique_id, key, role, value)
SELECT id, technique_id, key, role, value FROM technique_condition;
DROP TABLE technique_condition;
ALTER TABLE technique_condition_new RENAME TO technique_condition;

CREATE TABLE assembly (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  slug TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('hinge','spring','clip','latch','joint','fastener','other')),
  name TEXT NOT NULL,
  notes TEXT,
  path TEXT NOT NULL,
  code_sha256 TEXT NOT NULL,
  derived_from INTEGER REFERENCES assembly(id),
  source_design_id TEXT REFERENCES design(design_id),
  superseded_by INTEGER REFERENCES assembly(id)
);

CREATE TABLE assembly_param (
  id INTEGER PRIMARY KEY,
  assembly_id INTEGER NOT NULL REFERENCES assembly(id),
  name TEXT NOT NULL,
  unit TEXT CHECK (unit IN ('mm','deg','count')),
  default_value REAL NOT NULL,
  min_value REAL NOT NULL,
  max_value REAL NOT NULL,
  doc TEXT,
  UNIQUE (assembly_id, name)
);

CREATE TABLE design_assembly (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  design_id TEXT NOT NULL REFERENCES design(design_id),
  assembly_id INTEGER REFERENCES assembly(id),
  part_path TEXT NOT NULL,
  values_json TEXT NOT NULL,
  code_sha256 TEXT NOT NULL,
  outputs_json TEXT NOT NULL
);

CREATE TABLE job_assembly (
  id INTEGER PRIMARY KEY,
  job_context_id INTEGER NOT NULL REFERENCES job_context(id),
  assembly_id INTEGER NOT NULL REFERENCES assembly(id),
  how TEXT CHECK (how IN ('detected','stated')),
  UNIQUE (job_context_id, assembly_id)
);

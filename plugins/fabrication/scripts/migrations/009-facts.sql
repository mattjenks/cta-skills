-- 009-facts: one scoped fact table replaces preset and lesson, with conditions, techniques, terms,
-- job contexts and evidence. Lessons keep their ids. Presets follow, at id + the highest lesson id.
-- Scope that needs a judgment stays in legacy_scope and the row gets needs_review = 1.

CREATE TABLE fact (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('setting','lesson')),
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
CREATE INDEX fact_legacy ON fact (legacy_table, legacy_id);

CREATE TABLE fact_condition (
  id INTEGER PRIMARY KEY,
  fact_id INTEGER NOT NULL REFERENCES fact(id) ON DELETE CASCADE,
  key TEXT NOT NULL CHECK (key IN ('printer','toolheads','nozzle_mm','material','filament','shared_nozzle','technique','job')),
  role TEXT,
  value TEXT NOT NULL,
  UNIQUE (fact_id, key, role, value)
);
CREATE INDEX fact_condition_fact ON fact_condition (fact_id);

CREATE TABLE technique (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  name TEXT NOT NULL UNIQUE,
  description TEXT,
  caveats TEXT
);

CREATE TABLE technique_condition (
  id INTEGER PRIMARY KEY,
  technique_id INTEGER NOT NULL REFERENCES technique(id) ON DELETE CASCADE,
  key TEXT NOT NULL CHECK (key IN ('printer','toolheads','nozzle_mm','material','filament','shared_nozzle','technique','job')),
  role TEXT,
  value TEXT NOT NULL
);

CREATE TABLE term (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  config_key TEXT NOT NULL UNIQUE,
  tab TEXT,
  section TEXT,
  label TEXT NOT NULL,
  confirmed_by TEXT CHECK (confirmed_by IN ('matt','source'))
);

CREATE TABLE job_context (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  notes TEXT,
  design_id TEXT,
  job_label TEXT,
  printer TEXT,
  nozzle_mm REAL,
  file_path TEXT,
  file_sha256 TEXT,
  status TEXT CHECK (status IN ('opened','sent','abandoned')),
  source TEXT CHECK (source IN ('file','matt','both')),
  outcome TEXT CHECK (outcome IN ('succeeded','succeeded_with_fixes','failed','cancelled','unknown')),
  outcome_note TEXT,
  UNIQUE (design_id, job_label)
);

CREATE TABLE job_material (
  id INTEGER PRIMARY KEY,
  job_context_id INTEGER NOT NULL REFERENCES job_context(id),
  slot TEXT,
  preset TEXT,
  material TEXT,
  vendor TEXT,
  filament TEXT,
  roles TEXT,
  head TEXT
);

CREATE TABLE job_technique (
  id INTEGER PRIMARY KEY,
  job_context_id INTEGER NOT NULL REFERENCES job_context(id),
  technique_id INTEGER NOT NULL REFERENCES technique(id),
  how TEXT CHECK (how IN ('detected','stated'))
);

CREATE TABLE job_fact (
  id INTEGER PRIMARY KEY,
  job_context_id INTEGER NOT NULL REFERENCES job_context(id),
  fact_id INTEGER NOT NULL REFERENCES fact(id),
  value_applied TEXT
);

CREATE TABLE evidence (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
  job_context_id INTEGER NOT NULL REFERENCES job_context(id),
  fact_id INTEGER NOT NULL REFERENCES fact(id),
  direction TEXT NOT NULL CHECK (direction IN ('supports','contradicts')),
  printer TEXT,
  note TEXT,
  UNIQUE (job_context_id, fact_id)
);

-- Lessons keep their ids. A printer that is not P2S, H3C, Vulcan or Daedalus is kept in legacy_scope.
INSERT INTO fact (id, created_at, updated_at, notes, kind, topic, statement, maturity, origin, checked_on,
                  source_ref, superseded_by, unverified, needs_review, legacy_table, legacy_id, legacy_scope,
                  design_id, evidence_text, evidence_job)
SELECT id, created_at, updated_at,
       CASE WHEN confidence = 'contradicted'
            THEN CASE WHEN notes IS NULL OR notes = '' THEN 'migrated from contradicted'
                      ELSE notes || '; migrated from contradicted' END
            ELSE notes END,
       'lesson', topic, statement,
       CASE confidence WHEN 'confirmed' THEN 'validated' ELSE 'hypothesis' END,
       origin, checked_on, source_ref, superseded_by, unverified,
       CASE WHEN plate IS NOT NULL OR firmware IS NOT NULL OR filament IS NOT NULL
                 OR (printer IS NOT NULL AND printer NOT IN ('P2S','H3C','Vulcan','Daedalus'))
            THEN 1 ELSE 0 END,
       'lesson', id,
       json_patch('{}', json_object('plate', plate, 'firmware', firmware, 'filament', filament,
                  'printer', CASE WHEN printer IN ('P2S','H3C','Vulcan','Daedalus') THEN NULL ELSE printer END)),
       design_id, evidence, evidence_job
FROM lesson;
UPDATE fact SET legacy_scope = NULL WHERE kind = 'lesson' AND legacy_scope = '{}';

-- Presets follow, at old id + the highest lesson id.
INSERT INTO fact (id, created_at, updated_at, notes, kind, name, config_key, value, unit, tab, section,
                  when_set, relative_to, relation, maturity, origin, checked_on, source_ref, superseded_by,
                  unverified, needs_review, legacy_table, legacy_id, legacy_scope)
SELECT id + (SELECT COALESCE(MAX(id), 0) FROM lesson), created_at, updated_at,
       CASE WHEN confidence = 'contradicted'
            THEN CASE WHEN notes IS NULL OR notes = '' THEN 'migrated from contradicted'
                      ELSE notes || '; migrated from contradicted' END
            ELSE notes END,
       'setting', name, field, value, unit, tab, section, when_set, relative_to, relation,
       CASE confidence WHEN 'confirmed' THEN 'validated' ELSE 'hypothesis' END,
       origin, checked_on, source_ref,
       CASE WHEN superseded_by IS NULL THEN NULL
            ELSE superseded_by + (SELECT COALESCE(MAX(id), 0) FROM lesson) END,
       unverified,
       CASE WHEN plate IS NOT NULL OR filament IS NOT NULL OR validated_by_job IS NOT NULL
                 OR (printer IS NOT NULL AND printer NOT IN ('P2S','H3C','Vulcan','Daedalus'))
                 OR NOT (field GLOB '[a-z]*' AND field NOT GLOB '* *')
                 OR NOT json_valid(applies_when)
                 OR (json_valid(applies_when) AND json_type(applies_when) <> 'array')
                 OR (json_valid(applies_when) AND json_type(applies_when) = 'array' AND EXISTS (
                       SELECT 1 FROM json_each(applies_when) j
                       WHERE j.type <> 'text'
                          OR j.value NOT IN ('quality','balanced','speed','decorative','functional',
                                             'load_bearing','figure','visible_top','supports_on','child')))
            THEN 1 ELSE 0 END,
       'preset', id,
       json_patch('{}', json_object('plate', plate, 'filament', filament, 'validated_by_job', validated_by_job,
                  'printer', CASE WHEN printer IN ('P2S','H3C','Vulcan','Daedalus') THEN NULL ELSE printer END))
FROM preset;
UPDATE fact SET legacy_scope = NULL WHERE kind = 'setting' AND legacy_scope = '{}';

-- Conditions from the clean scope columns.
INSERT INTO fact_condition (fact_id, key, value)
SELECT id, 'printer', CASE printer WHEN 'P2S' THEN 'Vulcan' WHEN 'H3C' THEN 'Daedalus' ELSE printer END
FROM lesson WHERE printer IN ('P2S','H3C','Vulcan','Daedalus');
INSERT INTO fact_condition (fact_id, key, value)
SELECT id, 'nozzle_mm', CAST(nozzle_mm AS TEXT) FROM lesson WHERE nozzle_mm IS NOT NULL;
INSERT INTO fact_condition (fact_id, key, value)
SELECT id + (SELECT COALESCE(MAX(id), 0) FROM lesson), 'printer',
       CASE printer WHEN 'P2S' THEN 'Vulcan' WHEN 'H3C' THEN 'Daedalus' ELSE printer END
FROM preset WHERE printer IN ('P2S','H3C','Vulcan','Daedalus');
INSERT INTO fact_condition (fact_id, key, value)
SELECT id + (SELECT COALESCE(MAX(id), 0) FROM lesson), 'nozzle_mm', CAST(nozzle_mm AS TEXT)
FROM preset WHERE nozzle_mm IS NOT NULL;
INSERT OR IGNORE INTO fact_condition (fact_id, key, value)
SELECT p.id + (SELECT COALESCE(MAX(id), 0) FROM lesson), 'job', j.value
FROM preset p, json_each(p.applies_when) j
WHERE json_valid(p.applies_when) AND json_type(p.applies_when) = 'array' AND j.type = 'text'
  AND j.value IN ('quality','balanced','speed','decorative','functional',
                  'load_bearing','figure','visible_top','supports_on','child');

-- issue and experiment point at fact instead of lesson. Lesson ids are fact ids.
CREATE TABLE issue_new (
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
  resolution_lesson INTEGER REFERENCES fact(id),
  design_id TEXT,
  opened_on TEXT,
  closed_on TEXT,
  source_ref TEXT,
  unverified INTEGER NOT NULL DEFAULT 0 CHECK (unverified IN (0, 1))
);
INSERT INTO issue_new SELECT * FROM issue;
DROP TABLE issue;
ALTER TABLE issue_new RENAME TO issue;

CREATE TABLE experiment_new (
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
  lesson_id INTEGER REFERENCES fact(id),
  CHECK (issue_id IS NOT NULL OR design_id IS NOT NULL)
);
INSERT INTO experiment_new SELECT * FROM experiment;
DROP TABLE experiment;
ALTER TABLE experiment_new RENAME TO experiment;

DROP TABLE preset;
DROP TABLE lesson;

ALTER TABLE change_log ADD COLUMN batch INTEGER;

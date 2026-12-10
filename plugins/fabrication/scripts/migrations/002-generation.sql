-- 002-generation: Meshy generation ledger. Times are UTC ISO 8601 with a trailing Z.
-- Not part of fab_db.TABLES, so undo, export and generic updates never touch it.
-- No column holds an API key.

CREATE TABLE generation_budget (
  id INTEGER PRIMARY KEY,
  design_id TEXT NOT NULL REFERENCES design(design_id),
  credits INTEGER NOT NULL CHECK (credits > 0),
  credits_left INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'requested' CHECK (status IN ('requested','approved','closed','expired')),
  requested_at TEXT NOT NULL,
  approved_at TEXT,
  session_id TEXT
);

CREATE TABLE generation (
  id INTEGER PRIMARY KEY,
  design_id TEXT NOT NULL REFERENCES design(design_id),
  tool TEXT NOT NULL,
  params_json TEXT NOT NULL,
  params_hash TEXT NOT NULL,
  credits INTEGER NOT NULL CHECK (credits >= 0),
  status TEXT NOT NULL DEFAULT 'quoted' CHECK (status IN ('quoted','approved','spent','succeeded','failed','expired')),
  task_id TEXT,
  source_url TEXT,
  asset_id INTEGER REFERENCES asset(id),
  quoted_at TEXT NOT NULL,
  approved_at TEXT,
  spent_at TEXT,
  finished_at TEXT,
  budget_id INTEGER REFERENCES generation_budget(id),
  session_id TEXT
);

CREATE INDEX generation_tool_hash_status ON generation (tool, params_hash, status);
CREATE INDEX generation_design ON generation (design_id);

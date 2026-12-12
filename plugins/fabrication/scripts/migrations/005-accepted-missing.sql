-- 005-accepted-missing: gaps in a design history that the owner lives with, and defaulted answers.
-- accepted_missing is a JSON list of view names plus job; history_note is optional free text.
-- defaulted_answers names the one_shot and hand_tools answers that were defaulted, not given.

ALTER TABLE design ADD COLUMN accepted_missing TEXT NOT NULL DEFAULT '[]';
ALTER TABLE design ADD COLUMN history_note TEXT;
ALTER TABLE design ADD COLUMN defaulted_answers TEXT NOT NULL DEFAULT '[]';

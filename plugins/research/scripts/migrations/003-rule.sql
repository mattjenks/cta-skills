ALTER TABLE article ADD COLUMN rule_action TEXT CHECK (rule_action IN ('add', 'change'));
ALTER TABLE article ADD COLUMN rule_file TEXT;
ALTER TABLE article ADD COLUMN rule_id TEXT;
ALTER TABLE article ADD COLUMN rule_text TEXT;
ALTER TABLE article ADD COLUMN rule_status TEXT CHECK (rule_status IN ('open', 'accepted', 'declined'));

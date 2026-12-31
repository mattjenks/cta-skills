-- 012-sell-answer: whether a design may be sold, as the owner answered it.

ALTER TABLE design ADD COLUMN sell_answer TEXT NOT NULL DEFAULT 'not_checked'
    CHECK (sell_answer IN ('yes','no','needs_license','not_checked'));
ALTER TABLE design ADD COLUMN sell_checked_on TEXT;
ALTER TABLE design ADD COLUMN sell_note TEXT;
ALTER TABLE design ADD COLUMN sell_basis TEXT;

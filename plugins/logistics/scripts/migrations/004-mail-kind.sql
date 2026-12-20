-- 004-mail-kind: what kind of message a mail_seen row is. 'informed' marks a USPS Informed Delivery digest,
-- which is trashed once synced, whatever the mailbox's after_capture setting.

ALTER TABLE mail_seen ADD COLUMN kind TEXT CHECK (kind IN ('informed') OR kind IS NULL);

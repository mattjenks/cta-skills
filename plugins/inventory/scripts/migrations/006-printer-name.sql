-- 006-printer-name: an optional, unique name on each printer (the model label stays). Names are unique without
-- regard to case; NULL is allowed and repeats. Triggers keep a name from equalling another printer's label and a
-- label from equalling another printer's name, so a printer ref never matches two rows. Existing printers keep
-- name NULL; nothing is backfilled here.

ALTER TABLE printer ADD COLUMN name TEXT;
CREATE UNIQUE INDEX idx_printer_name ON printer(name COLLATE NOCASE);

CREATE TRIGGER printer_name_insert_name BEFORE INSERT ON printer
WHEN NEW.name IS NOT NULL AND EXISTS (SELECT 1 FROM printer WHERE label = NEW.name COLLATE NOCASE OR name = NEW.name COLLATE NOCASE)
BEGIN
  SELECT RAISE(ABORT, 'printer name matches another printer label or name');
END;

CREATE TRIGGER printer_name_insert_label BEFORE INSERT ON printer
WHEN EXISTS (SELECT 1 FROM printer WHERE name = NEW.label COLLATE NOCASE)
BEGIN
  SELECT RAISE(ABORT, 'printer label matches another printer name');
END;

CREATE TRIGGER printer_name_update_name BEFORE UPDATE ON printer
WHEN NEW.name IS NOT NULL AND EXISTS (SELECT 1 FROM printer WHERE id <> OLD.id AND (label = NEW.name COLLATE NOCASE OR name = NEW.name COLLATE NOCASE))
BEGIN
  SELECT RAISE(ABORT, 'printer name matches another printer label or name');
END;

CREATE TRIGGER printer_name_update_label BEFORE UPDATE ON printer
WHEN EXISTS (SELECT 1 FROM printer WHERE id <> OLD.id AND name = NEW.label COLLATE NOCASE)
BEGIN
  SELECT RAISE(ABORT, 'printer label matches another printer name');
END;

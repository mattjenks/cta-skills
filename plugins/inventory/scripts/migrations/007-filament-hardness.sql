-- 007-filament-hardness: an optional Shore hardness on each filament (75A, 95A, 68D). NULL means none recorded.
-- A CHECK keeps junk out: one to three digits then A or D. The CLI also bounds the number to 0-100 and
-- uppercases it. Existing filaments keep NULL; nothing is backfilled here.

ALTER TABLE filament ADD COLUMN shore_hardness TEXT
  CHECK (shore_hardness IS NULL OR (length(shore_hardness) BETWEEN 2 AND 4
         AND substr(shore_hardness, -1) IN ('A', 'D')
         AND substr(shore_hardness, 1, length(shore_hardness) - 1) NOT GLOB '*[^0-9]*'));

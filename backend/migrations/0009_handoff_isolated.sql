ALTER TABLE handoff_targets ADD COLUMN runner TEXT
  CHECK(runner IS NULL OR (channel = 'orca' AND runner IN ('orca','codex','agy','dsh')));

ALTER TABLE handoff_targets ADD COLUMN channel TEXT NOT NULL DEFAULT 'manual'
  CHECK(channel IN ('manual','orca'));

ALTER TABLE handoffs ADD COLUMN bridge_issue TEXT
  CHECK(bridge_issue IN ('connection','return_unknown'));

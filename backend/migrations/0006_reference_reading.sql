CREATE TABLE reference_plans (
  id TEXT PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  model_id TEXT NOT NULL,
  route_confirmation TEXT NOT NULL,
  model_name TEXT NOT NULL,
  connection_name TEXT NOT NULL,
  state TEXT NOT NULL,
  lease TEXT,
  lease_until TEXT,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  reviewed INTEGER NOT NULL DEFAULT 0,
  review_conflict TEXT,
  review_error TEXT,
  draft_id TEXT REFERENCES docs(id) ON DELETE SET NULL
);
CREATE INDEX idx_reference_plans_expiry ON reference_plans(expires_at);

CREATE TABLE reference_sources (
  plan_id TEXT NOT NULL REFERENCES reference_plans(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  doc_id TEXT NOT NULL,
  snapshot_id TEXT NOT NULL,
  version_no INTEGER NOT NULL,
  title TEXT NOT NULL,
  folder_path TEXT,
  finalized_at TEXT NOT NULL,
  purpose TEXT NOT NULL,
  content_digest TEXT NOT NULL,
  PRIMARY KEY(plan_id,position),
  UNIQUE(plan_id,doc_id)
);

CREATE TABLE reference_sections (
  plan_id TEXT NOT NULL,
  source_position INTEGER NOT NULL,
  part INTEGER NOT NULL,
  start_pos INTEGER NOT NULL,
  end_pos INTEGER NOT NULL,
  note TEXT,
  conflict TEXT,
  error_code TEXT,
  PRIMARY KEY(plan_id,source_position,part),
  FOREIGN KEY(plan_id,source_position) REFERENCES reference_sources(plan_id,position) ON DELETE CASCADE
);

CREATE TABLE doc_reference_sources (
  draft_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  doc_id TEXT NOT NULL,
  snapshot_id TEXT NOT NULL,
  version_no INTEGER NOT NULL,
  title TEXT NOT NULL,
  folder_path TEXT,
  finalized_at TEXT NOT NULL,
  purpose TEXT NOT NULL,
  part_count INTEGER NOT NULL,
  parts_json TEXT NOT NULL CHECK(json_valid(parts_json)),
  PRIMARY KEY(draft_id,position)
);

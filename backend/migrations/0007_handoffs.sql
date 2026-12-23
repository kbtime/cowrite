CREATE TABLE handoff_targets (
  id TEXT PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  device TEXT NOT NULL,
  assistant TEXT NOT NULL,
  session TEXT NOT NULL,
  credential_hash TEXT NOT NULL UNIQUE,
  paired_at TEXT,
  revoked_at TEXT
);

CREATE TABLE handoffs (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  target_id TEXT NOT NULL REFERENCES handoff_targets(id),
  author_id INTEGER NOT NULL,
  author_label TEXT NOT NULL,
  content_revision INTEGER NOT NULL,
  guard_revision INTEGER NOT NULL,
  anchors_json TEXT NOT NULL CHECK(json_valid(anchors_json)),
  packet_json TEXT NOT NULL CHECK(json_valid(packet_json)),
  state TEXT NOT NULL CHECK(state IN ('preview','waiting','claimed','returned','stale','cancelled','expired')),
  parent_id TEXT REFERENCES handoffs(id) ON DELETE CASCADE,
  reply_to TEXT,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  confirmed_at TEXT,
  delivered_at TEXT,
  claimed_at TEXT,
  claim_id TEXT,
  lease_hash TEXT,
  submitted_at TEXT,
  submission_id TEXT,
  submission_hash TEXT,
  model TEXT,
  cancelled_at TEXT,
  cancelled_by INTEGER
);
CREATE INDEX idx_handoffs_doc ON handoffs(doc_id, created_at);
CREATE INDEX idx_handoffs_target ON handoffs(target_id, state, expires_at);
CREATE UNIQUE INDEX idx_handoffs_active_doc ON handoffs(doc_id)
  WHERE parent_id IS NULL AND state IN ('waiting','claimed');
CREATE UNIQUE INDEX idx_handoffs_active_reply ON handoffs(parent_id, reply_to)
  WHERE parent_id IS NOT NULL AND state IN ('waiting','claimed');

CREATE TABLE handoff_results (
  id TEXT PRIMARY KEY,
  handoff_id TEXT NOT NULL REFERENCES handoffs(id) ON DELETE CASCADE,
  annotation_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('suggestion','no_change','question')),
  text TEXT NOT NULL,
  decision TEXT CHECK(decision IN ('accept','reject')),
  decided_at TEXT,
  decided_by INTEGER,
  decider_label TEXT,
  UNIQUE(handoff_id, annotation_id)
);

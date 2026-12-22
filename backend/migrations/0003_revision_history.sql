ALTER TABLE doc_annotations ADD COLUMN proposal_event_item_id INTEGER;

CREATE TABLE doc_revision_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  action TEXT NOT NULL,
  actor_kind TEXT NOT NULL,
  actor_id INTEGER,
  actor_label TEXT,
  model TEXT,
  model_source TEXT,
  created_at TEXT NOT NULL,
  content_before INTEGER,
  content_after INTEGER NOT NULL,
  sync_before INTEGER,
  sync_after INTEGER NOT NULL,
  snapshot_id TEXT,
  request_fingerprint TEXT
);
CREATE INDEX idx_revision_events_doc ON doc_revision_events(doc_id, id DESC);

CREATE TABLE doc_revision_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id INTEGER NOT NULL REFERENCES doc_revision_events(id) ON DELETE CASCADE,
  annotation_id TEXT,
  proposal_item_id INTEGER,
  action TEXT NOT NULL,
  contributes INTEGER NOT NULL,
  detail_json TEXT NOT NULL CHECK(json_valid(detail_json)),
  search_text TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_revision_items_event ON doc_revision_items(event_id, id);
CREATE INDEX idx_revision_items_annotation ON doc_revision_items(annotation_id, id);

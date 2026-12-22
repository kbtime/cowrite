CREATE TABLE llm_connections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  base_url TEXT NOT NULL,
  key_encrypted TEXT NOT NULL,
  timeout_s INTEGER NOT NULL,
  include_stream_usage INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  tested_at TEXT,
  test_ok INTEGER
);

CREATE TABLE llm_models (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  connection_id INTEGER NOT NULL REFERENCES llm_connections(id) ON DELETE CASCADE,
  provider_model TEXT NOT NULL,
  label TEXT NOT NULL,
  currency TEXT,
  input_price TEXT,
  output_price TEXT,
  UNIQUE(connection_id, provider_model)
);

CREATE TABLE llm_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  purpose TEXT NOT NULL,
  connection_id INTEGER,
  connection_name TEXT NOT NULL,
  model_id TEXT NOT NULL,
  configured_model TEXT NOT NULL,
  reported_model TEXT,
  one_time INTEGER NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  billed_amount TEXT,
  billed_currency TEXT,
  estimated_amount TEXT,
  estimated_currency TEXT
);
CREATE INDEX idx_llm_calls_date ON llm_calls(started_at DESC, id DESC);
CREATE INDEX idx_llm_calls_filter ON llm_calls(purpose, model_id, started_at DESC);

ALTER TABLE doc_revision_events ADD COLUMN llm_call_id INTEGER;
CREATE INDEX idx_revision_events_call ON doc_revision_events(llm_call_id) WHERE llm_call_id IS NOT NULL;

CREATE TABLE doc_organization_suggestions (
  doc_id TEXT PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
  content_revision INTEGER NOT NULL,
  tags_json TEXT NOT NULL CHECK(json_valid(tags_json)),
  folder_id TEXT REFERENCES doc_folders(id) ON DELETE SET NULL
);

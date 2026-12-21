-- CoWrite (双写) initial database schema (SQLite WAL, zero external middleware)

CREATE TABLE users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  display_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'admin' CHECK(role IN ('admin')),
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_login_at TEXT
);

CREATE TABLE sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT UNIQUE NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  ip TEXT,
  user_agent TEXT
);
CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE INDEX idx_sessions_exp ON sessions(expires_at);

CREATE TABLE login_failures (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT,
  ip TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_login_failures_user ON login_failures(username, created_at);
CREATE INDEX idx_login_failures_ip ON login_failures(ip, created_at);

CREATE TABLE app_settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE agent_tokens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  agent_name TEXT NOT NULL,
  token_prefix TEXT NOT NULL,
  token_hash TEXT UNIQUE NOT NULL,
  scopes TEXT NOT NULL CHECK(json_valid(scopes)),
  is_active INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  last_used_at TEXT,
  revoked_at TEXT
);

CREATE TABLE doc_folders (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  parent_id TEXT REFERENCES doc_folders(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_doc_folders_parent ON doc_folders(parent_id, name);
CREATE UNIQUE INDEX idx_doc_folders_unique_root ON doc_folders(lower(name)) WHERE parent_id IS NULL;
CREATE UNIQUE INDEX idx_doc_folders_unique_child ON doc_folders(parent_id, lower(name)) WHERE parent_id IS NOT NULL;

CREATE TABLE docs (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  content_md TEXT NOT NULL,
  base_content_md TEXT NOT NULL,
  doc_json TEXT,
  status TEXT NOT NULL CHECK(status IN ('pending_review','revising','finalized')),
  source_type TEXT NOT NULL CHECK(source_type IN ('manual','upload','ai_draft','bot_push')),
  source_meta_json TEXT NOT NULL DEFAULT '{}',
  folder_id TEXT REFERENCES doc_folders(id) ON DELETE SET NULL,
  tags_json TEXT NOT NULL DEFAULT '[]',
  revision INTEGER NOT NULL DEFAULT 1,
  content_revision INTEGER NOT NULL DEFAULT 1,
  sync_version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_docs_listing ON docs(updated_at DESC, id);
CREATE INDEX idx_docs_folder ON docs(folder_id, updated_at DESC, id);

CREATE TABLE doc_annotations (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK(kind IN ('modify','delete','insert','full_doc')),
  anchor_id TEXT NOT NULL,
  quote_text TEXT NOT NULL,
  context_before TEXT NOT NULL DEFAULT '',
  context_after TEXT NOT NULL DEFAULT '',
  start_pos INTEGER NOT NULL,
  end_pos INTEGER NOT NULL,
  anchor_valid INTEGER NOT NULL DEFAULT 1,
  instruction TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('open','proposed','accepted','rejected')),
  proposal_text TEXT,
  proposal_note TEXT,
  proposal_model TEXT,
  proposal_revision INTEGER,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_doc_annotations_doc ON doc_annotations(doc_id, created_at);

CREATE TABLE doc_proposals (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  annotation_id TEXT NOT NULL REFERENCES doc_annotations(id) ON DELETE CASCADE,
  mode TEXT NOT NULL CHECK(mode IN ('annotation','mark','quote','full_doc')),
  proposal_text TEXT NOT NULL,
  proposal_note TEXT NOT NULL DEFAULT '',
  proposal_model TEXT NOT NULL DEFAULT '',
  base_revision INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('proposed','accepted','rejected')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_doc_proposals_doc ON doc_proposals(doc_id, created_at DESC);
CREATE INDEX idx_doc_proposals_ann ON doc_proposals(annotation_id, created_at DESC);

CREATE TABLE doc_snapshots (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  version_no INTEGER NOT NULL,
  trigger TEXT NOT NULL,
  title TEXT NOT NULL,
  content_md TEXT NOT NULL,
  base_content_md TEXT,
  doc_json TEXT,
  meta_json TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(doc_id, version_no)
);

CREATE TABLE doc_undo_steps (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  snapshot_id TEXT NOT NULL REFERENCES doc_snapshots(id) ON DELETE CASCADE,
  action TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_doc_undo_steps_doc ON doc_undo_steps(doc_id, created_at DESC);

CREATE TABLE oidc_states (
  state TEXT PRIMARY KEY,
  nonce TEXT NOT NULL,
  code_verifier TEXT NOT NULL,
  next_path TEXT NOT NULL DEFAULT '/',
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_oidc_states_exp ON oidc_states(expires_at);

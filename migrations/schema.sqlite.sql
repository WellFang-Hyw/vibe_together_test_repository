-- M0 开发库（SQLite）。正式库见 schema.postgres.sql，M1 切换。
-- 字段名与列语义和 Postgres 版保持一致，便于后面迁移。

CREATE TABLE IF NOT EXISTS users (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL UNIQUE,
  email       TEXT,
  is_admin    INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  author_id      INTEGER NOT NULL REFERENCES users(id),
  agent_app      TEXT NOT NULL,
  capture_mode   TEXT NOT NULL DEFAULT 'plugin',
  cwd            TEXT,
  repo           TEXT,                       -- 归一化后的项目 key：host/owner/repo
  remote         TEXT,                       -- 原始 remote 地址，留作溯源
  binding_src    TEXT,
  started_at     TEXT,
  last_chunk_at  TEXT,
  lifecycle      TEXT NOT NULL DEFAULT 'open',
  status         TEXT NOT NULL DEFAULT 'received',
  withdraw_until TEXT,
  trigger        TEXT,
  git_state      TEXT,
  distilled_at   TEXT,
  distill_batch  INTEGER NOT NULL DEFAULT 0,
  error          TEXT
);

CREATE TABLE IF NOT EXISTS session_chunks (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  INTEGER NOT NULL REFERENCES sessions(id),
  seq         INTEGER NOT NULL,
  byte_offset INTEGER NOT NULL,
  blob_ref    TEXT NOT NULL,
  bytes       INTEGER,
  received_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (session_id, seq)
);

CREATE TABLE IF NOT EXISTS session_commits (
  session_id    INTEGER REFERENCES sessions(id),
  commit_sha    TEXT NOT NULL,
  repo          TEXT NOT NULL,
  bind_strength TEXT NOT NULL,
  PRIMARY KEY (session_id, commit_sha, repo)
);

CREATE TABLE IF NOT EXISTS session_anchors (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id    INTEGER NOT NULL REFERENCES sessions(id),
  files_read    TEXT,   -- JSON array
  files_written TEXT,
  commands      TEXT,
  test_setups   TEXT,
  skipped       TEXT,
  extracted_by  TEXT
);

CREATE TABLE IF NOT EXISTS heartbeats (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  client_id TEXT NOT NULL,
  author_id INTEGER NOT NULL,
  agent_app TEXT NOT NULL,
  session_key TEXT,
  first_seen TEXT NOT NULL,
  last_seen  TEXT NOT NULL,
  reported_session_id INTEGER,
  UNIQUE (client_id, session_key)
);

CREATE TABLE IF NOT EXISTS claims (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  repo            TEXT,                          -- 项目/仓库归属，看板按它分类
  subject         TEXT NOT NULL,
  predicate       TEXT NOT NULL,
  value           TEXT NOT NULL,
  kind            TEXT NOT NULL,                 -- fact|decision|open
  scope           TEXT NOT NULL DEFAULT '没想过',
  confidence      TEXT NOT NULL DEFAULT '单次推断',
  verify_strength TEXT NOT NULL DEFAULT '未验证',
  blast_radius    TEXT NOT NULL DEFAULT '低',
  code_ref        TEXT,                          -- JSON
  api_ref         TEXT,                          -- JSON
  state           TEXT NOT NULL DEFAULT 'active',
  superseded_by   INTEGER REFERENCES claims(id),
  dispute_deadline TEXT,
  current_rev     INTEGER NOT NULL DEFAULT 1,
  pinned          INTEGER NOT NULL DEFAULT 0,
  hit_count       INTEGER NOT NULL DEFAULT 0,
  stale_count     INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
  archived_at     TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_active
  ON claims (subject, predicate) WHERE state = 'active';

CREATE INDEX IF NOT EXISTS idx_claim_state ON claims (state, kind);
CREATE INDEX IF NOT EXISTS idx_claim_subject ON claims (subject);

CREATE TABLE IF NOT EXISTS claim_evidence (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id        INTEGER NOT NULL REFERENCES claims(id),
  session_id      INTEGER NOT NULL REFERENCES sessions(id),
  extract_pos     TEXT,
  is_verification INTEGER NOT NULL,
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (claim_id, session_id, extract_pos)
);

CREATE TABLE IF NOT EXISTS claim_revisions (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id    INTEGER NOT NULL REFERENCES claims(id),
  rev         INTEGER NOT NULL,
  prev_value  TEXT,
  new_value   TEXT NOT NULL,
  prev_state  TEXT,
  new_state   TEXT,
  by_user     INTEGER,
  by_session  INTEGER,
  why         TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS handoffs (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  changed    TEXT,
  why        TEXT,
  unverified TEXT,
  blocked    TEXT,
  next_step  TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  title         TEXT NOT NULL,
  module        TEXT,
  status        TEXT NOT NULL DEFAULT 'todo',
  owner_id      INTEGER,
  manual_status INTEGER NOT NULL DEFAULT 0,
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS task_claims (
  task_id  INTEGER REFERENCES tasks(id),
  claim_id INTEGER REFERENCES claims(id),
  PRIMARY KEY (task_id, claim_id)
);

CREATE TABLE IF NOT EXISTS jobs (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,
  payload    TEXT NOT NULL,
  state      TEXT NOT NULL DEFAULT 'queued',
  attempts   INTEGER NOT NULL DEFAULT 0,
  run_after  TEXT NOT NULL DEFAULT (datetime('now')),
  locked_at  TEXT,
  last_error TEXT
);

CREATE TABLE IF NOT EXISTS raw_access_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  INTEGER NOT NULL,
  accessed_by INTEGER NOT NULL,
  reason      TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

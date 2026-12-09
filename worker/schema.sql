CREATE TABLE IF NOT EXISTS targets (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  place TEXT NOT NULL,
  scope TEXT NOT NULL,
  lon REAL,
  lat REAL,
  sort INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  run_uuid TEXT NOT NULL UNIQUE,
  probe TEXT NOT NULL,
  probe_label TEXT NOT NULL,
  probe_short_label TEXT,
  plan_mbps REAL,
  plan_kind TEXT CHECK (plan_kind IN ('plan', 'cap')),
  interval_minutes INTEGER,
  kind TEXT NOT NULL CHECK (kind IN ('light', 'full')),
  started_at TEXT NOT NULL,
  received_at TEXT NOT NULL,
  duration_s REAL,
  colo TEXT,
  country TEXT,
  ping_json TEXT NOT NULL,
  upload_mbps REAL,
  upload_error TEXT
);
CREATE INDEX IF NOT EXISTS runs_by_probe_time ON runs (probe, started_at);
CREATE INDEX IF NOT EXISTS runs_by_time ON runs (started_at);

CREATE TABLE IF NOT EXISTS checks (
  run_id INTEGER NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
  target TEXT NOT NULL,
  ok INTEGER NOT NULL,
  status INTEGER,
  dns_ms REAL,
  connect_ms REAL,
  tls_ms REAL,
  ttfb_ms REAL,
  response_ms REAL,
  total_ms REAL,
  error TEXT,
  download_mbps REAL,
  download_bytes INTEGER,
  download_error TEXT,
  PRIMARY KEY (run_id, target)
);

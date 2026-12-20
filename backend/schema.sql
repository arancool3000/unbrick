-- Unbrick community server: D1 (SQLite) schema.
-- Nothing here can identify a person: no IP addresses, no names, no file names or paths.
--   stick = salted hash of the stick's random number;  net = salted hash of the /16 (IPv4) or /32 (IPv6) prefix.

-- One row per (file fingerprint, stick). The blocklist decision counts distinct sticks and networks here.
CREATE TABLE IF NOT EXISTS file_reports (
  sha256      TEXT    NOT NULL CHECK (length(sha256) = 64),
  size        INTEGER NOT NULL CHECK (size > 0),
  label       TEXT    NOT NULL,            -- virus name or reason, e.g. "Win.Trojan.Agent" or "behaviour"
  stick       TEXT    NOT NULL,
  net         TEXT    NOT NULL,
  platform    TEXT    NOT NULL,
  first_seen  INTEGER NOT NULL,            -- ms since 1970
  last_seen   INTEGER NOT NULL,
  PRIMARY KEY (sha256, stick)
);
CREATE INDEX IF NOT EXISTS file_reports_last ON file_reports (last_seen);

-- Hashes that made it onto the list. The row id is the stable name: Unbrick.Community.<id>.
CREATE TABLE IF NOT EXISTS blocklist (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  sha256  TEXT    NOT NULL UNIQUE,
  size    INTEGER NOT NULL,
  added   INTEGER NOT NULL,
  source  TEXT    NOT NULL                 -- community | community+malwarebazaar | maintainer
);

-- Maintainer decisions: 'allow' pulls a false positive off the list at the next publish (and keeps it off);
-- 'block' lists a hash straight away (size required).
CREATE TABLE IF NOT EXISTS overrides (
  sha256  TEXT PRIMARY KEY CHECK (length(sha256) = 64),
  action  TEXT NOT NULL CHECK (action IN ('allow', 'block')),
  size    INTEGER,
  note    TEXT,
  added   INTEGER NOT NULL
);

-- MalwareBazaar answers, so each hash is looked up at most once a day.
CREATE TABLE IF NOT EXISTS mb_checks (
  sha256   TEXT PRIMARY KEY,
  status   TEXT NOT NULL CHECK (status IN ('ok', 'not_found')),
  checked  INTEGER NOT NULL
);

-- Learned fixes: the steps (already redacted on the stick and checked again here), their problem words,
-- and one result per stick.
CREATE TABLE IF NOT EXISTS fixes (
  id          TEXT PRIMARY KEY,
  steps       TEXT NOT NULL,
  first_seen  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS fix_keys (
  fix  TEXT NOT NULL,
  key  TEXT NOT NULL,
  PRIMARY KEY (fix, key)
);
CREATE INDEX IF NOT EXISTS fix_keys_key ON fix_keys (key);
CREATE TABLE IF NOT EXISTS fix_results (
  fix      TEXT NOT NULL,
  stick    TEXT NOT NULL,
  net      TEXT NOT NULL,
  result   TEXT NOT NULL CHECK (result IN ('yes', 'no', 'partly')),
  updated  INTEGER NOT NULL,
  PRIMARY KEY (fix, stick)
);
CREATE INDEX IF NOT EXISTS fix_results_updated ON fix_results (updated);

-- Daily totals only (no per-report rows): how many reports, problems found and fixed, per platform.
CREATE TABLE IF NOT EXISTS summaries (
  day       TEXT NOT NULL,
  platform  TEXT NOT NULL,
  reports   INTEGER NOT NULL,
  found     INTEGER NOT NULL,
  fixed     INTEGER NOT NULL,
  PRIMARY KEY (day, platform)
);

-- The latest signed list (one row). payload = the exact signed JSON text.
CREATE TABLE IF NOT EXISTS published (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  serial     INTEGER NOT NULL,
  payload    TEXT    NOT NULL,
  signature  TEXT    NOT NULL,             -- base64 Ed25519 signature of payload (UTF-8)
  hsb        TEXT    NOT NULL,
  updated    INTEGER NOT NULL
);

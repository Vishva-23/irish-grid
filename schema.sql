PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_utc TEXT NOT NULL,
    day TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT
);

-- The exact response bytes are the replay boundary. Identical retries share one version.
CREATE TABLE IF NOT EXISTS bronze (
    id INTEGER PRIMARY KEY,
    feed TEXT NOT NULL,
    resource TEXT NOT NULL,
    captured_utc TEXT NOT NULL,
    digest TEXT NOT NULL,
    payload BLOB NOT NULL,
    UNIQUE(resource, digest, captured_utc)
);
CREATE INDEX IF NOT EXISTS resource_versions ON bronze(resource, captured_utc DESC);

CREATE TABLE IF NOT EXISTS silver (
    raw_id INTEGER REFERENCES bronze(id),
    metric TEXT CHECK(metric IN ('actual','forecast','price')),
    start_utc TEXT NOT NULL,
    value REAL NOT NULL,
    published_utc TEXT,
    PRIMARY KEY (raw_id, metric, start_utc)
);
CREATE INDEX IF NOT EXISTS silver_time ON silver(start_utc, metric);
CREATE TABLE IF NOT EXISTS quarantine (
    raw_id INTEGER REFERENCES bronze(id),
    start_utc TEXT,
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_interval (
    start_utc TEXT PRIMARY KEY,
    quarter_two TEXT NOT NULL,
    day TEXT NOT NULL
);

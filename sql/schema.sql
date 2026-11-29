-- Workflow automation QA: SQLite schema
-- Applied automatically by src/database.py (CREATE ... IF NOT EXISTS, safe to re-run).

PRAGMA foreign_keys = ON;

-- One row per workflow run.
CREATE TABLE IF NOT EXISTS workflow_executions (
    execution_id    TEXT PRIMARY KEY,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    status          TEXT NOT NULL CHECK (status IN ('running', 'completed', 'interrupted', 'failed')),
    input_file      TEXT NOT NULL,
    input_sha256    TEXT,
    input_format    TEXT,
    api_url         TEXT,
    max_attempts    INTEGER NOT NULL,
    total_records   INTEGER NOT NULL DEFAULT 0,
    succeeded       INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    rejected        INTEGER NOT NULL DEFAULT 0,
    skipped         INTEGER NOT NULL DEFAULT 0,
    retries         INTEGER NOT NULL DEFAULT 0,
    duration_s      REAL,
    resumed_count   INTEGER NOT NULL DEFAULT 0,
    error_code      TEXT,
    error_message   TEXT
);

-- Latest state of every valid order (order_id is the idempotency key).
CREATE TABLE IF NOT EXISTS orders (
    order_id         TEXT PRIMARY KEY,
    execution_id     TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    row_number       INTEGER NOT NULL,
    customer_name    TEXT NOT NULL,
    customer_email   TEXT NOT NULL,
    product_sku      TEXT NOT NULL,
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    unit_price       TEXT NOT NULL,
    currency         TEXT NOT NULL,
    order_date       TEXT NOT NULL,
    country          TEXT NOT NULL,
    total            TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('processing', 'succeeded', 'failed')),
    confirmation_id  TEXT,
    api_duplicate    INTEGER NOT NULL DEFAULT 0,
    attempts         INTEGER NOT NULL DEFAULT 0,
    error_code       TEXT,
    error_message    TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- Outcome of each order in each execution (orders keeps only the latest state;
-- this table keeps the history, so reports for older executions stay accurate).
CREATE TABLE IF NOT EXISTS execution_orders (
    execution_id     TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    order_id         TEXT NOT NULL REFERENCES orders(order_id),
    row_number       INTEGER NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('processing', 'succeeded', 'failed')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    confirmation_id  TEXT,
    api_duplicate    INTEGER NOT NULL DEFAULT 0,
    error_code       TEXT,
    error_message    TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (execution_id, order_id)
);

-- Input rows rejected by validation or duplicate detection.
CREATE TABLE IF NOT EXISTS rejected_records (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id   TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    row_number     INTEGER NOT NULL,
    order_id       TEXT,
    error_codes    TEXT NOT NULL,
    messages       TEXT NOT NULL,
    raw_record     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    UNIQUE (execution_id, row_number)
);

-- Audit trail of what happened to each record at each stage.
CREATE TABLE IF NOT EXISTS processing_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id   TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    order_id       TEXT,
    row_number     INTEGER,
    stage          TEXT NOT NULL,
    event          TEXT NOT NULL,
    detail         TEXT,
    created_at     TEXT NOT NULL
);

-- Every error, validation or API, with its category.
CREATE TABLE IF NOT EXISTS errors (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id   TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    order_id       TEXT,
    row_number     INTEGER,
    stage          TEXT NOT NULL,
    category       TEXT NOT NULL,
    error_code     TEXT NOT NULL,
    field          TEXT,
    message        TEXT NOT NULL,
    retryable      INTEGER NOT NULL DEFAULT 0,
    http_status    INTEGER,
    created_at     TEXT NOT NULL
);

-- One row per API attempt.
CREATE TABLE IF NOT EXISTS retry_history (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id       TEXT NOT NULL REFERENCES workflow_executions(execution_id),
    order_id           TEXT NOT NULL,
    attempt            INTEGER NOT NULL CHECK (attempt >= 1),
    outcome            TEXT NOT NULL CHECK (outcome IN ('success', 'retryable_error', 'permanent_error')),
    error_code         TEXT,
    http_status        INTEGER,
    message            TEXT,
    delay_before_next  REAL NOT NULL DEFAULT 0,
    duration_s         REAL,
    created_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_execution ON processing_events(execution_id);
CREATE INDEX IF NOT EXISTS idx_errors_execution ON errors(execution_id);
CREATE INDEX IF NOT EXISTS idx_retry_execution ON retry_history(execution_id, order_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

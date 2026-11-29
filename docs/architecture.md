# Architecture

## Overview
The workflow is a single Python process that moves each input record through eight stages and records every decision in SQLite. The order API is reached over HTTP. In the default `embedded` mode the workflow starts a local mock of that API for the duration of the run, so the full system runs on one machine with no external services.

```
 ┌──────────────┐   ┌───────────────────────── src/workflow.py ─────────────────────────┐
 │ CSV / JSON   │──▶│ 1 ingest ─▶ 2 schema ─▶ 3 rules ─▶ 4 duplicates ─▶ 5 API ─▶ 6 retry │
 └──────────────┘   │                                                    │        │      │
                    │                     7 persistence (src/database.py) ◀────────┘      │
                    │                     8 reports (src/reporting.py)                     │
                    └───────────────┬───────────────────────────────┬──────────────────────┘
                                    │ SQLite                        │ HTTP (requests)
                             ┌──────▼──────┐                 ┌──────▼────────────┐
 Streamlit dashboard ───────▶│ workflow.db │                 │ order API (mock)  │
 (dashboard/app.py, reads)   └─────────────┘                 │ mock_api/server.py│
                                                             └───────────────────┘
```

## Stages
| # | Stage | Module | Input | Output | Error states |
|---|---|---|---|---|---|
| 1 | Ingestion | `ingestion.py` | file path | `IngestionResult` (records with row numbers, SHA-256) | file-level `IngestionError` (run fails); row-level `E_MALFORMED_ROW` |
| 2 | Schema validation | `validation.py` (`Order` Pydantic model) | raw record | `Order` or list of `Issue` | `E_MISSING_FIELD`, `E_INVALID_TYPE`, format codes |
| 3 | Business rules | `validation.check_business_rules` | `Order` | list of `Issue` | quantity, price, total, currency, country, SKU and date codes |
| 4 | Duplicate detection | `validation.find_duplicates` + workflow lookup | valid records | records marked duplicate; orders already confirmed are skipped | `E_DUPLICATE_ORDER_ID`, `E_DUPLICATE_ORDER_CONTENT` |
| 5 | API processing | `api_client.py` | order payload + idempotency key | `ApiResult` | `ApiError` with code and `retryable` flag |
| 6 | Retry and recovery | `retry.py`, `workflow.resume` | callable + `RetryPolicy` | `RetryOutcome` (attempt records) | `E_RETRY_EXHAUSTED`; `E_INPUT_CHANGED`, `E_NOT_RESUMABLE` on resume |
| 7 | Persistence | `database.py` | stage results | rows in 7 tables | SQLite constraint errors are bugs and abort the run (status `failed`, `E_UNEXPECTED`) |
| 8 | Reports | `reporting.py` | execution ID | summary JSON/Markdown, 5 reports in CSV and JSON | – |

## Order lifecycle and recovery
```
           start_order()                     finish_order()
 (absent) ───────────────▶ processing ───────────────────────▶ succeeded | failed
                               │
                    crash here │  (API may already have the order)
                               ▼
                 resume: re-send with the same Idempotency-Key
                 → API answers 200 duplicate=true with the original confirmation
```
- The order row is committed as `processing` before the API call, and updated after it in one transaction that writes both `orders` (latest state) and `execution_orders` (this run's outcome).
- `resume` re-reads the same input file. It refuses to continue if the file's SHA-256 changed. It skips orders already finished in that execution and re-sends the others.
- A resumed order may make one extra reconciliation call beyond the normal attempt limit. The integrity check `ATTEMPTS_ABOVE_LIMIT` allows exactly `max_attempts + resumed_count`.
- A later `run` of the same file skips orders already `succeeded` in any execution and re-sends orders that `failed`.

## Retry policy
`RetryPolicy(max_attempts=3, backoff_base=0.2, backoff_factor=2.0, backoff_max=2.0)`. Delay after attempt *n* is `min(base * factor^(n-1), max)`: 0.2 s, then 0.4 s. Retryable: timeout, connection error, HTTP 429, 500, 502, 503, 504 (configurable). Everything else is permanent and fails the order immediately. The sleep function is injected, so tests verify the delays without waiting.

## Mock API
`mock_api/server.py` is a `ThreadingHTTPServer` with three endpoints: `GET /health`, `POST /orders` and `GET /stats`. Per-order behaviour comes from `data/input/api_scenarios.json`, a list of steps consumed one per request (`ok`, `timeout`, `drop`, or an HTTP status). The `timeout` step stores the order and then answers too late, which reproduces the hardest real case: the client gives up, but the order exists. Accepted orders can be kept in a state file. The workflow keeps one next to the database, so a resumed run meets the same "remote" state, as it would with a real API.

## Data model
See the table in the README and `sql/schema.sql`. Design choices:
- `orders.order_id` is the primary key and the idempotency key.
- `execution_orders` preserves each run's outcome, because `orders` holds only the latest state. Without it, re-processing a failed order would rewrite an older run's reports (DEF-01 in the defect report).
- Counts are frozen into `workflow_executions` when a run completes, so history doesn't change afterwards.
- `rejected_records.raw_record` keeps the original row as JSON, so the sender can be told exactly what was wrong.

## Configuration and security
- All settings are in `config/settings.json`, overridable with `WFQA_*` environment variables. No credentials are needed or stored.
- All external input is validated before use: files are size-limited (20 MB) and must be UTF-8, and every field is type-checked.
- SQL uses parameter binding everywhere. The only dynamic SQL is the column list in `update_execution`, built from internal keyword names, never from input.
- The mock API listens on `127.0.0.1` only.
